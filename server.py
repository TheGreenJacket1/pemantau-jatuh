"""server.py: aplikasi web FastAPI (dashboard, API, siaran video).

Keamanan: login kata sandi -> cookie sesi HttpOnly + SameSite=Strict, pembatasan percobaan login per IP,
header X-Requested-With wajib untuk semua aksi pengubah (anti-CSRF), foto hanya dilayani dari folder
capture dengan nama berpola aman, header keamanan di semua respons. Gunakan HTTPS (reverse proxy) bila
diakses lewat internet; lewat LAN rumah, HTTP biasa dengan kata sandi kuat sudah memadai.
"""
import csv
import hmac
import io
import logging
import os
import re
import secrets
import threading
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, Optional

import anyio
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel, Field

import config
import fitur
import pengaturan
import multiuser
import tampilan

log = logging.getLogger("web")

WEB_DIR = Path(__file__).resolve().parent / "web"
COOKIE = "sesi_deteksi"
UMUR_SESI = 12 * 3600
HEADER_AKSI = "deteksi-jatuh"
POLA_FOTO = re.compile(r"^[A-Za-z0-9_.\-]{1,120}\.(jpg|jpeg|png)$")
MAKS_PENONTON = 4


class Sesi:
    def __init__(self, token: str):
        self.token = token
        self._s: Dict[str, float] = {}
        self._gagal: Dict[str, deque] = defaultdict(deque)
        self._k = threading.Lock()

    def token_cocok(self, t: str) -> bool:
        return hmac.compare_digest(t.encode("utf-8"), self.token.encode("utf-8"))

    def terkunci(self, ip: str) -> bool:
        sekarang = time.time()
        with self._k:
            q = self._gagal.get(ip)
            if not q:
                return False
            while q and sekarang - q[0] > 300:
                q.popleft()
            if not q:
                self._gagal.pop(ip, None)
                return False
            return len(q) >= 5

    def catat_gagal(self, ip: str) -> None:
        sekarang = time.time()
        with self._k:
            self._gagal[ip].append(sekarang)
            if len(self._gagal) > 5000:
                for k in [k for k, v in list(self._gagal.items()) if not v or sekarang - v[-1] > 300]:
                    self._gagal.pop(k, None)
                while len(self._gagal) > 5000:
                    tertua = min(self._gagal, key=lambda k: self._gagal[k][-1] if self._gagal[k] else 0.0)
                    self._gagal.pop(tertua, None)

    def buat(self, ip: str) -> str:
        sid = secrets.token_urlsafe(32)
        with self._k:
            self._s[sid] = time.time() + UMUR_SESI
            self._gagal.pop(ip, None)
            for k in [k for k, v in self._s.items() if v < time.time()]:
                del self._s[k]
        return sid

    def valid(self, sid: Optional[str]) -> bool:
        if not sid:
            return False
        with self._k:
            exp = self._s.get(sid)
            if exp is None or exp < time.time():
                self._s.pop(sid, None)
                return False
            return True

    def hapus(self, sid: Optional[str]) -> None:
        with self._k:
            self._s.pop(sid or "", None)


class MasukIn(BaseModel):
    token: str = Field(min_length=1, max_length=200)


class LabelIn(BaseModel):
    label: Optional[str] = None


class PengaturanIn(BaseModel):
    nilai: Dict[str, Any]


class KalibrasiIn(BaseModel):
    durasi: float = 30.0


class SkeletonIn(BaseModel):
    nilai: bool


def buat_app(mesin=None, db=None, token: str = "", bot=None, pengawas=None, folder_foto: Optional[Path] = None) -> FastAPI:
    sesi = Sesi(token)
    folder_foto = Path(folder_foto or config.FOLDER_CAPTURE)
    slot = threading.BoundedSemaphore(MAKS_PENONTON)

    @asynccontextmanager
    async def lifespan(_app):
        legacy_aktif = bool(getattr(config, "ENABLE_LEGACY_MONITOR", True)) and mesin is not None
        try:
            # Pada hosting cloud, kamera tidak berada di komputer server. Mesin legacy
            # dimatikan agar tidak mencoba webcam virtual dan menghabiskan CPU/RAM.
            # Mesin per akun tetap dikelola oleh PengelolaMonitor.
            if legacy_aktif:
                mesin.mulai()
                if bot:
                    bot.mulai()
                if pengawas:
                    pengawas.mulai()
            else:
                log.info("Mesin dashboard lama dinonaktifkan; gunakan dashboard multi-pengguna /akun.")
            yield
        finally:
            if legacy_aktif:
                for x in (pengawas, bot):
                    if x:
                        x.hentikan()
                mesin.hentikan()
            if db is not None:
                db.tutup()
            pengelola = getattr(_app.state, "pengelola_monitor", None)
            if pengelola:
                pengelola.tutup()
            store_pengguna = getattr(_app.state, "penyimpanan_pengguna", None)
            if store_pengguna:
                store_pengguna.tutup()

    app = FastAPI(title="Pemantau Jatuh", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    daftar_host = list(getattr(config, "ALLOWED_HOSTS", ("*",)))
    if daftar_host != ["*"]:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=daftar_host)

    @app.middleware("http")
    async def header_keamanan(request: Request, call_next):
        resp = await call_next(request)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        resp.headers["Cross-Origin-Opener-Policy"] = "same-origin"
        resp.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        resp.headers["Content-Security-Policy"] = ("default-src 'self'; img-src 'self' data:; "
                                                   "style-src 'self' 'unsafe-inline'; script-src 'self'; script-src-attr 'none'; "
                                                   "connect-src 'self'; object-src 'none'; base-uri 'self'; "
                                                   "form-action 'self'; frame-ancestors 'none'")
        if request.url.scheme == "https":
            resp.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        if not request.url.path.startswith(("/api/monitor/foto/", "/foto/")) and (
            request.url.path.startswith("/api/")
            or request.url.path == "/"
            or resp.headers.get("content-type", "").startswith("text/html")
        ):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    def wajib_legacy() -> None:
        if not bool(getattr(config, "ENABLE_LEGACY_MONITOR", True)) or mesin is None or db is None:
            raise HTTPException(404, "Mode dashboard lama dinonaktifkan.")

    def wajib_login(request: Request) -> None:
        wajib_legacy()
        if not sesi.valid(request.cookies.get(COOKIE)):
            raise HTTPException(401, "Belum masuk")

    def wajib_aksi(request: Request) -> None:
        wajib_login(request)
        if request.headers.get("x-requested-with") != HEADER_AKSI:
            raise HTTPException(403, "Permintaan ditolak")

    def ip_klien(request: Request) -> str:
        return request.client.host if request.client else "?"

    @app.get("/aset/{nama}")
    def aset_skrip(nama: str, request: Request):
        import re as _re
        from fastapi.responses import Response as _Response
        if not _re.fullmatch(r"[a-z0-9_-]{1,40}\.(js|css)", nama):
            raise HTTPException(404, "Tidak ditemukan")
        berkas = tampilan.cari_aset(request, nama)
        if berkas is None:
            raise HTTPException(404, "Tidak ditemukan")
        tipe = "text/css; charset=utf-8" if nama.endswith(".css") else "application/javascript; charset=utf-8"
        return _Response(berkas.read_bytes(), media_type=tipe,
                         headers={"Cache-Control": "no-cache", "Vary": "Cookie"})

    # ---- halaman & sesi -----------------------------------------------
    @app.get("/favicon.ico", include_in_schema=False)
    def favicon() -> Response:
        return Response(status_code=204, headers={"Cache-Control": "public, max-age=86400"})

    @app.get("/", response_class=HTMLResponse)
    def halaman(request: Request):
        if not bool(getattr(config, "ENABLE_LEGACY_MONITOR", True)):
            return RedirectResponse("/akun", status_code=307)
        return tampilan.baca_html(request, "index.html" if sesi.valid(request.cookies.get(COOKIE)) else "masuk.html")

    @app.post("/api/masuk", dependencies=[Depends(wajib_legacy)])
    def masuk(data: MasukIn, request: Request, response: Response):
        ip = ip_klien(request)
        if request.headers.get("x-requested-with") != HEADER_AKSI:
            raise HTTPException(403, "Permintaan ditolak")
        if sesi.terkunci(ip):
            raise HTTPException(429, "Terlalu banyak percobaan. Coba lagi dalam 5 menit.")
        if not sesi.token_cocok(data.token.strip()):
            sesi.catat_gagal(ip)
            log.warning("Login gagal dari %s", ip)
            raise HTTPException(401, "Kata sandi salah")
        sid = sesi.buat(ip)
        response.set_cookie(COOKIE, sid, max_age=UMUR_SESI, httponly=True, samesite="strict",
                            secure=request.url.scheme == "https", path="/")
        return {"ok": True}

    @app.post("/api/keluar", dependencies=[Depends(wajib_aksi)])
    def keluar(request: Request, response: Response):
        sesi.hapus(request.cookies.get(COOKIE))
        response.delete_cookie(COOKIE)
        return {"ok": True}

    @app.get("/readyz")
    def siap():
        # Readiness proses web, tidak bergantung pada kamera yang belum terhubung.
        return {"ok": True}

    @app.get("/healthz")
    def sehat():
        if not bool(getattr(config, "ENABLE_LEGACY_MONITOR", True)) or mesin is None:
            return {"ok": True, "mode": "multiuser"}
        s = mesin.status()
        return JSONResponse({"ok": bool(s.get("memantau"))}, status_code=200 if s.get("memantau") else 503)

    # ---- status & video -----------------------------------------------
    @app.get("/api/status", dependencies=[Depends(wajib_login)])
    def status():
        s = mesin.status()
        s["peringatan"] = pengawas.peringatan() if pengawas else []
        video_obj = getattr(mesin, "video", None)
        if video_obj is not None and hasattr(video_obj, "info_koneksi"):
            detail = video_obj.info_koneksi()
            s["kamera_status_kode"] = detail.get("status_kode", "")
            s["kamera_status_label"] = detail.get("status_label", "")
            s["kamera_detail"] = detail
        return s

    @app.get("/stream.mjpg", dependencies=[Depends(wajib_login)])
    def stream(request: Request):
        if not slot.acquire(blocking=False):
            raise HTTPException(503, f"Maksimal {MAKS_PENONTON} penonton sekaligus")

        async def gen():
            try:
                terakhir = -1
                while not mesin.berhenti.is_set():
                    if await request.is_disconnected():
                        break
                    data, i = await anyio.to_thread.run_sync(mesin.tunggu_jpeg, terakhir, 0.5)
                    if data is None or i == terakhir:
                        continue
                    terakhir = i
                    yield (b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(data)
                           + data + b"\r\n")
            finally:
                slot.release()
        return StreamingResponse(gen(), media_type="multipart/x-mixed-replace; boundary=frame",
                                 headers={"Cache-Control": "no-store"})

    @app.get("/api/snapshot.jpg", dependencies=[Depends(wajib_login)])
    def snapshot():
        data = mesin.jpeg_terbaru()
        if not data:
            raise HTTPException(404, "Belum ada gambar")
        return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    # ---- kejadian ------------------------------------------------------
    def hias(e: Dict[str, Any]) -> Dict[str, Any]:
        e["foto_url"] = f"/foto/{e['foto']}" if e.get("foto") and POLA_FOTO.match(e["foto"]) else None
        return e

    @app.get("/foto/{nama}", dependencies=[Depends(wajib_login)])
    def foto(nama: str):
        if not POLA_FOTO.match(nama):
            raise HTTPException(404)
        p = (folder_foto / nama).resolve()
        if folder_foto.resolve() not in p.parents or not p.is_file():
            raise HTTPException(404)
        tipe = "image/png" if nama.lower().endswith(".png") else "image/jpeg"
        return Response(p.read_bytes(), media_type=tipe, headers={"Cache-Control": "private, max-age=3600"})

    @app.get("/api/kejadian", dependencies=[Depends(wajib_login)])
    def daftar(limit: int = 30, offset: int = 0, jenis: Optional[str] = None, label: Optional[str] = None):
        return [hias(e) for e in db.daftar(limit, offset, jenis or None, label or None)]

    @app.get("/api/kejadian/{id_k}", dependencies=[Depends(wajib_login)])
    def satu(id_k: int):
        e = db.ambil(id_k, dengan_jejak=True)
        if not e:
            raise HTTPException(404, "Kejadian tidak ditemukan")
        return hias(e)

    @app.post("/api/kejadian/{id_k}/label", dependencies=[Depends(wajib_aksi)])
    def beri_label(id_k: int, data: LabelIn):
        try:
            ok = db.set_label(id_k, data.label)
        except ValueError as g:
            raise HTTPException(422, str(g))
        if not ok:
            raise HTTPException(404, "Kejadian tidak ditemukan")
        return {"ok": True}

    @app.post("/api/kejadian/{id_k}/ditangani", dependencies=[Depends(wajib_aksi)])
    def ditangani(id_k: int):
        if not db.set_ditangani(id_k):
            raise HTTPException(404, "Kejadian tidak ditemukan")
        return {"ok": True}

    @app.delete("/api/kejadian/{id_k}", dependencies=[Depends(wajib_aksi)])
    def hapus(id_k: int):
        nama = db.hapus(id_k)
        if nama is None:
            raise HTTPException(404, "Kejadian tidak ditemukan")
        if nama and POLA_FOTO.match(nama):
            try:
                os.remove(folder_foto / nama)
            except OSError:
                pass
        return {"ok": True}

    @app.get("/api/statistik", dependencies=[Depends(wajib_login)])
    def statistik():
        return db.statistik()

    @app.get("/api/ekspor.csv", dependencies=[Depends(wajib_login)])
    def ekspor():
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["id", "waktu", "jenis", "label", "skor"] + fitur.NAMA_FITUR)
        for e in db.semua_lengkap():
            m = e.get("metrik") or {}
            w.writerow([
                e["id"], e["waktu"], fitur.aman_csv(e["jenis"]), fitur.aman_csv(e["label"] or ""),
                e["skor"] if e["skor"] is not None else "",
            ] + [m.get(k, "") for k in fitur.NAMA_FITUR])
        return Response(buf.getvalue(), media_type="text/csv",
                        headers={"Content-Disposition": 'attachment; filename="kejadian.csv"'})

    # ---- kontrol -------------------------------------------------------
    @app.post("/api/reset", dependencies=[Depends(wajib_aksi)])
    def reset():
        mesin.minta_reset()
        return {"ok": True}

    @app.post("/api/simulasi", dependencies=[Depends(wajib_aksi)])
    def simulasi():
        mesin.minta_simulasi()
        return {"ok": True}

    @app.post("/api/catat-terlewat", dependencies=[Depends(wajib_aksi)])
    def terlewat():
        mesin.minta_terlewat()
        return {"ok": True}

    @app.post("/api/skeleton", dependencies=[Depends(wajib_aksi)])
    def skeleton(data: SkeletonIn):
        mesin.atur_skeleton(data.nilai)
        return {"ok": True}

    @app.post("/api/tes-telegram", dependencies=[Depends(wajib_aksi)])
    def tes_telegram():
        if not mesin.notifier.aktif:
            raise HTTPException(409, "Token/Chat ID Telegram belum diisi di .env")
        ok = mesin.notifier.kirim_teks(
            f"Tes dari dashboard. Lokasi: {config.NAMA_LOKASI}. Jika pesan ini terbaca, notifikasi berfungsi."
        )
        if not ok:
            raise HTTPException(503, "Antrean Telegram penuh. Coba lagi sesaat.")
        return {"ok": True}

    # ---- pengaturan & kalibrasi ---------------------------------------
    @app.get("/api/pengaturan", dependencies=[Depends(wajib_login)])
    def baca_pengaturan():
        sekarang = pengaturan.nilai_sekarang()
        return [{**s, "nilai": sekarang[s["kunci"]], "bawaan": pengaturan.BAWAAN[s["kunci"]]}
                for s in pengaturan.SPEC]

    @app.post("/api/pengaturan", dependencies=[Depends(wajib_aksi)])
    def simpan_pengaturan(data: PengaturanIn):
        try:
            return {"ok": True, "nilai": pengaturan.terapkan(data.nilai)}
        except ValueError as g:
            raise HTTPException(422, str(g))

    @app.post("/api/pengaturan/reset", dependencies=[Depends(wajib_aksi)])
    def reset_pengaturan():
        pengaturan.reset_bawaan()
        return {"ok": True}

    @app.post("/api/kalibrasi/mulai", dependencies=[Depends(wajib_aksi)])
    def kal_mulai(data: KalibrasiIn):
        mesin.mulai_kalibrasi(data.durasi)
        return {"ok": True}

    @app.post("/api/kalibrasi/batal", dependencies=[Depends(wajib_aksi)])
    def kal_batal():
        mesin.kalibrasi.batal()
        return {"ok": True}

    @app.get("/api/kalibrasi/hasil", dependencies=[Depends(wajib_login)])
    def kal_hasil():
        return mesin.kalibrasi.hasil or {}

    @app.post("/api/kalibrasi/terapkan", dependencies=[Depends(wajib_aksi)])
    def kal_terapkan():
        try:
            return {"ok": True, "nilai": mesin.terapkan_kalibrasi()}
        except ValueError as g:
            raise HTTPException(422, str(g))

    tampilan.pasang_rute(app)
    multiuser.pasang_rute(app)
    return app
