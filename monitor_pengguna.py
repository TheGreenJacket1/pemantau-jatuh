"""Mesin pemantauan independen per akun; seluruh data dan stream dipisahkan."""
import csv
import io
import json
import os
import re
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Optional

import anyio
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response, StreamingResponse
from pydantic import BaseModel

import config
import tampilan
import fitur
import keamanan_url
import pengaturan
import kamera.manager as manajer_kamera
from kamera.model import LABEL_STATUS, STATUS_BELUM_DIKONFIGURASI, STATUS_KONEKSI_TERPUTUS
from database import DB
from engine import MesinDeteksi
from pengawas import Pengawas
from telegram_notifier import TelegramNotifier
from telegram_bot import BotTelegram

POLA_FOTO = re.compile(r"^[A-Za-z0-9_.-]{1,120}\.(jpg|jpeg|png)$")
CSRF = "deteksi-jatuh"
MAKS_PENONTON_AKUN = 4


class PengaturanIn(BaseModel):
    nilai: Dict[str, Any]


class LabelIn(BaseModel):
    label: Optional[str] = None


class KalibrasiIn(BaseModel):
    durasi: float = 30.0


class SkeletonIn(BaseModel):
    nilai: bool


class PengelolaMonitor:
    def __init__(self, store):
        self.store = store
        self.lock = threading.RLock()
        self.mesin = {}
        self.root = Path(config.FOLDER_DATA) / "pengguna"

    def _siapkan(self, uid):
        data = self.store.konfigurasi(uid)
        kcfg = data.get("kamera_config") or {}
        jenis = str(kcfg.get("jenis") or "").lower()
        if not data.get("kamera_url") and jenis != "usb":
            raise HTTPException(409, "Konfigurasi kamera belum disimpan di halaman Akun & Perangkat.")

        folder = self.root / str(uid)
        capture = folder / "captures"
        folder.mkdir(parents=True, exist_ok=True)
        capture.mkdir(parents=True, exist_ok=True)
        cfg = config.salin_konfigurasi()
        cfg.update(pengaturan.BAWAAN)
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

        # Pertahankan jalur SumberKameraAman langsung untuk HTTP IP Webcam dasar agar kompatibel penuh.
        pakai_http_dasar = (
            (not jenis or jenis == "http")
            and kcfg.get("http_mode", "auto") == "auto"
            and manajer_kamera._apakah_url_ip_webcam_dasar(data.get("kamera_url", ""))
        )
        if pakai_http_dasar:
            try:
                alamat = keamanan_url.validasi_alamat(data["kamera_url"])
            except keamanan_url.URLTidakAman as e:
                raise HTTPException(422, str(e))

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
        else:
            def cari_alamat_http():
                return keamanan_url.deteksi_kamera_otomatis(
                    int(kcfg.get("port") or 8080),
                    user=data.get("kamera_username") or None,
                    sandi=data.get("kamera_password") or None,
                )

            def simpan_alamat_http(url):
                self.store.simpan(uid, kamera_url=url)

            try:
                sumber = manajer_kamera.buat_sumber_kamera(
                    data,
                    user=data.get("kamera_username") or "",
                    sandi=data.get("kamera_password") or "",
                    pencari_alamat=cari_alamat_http if jenis == "http" else None,
                    on_alamat=simpan_alamat_http if jenis == "http" else None,
                )
            except keamanan_url.URLTidakAman as e:
                raise HTTPException(422, str(e))

        notifier = TelegramNotifier(data.get("telegram_token", ""), data.get("telegram_chat_id", ""))
        return cfg, sumber, notifier, folder

    def indeks_usb_aktif(self) -> Dict[int, Dict[str, Any]]:
        hasil: Dict[int, Dict[str, Any]] = {}
        with self.lock:
            for item in self.mesin.values():
                mesin = item.get("mesin")
                video = getattr(mesin, "video", None) if mesin else None
                if isinstance(video, manajer_kamera.AdapterUSB) and mesin.hidup():
                    hasil[video.usb_index] = video.info_koneksi()
        return hasil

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
            if (getattr(config, "ENABLE_LEGACY_MONITOR", True) and notifier.aktif
                    and notifier.token == getattr(config, "TELEGRAM_BOT_TOKEN", "")):
                sumber.hentikan()
                notifier.tutup(1)
                raise HTTPException(409, "Bot Telegram ini sedang dipakai dashboard lama. Gunakan bot berbeda untuk akun.")
            if notifier.aktif and any(
                    x["mesin"].notifier.token == notifier.token for x in self.mesin.values()):
                sumber.hentikan()
                notifier.tutup(1)
                raise HTTPException(409, "Bot Telegram ini sedang digunakan oleh mesin lain. Gunakan bot berbeda per akun.")
            db = DB(folder / "kejadian.db")
            mesin = bot = pengawas = None
            try:
                mesin = MesinDeteksi(db, config_override=cfg, video_source=sumber, notifier=notifier)
                bot = BotTelegram(mesin, db, notifier, config_override=cfg)
                pengawas = Pengawas(mesin, db, notifier, config_override=cfg)
                self.mesin[uid] = {
                    "mesin": mesin, "db": db, "folder": folder, "config": cfg,
                    "bot": bot, "pengawas": pengawas,
                    "slot": threading.BoundedSemaphore(MAKS_PENONTON_AKUN),
                    "db_refs": 0, "db_cond": threading.Condition(self.lock), "menutup": False,
                }
                mesin.mulai()
                bot.mulai()
                pengawas.mulai()
            except Exception:
                self.mesin.pop(uid, None)
                if pengawas:
                    pengawas.hentikan()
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
        with self.lock:
            item = self.mesin.pop(uid, None)
            if not item:
                return
            item["menutup"] = True
        try:
            if item.get("pengawas"):
                item["pengawas"].hentikan()
            item["bot"].hentikan()
            item["mesin"].hentikan()
        finally:
            with self.lock:
                if item["db_refs"] > 0:
                    item["db_cond"].wait_for(lambda: item["db_refs"] <= 0, timeout=2.0)
                item["db"].tutup()

    def berhenti(self, uid):
        self._tutup_satu(uid)

    def tutup(self):
        with self.lock:
            uids = list(self.mesin)
        for uid in uids:
            self._tutup_satu(uid)

    def ambil(self, uid):
        with self.lock:
            return self.mesin.get(uid)

    @contextmanager
    def buka_db(self, uid):
        item = None
        with self.lock:
            cand = self.mesin.get(uid)
            if cand and not cand.get("menutup"):
                cand["db_refs"] += 1
                item = cand
                db = cand["db"]
                sementara = False
            else:
                path = self.root / str(uid) / "kejadian.db"
                if not path.is_file():
                    yield None
                    return
                db = DB(path)
                sementara = True
        try:
            yield db
        finally:
            if sementara:
                db.tutup()
            elif item is not None:
                with self.lock:
                    item["db_refs"] -= 1
                    if item["db_refs"] <= 0:
                        item["db_cond"].notify_all()

    def database(self, uid):
        with self.lock:
            item = self.mesin.get(uid)
            if item and not item.get("menutup"):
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
        cfg.update(pengaturan.BAWAAN)
        cfg.update(self.parameter_pengguna(uid))
        return cfg

    def simpan_pengaturan(self, uid, nilai):
        bersih = pengaturan._validasi(nilai)
        with self.lock:
            item = self.mesin.get(uid)
            if item:
                cfg = item["config"]
            else:
                cfg = self.konfigurasi_pengguna(uid)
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

    def reset_pengaturan(self, uid):
        with self.lock:
            item = self.mesin.get(uid)
            if item:
                item["config"].update(pengaturan.BAWAAN)
            path = self.root / str(uid) / "pengaturan.json"
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        return dict(pengaturan.BAWAAN)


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
    def halaman_panduan(request: Request):
        return tampilan.baca_html(request, "panduan.html")

    @app.get("/pantau", response_class=HTMLResponse)
    def halaman_pantau(request: Request):
        # Halaman untuk manusia: bila sesi habis, arahkan ke halaman masuk, bukan menampilkan JSON galat mentah.
        try:
            user(request)
        except HTTPException:
            return RedirectResponse("/akun", status_code=303)
        return tampilan.baca_html(request, "pantau.html")

    @app.get("/api/monitor/status")
    def status(u=Depends(user)):
        item = pengelola.ambil(u["id"])
        cfg_tersimpan = store.konfigurasi(u["id"])
        kcfg = cfg_tersimpan.get("kamera_config") or {}
        kamera_tersimpan = bool(cfg_tersimpan.get("kamera_url") or kcfg.get("jenis") == "usb")
        if not item:
            kode = STATUS_KONEKSI_TERPUTUS if kamera_tersimpan else STATUS_BELUM_DIKONFIGURASI
            return {
                "jalan": False,
                "memantau": False,
                "kamera_tersimpan": kamera_tersimpan,
                "kamera_status_kode": kode,
                "kamera_status_label": LABEL_STATUS[kode],
                "kamera_detail": {
                    "jenis": kcfg.get("jenis", ""),
                    "status_kode": kode,
                    "status_label": LABEL_STATUS[kode],
                    "terhubung": False,
                    "resolusi": "",
                    "codec": "",
                    "fps_sumber": 0.0,
                    "perangkat_nama": kcfg.get("label_perangkat", ""),
                },
            }
        s = item["mesin"].status()
        s["jalan"] = item["mesin"].hidup()
        s["kamera_tersimpan"] = kamera_tersimpan
        s["peringatan"] = item["pengawas"].peringatan() if item.get("pengawas") else []
        detail = manajer_kamera.ringkas_info_sumber(getattr(item["mesin"], "video", None), kcfg)
        s["kamera_status_kode"] = detail.get("status_kode", "")
        s["kamera_status_label"] = detail.get("status_label", "")
        s["kamera_detail"] = detail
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
    def stream(request: Request, u=Depends(user)):
        item = pengelola.ambil(u["id"])
        if not item or not item["mesin"].hidup():
            raise HTTPException(409, "Mesin belum berjalan.")
        mesin = item["mesin"]
        slot = item["slot"]
        if not slot.acquire(blocking=False):
            raise HTTPException(503, f"Maksimal {MAKS_PENONTON_AKUN} penonton sekaligus")

        async def gen():
            try:
                terakhir = -1
                while mesin.hidup() and not mesin.berhenti.is_set():
                    if await request.is_disconnected():
                        break
                    data, nomor = await anyio.to_thread.run_sync(mesin.tunggu_jpeg, terakhir, 0.5)
                    if data is None or nomor == terakhir:
                        continue
                    terakhir = nomor
                    yield b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(data) + data + b"\r\n"
            finally:
                slot.release()
        return StreamingResponse(gen(), media_type="multipart/x-mixed-replace; boundary=frame",
                                 headers={"Cache-Control": "no-store"})

    @app.get("/api/monitor/kejadian")
    def kejadian(limit: int = 30, offset: int = 0, jenis: Optional[str] = None,
                 label: Optional[str] = None, u=Depends(user)):
        with pengelola.buka_db(u["id"]) as db:
            if not db:
                return []
            rows = db.daftar(limit, offset, jenis or None, label or None)
            for e in rows:
                e["foto_url"] = f"/api/monitor/foto/{e['foto']}" if e.get("foto") and POLA_FOTO.fullmatch(e["foto"]) else None
            return rows

    @app.post("/api/monitor/kejadian/{id_k}/label")
    def beri_label(id_k: int, data: LabelIn, u=Depends(aksi)):
        with pengelola.buka_db(u["id"]) as db:
            if not db: raise HTTPException(404, "Kejadian tidak ditemukan.")
            try:
                ok = db.set_label(id_k, data.label)
            except ValueError as e:
                raise HTTPException(422, str(e))
            if not ok: raise HTTPException(404, "Kejadian tidak ditemukan.")
            return {"ok": True}

    @app.post("/api/monitor/kejadian/{id_k}/ditangani")
    def ditangani(id_k: int, u=Depends(aksi)):
        with pengelola.buka_db(u["id"]) as db:
            if not db: raise HTTPException(404, "Kejadian tidak ditemukan.")
            if not db.set_ditangani(id_k): raise HTTPException(404, "Kejadian tidak ditemukan.")
            return {"ok": True}

    @app.delete("/api/monitor/kejadian/{id_k}")
    def hapus_kejadian(id_k: int, u=Depends(aksi)):
        with pengelola.buka_db(u["id"]) as db:
            if not db: raise HTTPException(404, "Kejadian tidak ditemukan.")
            nama = db.hapus(id_k)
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
        with pengelola.buka_db(u["id"]) as db:
            if not db:
                return {}
            return {**db.hitung(), **db.statistik()}

    @app.get("/api/monitor/ekspor.csv")
    def ekspor(u=Depends(user)):
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["id", "waktu", "jenis", "label", "pesan", "skor"] + fitur.NAMA_FITUR)
        with pengelola.buka_db(u["id"]) as db:
            if db:
                for e in db.semua_lengkap():
                    metrik = e.get("metrik") or {}
                    writer.writerow([
                        e["id"], e["waktu"], fitur.aman_csv(e["jenis"]), fitur.aman_csv(e["label"] or ""),
                        fitur.aman_csv(e["pesan"] or ""), e["skor"] if e["skor"] is not None else "",
                    ] + [metrik.get(k, "") for k in fitur.NAMA_FITUR])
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

    @app.post("/api/monitor/pengaturan/reset")
    def reset_pengaturan(u=Depends(aksi)):
        return {"ok": True, "nilai": pengelola.reset_pengaturan(u["id"])}

    @app.post("/api/monitor/skeleton")
    def skeleton(data: SkeletonIn, u=Depends(aksi)):
        item = pengelola.ambil(u["id"])
        if not item: raise HTTPException(409, "Mesin belum berjalan.")
        item["mesin"].atur_skeleton(data.nilai)
        return {"ok": True}

    @app.post("/api/monitor/kalibrasi/mulai")
    def kalibrasi_mulai(data: KalibrasiIn, u=Depends(aksi)):
        item = pengelola.ambil(u["id"])
        if not item: raise HTTPException(409, "Mesin belum berjalan.")
        if not 10 <= data.durasi <= 120:
            raise HTTPException(422, "Durasi kalibrasi harus 10–120 detik.")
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
        hasil = item["mesin"].kalibrasi.hasil
        if not hasil or not hasil.get("ok"):
            raise HTTPException(422, "Tidak ada hasil kalibrasi yang valid.")
        try:
            return {"ok": True, "nilai": pengelola.simpan_pengaturan(u["id"], hasil["usulan"])}
        except ValueError as e:
            raise HTTPException(422, str(e))

    app.state.pengelola_monitor = pengelola
    return pengelola
