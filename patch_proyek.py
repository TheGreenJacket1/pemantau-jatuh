"""patch_proyek.py: menyiapkan main.py, config.py, dan telegram_notifier.py milik Anda untuk mode web.

Jalankan SEKALI dari folder proyek:  python patch_proyek.py
- Aman diulang (bagian yang sudah ditambal dilewati).
- Berhenti dengan pesan jelas bila pola tidak ditemukan (file Anda berbeda dari yang diperkirakan).
- Membuat cadangan *.bak_sebelum_web sekali saja.
"""
import shutil
import sys
from pathlib import Path

DIR = Path(__file__).resolve().parent
galat = []


def baca(nama):
    p = DIR / nama
    if not p.is_file():
        galat.append(f"{nama}: file tidak ditemukan di {DIR}")
        return None
    return p.read_text(encoding="utf-8")


def tulis(nama, isi):
    p = DIR / nama
    cadangan = DIR / (nama + ".bak_sebelum_web")
    if not cadangan.exists():
        shutil.copyfile(p, cadangan)
    p.write_text(isi, encoding="utf-8")


def ganti(s, nama_file, label, lama, baru):
    if baru in s:
        return s, "sudah"
    if lama not in s:
        galat.append(f"{nama_file}: pola '{label}' tidak ditemukan")
        return s, "gagal"
    return s.replace(lama, baru, 1), "ok"


def terapkan(nama_file, daftar):
    s = baca(nama_file)
    if s is None:
        return
    hasil = []
    for label, lama, baru in daftar:
        s, st = ganti(s, nama_file, label, lama, baru)
        hasil.append((label, st))
    if not any(st == "gagal" for _, st in hasil):
        if any(st == "ok" for _, st in hasil):
            tulis(nama_file, s)
    for label, st in hasil:
        print(f"  [{st:>5}] {nama_file}: {label}")


MAIN = [
    ("gambar_hud: parameter petunjuk",
     '''               t: float, tampilkan_skeleton: bool) -> None:
    """Gambar rangka, kotak tubuh, ID orang, dan panel status langsung di atas frame."""''',
     '''               t: float, tampilkan_skeleton: bool, petunjuk: Optional[str] = None) -> None:
    """Gambar rangka, kotak tubuh, ID orang, dan panel status langsung di atas frame.

    petunjuk: teks bantuan tombol di bawah layar. None = teks bawaan (mode jendela),
    "" = tidak digambar (dipakai mode web).
    """'''),
    ("gambar_hud: teks petunjuk",
     '''    petunjuk = "Q: keluar | R: reset | F: simulasi jatuh | K: rangka | T: tes Telegram"
    cv2.putText(frame, petunjuk, (10, tinggi - 8), font, 0.45, (0, 0, 0), 3, cv2.LINE_AA)
    cv2.putText(frame, petunjuk, (10, tinggi - 8), font, 0.45, (255, 255, 255), 1, cv2.LINE_AA)''',
     '''    if petunjuk is None:
        petunjuk = "Q: keluar | R: reset | F: simulasi jatuh | K: rangka | T: tes Telegram"
    if petunjuk:
        cv2.putText(frame, petunjuk, (10, tinggi - 8), font, 0.45, (0, 0, 0), 3, cv2.LINE_AA)
        cv2.putText(frame, petunjuk, (10, tinggi - 8), font, 0.45, (255, 255, 255), 1, cv2.LINE_AA)'''),
    ("buat_placeholder: tampil_keluar",
     'def buat_placeholder(pesan: str, status_kamera: str) -> "np.ndarray":',
     'def buat_placeholder(pesan: str, status_kamera: str, tampil_keluar: bool = True) -> "np.ndarray":'),
    ("buat_placeholder: teks Q",
     '''    cv2.putText(gambar, "Q: keluar", (20, tinggi - 15), font, 0.5, (200, 200, 200), 1, cv2.LINE_AA)
    return gambar''',
     '''    if tampil_keluar:
        cv2.putText(gambar, "Q: keluar", (20, tinggi - 15), font, 0.5, (200, 200, 200), 1, cv2.LINE_AA)
    return gambar'''),
]

CONFIG_BLOK_1 = '''

# ----------------------------------------------------------------------------
# 3. MODE WEB (server.py)
# ----------------------------------------------------------------------------
# 127.0.0.1 = hanya bisa dibuka dari komputer ini. Isi 0.0.0.0 di .env agar bisa dibuka dari HP/laptop lain.
WEB_HOST = os.getenv("WEB_HOST", "127.0.0.1").strip() or "127.0.0.1"
WEB_PORT = _baca_int("WEB_PORT", 8000)
# Kata sandi web. Wajib (min. 10 karakter) bila WEB_HOST bukan 127.0.0.1. Jika kosong dibuat acak saat start.
WEB_TOKEN = os.getenv("WEB_TOKEN", "").strip()

FOLDER_DATA = BASE_DIR / "data"
FILE_DB = FOLDER_DATA / "kejadian.db"
FILE_PENGATURAN = FOLDER_DATA / "pengaturan.json"
FILE_VERIFIER = FOLDER_MODEL / "verifier.joblib"

KUALITAS_STREAM = 75
FPS_STREAM_MAKS = 15
DURASI_JEJAK = 10.0

TELEGRAM_PERINTAH_AKTIF = os.getenv("TELEGRAM_PERINTAH_AKTIF", "1").strip() not in ("0", "false", "False")

# 0 = verifier hanya menampilkan skor. Notifikasi TIDAK PERNAH diblokir verifier.
VERIFIER_AMBANG = _baca_float("VERIFIER_AMBANG", 0.0)

# Hapus foto bukti yang lebih tua dari sekian hari (0 = tidak pernah).
RETENSI_FOTO_HARI = _baca_int("RETENSI_FOTO_HARI", 0)
'''

CONFIG_BLOK_2 = '''

# ----------------------------------------------------------------------------
# 4. PENGAWAS SISTEM
# ----------------------------------------------------------------------------
# Kirim peringatan Telegram bila kamera/mesin mati lebih lama dari ini (detik). Sistem yang diam-diam mati
# adalah risiko terbesar aplikasi keselamatan.
PENGAWAS_BATAS_DETIK = _baca_int("PENGAWAS_BATAS_DETIK", 60)
# Pesan "sistem aktif" berkala ke Telegram, dalam jam (0 = mati).
HEARTBEAT_JAM = _baca_int("HEARTBEAT_JAM", 0)
# Berkas log (diputar otomatis).
FILE_LOG = FOLDER_DATA / "deteksi.log"
'''


def tambah_config():
    s = baca("config.py")
    if s is None:
        return
    ubah = False
    for marka, blok in (("# 3. MODE WEB", CONFIG_BLOK_1), ("# 4. PENGAWAS SISTEM", CONFIG_BLOK_2)):
        if marka in s:
            print(f"  [sudah] config.py: {marka}")
        else:
            s += blok
            ubah = True
            print(f"  [   ok] config.py: {marka}")
    if ubah:
        tulis("config.py", s)


TELEGRAM = [
    ("import json", "import logging\nimport os", "import json\nimport logging\nimport os"),
    ("kirim_teks/kirim_foto/periksa_koneksi",
     '''    def kirim_teks(self, teks: str) -> bool:
        """Masukkan pesan teks ke antrean. True jika berhasil masuk antrean."""
        return self._antre(("teks", teks, None))

    def kirim_foto(self, path_foto: str, keterangan: str = "") -> bool:
        """Masukkan foto + keterangan ke antrean. True jika berhasil masuk antrean."""
        return self._antre(("foto", keterangan, path_foto))

    def periksa_koneksi(self) -> bool:
        """Cek token bot (getMe) di latar belakang. Hasilnya ditulis ke log."""
        return self._antre(("cek", "", None))''',
     '''    def kirim_teks(self, teks: str, tombol=None, setelah=None) -> bool:
        """Masukkan pesan teks ke antrean. True jika berhasil masuk antrean.

        tombol : (opsional) inline keyboard Telegram, mis. [[{"text": "OK", "callback_data": "x"}]]
        setelah: (opsional) fungsi f(ok: bool) yang dipanggil di thread pekerja setelah selesai.
        """
        return self._antre(("teks", teks, None, tombol, setelah))

    def kirim_foto(self, path_foto: str, keterangan: str = "", tombol=None, setelah=None) -> bool:
        """Masukkan foto + keterangan ke antrean. True jika berhasil masuk antrean."""
        return self._antre(("foto", keterangan, path_foto, tombol, setelah))

    def periksa_koneksi(self) -> bool:
        """Cek token bot (getMe) di latar belakang. Hasilnya ditulis ke log."""
        return self._antre(("cek", "", None, None, None))'''),
    ("unpack antrean",
     '''            jenis, teks, path_foto = pekerjaan
            if jenis != "cek":''',
     '''            jenis, teks, path_foto, _tombol, _setelah = pekerjaan
            if jenis != "cek":'''),
    ("_proses",
     '''    def _proses(self, pekerjaan) -> None:
        jenis, teks, path_foto = pekerjaan
''',
     '''    def _proses(self, pekerjaan) -> None:
        jenis, teks, path_foto, tombol, setelah = pekerjaan
        ok = self._proses_inti(jenis, teks, path_foto, tombol)
        if setelah is not None:
            try:
                setelah(bool(ok))
            except Exception as galat:  # noqa: BLE001
                log.error("Callback setelah-kirim gagal: %s", self._bersihkan(str(galat)))

    def _proses_inti(self, jenis, teks, path_foto, tombol) -> bool:
        markup = {"reply_markup": json.dumps({"inline_keyboard": tombol})} if tombol else {}
'''),
    ("return cek",
     '''            else:
                log.error("Koneksi Telegram gagal: %s", info)
            return
''',
     '''            else:
                log.error("Koneksi Telegram gagal: %s", info)
            return ok
'''),
    ("return teks",
     '''            ok, _, info = self._kirim_dengan_ulang(
                "sendMessage", {"chat_id": self.chat_id, "text": teks}, None
            )
            if ok:
                log.info("Pesan Telegram terkirim.")
            else:
                log.error("Pesan Telegram gagal terkirim: %s", info)
            return
''',
     '''            ok, _, info = self._kirim_dengan_ulang(
                "sendMessage", {"chat_id": self.chat_id, "text": teks, **markup}, None
            )
            if ok:
                log.info("Pesan Telegram terkirim.")
            else:
                log.error("Pesan Telegram gagal terkirim: %s", info)
            return ok
'''),
    ("return foto",
     '''                ok, _, info = self._kirim_dengan_ulang(
                    "sendMessage", {"chat_id": self.chat_id, "text": teks}, None
                )
            else:
                # Batas keterangan foto di Telegram adalah 1024 karakter.
                ok, _, info = self._kirim_dengan_ulang(
                    "sendPhoto",
                    {"chat_id": self.chat_id, "caption": teks[:1024]},
                    path_foto,
                )
            if ok:
                log.info("Notifikasi Telegram (foto + pesan) terkirim.")
            else:
                log.error("Notifikasi Telegram gagal terkirim: %s", info)
''',
     '''                ok, _, info = self._kirim_dengan_ulang(
                    "sendMessage", {"chat_id": self.chat_id, "text": teks, **markup}, None
                )
            else:
                # Batas keterangan foto di Telegram adalah 1024 karakter.
                ok, _, info = self._kirim_dengan_ulang(
                    "sendPhoto",
                    {"chat_id": self.chat_id, "caption": teks[:1024], **markup},
                    path_foto,
                )
            if ok:
                log.info("Notifikasi Telegram (foto + pesan) terkirim.")
            else:
                log.error("Notifikasi Telegram gagal terkirim: %s", info)
            return ok
        return False
'''),
]


if __name__ == "__main__":
    print("main.py"); terapkan("main.py", MAIN)
    print("config.py"); tambah_config()
    print("telegram_notifier.py"); terapkan("telegram_notifier.py", TELEGRAM)
    if galat:
        print("\nGAGAL. Tidak ada file yang diubah untuk bagian yang bermasalah:")
        for g in galat:
            print(" -", g)
        sys.exit(1)
    print("\nSelesai. Cadangan: *.bak_sebelum_web")
