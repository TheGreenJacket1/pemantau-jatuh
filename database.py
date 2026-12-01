"""database.py: penyimpanan kejadian (SQLite).

jenis:  jatuh (alarm sistem) | simulasi (tombol uji, tidak dipakai statistik/latih)
        dibatalkan (validasi dimulai lalu dibatalkan sistem) | terlewat (dicatat manual: jatuh nyata tak terdeteksi)
label:  'benar' | 'salah' | NULL
"""
import json
import logging
import os
import sqlite3
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

log = logging.getLogger("db")

JENIS_VALID = ("jatuh", "simulasi", "dibatalkan", "terlewat")
LABEL_VALID = ("benar", "salah")

SKEMA = """
CREATE TABLE IF NOT EXISTS kejadian (
    id INTEGER PRIMARY KEY AUTOINCREMENT, waktu TEXT NOT NULL, jenis TEXT NOT NULL, id_orang INTEGER,
    lokasi TEXT, foto TEXT, pesan TEXT, label TEXT, label_waktu TEXT, ditangani_waktu TEXT,
    notif_terkirim INTEGER NOT NULL DEFAULT 0, skor REAL, metrik TEXT, jejak TEXT, parameter TEXT
);
CREATE INDEX IF NOT EXISTS idx_kejadian_waktu ON kejadian(waktu);
CREATE INDEX IF NOT EXISTS idx_kejadian_jenis ON kejadian(jenis);
"""

KOLOM_RINGAN = ("id, waktu, jenis, id_orang, lokasi, foto, pesan, label, label_waktu, "
                "ditangani_waktu, notif_terkirim, skor, metrik")


def _sekarang() -> str:
    return datetime.now().isoformat(timespec="seconds")


class DB:
    def __init__(self, path):
        os.makedirs(os.path.dirname(os.path.abspath(str(path))), exist_ok=True)
        self._k = threading.Lock()
        self._c = sqlite3.connect(str(path), check_same_thread=False, timeout=15.0)
        self._c.row_factory = sqlite3.Row
        with self._k:
            try:
                self._c.execute("PRAGMA busy_timeout=5000")
                self._c.execute("PRAGMA journal_mode=WAL")
            except sqlite3.DatabaseError:
                pass
            self._c.executescript(SKEMA)
            self._c.commit()

    def tambah(self, jenis: str, id_orang: Optional[int], lokasi: str, foto: Optional[str],
               pesan: str, metrik: Optional[dict], jejak: Optional[list], skor: Optional[float],
               parameter: Optional[dict], label: Optional[str] = None) -> int:
        if jenis not in JENIS_VALID:
            raise ValueError(f"jenis tidak valid: {jenis}")
        if label is not None and label not in LABEL_VALID:
            raise ValueError("label tidak valid")
        with self._k:
            cur = self._c.execute(
                "INSERT INTO kejadian (waktu, jenis, id_orang, lokasi, foto, pesan, label, label_waktu, "
                "skor, metrik, jejak, parameter) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (_sekarang(), jenis, id_orang, lokasi, os.path.basename(foto) if foto else None, pesan,
                 label, _sekarang() if label else None, skor,
                 json.dumps(metrik or {}), json.dumps(jejak or []), json.dumps(parameter or {})))
            self._c.commit()
            return int(cur.lastrowid)

    def set_label(self, id_kejadian: int, label: Optional[str]) -> bool:
        if label is not None and label not in LABEL_VALID:
            raise ValueError("label harus 'benar', 'salah', atau null")
        with self._k:
            cur = self._c.execute("UPDATE kejadian SET label=?, label_waktu=? WHERE id=?",
                                  (label, _sekarang() if label else None, id_kejadian))
            self._c.commit()
            return cur.rowcount > 0

    def set_ditangani(self, id_kejadian: int) -> bool:
        with self._k:
            cur = self._c.execute("UPDATE kejadian SET ditangani_waktu=? WHERE id=?", (_sekarang(), id_kejadian))
            self._c.commit()
            return cur.rowcount > 0

    def set_notif(self, id_kejadian: int, terkirim: bool) -> None:
        with self._k:
            self._c.execute("UPDATE kejadian SET notif_terkirim=? WHERE id=?", (1 if terkirim else 0, id_kejadian))
            self._c.commit()

    def hapus(self, id_kejadian: int) -> Optional[str]:
        """Hapus kejadian. Return nama file foto ('' bila tak ada foto), None bila id tidak ada."""
        with self._k:
            row = self._c.execute("SELECT foto FROM kejadian WHERE id=?", (id_kejadian,)).fetchone()
            if row is None:
                return None
            self._c.execute("DELETE FROM kejadian WHERE id=?", (id_kejadian,))
            self._c.commit()
            return row["foto"] or ""

    @staticmethod
    def _ke_dict(row: sqlite3.Row) -> Dict[str, Any]:
        d = dict(row)
        for k in ("metrik", "jejak", "parameter"):
            if k in d and isinstance(d[k], str):
                try:
                    d[k] = json.loads(d[k])
                except ValueError:
                    d[k] = [] if k == "jejak" else {}
        return d

    def daftar(self, limit: int = 50, offset: int = 0, jenis: Optional[str] = None,
               label: Optional[str] = None) -> List[Dict[str, Any]]:
        limit = max(1, min(int(limit), 500))
        offset = max(0, int(offset))
        sql = f"SELECT {KOLOM_RINGAN} FROM kejadian"
        kond, arg = [], []
        if jenis:
            kond.append("jenis=?")
            arg.append(jenis)
        if label == "belum":
            kond.append("label IS NULL")
        elif label:
            kond.append("label=?")
            arg.append(label)
        if kond:
            sql += " WHERE " + " AND ".join(kond)
        sql += " ORDER BY id DESC LIMIT ? OFFSET ?"
        with self._k:
            rows = self._c.execute(sql, arg + [limit, offset]).fetchall()
        return [self._ke_dict(r) for r in rows]

    def ambil(self, id_kejadian: int, dengan_jejak: bool = False) -> Optional[Dict[str, Any]]:
        kolom = "*" if dengan_jejak else KOLOM_RINGAN
        with self._k:
            row = self._c.execute(f"SELECT {kolom} FROM kejadian WHERE id=?", (id_kejadian,)).fetchone()
        return self._ke_dict(row) if row else None

    def semua_lengkap(self, jenis: Optional[tuple] = None) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM kejadian"
        arg: list = []
        if jenis:
            sql += " WHERE jenis IN (%s)" % ",".join("?" * len(jenis))
            arg = list(jenis)
        sql += " ORDER BY id"
        with self._k:
            rows = self._c.execute(sql, arg).fetchall()
        return [self._ke_dict(r) for r in rows]

    def hitung(self) -> Dict[str, int]:
        with self._k:
            rows = self._c.execute(
                "SELECT jenis, COALESCE(label,'-') AS lb, COUNT(*) AS n FROM kejadian GROUP BY jenis, lb").fetchall()
        return {f"{r['jenis']}:{r['lb']}": r["n"] for r in rows}

    def statistik(self) -> Dict[str, Any]:
        h = self.hitung()

        def n(jenis, lb=None):
            return sum(v for k, v in h.items() if k.split(":")[0] == jenis and (lb is None or k.split(":")[1] == lb))

        alarm, benar, salah = n("jatuh"), n("jatuh", "benar"), n("jatuh", "salah")
        terlewat, dibatalkan = n("terlewat"), n("dibatalkan")
        dinilai = benar + salah
        return {
            "alarm": alarm, "benar": benar, "salah": salah, "belum_dinilai": alarm - dinilai,
            "terlewat": terlewat, "dibatalkan": dibatalkan, "simulasi": n("simulasi"),
            "presisi": round(benar / dinilai, 3) if dinilai else None,
            "recall_batas_atas": round(benar / (benar + terlewat), 3) if (benar + terlewat) else None,
            "catatan": ("Recall hanyalah batas atas: hanya jatuh terlewat yang Anda catat manual yang terhitung. "
                        "Jatuh lain yang lolos tanpa diketahui tidak ikut dihitung."),
            "siap_latih_verifier": benar + terlewat >= 15 and (salah + dibatalkan) >= 15,
        }

    def bersihkan_foto_lama(self, folder, hari: int) -> int:
        """Hapus file foto lebih tua dari 'hari' dan kosongkan kolom foto. Return jumlah file terhapus."""
        if hari <= 0:
            return 0
        batas = (datetime.now() - timedelta(days=hari)).isoformat(timespec="seconds")
        root = Path(str(folder)).resolve()
        with self._k:
            rows = self._c.execute("SELECT id, foto FROM kejadian WHERE foto IS NOT NULL AND waktu < ?",
                                   (batas,)).fetchall()
        n = 0
        for r in rows:
            nama = os.path.basename(r["foto"])
            path = (root / nama).resolve()
            if root not in path.parents:
                continue
            try:
                os.remove(path)
                n += 1
            except FileNotFoundError:
                pass
            except OSError as galat:
                log.warning("Gagal menghapus foto lama %s: %s", path, galat)
                continue
            with self._k:
                self._c.execute("UPDATE kejadian SET foto=NULL WHERE id=?", (r["id"],))
                self._c.commit()
        if n:
            log.info("Retensi: %d foto lebih tua dari %d hari dihapus.", n, hari)
        return n

    def tutup(self) -> None:
        with self._k:
            try:
                self._c.close()
            except sqlite3.Error:
                pass
