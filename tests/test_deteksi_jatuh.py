"""Tes perilaku detektor jatuh dengan pose buatan yang diberi getaran (jitter) seperti keluaran MediaPipe asli.

Latar belakang: pada versi lama, orang yang jatuh lalu terbaring DIAM tetap hanya berstatus kuning (WASPADA),
karena getaran titik tubuh dihitung sebagai "gerak aktif" sehingga timer validasi selalu dibatalkan.
"""
import math
import random

import pytest

import config

# Nilai bawaan config.py asli (conftest memakai config tiruan dengan angka berbeda).
BAWAAN = dict(
    VISIBILITAS_TITIK=0.5, VISIBILITAS_KOTAK=0.3, SUDUT_HORIZONTAL=55.0, RASIO_ASPEK_HORIZONTAL=1.25,
    SUDUT_MINIMAL_UNTUK_ASPEK=30.0, JENDELA_PENURUNAN=1.0, AMBANG_PENURUNAN=0.30, MASA_BERLAKU_PENURUNAN=2.0,
    JENDELA_TRANSISI_JATUH=1.0, DURASI_TIMER_DIAM=5.0, AMBANG_GERAK=0.25, DURASI_GERAK_BATAL=0.6,
    JEDA_ABAIKAN_GERAK=1.0, DURASI_BANGUN_BATAL=1.5, DURASI_PULIH_OTOMATIS=3.0, BATAS_POSE_HILANG=3.0,
    DURASI_MAKS_TIDAK_BANGUN=20.0,
)

W, H, L = 640, 480, 300
# Posisi titik tubuh: (jarak dari kepala ke arah kaki, geser samping), dalam satuan panjang tubuh.
TUBUH = {0: (0.0, 0), 11: (0.15, -.1), 12: (0.15, .1), 13: (0.3, -.12), 14: (0.3, .12), 15: (0.42, -.12),
         16: (0.42, .12), 23: (0.5, -.07), 24: (0.5, .07), 25: (0.75, -.07), 26: (0.75, .07), 27: (0.97, -.07),
         28: (0.97, .07), 31: (1.0, -.06), 32: (1.0, .06)}


class _LM:
    def __init__(self, x, y, v):
        self.x, self.y, self.visibility = x, y, v


def _landmark(poros, sudut, jitter, rng, poros_pinggul=False, tangan=0.0, t=0.0):
    th = math.radians(sudut)
    if poros_pinggul:
        poros = (poros[0] + 0.5 * L * math.sin(th), poros[1] + 0.5 * L * math.cos(th))
    kepala = (poros[0] + L * math.sin(th), poros[1] - L * math.cos(th))
    arah = ((poros[0] - kepala[0]) / L, (poros[1] - kepala[1]) / L)
    samping = (-arah[1], arah[0])
    hasil = []
    for i in range(33):
        u, v = TUBUH.get(i, (0.02, 0.0))
        x = kepala[0] + arah[0] * u * L + samping[0] * v * L + rng.gauss(0, jitter)
        y = kepala[1] + arah[1] * u * L + samping[1] * v * L + rng.gauss(0, jitter)
        if tangan and 13 <= i <= 22:      # tangan bergerak, mis. memegang bagian tubuh yang sakit
            f = 1.0 if i >= 15 else 0.5
            x += f * tangan * math.sin(t * 2 * math.pi * 1.3 + i)
            y += f * tangan * math.cos(t * 2 * math.pi * 0.9 + i)
        hasil.append(_LM(x / W, y / H, 0.95 if i in TUBUH else 0.0))
    return hasil


def _jalankan(naskah, seed, fps=15, jitter_baring=5.0, kembalikan_status=False):
    """naskah: daftar (durasi, sudut_awal, sudut_akhir, poros_awal, poros_akhir, terlihat[, poros_pinggul[, tangan]])."""
    import main
    rng = random.Random(seed)
    pelacak = main.PelacakMultiOrang()
    t, jatuh = 100.0, False
    for langkah in naskah:
        dur, a0, a1, p0, p1, terlihat = langkah[:6]
        pinggul = len(langkah) > 6 and langkah[6]
        tangan = langkah[7] if len(langkah) > 7 else 0.0
        n = max(1, int(dur * fps))
        for k in range(n):
            r = (k + 1) / n
            sudut = a0 + (a1 - a0) * r
            poros = (p0[0] + (p1[0] - p0[0]) * r, p0[1] + (p1[1] - p0[1]) * r)
            daftar = []
            if terlihat:
                jit = jitter_baring if sudut > 45 else 1.5
                h = main.analisis_pose(_landmark(poros, sudut, jit, rng, pinggul, tangan, t), W, H)
                daftar = [h] if h else []
            jatuh |= bool(pelacak.perbarui(daftar, t))
            t += 1.0 / fps
    if kembalikan_status:
        return jatuh, pelacak.status_tertinggi()[0]
    return jatuh


K = (300, 460)          # posisi kaki
P = (300, 310)          # posisi pinggul saat berdiri
G = (300, 410)          # posisi pinggul korban yang duduk di lantai
JATUH = {
    "jatuh cepat lalu diam": [(3, 0, 0, K, K, 1), (0.7, 0, 88, K, K, 1), (12, 88, 88, K, K, 1)],
    "jatuh lambat 1.6 detik": [(3, 0, 0, K, K, 1), (1.6, 0, 85, K, K, 1), (12, 85, 85, K, K, 1)],
    "pose hilang saat jatuh": [(3, 0, 0, K, K, 1), (0.3, 0, 28, K, K, 1), (0.9, 28, 80, K, K, 0),
                               (12, 85, 85, K, K, 1)],
    "meronta lalu diam": [(3, 0, 0, K, K, 1), (0.7, 0, 88, K, K, 1), (1.5, 88, 88, K, K, 1),
                          (2, 88, 70, K, (320, 460), 1), (2, 70, 88, (320, 460), K, 1), (12, 88, 88, K, K, 1)],
    # Korban bergerak setelah jatuh (memegang bagian yang sakit, setengah duduk, meringkuk, tertutup).
    "setengah duduk pegang kaki lalu rebah": [(3, 0, 0, K, K, 1), (0.7, 0, 88, K, K, 1), (1, 88, 88, K, K, 1),
                                              (1, 88, 40, K, K, 1), (4, 40, 40, K, K, 1, 0, 40),
                                              (1, 40, 88, K, K, 1), (12, 88, 88, K, K, 1)],
    "meringkuk dan tangan terus bergerak": [(3, 0, 0, K, K, 1), (0.7, 0, 88, K, K, 1), (5, 88, 60, K, K, 1, 0, 35),
                                            (5, 60, 88, K, K, 1, 0, 35), (5, 88, 65, K, K, 1, 0, 35),
                                            (10, 65, 80, K, K, 1, 0, 35)],
    "duduk di lantai memegang kaki": [(3, 0, 0, K, K, 1), (0.7, 0, 88, K, K, 1), (1, 88, 88, K, K, 1),
                                      (1.5, 88, 15, G, G, 1, 1), (25, 15, 15, G, G, 1, 1, 40)],
    "tertutup perabot 6 detik": [(3, 0, 0, K, K, 1), (0.7, 0, 88, K, K, 1), (1, 88, 88, K, K, 1),
                                 (6, 88, 88, K, K, 0), (3, 88, 88, K, K, 1)],
}
BUKAN_JATUH = {
    "duduk cepat": [(3, 0, 0, K, K, 1), (0.6, 0, 20, K, (300, 330), 1), (12, 20, 20, (300, 330), (300, 330), 1)],
    "rebahan di kasur": [(3, 0, 0, K, K, 1), (1.5, 0, 8, K, (300, 400), 1), (3, 8, 8, (300, 400), (300, 400), 1),
                         (1.5, 8, 85, (300, 310), (300, 310), 1, 1), (15, 85, 85, (300, 310), (300, 310), 1, 1)],
    "duduk di lantai lalu berbaring": [(3, 0, 0, P, P, 1, 1), (2, 0, 10, P, (300, 420), 1, 1),
                                       (3, 10, 10, (300, 420), (300, 420), 1, 1),
                                       (1, 10, 85, (300, 420), (300, 420), 1, 1),
                                       (15, 85, 85, (300, 420), (300, 420), 1, 1)],
    "membungkuk": [(3, 0, 0, K, K, 1), (1, 0, 50, K, K, 1), (2, 50, 50, K, K, 1), (1, 50, 0, K, K, 1),
                   (5, 0, 0, K, K, 1)],
    "jatuh lalu bangun lagi": [(3, 0, 0, K, K, 1), (0.7, 0, 88, K, K, 1), (2, 88, 88, K, K, 1),
                               (1.5, 88, 0, K, K, 1), (8, 0, 0, K, K, 1)],
    "jatuh, meronta, lalu berdiri": [(3, 0, 0, K, K, 1), (0.7, 0, 88, K, K, 1), (3, 88, 60, K, K, 1, 0, 35),
                                     (2, 60, 0, K, K, 1), (10, 0, 0, K, K, 1)],
    "duduk di lantai, tangan bergerak": [(3, 0, 0, P, P, 1, 1), (2, 0, 10, P, (300, 420), 1, 1),
                                         (30, 10, 10, (300, 420), (300, 420), 1, 1, 40)],
}


@pytest.fixture(autouse=True)
def _config_asli(monkeypatch):
    for k, v in BAWAAN.items():
        monkeypatch.setattr(config, k, v, raising=False)


@pytest.mark.parametrize("nama", list(JATUH))
@pytest.mark.parametrize("fps,jitter", [(15, 5.0), (8, 8.0)])
def test_jatuh_menjadi_merah(nama, fps, jitter):
    terdeteksi = sum(_jalankan(JATUH[nama], seed, fps, jitter) for seed in range(5))
    assert terdeteksi == 5, f"{nama}: hanya {terdeteksi}/5 menjadi JATUH"


@pytest.mark.parametrize("nama", list(BUKAN_JATUH))
def test_bukan_jatuh_tidak_merah(nama):
    alarm = sum(_jalankan(BUKAN_JATUH[nama], seed) for seed in range(5))
    assert alarm == 0, f"{nama}: {alarm}/5 alarm palsu"


def test_status_merah_bertahan_saat_korban_duduk_di_lantai():
    naskah = [(3, 0, 0, K, K, 1), (0.7, 0, 88, K, K, 1), (8, 88, 88, K, K, 1), (1.5, 88, 15, G, G, 1, 1),
              (15, 15, 15, G, G, 1, 1, 40)]
    for seed in range(3):
        jatuh, status = _jalankan(naskah, seed, kembalikan_status=True)
        assert jatuh and status == "JATUH"


def test_status_kembali_aman_saat_korban_berdiri():
    naskah = [(3, 0, 0, K, K, 1), (0.7, 0, 88, K, K, 1), (8, 88, 88, K, K, 1), (1.5, 88, 0, K, K, 1),
              (6, 0, 0, K, K, 1)]
    for seed in range(3):
        jatuh, status = _jalankan(naskah, seed, kembalikan_status=True)
        assert jatuh and status == "AMAN"
