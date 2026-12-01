"""kalibrasi.py: wizard kalibrasi dari gerakan NORMAL.

BATASAN: hanya mengurangi alarm palsu dari gerakan normal yang direkam. Tidak bisa membuktikan
bahwa jatuh asli tetap terdeteksi. Selalu uji dengan simulasi/rekaman jatuh sesudah menerapkan hasilnya.
"""
import threading
from typing import Any, Dict, List, Optional

import numpy as np

import config

MIN_SAMPEL = 60
MAKS_FRAKSI_TERBARING = 0.20


class Kalibrasi:
    def __init__(self):
        self._kunci = threading.RLock()
        self.aktif = False
        self.durasi = 30.0
        self.mulai_t = 0.0
        self.hasil: Optional[Dict[str, Any]] = None
        self._sampel: Dict[str, List[float]] = {}

    def mulai(self, durasi: float, t: float) -> None:
        with self._kunci:
            self.aktif = True
            self.durasi = float(max(10.0, min(120.0, durasi)))
            self.mulai_t = t
            self.hasil = None
            self._sampel = {"sudut": [], "rasio": [], "turun": [], "gerak": [], "horizontal": []}

    def batal(self) -> None:
        with self._kunci:
            self.aktif = False
            self._sampel = {}

    def sisa(self, t: float) -> float:
        with self._kunci:
            return max(0.0, self.durasi - (t - self.mulai_t)) if self.aktif else 0.0

    def jumlah(self) -> int:
        with self._kunci:
            return len(self._sampel.get("sudut", []))

    def status_ringkas(self, t: float) -> Dict[str, Any]:
        with self._kunci:
            sisa = max(0.0, self.durasi - (t - self.mulai_t)) if self.aktif else 0.0
            return {
                "aktif": self.aktif,
                "sisa": round(sisa, 1),
                "durasi": self.durasi,
                "sampel": len(self._sampel.get("sudut", [])),
                "ada_hasil": self.hasil is not None,
            }

    def tambah(self, t: float, sudut: float, rasio: float, turun: float, gerak: float, horizontal: bool) -> bool:
        """Catat satu sampel. True jika waktu rekam selesai (hasil sudah dihitung)."""
        with self._kunci:
            if not self.aktif:
                return False
            s = self._sampel
            s["sudut"].append(sudut)
            s["rasio"].append(rasio)
            s["turun"].append(turun)
            s["gerak"].append(gerak)
            s["horizontal"].append(1.0 if horizontal else 0.0)
            if t - self.mulai_t >= self.durasi:
                self.aktif = False
                self.hasil = self._hitung()
                return True
            return False

    def selesaikan_paksa(self) -> None:
        with self._kunci:
            if self.aktif:
                self.aktif = False
                self.hasil = self._hitung()

    def _hitung(self) -> Dict[str, Any]:
        n = self.jumlah()
        saat_ini = {"SUDUT_HORIZONTAL": float(config.SUDUT_HORIZONTAL),
                    "RASIO_ASPEK_HORIZONTAL": float(config.RASIO_ASPEK_HORIZONTAL),
                    "AMBANG_PENURUNAN": float(config.AMBANG_PENURUNAN)}
        if n < MIN_SAMPEL:
            return {"ok": False, "n": n, "galat": f"Sampel terlalu sedikit ({n}, minimal {MIN_SAMPEL}). "
                    "Pastikan 1 orang terlihat jelas selama perekaman."}
        s = {k: np.asarray(v, dtype=float) for k, v in self._sampel.items()}
        frak_baring = float(s["horizontal"].mean())
        if frak_baring > MAKS_FRAKSI_TERBARING:
            return {"ok": False, "n": n, "galat": f"{frak_baring * 100:.0f}% sampel terbaca terbaring. Kalibrasi "
                    "memerlukan gerakan normal (berdiri, duduk, jalan, membungkuk). Ulangi tanpa berbaring."}

        def ringkas(arr):
            return {"p50": float(np.percentile(arr, 50)), "p95": float(np.percentile(arr, 95)),
                    "p99": float(np.percentile(arr, 99)), "maks": float(arr.max())}

        stat = {"sudut": ringkas(s["sudut"]), "rasio": ringkas(s["rasio"]),
                "turun": ringkas(s["turun"]), "gerak": ringkas(s["gerak"])}
        peringatan: List[str] = []

        usul_turun = round(float(np.clip(1.3 * stat["turun"]["p99"], 0.25, 0.60)), 2)

        p99_sudut = stat["sudut"]["p99"]
        usul_sudut = saat_ini["SUDUT_HORIZONTAL"]
        if p99_sudut + 10.0 > usul_sudut:
            usul_sudut = min(75.0, p99_sudut + 10.0)
            if p99_sudut + 10.0 > 75.0:
                peringatan.append("Gerakan normal sangat miring (sudut tinggi). Sudut dibatasi 75 derajat; "
                                  "posisi kamera atau cara membungkuk mungkin perlu diubah.")
        usul_sudut = round(usul_sudut, 0)

        mask = s["sudut"] >= float(config.SUDUT_MINIMAL_UNTUK_ASPEK)
        usul_rasio = saat_ini["RASIO_ASPEK_HORIZONTAL"]
        if mask.sum() >= 10:
            p99_rasio = float(np.percentile(s["rasio"][mask], 99))
            if p99_rasio + 0.1 > usul_rasio:
                usul_rasio = min(2.0, round(p99_rasio + 0.15, 2))

        usulan = {"AMBANG_PENURUNAN": usul_turun, "SUDUT_HORIZONTAL": usul_sudut,
                  "RASIO_ASPEK_HORIZONTAL": round(usul_rasio, 2)}
        perubahan = [k for k, v in usulan.items() if abs(v - saat_ini[k]) > 1e-6]
        if usul_turun < saat_ini["AMBANG_PENURUNAN"]:
            peringatan.append("Usulan AMBANG_PENURUNAN lebih RENDAH dari nilai sekarang (lebih peka). "
                              "Terapkan hanya jika akan diuji dengan simulasi jatuh.")
        if n < 150:
            peringatan.append("Sampel masih sedikit. Hasil lebih andal bila gerakan lebih beragam.")
        peringatan.append("Kalibrasi hanya mengurangi alarm palsu dari gerakan normal. Ketepatan mendeteksi "
                          "jatuh asli belum terbukti. Uji dengan rekaman/simulasi jatuh.")
        return {"ok": True, "n": n, "durasi": self.durasi, "statistik": stat, "saat_ini": saat_ini,
                "usulan": usulan, "perubahan": perubahan, "peringatan": peringatan}
