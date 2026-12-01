import sys
import tempfile
import threading
import time
import types
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

_tmp = Path(tempfile.mkdtemp(prefix="uji_jatuh_"))
cfg = types.ModuleType("config")
cfg.BASE_DIR = _tmp
cfg.FOLDER_DATA = _tmp / "data"
cfg.FOLDER_MODEL = _tmp / "models"
cfg.FOLDER_CAPTURE = _tmp / "capture"
cfg.FILE_DB = cfg.FOLDER_DATA / "kejadian.db"
cfg.FILE_PENGATURAN = cfg.FOLDER_DATA / "pengaturan.json"
cfg.FILE_VERIFIER = cfg.FOLDER_MODEL / "verifier.joblib"
cfg.NAMA_LOKASI = "Ruang Uji"
cfg.TELEGRAM_PERINTAH_AKTIF = True
cfg.PENGAWAS_BATAS_DETIK = 60
cfg.HEARTBEAT_JAM = 0
cfg.RETENSI_FOTO_HARI = 0
for k, v in dict(SUDUT_HORIZONTAL=60, RASIO_ASPEK_HORIZONTAL=1.2, SUDUT_MINIMAL_UNTUK_ASPEK=30, AMBANG_PENURUNAN=0.3,
                 JENDELA_PENURUNAN=1.0, MASA_BERLAKU_PENURUNAN=3.0, DURASI_TIMER_DIAM=10, AMBANG_GERAK=0.3,
                 DURASI_GERAK_BATAL=0.5, JEDA_ABAIKAN_GERAK=1.0, DURASI_BANGUN_BATAL=1.0, DURASI_PULIH_OTOMATIS=3,
                 BATAS_POSE_HILANG=5, COOLDOWN_NOTIFIKASI=60, DURASI_MAKS_TIDAK_BANGUN=20).items():
    setattr(cfg, k, v)
sys.modules["config"] = cfg
for d in (cfg.FOLDER_DATA, cfg.FOLDER_MODEL, cfg.FOLDER_CAPTURE):
    d.mkdir(parents=True, exist_ok=True)

import pytest  # noqa: E402
from kalibrasi import Kalibrasi  # noqa: E402


class NotifPalsu:
    aktif = True
    token = "123:SECRET"
    chat_id = "42"

    def __init__(self):
        self.teks, self.foto = [], []

    def kirim_teks(self, teks, tombol=None, setelah=None):
        self.teks.append((teks, tombol))
        return True

    def kirim_foto(self, path, ket="", tombol=None, setelah=None):
        self.foto.append((path, ket))
        if setelah:
            setelah(True)
        return True

    def _bersihkan(self, t):
        return t.replace(self.token, "***")


class MesinPalsu:
    def __init__(self):
        self.notifier = NotifPalsu()
        self.berhenti = threading.Event()
        self.kalibrasi = Kalibrasi()
        self.jpeg = b"\xff\xd8fake\xff\xd9"
        self.panggilan = []
        self._hidup = True
        self.kamera_ok = True
        self.diperbarui = time.time()

    def mulai(self): self.panggilan.append("mulai")
    def hentikan(self): self.berhenti.set()
    def hidup(self): return self._hidup

    def status(self):
        umur = time.time() - self.diperbarui
        return {"status": "AMAN", "tingkat": 0, "teks": "AMAN", "orang": [{"id": 1}], "fps": 12.0, "kamera": "OK",
                "kamera_ok": self.kamera_ok, "diperbarui": self.diperbarui, "telegram": True, "lokasi": "Ruang Uji",
                "pesan_sistem": "", "verifier": False, "skeleton": True,
                "kalibrasi": {"aktif": False, "sisa": 0, "durasi": 30, "sampel": 0, "ada_hasil": False},
                "umur_data": round(umur, 1), "memantau": self._hidup and self.kamera_ok and umur < 5}

    def tunggu_jpeg(self, terakhir, timeout=2.0):
        if terakhir == -1:
            return self.jpeg, 1
        self.berhenti.set()
        return None, terakhir

    def jpeg_terbaru(self): return self.jpeg
    def minta_reset(self): self.panggilan.append("reset")
    def minta_simulasi(self): self.panggilan.append("simulasi")
    def minta_terlewat(self): self.panggilan.append("terlewat")
    def atur_skeleton(self, v): self.panggilan.append(("skeleton", v))
    def mulai_kalibrasi(self, d): self.kalibrasi.mulai(d, time.monotonic())
    def terapkan_kalibrasi(self):
        import pengaturan
        if not self.kalibrasi.hasil or not self.kalibrasi.hasil.get("ok"):
            raise ValueError("Tidak ada hasil kalibrasi yang valid.")
        return pengaturan.terapkan(self.kalibrasi.hasil["usulan"])


@pytest.fixture
def db(tmp_path):
    from database import DB
    d = DB(tmp_path / "t.db")
    yield d
    d.tutup()


@pytest.fixture
def mesin():
    return MesinPalsu()


@pytest.fixture
def klien(db, mesin):
    from fastapi.testclient import TestClient
    from server import buat_app
    folder = cfg.FOLDER_CAPTURE
    app = buat_app(mesin, db, "rahasia-uji-123", folder_foto=folder)
    with TestClient(app) as c:
        yield c


H = {"X-Requested-With": "deteksi-jatuh"}


@pytest.fixture
def masuk(klien):
    r = klien.post("/api/masuk", json={"token": "rahasia-uji-123"}, headers=H)
    assert r.status_code == 200
    return klien
