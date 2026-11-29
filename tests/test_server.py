from conftest import H, cfg


def test_halaman_tanpa_login_adalah_form_masuk(klien):
    assert "Kata sandi" in klien.get("/").text


def test_api_butuh_login(klien):
    for url in ("/api/status", "/api/kejadian", "/api/pengaturan", "/stream.mjpg", "/api/ekspor.csv"):
        assert klien.get(url).status_code == 401, url


def test_login_salah_lalu_terkunci(klien):
    for _ in range(5):
        assert klien.post("/api/masuk", json={"token": "salah"}, headers=H).status_code == 401
    assert klien.post("/api/masuk", json={"token": "rahasia-uji-123"}, headers=H).status_code == 429


def test_login_tanpa_header_ditolak(klien):
    assert klien.post("/api/masuk", json={"token": "rahasia-uji-123"}).status_code == 403


def test_aksi_tanpa_header_csrf_ditolak(masuk):
    assert masuk.post("/api/reset").status_code == 403
    assert masuk.post("/api/reset", headers=H).status_code == 200


def test_cookie_httponly_samesite(klien):
    r = klien.post("/api/masuk", json={"token": "rahasia-uji-123"}, headers=H)
    c = r.headers["set-cookie"].lower()
    assert "httponly" in c and "samesite=strict" in c


def test_header_keamanan(masuk):
    r = masuk.get("/api/status")
    assert r.headers["x-frame-options"] == "DENY" and "default-src 'self'" in r.headers["content-security-policy"]


def test_status_dan_healthz(masuk, mesin):
    assert masuk.get("/api/status").json()["memantau"] is True
    assert masuk.get("/healthz").status_code == 200
    mesin.kamera_ok = False
    assert masuk.get("/healthz").status_code == 503


def test_path_traversal_foto(masuk):
    (cfg.FOLDER_CAPTURE / "a.jpg").write_bytes(b"x")
    assert masuk.get("/foto/a.jpg").status_code == 200
    for n in ("..%2Fconfig.py", "a.txt", "%2e%2e%2fsecret.jpg", "../a.jpg"):
        assert masuk.get(f"/foto/{n}").status_code == 404, n


def test_alur_kejadian_label_ditangani_hapus(masuk, db):
    (cfg.FOLDER_CAPTURE / "k1.jpg").write_bytes(b"x")
    i = db.tambah("jatuh", 1, "L", "k1.jpg", "p", {"sudut_maks": 80}, [], None, {})
    d = masuk.get("/api/kejadian").json()
    assert d[0]["foto_url"] == "/foto/k1.jpg"
    assert masuk.post(f"/api/kejadian/{i}/label", json={"label": "salah"}, headers=H).status_code == 200
    assert masuk.post(f"/api/kejadian/{i}/label", json={"label": "ngawur"}, headers=H).status_code == 422
    assert masuk.post(f"/api/kejadian/{i}/ditangani", headers=H).status_code == 200
    e = masuk.get(f"/api/kejadian/{i}").json()
    assert e["label"] == "salah" and e["ditangani_waktu"]
    assert masuk.delete(f"/api/kejadian/{i}", headers=H).status_code == 200
    assert not (cfg.FOLDER_CAPTURE / "k1.jpg").exists()
    assert masuk.delete(f"/api/kejadian/{i}", headers=H).status_code == 404


def test_statistik_dan_ekspor(masuk, db):
    db.tambah("jatuh", 1, "L", None, "", {"sudut_maks": 80}, [], 0.8, {}, label="benar")
    db.tambah("jatuh", 1, "L", None, "", {"sudut_maks": 40}, [], 0.2, {}, label="salah")
    db.tambah("terlewat", None, "L", None, "", {}, [], None, {}, label="benar")
    s = masuk.get("/api/statistik").json()
    assert s["alarm"] == 2 and s["presisi"] == 0.5 and s["recall_batas_atas"] == 0.5
    csv = masuk.get("/api/ekspor.csv").text.splitlines()
    assert csv[0].startswith("id,waktu,jenis,label,skor,penurunan_maks") and len(csv) == 4


def test_pengaturan_validasi_dan_simpan(masuk):
    assert masuk.post("/api/pengaturan", json={"nilai": {"AMBANG_PENURUNAN": 5}}, headers=H).status_code == 422
    assert masuk.post("/api/pengaturan", json={"nilai": {"BUKAN_ADA": 1}}, headers=H).status_code == 422
    assert masuk.post("/api/pengaturan", json={"nilai": {"AMBANG_PENURUNAN": 0.4}}, headers=H).status_code == 200
    assert cfg.AMBANG_PENURUNAN == 0.4 and cfg.FILE_PENGATURAN.exists()
    assert masuk.post("/api/pengaturan/reset", headers=H).status_code == 200
    assert cfg.AMBANG_PENURUNAN == 0.3 and not cfg.FILE_PENGATURAN.exists()


def test_kalibrasi_tanpa_hasil_ditolak(masuk):
    assert masuk.post("/api/kalibrasi/terapkan", headers=H).status_code == 422


def test_stream_mengirim_frame(masuk):
    with masuk.stream("GET", "/stream.mjpg") as r:
        assert r.status_code == 200 and "multipart/x-mixed-replace" in r.headers["content-type"]
        data = b"".join(r.iter_bytes())
    assert b"--frame" in data and b"fake" in data


def test_keluar_menghapus_sesi(masuk):
    assert masuk.post("/api/keluar", headers=H).status_code == 200
    assert masuk.get("/api/status").status_code == 401
