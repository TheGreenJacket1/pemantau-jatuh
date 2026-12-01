import sqlite3

from conftest import H


def daftar(c, username, email):
    return c.post("/api/akun/daftar", headers=H, json={
        "username": username, "email": email, "password": "kata-sandi-uji-aman-2026"
    })


def test_daftar_login_sesi_dan_logout(klien):
    r = daftar(klien, "pengguna_a", "a@example.test")
    assert r.status_code == 200
    assert klien.get("/api/akun/saya").json()["username"] == "pengguna_a"
    assert klien.post("/api/akun/keluar", headers=H).status_code == 200
    assert klien.get("/api/akun/saya").status_code == 401
    r = klien.post("/api/akun/masuk", headers=H, json={
        "username": "pengguna_a", "password": "kata-sandi-uji-aman-2026"
    })
    assert r.status_code == 200
    assert klien.get("/api/akun/saya").status_code == 200


def test_daftar_validasi_dan_duplikasi(klien):
    assert daftar(klien, "ab", "bad",).status_code == 422
    assert daftar(klien, "pengguna_b", "b@example.test").status_code == 200
    assert daftar(klien, "pengguna_b", "b2@example.test").status_code == 409


def test_konfigurasi_terisolasi_dan_kredensial_terenkripsi(klien):
    assert daftar(klien, "akun_satu", "satu@example.test").status_code == 200
    r = klien.put("/api/akun/konfigurasi/kamera", headers=H, json={
        "url": "http://192.168.1.20:8080", "username": "kamera", "password": "rahasia-kamera"
    })
    assert r.status_code == 200, r.text
    r = klien.put("/api/akun/konfigurasi/telegram", headers=H, json={
        "token": "12345:" + "A" * 30, "chat_id": "123456789"
    })
    assert r.status_code == 200, r.text
    r = klien.put("/api/akun/konfigurasi/telegram", headers=H, json={
        "token": "", "chat_id": "987654321"
    })
    assert r.status_code == 200, r.text
    c = klien.get("/api/akun/konfigurasi").json()
    assert c["kamera_url"] == "http://192.168.1.20:8080"
    assert c["telegram_chat_id"] == "987654321"
    assert c["kamera_password_tersimpan"] and c["telegram_token_tersimpan"]

    store = klien.app.state.penyimpanan_pengguna
    with store.kunci:
        raw = store.db.execute("SELECT * FROM konfigurasi_pengguna").fetchone()
    assert "rahasia-kamera" not in str(dict(raw))
    assert ("12345:" + "A" * 30) not in str(dict(raw))

    klien.post("/api/akun/keluar", headers=H)
    assert daftar(klien, "akun_dua", "dua@example.test").status_code == 200
    c2 = klien.get("/api/akun/konfigurasi").json()
    assert c2["kamera_url"] == ""
    assert not c2["kamera_password_tersimpan"]
    assert not c2["telegram_token_tersimpan"]


def test_csrf_dan_isolasi_sesi(klien):
    assert daftar(klien, "akun_csrf", "csrf@example.test").status_code == 200
    assert klien.put("/api/akun/konfigurasi/telegram", json={
        "token": "12345:" + "B" * 30, "chat_id": "123456"
    }).status_code == 403


def test_kamera_menolak_localhost_dan_port_berisiko(klien):
    assert daftar(klien, "akun_kamera", "kamera@example.test").status_code == 200
    r = klien.put("/api/akun/konfigurasi/kamera", headers=H, json={
        "url": "http://127.0.0.1:8080", "username": "", "password": ""
    })
    assert r.status_code == 422
    r = klien.put("/api/akun/konfigurasi/kamera", headers=H, json={
        "url": "http://192.168.1.20:22", "username": "", "password": ""
    })
    assert r.status_code == 422


def test_hapus_konfigurasi_per_pengguna(klien):
    assert daftar(klien, "akun_hapus", "hapus@example.test").status_code == 200
    assert klien.put("/api/akun/konfigurasi/kamera", headers=H, json={
        "url": "http://192.168.1.30:8080", "username": "", "password": ""
    }).status_code == 200
    assert klien.delete("/api/akun/konfigurasi/kamera", headers=H).status_code == 200
    assert klien.get("/api/akun/konfigurasi").json()["kamera_url"] == ""


def test_portal_akun_tersedia(klien):
    r = klien.get("/akun")
    assert r.status_code == 200
    assert "Kamera IP Webcam" in r.text and "Notifikasi Telegram" in r.text


def test_dashboard_monitor_memerlukan_sesi_pengguna(klien):
    belum = klien.get("/pantau", follow_redirects=False)      # halaman HTML: dialihkan ke halaman masuk, bukan JSON 401
    assert belum.status_code == 303 and belum.headers["location"] == "/akun"
    assert klien.get("/api/monitor/status").status_code == 401   # API tetap menolak tanpa sesi
    assert daftar(klien, "akun_pantau", "pantau@example.test").status_code == 200
    r = klien.get("/pantau")
    assert r.status_code == 200
    assert "Kamera langsung" in r.text
    status = klien.get("/api/monitor/status")
    assert status.status_code == 200
    assert status.json()["jalan"] is False
    assert status.json()["kamera_tersimpan"] is False


def test_mesin_dan_folder_data_terpisah_per_akun(klien, monkeypatch):
    import threading
    import config
    import monitor_pengguna

    class VideoPalsu:
        def __init__(self, *args, **kwargs): self.berhenti = False
        def hentikan(self): self.berhenti = True

    class NotifPalsu:
        def __init__(self, token, chat):
            self.token, self.chat_id = token, chat
            self.aktif = bool(token and chat)
        def tutup(self, *args): pass

    class BotPalsu:
        def __init__(self, *args, **kwargs): pass
        def mulai(self): pass
        def hentikan(self): pass

    class MesinPalsuMulti:
        def __init__(self, db, config_override, video_source, notifier):
            self.db, self.config_override = db, config_override
            self.video, self.notifier = video_source, notifier
            self.berhenti = threading.Event()
            self._hidup = False
        def mulai(self): self._hidup = True
        def hidup(self): return self._hidup
        def status(self): return {"jalan": self._hidup}
        def hentikan(self):
            self._hidup = False
            self.berhenti.set()
            self.video.hentikan()
            self.notifier.tutup()

    monkeypatch.setattr(config, "MAKS_MESIN", 3, raising=False)
    monkeypatch.setattr(config, "salin_konfigurasi",
                        lambda: {k: v for k, v in vars(config).items() if k.isupper()}, raising=False)
    monkeypatch.setattr(monitor_pengguna.keamanan_url, "SumberKameraAman", VideoPalsu)
    monkeypatch.setattr(monitor_pengguna, "TelegramNotifier", NotifPalsu)
    monkeypatch.setattr(monitor_pengguna, "BotTelegram", BotPalsu)
    monkeypatch.setattr(monitor_pengguna, "MesinDeteksi", MesinPalsuMulti)

    assert daftar(klien, "mesin_satu", "mesin1@example.test").status_code == 200
    uid1 = klien.get("/api/akun/saya").json()["id"]
    assert klien.put("/api/akun/konfigurasi/kamera", headers=H, json={
        "url": "http://192.168.1.20:8080", "username": "", "password": ""
    }).status_code == 200
    assert klien.put("/api/akun/konfigurasi/telegram", headers=H, json={
        "token": "12345:" + "A" * 30, "chat_id": "111111"
    }).status_code == 200

    klien.post("/api/akun/keluar", headers=H)
    assert daftar(klien, "mesin_dua", "mesin2@example.test").status_code == 200
    uid2 = klien.get("/api/akun/saya").json()["id"]
    assert klien.put("/api/akun/konfigurasi/kamera", headers=H, json={
        "url": "http://192.168.1.21:8080", "username": "", "password": ""
    }).status_code == 200
    assert klien.put("/api/akun/konfigurasi/telegram", headers=H, json={
        "token": "54321:" + "B" * 30, "chat_id": "222222"
    }).status_code == 200

    manager = klien.app.state.pengelola_monitor
    manager.mulai(uid1)
    manager.mulai(uid2)
    satu, dua = manager.ambil(uid1), manager.ambil(uid2)
    assert satu["mesin"].config_override["FOLDER_CAPTURE"] != dua["mesin"].config_override["FOLDER_CAPTURE"]
    assert satu["mesin"].config_override["FILE_DB"] != dua["mesin"].config_override["FILE_DB"]
    assert satu["mesin"].notifier.aktif and dua["mesin"].notifier.aktif
    assert satu["mesin"].config_override["TELEGRAM_CHAT_ID"] == "111111"
    assert dua["mesin"].config_override["TELEGRAM_CHAT_ID"] == "222222"
    assert satu["db"] is not dua["db"]

    id_satu = satu["db"].tambah("jatuh", 1, "Lokasi satu", None, "Alarm akun satu", {}, [], None, {})
    id_dua = dua["db"].tambah("jatuh", 1, "Lokasi dua", None, "Alarm akun dua", {}, [], None, {})
    assert [e["pesan"] for e in klien.get("/api/monitor/kejadian").json()] == ["Alarm akun dua"]
    r = klien.post("/api/monitor/pengaturan", headers=H, json={"nilai": {"DURASI_TIMER_DIAM": 13}})
    assert r.status_code == 200
    assert dua["config"]["DURASI_TIMER_DIAM"] == 13
    assert satu["config"]["DURASI_TIMER_DIAM"] == 10

    manager.berhenti(uid1)
    manager.berhenti(uid2)
    # Riwayat dan parameter tetap tersedia setelah mesin dimatikan.
    assert [e["pesan"] for e in klien.get("/api/monitor/kejadian").json()] == ["Alarm akun dua"]
    params = klien.get("/api/monitor/pengaturan").json()
    assert next(x["nilai"] for x in params if x["kunci"] == "DURASI_TIMER_DIAM") == 13

    klien.post("/api/akun/keluar", headers=H)
    assert klien.post("/api/akun/masuk", headers=H, json={
        "username": "mesin_satu", "password": "kata-sandi-uji-aman-2026"
    }).status_code == 200
    assert [e["pesan"] for e in klien.get("/api/monitor/kejadian").json()] == ["Alarm akun satu"]
    assert klien.post(f"/api/monitor/kejadian/{id_satu}/label", headers=H,
                      json={"label": "benar"}).status_code == 200

    klien.post("/api/akun/keluar", headers=H)
    assert klien.post("/api/akun/masuk", headers=H, json={
        "username": "mesin_dua", "password": "kata-sandi-uji-aman-2026"
    }).status_code == 200
    assert klien.post(f"/api/monitor/kejadian/{id_satu}/label", headers=H,
                      json={"label": "salah"}).status_code == 200
    rows_dua = klien.get("/api/monitor/kejadian").json()
    assert rows_dua[0]["label"] == "salah"
    assert [e["pesan"] for e in rows_dua] == ["Alarm akun dua"]
    assert klien.get("/api/monitor/statistik").json()["jatuh:salah"] == 1
    assert "Alarm akun dua" in klien.get("/api/monitor/ekspor.csv").text

    klien.post("/api/akun/keluar", headers=H)
    assert klien.post("/api/akun/masuk", headers=H, json={
        "username": "mesin_satu", "password": "kata-sandi-uji-aman-2026"
    }).status_code == 200
    rows_satu = klien.get("/api/monitor/kejadian").json()
    assert rows_satu[0]["label"] == "benar"
    assert rows_satu[0]["pesan"] == "Alarm akun satu"


def test_pengaturan_akun_persisten_dan_validasi(klien, monkeypatch):
    import json
    import config
    assert daftar(klien, "akun_param", "param@example.test").status_code == 200
    monkeypatch.setattr(config, "salin_konfigurasi",
                        lambda: {k: v for k, v in vars(config).items() if k.isupper()}, raising=False)
    r = klien.get("/api/monitor/pengaturan")
    assert r.status_code == 200
    assert any(x["kunci"] == "DURASI_TIMER_DIAM" for x in r.json())
    manager = klien.app.state.pengelola_monitor
    uid = klien.get("/api/akun/saya").json()["id"]
    assert klien.post("/api/monitor/pengaturan", headers=H,
                      json={"nilai": {"DURASI_TIMER_DIAM": 12}}).status_code == 200
    assert klien.post("/api/monitor/pengaturan", headers=H,
                      json={"nilai": {"AMBANG_GERAK": 0.45}}).status_code == 200
    file = manager.root / str(uid) / "pengaturan.json"
    data = json.loads(file.read_text(encoding="utf-8"))
    assert data["DURASI_TIMER_DIAM"] == 12
    assert data["AMBANG_GERAK"] == 0.45
    assert klien.post("/api/monitor/pengaturan", headers=H,
                      json={"nilai": {"DURASI_TIMER_DIAM": 999}}).status_code == 422


def test_engine_lama_tetap_mengikuti_config_global(monkeypatch):
    import config
    import engine

    class BaseNotifier:
        pass

    def init_base(self, video_source=None, notifier=None):
        self.video = video_source or object()
        self.notifier = notifier or BaseNotifier()
        self.pelacak = object()
        self.pose = None
        self.fps = 0.0
        self._waktu_proses_lalu = None
        self._timestamp_ms_terakhir = 0
        self._minta_simulasi = False
        self._jendela_pernah_tampil = False

    monkeypatch.setattr(engine.AplikasiDeteksi, "__init__", init_base)
    monkeypatch.setattr(engine.Verifier, "muat", lambda _path: None)
    monkeypatch.setattr(config, "TAMPILKAN_SKELETON", True, raising=False)
    monkeypatch.setattr(config, "FILE_VERIFIER", None, raising=False)
    monkeypatch.setattr(config, "NAMA_LOKASI", "Lokasi Lama", raising=False)

    mesin = engine.MesinDeteksi(object())
    assert mesin.config_override is None
    assert mesin.lokasi == "Lokasi Lama"

    terbaca = []
    monkeypatch.setattr(config, "NAMA_LOKASI", "Lokasi Diubah", raising=False)
    mesin._jalankan_inti = lambda: terbaca.append(config.NAMA_LOKASI)
    mesin._jalankan()
    assert terbaca == ["Lokasi Diubah"]


def test_aplikasi_http_menggunakan_pembaca_kamera_aman(monkeypatch):
    import config
    import main

    sumber_palsu = object()
    alamat_palsu = object()
    monkeypatch.setattr(config, "VIDEO_SOURCE", "http://192.168.1.44:8080/video", raising=False)
    monkeypatch.setattr(config, "TAMPILKAN_SKELETON", True, raising=False)
    monkeypatch.setattr(main.keamanan_url, "urai_url", lambda nilai: alamat_palsu)
    monkeypatch.setattr(main.keamanan_url, "SumberKameraAman", lambda alamat: sumber_palsu)

    aplikasi = main.AplikasiDeteksi(notifier=object())

    assert aplikasi.video is sumber_palsu


def test_panduan_pengguna_dan_readiness_tersedia(klien):
    panduan = klien.get("/panduan")
    assert panduan.status_code == 200
    assert "IP Webcam" in panduan.text
    assert "kamera" in panduan.text.lower()

    readiness = klien.get("/readyz")
    assert readiness.status_code == 200
    assert readiness.json() == {"ok": True}


def test_root_mengalihkan_ke_portal_akun_pada_mode_cloud(klien, monkeypatch):
    import config
    monkeypatch.setattr(config, "ENABLE_LEGACY_MONITOR", False, raising=False)
    response = klien.get("/", follow_redirects=False)
    assert response.status_code == 307
    assert response.headers["location"] == "/akun"
