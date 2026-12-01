"""Autentikasi multi-pengguna dan konfigurasi perangkat per akun."""
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import requests
from cryptography.fernet import Fernet
from fastapi import Body, Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

import config
import tampilan
from kripto import muat_kripto
import keamanan_url
import kamera.manager as manajer_kamera
from kamera.dasar import GalatKameraTerstruktur
from kamera.model import (
    KonfigurasiKamera,
    LABEL_STATUS,
    STATUS_BELUM_DIKONFIGURASI,
    STATUS_KONEKSI_TERPUTUS,
)
from kamera.onvif import ambil_info_dan_profil_onvif, temukan_perangkat_onvif

COOKIE = "pemantau_user"
CSRF = "deteksi-jatuh"
UMUR_SESI = 12 * 3600
NAMA = re.compile(r"^[a-zA-Z0-9_.-]{3,32}$")
_email = re.compile(r"^[^\s@]{1,64}@[^\s@]{1,190}\.[^\s@]{2,}$")


class DaftarIn(BaseModel):
    username: str = Field(min_length=3, max_length=32)
    email: str = Field(min_length=5, max_length=254)
    password: str = Field(min_length=12, max_length=128)


class MasukIn(BaseModel):
    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=1, max_length=128)


class KameraIn(BaseModel):
    jenis: str = Field(default="", max_length=24)
    url: str = Field(default="", max_length=512)
    host: str = Field(default="", max_length=255)
    port: Optional[int] = None
    path: str = Field(default="", max_length=256)
    rtsp_transport: str = Field(default="tcp", max_length=16)
    usb_index: int = Field(default=0, ge=0, le=32)
    usb_nama: str = Field(default="", max_length=160)
    onvif_xaddr: str = Field(default="", max_length=512)
    onvif_profile_token: str = Field(default="", max_length=160)
    onvif_profile_nama: str = Field(default="", max_length=160)
    dvr_protokol: str = Field(default="rtsp", max_length=16)
    dvr_merek: str = Field(default="generik", max_length=60)
    dvr_channel: int = Field(default=1, ge=1, le=256)
    dvr_substream: int = Field(default=2, ge=1, le=2)
    http_mode: str = Field(default="auto", max_length=16)
    label_perangkat: str = Field(default="", max_length=160)
    username: str = Field(default="", max_length=128)
    password: str = Field(default="", max_length=256)
    hapus_password: bool = False


class OnvifProfilIn(BaseModel):
    xaddr: str = Field(default="", max_length=512)
    host: str = Field(default="", max_length=255)
    port: Optional[int] = None
    path: str = Field(default="", max_length=256)
    username: str = Field(default="", max_length=128)
    password: str = Field(default="", max_length=256)
    hapus_password: bool = False


class TelegramIn(BaseModel):
    token: str = Field(default="", max_length=128)
    chat_id: str = Field(min_length=1, max_length=128)


def _hash_password(password: str, salt: Optional[bytes] = None) -> tuple[str, str]:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=64)
    return salt.hex(), digest.hex()


class PenyimpananPengguna:
    """SQLite dengan migrasi versi, sesi server-side, dan kredensial terenkripsi."""
    def __init__(self, path: Path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.kunci = threading.RLock()
        self.db = sqlite3.connect(str(path), check_same_thread=False, timeout=15)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA busy_timeout=5000")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA journal_mode=WAL")
        self.crypto = muat_kripto(getattr(config, "KUNCI_ENKRIPSI", ""),
                                  Path(getattr(config, "FILE_KUNCI", path.parent / "kunci.key")))
        with self.kunci:
            self.db.executescript("""
            CREATE TABLE IF NOT EXISTS migrasi (versi INTEGER PRIMARY KEY, diterapkan TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS pengguna (
              id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT NOT NULL COLLATE NOCASE UNIQUE,
              email TEXT NOT NULL COLLATE NOCASE UNIQUE, salt TEXT NOT NULL, password_hash TEXT NOT NULL,
              dibuat TEXT NOT NULL, aktif INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE IF NOT EXISTS sesi_pengguna (
              token_hash TEXT PRIMARY KEY, pengguna_id INTEGER NOT NULL REFERENCES pengguna(id) ON DELETE CASCADE,
              kedaluwarsa REAL NOT NULL, dibuat REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_sesi_kedaluwarsa ON sesi_pengguna(kedaluwarsa);
            CREATE TABLE IF NOT EXISTS konfigurasi_pengguna (
              pengguna_id INTEGER PRIMARY KEY REFERENCES pengguna(id) ON DELETE CASCADE,
              kamera_url TEXT, kamera_username_enc TEXT, kamera_password_enc TEXT,
              kamera_config_enc TEXT,
              telegram_token_enc TEXT, telegram_chat_id_enc TEXT, diperbarui TEXT NOT NULL
            );
            """)
            kolom_ada = {
                row["name"]
                for row in self.db.execute("PRAGMA table_info(konfigurasi_pengguna)").fetchall()
            }
            if "kamera_config_enc" not in kolom_ada:
                self.db.execute("ALTER TABLE konfigurasi_pengguna ADD COLUMN kamera_config_enc TEXT")
            self.db.execute("INSERT OR IGNORE INTO migrasi VALUES(1,?)",
                            (datetime.now(timezone.utc).isoformat(),))
            self.db.execute("INSERT OR IGNORE INTO migrasi VALUES(2,?)",
                            (datetime.now(timezone.utc).isoformat(),))
            self.db.commit()

    def daftar(self, username: str, email: str, password: str) -> int:
        username, email = username.strip(), email.strip().lower()
        if not NAMA.fullmatch(username):
            raise ValueError("Username harus 3–32 karakter: huruf, angka, titik, garis bawah, atau tanda hubung.")
        if not _email.fullmatch(email):
            raise ValueError("Format email tidak valid.")
        if not password or not password.strip():
            raise ValueError("Kata sandi tidak boleh hanya berisi spasi.")
        salt, digest = _hash_password(password)
        with self.kunci:
            try:
                cur = self.db.execute(
                    "INSERT INTO pengguna(username,email,salt,password_hash,dibuat) VALUES(?,?,?,?,?)",
                    (username, email, salt, digest, datetime.now(timezone.utc).isoformat()))
                uid = int(cur.lastrowid)
                self.db.execute("INSERT INTO konfigurasi_pengguna(pengguna_id,diperbarui) VALUES(?,?)",
                                (uid, datetime.now(timezone.utc).isoformat()))
                self.db.commit()
                return uid
            except sqlite3.IntegrityError:
                self.db.rollback()
                raise ValueError("Username atau email sudah digunakan.")

    def autentikasi(self, username: str, password: str) -> Optional[dict]:
        with self.kunci:
            row = self.db.execute("SELECT * FROM pengguna WHERE username=? COLLATE NOCASE AND aktif=1",
                                  (username.strip(),)).fetchone()
        if not row:
            _hash_password(password, b"\0" * 16)
            return None
        salt, digest = _hash_password(password, bytes.fromhex(row["salt"]))
        if not hmac.compare_digest(digest, row["password_hash"]):
            return None
        return {"id": row["id"], "username": row["username"], "email": row["email"]}

    def buat_sesi(self, uid: int) -> str:
        token = secrets.token_urlsafe(32)
        now = time.time()
        with self.kunci:
            self.db.execute("DELETE FROM sesi_pengguna WHERE kedaluwarsa<?", (now,))
            self.db.execute("INSERT INTO sesi_pengguna VALUES(?,?,?,?)",
                            (hashlib.sha256(token.encode()).hexdigest(), uid, now + UMUR_SESI, now))
            self.db.commit()
        return token

    def pengguna_sesi(self, token: Optional[str]) -> Optional[dict]:
        if not token:
            return None
        th = hashlib.sha256(token.encode()).hexdigest()
        with self.kunci:
            row = self.db.execute("""SELECT p.id,p.username,p.email FROM sesi_pengguna s
              JOIN pengguna p ON p.id=s.pengguna_id WHERE s.token_hash=? AND s.kedaluwarsa>? AND p.aktif=1""",
                                  (th, time.time())).fetchone()
        return dict(row) if row else None

    def hapus_sesi(self, token: Optional[str]) -> None:
        if token:
            with self.kunci:
                self.db.execute("DELETE FROM sesi_pengguna WHERE token_hash=?",
                                (hashlib.sha256(token.encode()).hexdigest(),))
                self.db.commit()

    def konfigurasi(self, uid: int) -> dict:
        with self.kunci:
            r = self.db.execute("SELECT * FROM konfigurasi_pengguna WHERE pengguna_id=?", (uid,)).fetchone()
        if not r:
            return {}
        url = r["kamera_url"] or ""
        cfg_enc = r["kamera_config_enc"] if "kamera_config_enc" in r.keys() else None
        cfg_raw = {}
        if cfg_enc:
            teks = self.crypto.dekripsi(uid, "kamera_config", cfg_enc)
            if teks:
                try:
                    parsed = json.loads(teks)
                    if isinstance(parsed, dict):
                        cfg_raw = parsed
                except ValueError:
                    cfg_raw = {}
        kamera_cfg = KonfigurasiKamera.dari_dict(cfg_raw, url_fallback=url).ke_dict() if (url or cfg_raw) else {}
        return {
            "kamera_url": url,
            "kamera_username": self.crypto.dekripsi(uid, "kamera_username", r["kamera_username_enc"]) or "",
            "kamera_password": self.crypto.dekripsi(uid, "kamera_password", r["kamera_password_enc"]) or "",
            "kamera_config": kamera_cfg,
            "telegram_token": self.crypto.dekripsi(uid, "telegram_token", r["telegram_token_enc"]) or "",
            "telegram_chat_id": self.crypto.dekripsi(uid, "telegram_chat_id", r["telegram_chat_id_enc"]) or "",
        }

    def simpan(self, uid: int, **nilai) -> None:
        sekarang = self.konfigurasi(uid)
        sekarang.update(nilai)
        enc = lambda kolom: self.crypto.enkripsi(uid, kolom, sekarang.get(kolom))
        cfg_dict = sekarang.get("kamera_config")
        cfg_json = json.dumps(cfg_dict, ensure_ascii=False) if isinstance(cfg_dict, dict) and cfg_dict else ""
        cfg_enc = self.crypto.enkripsi(uid, "kamera_config", cfg_json)
        with self.kunci:
            self.db.execute("""INSERT INTO konfigurasi_pengguna
              (pengguna_id,kamera_url,kamera_username_enc,kamera_password_enc,kamera_config_enc,telegram_token_enc,telegram_chat_id_enc,diperbarui)
              VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(pengguna_id) DO UPDATE SET
              kamera_url=excluded.kamera_url,kamera_username_enc=excluded.kamera_username_enc,
              kamera_password_enc=excluded.kamera_password_enc,kamera_config_enc=excluded.kamera_config_enc,
              telegram_token_enc=excluded.telegram_token_enc,
              telegram_chat_id_enc=excluded.telegram_chat_id_enc,diperbarui=excluded.diperbarui""",
              (uid, sekarang.get("kamera_url") or None, enc("kamera_username"), enc("kamera_password"),
               cfg_enc, enc("telegram_token"), enc("telegram_chat_id"), datetime.now(timezone.utc).isoformat()))
            self.db.commit()

    def tutup(self):
        with self.kunci:
            self.db.close()


# Batas gagal-daftar untuk SEMUA IP sekaligus: membatasi enumerasi akun lewat banyak IP/proxy.
BATAS_DAFTAR_GLOBAL = 60


def pasang_rute(app: FastAPI) -> PenyimpananPengguna:
    path = Path(getattr(config, "FOLDER_DATA", Path(__file__).parent / "data")) / "pengguna.db"
    store = PenyimpananPengguna(path)
    gagal = defaultdict(deque)
    gagal_nama = defaultdict(deque)
    gagal_daftar = defaultdict(deque)
    aksi_jaringan = {}
    deteksi_berjalan = set()
    pratinjau_uji = {}
    lock = threading.Lock()
    JENDELA = 300
    BATAS_IP = 5
    BATAS_NAMA = 10
    BATAS_DAFTAR_IP = 10
    MAKS_KUNCI = 5000

    def _kedaluwarsa(q, sekarang):
        while q and sekarang - q[0] > JENDELA:
            q.popleft()

    def _pangkas_kamus(sekarang):
        for d in (gagal, gagal_nama, gagal_daftar):
            if len(d) <= MAKS_KUNCI:
                continue
            for k in [k for k, v in list(d.items()) if not v or sekarang - v[-1] > JENDELA]:
                d.pop(k, None)
            while len(d) > MAKS_KUNCI:
                tertua = min(d, key=lambda k: d[k][-1] if d[k] else 0.0)
                d.pop(tertua, None)

    def _terlalu_sering(ip: str, nama: str) -> bool:
        sekarang = time.time()
        with lock:
            for q, batas in ((gagal.get(ip, ()), BATAS_IP), (gagal_nama.get(nama, ()), BATAS_NAMA)):
                if isinstance(q, deque):
                    _kedaluwarsa(q, sekarang)
                if len(q) >= batas:
                    return True
        return False

    def _catat_gagal(ip: str, nama: str) -> None:
        sekarang = time.time()
        with lock:
            for q in (gagal[ip], gagal_nama[nama]):
                q.append(sekarang)
            _pangkas_kamus(sekarang)

    def _lupakan(ip: str, nama: str) -> None:
        with lock:
            gagal.pop(ip, None)
            gagal_nama.pop(nama, None)

    def _batas_jaringan(uid: int, kunci: str, jeda: float) -> None:
        sekarang = time.monotonic()
        with lock:
            terakhir = aksi_jaringan.get((uid, kunci), -1e9)
            if sekarang - terakhir < jeda:
                raise HTTPException(429, f"Tunggu {max(1, int(round(jeda - (sekarang - terakhir))))} detik sebelum mengulang.")
            aksi_jaringan[(uid, kunci)] = sekarang
            if len(aksi_jaringan) > MAKS_KUNCI:
                batas_lama = sekarang - 300
                for k in [k for k, v in list(aksi_jaringan.items()) if v < batas_lama]:
                    aksi_jaringan.pop(k, None)

    def wajib_aksi(request: Request):
        user = wajib_login(request)
        if request.headers.get("x-requested-with") != CSRF:
            raise HTTPException(403, "Permintaan ditolak.")
        return user

    def wajib_login(request: Request):
        user = store.pengguna_sesi(request.cookies.get(COOKIE))
        if not user:
            raise HTTPException(401, "Sesi berakhir. Silakan masuk kembali.")
        return user

    @app.get("/akun", response_class=HTMLResponse)
    def akun_page(request: Request):
        return tampilan.baca_html(request, "akun.html")

    @app.post("/api/akun/daftar")
    def daftar(data: DaftarIn, request: Request, response: Response):
        if request.headers.get("x-requested-with") != CSRF:
            raise HTTPException(403, "Permintaan ditolak.")
        ip = request.client.host if request.client else "?"
        sekarang = time.time()
        with lock:
            q = gagal_daftar[ip]
            _kedaluwarsa(q, sekarang)
            qg = gagal_daftar['*global*']
            _kedaluwarsa(qg, sekarang)
            if len(q) >= BATAS_DAFTAR_IP or len(qg) >= BATAS_DAFTAR_GLOBAL:
                raise HTTPException(429, "Terlalu banyak percobaan. Coba lagi 5 menit.")
        try:
            uid = store.daftar(data.username, data.email, data.password)
        except ValueError as e:
            with lock:
                gagal_daftar[ip].append(time.time())
                gagal_daftar['*global*'].append(time.time())
                _pangkas_kamus(time.time())
            raise HTTPException(409, str(e))
        with lock:
            gagal_daftar.pop(ip, None)
        token = store.buat_sesi(uid)
        response.set_cookie(COOKIE, token, max_age=UMUR_SESI, httponly=True, samesite="strict",
                            secure=bool(request.url.scheme == "https"), path="/")
        return {"ok": True, "username": data.username}

    @app.post("/api/akun/masuk")
    def masuk(data: MasukIn, request: Request, response: Response):
        if request.headers.get("x-requested-with") != CSRF:
            raise HTTPException(403, "Permintaan ditolak.")
        ip = request.client.host if request.client else "?"
        nama = data.username.strip().lower()
        if _terlalu_sering(ip, nama):
            raise HTTPException(429, "Terlalu banyak percobaan. Coba lagi 5 menit.")
        user = store.autentikasi(data.username, data.password)
        if not user:
            _catat_gagal(ip, nama)
            raise HTTPException(401, "Username atau kata sandi salah.")
        _lupakan(ip, nama)
        token = store.buat_sesi(user["id"])
        response.set_cookie(COOKIE, token, max_age=UMUR_SESI, httponly=True, samesite="strict",
                            secure=bool(request.url.scheme == "https"), path="/")
        return {"ok": True, "username": user["username"]}

    @app.post("/api/akun/keluar")
    def keluar(request: Request, response: Response, _user=Depends(wajib_aksi)):
        store.hapus_sesi(request.cookies.get(COOKIE))
        response.delete_cookie(COOKIE, path="/")
        return {"ok": True}

    @app.get("/api/akun/saya")
    def saya(user=Depends(wajib_login)):
        return {"id": user["id"], "username": user["username"], "email": user["email"]}

    @app.get("/api/akun/konfigurasi")
    def baca_konfigurasi(user=Depends(wajib_login)):
        c = store.konfigurasi(user["id"])
        kcfg = c.get("kamera_config") or {}
        return {"kamera_url": c["kamera_url"], "kamera_username": c["kamera_username"],
                "kamera_password_tersimpan": bool(c["kamera_password"]),
                "kamera_jenis": kcfg.get("jenis", "http" if c["kamera_url"] else ""),
                "kamera_config": kcfg,
                "telegram_token_tersimpan": bool(c["telegram_token"]),
                "telegram_chat_id": c["telegram_chat_id"]}

    @app.put("/api/akun/konfigurasi/kamera")
    def simpan_kamera(data: KameraIn, user=Depends(wajib_aksi)):
        lama = store.konfigurasi(user["id"])
        try:
            url_bersih, user_bersih, sandi_baru, kcfg = manajer_kamera.normalisasi_input_simpan(
                data.model_dump(),
                sandi_lama=lama.get("kamera_password", ""),
            )
        except keamanan_url.URLTidakAman as e:
            raise HTTPException(422, str(e))
        store.simpan(
            user["id"],
            kamera_url=url_bersih,
            kamera_username=user_bersih,
            kamera_password=sandi_baru,
            kamera_config=kcfg,
        )
        with lock:
            pratinjau_uji.pop(user["id"], None)
        monitor = getattr(app.state, "pengelola_monitor", None)
        if monitor:
            monitor.berhenti(user["id"])
        return {"ok": True, "kamera_url": url_bersih, "kamera_jenis": kcfg.get("jenis", "http"), "kamera_config": kcfg}

    @app.delete("/api/akun/konfigurasi/kamera")
    def hapus_kamera(user=Depends(wajib_aksi)):
        store.simpan(user["id"], kamera_url="", kamera_username="", kamera_password="", kamera_config={})
        with lock:
            pratinjau_uji.pop(user["id"], None)
        monitor = getattr(app.state, "pengelola_monitor", None)
        if monitor:
            monitor.berhenti(user["id"])
        return {"ok": True}

    @app.put("/api/akun/konfigurasi/telegram")
    def simpan_telegram(data: TelegramIn, user=Depends(wajib_aksi)):
        lama = store.konfigurasi(user["id"])
        token, chat = data.token.strip() or lama["telegram_token"], data.chat_id.strip()
        if not token or not re.fullmatch(r"\d{5,15}:[A-Za-z0-9_-]{20,}", token):
            raise HTTPException(422, "Masukkan token bot Telegram yang valid.")
        if len(chat) > 128 or not re.fullmatch(r"-?\d{1,20}", chat):
            raise HTTPException(422, "Chat ID harus berupa angka (ID grup boleh negatif).")
        store.simpan(user["id"], telegram_token=token, telegram_chat_id=chat,
                     kamera_url=lama["kamera_url"], kamera_username=lama["kamera_username"],
                     kamera_password=lama["kamera_password"], kamera_config=lama.get("kamera_config") or {})
        monitor = getattr(app.state, "pengelola_monitor", None)
        if monitor:
            monitor.berhenti(user["id"])
        return {"ok": True}

    @app.delete("/api/akun/konfigurasi/telegram")
    def hapus_telegram(user=Depends(wajib_aksi)):
        lama = store.konfigurasi(user["id"])
        store.simpan(user["id"], telegram_token="", telegram_chat_id="",
                     kamera_url=lama["kamera_url"], kamera_username=lama["kamera_username"],
                     kamera_password=lama["kamera_password"], kamera_config=lama.get("kamera_config") or {})
        monitor = getattr(app.state, "pengelola_monitor", None)
        if monitor:
            monitor.berhenti(user["id"])
        return {"ok": True}

    @app.get("/api/akun/kamera/usb")
    def daftar_usb(user=Depends(wajib_login)):
        monitor = getattr(app.state, "pengelola_monitor", None)
        aktif = monitor.indeks_usb_aktif() if monitor and hasattr(monitor, "indeks_usb_aktif") else {}
        return {
            "usb_diizinkan": manajer_kamera.usb_diizinkan(),
            "perangkat": manajer_kamera.daftar_usb_terdeteksi(indeks_aktif=aktif),
            "dvr_preset": manajer_kamera.daftar_preset_dvr(),
        }

    @app.post("/api/akun/kamera/onvif/temukan")
    def onvif_temukan(user=Depends(wajib_aksi)):
        uid = user["id"]
        _batas_jaringan(uid, "onvif_temukan", 2.0)
        with lock:
            if uid in deteksi_berjalan:
                raise HTTPException(429, "Pemindaian perangkat sedang berlangsung.")
            deteksi_berjalan.add(uid)
        try:
            perangkat = temukan_perangkat_onvif(timeout=2.5)
            return {"ok": True, "perangkat": perangkat}
        finally:
            with lock:
                deteksi_berjalan.discard(uid)

    @app.post("/api/akun/kamera/onvif/profil")
    def onvif_profil(data: OnvifProfilIn, user=Depends(wajib_aksi)):
        uid = user["id"]
        _batas_jaringan(uid, "onvif_profil", 1.0)
        lama = store.konfigurasi(uid)
        sandi = "" if data.hapus_password else (data.password or lama.get("kamera_password", ""))
        target = (data.xaddr or "").strip() or (data.host or "").strip()
        if not target:
            raise HTTPException(422, "Alamat IP atau URL layanan ONVIF wajib diisi.")
        try:
            hasil = ambil_info_dan_profil_onvif(
                target,
                port=data.port,
                path=data.path,
                user=data.username.strip() or lama.get("kamera_username", ""),
                sandi=sandi,
                timeout=6.0,
            )
            return {"ok": True, **hasil}
        except keamanan_url.URLTidakAman as e:
            raise HTTPException(422, str(e))
        except GalatKameraTerstruktur as g:
            kode_http = 401 if g.status_kode == "autentikasi_gagal" else 422
            raise HTTPException(kode_http, g.pesan)

    @app.post("/api/akun/kamera/deteksi")
    def deteksi_kamera(user=Depends(wajib_aksi)):
        uid = user["id"]
        _batas_jaringan(uid, "deteksi", 3.0)
        with lock:
            if uid in deteksi_berjalan:
                raise HTTPException(429, "Pemindaian kamera masih berlangsung.")
            deteksi_berjalan.add(uid)
        try:
            c = store.konfigurasi(uid)
            port = 8080
            if c.get("kamera_url") and c["kamera_url"].lower().startswith(("http://", "https://")):
                try:
                    port = keamanan_url.urai_url(c["kamera_url"]).port
                except keamanan_url.URLTidakAman:
                    pass
            try:
                url = keamanan_url.deteksi_kamera_otomatis(port, user=c.get("kamera_username") or None,
                                                           sandi=c.get("kamera_password") or None)
            except keamanan_url.GagalKamera as e:
                raise HTTPException(404, str(e))
            kcfg = KonfigurasiKamera.dari_dict({"jenis": "http", "url": url}).ke_dict()
            store.simpan(uid, kamera_url=url, kamera_config=kcfg)
            monitor = getattr(app.state, "pengelola_monitor", None)
            if monitor:
                monitor.berhenti(uid)
            return {"ok": True, "kamera_url": url, "kamera_jenis": "http", "kamera_config": kcfg,
                    "pesan": "Kamera ditemukan dan alamatnya disimpan otomatis."}
        finally:
            with lock:
                deteksi_berjalan.discard(uid)

    @app.post("/api/akun/kamera/uji")
    def uji_kamera(data: Optional[KameraIn] = Body(default=None), user=Depends(wajib_aksi)):
        uid = user["id"]
        _batas_jaringan(uid, "uji_kamera", 1.0)
        c = store.konfigurasi(uid)
        pakai_form = bool(data and (data.jenis or data.url or data.host or data.onvif_xaddr))
        if pakai_form and data is not None:
            konfig = data.model_dump()
            user_uji = data.username.strip() or c.get("kamera_username", "")
            sandi_uji = "" if data.hapus_password else (data.password or c.get("kamera_password", ""))
            if not konfig.get("url") and not konfig.get("host") and not konfig.get("onvif_xaddr") and konfig.get("jenis") != "usb":
                raise HTTPException(409, "Isi alamat atau pilih perangkat kamera terlebih dahulu.")
        else:
            kcfg = c.get("kamera_config") or {}
            if not c.get("kamera_url") and kcfg.get("jenis") != "usb":
                raise HTTPException(409, "Simpan alamat kamera terlebih dahulu.")
            konfig = dict(kcfg)
            if c.get("kamera_url") and not konfig.get("url"):
                konfig["url"] = c["kamera_url"]
            user_uji = c.get("kamera_username", "")
            sandi_uji = c.get("kamera_password", "")

        monitor = getattr(app.state, "pengelola_monitor", None)
        item = monitor.ambil(uid) if monitor else None
        adaptor_aktif = item["mesin"].video if item and item.get("mesin") else None
        res = manajer_kamera.uji_koneksi_kamera(
            konfig,
            user=user_uji,
            sandi=sandi_uji,
            adaptor_aktif=adaptor_aktif,
        )
        if res.ok and res.pratinjau_jpeg:
            with lock:
                if len(pratinjau_uji) > 100:
                    pratinjau_uji.clear()
                pratinjau_uji[uid] = res.pratinjau_jpeg
        if not res.ok:
            return JSONResponse(
                {"detail": res.pesan, **res.ke_respon_api(sertakan_data_url=False)},
                status_code=422,
            )
        return res.ke_respon_api(sertakan_data_url=True)

    @app.get("/api/akun/kamera/pratinjau.jpg")
    def pratinjau_kamera(user=Depends(wajib_login)):
        uid = user["id"]
        monitor = getattr(app.state, "pengelola_monitor", None)
        item = monitor.ambil(uid) if monitor else None
        if item and item.get("mesin") and item["mesin"].hidup():
            jpg = item["mesin"].jpeg_terbaru()
            if jpg:
                return Response(jpg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})
        with lock:
            cached = pratinjau_uji.get(uid)
        if not cached:
            raise HTTPException(404, "Belum ada gambar pratinjau kamera.")
        return Response(cached, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.get("/api/akun/kamera/status")
    def status_kamera_akun(user=Depends(wajib_login)):
        uid = user["id"]
        c = store.konfigurasi(uid)
        kcfg = c.get("kamera_config") or {}
        tersimpan = bool(c.get("kamera_url") or kcfg.get("jenis") == "usb")
        monitor = getattr(app.state, "pengelola_monitor", None)
        item = monitor.ambil(uid) if monitor else None
        if not item:
            kode = STATUS_KONEKSI_TERPUTUS if tersimpan else STATUS_BELUM_DIKONFIGURASI
            pesan = (
                "Kamera tersimpan, belum dihubungkan. Klik Hubungkan untuk memulai."
                if tersimpan
                else "Belum ada kamera yang dikonfigurasi."
            )
            return {
                "jalan": False,
                "memantau": False,
                "kamera_tersimpan": tersimpan,
                "kamera_jenis": kcfg.get("jenis", ""),
                "kamera_status_kode": kode,
                "kamera_status_label": LABEL_STATUS[kode],
                "pesan": pesan,
                "kamera_detail": {
                    "jenis": kcfg.get("jenis", ""),
                    "status_kode": kode,
                    "status_label": LABEL_STATUS[kode],
                    "pesan": pesan,
                    "terhubung": False,
                    "resolusi": "",
                    "codec": "",
                    "fps_sumber": 0.0,
                    "perangkat_nama": kcfg.get("label_perangkat", ""),
                },
            }
        mesin = item["mesin"]
        s = mesin.status()
        detail = manajer_kamera.ringkas_info_sumber(getattr(mesin, "video", None), kcfg)
        return {
            "jalan": mesin.hidup(),
            "memantau": bool(s.get("memantau")),
            "kamera_tersimpan": tersimpan,
            "kamera_jenis": detail.get("jenis") or kcfg.get("jenis", ""),
            "kamera_status_kode": detail["status_kode"],
            "kamera_status_label": detail["status_label"],
            "pesan": detail.get("pesan") or s.get("pesan_sistem") or s.get("kamera", ""),
            "fps": s.get("fps", 0.0),
            "kamera_detail": detail,
        }

    @app.post("/api/akun/telegram/uji")
    def uji_telegram(user=Depends(wajib_aksi)):
        _batas_jaringan(user["id"], "uji_telegram", 2.0)
        c = store.konfigurasi(user["id"])
        token, chat = c["telegram_token"], c["telegram_chat_id"]
        if not token or not chat: raise HTTPException(409, "Simpan Token dan Chat ID Telegram terlebih dahulu.")
        try:
            r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                              data={"chat_id": chat, "text": "Tes koneksi dari Pemantau Jatuh berhasil."},
                              timeout=12, allow_redirects=False)
            try: body = r.json()
            except ValueError: body = {}
            if r.ok and body.get("ok"):
                return {"ok": True, "pesan": "Pesan tes berhasil dikirim ke Telegram."}
            desc = str(body.get("description") or "Telegram menolak permintaan.")[:180]
            raise HTTPException(422, desc)
        except requests.RequestException:
            raise HTTPException(503, "Tidak dapat menghubungi Telegram. Periksa koneksi internet.")

    from monitor_pengguna import pasang_rute_monitor
    app.state.pengelola_monitor = pasang_rute_monitor(app, store, wajib_login)
    app.state.penyimpanan_pengguna = store
    return store
