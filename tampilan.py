"""tampilan.py: pilihan tampilan dashboard.

Dua tampilan tersedia dan pengguna bebas memilih:
  - "klasik" (bawaan): folder web/
  - "ramah"  (ramah lansia: huruf besar, kontras tinggi): folder web_ramah/

web_ramah/ hanya berisi berkas yang BERBEDA dari web/. Berkas yang tidak ada di web_ramah/
(mis. index-2.js) otomatis diambil dari web/. Pilihan disimpan di cookie "tampilan".
Tanpa JavaScript inline, sesuai CSP: saklar berupa tautan biasa ke /tampilan.
"""
from pathlib import Path
from typing import Optional
from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse

DASAR = Path(__file__).resolve().parent
DIR_KLASIK = DASAR / "web"
DIR_RAMAH = DASAR / "web_ramah"

COOKIE = "tampilan"
BAWAAN = "klasik"
PILIHAN = {"klasik": "Klasik", "ramah": "Ramah lansia"}
UMUR_COOKIE = 365 * 24 * 3600
# Daftar putih tujuan kembali: mencegah open redirect lewat parameter "kembali".
HALAMAN_AMAN = frozenset({"/", "/akun", "/pantau", "/panduan"})


def mode(request: Request) -> str:
    nilai = request.cookies.get(COOKIE)
    return nilai if nilai in PILIHAN else BAWAAN


def _dir(m: str) -> Path:
    return DIR_RAMAH if m == "ramah" else DIR_KLASIK


def cari_aset(request: Request, nama: str) -> Optional[Path]:
    """Aset dari folder tampilan terpilih; bila tidak ada, jatuh ke folder klasik (aset bersama)."""
    m = mode(request)
    # Aset khusus tampilan ramah tidak boleh bocor melalui fallback tampilan klasik.
    if m != "ramah" and nama in {"ramah.css", "ramah.js"}:
        return None
    for folder in (_dir(m), DIR_KLASIK):
        berkas = folder / "aset" / nama
        if berkas.is_file():
            return berkas
    return None


def _saklar(m: str, path: str) -> str:
    kembali = quote(path if path in HALAMAN_AMAN else "/", safe="")
    bagian = []
    for kode, label in PILIHAN.items():
        if kode == m:
            bagian.append(f'<span class="pt-aktif" aria-current="true">{label} (dipakai)</span>')
        else:
            bagian.append(f'<a class="pt-tautan" href="/tampilan?pilih={kode}&amp;kembali={kembali}">Ganti ke {label}</a>')
    return ('<nav class="pilih-tampilan" aria-label="Pilihan tampilan"><span class="pt-judul">Tampilan:</span> '
            + " ".join(bagian) + "</nav>\n")


def baca_html(request: Request, nama: str) -> str:
    m = mode(request)
    berkas = _dir(m) / nama
    if not berkas.is_file():
        berkas = DIR_KLASIK / nama
    html = berkas.read_text(encoding="utf-8")
    if "</head>" in html:
        html = html.replace("</head>", '<link rel="stylesheet" href="/aset/tampilan.css">\n</head>', 1)
    i = html.rfind("</body>")
    if i != -1:
        html = html[:i] + _saklar(m, request.url.path) + html[i:]
    return html


def pasang_rute(app: FastAPI) -> None:
    @app.get("/tampilan", include_in_schema=False)
    def ganti_tampilan(request: Request, pilih: str = "", kembali: str = "/"):
        tujuan = kembali if kembali in HALAMAN_AMAN else "/"
        resp = RedirectResponse(tujuan, status_code=303)
        if pilih in PILIHAN:
            resp.set_cookie(COOKIE, pilih, max_age=UMUR_COOKIE, httponly=True, samesite="strict",
                            secure=request.url.scheme == "https", path="/")
        return resp
