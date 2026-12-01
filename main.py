"""
main.py
=======
Smart Fall Detection berbasis CCTV.

Alur kerja singkat:
    Kamera (RTSP / webcam / file)  ->  resize  ->  MediaPipe Pose  ->  analisis postur
    -> deteksi penurunan mendadak -> validasi diam (timer) -> simpan foto + kirim Telegram

Tombol pintasan pada jendela video:
    Q atau ESC : keluar
    R          : reset status ke AMAN (berguna saat demo)
    F          : simulasi kejadian jatuh (untuk menguji notifikasi tanpa harus jatuh)
    K          : tampil/sembunyikan rangka sendi
    T          : kirim pesan uji ke Telegram
"""

import config  # harus paling awal: mengatur RTSP lewat TCP sebelum OpenCV dipakai

import hashlib
import logging
import math
import os
import sys
import threading
import time
import urllib.request
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional

try:
    import cv2
    import numpy as np
except ImportError:
    print("[GALAT] OpenCV/NumPy belum terpasang. Jalankan: pip install -r requirements.txt")
    sys.exit(1)

try:
    import mediapipe as mp
    from mediapipe.tasks import python as mp_tasks
    from mediapipe.tasks.python import vision as mp_vision
except ImportError:
    print("[GALAT] MediaPipe belum terpasang. Jalankan: pip install -r requirements.txt")
    sys.exit(1)

from telegram_notifier import TelegramNotifier
import keamanan_url

log = logging.getLogger("fall")

# ----------------------------------------------------------------------------
# Konstanta status dan indeks titik tubuh MediaPipe
# ----------------------------------------------------------------------------
STATUS_AMAN = "AMAN"
STATUS_WASPADA = "WASPADA"      # terbaring, tetapi tanpa penurunan mendadak
STATUS_VALIDASI = "VALIDASI"    # indikasi jatuh, timer diam sedang berjalan
STATUS_JATUH = "JATUH"

WARNA_STATUS = {                # format BGR (OpenCV)
    STATUS_AMAN: (0, 170, 0),
    STATUS_WASPADA: (0, 200, 255),
    STATUS_VALIDASI: (0, 200, 255),
    STATUS_JATUH: (0, 0, 220),
}
TEKS_STATUS = {
    STATUS_AMAN: "AMAN",
    STATUS_WASPADA: "WASPADA / TERBARING",
    STATUS_VALIDASI: "WASPADA / TERBARING",
    STATUS_JATUH: "JATUH TERDETEKSI",
}

IDX_BAHU = (11, 12)
IDX_PINGGUL = (23, 24)
# Titik yang dipantau untuk mendeteksi gerakan: bahu, siku, pergelangan, pinggul, lutut, hidung.
IDX_GERAK = (0, 11, 12, 13, 14, 15, 16, 23, 24, 25, 26)

# Jika jarak waktu antar-frame yang diproses lebih besar dari ini (detik), riwayat gerak dibuang.
JEDA_FRAME_TERLALU_BESAR = 1.0

# Lebar satu jendela rata-rata posisi sendi untuk mengukur gerak (detik). Lihat DetektorJatuh._hitung_gerak.
JENDELA_GERAK = 0.4
# Sudut torso di bawah ini dianggap benar-benar tegak (berdiri/duduk tegak).
SUDUT_TEGAK = 30.0
# Tinggi kotak tubuh dibagi panjang torso (bahu-pinggul). Berdiri sekitar 3, duduk sekitar 2.
# Di atas nilai ini dianggap berdiri. Tidak tergantung jarak orang ke kamera.
RASIO_TINGGI_BERDIRI = 2.5
# Untuk membatalkan peringatan, tinggi tubuh harus minimal sekian kali tinggi acuan (berdiri hampir penuh).
RASIO_TINGGI_PULIH = 0.7


def teks_alasan_jatuh(detektor) -> str:
    """Alasan status JATUH untuk pesan Telegram."""
    if detektor.pesan.startswith("Tidak bangun"):
        return detektor.pesan.lower().replace("tidak bangun", "tidak bisa berdiri", 1)
    return f"terbaring diam selama {config.DURASI_TIMER_DIAM:.0f} detik setelah penurunan posisi mendadak"


def _sedang_berdiri(hasil) -> bool:
    return hasil.panjang_torso > 1.0 and hasil.tinggi >= RASIO_TINGGI_BERDIRI * hasil.panjang_torso


def _cfg(nama, bawaan):
    """Baca parameter config yang mungkin belum ada di config lama/tiruan."""
    return getattr(config, nama, bawaan)

# Sambungan 33 titik BlazePose (dipakai bila atribut MediaPipe tidak tersedia).
_KONEKSI_POSE_BAWAAN = (
    (0, 1), (1, 2), (2, 3), (3, 7), (0, 4), (4, 5), (5, 6), (6, 8), (9, 10),
    (11, 12), (11, 13), (13, 15), (15, 17), (15, 19), (15, 21), (17, 19),
    (12, 14), (14, 16), (16, 18), (16, 20), (16, 22), (18, 20),
    (11, 23), (12, 24), (23, 24), (23, 25), (24, 26), (25, 27), (26, 28),
    (27, 29), (28, 30), (29, 31), (30, 32), (27, 31), (28, 32),
)
_CACHE_KONEKSI = None


def _koneksi_pose():
    """Ambil daftar pasangan indeks sendi untuk menggambar rangka (kompatibel MediaPipe 0.10.x)."""
    global _CACHE_KONEKSI
    if _CACHE_KONEKSI is not None:
        return _CACHE_KONEKSI
    try:
        koneksi = mp_vision.PoseLandmarksConnections.POSE_LANDMARKS
        _CACHE_KONEKSI = tuple((int(c.start), int(c.end)) for c in koneksi)
        return _CACHE_KONEKSI
    except AttributeError:
        pass
    try:
        _CACHE_KONEKSI = tuple((int(a), int(b)) for a, b in mp.solutions.pose.POSE_CONNECTIONS)
        return _CACHE_KONEKSI
    except AttributeError:
        pass
    _CACHE_KONEKSI = _KONEKSI_POSE_BAWAAN
    return _CACHE_KONEKSI


# ----------------------------------------------------------------------------
# 1. SUMBER VIDEO dengan auto-reconnect
# ----------------------------------------------------------------------------
class SumberVideo:
    """
    Membaca video dari RTSP / webcam / file.

    - RTSP dan webcam dibaca di thread sendiri supaya selalu mendapat frame TERBARU
      (mencegah gambar tertinggal akibat antrean buffer) dan supaya koneksi yang
      macet tidak membekukan jendela.
    - Jika frame berhenti datang, koneksi dibuka ulang otomatis.
    - File video dibaca langsung dengan kecepatan sesuai FPS aslinya.
    """

    def __init__(self, sumber):
        self.sumber = sumber
        self.mode_file = isinstance(sumber, str) and os.path.isfile(sumber)
        self.selesai = False

        self._frame = None
        self._id = 0
        self._waktu_frame: Optional[float] = None
        self._kunci = threading.Lock()
        self._berjalan = False
        self._thread: Optional[threading.Thread] = None

        self._cap_file = None
        self._interval = 1.0 / 30.0
        self._jadwal = 0.0

    # --- kendali ---
    def mulai(self) -> None:
        self._berjalan = True
        if self.mode_file:
            self._cap_file = cv2.VideoCapture(self.sumber)
            if not self._cap_file.isOpened():
                raise RuntimeError(f"File video tidak bisa dibuka: {self.sumber}")
            fps = self._cap_file.get(cv2.CAP_PROP_FPS)
            self._interval = 1.0 / fps if fps and 1.0 < fps < 120.0 else 1.0 / 30.0
            self._jadwal = time.monotonic()
        else:
            if isinstance(self.sumber, str) and not self.sumber.lower().startswith(
                ("rtsp://", "rtsps://", "http://", "https://")
            ):
                raise RuntimeError(f"Sumber video lokal tidak ditemukan: {self.sumber}")
            self._thread = threading.Thread(target=self._loop_live, name="pembaca-video", daemon=True)
            self._thread.start()

    def hentikan(self) -> None:
        self._berjalan = False
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        if self._cap_file is not None:
            self._cap_file.release()

    # --- akses dari program utama ---
    def ambil_frame(self):
        """Return (frame, id_frame). Frame None jika belum ada. id naik setiap ada frame baru."""
        if self.mode_file:
            return self._baca_file()
        with self._kunci:
            return self._frame, self._id

    def umur_frame(self) -> float:
        """Detik sejak frame terakhir diterima (tak hingga jika belum pernah)."""
        if self._waktu_frame is None:
            return float("inf")
        return time.monotonic() - self._waktu_frame

    def status_koneksi(self) -> str:
        if self.mode_file:
            return "FILE VIDEO"
        return "TERHUBUNG" if self.umur_frame() <= 2.0 else "MENYAMBUNG ULANG"

    def terhubung(self) -> bool:
        return self.mode_file or self.umur_frame() <= 2.0

    # --- internal: file ---
    def _baca_file(self):
        sisa = self._jadwal - time.monotonic()
        if sisa > 0:
            time.sleep(sisa)
        ok, frame = self._cap_file.read()
        if not ok or frame is None:
            if config.ULANG_FILE_VIDEO:
                self._cap_file.set(cv2.CAP_PROP_POS_FRAMES, 0)
                ok, frame = self._cap_file.read()
            if not ok or frame is None:
                self.selesai = True
                return None, self._id
        self._jadwal = max(self._jadwal, time.monotonic() - self._interval) + self._interval
        self._id += 1
        self._waktu_frame = time.monotonic()
        return frame, self._id

    # --- internal: live (RTSP / webcam) ---
    def _buka(self):
        try:
            if isinstance(self.sumber, int):
                cap = None
                if os.name == "nt":
                    cap = cv2.VideoCapture(self.sumber, cv2.CAP_DSHOW)
                    if not cap.isOpened():
                        cap.release()
                        cap = None
                if cap is None:
                    cap = cv2.VideoCapture(self.sumber)
            else:
                cap = cv2.VideoCapture(self.sumber, cv2.CAP_FFMPEG)
            try:
                cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            except Exception:  # noqa: BLE001
                pass
            if cap.isOpened():
                return cap
            cap.release()
        except Exception as galat:  # noqa: BLE001
            log.warning("Galat saat membuka sumber video: %s", galat)
        return None

    def _tidur(self, detik: float) -> None:
        akhir = time.monotonic() + detik
        while self._berjalan and time.monotonic() < akhir:
            time.sleep(0.1)

    def _loop_live(self) -> None:
        cap = None
        percobaan = 0
        pernah_terhubung = False
        terakhir_ok = time.monotonic()

        while self._berjalan:
            if cap is None:
                percobaan += 1
                log.info("Membuka sumber video (percobaan ke-%d): %s",
                         percobaan, config.sembunyikan_kredensial(self.sumber))
                cap = self._buka()
                if cap is None:
                    log.warning("Gagal membuka sumber video. Mencoba lagi dalam %.0f detik.",
                                config.JEDA_RECONNECT)
                    self._tidur(config.JEDA_RECONNECT)
                    continue
                log.info("Sumber video %s.", "tersambung kembali" if pernah_terhubung else "terhubung")
                pernah_terhubung = True
                terakhir_ok = time.monotonic()

            try:
                ok, frame = cap.read()
            except Exception as galat:  # noqa: BLE001
                log.warning("Galat saat membaca frame: %s", galat)
                ok, frame = False, None

            sekarang = time.monotonic()
            if ok and frame is not None and frame.size > 0:
                with self._kunci:
                    self._frame = frame
                    self._id += 1
                    self._waktu_frame = sekarang
                terakhir_ok = sekarang
            else:
                if sekarang - terakhir_ok > config.BATAS_TANPA_FRAME:
                    log.warning("Tidak ada frame selama %.0f detik. Menyambung ulang...",
                                config.BATAS_TANPA_FRAME)
                    cap.release()
                    cap = None
                    with self._kunci:
                        self._frame = None
                    self._tidur(config.JEDA_RECONNECT)
                else:
                    time.sleep(0.02)

        if cap is not None:
            cap.release()


# ----------------------------------------------------------------------------
# 2. ANALISIS POSTUR dari landmark MediaPipe
# ----------------------------------------------------------------------------
@dataclass
class HasilPose:
    """Ringkasan postur satu frame. Semua koordinat dalam piksel frame."""
    bahu_tengah: tuple
    pinggul_tengah: tuple
    pusat_torso: tuple
    kotak: tuple            # (x1, y1, x2, y2)
    lebar: float
    tinggi: float
    rasio_aspek: float      # lebar / tinggi bounding box
    sudut_torso: float      # derajat terhadap garis vertikal (0 = tegak, 90 = mendatar)
    horizontal: bool
    titik_gerak: dict       # {indeks_landmark: (x, y)}
    landmark_mentah: object = None
    panjang_torso: float = 0.0
    sudut_3d: Optional[float] = None
    kaki_terlihat: bool = False


def _rata_rata(titik):
    return (sum(p[0] for p in titik) / len(titik), sum(p[1] for p in titik) / len(titik))


def analisis_pose(daftar_landmark, lebar_frame: int, tinggi_frame: int, world_landmark=None) -> Optional[HasilPose]:
    """Ubah landmark MediaPipe menjadi ukuran postur. Return None jika titik kunci tidak terlihat."""
    lms = daftar_landmark

    def titik(idx, batas):
        if idx >= len(lms):
            return None
        lm = lms[idx]
        if lm.visibility < batas:
            return None
        if not (-0.15 <= lm.x <= 1.15 and -0.15 <= lm.y <= 1.15):
            return None
        x = max(0.0, min(float(lebar_frame - 1), lm.x * lebar_frame))
        y = max(0.0, min(float(tinggi_frame - 1), lm.y * tinggi_frame))
        return (x, y)

    bahu = [p for p in (titik(i, config.VISIBILITAS_TITIK) for i in IDX_BAHU) if p is not None]
    pinggul = [p for p in (titik(i, config.VISIBILITAS_TITIK) for i in IDX_PINGGUL) if p is not None]
    if not bahu or not pinggul:
        return None

    bahu_tengah = _rata_rata(bahu)
    pinggul_tengah = _rata_rata(pinggul)
    pusat_torso = _rata_rata([bahu_tengah, pinggul_tengah])

    # Bounding box dari semua titik yang cukup terlihat, ditambah sedikit ruang di tepi.
    semua = [
        (max(0.0, min(float(lebar_frame - 1), lm.x * lebar_frame)),
         max(0.0, min(float(tinggi_frame - 1), lm.y * tinggi_frame)))
        for lm in lms
        if lm.visibility >= config.VISIBILITAS_KOTAK and -0.15 <= lm.x <= 1.15 and -0.15 <= lm.y <= 1.15
    ]
    if len(semua) < 4:
        return None
    xs = [p[0] for p in semua]
    ys = [p[1] for p in semua]
    pad_x = 0.05 * (max(xs) - min(xs))
    pad_y = 0.05 * (max(ys) - min(ys))
    x1 = max(0.0, min(xs) - pad_x)
    y1 = max(0.0, min(ys) - pad_y)
    x2 = min(float(lebar_frame - 1), max(xs) + pad_x)
    y2 = min(float(tinggi_frame - 1), max(ys) + pad_y)
    lebar = max(1.0, x2 - x1)
    tinggi = max(1.0, y2 - y1)
    rasio = lebar / tinggi

    # Kemiringan garis tengah tubuh (titik tengah bahu ke titik tengah pinggul).
    dx = pinggul_tengah[0] - bahu_tengah[0]
    dy = pinggul_tengah[1] - bahu_tengah[1]
    panjang_torso = math.hypot(dx, dy)
    sudut = math.degrees(math.atan2(abs(dx), abs(dy) + 1e-6))

    sudut_3d = None
    if world_landmark is not None and len(world_landmark) > 24:
        w_bahu = [(world_landmark[i].x, world_landmark[i].y, world_landmark[i].z)
                  for i in IDX_BAHU if i < len(lms) and lms[i].visibility >= config.VISIBILITAS_TITIK]
        w_pinggul = [(world_landmark[i].x, world_landmark[i].y, world_landmark[i].z)
                     for i in IDX_PINGGUL if i < len(lms) and lms[i].visibility >= config.VISIBILITAS_TITIK]
        if w_bahu and w_pinggul:
            wb = tuple(sum(p[k] for p in w_bahu) / len(w_bahu) for k in range(3))
            wp = tuple(sum(p[k] for p in w_pinggul) / len(w_pinggul) for k in range(3))
            wdx, wdy, wdz = wp[0] - wb[0], wp[1] - wb[1], wp[2] - wb[2]
            sudut_3d = math.degrees(math.atan2(math.hypot(wdx, wdz), abs(wdy) + 1e-6))

    kaki_terlihat = any(
        idx < len(lms) and lms[idx].visibility >= config.VISIBILITAS_KOTAK
        for idx in (25, 26, 27, 28)
    )

    horizontal = (
        sudut >= config.SUDUT_HORIZONTAL
        or (rasio >= config.RASIO_ASPEK_HORIZONTAL and sudut >= config.SUDUT_MINIMAL_UNTUK_ASPEK)
    )

    titik_gerak = {}
    for idx in IDX_GERAK:
        p = titik(idx, config.VISIBILITAS_TITIK)
        if p is not None:
            titik_gerak[idx] = p

    return HasilPose(
        bahu_tengah=bahu_tengah,
        pinggul_tengah=pinggul_tengah,
        pusat_torso=pusat_torso,
        kotak=(int(x1), int(y1), int(x2), int(y2)),
        lebar=lebar,
        tinggi=tinggi,
        rasio_aspek=rasio,
        sudut_torso=sudut,
        horizontal=horizontal,
        titik_gerak=titik_gerak,
        landmark_mentah=daftar_landmark,
        panjang_torso=panjang_torso,
        sudut_3d=sudut_3d,
        kaki_terlihat=kaki_terlihat,
    )


# ----------------------------------------------------------------------------
# 3. DETEKTOR JATUH (mesin status)
# ----------------------------------------------------------------------------
class DetektorJatuh:
    """
    Mesin status: AMAN -> WASPADA -> VALIDASI -> JATUH.

    - WASPADA  : tubuh terbaring, tetapi tidak didahului penurunan mendadak (mis. rebahan biasa).
    - VALIDASI : penurunan mendadak + terbaring. Timer diam berjalan. Dibatalkan jika orang
                 bangun. Jika orang bergerak aktif di lantai, timer diulang dari awal.
    - JATUH    : timer habis dan tubuh tetap diam.
    """

    def __init__(self):
        self.tinggi_acuan: Optional[float] = None   # tinggi tubuh saat tegak (piksel), dipelajari otomatis
        self.reset()

    def reset(self) -> None:
        """Kembalikan semua status ke AMAN (tinggi acuan tubuh tetap dipertahankan)."""
        self.status = STATUS_AMAN
        self.pesan = "Pemantauan berjalan"
        self.sisa_timer = 0.0
        self.penurunan_terakhir = 0.0
        self.kecepatan_gerak = 0.0

        self._riwayat_y = deque()
        self._buf_y = deque(maxlen=3)
        self._waktu_penurunan: Optional[float] = None
        self._titik_lalu = None
        self._riwayat_titik = deque()          # (t, {idx: (x, y)}) untuk gerak yang tahan jitter
        self._tegak_t: Optional[float] = None  # waktu terakhir benar-benar tegak
        self._tegak_y: Optional[float] = None  # posisi Y torso saat itu
        self._waktu_lalu: Optional[float] = None
        self._mulai_validasi: Optional[float] = None
        self._mulai_jatuh: Optional[float] = None    # awal indikasi jatuh; TIDAK diulang oleh gerakan
        self._gerak_terakumulasi = 0.0
        self._mulai_tegak: Optional[float] = None
        self._waktu_pose_terakhir: Optional[float] = None

    # --- antarmuka utama ---
    def perbarui(self, hasil: Optional[HasilPose], t: float) -> bool:
        """
        Proses satu frame. 't' adalah waktu dalam detik (time.monotonic).
        Return True hanya pada saat status BARU SAJA berubah menjadi JATUH.
        """
        if hasil is None:
            return self._pose_hilang(t)

        dt = None if self._waktu_lalu is None else t - self._waktu_lalu
        if dt is not None and dt > JEDA_FRAME_TERLALU_BESAR:
            # Ada celah waktu besar (misal koneksi putus): data lama tidak lagi relevan.
            # Riwayat Y TIDAK dibuang: pose sering hilang sesaat justru ketika orang jatuh (gerak cepat/blur).
            self._titik_lalu = None
            self._riwayat_titik.clear()
            dt = None

        self._waktu_pose_terakhir = t
        self._waktu_sekarang = t
        self._perbarui_tinggi_acuan(hasil)
        if not hasil.horizontal and hasil.sudut_3d is not None and self.tinggi_acuan:
            # Deteksi jatuh ke arah sumbu kamera (foreshortening 2D): sudut 3D miring dan proyeksi tubuh memendek tajam.
            if (hasil.sudut_3d >= max(config.SUDUT_HORIZONTAL, 68.0)
                    and hasil.tinggi < 0.55 * self.tinggi_acuan
                    and 0.0 < hasil.panjang_torso < 0.16 * self.tinggi_acuan):
                hasil.horizontal = True
        self._hitung_gerak(hasil, dt)
        self._deteksi_penurunan(hasil, t)
        self._waktu_lalu = t
        return self._jalankan_status(hasil, t, dt)

    def paksa_jatuh(self) -> bool:
        """Simulasi jatuh manual (tombol F)."""
        self.status = STATUS_JATUH
        self.pesan = "Simulasi jatuh manual"
        self.sisa_timer = 0.0
        self._mulai_tegak = None
        return True

    # --- langkah-langkah internal ---
    def _perbarui_tinggi_acuan(self, hasil: HasilPose) -> None:
        """Pelajari tinggi tubuh saat tegak. Hanya diperbarui ketika postur tidak horizontal."""
        if hasil.horizontal:
            return
        if self.tinggi_acuan is None:
            self.tinggi_acuan = hasil.tinggi
        elif hasil.tinggi > self.tinggi_acuan:
            self.tinggi_acuan = 0.7 * self.tinggi_acuan + 0.3 * hasil.tinggi
        elif hasil.kaki_terlihat and hasil.sudut_torso < 20.0 and _sedang_berdiri(hasil):
            # Berdiri penuh menjauh dari kamera: adaptasi lebih cepat tanpa mengecil saat jongkok/tertutup meja.
            # Syarat _sedang_berdiri mencegah acuan ikut mengecil saat orang duduk lama.
            self.tinggi_acuan = 0.96 * self.tinggi_acuan + 0.04 * hasil.tinggi
        else:
            self.tinggi_acuan = 0.995 * self.tinggi_acuan + 0.005 * hasil.tinggi

    def _hitung_gerak(self, hasil: HasilPose, dt: Optional[float]) -> None:
        """Kecepatan gerak sendi dalam satuan tinggi-tubuh per detik.

        Posisi tiap sendi dirata-rata dalam dua jendela waktu yang berurutan, lalu dibandingkan. Cara ini meredam
        getaran (jitter) titik MediaPipe yang besar saat orang terbaring: kode lama membandingkan frame ke frame,
        sehingga orang yang terbaring DIAM terbaca "bergerak aktif" dan timer validasi selalu dibatalkan.
        """
        self._titik_lalu = hasil.titik_gerak
        self._riwayat_titik.append((self._waktu_sekarang, dict(hasil.titik_gerak)))
        batas = self._waktu_sekarang - 2 * JENDELA_GERAK
        while self._riwayat_titik and self._riwayat_titik[0][0] < batas:
            self._riwayat_titik.popleft()
        if not self.tinggi_acuan or len(self._riwayat_titik) < 4:
            self.kecepatan_gerak *= 0.5
            return
        tengah = self._waktu_sekarang - JENDELA_GERAK
        baru = [d for (tt, d) in self._riwayat_titik if tt > tengah]
        lama = [d for (tt, d) in self._riwayat_titik if tt <= tengah]
        t_baru = [tt for (tt, _) in self._riwayat_titik if tt > tengah]
        t_lama = [tt for (tt, _) in self._riwayat_titik if tt <= tengah]
        if len(baru) < 2 or len(lama) < 2:
            self.kecepatan_gerak *= 0.5
            return
        selang = sum(t_baru) / len(t_baru) - sum(t_lama) / len(t_lama)
        if selang <= 0.05:
            return
        jarak = []
        for idx in IDX_GERAK:
            pb = [d[idx] for d in baru if idx in d]
            pl = [d[idx] for d in lama if idx in d]
            if len(pb) >= 2 and len(pl) >= 2:
                jarak.append(math.hypot(sum(p[0] for p in pb) / len(pb) - sum(p[0] for p in pl) / len(pl),
                                        sum(p[1] for p in pb) / len(pb) - sum(p[1] for p in pl) / len(pl)))
        if not jarak:
            self.kecepatan_gerak *= 0.5
            return
        tercepat = sorted(jarak, reverse=True)[:3]
        self.kecepatan_gerak = (sum(tercepat) / len(tercepat)) / self.tinggi_acuan / selang

    def _deteksi_penurunan(self, hasil: HasilPose, t: float) -> None:
        """Tandai jika titik tengah torso turun cepat dalam jendela waktu singkat."""
        self._buf_y.append(hasil.pusat_torso[1])
        # Median 3-frame meredam lonjakan 1-frame dari MediaPipe tanpa menambah jeda nyata.
        y = sorted(self._buf_y)[len(self._buf_y) // 2]
        self._riwayat_y.append((t, y))
        while self._riwayat_y and t - self._riwayat_y[0][0] > config.JENDELA_PENURUNAN:
            self._riwayat_y.popleft()

        if not self.tinggi_acuan or self.tinggi_acuan < 1.0:
            return
        y_tertinggi = min(v for _, v in self._riwayat_y)   # nilai Y kecil = posisi tinggi di layar
        turun = (y - y_tertinggi) / self.tinggi_acuan
        self.penurunan_terakhir = turun
        if turun >= config.AMBANG_PENURUNAN:
            self._waktu_penurunan = t

        # Bukti cadangan: dari postur berdiri menjadi terbaring dalam waktu singkat sambil torso turun.
        # Menangkap jatuh yang lebih lambat dari jendela penurunan, atau saat pose sempat hilang di tengah jatuh.
        # Rebahan biasa (duduk dulu, lalu berbaring perlahan) butuh waktu lebih lama, jadi tidak ikut terpicu.
        if not hasil.horizontal and hasil.sudut_torso < SUDUT_TEGAK and _sedang_berdiri(hasil):
            # Hanya saat BERDIRI. Orang yang duduk lalu berbaring tidak dihitung.
            self._tegak_t, self._tegak_y = t, y
        elif (hasil.horizontal and self._tegak_t is not None
              and t - self._tegak_t <= _cfg("JENDELA_TRANSISI_JATUH", 1.0)
              and (y - self._tegak_y) / self.tinggi_acuan >= 0.5 * config.AMBANG_PENURUNAN):
            self._waktu_penurunan = t
            self.penurunan_terakhir = max(turun, (y - self._tegak_y) / self.tinggi_acuan)

    def _jalankan_status(self, hasil: HasilPose, t: float, dt: Optional[float]) -> bool:
        if self.status in (STATUS_AMAN, STATUS_WASPADA):
            penurunan_baru = (
                self._waktu_penurunan is not None
                and (t - self._waktu_penurunan) <= config.MASA_BERLAKU_PENURUNAN
            )
            if hasil.horizontal and penurunan_baru:
                self.status = STATUS_VALIDASI
                self._mulai_validasi = t
                self._mulai_jatuh = t
                self._gerak_terakumulasi = 0.0
                self._mulai_tegak = None
                self.sisa_timer = config.DURASI_TIMER_DIAM
                self.pesan = "Penurunan mendadak + terbaring. Memvalidasi kondisi diam."
                log.warning("Indikasi jatuh: penurunan mendadak lalu terbaring. Timer %.0f detik dimulai.",
                            config.DURASI_TIMER_DIAM)
                return False
            if hasil.horizontal:
                self.status = STATUS_WASPADA
                self.pesan = "Terbaring tanpa penurunan mendadak"
            else:
                self.status = STATUS_AMAN
                self.pesan = "Pemantauan berjalan"
            return False

        if self.status == STATUS_VALIDASI:
            # a) Orang BERDIRI lagi secara terus-menerus -> batalkan.
            #    Setengah duduk, duduk di lantai, atau meringkuk sambil memegang bagian tubuh yang sakit
            #    BUKAN tanda pulih, jadi tidak membatalkan peringatan.
            if self._berdiri_lagi(hasil):
                if self._mulai_tegak is None:
                    self._mulai_tegak = t
                elif t - self._mulai_tegak >= config.DURASI_BANGUN_BATAL:
                    self._batalkan("Lansia kembali berdiri")
                    return False
            else:
                self._mulai_tegak = None

            # Batas waktu: korban yang tidak juga berdiri setelah sekian detik dianggap JATUH,
            # walaupun terus bergerak (meronta, memegang bagian yang sakit, mencoba bangun tapi gagal).
            if self._cek_batas_tidak_bangun(t):
                return True

            # b) Gerakan aktif -> ulangi timer (abaikan sesaat setelah benturan)
            if dt is not None and (t - self._mulai_validasi) >= config.JEDA_ABAIKAN_GERAK:
                if self.kecepatan_gerak >= config.AMBANG_GERAK:
                    self._gerak_terakumulasi += dt
                else:
                    self._gerak_terakumulasi = max(0.0, self._gerak_terakumulasi - 0.5 * dt)
                if self._gerak_terakumulasi >= config.DURASI_GERAK_BATAL:
                    # Orang yang jatuh lalu bergerak di lantai (meronta, mencoba bangun) BELUM tentu aman.
                    # Kode lama langsung kembali ke AMAN lalu WASPADA dan tidak pernah bisa menjadi JATUH lagi.
                    # Sekarang timer diulang dari awal; peringatan dibatalkan hanya bila orang kembali tegak.
                    self._mulai_validasi = t
                    self._gerak_terakumulasi = 0.0
                    self.sisa_timer = config.DURASI_TIMER_DIAM
                    self.pesan = "Masih bergerak di lantai. Timer diam diulang."
                    return False

            # c) Timer habis dan tetap diam -> JATUH
            return self._cek_timer(t)

        if self.status == STATUS_JATUH:
            # Hanya kembali AMAN bila korban benar-benar berdiri, bukan sekadar duduk di lantai.
            if self._berdiri_lagi(hasil):
                if self._mulai_tegak is None:
                    self._mulai_tegak = t
                elif t - self._mulai_tegak >= config.DURASI_PULIH_OTOMATIS:
                    log.info("Lansia terlihat sudah bangun. Status kembali AMAN.")
                    self.reset()
            else:
                self._mulai_tegak = None
        return False

    def _berdiri_lagi(self, hasil: HasilPose) -> bool:
        """True bila orang benar-benar berdiri: tegak, proporsi tubuh berdiri, dan tinggi tubuh hampir penuh."""
        if hasil.horizontal or hasil.sudut_torso >= SUDUT_TEGAK or not _sedang_berdiri(hasil):
            return False
        return not self.tinggi_acuan or hasil.tinggi >= RASIO_TINGGI_PULIH * self.tinggi_acuan

    def _cek_batas_tidak_bangun(self, t: float) -> bool:
        batas = _cfg("DURASI_MAKS_TIDAK_BANGUN", 20.0)
        if self._mulai_jatuh is None or batas <= 0 or t - self._mulai_jatuh < batas:
            return False
        self.status = STATUS_JATUH
        self.sisa_timer = 0.0
        self._mulai_tegak = None
        self.pesan = f"Tidak bangun selama {batas:.0f} detik setelah jatuh"
        log.error("JATUH TERDETEKSI: tidak bangun selama %.0f detik setelah jatuh.", batas)
        return True

    def _cek_timer(self, t: float) -> bool:
        berlalu = t - self._mulai_validasi
        self.sisa_timer = max(0.0, config.DURASI_TIMER_DIAM - berlalu)
        if berlalu >= config.DURASI_TIMER_DIAM:
            self.status = STATUS_JATUH
            self.sisa_timer = 0.0
            self._mulai_tegak = None
            self.pesan = "Terbaring diam setelah penurunan mendadak"
            log.error("JATUH TERDETEKSI: terbaring diam selama %.0f detik.", config.DURASI_TIMER_DIAM)
            return True
        return False

    def _batalkan(self, alasan: str) -> None:
        log.info("Peringatan dibatalkan: %s. Status kembali AMAN.", alasan)
        self.status = STATUS_AMAN
        self.pesan = alasan
        self.sisa_timer = 0.0
        self._mulai_validasi = None
        self._mulai_jatuh = None
        self._mulai_tegak = None
        self._gerak_terakumulasi = 0.0
        self._waktu_penurunan = None
        self._riwayat_y.clear()
        self._buf_y.clear()

    def _pose_hilang(self, t: float) -> bool:
        """Dipanggil saat tidak ada orang terdeteksi pada frame ini."""
        if self._waktu_pose_terakhir is None:
            return False
        hilang = t - self._waktu_pose_terakhir
        self._titik_lalu = None
        self._waktu_lalu = None

        if self.status == STATUS_JATUH:
            return False   # orang mungkin tertutup perabot; pertahankan peringatan
        if self.status == STATUS_VALIDASI:
            # Korban yang meringkuk atau tertutup perabot sering tidak terbaca MediaPipe. Itu bukan tanda pulih,
            # jadi peringatan TIDAK dibatalkan; timer tetap berjalan. (Orang yang bangun akan terlihat berdiri dulu.)
            return self._cek_batas_tidak_bangun(t) or self._cek_timer(t)
        if hilang > config.BATAS_POSE_HILANG:
            self.status = STATUS_AMAN
            self.pesan = "Tidak ada orang terdeteksi"
            self.kecepatan_gerak = 0.0
            self._waktu_penurunan = None
            self._riwayat_y.clear()
            self._buf_y.clear()
        return False


@dataclass
class OrangTerpantau:
    """Menyimpan state detektor jatuh dan riwayat notifikasi untuk satu ID orang."""
    id_orang: int
    detektor: DetektorJatuh = field(default_factory=DetektorJatuh)
    hasil_terakhir: Optional[HasilPose] = None
    terlihat_sekarang: bool = True
    waktu_terlihat: float = 0.0
    waktu_notif_terakhir: float = -1e9


class PelacakMultiOrang:
    """Mencocokkan pose antar-frame berdasarkan jarak torso agar tiap orang punya DetektorJatuh sendiri."""

    PRIORITAS_STATUS = {
        STATUS_AMAN: 0,
        STATUS_WASPADA: 1,
        STATUS_VALIDASI: 2,
        STATUS_JATUH: 3,
    }

    def __init__(self):
        self.orang: Dict[int, OrangTerpantau] = {}
        self._id_berikutnya = 1

    def reset_semua(self) -> None:
        for item in self.orang.values():
            item.detektor.reset()

    def perbarui(self, daftar_hasil: List[HasilPose], t: float) -> List[OrangTerpantau]:
        """Perbarui semua ID orang. Return daftar OrangTerpantau yang BARU SAJA berstatus JATUH."""
        kandidat_cocok = []
        for id_orang, item in self.orang.items():
            if item.hasil_terakhir is None:
                continue
            px, py = item.hasil_terakhir.pusat_torso
            skala = max(item.hasil_terakhir.tinggi, item.hasil_terakhir.lebar, 40.0)
            for idx, hasil in enumerate(daftar_hasil):
                nx, ny = hasil.pusat_torso
                jarak_relatif = math.hypot(nx - px, ny - py) / skala
                # Korban yang sedang divalidasi/jatuh boleh "bergeser" lebih jauh (berguling, meringkuk, pose
                # sempat hilang) tanpa berganti ID, karena ID baru berarti riwayat jatuhnya hilang.
                batas_cocok = 2.0 if item.detektor.status in (STATUS_VALIDASI, STATUS_JATUH) else 1.2
                if jarak_relatif <= batas_cocok:
                    kandidat_cocok.append((jarak_relatif, id_orang, idx))

        kandidat_cocok.sort(key=lambda x: x[0])
        id_terpakai = set()
        idx_terpakai = set()
        baru_jatuh: List[OrangTerpantau] = []

        # 1. Perbarui orang yang cocok dengan frame sebelumnya
        for _, id_orang, idx in kandidat_cocok:
            if id_orang in id_terpakai or idx in idx_terpakai:
                continue
            id_terpakai.add(id_orang)
            idx_terpakai.add(idx)

            item = self.orang[id_orang]
            hasil = daftar_hasil[idx]
            item.hasil_terakhir = hasil
            item.terlihat_sekarang = True
            item.waktu_terlihat = t
            if item.detektor.perbarui(hasil, t):
                baru_jatuh.append(item)

        # 2. Orang lama yang tidak terdeteksi di frame ini (pertahankan hasil_terakhir agar kedipan 1 frame tidak reset ID)
        id_hapus = []
        for id_orang, item in self.orang.items():
            if id_orang not in id_terpakai:
                item.terlihat_sekarang = False
                # Status bisa berubah menjadi JATUH saat korban tidak terlihat (tertutup perabot).
                # Dulu hasilnya dibuang sehingga notifikasi dan foto bukti tidak pernah dikirim.
                if item.detektor.perbarui(None, t):
                    baru_jatuh.append(item)
                if (t - item.waktu_terlihat) > (config.BATAS_POSE_HILANG * 2) and item.detektor.status not in (STATUS_VALIDASI, STATUS_JATUH):
                    id_hapus.append(id_orang)
        for id_orang in id_hapus:
            del self.orang[id_orang]

        # 3. Deteksi baru yang belum punya ID -> buat ID baru
        for idx, hasil in enumerate(daftar_hasil):
            if idx in idx_terpakai:
                continue
            item = OrangTerpantau(
                id_orang=self._id_berikutnya,
                hasil_terakhir=hasil,
                terlihat_sekarang=True,
                waktu_terlihat=t,
            )
            self._id_berikutnya += 1
            if item.detektor.perbarui(hasil, t):
                baru_jatuh.append(item)
            self.orang[item.id_orang] = item

        return baru_jatuh

    def status_tertinggi(self) -> tuple:
        """Return (status_paling_kritis, OrangTerpantau_utama_atau_None)."""
        if not self.orang:
            return STATUS_AMAN, None
        utama = max(
            self.orang.values(),
            key=lambda o: (self.PRIORITAS_STATUS[o.detektor.status], -o.id_orang),
        )
        return utama.detektor.status, utama


# ----------------------------------------------------------------------------
# 4. TAMPILAN HUD
# ----------------------------------------------------------------------------
def gambar_hud(frame, pelacak: PelacakMultiOrang, *, fps: float,
               status_kamera: str, kamera_ok: bool, telegram_aktif: bool,
               t: float, tampilkan_skeleton: bool, petunjuk: Optional[str] = None) -> None:
    """Gambar rangka, kotak tubuh, ID orang, dan panel status langsung di atas frame.

    petunjuk: teks bantuan tombol di bawah layar. None = teks bawaan (mode jendela),
    "" = tidak digambar (dipakai mode web).
    """
    tinggi, lebar = frame.shape[:2]
    status_global, utama = pelacak.status_tertinggi()
    warna_panel = WARNA_STATUS[status_global]
    font = cv2.FONT_HERSHEY_SIMPLEX

    jumlah_terlihat = 0
    koneksi_pose = _koneksi_pose() if tampilkan_skeleton else ()
    for item in pelacak.orang.values():
        hasil = item.hasil_terakhir
        if not getattr(item, "terlihat_sekarang", True) or hasil is None:
            continue
        jumlah_terlihat += 1
        det = item.detektor
        warna_orang = WARNA_STATUS[det.status]

        if tampilkan_skeleton and hasil.landmark_mentah is not None:
            lms = hasil.landmark_mentah
            for a, b in koneksi_pose:
                if a < len(lms) and b < len(lms):
                    if lms[a].visibility >= config.VISIBILITAS_KOTAK and lms[b].visibility >= config.VISIBILITAS_KOTAK:
                        pt1 = (int(lms[a].x * lebar), int(lms[a].y * tinggi))
                        pt2 = (int(lms[b].x * lebar), int(lms[b].y * tinggi))
                        cv2.line(frame, pt1, pt2, (255, 200, 0), 2)
            for lm in lms:
                if lm.visibility >= config.VISIBILITAS_KOTAK:
                    cv2.circle(frame, (int(lm.x * lebar), int(lm.y * tinggi)), 2, (255, 255, 255), -1)

            cv2.line(frame,
                     (int(hasil.bahu_tengah[0]), int(hasil.bahu_tengah[1])),
                     (int(hasil.pinggul_tengah[0]), int(hasil.pinggul_tengah[1])),
                     (0, 255, 255), 3)

        x1, y1, x2, y2 = hasil.kotak
        cv2.rectangle(frame, (x1, y1), (x2, y2), warna_orang, 3)
        postur = "TERBARING" if hasil.horizontal else "TEGAK"
        if det.status == STATUS_VALIDASI:
            postur += f" ({det.sisa_timer:.1f}s)"
        elif det.status == STATUS_JATUH:
            postur = "JATUH!"
        label = f"ID {item.id_orang} | {postur}"
        cv2.putText(frame, label, (x1, max(18, y1 - 8)), font, 0.55, warna_orang, 2, cv2.LINE_AA)

    # Panel atas berwarna sesuai status paling kritis
    tinggi_panel = 64
    lapisan = frame.copy()
    cv2.rectangle(lapisan, (0, 0), (lebar, tinggi_panel), warna_panel, -1)
    cv2.addWeighted(lapisan, 0.80, frame, 0.20, 0, frame)

    judul = TEKS_STATUS[status_global]
    if utama is not None and status_global != STATUS_AMAN:
        judul += f" (ID {utama.id_orang})"
    cv2.putText(frame, judul, (10, 30), font, 0.85, (255, 255, 255), 2, cv2.LINE_AA)

    if utama is not None and utama.detektor.status == STATUS_VALIDASI:
        info = f"ID {utama.id_orang} validasi diam: {utama.detektor.sisa_timer:.1f} dtk lagi. Bangun = batal"
    elif utama is not None and utama.detektor.status == STATUS_JATUH:
        info = f"SEGERA CEK KONDISI ID {utama.id_orang}. Tekan R untuk reset"
    elif jumlah_terlihat == 0 and status_global == STATUS_AMAN:
        info = "Tidak ada orang terdeteksi di kamera"
    else:
        info = f"Terdeteksi: {jumlah_terlihat} orang | {utama.detektor.pesan if utama else 'Pemantauan berjalan'}"
    cv2.putText(frame, info, (10, 54), font, 0.48, (255, 255, 255), 1, cv2.LINE_AA)

    # Info kanan atas
    x_kanan = max(10, lebar - 215)
    cv2.putText(frame, f"FPS: {fps:4.1f}", (x_kanan, 22), font, 0.5, (255, 255, 255), 1, cv2.LINE_AA)
    warna_kamera = (255, 255, 255) if kamera_ok else (0, 255, 255)
    cv2.putText(frame, f"Kamera: {status_kamera}", (x_kanan, 40), font, 0.5, warna_kamera, 1, cv2.LINE_AA)
    teks_tg = "Telegram: AKTIF" if telegram_aktif else "Telegram: SIMULASI"
    cv2.putText(frame, teks_tg, (x_kanan, 58), font, 0.45, (255, 255, 255), 1, cv2.LINE_AA)

    # Bilah hitung mundur saat validasi
    if utama is not None and utama.detektor.status == STATUS_VALIDASI and config.DURASI_TIMER_DIAM > 0:
        porsi = 1.0 - utama.detektor.sisa_timer / config.DURASI_TIMER_DIAM
        cv2.rectangle(frame, (0, tinggi_panel), (int(lebar * porsi), tinggi_panel + 8), (0, 0, 255), -1)

    # Kedip bingkai merah saat jatuh
    if status_global == STATUS_JATUH and int(t * 2) % 2 == 0:
        cv2.rectangle(frame, (0, 0), (lebar - 1, tinggi - 1), (0, 0, 255), 8)

    # Data teknis orang utama (membantu kalibrasi) dan petunjuk tombol
    if utama is not None and getattr(utama, "terlihat_sekarang", True) and utama.hasil_terakhir is not None:
        h = utama.hasil_terakhir
        d = utama.detektor
        data = (f"[ID {utama.id_orang}] Sudut: {h.sudut_torso:3.0f} deg | Rasio L/T: {h.rasio_aspek:.2f} | "
                f"Turun: {d.penurunan_terakhir:.2f} | Gerak: {d.kecepatan_gerak:.2f}")
        cv2.putText(frame, data, (10, tinggi - 28), font, 0.45, (0, 0, 0), 3, cv2.LINE_AA)
        cv2.putText(frame, data, (10, tinggi - 28), font, 0.45, (255, 255, 255), 1, cv2.LINE_AA)
    if petunjuk is None:
        petunjuk = "Q: keluar | R: reset | F: simulasi jatuh | K: rangka | T: tes Telegram"
    if petunjuk:
        cv2.putText(frame, petunjuk, (10, tinggi - 8), font, 0.45, (0, 0, 0), 3, cv2.LINE_AA)
        cv2.putText(frame, petunjuk, (10, tinggi - 8), font, 0.45, (255, 255, 255), 1, cv2.LINE_AA)


def buat_placeholder(pesan: str, status_kamera: str, tampil_keluar: bool = True) -> "np.ndarray":
    """Layar hitam dengan pesan saat kamera belum mengirim gambar."""
    lebar = config.LEBAR_FRAME
    tinggi = int(lebar * 3 / 4)
    gambar = np.zeros((tinggi, lebar, 3), dtype=np.uint8)
    font = cv2.FONT_HERSHEY_SIMPLEX
    cv2.putText(gambar, pesan, (20, tinggi // 2 - 10), font, 0.8, (0, 255, 255), 2, cv2.LINE_AA)
    cv2.putText(gambar, f"Status kamera: {status_kamera}", (20, tinggi // 2 + 25), font, 0.55, (255, 255, 255), 1, cv2.LINE_AA)
    if tampil_keluar:
        cv2.putText(gambar, "Q: keluar", (20, tinggi - 15), font, 0.5, (200, 200, 200), 1, cv2.LINE_AA)
    return gambar


# ----------------------------------------------------------------------------
# 5. APLIKASI UTAMA
# ----------------------------------------------------------------------------
class AplikasiDeteksi:
    def __init__(self, video_source=None, notifier=None):
        self.notifier = notifier or TelegramNotifier(
            config.TELEGRAM_BOT_TOKEN, config.TELEGRAM_CHAT_ID, aktif=config.telegram_siap())
        if video_source is None:
            sumber = config.VIDEO_SOURCE
            if isinstance(sumber, str) and sumber.lower().startswith(("http://", "https://")):
                try:
                    alamat = keamanan_url.urai_url(sumber)
                except keamanan_url.URLTidakAman as e:
                    raise ValueError(f"Alamat kamera HTTP tidak valid: {e}") from e
                video_source = keamanan_url.SumberKameraAman(alamat)
                log.info("Sumber HTTP memakai pembaca kamera aman (IP Webcam), bukan OpenCV/FFmpeg.")
            else:
                video_source = SumberVideo(sumber)
        self.video = video_source
        self.pelacak = PelacakMultiOrang()
        self.pose = None

        self.tampilkan_skeleton = config.TAMPILKAN_SKELETON
        self.fps = 0.0
        self._waktu_proses_lalu: Optional[float] = None
        self._timestamp_ms_terakhir = 0
        self._minta_simulasi = False
        self._jendela_pernah_tampil = False

    # SHA-256 model resmi MediaPipe. URL "latest" bisa berubah di sisi Google; bila hash berubah dan Anda
    # sudah memverifikasi model baru, isi env MODEL_SHA256_<LITE|FULL|HEAVY> dengan hash baru.
    _MODEL_SHA256 = {
        "full": "4eaa5eb7a98365221087693fcc286334cf0858e2eb6e15b506aa4a7ecdcec4ad",
    }
    _MODEL_MAKS_BYTE = 100 * 1024 * 1024

    @staticmethod
    def _sha256_file(path) -> str:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for blok in iter(lambda: f.read(1024 * 1024), b""):
                h.update(blok)
        return h.hexdigest()

    def _hash_diharapkan(self, varian: str) -> Optional[str]:
        nilai = os.getenv(f"MODEL_SHA256_{varian.upper()}", "").strip().lower()
        return nilai or self._MODEL_SHA256.get(varian)

    def _siapkan_model_pose(self) -> bytes:
        """Pastikan file model PoseLandmarker (.task) valid dan terverifikasi SHA-256, lalu baca sebagai bytes."""
        varian = {0: "lite", 1: "full", 2: "heavy"}.get(config.MODEL_COMPLEXITY, "full")
        nama_file = f"pose_landmarker_{varian}.task"
        os.makedirs(config.FOLDER_MODEL, exist_ok=True)
        path_model = config.FOLDER_MODEL / nama_file
        harapan = self._hash_diharapkan(varian)

        # Hapus file jika ukurannya terlalu kecil atau hash-nya tidak cocok (unduhan korup / dirusak)
        if path_model.is_file():
            if path_model.stat().st_size < 1_000_000:
                log.warning("File model %s tidak utuh, mengunduh ulang...", nama_file)
                path_model.unlink()
            elif harapan and self._sha256_file(path_model) != harapan:
                log.warning("Hash file model %s tidak cocok, mengunduh ulang...", nama_file)
                path_model.unlink()

        if not path_model.is_file():
            url = (f"https://storage.googleapis.com/mediapipe-models/pose_landmarker/"
                   f"pose_landmarker_{varian}/float16/latest/{nama_file}")
            path_tmp = path_model.with_suffix(".tmp")
            log.info("Mengunduh model multi-pose (%s) satu kali...", nama_file)
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            h = hashlib.sha256()
            total = 0
            try:
                with urllib.request.urlopen(req, timeout=60) as resp, open(path_tmp, "wb") as out:
                    while True:
                        blok = resp.read(1024 * 1024)
                        if not blok:
                            break
                        total += len(blok)
                        if total > self._MODEL_MAKS_BYTE:
                            raise RuntimeError("Unduhan model melebihi batas ukuran wajar.")
                        h.update(blok)
                        out.write(blok)
                if total < 1_000_000:
                    raise RuntimeError("Ukuran file model yang diunduh tidak valid.")
                if harapan and h.hexdigest() != harapan:
                    raise RuntimeError(
                        f"SHA-256 model tidak cocok (didapat {h.hexdigest()}). Unduhan ditolak; bila model "
                        f"upstream memang diperbarui, set env MODEL_SHA256_{varian.upper()}.")
            except BaseException:
                path_tmp.unlink(missing_ok=True)
                raise
            os.replace(path_tmp, path_model)
            log.info("Model berhasil disimpan di: %s", path_model)
        if not harapan:
            log.warning("Tidak ada SHA-256 acuan untuk model %s (hash saat ini %s). Isi env MODEL_SHA256_%s "
                        "agar integritas diverifikasi.", varian, self._sha256_file(path_model), varian.upper())

        return path_model.read_bytes()
    # --- siklus hidup ---
    def jalankan(self) -> None:
        self._cetak_info_awal()
        os.makedirs(config.FOLDER_CAPTURE, exist_ok=True)

        if self.notifier.aktif:
            self.notifier.periksa_koneksi()
        else:
            log.warning("Token/Chat ID Telegram belum diisi. Berjalan dalam MODE SIMULASI "
                        "(foto tetap disimpan, notifikasi hanya ditulis di terminal).")

        try:
            model_bytes = self._siapkan_model_pose()
        except Exception as galat:  # noqa: BLE001
            log.error("Gagal menyiapkan model pose multi-orang: %s", galat)
            self.notifier.tutup(1.0)
            return

        try:
            self.video.mulai()
        except RuntimeError as galat:
            log.error("%s", galat)
            self.notifier.tutup(1.0)
            return

        opsi = mp_vision.PoseLandmarkerOptions(
            base_options=mp_tasks.BaseOptions(model_asset_buffer=model_bytes),
            running_mode=mp_vision.RunningMode.VIDEO,
            num_poses=config.MAKS_ORANG,
            min_pose_detection_confidence=config.MIN_DETECTION_CONF,
            min_pose_presence_confidence=config.MIN_DETECTION_CONF,
            min_tracking_confidence=config.MIN_TRACKING_CONF,
        )
        self.pose = mp_vision.PoseLandmarker.create_from_options(opsi)

        try:
            cv2.namedWindow(config.NAMA_JENDELA, cv2.WINDOW_NORMAL)
        except cv2.error:
            log.error("Jendela video tidak bisa dibuat. Pastikan Anda memakai OpenCV versi biasa "
                      "(opencv-python), bukan versi headless, dan menjalankan di komputer dengan layar.")
            self._bersihkan()
            return

        log.info("Sistem siap (maks %d orang). Tekan Q pada jendela video untuk keluar.", config.MAKS_ORANG)
        try:
            self._loop_utama()
        except KeyboardInterrupt:
            log.info("Dihentikan oleh pengguna (Ctrl+C).")
        finally:
            self._bersihkan()

    def _cetak_info_awal(self) -> None:
        print("=" * 64)
        print(" SMART FALL DETECTION BERBASIS CCTV (MULTI-PERSON)")
        print("=" * 64)
        log.info("Sumber video      : %s", config.sembunyikan_kredensial(config.VIDEO_SOURCE))
        log.info("Lokasi            : %s | Maks orang: %d", config.NAMA_LOKASI, config.MAKS_ORANG)
        log.info("Timer diam        : %.1f detik | Cooldown notifikasi: %.0f detik",
                 config.DURASI_TIMER_DIAM, config.COOLDOWN_NOTIFIKASI)
        log.info("Ambang penurunan  : %.2f tinggi tubuh/%.1f detik | Sudut horizontal: %.0f derajat",
                 config.AMBANG_PENURUNAN, config.JENDELA_PENURUNAN, config.SUDUT_HORIZONTAL)

    def _bersihkan(self) -> None:
        log.info("Menutup sistem...")
        self.video.hentikan()
        if self.pose is not None:
            self.pose.close()
        cv2.destroyAllWindows()
        self.notifier.tutup(8.0)

    # --- loop ---
    def _loop_utama(self) -> None:
        id_terakhir = -1
        while True:
            frame, id_frame = self.video.ambil_frame()
            if self.video.selesai:
                log.info("File video selesai diputar.")
                break

            tampil = None
            if frame is not None and id_frame != id_terakhir:
                id_terakhir = id_frame
                tampil = self._proses_frame(frame)
            elif frame is None or self.video.umur_frame() > 1.0:
                tampil = buat_placeholder("MENUNGGU GAMBAR DARI KAMERA...", self.video.status_koneksi())

            if tampil is not None:
                cv2.imshow(config.NAMA_JENDELA, tampil)
                self._jendela_pernah_tampil = True
            else:
                time.sleep(0.005)

            tombol = cv2.waitKey(1) & 0xFF
            if tombol in (ord("q"), ord("Q"), 27):
                break
            self._tangani_tombol(tombol)

            if self._jendela_pernah_tampil:
                try:
                    if cv2.getWindowProperty(config.NAMA_JENDELA, cv2.WND_PROP_VISIBLE) < 1:
                        break   # jendela ditutup lewat tombol X
                except cv2.error:
                    break

    def _tangani_tombol(self, tombol: int) -> None:
        if tombol in (ord("r"), ord("R")):
            self.pelacak.reset_semua()
            log.info("Semua status orang direset manual ke AMAN.")
        elif tombol in (ord("f"), ord("F")):
            self._minta_simulasi = True
            log.info("Simulasi jatuh diminta.")
        elif tombol in (ord("k"), ord("K")):
            self.tampilkan_skeleton = not self.tampilkan_skeleton
            log.info("Tampilan rangka: %s", "ON" if self.tampilkan_skeleton else "OFF")
        elif tombol in (ord("t"), ord("T")):
            waktu = datetime.now().strftime("%d-%m-%Y %H:%M:%S")
            self.notifier.kirim_teks(f"Tes notifikasi Smart Fall Detection ({config.NAMA_LOKASI}) pada {waktu}. "
                                     "Jika pesan ini sampai, Telegram sudah terhubung dengan benar.")

    def _proses_frame(self, frame):
        t = time.monotonic()

        # Hitung FPS pemrosesan
        if self._waktu_proses_lalu is not None:
            selang = t - self._waktu_proses_lalu
            if selang > 0:
                self.fps = 0.9 * self.fps + 0.1 * (1.0 / selang) if self.fps > 0 else 1.0 / selang
        self._waktu_proses_lalu = t

        # Optimasi: perkecil frame agar pemrosesan ringan
        tinggi0, lebar0 = frame.shape[:2]
        if lebar0 != config.LEBAR_FRAME:
            skala = config.LEBAR_FRAME / float(lebar0)
            frame = cv2.resize(frame, (config.LEBAR_FRAME, max(1, int(tinggi0 * skala))),
                               interpolation=cv2.INTER_AREA)
        tinggi, lebar = frame.shape[:2]

        # Deteksi multi-pose
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
        self._timestamp_ms_terakhir = max(self._timestamp_ms_terakhir + 1, int(t * 1000))
        keluaran = self.pose.detect_for_video(mp_image, self._timestamp_ms_terakhir)

        daftar_hasil: List[HasilPose] = []
        world_list = getattr(keluaran, "pose_world_landmarks", None) or []
        for idx_pose, lms in enumerate(keluaran.pose_landmarks):
            wlms = world_list[idx_pose] if idx_pose < len(world_list) else None
            hasil = analisis_pose(lms, lebar, tinggi, world_landmark=wlms)
            if hasil is not None:
                daftar_hasil.append(hasil)

        # Perbarui mesin status tiap ID orang
        daftar_jatuh_baru = self.pelacak.perbarui(daftar_hasil, t)
        if self._minta_simulasi:
            self._minta_simulasi = False
            if self.pelacak.orang:
                target = next(iter(self.pelacak.orang.values()))
            else:
                target = OrangTerpantau(id_orang=0, terlihat_sekarang=False, waktu_terlihat=t)
                self.pelacak.orang[0] = target
            target.detektor.paksa_jatuh()
            if target not in daftar_jatuh_baru:
                daftar_jatuh_baru.append(target)

        gambar_hud(
            frame, self.pelacak,
            fps=self.fps,
            status_kamera=self.video.status_koneksi(),
            kamera_ok=self.video.terhubung(),
            telegram_aktif=self.notifier.aktif,
            t=t,
            tampilkan_skeleton=self.tampilkan_skeleton,
        )

        for item in daftar_jatuh_baru:
            self._tangani_jatuh(frame, item, t)
        return frame

    def _tangani_jatuh(self, frame, item: OrangTerpantau, t: float) -> None:
        """Simpan foto bukti, lalu kirim notifikasi jika cooldown ID orang tersebut sudah lewat."""
        sekarang = datetime.now()
        path_foto = self._simpan_foto(frame, sekarang)

        sisa = config.COOLDOWN_NOTIFIKASI - (t - item.waktu_notif_terakhir)
        if sisa > 0:
            log.warning("ID %d jatuh terdeteksi, tetapi notifikasi ditahan (cooldown %.0f detik lagi). "
                        "Foto bukti tetap disimpan.", item.id_orang, sisa)
            return

        pesan = (
            "PERINGATAN: JATUH TERDETEKSI\n"
            f"Subjek: Orang ID #{item.id_orang}\n"
            f"Lokasi: {config.NAMA_LOKASI}\n"
            f"Waktu: {sekarang.strftime('%d-%m-%Y %H:%M:%S')}\n"
            f"Status: {teks_alasan_jatuh(item.detektor)}.\n"
            "Mohon segera cek kondisi di lokasi."
        )
        item.waktu_notif_terakhir = t
        self.notifier.kirim_foto(path_foto, pesan) if path_foto else self.notifier.kirim_teks(pesan)

    @staticmethod
    def _simpan_foto(frame, waktu: datetime) -> Optional[str]:
        """Simpan frame kejadian ke captures/. Memakai imencode agar aman untuk path non-ASCII (Windows)."""
        os.makedirs(config.FOLDER_CAPTURE, exist_ok=True)
        nama = f"jatuh_{waktu.strftime('%Y%m%d_%H%M%S_%f')}.jpg"
        path = os.path.join(str(config.FOLDER_CAPTURE), nama)
        try:
            ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 90])
            if not ok:
                raise RuntimeError("Encoding JPEG gagal")
            with open(path, "wb") as f:
                f.write(buf.tobytes())
            log.info("Foto bukti disimpan: %s", path)
            return path
        except Exception as galat:  # noqa: BLE001
            log.error("Gagal menyimpan foto bukti: %s", galat)
            return None


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-7s | %(message)s",
        datefmt="%H:%M:%S",
    )
    sumber = config.VIDEO_SOURCE
    if isinstance(sumber, str) and not sumber.lower().startswith(("rtsp://", "rtsps://", "http://", "https://")):
        if not os.path.isfile(sumber):
            log.error("VIDEO_SOURCE='%s' bukan URL RTSP dan file-nya tidak ditemukan. "
                      "Periksa file .env Anda.", sumber)
            sys.exit(1)
    AplikasiDeteksi().jalankan()


if __name__ == "__main__":
    main()
