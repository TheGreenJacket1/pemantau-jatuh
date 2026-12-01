"""pengawas.py: memantau kesehatan sistem itu sendiri.

Aplikasi keselamatan paling berbahaya saat DIAM-DIAM mati: layar tetap "AMAN" padahal kamera putus.
Pengawas mengirim peringatan Telegram bila mesin berhenti, kamera putus, atau data status membeku,
mengirim kabar pulih, heartbeat berkala (opsional), dan menjalankan retensi foto.
"""
import logging
import threading
import time
from typing import Callable, Dict, List

import config

log = logging.getLogger("pengawas")

INTERVAL = 5.0
UMUR_BEKU = 20.0


class Pengawas:
    def __init__(self, mesin, db, notifier, jam: Callable[[], float] = time.monotonic, config_override=None):
        self.mesin = mesin
        self.db = db
        self.notifier = notifier
        self._jam = jam
        self.config_override = config_override
        self._berhenti = threading.Event()
        self._thread = None
        # kunci -> {"sejak": float|None, "diberitahu": bool, "teks": str}
        self._kondisi: Dict[str, Dict] = {k: {"sejak": None, "diberitahu": False, "teks": ""}
                                          for k in ("mesin", "kamera", "beku")}
        self._heartbeat_terakhir = jam()
        self._retensi_terakhir = 0.0

    def mulai(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="pengawas", daemon=True)
        self._thread.start()

    def hentikan(self) -> None:
        self._berhenti.set()
        if self._thread:
            self._thread.join(timeout=3.0)

    def _loop(self) -> None:
        token_cfg = None
        if self.config_override is not None and hasattr(config, "gunakan_override"):
            token_cfg = config.gunakan_override(self.config_override)
        try:
            while not self._berhenti.wait(INTERVAL):
                try:
                    self.periksa()
                except Exception:  # noqa: BLE001
                    log.exception("Pengawas galat (diabaikan)")
        finally:
            if token_cfg is not None:
                config.pulihkan_override(token_cfg)

    def _kabari(self, teks: str) -> None:
        log.warning("PENGAWAS: %s", teks)
        try:
            self.notifier.kirim_teks(f"[SISTEM] {teks}\nLokasi: {config.NAMA_LOKASI}")
        except Exception:  # noqa: BLE001
            log.exception("Gagal mengirim kabar pengawas")

    def _atur(self, kunci: str, buruk: bool, t: float, batas: float, teks_buruk: str, teks_pulih: str) -> None:
        k = self._kondisi[kunci]
        if buruk:
            if k["sejak"] is None:
                k["sejak"] = t
            k["teks"] = teks_buruk
            if not k["diberitahu"] and t - k["sejak"] >= batas:
                k["diberitahu"] = True
                self._kabari(f"{teks_buruk} (sudah {int(t - k['sejak'])} detik). Sistem TIDAK memantau jatuh.")
        else:
            if k["diberitahu"]:
                self._kabari(teks_pulih)
            k["sejak"], k["diberitahu"], k["teks"] = None, False, ""

    def periksa(self) -> None:
        t = self._jam()
        batas = float(getattr(config, "PENGAWAS_BATAS_DETIK", 60))
        s = self.mesin.status()
        hidup = self.mesin.hidup()
        self._atur("mesin", not hidup, t, 0.0, "Mesin deteksi berhenti", "Mesin deteksi berjalan kembali.")
        if hidup:
            self._atur("kamera", not s.get("kamera_ok"), t, batas, "Kamera terputus", "Kamera tersambung kembali.")
            self._atur("beku", s.get("umur_data", 0) > UMUR_BEKU, t, 0.0, "Pemrosesan video macet",
                       "Pemrosesan video pulih.")
        else:
            for k in ("kamera", "beku"):
                self._kondisi[k].update(sejak=None, diberitahu=False, teks="")

        jam_hb = float(getattr(config, "HEARTBEAT_JAM", 0))
        if jam_hb > 0 and t - self._heartbeat_terakhir >= jam_hb * 3600:
            self._heartbeat_terakhir = t
            self._kabari(f"Sistem aktif. Kamera: {s.get('kamera', '-')}. Status: {s.get('teks', '-')}.")

        if t - self._retensi_terakhir >= 3600:
            self._retensi_terakhir = t
            hari = int(getattr(config, "RETENSI_FOTO_HARI", 0))
            if hari > 0:
                try:
                    self.db.bersihkan_foto_lama(config.FOLDER_CAPTURE, hari)
                except Exception:  # noqa: BLE001
                    log.exception("Retensi foto gagal")

    def peringatan(self) -> List[str]:
        """Masalah yang sedang berlangsung (untuk dashboard)."""
        return [k["teks"] for k in self._kondisi.values() if k["sejak"] is not None and k["teks"]]
