"""Deteksi perangkat dan adaptor koneksi USB Webcam (internal laptop & eksternal)."""
import logging
import os
import re
import shutil
import subprocess
import time
from typing import Any, Dict, List, Optional, Set

import cv2

from kamera.dasar import AdaptorKameraDasar, encode_pratinjau_jpeg
from kamera.keamanan import usb_diizinkan
from kamera.model import (
    HasilUjiKamera,
    LABEL_STATUS,
    STATUS_GAGAL_MENGAMBIL_FRAME,
    STATUS_MENGAMBIL_VIDEO,
    STATUS_MENGHUBUNGKAN,
    STATUS_PERANGKAT_TIDAK_DITEMUKAN,
    STATUS_TERHUBUNG,
)

log = logging.getLogger("kamera.usb")


def _buka_capture_usb(indeks: int):
    """Buka OpenCV VideoCapture dengan backend optimal per OS."""
    cap = None
    if os.name == "nt":
        cap = cv2.VideoCapture(indeks, cv2.CAP_DSHOW)
        if not cap.isOpened():
            cap.release()
            cap = None
    elif hasattr(cv2, "CAP_V4L2"):
        cap = cv2.VideoCapture(indeks, cv2.CAP_V4L2)
        if not cap.isOpened():
            cap.release()
            cap = None
    if cap is None:
        cap = cv2.VideoCapture(indeks)
    try:
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    except Exception:  # noqa: BLE001
        pass
    return cap


def _nama_usb_windows_dshow() -> List[str]:
    """Ambil daftar nama perangkat video DirectShow lewat FFmpeg tanpa mengunci kamera."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return []
    try:
        res = subprocess.run(
            [ffmpeg, "-hide_banner", "-list_devices", "true", "-f", "dshow", "-i", "dummy"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3.0,
            check=False,
        )
        teks = (res.stderr or "") + "\n" + (res.stdout or "")
    except (OSError, subprocess.SubprocessError):
        return []
    nama_list: List[str] = []
    for baris in teks.splitlines():
        m = re.search(r'"([^"]+)"\s+\(video\)', baris, re.IGNORECASE)
        if m:
            nama_list.append(m.group(1).strip())
    return nama_list


def _nama_usb_linux() -> Dict[int, str]:
    hasil: Dict[int, str] = {}
    root = "/sys/class/video4linux"
    if not os.path.isdir(root):
        return hasil
    for nama_dir in sorted(os.listdir(root)):
        m = re.fullmatch(r"video(\d+)", nama_dir)
        if not m:
            continue
        idx = int(m.group(1))
        name_file = os.path.join(root, nama_dir, "name")
        try:
            with open(name_file, "r", encoding="utf-8", errors="replace") as f:
                hasil[idx] = f.read().strip()
        except OSError:
            hasil[idx] = f"Kamera Video {idx}"
    return hasil


def daftar_usb_terdeteksi(
    maks_indeks: int = 5,
    indeks_aktif: Optional[Dict[int, Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """Daftarkan webcam internal dan USB yang terdeteksi secara aman tanpa mengganggu kamera aktif."""
    if not usb_diizinkan():
        return []
    aktif_map = indeks_aktif or {}
    perangkat: List[Dict[str, Any]] = []

    if os.name == "nt":
        nama_dshow = _nama_usb_windows_dshow()
        kandidat: Set[int] = set(aktif_map.keys()) | set(range(max(len(nama_dshow), maks_indeks)))
        for idx in sorted(kandidat):
            if idx in aktif_map:
                info = aktif_map[idx]
                perangkat.append({
                    "index": idx,
                    "nama": info.get("perangkat_nama") or (nama_dshow[idx] if idx < len(nama_dshow) else f"Webcam #{idx}"),
                    "tersedia": True,
                    "sedang_dipakai": True,
                    "resolusi": info.get("resolusi", ""),
                })
                continue
            nama_hint = nama_dshow[idx] if idx < len(nama_dshow) else ""
            cap = _buka_capture_usb(idx)
            try:
                if cap is not None and cap.isOpened():
                    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
                    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
                    perangkat.append({
                        "index": idx,
                        "nama": nama_hint or f"Webcam #{idx}",
                        "tersedia": True,
                        "sedang_dipakai": False,
                        "resolusi": f"{w}x{h}" if w > 0 and h > 0 else "",
                    })
                elif nama_hint:
                    perangkat.append({
                        "index": idx,
                        "nama": nama_hint,
                        "tersedia": False,
                        "sedang_dipakai": False,
                        "resolusi": "",
                    })
            finally:
                if cap is not None:
                    cap.release()
    else:
        nama_linux = _nama_usb_linux()
        kandidat = set(aktif_map.keys()) | set(nama_linux.keys()) | set(range(maks_indeks))
        for idx in sorted(kandidat):
            if idx in aktif_map:
                info = aktif_map[idx]
                perangkat.append({
                    "index": idx,
                    "nama": info.get("perangkat_nama") or nama_linux.get(idx) or f"Webcam #{idx}",
                    "tersedia": True,
                    "sedang_dipakai": True,
                    "resolusi": info.get("resolusi", ""),
                })
                continue
            if nama_linux and idx not in nama_linux:
                continue
            cap = _buka_capture_usb(idx)
            try:
                if cap is not None and cap.isOpened():
                    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
                    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
                    perangkat.append({
                        "index": idx,
                        "nama": nama_linux.get(idx) or f"Webcam #{idx}",
                        "tersedia": True,
                        "sedang_dipakai": False,
                        "resolusi": f"{w}x{h}" if w > 0 and h > 0 else "",
                    })
            finally:
                if cap is not None:
                    cap.release()
    return perangkat


def uji_usb(
    usb_index: int,
    usb_nama: str = "",
    timeout: float = 6.0,
    adaptor_aktif: Optional["AdapterUSB"] = None,
) -> HasilUjiKamera:
    """Uji koneksi USB Webcam dan ambil satu frame pratinjau JPEG."""
    if not usb_diizinkan():
        return HasilUjiKamera(
            ok=False,
            status_kode=STATUS_PERANGKAT_TIDAK_DITEMUKAN,
            status_label=LABEL_STATUS[STATUS_PERANGKAT_TIDAK_DITEMUKAN],
            pesan="Akses webcam lokal dinonaktifkan oleh kebijakan server.",
            jenis="usb",
        )

    if adaptor_aktif is not None and adaptor_aktif.usb_index == int(usb_index) and adaptor_aktif.terhubung():
        frame, _ = adaptor_aktif.ambil_frame()
        if frame is not None and frame.size > 0:
            h, w = frame.shape[:2]
            jpg = encode_pratinjau_jpeg(frame)
            info = adaptor_aktif.info_koneksi()
            return HasilUjiKamera(
                ok=True,
                status_kode=STATUS_MENGAMBIL_VIDEO,
                status_label=LABEL_STATUS[STATUS_MENGAMBIL_VIDEO],
                pesan=f"Webcam #{usb_index} aktif dan mengirim video ({w}x{h}).",
                url_tersanitasi=f"usb://{usb_index}",
                jenis="usb",
                perangkat={"index": usb_index, "nama": info.get("perangkat_nama") or usb_nama or f"Webcam #{usb_index}"},
                lebar=w,
                tinggi=h,
                fps_terukur=float(info.get("fps_sumber") or 0.0),
                codec=info.get("codec") or "USB/RAW",
                transport="USB",
                byte_pratinjau=len(jpg) if jpg else 0,
                pratinjau_jpeg=jpg,
            )

    cap = _buka_capture_usb(int(usb_index))
    try:
        if cap is None or not cap.isOpened():
            return HasilUjiKamera(
                ok=False,
                status_kode=STATUS_PERANGKAT_TIDAK_DITEMUKAN,
                status_label=LABEL_STATUS[STATUS_PERANGKAT_TIDAK_DITEMUKAN],
                pesan=f"Webcam #{usb_index} tidak ditemukan atau sedang dipakai aplikasi lain.",
                url_tersanitasi=f"usb://{usb_index}",
                jenis="usb",
            )
        batas = time.monotonic() + max(2.0, float(timeout))
        frame = None
        while time.monotonic() < batas:
            ok, frm = cap.read()
            if ok and frm is not None and frm.size > 0:
                frame = frm
                break
            time.sleep(0.05)
        if frame is None:
            return HasilUjiKamera(
                ok=False,
                status_kode=STATUS_GAGAL_MENGAMBIL_FRAME,
                status_label=LABEL_STATUS[STATUS_GAGAL_MENGAMBIL_FRAME],
                pesan=f"Webcam #{usb_index} terbuka, tetapi gagal mengambil gambar dalam batas waktu.",
                url_tersanitasi=f"usb://{usb_index}",
                jenis="usb",
            )
        h, w = frame.shape[:2]
        fps_klaim = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        jpg = encode_pratinjau_jpeg(frame)
        nama_terbaca = usb_nama or f"Webcam #{usb_index}"
        if not usb_nama and os.name == "nt":
            dshow = _nama_usb_windows_dshow()
            if 0 <= int(usb_index) < len(dshow):
                nama_terbaca = dshow[int(usb_index)]
        return HasilUjiKamera(
            ok=True,
            status_kode=STATUS_TERHUBUNG,
            status_label=LABEL_STATUS[STATUS_TERHUBUNG],
            pesan=f"Webcam terhubung: {nama_terbaca} ({w}x{h}).",
            url_tersanitasi=f"usb://{usb_index}",
            jenis="usb",
            perangkat={"index": int(usb_index), "nama": nama_terbaca},
            lebar=w,
            tinggi=h,
            fps_terukur=fps_klaim if 0 < fps_klaim < 240 else 0.0,
            codec="USB/RAW",
            transport="USB",
            byte_pratinjau=len(jpg) if jpg else 0,
            pratinjau_jpeg=jpg,
        )
    finally:
        if cap is not None:
            cap.release()


class AdapterUSB(AdaptorKameraDasar):
    """Adaptor webcam USB/internal dengan deteksi perangkat terputus dan reconnect otomatis."""

    def __init__(
        self,
        usb_index: int = 0,
        usb_nama: str = "",
        *,
        batas_frame_segar: float = 2.5,
        batas_tanpa_frame: float = 5.0,
        jeda_reconnect: float = 3.0,
        timeout_koneksi: float = 8.0,
    ):
        self.usb_index = max(0, int(usb_index))
        self.usb_nama = (usb_nama or "").strip()
        super().__init__(
            "usb",
            f"usb://{self.usb_index}",
            batas_frame_segar=batas_frame_segar,
            batas_tanpa_frame=batas_tanpa_frame,
            jeda_reconnect=jeda_reconnect,
            timeout_koneksi=timeout_koneksi,
        )
        self._perangkat_nama = self.usb_nama or f"Webcam #{self.usb_index}"
        self._transport = "USB"
        self._cap = None

    def _tutup_sumber_aktif(self) -> None:
        with self._kunci:
            cap = self._cap
            self._cap = None
        if cap is not None:
            try:
                cap.release()
            except Exception:  # noqa: BLE001
                pass

    def _resolusi_indeks(self) -> int:
        if not self.usb_nama:
            return self.usb_index
        if os.name == "nt":
            dshow = _nama_usb_windows_dshow()
            if 0 <= self.usb_index < len(dshow) and dshow[self.usb_index] == self.usb_nama:
                return self.usb_index
            cocok = [i for i, n in enumerate(dshow) if n == self.usb_nama]
            if len(cocok) == 1:
                return cocok[0]
        return self.usb_index

    def _loop(self) -> None:
        if not usb_diizinkan():
            self._set_status(
                STATUS_PERANGKAT_TIDAK_DITEMUKAN,
                "Akses webcam lokal dinonaktifkan oleh kebijakan server.",
            )
            return

        terakhir_ok = time.monotonic()
        gagal_beruntun = 0
        while self._berjalan and not self._henti_event.is_set():
            with self._kunci:
                cap = self._cap
            if cap is None:
                self._set_status(STATUS_MENGHUBUNGKAN, f"Membuka {self._perangkat_nama}...")
                idx = self._resolusi_indeks()
                cap_baru = _buka_capture_usb(idx)
                if cap_baru is None or not cap_baru.isOpened():
                    if cap_baru is not None:
                        cap_baru.release()
                    self._kosongkan_frame()
                    self._set_status(
                        STATUS_PERANGKAT_TIDAK_DITEMUKAN,
                        f"Webcam #{idx} tidak ditemukan atau sedang digunakan aplikasi lain.",
                    )
                    if not self._tidur(self.jeda_reconnect):
                        break
                    continue
                with self._kunci:
                    self._cap = cap_baru
                    self._status_kode = STATUS_TERHUBUNG
                    self._pesan_status = f"Webcam #{idx} terbuka, menunggu gambar..."
                cap = cap_baru
                terakhir_ok = time.monotonic()
                gagal_beruntun = 0

            try:
                ok, frame = cap.read()
            except Exception as e:  # noqa: BLE001
                log.warning("Galat membaca frame webcam #%s: %s", self.usb_index, e)
                ok, frame = False, None

            sekarang = time.monotonic()
            if ok and frame is not None and frame.size > 0:
                gagal_beruntun = 0
                fps_klaim = 0.0
                try:
                    fps_klaim = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
                except Exception:  # noqa: BLE001
                    pass
                self._pasang_frame(
                    frame,
                    codec="USB/RAW",
                    transport="USB",
                    perangkat_nama=self._perangkat_nama,
                    fps_klaim=fps_klaim,
                )
                terakhir_ok = sekarang
            else:
                gagal_beruntun += 1
                if gagal_beruntun >= 15 or (sekarang - terakhir_ok) > self.batas_tanpa_frame:
                    log.warning("Webcam #%s terputus atau berhenti mengirim frame.", self.usb_index)
                    self._tutup_sumber_aktif()
                    self._kosongkan_frame()
                    self._set_status(
                        STATUS_PERANGKAT_TIDAK_DITEMUKAN,
                        f"Webcam #{self.usb_index} terputus atau dicabut. Mencoba menyambung ulang...",
                    )
                    if not self._tidur(self.jeda_reconnect):
                        break
                else:
                    time.sleep(0.03)

        self._tutup_sumber_aktif()
