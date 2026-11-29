import importlib
import shutil
import sys

import pytest

from conftest import RAIZ


def siapkan(tmp_path, hapus=None):
    p = importlib.import_module("patch_proyek")
    importlib.reload(p)
    p.DIR = tmp_path
    p.galat.clear()
    gabung = lambda d: "class X:\n" + "\n".join(lama for label, lama, baru in d if label != hapus) + "\n"
    (tmp_path / "main.py").write_text(gabung(p.MAIN), encoding="utf-8")
    (tmp_path / "telegram_notifier.py").write_text(gabung(p.TELEGRAM), encoding="utf-8")
    (tmp_path / "config.py").write_text("import os\n", encoding="utf-8")
    return p


def jalankan(p):
    p.terapkan("main.py", p.MAIN); p.tambah_config(); p.terapkan("telegram_notifier.py", p.TELEGRAM)


def test_patch_terapkan_idempoten(tmp_path):
    p = siapkan(tmp_path)
    jalankan(p)
    assert not p.galat
    awal = {n: (tmp_path / n).read_text(encoding="utf-8") for n in ("main.py", "config.py", "telegram_notifier.py")}
    assert "petunjuk: Optional[str] = None" in awal["main.py"] and "setelah=None" in awal["telegram_notifier.py"]
    assert "PENGAWAS_BATAS_DETIK" in awal["config.py"] and "WEB_TOKEN" in awal["config.py"]
    assert (tmp_path / "main.py.bak_sebelum_web").exists()
    jalankan(p)
    for n, s in awal.items():
        assert (tmp_path / n).read_text(encoding="utf-8") == s


def test_patch_gagal_bersih_bila_pola_hilang(tmp_path):
    p = siapkan(tmp_path, hapus="buat_placeholder: tampil_keluar")
    before = (tmp_path / "main.py").read_text(encoding="utf-8")
    p.terapkan("main.py", p.MAIN)
    assert p.galat and (tmp_path / "main.py").read_text(encoding="utf-8") == before
