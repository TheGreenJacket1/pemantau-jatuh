"""Adaptor & penguji HTTP/HTTPS: MJPEG stream, JPEG snapshot, dan stream video FFmpeg (via pipe aman)."""
import http.client
import logging
import subprocess
import threading
import time
from typing import Optional, Tuple

import keamanan_url
from kamera.dasar import AdaptorKameraDasar, GalatKameraTerstruktur, encode_pratinjau_jpeg
from kamera.keamanan import AlamatValid, validasi_url_http
from kamera.model import (
    HasilUjiKamera,
    LABEL_STATUS,
    STATUS_AUTENTIKASI_GAGAL,
    STATUS_FORMAT_TIDAK_DIDUKUNG,
    STATUS_GAGAL_MENGAMBIL_FRAME,
    STATUS_KONEKSI_TERPUTUS,
    STATUS_MENGHUBUNGKAN,
    STATUS_PERANGKAT_TIDAK_DITEMUKAN,
    STATUS_TERHUBUNG,
    klasifikasi_galat_stream,
    sensor_teks,
)
from kamera.rtsp import _ffmpeg_bin, _matikan_proses, baca_frame_bmp

log = logging.getLogger("kamera.http")

PLAYLIST_TYPES = ("application/vnd.apple.mpegurl", "application/x-mpegurl", "audio/mpegurl")


def _kandidat_path_http(alamat: AlamatValid, http_mode: str) -> list:
    p = alamat.path or ""
    if p and p != "/":
        return [p]
    if http_mode == "snapshot":
        return ["/shot.jpg", "/snap.jpg", "/snapshot.jpg", "/image.jpg"]
    if http_mode == "mjpeg":
        return ["/video", "/mjpeg", "/mjpg/video.mjpg", "/video.mjpg"]
    return ["/video", "/shot.jpg", "/mjpeg", "/snap.jpg"]


def _klasifikasi_gagal_http(err: Exception) -> Tuple[str, str]:
    teks = str(err)
    rendah = teks.lower()
    if isinstance(err, GalatKameraTerstruktur):
        return err.status_kode, err.pesan
    if isinstance(err, keamanan_url.URLTidakAman):
        return STATUS_PERANGKAT_TIDAK_DITEMUKAN, teks
    if isinstance(err, keamanan_url.HalamanTidakAda):
        return STATUS_PERANGKAT_TIDAK_DITEMUKAN, teks
    if "menolak akses" in rendah or "401" in rendah or "403" in rendah:
        return STATUS_AUTENTIKASI_GAGAL, teks
    if "bukan gambar jpeg" in rendah or "bukan aliran video" in rendah or "bukan kamera" in rendah:
        return STATUS_FORMAT_TIDAK_DIDUKUNG, teks
    if "tidak ditemukan" in rendah or "ditolak" in rendah or "tidak bisa tersambung" in rendah:
        return STATUS_PERANGKAT_TIDAK_DITEMUKAN, teks
    if "timeout" in rendah or "terputus" in rendah:
        return STATUS_KONEKSI_TERPUTUS, teks
    return STATUS_GAGAL_MENGAMBIL_FRAME, teks


def _umpan_pipe_http(resp, proc: subprocess.Popen, henti_event: Optional[threading.Event] = None) -> None:
    """Alirkan payload HTTP yang sudah divalidasi anti-SSRF ke stdin FFmpeg (cegah redirect & rebinding)."""
    try:
        while proc.poll() is None and (henti_event is None or not henti_event.is_set()):
            potongan = resp.read(32768)
            if not potongan:
                break
            if proc.stdin is None:
                break
            proc.stdin.write(potongan)
            proc.stdin.flush()
    except (OSError, ValueError, http.client.HTTPException):
        pass
    finally:
        if proc.stdin is not None:
            try:
                proc.stdin.close()
            except OSError:
                pass


def _uji_http_ffmpeg_dari_resp(
    alamat: AlamatValid,
    conn,
    resp,
    user: str,
    sandi: str,
    timeout: float,
) -> HasilUjiKamera:
    ffmpeg = _ffmpeg_bin()
    if not ffmpeg:
        conn.close()
        return HasilUjiKamera(
            ok=False,
            status_kode=STATUS_FORMAT_TIDAK_DIDUKUNG,
            status_label=LABEL_STATUS[STATUS_FORMAT_TIDAK_DIDUKUNG],
            pesan="FFmpeg tidak tersedia untuk membaca endpoint video HTTP ini.",
            url_tersanitasi=alamat.url_bersih,
            jenis="http",
        )

    cmd = [
        ffmpeg, "-hide_banner", "-loglevel", "error",
        "-i", "pipe:0",
        "-an", "-sn", "-dn", "-frames:v", "1",
        "-f", "image2pipe", "-c:v", "bmp", "pipe:1",
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    henti = threading.Event()
    t_feed = threading.Thread(target=_umpan_pipe_http, args=(resp, proc, henti), daemon=True)
    t_feed.start()
    timer = threading.Timer(max(3.0, timeout + 2.0), lambda: (henti.set(), _matikan_proses(proc)))
    timer.start()
    try:
        frame = baca_frame_bmp(proc.stdout)
        err_b = proc.stderr.read(8192) if proc.stderr else b""
        proc.wait(timeout=2.0)
    finally:
        henti.set()
        timer.cancel()
        _matikan_proses(proc)
        try:
            conn.close()
        except OSError:
            pass
        t_feed.join(timeout=1.0)

    if frame is not None and frame.size > 0:
        h, w = frame.shape[:2]
        jpg = encode_pratinjau_jpeg(frame)
        return HasilUjiKamera(
            ok=True,
            status_kode=STATUS_TERHUBUNG,
            status_label=LABEL_STATUS[STATUS_TERHUBUNG],
            pesan=f"Stream video HTTP terhubung ({w}x{h}).",
            url_tersanitasi=alamat.url_bersih,
            jenis="http",
            lebar=w,
            tinggi=h,
            codec="HTTP-VIDEO",
            transport=alamat.skema.upper(),
            byte_pratinjau=len(jpg) if jpg else 0,
            pratinjau_jpeg=jpg,
        )
    err = sensor_teks(err_b.decode("utf-8", errors="replace"), user=user, sandi=sandi)
    kode, pesan = klasifikasi_galat_stream(err)
    return HasilUjiKamera(
        ok=False,
        status_kode=kode,
        status_label=LABEL_STATUS.get(kode, kode),
        pesan=pesan,
        url_tersanitasi=alamat.url_bersih,
        jenis="http",
    )


def uji_http(
    url_teks: str,
    user: str = "",
    sandi: str = "",
    http_mode: str = "auto",
    timeout: float = 8.0,
    kebijakan: Optional[keamanan_url.KebijakanURL] = None,
) -> HasilUjiKamera:
    """Uji kamera HTTP/HTTPS (MJPEG, JPEG snapshot, atau endpoint video FFmpeg)."""
    try:
        alamat = validasi_url_http(url_teks, kebijakan=kebijakan)
    except keamanan_url.URLTidakAman as e:
        return HasilUjiKamera(
            ok=False,
            status_kode=STATUS_PERANGKAT_TIDAK_DITEMUKAN,
            status_label=LABEL_STATUS[STATUS_PERANGKAT_TIDAK_DITEMUKAN],
            pesan=str(e),
            url_tersanitasi=sensor_teks(url_teks, user=user, sandi=sandi),
            jenis="http",
        )

    alamat_lama = keamanan_url.AlamatKamera(alamat.skema, alamat.host, alamat.port)
    kandidat = _kandidat_path_http(alamat, http_mode)
    galat_terakhir: Optional[Tuple[str, str]] = None

    for path in kandidat:
        try:
            conn, resp = keamanan_url.buka_aman(
                alamat_lama, path, user=user or None, sandi=sandi or None, kebijakan=kebijakan, timeout=timeout
            )
        except Exception as e:  # noqa: BLE001
            kode, pesan = _klasifikasi_gagal_http(e)
            galat_terakhir = (kode, pesan)
            if kode == STATUS_AUTENTIKASI_GAGAL:
                break
            continue

        ctype = (resp.getheader("Content-Type") or "").lower()
        if any(pt in ctype for pt in PLAYLIST_TYPES):
            conn.close()
            return HasilUjiKamera(
                ok=False,
                status_kode=STATUS_FORMAT_TIDAK_DIDUKUNG,
                status_label=LABEL_STATUS[STATUS_FORMAT_TIDAK_DIDUKUNG],
                pesan="Playlist HLS (.m3u8) tidak didukung demi keamanan; gunakan stream RTSP atau HTTP langsung.",
                url_tersanitasi=alamat.url_bersih,
                jenis="http",
            )

        if http_mode == "ffmpeg" or ctype.startswith("video/") or ctype == "application/octet-stream":
            return _uji_http_ffmpeg_dari_resp(alamat, conn, resp, user, sandi, timeout)

        try:
            if ctype.startswith("image/jpeg"):
                raw = resp.read(keamanan_url.MAKS_BYTE_FRAME + 1)
                jpg = keamanan_url.validasi_jpeg(raw)
                dim = keamanan_url.dimensi_jpeg(jpg) or (0, 0)
                return HasilUjiKamera(
                    ok=True,
                    status_kode=STATUS_TERHUBUNG,
                    status_label=LABEL_STATUS[STATUS_TERHUBUNG],
                    pesan=f"Kamera HTTP terhubung dan mengirim JPEG snapshot ({dim[0]}x{dim[1]}).",
                    url_tersanitasi=alamat.url_bersih,
                    jenis="http",
                    lebar=dim[0],
                    tinggi=dim[1],
                    codec="JPEG",
                    transport=alamat.skema.upper(),
                    byte_pratinjau=len(jpg),
                    pratinjau_jpeg=jpg,
                )
            if ctype.startswith("multipart/x-mixed-replace"):
                for frame_jpg in keamanan_url.iter_mjpeg(resp):
                    jpg = keamanan_url.validasi_jpeg(frame_jpg)
                    dim = keamanan_url.dimensi_jpeg(jpg) or (0, 0)
                    return HasilUjiKamera(
                        ok=True,
                        status_kode=STATUS_TERHUBUNG,
                        status_label=LABEL_STATUS[STATUS_TERHUBUNG],
                        pesan=f"Kamera HTTP terhubung dan mengirim aliran MJPEG ({dim[0]}x{dim[1]}).",
                        url_tersanitasi=alamat.url_bersih,
                        jenis="http",
                        lebar=dim[0],
                        tinggi=dim[1],
                        codec="MJPEG",
                        transport=alamat.skema.upper(),
                        byte_pratinjau=len(jpg),
                        pratinjau_jpeg=jpg,
                    )
                galat_terakhir = (STATUS_GAGAL_MENGAMBIL_FRAME, "Aliran MJPEG berhenti sebelum ada frame.")
            else:
                galat_terakhir = (
                    STATUS_FORMAT_TIDAK_DIDUKUNG,
                    f"Tipe konten tidak didukung sebagai video/gambar kamera ({ctype or 'tidak diketahui'}).",
                )
        except Exception as e:  # noqa: BLE001
            galat_terakhir = _klasifikasi_gagal_http(e)
        finally:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass

    kode, pesan = galat_terakhir or (STATUS_PERANGKAT_TIDAK_DITEMUKAN, "Endpoint video/snapshot HTTP tidak ditemukan.")
    return HasilUjiKamera(
        ok=False,
        status_kode=kode,
        status_label=LABEL_STATUS.get(kode, kode),
        pesan=pesan,
        url_tersanitasi=alamat.url_bersih,
        jenis="http",
    )


class AdapterHTTP(AdaptorKameraDasar):
    """Adaptor kamera HTTP/HTTPS untuk MJPEG, JPEG snapshot (path kustom/Digest), dan video HTTP via FFmpeg pipe."""

    def __init__(
        self,
        url_teks: str,
        user: str = "",
        sandi: str = "",
        *,
        http_mode: str = "auto",
        kebijakan_fn=keamanan_url.kebijakan_saat_ini,
        pencari_alamat=None,
        on_alamat=None,
        batas_frame_segar: float = 2.5,
        batas_tanpa_frame: float = 6.0,
        jeda_reconnect: float = 3.0,
        timeout_koneksi: float = 8.0,
    ):
        self.url_teks = url_teks
        self._user = user or ""
        self._sandi = sandi or ""
        self.http_mode = http_mode if http_mode in ("auto", "mjpeg", "snapshot", "ffmpeg") else "auto"
        self._kebijakan_fn = kebijakan_fn
        self._pencari_alamat = pencari_alamat
        self._on_alamat = on_alamat
        self._waktu_pencarian = 0.0
        super().__init__(
            "http",
            sensor_teks(url_teks, user=self._user, sandi=self._sandi),
            batas_frame_segar=batas_frame_segar,
            batas_tanpa_frame=batas_tanpa_frame,
            jeda_reconnect=jeda_reconnect,
            timeout_koneksi=timeout_koneksi,
        )
        self._koneksi_aktif = None
        self._proc: Optional[subprocess.Popen] = None

    def _tutup_sumber_aktif(self) -> None:
        with self._kunci:
            conn = self._koneksi_aktif
            proc = self._proc
            self._koneksi_aktif = None
            self._proc = None
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass
        if proc is not None:
            _matikan_proses(proc)

    def _pasang_jpeg(self, jpg: bytes, codec: str, skema: str) -> None:
        arr = keamanan_url.dekode_jpeg(keamanan_url.validasi_jpeg(jpg))
        if arr is None or arr.size == 0:
            raise GalatKameraTerstruktur(STATUS_GAGAL_MENGAMBIL_FRAME, "Gagal mendekode frame JPEG dari kamera.")
        self._pasang_frame(arr, codec=codec, transport=skema.upper())

    def _alirkan_http_ffmpeg(self, alamat: AlamatValid, conn, resp) -> Tuple[str, str]:
        ffmpeg = _ffmpeg_bin()
        if not ffmpeg:
            conn.close()
            return STATUS_FORMAT_TIDAK_DIDUKUNG, "FFmpeg tidak tersedia untuk membaca video HTTP ini."

        cmd = [
            ffmpeg, "-hide_banner", "-loglevel", "error",
            "-i", "pipe:0",
            "-an", "-sn", "-dn",
            "-f", "image2pipe", "-c:v", "bmp", "pipe:1",
        ]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        with self._kunci:
            self._koneksi_aktif = conn
            self._proc = proc
        stderr_buf = bytearray()

        def _kuras():
            if proc.stderr:
                try:
                    while len(stderr_buf) < 8192:
                        b = proc.stderr.read(1024)
                        if not b:
                            break
                        stderr_buf.extend(b)
                except Exception:  # noqa: BLE001
                    pass

        t_err = threading.Thread(target=_kuras, daemon=True)
        t_err.start()
        t_feed = threading.Thread(target=_umpan_pipe_http, args=(resp, proc, self._henti_event), daemon=True)
        t_feed.start()

        aktivitas = [time.monotonic()]
        sudah = [False]

        def _wd():
            while self._berjalan and not self._henti_event.is_set() and proc.poll() is None:
                batas = self.batas_tanpa_frame if sudah[0] else (self.timeout_koneksi + 2.0)
                if (time.monotonic() - aktivitas[0]) > batas:
                    _matikan_proses(proc)
                    break
                self._henti_event.wait(0.5)

        t_wd = threading.Thread(target=_wd, daemon=True)
        t_wd.start()
        try:
            while self._berjalan and not self._henti_event.is_set():
                frame = baca_frame_bmp(proc.stdout)
                if frame is None:
                    break
                aktivitas[0] = time.monotonic()
                sudah[0] = True
                self._pasang_frame(frame, codec="HTTP-VIDEO", transport=alamat.skema.upper())
        finally:
            _matikan_proses(proc)
            try:
                conn.close()
            except OSError:
                pass
            with self._kunci:
                if self._proc is proc:
                    self._proc = None
                if self._koneksi_aktif is conn:
                    self._koneksi_aktif = None
            t_feed.join(timeout=1.0)
            t_err.join(timeout=1.0)
            t_wd.join(timeout=1.0)

        err = sensor_teks(stderr_buf.decode("utf-8", errors="replace"), user=self._user, sandi=self._sandi)
        if err.strip():
            return klasifikasi_galat_stream(err)
        return STATUS_KONEKSI_TERPUTUS, "Aliran video HTTP terputus."

    def _cari_ip_webcam_ulang(self) -> None:
        if not self._pencari_alamat or time.monotonic() - self._waktu_pencarian < 30.0:
            return
        self._waktu_pencarian = time.monotonic()
        try:
            baru = self._pencari_alamat()
            if baru and baru != self.url_teks:
                self.url_teks = baru
                self.label_sumber = baru
                if self._on_alamat:
                    self._on_alamat(baru)
        except Exception:  # noqa: BLE001
            pass

    def _loop(self) -> None:
        while self._berjalan and not self._henti_event.is_set():
            self._set_status(STATUS_MENGHUBUNGKAN, "Menghubungkan ke kamera HTTP...")
            try:
                alamat = validasi_url_http(self.url_teks, kebijakan=self._kebijakan_fn())
            except keamanan_url.URLTidakAman as e:
                self._kosongkan_frame()
                self._set_status(STATUS_PERANGKAT_TIDAK_DITEMUKAN, str(e))
                if not self._tidur(15.0):
                    break
                continue

            alamat_lama = keamanan_url.AlamatKamera(alamat.skema, alamat.host, alamat.port)
            kandidat = _kandidat_path_http(alamat, self.http_mode)
            berhasil_sekali = False
            galat_terakhir = (STATUS_PERANGKAT_TIDAK_DITEMUKAN, "Endpoint HTTP kamera tidak ditemukan.")

            for path in kandidat:
                if not self._berjalan or self._henti_event.is_set():
                    return
                try:
                    conn, resp = keamanan_url.buka_aman(
                        alamat_lama,
                        path,
                        user=self._user or None,
                        sandi=self._sandi or None,
                        kebijakan=self._kebijakan_fn(),
                        timeout=self.timeout_koneksi,
                    )
                except Exception as e:  # noqa: BLE001
                    galat_terakhir = _klasifikasi_gagal_http(e)
                    if galat_terakhir[0] == STATUS_AUTENTIKASI_GAGAL:
                        break
                    continue

                ctype = (resp.getheader("Content-Type") or "").lower()
                if any(pt in ctype for pt in PLAYLIST_TYPES):
                    conn.close()
                    galat_terakhir = (
                        STATUS_FORMAT_TIDAK_DIDUKUNG,
                        "Playlist HLS (.m3u8) tidak didukung demi keamanan.",
                    )
                    break

                if self.http_mode == "ffmpeg" or ctype.startswith("video/") or ctype == "application/octet-stream":
                    berhasil_sekali = True
                    self._set_status(STATUS_TERHUBUNG, "Terhubung ke stream video HTTP.")
                    galat_terakhir = self._alirkan_http_ffmpeg(alamat, conn, resp)
                    break

                if ctype.startswith("multipart/x-mixed-replace"):
                    berhasil_sekali = True
                    with self._kunci:
                        self._koneksi_aktif = conn
                        self._status_kode = STATUS_TERHUBUNG
                        self._pesan_status = "Terhubung ke stream MJPEG."
                    terakhir = 0.0
                    try:
                        for jpg in keamanan_url.iter_mjpeg(resp):
                            if not self._berjalan or self._henti_event.is_set():
                                return
                            t = time.monotonic()
                            if t - terakhir < keamanan_url.JEDA_DECODE_MIN:
                                continue
                            terakhir = t
                            try:
                                self._pasang_jpeg(jpg, "MJPEG", alamat.skema)
                            except (keamanan_url.GagalKamera, GalatKameraTerstruktur):
                                continue
                    except (OSError, http.client.HTTPException, keamanan_url.GagalKamera):
                        galat_terakhir = (STATUS_KONEKSI_TERPUTUS, "Aliran MJPEG terputus.")
                    finally:
                        conn.close()
                        with self._kunci:
                            if self._koneksi_aktif is conn:
                                self._koneksi_aktif = None
                    break

                if ctype.startswith("image/jpeg"):
                    berhasil_sekali = True
                    conn.close()
                    gagal_snap = 0
                    while self._berjalan and not self._henti_event.is_set() and gagal_snap < 5:
                        try:
                            c2, r2 = keamanan_url.buka_aman(
                                alamat_lama,
                                path,
                                user=self._user or None,
                                sandi=self._sandi or None,
                                kebijakan=self._kebijakan_fn(),
                                timeout=self.timeout_koneksi,
                            )
                            try:
                                raw = r2.read(keamanan_url.MAKS_BYTE_FRAME + 1)
                            finally:
                                c2.close()
                            self._pasang_jpeg(raw, "JPEG", alamat.skema)
                            gagal_snap = 0
                        except Exception as e:  # noqa: BLE001
                            gagal_snap += 1
                            galat_terakhir = _klasifikasi_gagal_http(e)
                            if galat_terakhir[0] == STATUS_AUTENTIKASI_GAGAL:
                                break
                        if not self._tidur(0.12):
                            return
                    break

                conn.close()
                galat_terakhir = (
                    STATUS_FORMAT_TIDAK_DIDUKUNG,
                    f"Format HTTP tidak didukung ({ctype or 'kosong'}).",
                )

            if not self._berjalan or self._henti_event.is_set():
                break
            self._kosongkan_frame()
            self._set_status(galat_terakhir[0], galat_terakhir[1])
            if not berhasil_sekali and galat_terakhir[0] != STATUS_AUTENTIKASI_GAGAL:
                self._cari_ip_webcam_ulang()
            jeda = 10.0 if galat_terakhir[0] == STATUS_AUTENTIKASI_GAGAL else self.jeda_reconnect
            if not self._tidur(jeda):
                break
