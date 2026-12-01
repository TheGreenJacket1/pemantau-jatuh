"""Validasi keamanan alamat kamera lintas protokol (USB, RTSP, ONVIF, HTTP/HTTPS, DVR/NVR)."""
from dataclasses import dataclass
import ipaddress
import socket
from typing import Optional, Tuple
from urllib.parse import urlsplit

import config
import keamanan_url
from kamera.model import pisah_kredensial_url


@dataclass(frozen=True)
class AlamatValid:
    skema: str
    host: str
    port: int
    path: str
    ip_terpilih: str

    @property
    def host_fmt(self) -> str:
        return f"[{self.host}]" if ":" in self.host else self.host

    @property
    def url_bersih(self) -> str:
        p = self.path if self.path.startswith(("/", "?", "")) else "/" + self.path
        return f"{self.skema}://{self.host_fmt}:{self.port}{p}"

    @property
    def basis(self) -> str:
        return f"{self.skema}://{self.host_fmt}:{self.port}"

    @property
    def header_host(self) -> str:
        return f"{self.host_fmt}:{self.port}"


def usb_diizinkan() -> bool:
    """True bila penggunaan webcam USB lokal diizinkan oleh kebijakan server."""
    if hasattr(config, "KAMERA_IZINKAN_USB"):
        return bool(getattr(config, "KAMERA_IZINKAN_USB"))
    return bool(getattr(config, "KAMERA_IZINKAN_PRIVAT", True))


def _validasi_sintaks_umum(
    teks: str,
    skema_izin: Tuple[str, ...],
    skema_bawaan: str,
    port_bawaan: dict,
    *,
    izinkan_kredensial_tertanam: bool = False,
) -> Tuple[str, str, int, str, str, str]:
    """Validasi URL dan kembalikan (skema, host, port, path_query, user_tertanam, sandi_tertanam)."""
    if not isinstance(teks, str) or not teks.strip():
        raise keamanan_url.URLTidakAman("Alamat kamera wajib diisi.")
    t = teks.strip()
    if len(t) > 512:
        raise keamanan_url.URLTidakAman("Alamat kamera terlalu panjang (maksimal 512 karakter).")
    if any(ord(c) < 33 or ord(c) == 127 for c in t):
        raise keamanan_url.URLTidakAman("Alamat kamera tidak boleh mengandung spasi atau karakter kontrol.")
    if "://" not in t:
        t = f"{skema_bawaan}://{t}"

    url_tanpa_auth, user_t, sandi_t = pisah_kredensial_url(t)
    if (user_t or sandi_t) and not izinkan_kredensial_tertanam:
        raise keamanan_url.URLTidakAman("Jangan menaruh username/password di dalam URL. Isi di kolom terpisah.")

    try:
        parsed = urlsplit(url_tanpa_auth)
    except ValueError as e:
        raise keamanan_url.URLTidakAman("Format alamat kamera tidak valid.") from e

    skema = (parsed.scheme or "").lower()
    if skema not in skema_izin:
        daftar = ", ".join(f"{s}://" for s in skema_izin)
        raise keamanan_url.URLTidakAman(f"Protokol tidak didukung. Gunakan {daftar}.")
    if "@" in parsed.netloc:
        raise keamanan_url.URLTidakAman("Format alamat otoritas tidak valid.")

    host = parsed.hostname
    if not host:
        raise keamanan_url.URLTidakAman("Alamat kamera tidak memuat IP atau nama host.")
    try:
        port = parsed.port
    except ValueError as e:
        raise keamanan_url.URLTidakAman("Nomor port pada alamat kamera tidak valid.") from e
    if port is None:
        port = port_bawaan.get(skema, 80)
    if not 1 <= port <= 65535:
        raise keamanan_url.URLTidakAman("Nomor port harus antara 1 dan 65535.")
    if port in keamanan_url.PORT_DILARANG:
        raise keamanan_url.URLTidakAman(f"Port {port} tidak diizinkan untuk akses kamera.")

    try:
        ipaddress.ip_address(host)
    except ValueError:
        if not keamanan_url.POLA_HOST.match(host):
            raise keamanan_url.URLTidakAman("Nama host atau IP kamera tidak valid.")

    path = parsed.path or ""
    if parsed.query:
        path = f"{path}?{parsed.query}"
    return skema, host.lower(), int(port), path, user_t, sandi_t


def validasi_host_port(
    host: str,
    port: int,
    skema: str,
    path: str = "",
    kebijakan: Optional[keamanan_url.KebijakanURL] = None,
) -> AlamatValid:
    """Validasi komponen host, port, dan IP terhadap kebijakan anti-SSRF."""
    host_bersih = (host or "").strip()
    if not host_bersih:
        raise keamanan_url.URLTidakAman("Alamat IP atau hostname perangkat wajib diisi.")
    if ":" in host_bersih and not host_bersih.startswith("["):
        host_fmt = f"[{host_bersih}]"
    else:
        host_fmt = host_bersih
    p = path or ""
    if p and not p.startswith("/"):
        p = "/" + p
    url = f"{skema}://{host_fmt}:{int(port)}{p}"
    return validasi_url_jaringan(url, (skema,), skema, {skema: int(port)}, kebijakan=kebijakan)


def validasi_url_jaringan(
    teks: str,
    skema_izin: Tuple[str, ...],
    skema_bawaan: str,
    port_bawaan: dict,
    *,
    kebijakan: Optional[keamanan_url.KebijakanURL] = None,
    izinkan_kredensial_tertanam: bool = False,
) -> AlamatValid:
    """Validasi sintaks URL, resolusi DNS, dan periksa seluruh IP terhadap kebijakan anti-SSRF."""
    skema, host, port, path, _, _ = _validasi_sintaks_umum(
        teks,
        skema_izin,
        skema_bawaan,
        port_bawaan,
        izinkan_kredensial_tertanam=izinkan_kredensial_tertanam,
    )
    keb = kebijakan or keamanan_url.kebijakan_saat_ini()
    try:
        info = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as e:
        raise keamanan_url.URLTidakAman("Perangkat tidak ditemukan. Periksa penulisan IP atau nama host.") from e

    ips = []
    for item in info:
        ip = item[4][0].split("%")[0]
        if ip not in ips:
            ips.append(ip)
    if not ips:
        raise keamanan_url.URLTidakAman("Perangkat tidak ditemukan. Periksa penulisan IP atau nama host.")
    for ip in ips:
        keamanan_url.periksa_ip(ip, port, keb)
    ips.sort(key=lambda s: ":" in s)
    return AlamatValid(skema=skema, host=host, port=port, path=path, ip_terpilih=ips[0])


def validasi_url_rtsp(teks: str, kebijakan: Optional[keamanan_url.KebijakanURL] = None) -> AlamatValid:
    return validasi_url_jaringan(
        teks,
        ("rtsp", "rtsps"),
        "rtsp",
        {"rtsp": 554, "rtsps": 322},
        kebijakan=kebijakan,
        izinkan_kredensial_tertanam=True,
    )


def validasi_url_http(teks: str, kebijakan: Optional[keamanan_url.KebijakanURL] = None) -> AlamatValid:
    return validasi_url_jaringan(
        teks,
        ("http", "https"),
        "http",
        {"http": 80, "https": 443},
        kebijakan=kebijakan,
        izinkan_kredensial_tertanam=False,
    )


def validasi_url_onvif(teks: str, kebijakan: Optional[keamanan_url.KebijakanURL] = None) -> AlamatValid:
    return validasi_url_jaringan(
        teks,
        ("http", "https"),
        "http",
        {"http": 80, "https": 443},
        kebijakan=kebijakan,
        izinkan_kredensial_tertanam=False,
    )
