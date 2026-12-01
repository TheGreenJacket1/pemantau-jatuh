import re
import threading
from pathlib import Path

import pytest

from conftest import H

WEB = Path(__file__).resolve().parent.parent / "web"
WEB_RAMAH = Path(__file__).resolve().parent.parent / "web_ramah"
SEMUA_HTML = sorted(list(WEB.glob("*.html")) + list(WEB_RAMAH.glob("*.html")))


def _direktif(csp: str, nama: str) -> str:
    for bagian in csp.split(";"):
        bagian = bagian.strip()
        if bagian.startswith(nama + " ") or bagian == nama:
            return bagian
    return ""


def test_csp_script_tanpa_unsafe_inline(klien):
    csp = klien.get("/akun").headers["content-security-policy"]
    script = _direktif(csp, "script-src")
    assert script == "script-src 'self'", csp
    assert "unsafe-eval" not in csp
    assert _direktif(csp, "script-src-attr") == "script-src-attr 'none'"


@pytest.mark.parametrize("berkas", SEMUA_HTML, ids=lambda p: f"{p.parent.name}/{p.name}")
def test_html_tanpa_skrip_atau_handler_inline(berkas):
    teks = berkas.read_text(encoding="utf-8")
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", teks, re.I), "skrip inline masih ada"
    assert not re.search(r"<[a-z][^>]*\son[a-z]+\s*=", teks, re.I), "atribut handler inline masih ada"


def test_semua_aset_yang_dirujuk_html_disajikan(klien):
    jumlah = 0
    for html in SEMUA_HTML:
        klien.cookies.set("tampilan", "ramah" if html.parent == WEB_RAMAH else "klasik")
        for url in sorted(set(re.findall(r'<script[^>]+src="(/aset/[^"]+)"', html.read_text(encoding="utf-8")))):
            r = klien.get(url)
            assert r.status_code == 200, (html.parent.name, url)
            assert r.headers["content-type"].startswith("application/javascript"), url
            assert len(r.content) > 0, url
            jumlah += 1
    assert jumlah, "tidak ada rujukan aset"


@pytest.mark.parametrize("nama", [
    "%2e%2e%2fserver.py", "..%5cserver.py", "server.py", "tidak-ada.js", "AKUN.js", "a.js%00.py", "x" * 80 + ".js",
])
def test_rute_aset_menolak_traversal_dan_nama_asing(klien, nama):
    assert klien.get("/aset/" + nama).status_code == 404


def test_batas_global_pendaftaran_membatasi_enumerasi(klien, monkeypatch):
    from fastapi.testclient import TestClient
    import multiuser
    monkeypatch.setattr(multiuser, "BATAS_DAFTAR_GLOBAL", 3)

    def daftar(c, nama, email):
        return c.post("/api/akun/daftar", headers=H, json={
            "username": nama, "email": email, "password": "kata-sandi-uji-aman-2026"})

    assert daftar(klien, "pengguna_g", "g@example.test").status_code == 200
    # Tiap klien memakai IP berbeda sehingga batas per-IP (10) tidak ikut terpicu.
    klien_ip = [TestClient(klien.app, client=(f"10.9.0.{i}", 5000 + i)) for i in range(1, 6)]
    kode = [daftar(c, "pengguna_g", f"g{i}@example.test").status_code for i, c in enumerate(klien_ip)]
    assert kode == [409, 409, 409, 429, 429], kode

def test_buka_db_konkuren_menjaga_hitungan_referensi(tmp_path):
    import monitor_pengguna
    kelas = next(c for c in vars(monitor_pengguna).values()
                 if isinstance(c, type) and hasattr(c, "buka_db"))
    p = object.__new__(kelas)
    p.lock = threading.RLock()
    p.root = tmp_path

    class DbPalsu:
        ditutup = False

        def tutup(self):
            self.ditutup = True

    db = DbPalsu()
    item = {"db": db, "db_refs": 0, "db_cond": threading.Condition(p.lock), "menutup": False}
    p.mesin = {7: item}
    galat = []

    def kerja():
        try:
            for _ in range(300):
                with p.buka_db(7) as d:
                    assert d is db
        except Exception as e:  # noqa: BLE001
            galat.append(e)

    utas = [threading.Thread(target=kerja) for _ in range(12)]
    [t.start() for t in utas]
    [t.join(20) for t in utas]
    assert not galat, galat
    assert item["db_refs"] == 0
    assert not db.ditutup


def test_buka_db_tidak_memakai_item_yang_sedang_menutup(tmp_path):
    import monitor_pengguna
    kelas = next(c for c in vars(monitor_pengguna).values()
                 if isinstance(c, type) and hasattr(c, "buka_db"))
    p = object.__new__(kelas)
    p.lock = threading.RLock()
    p.root = tmp_path
    item = {"db": object(), "db_refs": 0, "db_cond": threading.Condition(p.lock), "menutup": True}
    p.mesin = {9: item}
    with p.buka_db(9) as d:  # tidak ada berkas DB di disk -> None, bukan db yang sedang ditutup
        assert d is None
    assert item["db_refs"] == 0
