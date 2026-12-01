"""Kelas dasar adaptor sumber video kamera dan pengecualian terstruktur."""
import logging
import threading
import time
from typing import Any, Dict, Optional, Tuple

import cv2
import numpy as np

from kamera.model import (
    LABEL_STATUS,
    STATUS_AKTIF,
    STATUS_BELUM_DIKONFIGURASI,
    STATUS_KONEKSI_TERPUTUS,
    STATUS_MENGAMBIL_VIDEO,
    STATUS_MENGHUBUNGKAN,
    STATUS_TERHUBUNG,
    sensor_teks,
)

log = logging.getLogger("kamera.manajer")


class GalatKameraTerstruktur(Exception):
    """Galat kamera dengan kode status terstandar dan pesan aman untuk pengguna."""

    def __init__(self, status_kode: str, pesan: str):
        super().__init__(pesan)
        self.status_kode = status_kode
        self.pesan = pesan


def encode_pratinjau_jpeg(frame: np.ndarray, kualitas: int = 85) -> Optional[bytes]:
    if frame is None or frame.size == 0:
        return None
    ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), int(kualitas)])
    return buf.tobytes() if ok else None


class AdaptorKameraDasar:
    """Antarmuka adaptor kamera yang kompatibel dengan main.SumberVideo / engine.MesinDeteksi."""

    mode_file = False
    selesai = False

    def __init__(
        self,
        jenis: str,
        label_sumber: str = "",
        *,
        batas_frame_segar: float = 2.5,
        batas_tanpa_frame: float = 5.0,
        jeda_reconnect: float = 3.0,
        timeout_koneksi: float = 8.0,
    ):
        self.jenis = jenis
        self.label_sumber = label_sumber
        self.batas_frame_segar = max(1.0, float(batas_frame_segar))
        self.batas_tanpa_frame = max(2.0, float(batas_tanpa_frame))
        self.jeda_reconnect = max(0.5, float(jeda_reconnect))
        self.timeout_koneksi = max(2.0, float(timeout_koneksi))

        self._kunci = threading.Lock()
        self._frame: Optional[np.ndarray] = None
        self._id = 0
        self._waktu_frame: Optional[float] = None
        self._status_kode = STATUS_BELUM_DIKONFIGURASI
        self._pesan_status = LABEL_STATUS[STATUS_BELUM_DIKONFIGURASI]
        self._lebar = 0
        self._tinggi = 0
        self._fps_sumber = 0.0
        self._codec = ""
        self._transport = ""
        self._perangkat_nama = ""

        self._berjalan = False
        self._thread: Optional[threading.Thread] = None
        self._henti_event = threading.Event()
        self._waktu_fps_lalu: Optional[float] = None

    def mulai(self) -> None:
        with self._kunci:
            if self._berjalan and self._thread is not None and self._thread.is_alive():
                return
            self._berjalan = True
            self._henti_event.clear()
            self._status_kode = STATUS_MENGHUBUNGKAN
            self._pesan_status = "Menghubungkan ke kamera..."
            self._thread = threading.Thread(
                target=self._loop_aman,
                name=f"kamera-{self.jenis}",
                daemon=True,
            )
            self._thread.start()

    def hentikan(self) -> None:
        with self._kunci:
            self._berjalan = False
            self._henti_event.set()
            th = self._thread
        self._tutup_sumber_aktif()
        if th is not None and th is not threading.current_thread():
            th.join(timeout=3.0)
        with self._kunci:
            self._thread = None
            self._frame = None
            self._status_kode = STATUS_KONEKSI_TERPUTUS
            self._pesan_status = "Koneksi kamera dihentikan."

    def _tutup_sumber_aktif(self) -> None:
        """Override di subclass untuk menutup handle/subprocess aktif dengan aman."""

    def _loop_aman(self) -> None:
        try:
            self._loop()
        except Exception as e:  # noqa: BLE001
            log.exception("Adaptor kamera %s berhenti karena galat tak terduga", self.jenis)
            self._set_status(STATUS_KONEKSI_TERPUTUS, f"Koneksi kamera terhenti: {sensor_teks(e)}")

    def _loop(self) -> None:
        raise NotImplementedError

    def _tidur(self, detik: float) -> bool:
        """Tidur yang dapat dibatalkan seketika oleh hentikan(). Return True jika masih berjalan."""
        self._henti_event.wait(max(0.0, detik))
        return self._berjalan and not self._henti_event.is_set()

    def _set_status(self, kode: str, pesan: str = "") -> None:
        teks = pesan or LABEL_STATUS.get(kode, kode)
        with self._kunci:
            self._status_kode = kode
            self._pesan_status = teks

    def _kosongkan_frame(self) -> None:
        with self._kunci:
            self._frame = None

    def _pasang_frame(
        self,
        frame: np.ndarray,
        *,
        codec: Optional[str] = None,
        transport: Optional[str] = None,
        perangkat_nama: Optional[str] = None,
        fps_klaim: Optional[float] = None,
    ) -> None:
        if frame is None or frame.size == 0:
            return
        sekarang = time.monotonic()
        h, w = frame.shape[:2]
        with self._kunci:
            self._frame = frame
            self._id += 1
            self._waktu_frame = sekarang
            self._lebar = int(w)
            self._tinggi = int(h)
            if codec:
                self._codec = str(codec)
            if transport:
                self._transport = str(transport)
            if perangkat_nama:
                self._perangkat_nama = str(perangkat_nama)
            if self._waktu_fps_lalu is not None:
                dt = sekarang - self._waktu_fps_lalu
                if 0.001 < dt < 5.0:
                    inst = 1.0 / dt
                    self._fps_sumber = inst if self._fps_sumber <= 0 else (0.85 * self._fps_sumber + 0.15 * inst)
            elif fps_klaim and fps_klaim > 0:
                self._fps_sumber = float(fps_klaim)
            self._waktu_fps_lalu = sekarang
            self._status_kode = STATUS_MENGAMBIL_VIDEO
            self._pesan_status = f"Mengambil video ({w}x{h})"

    # --- Antarmuka kompatibel main.SumberVideo / engine.MesinDeteksi ---
    def ambil_frame(self) -> Tuple[Optional[np.ndarray], int]:
        with self._kunci:
            return self._frame, self._id

    def umur_frame(self) -> float:
        with self._kunci:
            wf = self._waktu_frame
        if wf is None:
            return float("inf")
        return time.monotonic() - wf

    def terhubung(self) -> bool:
        with self._kunci:
            kode = self._status_kode
            wf = self._waktu_frame
        if kode not in STATUS_AKTIF or wf is None:
            return False
        return (time.monotonic() - wf) <= self.batas_frame_segar

    def kode_status(self) -> str:
        with self._kunci:
            kode = self._status_kode
            wf = self._waktu_frame
        if kode in STATUS_AKTIF and (wf is None or (time.monotonic() - wf) > self.batas_frame_segar):
            return STATUS_KONEKSI_TERPUTUS
        return kode

    def status_koneksi(self) -> str:
        kode = self.kode_status()
        label = LABEL_STATUS.get(kode, kode)
        with self._kunci:
            pesan = self._pesan_status
        if kode in (STATUS_TERHUBUNG, STATUS_MENGAMBIL_VIDEO):
            return label.upper()
        if pesan and pesan.lower() != label.lower():
            return f"{label}: {pesan}"[:110]
        return label

    def info_koneksi(self) -> Dict[str, Any]:
        kode = self.kode_status()
        wf = self.umur_frame()
        with self._kunci:
            lebar = self._lebar
            tinggi = self._tinggi
            fps = round(self._fps_sumber, 1) if self._fps_sumber > 0 else 0.0
            codec = self._codec
            transport = self._transport
            perangkat = self._perangkat_nama
            pesan = self._pesan_status
        return {
            "jenis": self.jenis,
            "sumber": self.label_sumber,
            "status_kode": kode,
            "status_label": LABEL_STATUS.get(kode, kode),
            "pesan": pesan,
            "terhubung": self.terhubung(),
            "lebar": lebar,
            "tinggi": tinggi,
            "resolusi": f"{lebar}x{tinggi}" if lebar > 0 and tinggi > 0 else "",
            "fps_sumber": fps,
            "codec": codec,
            "transport": transport,
            "perangkat_nama": perangkat,
            "umur_frame": None if wf == float("inf") else round(wf, 2),
        }
