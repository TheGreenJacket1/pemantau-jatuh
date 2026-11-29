"""telegram_bot.py: bot Telegram dua arah (long polling, tanpa dependensi tambahan).

Perintah: /status /foto /riwayat /reset /bantuan. Tombol di notifikasi: "Sudah ditangani", "Alarm salah".
Keamanan: hanya chat yang sama dengan TELEGRAM_CHAT_ID yang dilayani; semua pesan dari chat lain diabaikan.
"""
import json
import logging
import os
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

import config

log = logging.getLogger("bot")

BANTUAN = ("Perintah:\n/status  kondisi sistem sekarang\n/foto  gambar kamera terbaru\n"
           "/riwayat  5 kejadian terakhir\n/reset  kembalikan status ke AMAN (ada konfirmasi)\n"
           "/bantuan  pesan ini")


class BotTelegram:
    def __init__(self, mesin, db, notifier, api: Optional[Callable] = None, config_override=None):
        self.mesin, self.db, self.notifier = mesin, db, notifier
        self.config_override = config_override
        self.api = api or self._api_http
        self._offset = 0
        self._henti = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._tolak_terakhir = 0.0

    # ---- siklus hidup -------------------------------------------------
    def aktif(self) -> bool:
        return bool(getattr(self.notifier, "aktif", False)) and bool(config.TELEGRAM_PERINTAH_AKTIF)

    def mulai(self) -> None:
        if not self.aktif():
            log.info("Bot perintah Telegram tidak aktif (token/chat belum diisi atau dimatikan).")
            return
        self._thread = threading.Thread(target=self._loop, name="bot-telegram", daemon=True)
        self._thread.start()
        log.info("Bot perintah Telegram aktif.")

    def hentikan(self) -> None:
        self._henti.set()
        if self._thread is not None:
            self._thread.join(timeout=3.0)

    # ---- HTTP ----------------------------------------------------------
    def _api_http(self, metode: str, data: Dict[str, Any], timeout: float = 15.0) -> Optional[Dict[str, Any]]:
        url = f"https://api.telegram.org/bot{self.notifier.token}/{metode}"
        req = urllib.request.Request(url, data=json.dumps(data).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as g:
            log.warning("Telegram %s HTTP %s", metode, g.code)
            if g.code == 409:
                log.error("Konflik getUpdates: ada webhook atau program lain memakai bot yang sama.")
        except Exception as g:  # noqa: BLE001
            log.warning("Telegram %s gagal: %s", metode, self.notifier._bersihkan(str(g)))
        return None

    def _loop(self) -> None:
        if self.config_override is None:
            self._loop_inti()
            return
        token_config = config.gunakan_override(self.config_override)
        try:
            self._loop_inti()
        finally:
            config.pulihkan_override(token_config)

    def _loop_inti(self) -> None:
        gagal = 0
        while not self._henti.is_set():
            r = self.api("getUpdates", {"offset": self._offset, "timeout": 25,
                                        "allowed_updates": ["message", "callback_query"]}, 35.0)
            if self._henti.is_set():
                break
            if not r or not r.get("ok"):
                gagal += 1
                self._henti.wait(min(60, 2 ** min(gagal, 6)))
                continue
            gagal = 0
            for u in r.get("result", []):
                if self._henti.is_set():
                    break
                self._offset = max(self._offset, int(u.get("update_id", 0)) + 1)
                try:
                    self.tangani(u)
                except Exception:  # noqa: BLE001
                    log.exception("Galat menangani update Telegram")

    # ---- dispatch ------------------------------------------------------
    def _sah(self, chat_id) -> bool:
        if str(chat_id) == str(self.notifier.chat_id):
            return True
        if time.monotonic() - self._tolak_terakhir > 60:
            self._tolak_terakhir = time.monotonic()
            log.warning("Pesan dari chat tidak dikenal diabaikan.")
        return False

    def tangani(self, u: Dict[str, Any]) -> None:
        if "callback_query" in u:
            cq = u["callback_query"]
            chat = (cq.get("message") or {}).get("chat", {}).get("id")
            if self._sah(chat):
                self._callback(cq)
        elif "message" in u:
            m = u["message"]
            if self._sah(m.get("chat", {}).get("id")):
                self._pesan(m)

    def _kirim(self, teks: str, tombol: Optional[List] = None) -> None:
        data: Dict[str, Any] = {"chat_id": self.notifier.chat_id, "text": teks}
        if tombol:
            data["reply_markup"] = {"inline_keyboard": tombol}
        self.api("sendMessage", data)

    # ---- perintah ------------------------------------------------------
    def _pesan(self, m: Dict[str, Any]) -> None:
        teks = (m.get("text") or "").strip()
        if not teks.startswith("/"):
            return
        perintah = teks.split()[0].split("@")[0].lower()
        if perintah == "/status":
            self._kirim(self.teks_status())
        elif perintah == "/foto":
            self._foto()
        elif perintah == "/riwayat":
            self._kirim(self.teks_riwayat())
        elif perintah == "/reset":
            self._kirim("Kembalikan semua status ke AMAN? Alarm yang sedang berjalan akan dihapus.",
                        [[{"text": "Ya, reset", "callback_data": "r:ya"},
                          {"text": "Batal", "callback_data": "r:tidak"}]])
        else:
            self._kirim(BANTUAN)

    def teks_status(self) -> str:
        s = self.mesin.status()
        if s.get("kalibrasi", {}).get("aktif"):
            kondisi = "KALIBRASI (alarm dimatikan sementara)"
        elif not s.get("memantau"):
            kondisi = "TIDAK MEMANTAU"
        else:
            kondisi = s.get("teks", "-")
        baris = [f"Status: {kondisi}", f"Lokasi: {s.get('lokasi', '-')}", f"Kamera: {s.get('kamera', '-')}",
                 f"Orang terpantau: {len(s.get('orang', []))}", f"FPS: {s.get('fps', 0)}"]
        if s.get("pesan_sistem"):
            baris.append(f"Catatan sistem: {s['pesan_sistem']}")
        return "\n".join(baris)

    def teks_riwayat(self) -> str:
        daftar = self.db.daftar(limit=5, jenis="jatuh")
        if not daftar:
            return "Belum ada kejadian jatuh tercatat."
        out = ["5 alarm jatuh terakhir:"]
        for e in daftar:
            lb = {"benar": "benar", "salah": "alarm salah"}.get(e["label"], "belum dinilai")
            out.append(f"#{e['id']}  {e['waktu'].replace('T', ' ')}  {lb}")
        return "\n".join(out)

    def _foto(self) -> None:
        data = self.mesin.jpeg_terbaru()
        if not data:
            self._kirim("Belum ada gambar dari kamera.")
            return
        os.makedirs(config.FOLDER_DATA, exist_ok=True)
        path = str(config.FOLDER_DATA / f"tmp_foto_{int(time.time() * 1000)}.jpg")
        with open(path, "wb") as f:
            f.write(data)

        def hapus(_ok, p=path):
            try:
                os.remove(p)
            except OSError:
                pass
        self.notifier.kirim_foto(path, f"Gambar terbaru {datetime.now().strftime('%H:%M:%S')}", setelah=hapus)

    # ---- tombol --------------------------------------------------------
    @staticmethod
    def papan(e: Dict[str, Any]) -> List[List[Dict[str, str]]]:
        """Susun tombol dari keadaan database, supaya selalu konsisten walau ditekan berulang."""
        if e.get("ditangani_waktu"):
            a = {"text": f"Ditangani {e['ditangani_waktu'][11:16]}", "callback_data": "n:0"}
        else:
            a = {"text": "Sudah ditangani", "callback_data": f"b:{e['id']}"}
        if e.get("label") == "salah":
            b = {"text": "Ditandai alarm salah", "callback_data": "n:0"}
        else:
            b = {"text": "Alarm salah", "callback_data": f"s:{e['id']}"}
        return [[a, b]]

    def _callback(self, cq: Dict[str, Any]) -> None:
        data = cq.get("data") or ""
        id_cq = cq.get("id")
        msg = cq.get("message") or {}
        jawab = ""
        aksi, _, arg = data.partition(":")
        if aksi in ("b", "s") and arg.isdigit():
            idk = int(arg)
            if aksi == "b":
                ok = self.db.set_ditangani(idk)
                jawab = "Ditandai sudah ditangani" if ok else "Kejadian tidak ditemukan"
            else:
                ok = self.db.set_label(idk, "salah")
                jawab = "Ditandai alarm salah" if ok else "Kejadian tidak ditemukan"
            e = self.db.ambil(idk)
            if ok and e and msg.get("message_id"):
                self.api("editMessageReplyMarkup", {"chat_id": msg["chat"]["id"], "message_id": msg["message_id"],
                                                    "reply_markup": {"inline_keyboard": self.papan(e)}})
        elif aksi == "r":
            if arg == "ya":
                self.mesin.minta_reset()
                jawab, teks = "Direset", "Status direset ke AMAN."
            else:
                jawab, teks = "Dibatalkan", "Reset dibatalkan."
            if msg.get("message_id"):
                self.api("editMessageText", {"chat_id": msg["chat"]["id"], "message_id": msg["message_id"],
                                             "text": teks})
        self.api("answerCallbackQuery", {"callback_query_id": id_cq, "text": jawab})
