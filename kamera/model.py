"""Model data kamera, status koneksi, dan pembantu sanitasi URL/kredensial."""
from dataclasses import asdict, dataclass, field
import re
from typing import Any, Dict, Optional, Tuple
from urllib.parse import quote, unquote, urlsplit

STATUS_BELUM_DIKONFIGURASI = "belum_dikonfigurasi"
STATUS_MENGHUBUNGKAN = "menghubungkan"
STATUS_TERHUBUNG = "terhubung"
STATUS_MENGAMBIL_VIDEO = "mengambil_video"
STATUS_KONEKSI_TERPUTUS = "koneksi_terputus"
STATUS_AUTENTIKASI_GAGAL = "autentikasi_gagal"
STATUS_PERANGKAT_TIDAK_DITEMUKAN = "perangkat_tidak_ditemukan"
STATUS_FORMAT_TIDAK_DIDUKUNG = "format_tidak_didukung"
STATUS_GAGAL_MENGAMBIL_FRAME = "gagal_mengambil_frame"

LABEL_STATUS: Dict[str, str] = {
    STATUS_BELUM_DIKONFIGURASI: "Belum dikonfigurasi",
    STATUS_MENGHUBUNGKAN: "Menghubungkan",
    STATUS_TERHUBUNG: "Terhubung",
    STATUS_MENGAMBIL_VIDEO: "Mengambil video",
    STATUS_KONEKSI_TERPUTUS: "Koneksi terputus",
    STATUS_AUTENTIKASI_GAGAL: "Autentikasi gagal",
    STATUS_PERANGKAT_TIDAK_DITEMUKAN: "Perangkat tidak ditemukan",
    STATUS_FORMAT_TIDAK_DIDUKUNG: "Format stream tidak didukung",
    STATUS_GAGAL_MENGAMBIL_FRAME: "Gagal mengambil frame",
}

STATUS_AKTIF = frozenset({STATUS_TERHUBUNG, STATUS_MENGAMBIL_VIDEO})

JENIS_SUMBER = ("usb", "rtsp", "onvif", "http", "dvr_nvr")

LABEL_JENIS: Dict[str, str] = {
    "usb": "USB Webcam",
    "rtsp": "RTSP / IP Camera",
    "onvif": "ONVIF",
    "http": "HTTP / HTTPS (IP Webcam / MJPEG)",
    "dvr_nvr": "DVR / NVR",
}


def pisah_kredensial_url(url: str) -> Tuple[str, str, str]:
    """Pisahkan user:password yang tertanam di URL tanpa merusak password berisi '@' atau ':'.

    Return (url_bersih, username, password).
    """
    teks = (url or "").strip()
    if "://" not in teks:
        return teks, "", ""
    skema, sisa = teks.split("://", 1)
    potong = len(sisa)
    for pemisah in ("/", "?", "#"):
        idx = sisa.find(pemisah)
        if idx != -1 and idx < potong:
            potong = idx
    otoritas = sisa[:potong]
    ekor = sisa[potong:]
    if "@" not in otoritas:
        return teks, "", ""
    userinfo, hostport = otoritas.rsplit("@", 1)
    if ":" in userinfo:
        user_raw, sandi_raw = userinfo.split(":", 1)
    else:
        user_raw, sandi_raw = userinfo, ""
    return f"{skema}://{hostport}{ekor}", unquote(user_raw), unquote(sandi_raw)


def rakit_url_dengan_auth(url_dasar: str, user: str = "", sandi: str = "") -> str:
    """Sematkan username/password ter-encode ke URL RTSP/HTTP sambil menghapus kredensial lama."""
    bersih, _, _ = pisah_kredensial_url(url_dasar)
    if "://" not in bersih:
        return bersih
    u = user or ""
    p = sandi or ""
    if not u and not p:
        return bersih
    skema, sisa = bersih.split("://", 1)
    if u and p:
        auth = f"{quote(u, safe='')}:{quote(p, safe='')}@"
    elif u:
        auth = f"{quote(u, safe='')}@"
    else:
        auth = f":{quote(p, safe='')}@"
    return f"{skema}://{auth}{sisa}"


def sensor_teks(teks: Any, user: Optional[str] = None, sandi: Optional[str] = None) -> str:
    """Hilangkan kata sandi dan token autentikasi dari teks atau pesan log."""
    hasil = str(teks or "")
    hasil = re.sub(r"(://[^:/@\s]+):[^@/\s]+@", r"\1:****@", hasil)
    hasil = re.sub(r"(://):[^@/\s]+@", r"\1:****@", hasil)
    hasil = re.sub(r"(?i)(password=)[^&\s]+", r"\1****", hasil)
    hasil = re.sub(r"(?i)(passwd=)[^&\s]+", r"\1****", hasil)
    hasil = re.sub(r"(?i)(pwd=)[^&\s]+", r"\1****", hasil)
    if sandi and len(sandi) >= 2:
        hasil = hasil.replace(sandi, "****")
        terkode = quote(sandi, safe="")
        if terkode and terkode != sandi:
            hasil = hasil.replace(terkode, "****")
    if user and len(user) >= 3 and f"{user}:" in hasil:
        hasil = re.sub(re.escape(user) + r":[^\s@]+@", f"{user}:****@", hasil)
    return hasil


def klasifikasi_galat_stream(teks_galat: str) -> Tuple[str, str]:
    """Petakan pesan galat FFmpeg/OpenCV ke kode status dan penjelasan bahasa Indonesia."""
    rendah = (teks_galat or "").lower()
    if any(k in rendah for k in ("401", "unauthorized", "authentication", "auth fail", "incorrect password", "credential")):
        return STATUS_AUTENTIKASI_GAGAL, "Autentikasi gagal. Periksa kembali username dan kata sandi kamera."
    if any(k in rendah for k in ("403", "forbidden")):
        return STATUS_AUTENTIKASI_GAGAL, "Kamera menolak akses (403). Periksa izin akun kamera."
    if any(k in rendah for k in ("404", "not found", "stream not found", "no such stream")):
        return STATUS_PERANGKAT_TIDAK_DITEMUKAN, "Path stream atau channel tidak ditemukan pada perangkat."
    if any(k in rendah for k in (
        "connection refused", "no route to host", "network is unreachable",
        "host is down", "name or service not known", "failed to resolve",
        "could not resolve", "temporary failure in name resolution",
    )):
        return STATUS_PERANGKAT_TIDAK_DITEMUKAN, "Perangkat tidak ditemukan atau menolak koneksi. Periksa IP, port, dan jaringan."
    if any(k in rendah for k in (
        "unsupported", "invalid data found", "could not find codec", "decoder",
        "protocol not found", "invalid argument", "option not found",
    )):
        return STATUS_FORMAT_TIDAK_DIDUKUNG, "Format atau codec stream tidak didukung oleh decoder."
    if any(k in rendah for k in ("timed out", "timeout", "connection reset", "broken pipe", "end of file", "eof")):
        return STATUS_KONEKSI_TERPUTUS, "Koneksi ke kamera terputus atau melewati batas waktu."
    return STATUS_GAGAL_MENGAMBIL_FRAME, "Gagal mengambil frame video dari sumber kamera."


@dataclass
class KonfigurasiKamera:
    jenis: str = "http"
    url: str = ""
    host: str = ""
    port: Optional[int] = None
    path: str = ""
    rtsp_transport: str = "tcp"
    usb_index: int = 0
    usb_nama: str = ""
    onvif_xaddr: str = ""
    onvif_profile_token: str = ""
    onvif_profile_nama: str = ""
    dvr_protokol: str = "rtsp"
    dvr_merek: str = "generik"
    dvr_channel: int = 1
    dvr_substream: int = 2
    http_mode: str = "auto"
    timeout_koneksi: float = 8.0
    label_perangkat: str = ""

    def ke_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def dari_dict(cls, data: Optional[Dict[str, Any]], url_fallback: str = "") -> "KonfigurasiKamera":
        d = dict(data or {})
        url = str(d.get("url") or url_fallback or "").strip()
        jenis = str(d.get("jenis") or "").strip().lower()
        if jenis not in JENIS_SUMBER:
            if url.lower().startswith(("rtsp://", "rtsps://")):
                jenis = "rtsp"
            elif url.lower().startswith("usb://"):
                jenis = "usb"
            else:
                jenis = "http"
        port_raw = d.get("port")
        try:
            port = int(port_raw) if port_raw not in (None, "", 0) else None
        except (TypeError, ValueError):
            port = None
        try:
            usb_index = max(0, int(d.get("usb_index", 0) or 0))
        except (TypeError, ValueError):
            usb_index = 0
        if jenis == "usb" and url.lower().startswith("usb://"):
            bag = url[6:].strip()
            if bag.isdigit():
                usb_index = int(bag)
        try:
            dvr_channel = max(1, min(256, int(d.get("dvr_channel", 1) or 1)))
        except (TypeError, ValueError):
            dvr_channel = 1
        try:
            dvr_substream = 1 if int(d.get("dvr_substream", 2) or 2) == 1 else 2
        except (TypeError, ValueError):
            dvr_substream = 2
        try:
            timeout = max(2.0, min(30.0, float(d.get("timeout_koneksi", 8.0) or 8.0)))
        except (TypeError, ValueError):
            timeout = 8.0
        transport = str(d.get("rtsp_transport") or "tcp").strip().lower()
        if transport not in ("tcp", "udp", "auto"):
            transport = "tcp"
        http_mode = str(d.get("http_mode") or "auto").strip().lower()
        if http_mode not in ("auto", "mjpeg", "snapshot", "ffmpeg"):
            http_mode = "auto"
        dvr_protokol = str(d.get("dvr_protokol") or "rtsp").strip().lower()
        if dvr_protokol not in ("rtsp", "onvif"):
            dvr_protokol = "rtsp"
        host = str(d.get("host") or "").strip()
        path = str(d.get("path") or "").strip()
        if not host and url and "://" in url and not url.lower().startswith("usb://"):
            try:
                sp = urlsplit(pisah_kredensial_url(url)[0])
                host = sp.hostname or ""
                if port is None:
                    port = sp.port
                if not path and sp.path:
                    path = sp.path + (("?" + sp.query) if sp.query else "")
            except ValueError:
                pass
        return cls(
            jenis=jenis,
            url=url,
            host=host,
            port=port,
            path=path,
            rtsp_transport=transport,
            usb_index=usb_index,
            usb_nama=str(d.get("usb_nama") or "").strip()[:160],
            onvif_xaddr=str(d.get("onvif_xaddr") or "").strip()[:300],
            onvif_profile_token=str(d.get("onvif_profile_token") or "").strip()[:160],
            onvif_profile_nama=str(d.get("onvif_profile_nama") or "").strip()[:160],
            dvr_protokol=dvr_protokol,
            dvr_merek=str(d.get("dvr_merek") or "generik").strip().lower()[:60],
            dvr_channel=dvr_channel,
            dvr_substream=dvr_substream,
            http_mode=http_mode,
            timeout_koneksi=timeout,
            label_perangkat=str(d.get("label_perangkat") or "").strip()[:160],
        )


@dataclass
class HasilUjiKamera:
    ok: bool
    status_kode: str
    status_label: str
    pesan: str
    url_tersanitasi: str = ""
    jenis: str = ""
    perangkat: Dict[str, Any] = field(default_factory=dict)
    lebar: int = 0
    tinggi: int = 0
    fps_terukur: float = 0.0
    codec: str = ""
    transport: str = ""
    byte_pratinjau: int = 0
    pratinjau_jpeg: Optional[bytes] = None

    @property
    def resolusi(self) -> str:
        return f"{self.lebar}x{self.tinggi}" if self.lebar > 0 and self.tinggi > 0 else ""

    def ke_respon_api(self, sertakan_data_url: bool = True) -> Dict[str, Any]:
        import base64
        out = {
            "ok": self.ok,
            "status_kode": self.status_kode,
            "status_label": self.status_label,
            "pesan": self.pesan,
            "url": self.url_tersanitasi,
            "jenis": self.jenis,
            "perangkat": self.perangkat,
            "resolusi": self.resolusi,
            "lebar": self.lebar,
            "tinggi": self.tinggi,
            "fps": round(self.fps_terukur, 1) if self.fps_terukur else 0.0,
            "codec": self.codec,
            "transport": self.transport,
            "byte": self.byte_pratinjau,
        }
        if sertakan_data_url and self.pratinjau_jpeg:
            out["pratinjau_data_url"] = "data:image/jpeg;base64," + base64.b64encode(self.pratinjau_jpeg).decode("ascii")
        return out
