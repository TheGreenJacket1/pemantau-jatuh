import json
import numpy as np
import pytest

import pengaturan
from conftest import MesinPalsu, cfg
from kalibrasi import Kalibrasi
from pengawas import Pengawas
from telegram_bot import BotTelegram


class Api:
    def __init__(self):
        self.calls = []

    def __call__(self, metode, data, timeout=15):
        self.calls.append((metode, data))
        return {"ok": True, "result": []}


def bot_baru(db, mesin):
    api = Api()
    return BotTelegram(mesin, db, mesin.notifier, api=api), api


def cb(data, chat=42, mid=7):
    return {"update_id": 1, "callback_query": {"id": "q", "data": data, "message": {"message_id": mid, "chat": {"id": chat}}}}


def pesan(teks, chat=42):
    return {"update_id": 1, "message": {"text": teks, "chat": {"id": chat}}}


def test_bot_abaikan_chat_asing(db, mesin):
    bot, api = bot_baru(db, mesin)
    bot.tangani(pesan("/status", chat=999))
    bot.tangani(cb("r:ya", chat=999))
    assert api.calls == [] and "reset" not in mesin.panggilan


def test_bot_status_tidak_memantau(db, mesin):
    mesin.kamera_ok = False
    bot, api = bot_baru(db, mesin)
    bot.tangani(pesan("/status"))
    assert "TIDAK MEMANTAU" in api.calls[0][1]["text"]


def test_bot_reset_butuh_konfirmasi(db, mesin):
    bot, api = bot_baru(db, mesin)
    bot.tangani(pesan("/reset"))
    assert "reset" not in mesin.panggilan and api.calls[0][1]["reply_markup"]["inline_keyboard"]
    bot.tangani(cb("r:ya"))
    assert "reset" in mesin.panggilan


def test_bot_tombol_ditangani_dan_salah(db, mesin):
    i = db.tambah("jatuh", 1, "L", None, "", {}, [], None, {})
    bot, api = bot_baru(db, mesin)
    bot.tangani(cb(f"b:{i}"))
    bot.tangani(cb(f"s:{i}"))
    e = db.ambil(i)
    assert e["ditangani_waktu"] and e["label"] == "salah"
    papan = [c for c in api.calls if c[0] == "editMessageReplyMarkup"][-1][1]["reply_markup"]["inline_keyboard"][0]
    assert papan[0]["callback_data"] == "n:0" and papan[1]["callback_data"] == "n:0"
    assert all(c[0] != "answerCallbackQuery" or True for c in api.calls)
    assert [c for c in api.calls if c[0] == "answerCallbackQuery"]


def test_bot_callback_sampah_aman(db, mesin):
    bot, api = bot_baru(db, mesin)
    bot.tangani(cb("b:abc"))
    bot.tangani(cb("zzz"))
    bot.tangani(cb("b:9999"))
    assert [c for c in api.calls if c[0] == "answerCallbackQuery"]


def test_bot_foto_dan_riwayat(db, mesin):
    bot, api = bot_baru(db, mesin)
    bot.tangani(pesan("/foto"))
    assert len(mesin.notifier.foto) == 1
    bot.tangani(pesan("/riwayat"))
    assert "Belum ada" in api.calls[-1][1]["text"]


def test_pengawas_kirim_sekali_lalu_pulih(db):
    mesin, jam = MesinPalsu(), [0.0]
    p = Pengawas(mesin, db, mesin.notifier, jam=lambda: jam[0])
    mesin.kamera_ok = False
    p.periksa()
    assert not mesin.notifier.teks and p.peringatan()
    jam[0] = 61
    mesin.diperbarui = __import__("time").time()
    p.periksa(); p.periksa()
    assert len(mesin.notifier.teks) == 1 and "Kamera terputus" in mesin.notifier.teks[0][0]
    mesin.kamera_ok = True
    jam[0] = 70
    p.periksa()
    assert len(mesin.notifier.teks) == 2 and "tersambung kembali" in mesin.notifier.teks[1][0] and not p.peringatan()


def test_pengawas_mesin_mati(db):
    mesin = MesinPalsu()
    p = Pengawas(mesin, db, mesin.notifier, jam=lambda: 0.0)
    mesin._hidup = False
    p.periksa()
    assert "Mesin deteksi berhenti" in mesin.notifier.teks[0][0]


def test_kalibrasi_normal_dan_tolak_berbaring():
    k = Kalibrasi(); k.mulai(30, 0.0)
    rng = np.random.default_rng(0)
    for i in range(200):
        k.tambah(i * 0.15, float(rng.uniform(0, 50)), float(rng.uniform(0.3, 0.9)), float(rng.uniform(0, 0.15)), 0.2, False)
    k.tambah(31, 10, .5, .1, .2, False)
    assert k.hasil["ok"] and 0.25 <= k.hasil["usulan"]["AMBANG_PENURUNAN"] <= 0.6
    k2 = Kalibrasi(); k2.mulai(30, 0.0)
    for i in range(100):
        k2.tambah(i * 0.3, 85, 2.0, 0.5, 0.0, True)
    k2.tambah(31, 85, 2.0, 0.5, 0.0, True)
    assert not k2.hasil["ok"] and "terbaring" in k2.hasil["galat"]


def test_pengaturan_nan_ditolak():
    with pytest.raises(ValueError):
        pengaturan.terapkan({"AMBANG_PENURUNAN": float("nan")})
    with pytest.raises(ValueError):
        pengaturan.terapkan({"AMBANG_PENURUNAN": "abc"})


def test_pengaturan_file_rusak_diabaikan():
    cfg.FILE_PENGATURAN.write_text("{bukan json", encoding="utf-8")
    pengaturan.muat()
    cfg.FILE_PENGATURAN.write_text(json.dumps({"AMBANG_PENURUNAN": 99, "SUDUT_HORIZONTAL": 70}), encoding="utf-8")
    pengaturan.muat()
    assert cfg.SUDUT_HORIZONTAL == 70 and cfg.AMBANG_PENURUNAN == 0.3
    pengaturan.reset_bawaan()


def test_latih_verifier_tolak_data_sedikit_dan_latih_data_cukup(db):
    import latih_verifier as lv
    import fitur
    X = np.zeros((5, len(fitur.NAMA_FITUR))); y = np.array([1, 0, 1, 0, 1])
    with pytest.raises(ValueError):
        lv.latih(X, y)
    rng = np.random.default_rng(1)
    pos = rng.normal(2, 1, (30, 9)); neg = rng.normal(0, 1, (30, 9))
    model, info = lv.latih(np.vstack([pos, neg]), np.array([1] * 30 + [0] * 30))
    assert info["auc_cv"] > 0.9 and model.predict_proba(pos[:1])[0][1] > 0.5


def test_verifier_muat_dan_skor(tmp_path):
    import joblib, latih_verifier as lv, fitur
    from verifier import Verifier
    rng = np.random.default_rng(2)
    X = np.vstack([rng.normal(2, 1, (20, 9)), rng.normal(0, 1, (20, 9))]); y = np.array([1] * 20 + [0] * 20)
    model, info = lv.latih(X, y)
    p = tmp_path / "v.joblib"
    joblib.dump({"model": model, "fitur": fitur.NAMA_FITUR, "info": info}, p)
    v = Verifier.muat(p)
    assert v is not None and 0 <= v.skor({k: 2.0 for k in fitur.NAMA_FITUR}) <= 1
    joblib.dump({"model": model, "fitur": ["lain"], "info": info}, p)
    assert Verifier.muat(p) is None


def test_retensi_foto(db, tmp_path):
    f = tmp_path / "lama.jpg"; f.write_bytes(b"x")
    i = db.tambah("jatuh", 1, "L", "lama.jpg", "", {}, [], None, {})
    db._c.execute("UPDATE kejadian SET waktu='2000-01-01T00:00:00' WHERE id=?", (i,)); db._c.commit()
    assert db.bersihkan_foto_lama(tmp_path, 30) == 1 and not f.exists() and db.ambil(i)["foto"] is None
