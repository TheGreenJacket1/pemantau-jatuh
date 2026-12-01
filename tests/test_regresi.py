"""Tes regresi untuk perbaikan keamanan, ketahanan, dan DevOps. Semuanya cepat dan tanpa jaringan/kamera."""
import math
import re
import threading
import time
from pathlib import Path

import pytest

from conftest import H, RAIZ

import fitur
import keamanan_url as ku


# ---------- SSRF ----------
@pytest.mark.parametrize("ip", ["fec0::1", "64:ff9b:1::1", "::ffff:127.0.0.1", "127.0.0.1", "169.254.169.254",
                                "::1", "0.0.0.0", "224.0.0.1"])
def test_ip_berbahaya_ditolak(ip):
    with pytest.raises(ku.URLTidakAman):
        ku.periksa_ip(ip, 80, ku.KebijakanURL(izinkan_privat=True))


def test_ip_privat_ditolak_di_cloud_dan_publik_lolos():
    with pytest.raises(ku.URLTidakAman):
        ku.periksa_ip("192.168.1.10", 8080, ku.KebijakanURL(izinkan_privat=False))
    ku.periksa_ip("8.8.8.8", 80, ku.KebijakanURL(izinkan_privat=False))


# ---------- parser MJPEG ----------
class RespPalsu:
    def __init__(self, data: bytes, ukuran=7):
        self._d, self._u = data, ukuran

    def read1(self, n):
        out, self._d = self._d[:self._u], self._d[self._u:]
        return out


def _jpeg_dengan_thumbnail_exif() -> bytes:
    thumb = b"\xff\xd8\xff\xdb\x00\x04ab\xff\xd9"            # "thumbnail" berisi marker FF D9
    app1 = b"Exif\x00\x00" + thumb
    seg_app1 = b"\xff\xe1" + (len(app1) + 2).to_bytes(2, "big") + app1
    sos = b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00"
    scan = b"\x11\x22\x33\x44\x55"
    return b"\xff\xd8" + seg_app1 + sos + scan + b"\xff\xd9"


def test_mjpeg_tidak_terpotong_oleh_ffd9_di_thumbnail_exif():
    frame = _jpeg_dengan_thumbnail_exif()
    aliran = b"--frame\r\n\r\n" + frame + b"\r\n--frame\r\n\r\n" + frame + b"\r\n"
    hasil = list(ku.iter_mjpeg(RespPalsu(aliran)))
    assert hasil == [frame, frame]


# ---------- CSV & fitur ----------
@pytest.mark.parametrize("nilai,harapan", [("=1+1", "'=1+1"), ("+x", "'+x"), ("-x", "'-x"), ("@SUM(A1)", "'@SUM(A1)"),
                                           ("biasa", "biasa"), (None, "")])
def test_aman_csv(nilai, harapan):
    assert fitur.aman_csv(nilai) == harapan


def test_ke_vektor_tahan_nan_inf_none():
    kotor = {k: v for k, v in zip(fitur.NAMA_FITUR, [None, float("nan"), float("inf"), "x", -float("inf"), 1, 2, 3, 4])}
    vektor = fitur.ke_vektor(kotor)
    assert len(vektor) == len(fitur.NAMA_FITUR) and all(math.isfinite(x) for x in vektor)


# ---------- pengawas dengan config tiruan ----------
def test_pengawas_tidak_crash_dengan_config_tiruan(db, mesin, monkeypatch):
    import pengawas
    monkeypatch.setattr(pengawas, "INTERVAL", 0.01)
    galat = []
    lama = threading.excepthook
    threading.excepthook = lambda a: galat.append(a)
    try:
        p = pengawas.Pengawas(mesin, db, mesin.notifier, config_override={"x": 1})
        p.mulai()
        time.sleep(0.15)
        p.hentikan()
    finally:
        threading.excepthook = lama
    assert galat == []


# ---------- rate limit akun ----------
def _daftar(c, nama, email):
    return c.post("/api/akun/daftar", headers=H, json={
        "username": nama, "email": email, "password": "kata-sandi-uji-aman-2026"})


def _masuk(c, nama, sandi):
    return c.post("/api/akun/masuk", headers=H, json={"username": nama, "password": sandi})


def test_daftar_gagal_tidak_menghabiskan_atau_mereset_bucket_login(klien):
    assert _daftar(klien, "akun_rl", "rl@example.test").status_code == 200
    klien.post("/api/akun/keluar", headers=H)
    for _ in range(5):
        assert _masuk(klien, "akun_rl", "salah-salah-salah").status_code == 401
    assert _masuk(klien, "akun_rl", "kata-sandi-uji-aman-2026").status_code == 429       # bucket login penuh
    assert _daftar(klien, "akun_lain", "lain@example.test").status_code == 200           # pendaftaran sendiri tetap jalan
    klien.post("/api/akun/keluar", headers=H)
    assert _masuk(klien, "akun_rl", "kata-sandi-uji-aman-2026").status_code == 429       # daftar TIDAK mereset counter login


def test_bucket_daftar_terpisah_dari_login(klien):
    assert _daftar(klien, "akun_dup", "dup@example.test").status_code == 200
    klien.post("/api/akun/keluar", headers=H)
    for _ in range(10):
        assert _daftar(klien, "akun_dup", "dup2@example.test").status_code == 409
    assert _daftar(klien, "akun_dup", "dup3@example.test").status_code == 429
    assert _masuk(klien, "akun_dup", "kata-sandi-uji-aman-2026").status_code == 200


# ---------- DevOps & frontend (uji statis) ----------
def _baca(rel):
    return (Path(RAIZ) / rel).read_text(encoding="utf-8")


def test_render_tidak_mempercayai_semua_proxy():
    isi = _baca("render.yaml")
    m = re.search(r"key: FORWARDED_ALLOW_IPS\s*\n\s*value: \"([^\"]+)\"", isi)
    assert m and m.group(1).strip() != "*"


def test_dockerfile_tidak_berjalan_sebagai_root_permanen():
    d = _baca("Dockerfile")
    assert "useradd" in d and "ENTRYPOINT" in d
    sh = (Path(RAIZ) / "docker-entrypoint.sh").read_bytes()
    assert b"\r\n" not in sh and b"setpriv" in sh          # CRLF merusak shebang di Linux


def test_ci_workflow_ada_dan_izin_minimal():
    ci = _baca(".github/workflows/ci.yml")
    assert "pytest" in ci and "pip-audit" in ci and "contents: read" in ci


def test_dashboard_tetap_polling_saat_tab_tersembunyi():
    # Alarm jatuh tidak boleh bergantung pada tab yang terlihat.
    for f in ("web/index.html", "web/pantau.html"):
        assert "if(document.hidden)return" not in _baca(f).replace(" ", "")


def test_dashboard_memakai_dialog_bukan_confirm_memblokir():
    for f in ("web/index.html", "web/pantau.html"):
        isi = re.sub(r"/\*.*?\*/", "", _baca(f), flags=re.S).replace("window.confirm(", "")
        assert not re.search(r"(?<![A-Za-z.])confirm\(", isi) and "<dialog" in isi
