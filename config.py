"""
config.py
=========
Konfigurasi terpusat untuk Smart Fall Detection.

Isi file ini terdiri dari dua bagian:
1. Pengaturan yang dibaca dari file ".env" (sumber kamera, token Telegram, dll).
2. Parameter kalibrasi deteksi jatuh. Nilai bawaan adalah titik awal yang masuk akal,
   bukan nilai pasti. Sesuaikan dengan ruangan dan posisi kamera Anda (lihat README).

Penting: file ini harus di-import SEBELUM "import cv2" di program lain, karena di sini
OpenCV diatur agar membaca RTSP lewat TCP (lebih stabil di Wi-Fi daripada UDP).
"""

import os
import re
from pathlib import Path

# Paksa RTSP lewat TCP supaya gambar tidak pecah/putus-putus di jaringan Wi-Fi.
# setdefault: jika Anda sudah mengisi variabel ini sendiri, nilai Anda tidak ditimpa.
os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")

from dotenv import load_dotenv  # noqa: E402

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


# ----------------------------------------------------------------------------
# Fungsi bantu pembaca environment (tidak crash jika nilai salah ketik)
# ----------------------------------------------------------------------------
def _baca_float(nama: str, bawaan: float) -> float:
    nilai = os.getenv(nama)
    if nilai is None or nilai.strip() == "":
        return bawaan
    try:
        return float(nilai.strip().replace(",", "."))
    except ValueError:
        print(f"[PERINGATAN] Nilai {nama}='{nilai}' bukan angka. Memakai nilai bawaan {bawaan}.")
        return bawaan


def _baca_int(nama: str, bawaan: int) -> int:
    return int(round(_baca_float(nama, float(bawaan))))


def parse_sumber(mentah: str):
    """Ubah teks sumber video menjadi angka (webcam) atau teks (RTSP / file)."""
    mentah = (mentah or "").strip().strip('"').strip("'")
    if mentah == "":
        return 0
    if mentah.isdigit():
        return int(mentah)
    return mentah


def sembunyikan_kredensial(sumber) -> str:
    """Sensor user:password pada URL agar aman ditampilkan di terminal."""
    teks = str(sumber)
    return re.sub(r"(://[^:/@\s]+):[^@/\s]+@", r"\1:****@", teks)


# ----------------------------------------------------------------------------
# 1. PENGATURAN DARI .env
# ----------------------------------------------------------------------------
# Sumber video: URL RTSP, angka webcam (0), atau path file .mp4
VIDEO_SOURCE = parse_sumber(os.getenv("VIDEO_SOURCE", "0"))

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()

# Nama lokasi yang muncul di pesan Telegram
NAMA_LOKASI = os.getenv("NAMA_LOKASI", "Ruang Utama").strip() or "Ruang Utama"


def telegram_siap() -> bool:
    """True jika token dan chat ID sudah diisi dengan nilai sungguhan (bukan template)."""
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return False
    if TELEGRAM_BOT_TOKEN.lower().startswith("isi") or TELEGRAM_CHAT_ID.lower().startswith("isi"):
        return False
    return ":" in TELEGRAM_BOT_TOKEN


# ----------------------------------------------------------------------------
# 2. PARAMETER KALIBRASI DETEKSI
# ----------------------------------------------------------------------------

# --- Stream video ---------------------------------------------------------
# Lebar frame setelah di-resize (tinggi mengikuti proporsi). Lebih kecil = lebih ringan.
LEBAR_FRAME = _baca_int("LEBAR_FRAME", 640)

# Jeda sebelum mencoba menyambung ulang saat stream putus (detik).
JEDA_RECONNECT = 3.0

# Jika tidak ada frame baru selama batas ini, stream dianggap putus lalu disambung ulang (detik).
BATAS_TANPA_FRAME = 5.0

# Ulangi video dari awal saat file .mp4 selesai (berguna untuk demo).
ULANG_FILE_VIDEO = True

# --- MediaPipe Pose (Multi-Person) ----------------------------------------
# 0 = lite (paling ringan), 1 = full (seimbang, disarankan), 2 = heavy (paling akurat)
MODEL_COMPLEXITY = 1
MAKS_ORANG = _baca_int("MAKS_ORANG", 5)  # jumlah maksimal orang yang dipantau bersamaan
FOLDER_MODEL = BASE_DIR / "models"       # folder penyimpanan file model .task
MIN_DETECTION_CONF = 0.5   # keyakinan minimal saat pertama kali menemukan orang
MIN_TRACKING_CONF = 0.5    # keyakinan minimal saat melacak orang antar-frame

# Titik tubuh dengan visibilitas di bawah angka ini diabaikan.
VISIBILITAS_TITIK = 0.5    # untuk bahu, pinggul, dan titik gerak
VISIBILITAS_KOTAK = 0.3    # untuk menghitung bounding box (lebih longgar)

# --- Penentuan postur: berdiri/duduk tegak vs terbaring --------------------
# Sudut garis tengah tubuh (bahu ke pinggul) terhadap garis vertikal, dalam derajat.
# 0 = tegak lurus, 90 = mendatar. Jika sudut >= nilai ini, postur dianggap terbaring.
# Naikkan jika orang yang membungkuk sering dianggap terbaring.
SUDUT_HORIZONTAL = 55.0

# Rasio lebar / tinggi bounding box tubuh. Tubuh berdiri biasanya < 0.8, terbaring > 1.
# Rasio ini hanya dipakai bersama sudut minimal di bawah.
RASIO_ASPEK_HORIZONTAL = 1.25
SUDUT_MINIMAL_UNTUK_ASPEK = 30.0

# --- Penurunan mendadak (sudden drop) --------------------------------------
# Jendela waktu untuk mengukur penurunan titik tengah torso (detik). Sesuai spesifikasi < 1 detik.
JENDELA_PENURUNAN = 1.0

# Ambang penurunan vertikal titik tengah torso dalam jendela di atas, dihitung sebagai
# FRAKSI TINGGI TUBUH acuan (bukan piksel, jadi tidak tergantung jarak kamera).
# Contoh: 0.30 berarti torso turun sedikitnya 30% tinggi tubuh dalam 1 detik.
# Turunkan jika jatuh asli tidak terdeteksi, naikkan jika duduk cepat sering dianggap jatuh.
AMBANG_PENURUNAN = 0.30

# Setelah penurunan mendadak terdeteksi, postur terbaring harus muncul dalam waktu ini
# (detik) agar dihitung sebagai indikasi jatuh.
MASA_BERLAKU_PENURUNAN = 2.0

# Bukti cadangan: dari postur tegak (torso < 30 derajat) menjadi terbaring dalam waktu ini (detik),
# sambil torso turun minimal setengah AMBANG_PENURUNAN, juga dihitung sebagai indikasi jatuh.
# Menangkap jatuh yang lambat atau saat pose sempat hilang di tengah jatuh. Rebahan pelan butuh waktu lebih lama.
JENDELA_TRANSISI_JATUH = 1.0

# --- Validasi kondisi diam (inactivity timer) ------------------------------
# Lama menunggu dalam kondisi terbaring diam sebelum status menjadi JATUH TERDETEKSI (detik).
DURASI_TIMER_DIAM = _baca_float("DURASI_TIMER_DIAM", 5.0)

# Dianggap bergerak aktif jika kecepatan sendi (rata-rata 3 sendi tercepat) melebihi
# ambang ini, dalam satuan "tinggi tubuh per detik". Turunkan agar lebih peka terhadap gerakan.
AMBANG_GERAK = 0.25

# Gerakan aktif yang terakumulasi selama durasi ini (detik) mengulang timer diam dari awal.
# (Peringatan hanya dibatalkan bila orang kembali tegak, lihat DURASI_BANGUN_BATAL.)
DURASI_GERAK_BATAL = 0.6

# Abaikan gerakan pada sekian detik pertama validasi, karena guncangan saat benturan
# bukan tanda orang sudah pulih.
JEDA_ABAIKAN_GERAK = 1.0

# Jika orang BERDIRI lagi terus-menerus selama durasi ini (detik), validasi dibatalkan.
# Setengah duduk, duduk di lantai, atau meringkuk tidak dihitung sebagai bangun.
DURASI_BANGUN_BATAL = 1.5

# Jika setelah jatuh orang tidak juga berdiri selama durasi ini (detik), status menjadi JATUH
# walaupun ia terus bergerak (meronta, memegang bagian tubuh yang sakit). 0 = matikan.
DURASI_MAKS_TIDAK_BANGUN = _baca_float("DURASI_MAKS_TIDAK_BANGUN", 20.0)

# Setelah status JATUH, jika orang BERDIRI terus-menerus selama durasi ini (detik),
# status kembali AMAN secara otomatis. Tombol 'r' tetap bisa dipakai kapan saja.
DURASI_PULIH_OTOMATIS = 3.0

# Jika orang tidak terdeteksi selama batas ini (detik), dianggap meninggalkan area.
# Saat validasi atau status JATUH, peringatan tetap dipertahankan (korban bisa tertutup perabot).
BATAS_POSE_HILANG = 3.0

# --- Notifikasi -------------------------------------------------------------
# Jeda minimal antara dua notifikasi Telegram (detik) agar tidak spam.
COOLDOWN_NOTIFIKASI = _baca_float("COOLDOWN_NOTIFIKASI", 30.0)

# Folder penyimpanan foto bukti kejadian.
FOLDER_CAPTURE = BASE_DIR / "captures"

# --- Tampilan ---------------------------------------------------------------
NAMA_JENDELA = "Smart Fall Detection"
TAMPILKAN_SKELETON = True


# ----------------------------------------------------------------------------
# 3. MODE WEB (server.py)
# ----------------------------------------------------------------------------
# 127.0.0.1 = hanya bisa dibuka dari komputer ini. Isi 0.0.0.0 di .env agar bisa dibuka dari HP/laptop lain.
WEB_HOST = os.getenv("WEB_HOST", "127.0.0.1").strip() or "127.0.0.1"
# PORT disediakan otomatis oleh sebagian layanan hosting (mis. Render).
WEB_PORT = _baca_int("PORT", _baca_int("WEB_PORT", 8000))
ENABLE_LEGACY_MONITOR = os.getenv("ENABLE_LEGACY_MONITOR", "1").strip().lower() not in ("0", "false", "no")
FORWARDED_ALLOW_IPS = os.getenv("FORWARDED_ALLOW_IPS", "127.0.0.1").strip() or "127.0.0.1"
ALLOWED_HOSTS = tuple(x.strip() for x in os.getenv("ALLOWED_HOSTS", "*").split(",") if x.strip()) or ("*",)
# Kata sandi web. Wajib (min. 10 karakter) bila WEB_HOST bukan 127.0.0.1. Jika kosong dibuat acak saat start.
WEB_TOKEN = os.getenv("WEB_TOKEN", "").strip()

FOLDER_DATA = Path(os.getenv("DATA_DIR", str(BASE_DIR / "data"))).expanduser().resolve()
FILE_DB = FOLDER_DATA / "kejadian.db"
FILE_PENGATURAN = FOLDER_DATA / "pengaturan.json"
FILE_VERIFIER = FOLDER_MODEL / "verifier.joblib"

KUALITAS_STREAM = 75
FPS_STREAM_MAKS = 15
DURASI_JEJAK = 10.0

TELEGRAM_PERINTAH_AKTIF = os.getenv("TELEGRAM_PERINTAH_AKTIF", "1").strip() not in ("0", "false", "False")

# 0 = verifier hanya menampilkan skor. Notifikasi TIDAK PERNAH diblokir verifier.
VERIFIER_AMBANG = _baca_float("VERIFIER_AMBANG", 0.0)

# Hapus foto bukti yang lebih tua dari sekian hari (0 = tidak pernah).
RETENSI_FOTO_HARI = _baca_int("RETENSI_FOTO_HARI", 0)


# ----------------------------------------------------------------------------
# 4. PENGAWAS SISTEM
# ----------------------------------------------------------------------------
# Kirim peringatan Telegram bila kamera/mesin mati lebih lama dari ini (detik). Sistem yang diam-diam mati
# adalah risiko terbesar aplikasi keselamatan.
PENGAWAS_BATAS_DETIK = _baca_int("PENGAWAS_BATAS_DETIK", 60)
# Pesan "sistem aktif" berkala ke Telegram, dalam jam (0 = mati).
HEARTBEAT_JAM = _baca_int("HEARTBEAT_JAM", 0)
# Berkas log (diputar otomatis).
FILE_LOG = FOLDER_DATA / "deteksi.log"


# ----------------------------------------------------------------------------
# 5. MULTI-PENGGUNA & KEAMANAN KAMERA
# ----------------------------------------------------------------------------
# Jumlah maksimum mesin deteksi (satu per pengguna) yang berjalan bersamaan. Tiap mesin memuat MediaPipe dan
# membaca satu stream, jadi ini membatasi beban CPU/RAM.
MAKS_MESIN = _baca_int("MAKS_MESIN", 3)

# Kebijakan alamat kamera yang boleh diisi pengguna lewat UI (anti-SSRF).
# IP Webcam biasanya di jaringan lokal (192.168.x.x), jadi alamat privat RFC1918 diizinkan secara bawaan.
# Loopback, link-local (169.254.x.x termasuk metadata cloud), multicast dan alamat khusus SELALU diblokir.
# Isi "0" bila aplikasi ini dihosting publik dan kamera hanya boleh berupa alamat internet publik.
KAMERA_IZINKAN_PRIVAT = os.getenv("KAMERA_IZINKAN_PRIVAT", "1").strip() not in ("0", "false", "False")
# 100.64.0.0/10 dipakai Tailscale/CGNAT. Bawaan: diblokir.
KAMERA_IZINKAN_CGNAT = os.getenv("KAMERA_IZINKAN_CGNAT", "0").strip() in ("1", "true", "True")
# Opsional: batasi kamera hanya pada jaringan tertentu, mis. "192.168.1.0/24,10.0.5.0/24". Kosong = tanpa batas tambahan.
KAMERA_CIDR_IZIN = tuple(x.strip() for x in os.getenv("KAMERA_CIDR_IZIN", "").split(",") if x.strip())

# Kunci enkripsi kredensial (token Telegram, kata sandi kamera) di database. Kosong = dibuat otomatis dan disimpan
# di FILE_KUNCI. CADANGKAN file itu: tanpanya kredensial tersimpan tidak bisa dibaca lagi.
KUNCI_ENKRIPSI = os.getenv("KUNCI_ENKRIPSI", "").strip()
FILE_KUNCI = FOLDER_DATA / "kunci.key"

# Konfigurasi terisolasi per thread untuk setiap mesin deteksi akun.
import contextvars as _contextvars
import sys as _sys
import types as _types

_OVERRIDE_CONTEXT = _contextvars.ContextVar("pemantau_config_override", default=None)

def gunakan_override(nilai):
    return _OVERRIDE_CONTEXT.set(nilai)

def pulihkan_override(token):
    _OVERRIDE_CONTEXT.reset(token)

def salin_konfigurasi():
    return {k: v for k, v in globals().copy().items() if k.isupper() and not k.startswith("_")}

class _ConfigModule(_types.ModuleType):
    def __getattribute__(self, nama):
        if not nama.startswith("_"):
            konteks = _types.ModuleType.__getattribute__(self, "_OVERRIDE_CONTEXT").get()
            if konteks is not None and nama in konteks:
                return konteks[nama]
        return _types.ModuleType.__getattribute__(self, nama)

    def __setattr__(self, nama, nilai):
        konteks = _types.ModuleType.__getattribute__(self, "_OVERRIDE_CONTEXT").get()
        if konteks is not None and nama in konteks:
            konteks[nama] = nilai
            return
        _types.ModuleType.__setattr__(self, nama, nilai)

_sys.modules[__name__].__class__ = _ConfigModule
