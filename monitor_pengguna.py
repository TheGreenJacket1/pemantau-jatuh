"""Mesin pemantauan independen per akun; seluruh data dan stream dipisahkan."""
import csv
import io
import json
import os
import re
import threading
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, Response, StreamingResponse
from pydantic import BaseModel

import config
import fitur
import keamanan_url
import pengaturan
from database import DB
from engine import MesinDeteksi
from telegram_notifier import TelegramNotifier
from telegram_bot import BotTelegram

POLA_FOTO = re.compile(r"^[A-Za-z0-9_.-]{1,120}\.(jpg|jpeg|png)$")
CSRF = "deteksi-jatuh"


class PengaturanIn(BaseModel):
    nilai: Dict[str, Any]


class LabelIn(BaseModel):
    label: Optional[str] = None


class KalibrasiIn(BaseModel):
    durasi: float = 30.0


class PengelolaMonitor:
    def __init__(self, store):
        self.store = store
        self.lock = threading.RLock()
        self.mesin = {}
        self.root = Path(config.FOLDER_DATA) / "pengguna"

    def _siapkan(self, uid):
        data = self.store.konfigurasi(uid)
        if not data.get("kamera_url"):
            raise HTTPException(409, "Konfigurasi kamera belum disimpan di halaman Akun & Perangkat.")
        try:
            alamat = keamanan_url.validasi_alamat(data["kamera_url"])
        except keamanan_url.URLTidakAman as e:
            raise HTTPException(422, str(e))
        folder = self.root / str(uid)
        capture = folder / "captures"
        folder.mkdir(parents=True, exist_ok=True)
        capture.mkdir(parents=True, exist_ok=True)
        cfg = config.salin_konfigurasi()
        cfg.update({
            "FOLDER_DATA": folder,
            "FOLDER_CAPTURE": capture,
            "FILE_DB": folder / "kejadian.db",
            "FILE_PENGATURAN": folder / "pengaturan.json",
            "NAMA_LOKASI": f"Pemantauan akun {uid}",
            "TELEGRAM_BOT_TOKEN": data.get("telegram_token", ""),
            "TELEGRAM_CHAT_ID": data.get("telegram_chat_id", ""),
        })
        cfg.update(self.parameter_pengguna(uid))
        def cari_alamat():
            return keamanan_url.deteksi_kamera_otomatis(
                alamat.port, user=data.get("kamera_username") or None,
                sandi=data.get("kamera_password") or None)

        def simpan_alamat_baru(url):
            self.store.simpan(uid, kamera_url=url)

        sumber = keamanan_url.SumberKameraAman(
            alamat, user=data.get("kamera_username") or None,
            sandi=data.get("kamera_password") or None,
            pencari_alamat=cari_alamat, on_alamat=simpan_alamat_baru)
        notifier = TelegramNotifier(data.get("telegram_token", ""), data.get("telegram_chat_id", ""))
        return cfg, sumber, notifier, folder

    def mulai(self, uid):
        with self.lock:
            lama = self.mesin.get(uid)
            if lama and lama["mesin"].hidup():
                return lama["mesin"].status()
            if lama:
                self._tutup_satu(uid)
            batas = int(config.MAKS_MESIN)
            aktif = sum(1 for x in self.mesin.values() if x["mesin"].hidup())
            if aktif >= batas:
                raise HTTPException(429, f"Batas {batas} mesin pemantauan bersamaan tercapai.")
            cfg, sumber, notifier, folder = self._siapkan(uid)
            if notifier.aktif and notifier.token == getattr(config, "TELEGRAM_BOT_TOKEN", ""):
                sumber.hentikan()
                notifier.tutup(1)
                raise HTTPException(409, "Bot Telegram ini sedang dipakai dashboard lama. Gunakan bot berbeda untuk akun.")
            if notifier.aktif and any(
                    x["mesin"].notifier.token == notifier.token for x in self.mesin.values()):
                sumber.hentikan()
                notifier.tutup(1)
                raise HTTPException(409, "Bot Telegram ini sedang digunakan oleh mesin lain. Gunakan bot berbeda per akun.")
            db = DB(folder / "kejadian.db")
            mesin = bot = None
            try:
                mesin = MesinDeteksi(db, config_override=cfg, video_source=sumber, notifier=notifier)
                bot = BotTelegram(mesin, db, notifier, config_override=cfg)
                self.mesin[uid] = {"mesin": mesin, "db": db, "folder": folder, "config": cfg, "bot": bot}
                mesin.mulai()
                bot.mulai()
            except Exception:
                self.mesin.pop(uid, None)
                if bot:
                    bot.hentikan()
                if mesin:
                    mesin.hentikan()
                else:
                    sumber.hentikan()
                    notifier.tutup(1)
                db.tutup()
                raise
            return mesin.status()

    def _tutup_satu(self, uid):
        item = self.mesin.pop(uid, None)
        if not item:
            return
        try:
            item["bot"].hentikan()
            item["mesin"].hentikan()
        finally:
            item["db"].tutup()

    def berhenti(self, uid):
        with self.lock:
            self._tutup_satu(uid)

    def tutup(self):
        with self.lock:
            for uid in list(self.mesin):
                self._tutup_satu(uid)

    def ambil(self, uid):
        return self.mesin.get(uid)

    def database(self, uid):
        item = self.ambil(uid)
        if item:
            return item["db"], False
        path = self.root / str(uid) / "kejadian.db"
        if not path.is_file():
            return None, False
        return DB(path), True

    def parameter_pengguna(self, uid):
        path = self.root / str(uid) / "pengaturan.json"
        try:
            with open(path, "r", encoding="utf-8") as f:
                tersimpan = json.load(f)
            return pengaturan._validasi(tersimpan) if isinstance(tersimpan, dict) else {}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, TypeError):
            raise HTTPException(500, "File pengaturan akun tidak dapat dibaca.")

    def konfigurasi_pengguna(self, uid):
        cfg = config.salin_konfigurasi()
        cfg.update(self.parameter_pengguna(uid))
        return cfg

    def simpan_pengaturan(self, uid, nilai):
        item = self.mesin.get(uid)
        if item:
            cfg = item["config"]
        else:
            cfg = config.salin_konfigurasi()
            cfg.update(self.parameter_pengguna(uid))
        bersih = pengaturan._validasi(nilai)
        gabung = {k: cfg.get(k, pengaturan.BAWAAN[k]) for k in pengaturan.BAWAAN}
        gabung.update(bersih)
        folder = self.root / str(uid)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "pengaturan.json"
        sementara = path.with_suffix(".json.tmp")
        beda = {k: v for k, v in gabung.items() if v != pengaturan.BAWAAN[k]}
        with open(sementara, "w", encoding="utf-8") as f:
            json.dump(beda, f, indent=2, ensure_ascii=False)
        os.replace(sementara, path)
        if item:
            cfg.update(bersih)
        return gabung


def pasang_rute_monitor(app: FastAPI, store, wajib_login):
    pengelola = PengelolaMonitor(store)

    def user(request: Request):
        return wajib_login(request)

    def aksi(request: Request):
        u = wajib_login(request)
        if request.headers.get("x-requested-with") != CSRF:
            raise HTTPException(403, "Permintaan ditolak.")
        return u

    @app.get("/panduan", response_class=HTMLResponse)
    def halaman_panduan():
        return (Path(__file__).resolve().parent / "web" / "panduan.html").read_text(encoding="utf-8")

    @app.get("/pantau", response_class=HTMLResponse)
    def halaman_pantau(_u=Depends(user)):
        return (Path(__file__).resolve().parent / "web" / "pantau.html").read_text(encoding="utf-8")

    @app.get("/api/monitor/status")
    def status(u=Depends(user)):
        item = pengelola.ambil(u["id"])
        if not item:
            return {"jalan": False, "kamera_tersimpan": bool(store.konfigurasi(u["id"]).get("kamera_url"))}
        s = item["mesin"].status()
        s["jalan"] = item["mesin"].hidup()
        return s

    @app.post("/api/monitor/mulai")
    def mulai(u=Depends(aksi)):
        return {"ok": True, "status": pengelola.mulai(u["id"])}

    @app.post("/api/monitor/berhenti")
    def berhenti(u=Depends(aksi)):
        pengelola.berhenti(u["id"])
        return {"ok": True}

    @app.get("/api/monitor/snapshot.jpg")
    def snapshot(u=Depends(user)):
        item = pengelola.ambil(u["id"])
        data = item["mesin"].jpeg_terbaru() if item else None
        if not data:
            raise HTTPException(404, "Belum ada gambar dari mesin.")
        return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.get("/api/monitor/stream.mjpg")
    def stream(u=Depends(user)):
        item = pengelola.ambil(u["id"])
        if not item or not item["mesin"].hidup():
            raise HTTPException(409, "Mesin belum berjalan.")
        mesin = item["mesin"]
        def gen():
            terakhir = -1
            while mesin.hidup() and not mesin.berhenti.is_set():
                data, nomor = mesin.tunggu_jpeg(terakhir, 2.0)
                if data is None or nomor == terakhir:
                    continue
                terakhir = nomor
                yield b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(data) + data + b"\r\n"
        return StreamingResponse(gen(), media_type="multipart/x-mixed-replace; boundary=frame",
                                 headers={"Cache-Control": "no-store"})

    @app.get("/api/monitor/kejadian")
    def kejadian(limit: int = 30, offset: int = 0, u=Depends(user)):
        db, sementara = pengelola.database(u["id"])
        if not db:
            return []
        try:
            rows = db.daftar(limit, offset)
            for e in rows:
                e["foto_url"] = f"/api/monitor/foto/{e['foto']}" if e.get("foto") and POLA_FOTO.fullmatch(e["foto"]) else None
            return rows
        finally:
            if sementara: db.tutup()

    @app.post("/api/monitor/kejadian/{id_k}/label")
    def beri_label(id_k: int, data: LabelIn, u=Depends(aksi)):
        db, sementara = pengelola.database(u["id"])
        if not db: raise HTTPException(404, "Kejadian tidak ditemukan.")
        try:
            try:
                ok = db.set_label(id_k, data.label)
            except ValueError as e:
                raise HTTPException(422, str(e))
            if not ok: raise HTTPException(404, "Kejadian tidak ditemukan.")
            return {"ok": True}
        finally:
            if sementara: db.tutup()

    @app.post("/api/monitor/kejadian/{id_k}/ditangani")
    def ditangani(id_k: int, u=Depends(aksi)):
        db, sementara = pengelola.database(u["id"])
        if not db: raise HTTPException(404, "Kejadian tidak ditemukan.")
        try:
            if not db.set_ditangani(id_k): raise HTTPException(404, "Kejadian tidak ditemukan.")
            return {"ok": True}
        finally:
            if sementara: db.tutup()

    @app.delete("/api/monitor/kejadian/{id_k}")
    def hapus_kejadian(id_k: int, u=Depends(aksi)):
        db, sementara = pengelola.database(u["id"])
        if not db: raise HTTPException(404, "Kejadian tidak ditemukan.")
        try:
            nama = db.hapus(id_k)
        finally:
            if sementara: db.tutup()
        if nama is None: raise HTTPException(404, "Kejadian tidak ditemukan.")
        if nama and POLA_FOTO.fullmatch(nama):
            folder = (pengelola.root / str(u["id"]) / "captures").resolve()
            foto_path = (folder / nama).resolve()
            if folder in foto_path.parents:
                try: foto_path.unlink(missing_ok=True)
                except OSError: pass
        return {"ok": True}

    @app.get("/api/monitor/statistik")
    def statistik(u=Depends(user)):
        db, sementara = pengelola.database(u["id"])
        if not db: return {}
        try:
            return db.hitung()
        finally:
            if sementara: db.tutup()

    @app.get("/api/monitor/ekspor.csv")
    def ekspor(u=Depends(user)):
        db, sementara = pengelola.database(u["id"])
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["id", "waktu", "jenis", "label", "pesan", "skor"] + fitur.NAMA_FITUR)
        if db:
            try:
                for e in db.semua_lengkap():
                    metrik = e.get("metrik") or {}
                    writer.writerow([e["id"], e["waktu"], e["jenis"], e["label"] or "",
                                     e["pesan"] or "", e["skor"] if e["skor"] is not None else ""] +
                                    [metrik.get(k, "") for k in fitur.NAMA_FITUR])
            finally:
                if sementara: db.tutup()
        return Response(buf.getvalue(), media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="kejadian_akun_{u["id"]}.csv"'})

    @app.get("/api/monitor/foto/{nama}")
    def foto(nama: str, u=Depends(user)):
        if not POLA_FOTO.fullmatch(nama):
            raise HTTPException(404)
        folder = (pengelola.root / str(u["id"]) / "captures").resolve()
        path = (folder / nama).resolve()
        if folder not in path.parents or not path.is_file():
            raise HTTPException(404)
        tipe = "image/png" if nama.lower().endswith(".png") else "image/jpeg"
        return Response(path.read_bytes(), media_type=tipe, headers={"Cache-Control": "private, max-age=3600"})

    @app.post("/api/monitor/reset")
    def reset(u=Depends(aksi)):
        item = pengelola.ambil(u["id"])
        if not item: raise HTTPException(409, "Mesin belum berjalan.")
        item["mesin"].minta_reset()
        return {"ok": True}

    @app.post("/api/monitor/simulasi")
    def simulasi(u=Depends(aksi)):
        item = pengelola.ambil(u["id"])
        if not item: raise HTTPException(409, "Mesin belum berjalan.")
        item["mesin"].minta_simulasi()
        return {"ok": True}

    @app.post("/api/monitor/catat-terlewat")
    def catat_terlewat(u=Depends(aksi)):
        item = pengelola.ambil(u["id"])
        if not item: raise HTTPException(409, "Mesin belum berjalan.")
        item["mesin"].minta_terlewat()
        return {"ok": True}

    @app.get("/api/monitor/pengaturan")
    def baca_pengaturan(u=Depends(user)):
        item = pengelola.ambil(u["id"])
        cfg = item["config"] if item else pengelola.konfigurasi_pengguna(u["id"])
        return [{**s, "nilai": cfg.get(s["kunci"], pengaturan.BAWAAN[s["kunci"]]),
                 "bawaan": pengaturan.BAWAAN[s["kunci"]]} for s in pengaturan.SPEC]

    @app.post("/api/monitor/pengaturan")
    def tulis_pengaturan(data: PengaturanIn, u=Depends(aksi)):
        try:
            return {"ok": True, "nilai": pengelola.simpan_pengaturan(u["id"], data.nilai)}
        except ValueError as e:
            raise HTTPException(422, str(e))

    @app.post("/api/monitor/skeleton")
    def skeleton(data: dict, u=Depends(aksi)):
        item = pengelola.ambil(u["id"])
        if not item: raise HTTPException(409, "Mesin belum berjalan.")
        item["mesin"].atur_skeleton(bool(data.get("nilai")))
        return {"ok": True}

    @app.post("/api/monitor/kalibrasi/mulai")
    def kalibrasi_mulai(data: KalibrasiIn, u=Depends(aksi)):
        item = pengelola.ambil(u["id"])
        if not item: raise HTTPException(409, "Mesin belum berjalan.")
        if not 10 <= data.durasi <= 180:
            raise HTTPException(422, "Durasi kalibrasi harus 10–180 detik.")
        item["mesin"].mulai_kalibrasi(data.durasi)
        return {"ok": True}

    @app.post("/api/monitor/kalibrasi/batal")
    def kalibrasi_batal(u=Depends(aksi)):
        item = pengelola.ambil(u["id"])
        if not item: raise HTTPException(409, "Mesin belum berjalan.")
        item["mesin"].kalibrasi.batal()
        return {"ok": True}

    @app.get("/api/monitor/kalibrasi/hasil")
    def kalibrasi_hasil(u=Depends(user)):
        item = pengelola.ambil(u["id"])
        return item["mesin"].kalibrasi.hasil or {} if item else {}

    @app.post("/api/monitor/kalibrasi/terapkan")
    def kalibrasi_terapkan(u=Depends(aksi)):
        item = pengelola.ambil(u["id"])
        if not item: raise HTTPException(409, "Mesin belum berjalan.")
        try:
            return {"ok": True, "nilai": item["mesin"].terapkan_kalibrasi()}
        except ValueError as e:
            raise HTTPException(422, str(e))

    app.state.pengelola_monitor = pengelola
    return pengelola
