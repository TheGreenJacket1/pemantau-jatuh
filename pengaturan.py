"""pengaturan.py: parameter yang bisa diubah lewat web tanpa restart, disimpan ke data/pengaturan.json."""
import json
import logging
import os
from typing import Any, Dict

import config

log = logging.getLogger("pengaturan")

SPEC = [
    dict(kunci="SUDUT_HORIZONTAL", label="Sudut dianggap terbaring", min=30, maks=85, langkah=1, satuan="derajat",
         kelompok="Postur", desk="Naikkan jika orang membungkuk sering dianggap terbaring."),
    dict(kunci="RASIO_ASPEK_HORIZONTAL", label="Rasio lebar/tinggi terbaring", min=0.8, maks=2.5, langkah=0.05, satuan="",
         kelompok="Postur", desk="Dipakai bersama sudut minimal di bawah."),
    dict(kunci="SUDUT_MINIMAL_UNTUK_ASPEK", label="Sudut minimal untuk rasio", min=10, maks=60, langkah=1, satuan="derajat",
         kelompok="Postur", desk="Rasio hanya dihitung bila sudut torso minimal sebesar ini."),
    dict(kunci="AMBANG_PENURUNAN", label="Ambang penurunan mendadak", min=0.1, maks=0.9, langkah=0.01, satuan="x tinggi tubuh",
         kelompok="Penurunan", desk="Turunkan jika jatuh asli lolos. Naikkan jika duduk cepat dianggap jatuh."),
    dict(kunci="JENDELA_PENURUNAN", label="Jendela waktu penurunan", min=0.3, maks=3.0, langkah=0.1, satuan="detik",
         kelompok="Penurunan", desk="Penurunan diukur dalam rentang waktu ini."),
    dict(kunci="MASA_BERLAKU_PENURUNAN", label="Masa berlaku penurunan", min=0.5, maks=6.0, langkah=0.1, satuan="detik",
         kelompok="Penurunan", desk="Postur terbaring harus muncul dalam rentang ini setelah penurunan."),
    dict(kunci="DURASI_TIMER_DIAM", label="Timer diam sebelum JATUH", min=1, maks=60, langkah=1, satuan="detik",
         kelompok="Validasi", desk="Makin kecil makin cepat peringatan, tetapi alarm palsu bertambah."),
    dict(kunci="AMBANG_GERAK", label="Ambang gerak aktif", min=0.05, maks=1.5, langkah=0.01, satuan="tinggi tubuh/detik",
         kelompok="Validasi", desk="Turunkan agar gerakan kecil ikut mengulang timer diam."),
    dict(kunci="DURASI_GERAK_BATAL", label="Lama gerak untuk mengulang timer", min=0.1, maks=3.0, langkah=0.1, satuan="detik",
         kelompok="Validasi", desk="Gerak aktif terakumulasi selama ini mengulang timer diam dari awal."),
    dict(kunci="JEDA_ABAIKAN_GERAK", label="Abaikan gerak setelah benturan", min=0.0, maks=3.0, langkah=0.1, satuan="detik",
         kelompok="Validasi", desk="Guncangan sesaat setelah jatuh tidak dihitung sebagai pulih."),
    dict(kunci="DURASI_BANGUN_BATAL", label="Lama berdiri untuk membatalkan", min=0.3, maks=5.0, langkah=0.1, satuan="detik",
         kelompok="Validasi", desk="Orang BERDIRI terus-menerus selama ini membatalkan validasi. Duduk di lantai tidak membatalkan."),
    dict(kunci="DURASI_MAKS_TIDAK_BANGUN", label="Batas waktu tidak bangun", min=0, maks=120, langkah=1, satuan="detik",
         kelompok="Validasi", desk="Setelah jatuh, bila tidak berdiri selama ini, status JATUH walau masih bergerak. 0 = mati."),
    dict(kunci="DURASI_PULIH_OTOMATIS", label="Lama tegak untuk status AMAN", min=0.5, maks=30, langkah=0.5, satuan="detik",
         kelompok="Validasi", desk="Setelah status JATUH, berdiri selama ini mengembalikan ke AMAN."),
    dict(kunci="BATAS_POSE_HILANG", label="Batas orang tidak terlihat", min=1, maks=30, langkah=0.5, satuan="detik",
         kelompok="Validasi", desk="Orang hilang dari kamera lebih lama dari ini dianggap pergi."),
    dict(kunci="COOLDOWN_NOTIFIKASI", label="Jeda antar notifikasi", min=0, maks=600, langkah=5, satuan="detik",
         kelompok="Notifikasi", desk="Per orang. Foto bukti tetap disimpan walau notifikasi ditahan."),
]
_PETA = {s["kunci"]: s for s in SPEC}
BAWAAN: Dict[str, Any] = {k: getattr(config, k) for k in _PETA}


def nilai_sekarang() -> Dict[str, Any]:
    return {k: getattr(config, k) for k in _PETA}


def _validasi(nilai: Dict[str, Any]) -> Dict[str, float]:
    bersih: Dict[str, float] = {}
    for kunci, mentah in nilai.items():
        if kunci not in _PETA:
            raise ValueError(f"Parameter tidak dikenal: {kunci}")
        spek = _PETA[kunci]
        try:
            angka = float(mentah)
        except (TypeError, ValueError):
            raise ValueError(f"{kunci}: bukan angka")
        if angka != angka or angka in (float("inf"), float("-inf")):
            raise ValueError(f"{kunci}: angka tidak valid")
        if not (spek["min"] <= angka <= spek["maks"]):
            raise ValueError(f"{kunci}: harus antara {spek['min']} dan {spek['maks']}")
        bersih[kunci] = angka
    return bersih


def terapkan(nilai: Dict[str, Any], simpan_ke_file: bool = True) -> Dict[str, float]:
    """Validasi lalu terapkan langsung ke config (berlaku pada frame berikutnya)."""
    bersih = _validasi(nilai)
    for k, v in bersih.items():
        setattr(config, k, v)
    if simpan_ke_file:
        _simpan()
    return bersih


def reset_bawaan() -> None:
    for k, v in BAWAAN.items():
        setattr(config, k, v)
    try:
        os.remove(config.FILE_PENGATURAN)
    except FileNotFoundError:
        pass


def _simpan() -> None:
    os.makedirs(config.FOLDER_DATA, exist_ok=True)
    beda = {k: v for k, v in nilai_sekarang().items() if v != BAWAAN[k]}
    tmp = str(config.FILE_PENGATURAN) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(beda, f, indent=2, ensure_ascii=False)
    os.replace(tmp, config.FILE_PENGATURAN)


def muat() -> None:
    """Muat pengaturan tersimpan. Nilai tidak valid diabaikan dengan peringatan."""
    try:
        with open(config.FILE_PENGATURAN, "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return
    except (OSError, ValueError) as galat:
        log.warning("File pengaturan tidak terbaca (%s). Memakai nilai bawaan.", galat)
        return
    if not isinstance(data, dict):
        return
    for k, v in data.items():
        try:
            terapkan({k: v}, simpan_ke_file=False)
        except ValueError as galat:
            log.warning("Pengaturan tersimpan diabaikan: %s", galat)
    log.info("Pengaturan tersimpan dimuat dari %s", config.FILE_PENGATURAN)
