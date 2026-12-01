"""Pilihan tampilan: klasik (bawaan) dan ramah lansia, dipilih lewat cookie 'tampilan'."""
import pytest


def test_bawaan_klasik_tanpa_lapisan_ramah(klien):
    html = klien.get("/akun").text
    assert "/aset/ramah.css" not in html and "/aset/ramah.js" not in html
    assert "Klasik (dipakai)" in html and "pilih=ramah" in html


def test_ganti_ke_ramah_lalu_kembali(klien):
    r = klien.get("/tampilan?pilih=ramah&kembali=/akun", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/akun"
    assert "tampilan=ramah" in r.headers["set-cookie"] and "HttpOnly" in r.headers["set-cookie"]
    html = klien.get("/akun").text                       # klien menyimpan cookie
    assert "/aset/ramah.css" in html and "/aset/ramah.js" in html
    assert "Ramah lansia (dipakai)" in html and "pilih=klasik" in html
    r = klien.get("/tampilan?pilih=klasik&kembali=/akun", follow_redirects=False)
    assert "/aset/ramah.css" not in klien.get("/akun").text


@pytest.mark.parametrize("kembali", ["https://jahat.example", "//jahat.example", "/api/status", "javascript:1", ""])
def test_kembali_hanya_halaman_aman(klien, kembali):
    r = klien.get("/tampilan", params={"pilih": "ramah", "kembali": kembali}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"


def test_pilihan_tidak_sah_diabaikan(klien):
    r = klien.get("/tampilan?pilih=../../etc&kembali=/", follow_redirects=False)
    assert r.status_code == 303 and "set-cookie" not in r.headers
    klien.cookies.set("tampilan", "ngawur")
    assert "Klasik (dipakai)" in klien.get("/akun").text


def test_aset_mengikuti_tampilan_dan_jatuh_ke_klasik(klien):
    klasik = klien.get("/aset/pantau-1.js")
    assert klasik.status_code == 200 and "Cookie" in klasik.headers["vary"]
    assert klien.get("/aset/ramah.css").status_code == 404          # lapisan ramah tidak bocor ke klasik
    klien.cookies.set("tampilan", "ramah")
    ramah = klien.get("/aset/pantau-1.js")
    assert ramah.status_code == 200 and ramah.content != klasik.content
    assert klien.get("/aset/index-2.js").status_code == 200          # tidak ada di web_ramah: jatuh ke web/
    assert klien.get("/aset/tampilan.css").status_code == 200


def test_pilihan_tampilan_mudah_ditemukan_di_header(klien):
    html = klien.get("/akun").text
    assert html.index('class="pilih-tampilan"') < html.index("</header>")
    assert 'aria-current="page"' in html
    assert "Pakai Ramah lansia" in html
