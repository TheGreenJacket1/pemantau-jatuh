"""Tes lapisan ramah lansia: aset termuat, ukuran dasar, target sentuh, dan rasio kontras warna inti."""
import re
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parent.parent / "web_ramah"
CSS = (WEB / "aset" / "ramah.css").read_text(encoding="utf-8")


def _luminans(hex_):
    hex_ = hex_.lstrip("#")
    if len(hex_) == 3:
        hex_ = "".join(c * 2 for c in hex_)
    kanal = []
    for i in (0, 2, 4):
        c = int(hex_[i:i + 2], 16) / 255
        kanal.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * kanal[0] + 0.7152 * kanal[1] + 0.0722 * kanal[2]


def _rasio(a, b):
    la, lb = sorted((_luminans(a), _luminans(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def _token(nama):
    blok = CSS.split("}", 1)[0]          # blok :root pertama
    m = re.search(r"--" + re.escape(nama) + r":(#[0-9A-Fa-f]{3,6})", blok)
    assert m, f"token --{nama} tidak ditemukan di blok :root pertama"
    return m.group(1)


@pytest.mark.parametrize("berkas", sorted(p.name for p in WEB.glob("*.html")))
def test_halaman_memuat_lapisan_ramah(berkas):
    teks = (WEB / berkas).read_text(encoding="utf-8")
    assert 'href="/aset/ramah.css"' in teks
    assert 'src="/aset/ramah.js"' in teks
    assert '<html lang="id"' in teks
    # Pengguna harus tetap bisa memperbesar halaman dengan cubit/zoom.
    assert "user-scalable" not in teks and "maximum-scale" not in teks


def test_css_ramah_disajikan_dengan_tipe_benar(klien):
    klien.cookies.set("tampilan", "ramah")
    r = klien.get("/aset/ramah.css")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/css")
    assert len(r.content) > 500
    assert klien.get("/aset/ramah.js").status_code == 200


@pytest.mark.parametrize("nama", ["tidak-ada.css", "..%2Framah.css", "RAMAH.css", "ramah.css%00.js", "ramah.scss"])
def test_rute_aset_css_menolak_nama_asing(klien, nama):
    klien.cookies.set("tampilan", "ramah")
    assert klien.get("/aset/" + nama).status_code == 404


def test_ukuran_huruf_dasar_dan_target_sentuh():
    assert "html{font-size:112.5%" in CSS                 # >= 18px
    assert 'html[data-ukuran="besar"]{font-size:131.25%}' in CSS
    assert 'html[data-ukuran="sangat-besar"]{font-size:150%}' in CSS
    m = re.search(r"--kontrol:(\d+)px", CSS)
    assert m and int(m.group(1)) >= 48                    # WCAG 2.2 menuntut minimal 24px; lansia: 48px ke atas


def test_kontras_warna_inti_memenuhi_aaa_untuk_teks():
    putih = "#FFFFFF"
    assert _rasio(_token("redam"), putih) >= 7
    assert _rasio(_token("aksen"), putih) >= 7
    assert _rasio(_token("bahaya"), putih) >= 7           # teks putih di atas latar bahaya
    assert _rasio(_token("aman"), "#E6F2EA") >= 7
    assert _rasio(_token("waspada"), "#FBF0D5") >= 7
    assert _rasio(_token("garis-tegas"), putih) >= 3      # batas kontrol UI (WCAG 1.4.11)


def test_pengaturan_kenyamanan_tersedia_di_js():
    js = (WEB / "aset" / "ramah.js").read_text(encoding="utf-8")
    assert "data-ukuran" in js and "data-kontras" in js and "prefers-contrast" in js
    assert "aria-pressed" in js
