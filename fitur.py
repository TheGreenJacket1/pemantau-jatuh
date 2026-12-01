"""fitur.py: ringkasan fitur dari jejak per orang. Dipakai mesin, database, web, dan pelatihan agar definisinya SELALU sama.

Satu baris jejak: (t, sudut_torso, rasio_aspek, penurunan, gerak, horizontal)
"""
import math
from typing import Dict, List, Sequence

NAMA_FITUR = ["penurunan_maks", "sudut_maks", "sudut_akhir", "rasio_maks", "gerak_rata",
              "gerak_maks", "gerak_akhir", "frak_horizontal", "durasi"]


def _angka_aman(nilai) -> float:
    try:
        x = float(nilai)
    except (TypeError, ValueError):
        return 0.0
    return x if math.isfinite(x) else 0.0


def hitung_metrik(baris: Sequence[Sequence[float]]) -> Dict[str, float]:
    """Ringkas jejak menjadi angka. Dict kosong jika data kurang dari 3 baris."""
    n = len(baris)
    if n < 3:
        return {}
    t = [b[0] for b in baris]
    sudut = [b[1] for b in baris]
    rasio = [b[2] for b in baris]
    turun = [b[3] for b in baris]
    gerak = [b[4] for b in baris]
    hor = [b[5] for b in baris]
    batas = t[-1] - 1.5
    akhir = [i for i in range(n) if t[i] >= batas] or [n - 1]
    return {
        "penurunan_maks": round(max(turun), 4),
        "sudut_maks": round(max(sudut), 2),
        "sudut_akhir": round(sum(sudut[i] for i in akhir) / len(akhir), 2),
        "rasio_maks": round(max(rasio), 3),
        "gerak_rata": round(sum(gerak) / n, 4),
        "gerak_maks": round(max(gerak), 4),
        "gerak_akhir": round(sum(gerak[i] for i in akhir) / len(akhir), 4),
        "frak_horizontal": round(sum(hor) / n, 3),
        "durasi": round(t[-1] - t[0], 2),
    }


def ke_vektor(metrik: Dict[str, float]) -> List[float]:
    return [_angka_aman(metrik.get(k, 0.0)) for k in NAMA_FITUR]


def jejak_relatif(baris: Sequence[Sequence[float]]) -> List[List[float]]:
    """Waktu absolut menjadi detik relatif terhadap baris terakhir (<= 0)."""
    if not baris:
        return []
    akhir = baris[-1][0]
    return [[round(b[0] - akhir, 3), round(b[1], 2), round(b[2], 3), round(b[3], 4), round(b[4], 4), int(b[5])]
            for b in baris]


def aman_csv(nilai) -> str:
    """Netralkan awalan formula spreadsheet (anti CSV Formula Injection / CWE-1236)."""
    if nilai is None:
        return ""
    teks = str(nilai)
    if teks and teks[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + teks
    return teks
