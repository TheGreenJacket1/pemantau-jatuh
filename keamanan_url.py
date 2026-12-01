"""keamanan_url.py: validasi alamat kamera (anti-SSRF) dan pembaca kamera HTTP yang aman.

Ancaman yang dicegah (alamat kamera diisi pengguna lewat UI, lalu server yang melakukan koneksi):
- SSRF ke layanan internal: localhost, link-local (169.254.x.x termasuk metadata cloud), multicast, alamat khusus.
- Bentuk IP yang menyamar (desimal/heks/oktal, IPv4-mapped IPv6, 6to4/Teredo/NAT64): semua DIRESOLUSI lebih dulu
  lalu IP hasilnya yang diperiksa, bukan teks yang diketik.
- DNS rebinding: server menyambung ke IP yang BARU SAJA divalidasi, bukan me-resolve ulang nama host.
- Redirect ke alamat internal: redirect tidak pernah diikuti.
- Protokol aneh (file:, concat:, gopher:, HLS playlist yang menunjuk ke file lokal): alamat dari pengguna TIDAK
  diserahkan ke OpenCV/FFmpeg. Pembacaan MJPEG/JPEG dilakukan klien HTTP sendiri yang hanya bicara GET http(s).
- Penyalahgunaan sumber daya: batas waktu, batas ukuran frame, batas dimensi gambar.
Risiko sisa yang tidak bisa dihilangkan: di jaringan lokal yang diizinkan, pengguna masih bisa menguji apakah
sebuah IP:port membalas dengan gambar JPEG. Batasi dengan KAMERA_CIDR_IZIN bila perlu.
"""
import base64
import concurrent.futures
import http.client
import ipaddress
import logging
import re
import socket
import ssl
import threading
import time
from dataclasses import dataclass
from typing import Iterator, Optional, Tuple
from urllib.parse import urlsplit

import config

log = logging.getLogger("kamera")

MAKS_BYTE_FRAME = 4 * 1024 * 1024
MAKS_PIKSEL = 40_000_000
MAKS_SISI = 10_000
MIN_SISI = 16
TIMEOUT_BACA = 8.0
JEDA_DECODE_MIN = 1.0 / 20.0

# Port layanan internal yang lazim; kamera IP Webcam tidak memakainya.
PORT_DILARANG = frozenset({
    21, 22, 23, 25, 53, 110, 111, 135, 139, 143, 389, 445, 465, 514, 587, 636, 873, 993, 995, 1433, 1521, 2049,
    2375, 2376, 3306, 3389, 5432, 5900, 5984, 6379, 7001, 8500, 9042, 9200, 9300, 11211, 27017,
})
JARINGAN_PRIVAT = tuple(ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7"))
JARINGAN_CGNAT = ipaddress.ip_network("100.64.0.0/10")
JARINGAN_IPV6_TEREMBED = tuple(
    ipaddress.ip_network(n)
    for n in ("2002::/16", "2001::/32", "64:ff9b::/96", "64:ff9b:1::/48", "::/96", "::ffff:0:0:0/96", "fec0::/10", "100::/64")
)
POLA_HOST = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9\-.]{0,251}[A-Za-z0-9])?$")


class URLTidakAman(ValueError):
    """Alamat ditolak (tidak valid / tidak diizinkan). Pesannya aman ditampilkan ke pengguna."""


class GagalKamera(Exception):
    """Koneksi/pembacaan kamera gagal. Pesannya aman ditampilkan ke pengguna (tanpa detail internal)."""


class HalamanTidakAda(GagalKamera):
    """Kamera menjawab 404 (dipakai untuk beralih dari /video ke /shot.jpg)."""


@dataclass(frozen=True)
class KebijakanURL:
    izinkan_privat: bool = True
    izinkan_cgnat: bool = False
    cidr_izin: Tuple[str, ...] = ()
    port_aplikasi: int = 0
    ip_sendiri: frozenset = frozenset()


_cache_ip = {"t": 0.0, "v": frozenset()}


def _ip_sendiri() -> frozenset:
    if time.monotonic() - _cache_ip["t"] < 60 and _cache_ip["t"] > 0:
        return _cache_ip["v"]
    ips = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None):
            ips.add(info[4][0].split("%")[0])
    except OSError:
        pass
    host = str(getattr(config, "WEB_HOST", "") or "")
    if host and host not in ("0.0.0.0", "::"):
        ips.add(host)
    _cache_ip.update(t=time.monotonic(), v=frozenset(ips))
    return _cache_ip["v"]


def kebijakan_saat_ini() -> KebijakanURL:
    return KebijakanURL(
        izinkan_privat=bool(getattr(config, "KAMERA_IZINKAN_PRIVAT", True)),
        izinkan_cgnat=bool(getattr(config, "KAMERA_IZINKAN_CGNAT", False)),
        cidr_izin=tuple(getattr(config, "KAMERA_CIDR_IZIN", ()) or ()),
        port_aplikasi=int(getattr(config, "WEB_PORT", 0) or 0),
        ip_sendiri=_ip_sendiri(),
    )


@dataclass(frozen=True)
class AlamatKamera:
    skema: str
    host: str
    port: int

    @property
    def host_fmt(self) -> str:
        return f"[{self.host}]" if ":" in self.host else self.host

    @property
    def basis(self) -> str:
        return f"{self.skema}://{self.host_fmt}:{self.port}"

    @property
    def header_host(self) -> str:
        return f"{self.host_fmt}:{self.port}"


def urai_url(teks) -> AlamatKamera:
    """Urai dan validasi SINTAKS alamat. Path/query/fragment dibuang: hanya skema, host, dan port yang dipakai."""
    if not isinstance(teks, str) or not teks.strip():
        raise URLTidakAman("Alamat kamera wajib diisi.")
    t = teks.strip()
    if len(t) > 300:
        raise URLTidakAman("Alamat terlalu panjang.")
    if any(ord(c) < 33 or ord(c) == 127 for c in t):
        raise URLTidakAman("Alamat mengandung spasi atau karakter kontrol.")
    if "://" not in t:
        t = "http://" + t
    try:
        p = urlsplit(t)
        skema = p.scheme.lower()
        if skema not in ("http", "https"):
            raise URLTidakAman("Hanya alamat http:// atau https:// yang diizinkan.")
        if p.username or p.password or "@" in p.netloc:
            raise URLTidakAman("Jangan menaruh nama pengguna/kata sandi di dalam alamat. Isi di kolom terpisah.")
        host = p.hostname
        port = p.port
    except ValueError:
        raise URLTidakAman("Format alamat tidak valid.")
    if not host:
        raise URLTidakAman("Alamat tidak memuat nama host atau IP.")
    if port is None:
        port = 443 if skema == "https" else 80
    if not 1 <= port <= 65535:
        raise URLTidakAman("Nomor port tidak valid.")
    if port in PORT_DILARANG:
        raise URLTidakAman(f"Port {port} tidak diizinkan untuk kamera. IP Webcam bawaan memakai port 8080.")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if not POLA_HOST.match(host):
            raise URLTidakAman("Nama host tidak valid.")
    return AlamatKamera(skema, host.lower(), port)


def periksa_ip(ip_str: str, port: int, kebijakan: KebijakanURL) -> None:
    try:
        ip = ipaddress.ip_address(str(ip_str).split("%")[0])
    except ValueError:
        raise URLTidakAman("Alamat IP tidak valid.")
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
        raise URLTidakAman("Alamat jaringan khusus (localhost, link-local, multicast, dsb.) tidak diizinkan untuk kamera.")
    if ip.version == 6 and any(ip in n for n in JARINGAN_IPV6_TEREMBED):
        raise URLTidakAman("Alamat IPv6 khusus/transisi (6to4/Teredo/NAT64/site-local) tidak diizinkan.")
    if ip in JARINGAN_CGNAT:
        if not kebijakan.izinkan_cgnat:
            raise URLTidakAman("Alamat jaringan 100.64.0.0/10 (CGNAT/Tailscale) tidak diizinkan oleh pengaturan server.")
    elif any(ip in n for n in JARINGAN_PRIVAT):
        if not kebijakan.izinkan_privat:
            raise URLTidakAman("Alamat jaringan lokal tidak diizinkan oleh pengaturan server ini.")
    elif not ip.is_global:
        raise URLTidakAman("Alamat ini bukan alamat internet publik yang valid.")
    if kebijakan.cidr_izin:
        try:
            jaringan = [ipaddress.ip_network(c, strict=False) for c in kebijakan.cidr_izin]
        except ValueError:
            raise URLTidakAman("Pengaturan KAMERA_CIDR_IZIN di server tidak valid. Hubungi administrator.")
        if not any(ip in n for n in jaringan):
            raise URLTidakAman("Alamat di luar jaringan yang diizinkan administrator untuk kamera.")
    if port == kebijakan.port_aplikasi and str(ip) in kebijakan.ip_sendiri:
        raise URLTidakAman("Alamat ini adalah aplikasi Pemantau Jatuh sendiri, bukan kamera.")


def resolusi_aman(alamat: AlamatKamera, kebijakan: Optional[KebijakanURL] = None) -> str:
    """Resolusi nama host, periksa SEMUA IP hasilnya, kembalikan satu IP yang aman untuk disambungi."""
    kebijakan = kebijakan or kebijakan_saat_ini()
    try:
        info = socket.getaddrinfo(alamat.host, alamat.port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        raise URLTidakAman("Alamat tidak ditemukan. Periksa penulisan IP/nama host.")
    ips = []
    for i in info:
        ip = i[4][0].split("%")[0]
        if ip not in ips:
            ips.append(ip)
    if not ips:
        raise URLTidakAman("Alamat tidak ditemukan. Periksa penulisan IP/nama host.")
    for ip in ips:
        periksa_ip(ip, alamat.port, kebijakan)
    ips.sort(key=lambda s: ":" in s)
    return ips[0]


def validasi_alamat(teks, kebijakan: Optional[KebijakanURL] = None) -> AlamatKamera:
    """Sintaks + resolusi + kebijakan IP. Dipakai saat menyimpan dan menguji alamat."""
    alamat = urai_url(teks)
    resolusi_aman(alamat, kebijakan)
    return alamat


def deteksi_kamera_otomatis(port: int = 8080, user=None, sandi=None, kebijakan=None) -> str:
    """Cari IP Webcam pada subnet IPv4 lokal /24 dan kembalikan URL yang terbukti mengirim JPEG."""
    kebijakan = kebijakan or kebijakan_saat_ini()
    lokal = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET, socket.SOCK_STREAM):
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private and not ip.is_loopback and not ip.is_link_local:
                lokal.add(ip)
    except OSError:
        pass
    probe = None
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.connect(("192.0.2.1", 9))
        ip = ipaddress.ip_address(probe.getsockname()[0])
        if ip.is_private:
            lokal.add(ip)
    except OSError:
        pass
    finally:
        if probe is not None:
            try:
                probe.close()
            except OSError:
                pass
    jaringan = set()
    for ip in lokal:
        jaringan.add(ipaddress.ip_network(f"{ip}/24", strict=False))
    kandidat = sorted({str(host) for net in jaringan for host in net.hosts() if host not in lokal})
    if not kandidat:
        raise GagalKamera("Jaringan Wi-Fi lokal tidak terdeteksi. Pastikan komputer terhubung ke Wi-Fi.")

    stop_event = threading.Event()

    def uji(host):
        if stop_event.is_set():
            return None
        teks = f"http://{host}:{int(port)}"
        try:
            alamat = validasi_alamat(teks, kebijakan)
            conn, resp = buka_aman(alamat, "/shot.jpg", user=user, sandi=sandi,
                                   kebijakan=kebijakan, timeout=1.5)
            try:
                if not (resp.getheader("Content-Type") or "").lower().startswith("image/jpeg"):
                    return None
                data = resp.read(MAKS_BYTE_FRAME + 1)
                validasi_jpeg(data)
                return alamat.basis
            finally:
                conn.close()
        except (URLTidakAman, GagalKamera, OSError, http.client.HTTPException, ValueError):
            return None

    with concurrent.futures.ThreadPoolExecutor(max_workers=48) as pool:
        futures = [pool.submit(uji, h) for h in kandidat]
        try:
            for fut in concurrent.futures.as_completed(futures):
                hasil = fut.result()
                if hasil:
                    stop_event.set()
                    return hasil
        finally:
            stop_event.set()
            for fut in futures:
                fut.cancel()
    raise GagalKamera("IP Webcam tidak ditemukan. Pastikan server IP Webcam aktif, satu jaringan Wi-Fi, dan port kamera benar.")


# ----------------------------------------------------------------------------
# Klien HTTP aman
# ----------------------------------------------------------------------------
class _SambunganHTTP(http.client.HTTPConnection):
    """Menyambung ke IP yang sudah divalidasi (host = IP), jadi tidak ada resolusi DNS kedua (anti rebinding)."""


class _SambunganHTTPS(http.client.HTTPSConnection):
    def __init__(self, ip: str, alamat: AlamatKamera, timeout: float):
        super().__init__(ip, alamat.port, timeout=timeout, context=ssl.create_default_context())
        self._ip, self._nama = ip, alamat.host

    def connect(self):
        sock = socket.create_connection((self._ip, self.port), self.timeout)
        try:
            self.sock = self._context.wrap_socket(sock, server_hostname=self._nama)
        except Exception:
            sock.close()
            raise


def buka_aman(alamat: AlamatKamera, path: str, *, user: Optional[str] = None, sandi: Optional[str] = None,
              kebijakan: Optional[KebijakanURL] = None, timeout: float = TIMEOUT_BACA):
    """GET path ke kamera. Return (koneksi, respons) berstatus 200. Redirect TIDAK diikuti. Pemanggil menutup koneksi."""
    ip = resolusi_aman(alamat, kebijakan)
    if alamat.skema == "https":
        conn = _SambunganHTTPS(ip, alamat, timeout)
    else:
        conn = _SambunganHTTP(ip, alamat.port, timeout=timeout)
    headers = {"Host": alamat.header_host, "User-Agent": "PemantauJatuh/1.0",
               "Accept": "image/jpeg, multipart/x-mixed-replace;q=0.9, */*;q=0.1", "Connection": "close"}
    if user or sandi:
        headers["Authorization"] = "Basic " + base64.b64encode(f"{user or ''}:{sandi or ''}".encode("utf-8")).decode("ascii")
    try:
        conn.request("GET", path, headers=headers)
        resp = conn.getresponse()
    except (socket.timeout, TimeoutError):
        conn.close()
        raise GagalKamera("Kamera tidak menjawab (timeout). Pastikan HP dan komputer satu Wi-Fi dan IP Webcam sedang berjalan.")
    except ConnectionRefusedError:
        conn.close()
        raise GagalKamera("Koneksi ditolak. Periksa nomor port dan pastikan server IP Webcam sudah dimulai.")
    except ssl.SSLError:
        conn.close()
        raise GagalKamera("Sertifikat HTTPS kamera tidak dapat diverifikasi. Untuk IP Webcam di Wi-Fi rumah, pakai http://.")
    except http.client.HTTPException:
        conn.close()
        raise GagalKamera("Alamat ini menjawab, tetapi bukan dengan protokol HTTP yang valid.")
    except OSError:
        conn.close()
        raise GagalKamera("Tidak bisa tersambung ke alamat itu. Periksa IP, port, dan jaringan.")
    st = resp.status
    if st in (301, 302, 303, 307, 308):
        conn.close()
        raise GagalKamera("Alamat mengalihkan (redirect) ke tempat lain. Demi keamanan redirect tidak diikuti; pakai alamat akhir kamera.")
    if st in (401, 403):
        conn.close()
        raise GagalKamera("Kamera menolak akses: nama pengguna/kata sandi kamera kosong atau salah.")
    if st == 404:
        conn.close()
        raise HalamanTidakAda("Halaman kamera tidak ditemukan di alamat ini.")
    if st != 200:
        conn.close()
        raise GagalKamera(f"Alamat ini membalas status {st}, bukan seperti kamera IP Webcam.")
    return conn, resp


def dimensi_jpeg(data: bytes) -> Optional[Tuple[int, int]]:
    """Baca lebar/tinggi dari header JPEG tanpa mendekode (cegah decompression bomb)."""
    i, n = 2, len(data)
    while i + 1 < n:
        if data[i] != 0xFF:
            i += 1
            continue
        m = data[i + 1]
        if m == 0xFF:
            i += 1
            continue
        if m in (0xD8, 0x01) or 0xD0 <= m <= 0xD7:
            i += 2
            continue
        if m in (0xD9, 0xDA):
            return None
        if i + 4 > n:
            return None
        if m in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            if i + 9 > n:
                return None
            return (data[i + 7] << 8) | data[i + 8], (data[i + 5] << 8) | data[i + 6]
        seg = (data[i + 2] << 8) | data[i + 3]
        if seg < 2:
            return None
        i += 2 + seg
    return None


def validasi_jpeg(data: bytes) -> bytes:
    if not data or data[:3] != b"\xff\xd8\xff" or len(data) > MAKS_BYTE_FRAME:
        raise GagalKamera("Alamat ini menjawab, tetapi isinya bukan gambar JPEG dari kamera.")
    d = dimensi_jpeg(data)
    if d is None or not (MIN_SISI <= d[0] <= MAKS_SISI and MIN_SISI <= d[1] <= MAKS_SISI) or d[0] * d[1] > MAKS_PIKSEL:
        raise GagalKamera("Gambar dari alamat ini tidak valid atau ukurannya tidak wajar.")
    return data


def dekode_jpeg(data: bytes):
    import cv2
    import numpy as np
    return cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)


def baca_snapshot(alamat: AlamatKamera, *, user=None, sandi=None, kebijakan=None) -> bytes:
    conn, resp = buka_aman(alamat, "/shot.jpg", user=user, sandi=sandi, kebijakan=kebijakan)
    try:
        if not (resp.getheader("Content-Type") or "").lower().startswith("image/jpeg"):
            raise GagalKamera("Alamat ini menjawab, tetapi bukan kamera IP Webcam (balasannya bukan gambar JPEG).")
        panjang = resp.getheader("Content-Length")
        if panjang and panjang.isdigit() and int(panjang) > MAKS_BYTE_FRAME:
            raise GagalKamera("Gambar dari alamat ini terlalu besar untuk kamera.")
        try:
            data = resp.read(MAKS_BYTE_FRAME + 1)
        except (OSError, http.client.HTTPException):
            raise GagalKamera("Pembacaan gambar dari kamera terputus.")
    finally:
        conn.close()
    return validasi_jpeg(data)


def _cari_akhir_jpeg(buf: bytearray, mulai: int) -> Optional[int]:
    """Temukan akhir frame JPEG (setelah EOI 0xFFD9) sambil melewati segmen metadata (mis. thumbnail EXIF)."""
    n = len(buf)
    pos = mulai + 2
    while pos + 1 < n:
        if buf[pos] != 0xFF:
            pos += 1
            continue
        m = buf[pos + 1]
        if m == 0xFF:
            pos += 1
            continue
        if m in (0x00, 0x01, 0xD8) or 0xD0 <= m <= 0xD7:
            pos += 2
            continue
        if m == 0xD9:
            return pos + 2
        if pos + 4 > n:
            return None
        seg = (buf[pos + 2] << 8) | buf[pos + 3]
        if seg < 2:
            break
        if m == 0xDA:  # SOS: data scan dimulai setelah header SOS
            scan_start = pos + 2 + seg
            if scan_start > n:
                return None
            b = buf.find(b"\xff\xd9", scan_start)
            return None if b < 0 else b + 2
        pos += 2 + seg
    if pos + 1 >= n:
        return None
    b = buf.find(b"\xff\xd9", mulai + 2)
    return None if b < 0 else b + 2


def iter_mjpeg(resp, maks: int = MAKS_BYTE_FRAME) -> Iterator[bytes]:
    """Hasilkan frame JPEG satu per satu dari aliran MJPEG (multipart) dengan memindai struktur JPEG."""
    buf = bytearray()
    while True:
        potongan = resp.read1(65536)
        if not potongan:
            return
        buf += potongan
        while True:
            a = buf.find(b"\xff\xd8\xff")
            if a < 0:
                if len(buf) > 4:
                    del buf[:-2]
                break
            if a > 0:
                del buf[:a]
                a = 0
            akhir = _cari_akhir_jpeg(buf, 0)
            if akhir is None:
                if len(buf) > maks:
                    raise GagalKamera("Aliran kamera tidak valid (frame terlalu besar).")
                break
            frame = bytes(buf[:akhir])
            del buf[:akhir]
            yield frame


def _tipe_stream(resp) -> str:
    t = (resp.getheader("Content-Type") or "").lower()
    if t.startswith("multipart/x-mixed-replace"):
        return "mjpeg"
    if t.startswith("image/jpeg"):
        return "jpeg"
    return "lain"


def baca_frame_video(alamat: AlamatKamera, *, user=None, sandi=None, kebijakan=None) -> bytes:
    """Ambil satu frame dari /video (dipakai bila /shot.jpg tidak ada)."""
    conn, resp = buka_aman(alamat, "/video", user=user, sandi=sandi, kebijakan=kebijakan)
    try:
        if _tipe_stream(resp) != "mjpeg":
            raise GagalKamera("Alamat ini menjawab, tetapi bukan aliran video kamera IP Webcam.")
        try:
            for jpg in iter_mjpeg(resp):
                return validasi_jpeg(jpg)
        except (OSError, http.client.HTTPException):
            raise GagalKamera("Aliran video kamera terputus sebelum ada gambar.")
    finally:
        conn.close()
    raise GagalKamera("Tidak ada gambar yang diterima dari kamera.")


# ----------------------------------------------------------------------------
# Sumber video aman (antarmuka sama dengan main.SumberVideo)
# ----------------------------------------------------------------------------
class SumberKameraAman:
    mode_file = False
    selesai = False

    def __init__(self, alamat: AlamatKamera, user: Optional[str] = None, sandi: Optional[str] = None,
                 kebijakan_fn=kebijakan_saat_ini, pencari_alamat=None, on_alamat=None):
        self.alamat, self._user, self._sandi, self._kebijakan_fn = alamat, user, sandi, kebijakan_fn
        self._pencari_alamat, self._on_alamat = pencari_alamat, on_alamat
        self._waktu_pencarian = 0.0
        self._frame = None
        self._id = 0
        self._waktu_frame: Optional[float] = None
        self._kunci = threading.Lock()
        self._berjalan = False
        self._thread: Optional[threading.Thread] = None
        self._koneksi = None
        self.pesan_galat = ""

    # --- kendali ---
    def mulai(self) -> None:
        self._berjalan = True
        self._thread = threading.Thread(target=self._loop, name="pembaca-kamera-aman", daemon=True)
        self._thread.start()

    def hentikan(self) -> None:
        self._berjalan = False
        with self._kunci:
            c = self._koneksi
        if c is not None:
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    # --- akses ---
    def ambil_frame(self):
        with self._kunci:
            return self._frame, self._id

    def umur_frame(self) -> float:
        with self._kunci:
            wf = self._waktu_frame
        if wf is None:
            return float("inf")
        return time.monotonic() - wf

    def status_koneksi(self) -> str:
        with self._kunci:
            wf = self._waktu_frame
            galat = self.pesan_galat
        if wf is not None and (time.monotonic() - wf) <= 2.0:
            return "TERHUBUNG"
        return f"MENYAMBUNG ULANG: {galat}"[:90] if galat else "MENYAMBUNG ULANG"

    def terhubung(self) -> bool:
        return self.umur_frame() <= 2.0

    # --- internal ---
    def _cari_alamat_baru(self) -> None:
        if not self._pencari_alamat or time.monotonic() - self._waktu_pencarian < 30.0:
            return
        self._waktu_pencarian = time.monotonic()
        try:
            teks = self._pencari_alamat()
            alamat = validasi_alamat(teks, self._kebijakan_fn())
            if alamat.basis != self.alamat.basis:
                lama = self.alamat.basis
                self.alamat = alamat
                log.info("Alamat kamera berubah otomatis: %s -> %s", lama, alamat.basis)
                if self._on_alamat:
                    self._on_alamat(alamat.basis)
        except (URLTidakAman, GagalKamera, OSError) as e:
            log.info("Pencarian ulang kamera belum menemukan perangkat: %s", e)

    def _tidur(self, detik: float) -> None:
        akhir = time.monotonic() + detik
        while self._berjalan and time.monotonic() < akhir:
            time.sleep(0.1)

    def _pasang(self, jpg: bytes) -> None:
        arr = dekode_jpeg(validasi_jpeg(jpg))
        if arr is None:
            return
        with self._kunci:
            self._frame = arr
            self._id += 1
            self._waktu_frame = time.monotonic()
            self.pesan_galat = ""

    def _alirkan_video(self) -> None:
        conn, resp = buka_aman(self.alamat, "/video", user=self._user, sandi=self._sandi,
                               kebijakan=self._kebijakan_fn())
        with self._kunci:
            self._koneksi = conn
        try:
            tipe = _tipe_stream(resp)
            if tipe != "mjpeg":
                raise HalamanTidakAda("bukan aliran MJPEG")
            terakhir = 0.0
            try:
                for jpg in iter_mjpeg(resp):
                    if not self._berjalan:
                        return
                    t = time.monotonic()
                    if t - terakhir < JEDA_DECODE_MIN:
                        continue
                    terakhir = t
                    try:
                        self._pasang(jpg)
                    except GagalKamera:
                        continue
            except (OSError, http.client.HTTPException):
                raise GagalKamera("Aliran video kamera terputus.")
        finally:
            conn.close()
            with self._kunci:
                self._koneksi = None

    def _polling_snapshot(self) -> None:
        gagal = 0
        while self._berjalan and gagal < 5:
            try:
                self._pasang(baca_snapshot(self.alamat, user=self._user, sandi=self._sandi,
                                           kebijakan=self._kebijakan_fn()))
                gagal = 0
            except HalamanTidakAda:
                raise
            except GagalKamera as g:
                gagal += 1
                self.pesan_galat = str(g)
            self._tidur(0.12)

    def _loop(self) -> None:
        mode = "video"
        while self._berjalan:
            try:
                if mode == "video":
                    self._alirkan_video()
                else:
                    self._polling_snapshot()
                self._tidur(1.0)
            except HalamanTidakAda:
                if mode == "video":
                    mode = "snapshot"
                    log.info("Kamera tidak punya /video; beralih ke /shot.jpg.")
                    continue
                self.pesan_galat = "Kamera tidak punya /video maupun /shot.jpg"
                self._tidur(config_jeda())
            except URLTidakAman as g:
                self.pesan_galat = str(g)
                log.warning("Alamat kamera ditolak kebijakan keamanan: %s", g)
                self._tidur(30.0)
            except GagalKamera as g:
                self.pesan_galat = str(g)
                self._cari_alamat_baru()
                self._tidur(config_jeda())
            except Exception:  # noqa: BLE001
                log.exception("Galat tak terduga pada pembaca kamera")
                self.pesan_galat = "Galat tak terduga pada pembaca kamera"
                self._tidur(config_jeda())


def config_jeda() -> float:
    return float(getattr(config, "JEDA_RECONNECT", 3.0))
