"""Manajer Kamera modular: pabrik adaptor, validasi, pengujian koneksi, dan pratinjau."""
import logging
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlsplit

import keamanan_url
from kamera.dasar import AdaptorKameraDasar, GalatKameraTerstruktur
from kamera.dvr_nvr import bangun_url_dvr_tersimpan, daftar_preset_dvr, rakit_url_dvr_rtsp
from kamera.http_stream import AdapterHTTP, uji_http
from kamera.keamanan import usb_diizinkan, validasi_host_port, validasi_url_http, validasi_url_onvif, validasi_url_rtsp
from kamera.model import (
    HasilUjiKamera,
    JENIS_SUMBER,
    KonfigurasiKamera,
    LABEL_STATUS,
    STATUS_AUTENTIKASI_GAGAL,
    STATUS_BELUM_DIKONFIGURASI,
    STATUS_KONEKSI_TERPUTUS,
    STATUS_PERANGKAT_TIDAK_DITEMUKAN,
    pisah_kredensial_url,
    sensor_teks,
)
from kamera.onvif import ambil_info_dan_profil_onvif
from kamera.rtsp import AdapterRTSP, uji_rtsp
from kamera.usb import AdapterUSB, daftar_usb_terdeteksi, uji_usb

log = logging.getLogger("kamera.manajer")


def _apakah_url_ip_webcam_dasar(url: str) -> bool:
    """True jika URL HTTP/HTTPS hanya berisi skema://host:port (kompatibel SumberKameraAman bawaan)."""
    try:
        sp = urlsplit(url.strip())
    except ValueError:
        return False
    return sp.scheme.lower() in ("http", "https") and sp.path in ("", "/") and not sp.query


def normalisasi_input_simpan(
    payload: Dict[str, Any],
    *,
    sandi_lama: str = "",
    kebijakan=None,
) -> Tuple[str, str, str, Dict[str, Any]]:
    """Validasi dan normalisasi payload konfigurasi kamera sebelum dienkripsi/disimpan.

    Return: (kamera_url_bersih, username_bersih, password_final, config_dict)
    """
    cfg_raw = dict(payload or {})
    hapus_password = bool(cfg_raw.get("hapus_password"))
    user = str(cfg_raw.get("username") or "").strip()
    sandi_input = str(cfg_raw.get("password") or "")
    url_raw = str(cfg_raw.get("url") or "").strip()

    # Ekstrak kredensial bila pengguna menempelkan URL berisi user:password@
    if "://" in url_raw:
        url_bersih_tmp, u_url, p_url = pisah_kredensial_url(url_raw)
        if u_url and not user:
            user = u_url
        if p_url and not sandi_input and not hapus_password:
            sandi_input = p_url
        url_raw = url_bersih_tmp
        cfg_raw["url"] = url_raw

    sandi_final = "" if hapus_password else (sandi_input if sandi_input != "" else sandi_lama)
    cfg = KonfigurasiKamera.dari_dict(cfg_raw)

    if cfg.jenis == "usb":
        if not usb_diizinkan():
            raise keamanan_url.URLTidakAman("Penggunaan webcam USB lokal dinonaktifkan pada server ini.")
        cfg.url = f"usb://{cfg.usb_index}"
        cfg.host = ""
        cfg.port = None
        cfg.path = ""
        if not cfg.label_perangkat:
            cfg.label_perangkat = cfg.usb_nama or f"Webcam #{cfg.usb_index}"
        return cfg.url, "", "", cfg.ke_dict()

    if cfg.jenis == "rtsp":
        target = cfg.url or ""
        if not target and cfg.host:
            target = validasi_host_port(
                cfg.host,
                int(cfg.port or 554),
                "rtsp",
                cfg.path,
                kebijakan=kebijakan,
            ).url_bersih
        alamat = validasi_url_rtsp(target, kebijakan=kebijakan)
        cfg.url = alamat.url_bersih
        cfg.host = alamat.host
        cfg.port = alamat.port
        cfg.path = alamat.path
        if not cfg.label_perangkat:
            cfg.label_perangkat = f"RTSP {alamat.host}:{alamat.port}"
        return cfg.url, user, sandi_final, cfg.ke_dict()

    if cfg.jenis == "onvif":
        target = cfg.onvif_xaddr or cfg.url
        if not target and cfg.host:
            p = int(cfg.port or 80)
            ep = cfg.path or "/onvif/device_service"
            target = validasi_host_port(cfg.host, p, "http", ep, kebijakan=kebijakan).url_bersih
        alamat = validasi_url_onvif(target, kebijakan=kebijakan)
        cfg.onvif_xaddr = alamat.url_bersih
        cfg.host = alamat.host
        cfg.port = alamat.port
        cfg.path = alamat.path
        if cfg.url and cfg.url.lower().startswith(("rtsp://", "rtsps://")):
            rtsp_valid = validasi_url_rtsp(cfg.url, kebijakan=kebijakan)
            cfg.url = rtsp_valid.url_bersih
        else:
            # Resolve StreamUri ONVIF bila tersedia, atau simpan xaddr sementara bila belum diambil
            if not cfg.url or cfg.url.lower().startswith(("http://", "https://")):
                try:
                    info = ambil_info_dan_profil_onvif(
                        alamat.url_bersih,
                        user=user,
                        sandi=sandi_final,
                        timeout=min(cfg.timeout_koneksi, 6.0),
                        kebijakan=kebijakan,
                    )
                    profil = info.get("profil") or []
                    terpilih = None
                    if cfg.onvif_profile_token:
                        terpilih = next((x for x in profil if x["token"] == cfg.onvif_profile_token), None)
                    if terpilih is None:
                        terpilih = next((x for x in profil if x.get("rtsp_uri")), None)
                    if terpilih and terpilih.get("rtsp_uri"):
                        cfg.url = terpilih["rtsp_uri"]
                        cfg.onvif_profile_token = terpilih["token"]
                        cfg.onvif_profile_nama = terpilih.get("nama", "")
                        dev = info.get("perangkat") or {}
                        nama_dev = " ".join(x for x in (dev.get("produsen"), dev.get("model")) if x).strip()
                        if nama_dev:
                            cfg.label_perangkat = nama_dev
                except GalatKameraTerstruktur as g:
                    # Jika user hanya ingin menyimpan alamat terlebih dahulu atau kredensial salah saat itu,
                    # autentikasi gagal tetap ditolak secara jelas bila user memang mengisi URI tidak valid,
                    # tetapi untuk UX simpan ONVIF tanpa RTSP URI kita tolak bila belum ada stream URI.
                    raise keamanan_url.URLTidakAman(g.pesan) from g
            if not cfg.url or not cfg.url.lower().startswith(("rtsp://", "rtsps://")):
                raise keamanan_url.URLTidakAman(
                    "Profil video ONVIF dengan alamat RTSP tidak ditemukan. Klik 'Ambil profil & channel' terlebih dahulu."
                )
        if not cfg.label_perangkat:
            cfg.label_perangkat = f"ONVIF {alamat.host}:{alamat.port}"
        return cfg.url, user, sandi_final, cfg.ke_dict()

    if cfg.jenis == "dvr_nvr":
        if cfg.dvr_protokol == "onvif":
            target = cfg.onvif_xaddr or cfg.url
            if not target and cfg.host:
                target = validasi_host_port(
                    cfg.host,
                    int(cfg.port or 80),
                    "http",
                    cfg.path or "/onvif/device_service",
                    kebijakan=kebijakan,
                ).url_bersih
            alamat = validasi_url_onvif(target, kebijakan=kebijakan)
            cfg.onvif_xaddr = alamat.url_bersih
            cfg.host = alamat.host
            cfg.port = alamat.port
            if not cfg.url or not cfg.url.lower().startswith(("rtsp://", "rtsps://")):
                try:
                    info = ambil_info_dan_profil_onvif(
                        alamat.url_bersih,
                        user=user,
                        sandi=sandi_final,
                        timeout=min(cfg.timeout_koneksi, 6.0),
                        kebijakan=kebijakan,
                    )
                    profil = [p for p in (info.get("profil") or []) if p.get("rtsp_uri")]
                    if not profil:
                        raise keamanan_url.URLTidakAman("DVR/NVR ONVIF tidak menyediakan stream RTSP.")
                    terpilih = None
                    if cfg.onvif_profile_token:
                        terpilih = next((p for p in profil if p["token"] == cfg.onvif_profile_token), None)
                    if terpilih is None:
                        idx_ch = max(0, min(len(profil) - 1, cfg.dvr_channel - 1))
                        terpilih = profil[idx_ch]
                    cfg.url = terpilih["rtsp_uri"]
                    cfg.onvif_profile_token = terpilih["token"]
                    cfg.onvif_profile_nama = terpilih.get("nama", "")
                except GalatKameraTerstruktur as g:
                    raise keamanan_url.URLTidakAman(g.pesan) from g
            if not cfg.label_perangkat:
                cfg.label_perangkat = f"NVR ONVIF {alamat.host} (Ch {cfg.dvr_channel})"
            return cfg.url, user, sandi_final, cfg.ke_dict()

        # DVR/NVR lewat RTSP
        host_atau_url = cfg.host or cfg.url
        if not host_atau_url:
            raise keamanan_url.URLTidakAman("IP/alamat perangkat DVR atau NVR wajib diisi.")
        url_dvr = bangun_url_dvr_tersimpan(
            host_atau_url,
            port=cfg.port,
            merek=cfg.dvr_merek,
            channel=cfg.dvr_channel,
            substream=cfg.dvr_substream,
            path_kustom=cfg.path,
            kebijakan=kebijakan,
        )
        sp = urlsplit(url_dvr)
        cfg.url = url_dvr
        cfg.host = sp.hostname or cfg.host
        cfg.port = sp.port or cfg.port or 554
        if not cfg.label_perangkat:
            cfg.label_perangkat = f"DVR/NVR {cfg.host} (Ch {cfg.dvr_channel})"
        return cfg.url, user, sandi_final, cfg.ke_dict()

    # Default: HTTP / HTTPS
    target = cfg.url
    if not target and cfg.host:
        skema = "https" if cfg.port == 443 else "http"
        target = validasi_host_port(cfg.host, int(cfg.port or 8080), skema, cfg.path, kebijakan=kebijakan).url_bersih
    alamat = validasi_url_http(target, kebijakan=kebijakan)
    # Pertahankan format basis untuk URL akar agar kompatibel dengan kontrak lama
    url_final = alamat.basis if alamat.path in ("", "/") else alamat.url_bersih
    cfg.url = url_final
    cfg.host = alamat.host
    cfg.port = alamat.port
    cfg.path = alamat.path
    if not cfg.label_perangkat:
        cfg.label_perangkat = f"HTTP {alamat.host}:{alamat.port}"
    return url_final, user, sandi_final, cfg.ke_dict()


def uji_koneksi_kamera(
    konfig: Dict[str, Any],
    *,
    user: str = "",
    sandi: str = "",
    adaptor_aktif=None,
    kebijakan=None,
) -> HasilUjiKamera:
    """Uji koneksi kamera jenis apa pun, kembalikan status, info perangkat/resolusi, dan pratinjau JPEG."""
    cfg = KonfigurasiKamera.dari_dict(konfig, url_fallback=str(konfig.get("url") or ""))
    if cfg.jenis == "usb":
        return uji_usb(
            cfg.usb_index,
            usb_nama=cfg.usb_nama,
            timeout=cfg.timeout_koneksi,
            adaptor_aktif=adaptor_aktif if isinstance(adaptor_aktif, AdapterUSB) else None,
        )

    if cfg.jenis == "rtsp":
        target = cfg.url
        if not target and cfg.host:
            try:
                target = validasi_host_port(
                    cfg.host, int(cfg.port or 554), "rtsp", cfg.path, kebijakan=kebijakan
                ).url_bersih
            except keamanan_url.URLTidakAman as e:
                return HasilUjiKamera(
                    ok=False,
                    status_kode=STATUS_PERANGKAT_TIDAK_DITEMUKAN,
                    status_label=LABEL_STATUS[STATUS_PERANGKAT_TIDAK_DITEMUKAN],
                    pesan=str(e),
                    jenis="rtsp",
                )
        return uji_rtsp(
            target,
            user=user,
            sandi=sandi,
            transport=cfg.rtsp_transport,
            timeout=cfg.timeout_koneksi,
            kebijakan=kebijakan,
        )

    if cfg.jenis == "onvif":
        xaddr = cfg.onvif_xaddr or (cfg.url if cfg.url.lower().startswith(("http://", "https://")) else "")
        perangkat: Dict[str, Any] = {}
        rtsp_uri = cfg.url if cfg.url.lower().startswith(("rtsp://", "rtsps://")) else ""
        if xaddr or cfg.host:
            try:
                info = ambil_info_dan_profil_onvif(
                    xaddr or cfg.host,
                    port=cfg.port,
                    path=cfg.path,
                    user=user,
                    sandi=sandi,
                    timeout=cfg.timeout_koneksi,
                    kebijakan=kebijakan,
                )
                perangkat = info.get("perangkat") or {}
                profil = info.get("profil") or []
                terpilih = None
                if cfg.onvif_profile_token:
                    terpilih = next((p for p in profil if p["token"] == cfg.onvif_profile_token), None)
                if terpilih is None:
                    terpilih = next((p for p in profil if p.get("rtsp_uri")), None)
                if terpilih and terpilih.get("rtsp_uri"):
                    rtsp_uri = terpilih["rtsp_uri"]
            except GalatKameraTerstruktur as g:
                return HasilUjiKamera(
                    ok=False,
                    status_kode=g.status_kode,
                    status_label=LABEL_STATUS.get(g.status_kode, g.status_kode),
                    pesan=g.pesan,
                    url_tersanitasi=sensor_teks(xaddr or cfg.host),
                    jenis="onvif",
                )
            except keamanan_url.URLTidakAman as e:
                return HasilUjiKamera(
                    ok=False,
                    status_kode=STATUS_PERANGKAT_TIDAK_DITEMUKAN,
                    status_label=LABEL_STATUS[STATUS_PERANGKAT_TIDAK_DITEMUKAN],
                    pesan=str(e),
                    jenis="onvif",
                )

        if not rtsp_uri:
            return HasilUjiKamera(
                ok=False,
                status_kode=STATUS_PERANGKAT_TIDAK_DITEMUKAN,
                status_label=LABEL_STATUS[STATUS_PERANGKAT_TIDAK_DITEMUKAN],
                pesan="Perangkat ONVIF terhubung, tetapi tidak ditemukan URI stream RTSP pada profil video.",
                jenis="onvif",
                perangkat=perangkat,
            )
        res = uji_rtsp(
            rtsp_uri,
            user=user,
            sandi=sandi,
            transport=cfg.rtsp_transport,
            timeout=cfg.timeout_koneksi,
            kebijakan=kebijakan,
        )
        res.jenis = "onvif"
        if perangkat:
            res.perangkat = perangkat
        return res

    if cfg.jenis == "dvr_nvr":
        if cfg.dvr_protokol == "onvif":
            sub_cfg = cfg.ke_dict()
            sub_cfg["jenis"] = "onvif"
            res = uji_koneksi_kamera(sub_cfg, user=user, sandi=sandi, kebijakan=kebijakan)
            res.jenis = "dvr_nvr"
            return res
        host_atau_url = cfg.host or cfg.url
        try:
            if host_atau_url.lower().startswith(("rtsp://", "rtsps://")):
                url_uji = host_atau_url
            else:
                url_uji = rakit_url_dvr_rtsp(
                    host_atau_url,
                    port=cfg.port,
                    merek=cfg.dvr_merek,
                    channel=cfg.dvr_channel,
                    substream=cfg.dvr_substream,
                    path_kustom=cfg.path,
                    user=user,
                    sandi=sandi,
                    kebijakan=kebijakan,
                )
        except keamanan_url.URLTidakAman as e:
            return HasilUjiKamera(
                ok=False,
                status_kode=STATUS_PERANGKAT_TIDAK_DITEMUKAN,
                status_label=LABEL_STATUS[STATUS_PERANGKAT_TIDAK_DITEMUKAN],
                pesan=str(e),
                jenis="dvr_nvr",
            )
        # Untuk XiongMai dengan user/pass tertanam di path, URL sudah siap; tetap gunakan user/sandi untuk auth RTSP standar bila perlu
        user_rtsp = "" if cfg.dvr_merek == "xiongmai" and not cfg.path and not host_atau_url.lower().startswith("rtsp") else user
        sandi_rtsp = "" if cfg.dvr_merek == "xiongmai" and not cfg.path and not host_atau_url.lower().startswith("rtsp") else sandi
        res = uji_rtsp(
            url_uji,
            user=user_rtsp,
            sandi=sandi_rtsp,
            transport=cfg.rtsp_transport,
            timeout=cfg.timeout_koneksi,
            kebijakan=kebijakan,
        )
        res.jenis = "dvr_nvr"
        res.perangkat = {
            "merek": cfg.dvr_merek,
            "channel": cfg.dvr_channel,
            "stream": "Main" if cfg.dvr_substream == 1 else "Sub",
        }
        return res

    # HTTP / HTTPS
    target_http = cfg.url
    if not target_http and cfg.host:
        try:
            skema = "https" if cfg.port == 443 else "http"
            target_http = validasi_host_port(
                cfg.host, int(cfg.port or 8080), skema, cfg.path, kebijakan=kebijakan
            ).url_bersih
        except keamanan_url.URLTidakAman as e:
            return HasilUjiKamera(
                ok=False,
                status_kode=STATUS_PERANGKAT_TIDAK_DITEMUKAN,
                status_label=LABEL_STATUS[STATUS_PERANGKAT_TIDAK_DITEMUKAN],
                pesan=str(e),
                jenis="http",
            )
    return uji_http(
        target_http,
        user=user,
        sandi=sandi,
        http_mode=cfg.http_mode,
        timeout=cfg.timeout_koneksi,
        kebijakan=kebijakan,
    )


def buat_sumber_kamera(
    konfig: Dict[str, Any],
    *,
    user: str = "",
    sandi: str = "",
    pencari_alamat=None,
    on_alamat=None,
):
    """Pabrik sumber video yang mengembalikan adaptor kompatibel MesinDeteksi."""
    url_raw = str(konfig.get("kamera_url") or konfig.get("url") or "").strip()
    extra = konfig.get("kamera_config") if isinstance(konfig.get("kamera_config"), dict) else konfig
    cfg = KonfigurasiKamera.dari_dict(extra, url_fallback=url_raw)

    if cfg.jenis == "usb":
        return AdapterUSB(
            usb_index=cfg.usb_index,
            usb_nama=cfg.usb_nama,
            timeout_koneksi=cfg.timeout_koneksi,
        )

    if cfg.jenis in ("rtsp", "onvif", "dvr_nvr"):
        target = cfg.url
        user_pakai = user
        sandi_pakai = sandi
        if cfg.jenis == "dvr_nvr" and cfg.dvr_merek == "xiongmai" and cfg.dvr_protokol == "rtsp" and not cfg.path:
            target = rakit_url_dvr_rtsp(
                cfg.host or cfg.url,
                port=cfg.port,
                merek="xiongmai",
                channel=cfg.dvr_channel,
                substream=cfg.dvr_substream,
                user=user,
                sandi=sandi,
            )
            user_pakai = ""
            sandi_pakai = ""
        return AdapterRTSP(
            target,
            user=user_pakai,
            sandi=sandi_pakai,
            transport=cfg.rtsp_transport,
            jenis=cfg.jenis,
            perangkat_nama=cfg.label_perangkat,
            timeout_koneksi=cfg.timeout_koneksi,
        )

    # HTTP / HTTPS
    if _apakah_url_ip_webcam_dasar(cfg.url) and cfg.http_mode == "auto":
        alamat = keamanan_url.validasi_alamat(cfg.url)
        return keamanan_url.SumberKameraAman(
            alamat,
            user=user or None,
            sandi=sandi or None,
            pencari_alamat=pencari_alamat,
            on_alamat=on_alamat,
        )
    return AdapterHTTP(
        cfg.url,
        user=user,
        sandi=sandi,
        http_mode=cfg.http_mode,
        pencari_alamat=pencari_alamat,
        on_alamat=on_alamat,
        timeout_koneksi=cfg.timeout_koneksi,
    )


def buat_sumber_dari_env(sumber):
    """Buat adaptor kamera untuk mode legacy .env (VIDEO_SOURCE), atau None untuk file video lokal."""
    import os
    if isinstance(sumber, int):
        return AdapterUSB(usb_index=sumber)
    teks = str(sumber or "").strip()
    if teks.isdigit():
        return AdapterUSB(usb_index=int(teks))
    rendah = teks.lower()
    if rendah.startswith(("rtsp://", "rtsps://")):
        url_bersih, u, p = pisah_kredensial_url(teks)
        return AdapterRTSP(url_bersih, user=u, sandi=p, transport="tcp")
    if rendah.startswith(("http://", "https://")):
        url_bersih, u, p = pisah_kredensial_url(teks)
        if _apakah_url_ip_webcam_dasar(url_bersih):
            alamat = keamanan_url.validasi_alamat(url_bersih)
            return keamanan_url.SumberKameraAman(alamat, user=u or None, sandi=p or None)
        return AdapterHTTP(url_bersih, user=u, sandi=p)
    if os.path.isfile(teks):
        return None
    return None


def ringkas_info_sumber(video_obj, konfig: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Ambil status koneksi & metadata perangkat secara aman dari sumber video aktif."""
    if video_obj is None:
        return {
            "status_kode": STATUS_BELUM_DIKONFIGURASI,
            "status_label": LABEL_STATUS[STATUS_BELUM_DIKONFIGURASI],
            "pesan": "Kamera belum dikonfigurasi.",
            "terhubung": False,
        }
    if hasattr(video_obj, "info_koneksi"):
        return video_obj.info_koneksi()
    terhubung = bool(getattr(video_obj, "terhubung", lambda: False)())
    teks = str(getattr(video_obj, "status_koneksi", lambda: "-")())
    kode = "mengambil_video" if terhubung else STATUS_KONEKSI_TERPUTUS
    return {
        "jenis": (konfig or {}).get("jenis", "http"),
        "status_kode": kode,
        "status_label": "Mengambil video" if terhubung else teks,
        "pesan": teks,
        "terhubung": terhubung,
        "lebar": 0,
        "tinggi": 0,
        "resolusi": "",
        "fps_sumber": 0.0,
        "codec": "",
        "transport": "",
        "perangkat_nama": "",
    }


__all__ = [
    "AdaptorKameraDasar",
    "AdapterUSB",
    "AdapterRTSP",
    "AdapterHTTP",
    "buat_sumber_kamera",
    "daftar_preset_dvr",
    "daftar_usb_terdeteksi",
    "normalisasi_input_simpan",
    "ringkas_info_sumber",
    "uji_koneksi_kamera",
]
