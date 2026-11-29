"""verifier.py: pemberi skor kedua (opsional) untuk kejadian JATUH. Hanya penanda, tidak pernah memblokir notifikasi."""
import logging
import os
from typing import Dict, Optional

import fitur

log = logging.getLogger("verifier")


class Verifier:
    def __init__(self, model, nama_fitur, info: Dict):
        self.model = model
        self.nama_fitur = list(nama_fitur)
        self.info = info

    @classmethod
    def muat(cls, path) -> Optional["Verifier"]:
        if not os.path.isfile(str(path)):
            return None
        try:
            import joblib
            data = joblib.load(str(path))
            if list(data.get("fitur", [])) != fitur.NAMA_FITUR:
                log.warning("Verifier diabaikan: daftar fitur tidak cocok. Latih ulang.")
                return None
            log.info("Verifier dimuat (dilatih dari %s contoh).", data.get("info", {}).get("n", "?"))
            return cls(data["model"], data["fitur"], data.get("info", {}))
        except Exception as galat:  # noqa: BLE001
            log.warning("Verifier tidak bisa dimuat (%s). Fitur ini dilewati.", galat)
            return None

    def skor(self, metrik: Dict[str, float]) -> Optional[float]:
        if not metrik:
            return None
        try:
            return float(self.model.predict_proba([fitur.ke_vektor(metrik)])[0][1])
        except Exception as galat:  # noqa: BLE001
            log.warning("Gagal menghitung skor verifier: %s", galat)
            return None
