"""
telegram_notifier.py
====================
Pengirim notifikasi Telegram yang berjalan di thread terpisah.

Alasan memakai thread: mengirim data ke internet bisa memakan waktu beberapa detik.
Kalau dilakukan di program utama, tampilan kamera akan macet (freeze). Di sini pesan
dimasukkan ke antrean dan dikirim oleh thread pekerja, sehingga pemanggil langsung kembali.
"""

import json
import logging
import os
import queue
import threading
import time
from typing import Optional

import requests

log = logging.getLogger("telegram")

URL_API = "https://api.telegram.org/bot{token}/{metode}"


class TelegramNotifier:
    """Mengirim teks dan foto ke Telegram lewat Bot API tanpa memblokir program utama."""

    def __init__(
        self,
        token: str,
        chat_id: str,
        aktif: Optional[bool] = None,
        timeout: float = 20.0,
        maks_percobaan: int = 3,
    ):
        self.token = (token or "").strip()
        self.chat_id = (chat_id or "").strip()
        # Jika 'aktif' tidak ditentukan, aktif hanya bila token dan chat ID terisi.
        self.aktif = bool(self.token and self.chat_id) if aktif is None else bool(aktif)
        self.timeout = timeout
        self.maks_percobaan = max(1, maks_percobaan)

        self._antrean: "queue.Queue" = queue.Queue(maxsize=20)
        self._thread = threading.Thread(target=self._kerja, name="telegram-worker", daemon=True)
        self._thread.start()

    # ------------------------------------------------------------------
    # Antarmuka publik (semua non-blocking)
    # ------------------------------------------------------------------
    def kirim_teks(self, teks: str, tombol=None, setelah=None) -> bool:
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
        return self._antre(("cek", "", None, None, None))

    def tutup(self, tunggu: float = 8.0) -> None:
        """Selesaikan pengiriman yang masih antre (maksimal 'tunggu' detik) lalu hentikan thread."""
        try:
            self._antrean.put(None, timeout=1.0)
        except queue.Full:
            while not self._antrean.empty():
                try:
                    self._antrean.get_nowait()
                except queue.Empty:
                    break
            try:
                self._antrean.put_nowait(None)
            except queue.Full:
                return
        self._thread.join(timeout=tunggu)

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------
    def _antre(self, pekerjaan) -> bool:
        if not self.aktif:
            jenis, teks, path_foto, _tombol, _setelah = pekerjaan
            if jenis != "cek":
                log.info("[MODE SIMULASI] Telegram belum dikonfigurasi. Pesan tidak dikirim.")
                if teks:
                    log.info("[MODE SIMULASI] Isi pesan: %s", teks.replace("\n", " | "))
                if path_foto:
                    log.info("[MODE SIMULASI] Foto bukti tersimpan di: %s", path_foto)
            return False
        try:
            self._antrean.put_nowait(pekerjaan)
            return True
        except queue.Full:
            log.warning("Antrean Telegram penuh. Pesan dilewati.")
            return False

    def _bersihkan(self, teks: str) -> str:
        """Hapus token dari teks error agar tidak bocor ke log."""
        if self.token:
            teks = teks.replace(self.token, "***TOKEN***")
        return teks

    def _kerja(self) -> None:
        while True:
            pekerjaan = self._antrean.get()
            if pekerjaan is None:
                return
            try:
                self._proses(pekerjaan)
            except Exception as galat:  # noqa: BLE001 - thread pekerja tidak boleh mati
                log.error("Galat tak terduga di pengirim Telegram: %s", self._bersihkan(str(galat)))

    def _proses(self, pekerjaan) -> None:
        jenis, teks, path_foto, tombol, setelah = pekerjaan
        ok = self._proses_inti(jenis, teks, path_foto, tombol)
        if setelah is not None:
            try:
                setelah(bool(ok))
            except Exception as galat:  # noqa: BLE001
                log.error("Callback setelah-kirim gagal: %s", self._bersihkan(str(galat)))

    def _proses_inti(self, jenis, teks, path_foto, tombol) -> bool:
        markup = {"reply_markup": json.dumps({"inline_keyboard": tombol})} if tombol else {}

        if jenis == "cek":
            ok, data, info = self._kirim_dengan_ulang("getMe", {}, None)
            if ok:
                nama = data.get("result", {}).get("username", "?")
                log.info("Koneksi Telegram OK. Bot terhubung: @%s", nama)
            else:
                log.error("Koneksi Telegram gagal: %s", info)
            return ok

        if jenis == "teks":
            ok, _, info = self._kirim_dengan_ulang(
                "sendMessage", {"chat_id": self.chat_id, "text": teks, **markup}, None
            )
            if ok:
                log.info("Pesan Telegram terkirim.")
            else:
                log.error("Pesan Telegram gagal terkirim: %s", info)
            return ok

        if jenis == "foto":
            if not path_foto or not os.path.isfile(path_foto):
                log.warning("Foto tidak ditemukan (%s). Mengirim teks saja.", path_foto)
                ok, _, info = self._kirim_dengan_ulang(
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

    def _kirim_dengan_ulang(self, metode: str, data: dict, path_foto: Optional[str]):
        """Kirim permintaan dengan beberapa kali percobaan. Return (ok, json, info_galat)."""
        url = URL_API.format(token=self.token, metode=metode)
        info = "tidak diketahui"

        for percobaan in range(1, self.maks_percobaan + 1):
            try:
                if path_foto:
                    with open(path_foto, "rb") as berkas:
                        resp = requests.post(
                            url, data=data, files={"photo": berkas}, timeout=self.timeout
                        )
                else:
                    resp = requests.post(url, data=data, timeout=self.timeout)

                try:
                    isi = resp.json()
                except ValueError:
                    isi = {}

                if resp.ok and isi.get("ok"):
                    return True, isi, ""

                deskripsi = isi.get("description", resp.text[:200])
                info = f"HTTP {resp.status_code}: {deskripsi}"

                # Galat konfigurasi: mengulang tidak ada gunanya.
                if resp.status_code in (400, 401, 403, 404):
                    info += " | " + self._saran(resp.status_code, deskripsi)
                    return False, isi, info

                if resp.status_code == 429:
                    tunggu = isi.get("parameters", {}).get("retry_after", 3)
                    time.sleep(min(float(tunggu), 15.0))
                    continue

            except requests.RequestException as galat:
                info = self._bersihkan(f"{type(galat).__name__}: {galat}")
            except OSError as galat:
                info = f"Gagal membaca berkas foto: {galat}"
                return False, {}, info

            if percobaan < self.maks_percobaan:
                jeda = 2.0 * percobaan
                log.warning(
                    "Pengiriman Telegram gagal (%s). Percobaan ulang %d/%d dalam %.0f detik.",
                    info, percobaan, self.maks_percobaan - 1, jeda,
                )
                time.sleep(jeda)

        return False, {}, info

    @staticmethod
    def _saran(kode: int, deskripsi: str) -> str:
        d = deskripsi.lower()
        if kode in (401, 404):
            return "Token bot salah. Salin ulang token dari @BotFather."
        if "chat not found" in d:
            return ("Chat ID salah, atau Anda belum menekan Start pada bot Anda. "
                    "Buka bot Anda di Telegram lalu tekan Start.")
        if "bot was blocked" in d or kode == 403:
            return "Bot diblokir atau tidak punya izin. Buka bot lalu tekan Start, atau tambahkan ke grup."
        return "Periksa kembali token dan Chat ID di file .env."
