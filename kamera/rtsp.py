"""Adaptor koneksi RTSP/RTSPS (TCP & UDP) dengan FFmpeg subprocess + fallback OpenCV."""
import json
import logging
import os
import shutil
import subprocess
import threading
import time
from typing import Any, Dict, Optional, Tuple

import cv2
import numpy as np

from kamera.dasar import AdaptorKameraDasar, GalatKameraTerstruktur, encode_pratinjau_jpeg
from kamera.keamanan import validasi_url_rtsp
from kamera.model import (
    HasilUjiKamera,
    LABEL_STATUS,
    STATUS_FORMAT_TIDAK_DIDUKUNG,
    STATUS_GAGAL_MENGAMBIL_FRAME,
    STATUS_KONEKSI_TERPUTUS,
    STATUS_MENGHUBUNGKAN,
    STATUS_PERANGKAT_TIDAK_DITEMUKAN,
    STATUS_TERHUBUNG,
    klasifikasi_galat_stream,
    rakit_url_dengan_auth,
    sensor_teks,
)
import keamanan_url

log = logging.getLogger("kamera.rtsp")

_CACHE_TIMEOUT_FLAG: Optional[str] = None
_CACHE_TIMEOUT_CHECKED = False
MAKS_BMP_BYTE = 32 * 1024 * 1024


def _ffmpeg_bin() -> Optional[str]:
    return shutil.which("ffmpeg")


def _ffprobe_bin() -> Optional[str]:
    return shutil.which("ffprobe")


def _rtsp_timeout_flag() -> Optional[str]:
    """Deteksi flag timeout RTSP pada FFmpeg (-timeout untuk FFmpeg >=5, -stimeout untuk FFmpeg 4)."""
    global _CACHE_TIMEOUT_FLAG, _CACHE_TIMEOUT_CHECKED
    if _CACHE_TIMEOUT_CHECKED:
        return _CACHE_TIMEOUT_FLAG
    ffmpeg = _ffmpeg_bin()
    _CACHE_TIMEOUT_CHECKED = True
    if not ffmpeg:
        return None
    try:
        res = subprocess.run(
            [ffmpeg, "-hide_banner", "-h", "demuxer=rtsp"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3.0,
            check=False,
        )
        teks = (res.stdout or "") + "\n" + (res.stderr or "")
        if " -timeout " in teks or "\n  -timeout " in teks:
            _CACHE_TIMEOUT_FLAG = "-timeout"
        elif " -stimeout " in teks or "\n  -stimeout " in teks:
            _CACHE_TIMEOUT_FLAG = "-stimeout"
    except (OSError, subprocess.SubprocessError):
        _CACHE_TIMEOUT_FLAG = None
    return _CACHE_TIMEOUT_FLAG


def _baca_tepat(stream, jumlah: int) -> bytes:
    bagian = bytearray()
    while len(bagian) < jumlah:
        potongan = stream.read(jumlah - len(bagian))
        if not potongan:
            return bytes(bagian)
        bagian.extend(potongan)
    return bytes(bagian)


def baca_frame_bmp(pipe) -> Optional[np.ndarray]:
    """Baca satu frame BMP dari pipe output FFmpeg image2pipe."""
    hdr = _baca_tepat(pipe, 14)
    if len(hdr) < 14 or hdr[:2] != b"BM":
        return None
    total_size = int.from_bytes(hdr[2:6], "little")
    if total_size < 54 or total_size > MAKS_BMP_BYTE:
        return None
    sisa = _baca_tepat(pipe, total_size - 14)
    if len(sisa) < total_size - 14:
        return None
    raw = hdr + sisa
    frame = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    return frame


def _matikan_proses(proc: Optional[subprocess.Popen]) -> None:
    if proc is None:
        return
    try:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=1.5)
    except Exception:  # noqa: BLE001
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass
    for p in (proc.stdout, proc.stderr, proc.stdin):
        if p is not None:
            try:
                p.close()
            except Exception:  # noqa: BLE001
                pass


def probe_stream_ffprobe(
    url_auth: str,
    transport: str = "tcp",
    timeout: float = 6.0,
    user: str = "",
    sandi: str = "",
) -> Dict[str, Any]:
    """Periksa metadata stream (codec, lebar, tinggi, fps) menggunakan ffprobe."""
    ffprobe = _ffprobe_bin()
    if not ffprobe:
        return {}
    cmd = [ffprobe, "-hide_banner", "-v", "error"]
    if url_auth.lower().startswith(("rtsp://", "rtsps://")):
        cmd += ["-rtsp_transport", transport]
        t_flag = _rtsp_timeout_flag()
        if t_flag:
            cmd += [t_flag, str(int(max(2.0, timeout) * 1_000_000))]
    cmd += [
        "-select_streams", "v:0",
        "-show_entries", "stream=codec_name,width,height,r_frame_rate",
        "-of", "json",
        url_auth,
    ]
    try:
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=max(3.0, timeout + 2.0),
            check=False,
        )
    except subprocess.TimeoutExpired as e:
        raise GalatKameraTerstruktur(
            STATUS_KONEKSI_TERPUTUS,
            "Waktu koneksi ke stream RTSP habis. Periksa jaringan dan alamat kamera.",
        ) from e
    except OSError:
        return {}

    if res.returncode != 0:
        err = sensor_teks(res.stderr or "", user=user, sandi=sandi)
        kode, pesan = klasifikasi_galat_stream(err)
        raise GalatKameraTerstruktur(kode, pesan)

    try:
        data = json.loads(res.stdout or "{}")
    except ValueError:
        return {}
    streams = data.get("streams") or []
    if not streams:
        raise GalatKameraTerstruktur(
            STATUS_FORMAT_TIDAK_DIDUKUNG,
            "Stream terbuka tetapi tidak ditemukan aliran video.",
        )
    s0 = streams[0]
    fps = 0.0
    rate = str(s0.get("r_frame_rate") or "")
    if "/" in rate:
        num, den = rate.split("/", 1)
        try:
            n, d = float(num), float(den)
            if d > 0 and 0 < n / d <= 240:
                fps = round(n / d, 1)
        except ValueError:
            pass
    return {
        "codec": str(s0.get("codec_name") or "").upper(),
        "lebar": int(s0.get("width") or 0),
        "tinggi": int(s0.get("height") or 0),
        "fps": fps,
    }


def _perintah_ffmpeg_stream(
    url_auth: str,
    transport: str = "tcp",
    timeout: float = 8.0,
    satu_frame: bool = False,
) -> list:
    ffmpeg = _ffmpeg_bin()
    if not ffmpeg:
        raise RuntimeError("FFmpeg tidak tersedia.")
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin"]
    if url_auth.lower().startswith(("rtsp://", "rtsps://")):
        cmd += ["-rtsp_transport", transport]
        t_flag = _rtsp_timeout_flag()
        if t_flag:
            cmd += [t_flag, str(int(max(2.0, timeout) * 1_000_000))]
    else:
        cmd += ["-rw_timeout", str(int(max(2.0, timeout) * 1_000_000))]
    cmd += [
        "-fflags", "nobuffer",
        "-flags", "low_delay",
        "-i", url_auth,
        "-an", "-sn", "-dn",
    ]
    if satu_frame:
        cmd += ["-frames:v", "1"]
    cmd += ["-f", "image2pipe", "-c:v", "bmp", "pipe:1"]
    return cmd


def _uji_sekali_transport(
    url_bersih: str,
    url_auth: str,
    transport: str,
    timeout: float,
    user: str,
    sandi: str,
) -> HasilUjiKamera:
    meta: Dict[str, Any] = {}
    if _ffprobe_bin():
        meta = probe_stream_ffprobe(url_auth, transport=transport, timeout=timeout, user=user, sandi=sandi)

    if _ffmpeg_bin():
        cmd = _perintah_ffmpeg_stream(url_auth, transport=transport, timeout=timeout, satu_frame=True)
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
        )
        timeout_terpicu = threading.Event()

        def _potong():
            timeout_terpicu.set()
            _matikan_proses(proc)

        timer = threading.Timer(max(3.0, timeout + 2.0), _potong)
        timer.start()
        try:
            frame = baca_frame_bmp(proc.stdout)
            stderr_bytes = proc.stderr.read(8192) if proc.stderr else b""
            proc.wait(timeout=2.0)
        finally:
            timer.cancel()
            _matikan_proses(proc)

        if frame is not None and frame.size > 0:
            h, w = frame.shape[:2]
            jpg = encode_pratinjau_jpeg(frame)
            return HasilUjiKamera(
                ok=True,
                status_kode=STATUS_TERHUBUNG,
                status_label=LABEL_STATUS[STATUS_TERHUBUNG],
                pesan=f"Stream RTSP ({transport.upper()}) terhubung ({w}x{h}).",
                url_tersanitasi=url_bersih,
                jenis="rtsp",
                lebar=w,
                tinggi=h,
                fps_terukur=float(meta.get("fps") or 0.0),
                codec=meta.get("codec") or "RTSP",
                transport=transport.upper(),
                byte_pratinjau=len(jpg) if jpg else 0,
                pratinjau_jpeg=jpg,
            )

        err = sensor_teks(stderr_bytes.decode("utf-8", errors="replace"), user=user, sandi=sandi)
        if timeout_terpicu.is_set() and not err.strip():
            raise GalatKameraTerstruktur(
                STATUS_KONEKSI_TERPUTUS,
                f"Waktu tunggu koneksi RTSP ({transport.upper()}) habis.",
            )
        kode, pesan = klasifikasi_galat_stream(err)
        raise GalatKameraTerstruktur(kode, pesan)

    # Fallback OpenCV jika biner ffmpeg tidak tersedia
    os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = (
        f"rtsp_transport;{transport}|stimeout;{int(timeout * 1_000_000)}"
    )
    cap = cv2.VideoCapture(url_auth, cv2.CAP_FFMPEG)
    try:
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        if not cap.isOpened():
            raise GalatKameraTerstruktur(
                STATUS_PERANGKAT_TIDAK_DITEMUKAN,
                f"Tidak dapat membuka stream RTSP ({transport.upper()}). Periksa alamat, port, dan kredensial.",
            )
        batas = time.monotonic() + timeout
        frame = None
        while time.monotonic() < batas:
            ok, frm = cap.read()
            if ok and frm is not None and frm.size > 0:
                frame = frm
                break
            time.sleep(0.05)
        if frame is None:
            raise GalatKameraTerstruktur(
                STATUS_GAGAL_MENGAMBIL_FRAME,
                "Stream RTSP terbuka tetapi gagal mengambil frame video.",
            )
        h, w = frame.shape[:2]
        fps_klaim = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        jpg = encode_pratinjau_jpeg(frame)
        return HasilUjiKamera(
            ok=True,
            status_kode=STATUS_TERHUBUNG,
            status_label=LABEL_STATUS[STATUS_TERHUBUNG],
            pesan=f"Stream RTSP ({transport.upper()}) terhubung ({w}x{h}).",
            url_tersanitasi=url_bersih,
            jenis="rtsp",
            lebar=w,
            tinggi=h,
            fps_terukur=fps_klaim if 0 < fps_klaim < 240 else 0.0,
            codec=meta.get("codec") or "RTSP",
            transport=transport.upper(),
            byte_pratinjau=len(jpg) if jpg else 0,
            pratinjau_jpeg=jpg,
        )
    finally:
        cap.release()


def uji_rtsp(
    url_dasar: str,
    user: str = "",
    sandi: str = "",
    transport: str = "tcp",
    timeout: float = 8.0,
    kebijakan: Optional[keamanan_url.KebijakanURL] = None,
) -> HasilUjiKamera:
    """Uji koneksi RTSP (TCP/UDP/auto) termasuk validasi keamanan dan pratinjau frame."""
    try:
        alamat = validasi_url_rtsp(url_dasar, kebijakan=kebijakan)
    except keamanan_url.URLTidakAman as e:
        return HasilUjiKamera(
            ok=False,
            status_kode=STATUS_PERANGKAT_TIDAK_DITEMUKAN,
            status_label=LABEL_STATUS[STATUS_PERANGKAT_TIDAK_DITEMUKAN],
            pesan=str(e),
            url_tersanitasi=sensor_teks(url_dasar, user=user, sandi=sandi),
            jenis="rtsp",
        )

    url_bersih = alamat.url_bersih
    url_auth = rakit_url_dengan_auth(url_bersih, user=user, sandi=sandi)
    urutan = ["tcp", "udp"] if transport == "auto" else [transport if transport in ("tcp", "udp") else "tcp"]

    galat_terakhir: Optional[GalatKameraTerstruktur] = None
    for tr in urutan:
        try:
            return _uji_sekali_transport(url_bersih, url_auth, tr, timeout, user, sandi)
        except GalatKameraTerstruktur as g:
            galat_terakhir = g
            if g.status_kode == "autentikasi_gagal":
                break
    kode = galat_terakhir.status_kode if galat_terakhir else STATUS_KONEKSI_TERPUTUS
    pesan = galat_terakhir.pesan if galat_terakhir else "Gagal terhubung ke kamera RTSP."
    return HasilUjiKamera(
        ok=False,
        status_kode=kode,
        status_label=LABEL_STATUS.get(kode, kode),
        pesan=pesan,
        url_tersanitasi=url_bersih,
        jenis="rtsp",
        transport=urutan[-1].upper(),
    )


class AdapterRTSP(AdaptorKameraDasar):
    """Adaptor stream RTSP/RTSPS (TCP & UDP) dengan timeout, FFmpeg subprocess, fallback OpenCV, dan reconnect."""

    def __init__(
        self,
        url_dasar: str,
        user: str = "",
        sandi: str = "",
        transport: str = "tcp",
        *,
        jenis: str = "rtsp",
        perangkat_nama: str = "",
        kebijakan_fn=keamanan_url.kebijakan_saat_ini,
        batas_frame_segar: float = 2.5,
        batas_tanpa_frame: float = 6.0,
        jeda_reconnect: float = 3.0,
        timeout_koneksi: float = 8.0,
    ):
        self.url_dasar = url_dasar
        self._user = user or ""
        self._sandi = sandi or ""
        self.transport_pilihan = transport if transport in ("tcp", "udp", "auto") else "tcp"
        self._kebijakan_fn = kebijakan_fn
        super().__init__(
            jenis,
            sensor_teks(url_dasar, user=self._user, sandi=self._sandi),
            batas_frame_segar=batas_frame_segar,
            batas_tanpa_frame=batas_tanpa_frame,
            jeda_reconnect=jeda_reconnect,
            timeout_koneksi=timeout_koneksi,
        )
        self._perangkat_nama = perangkat_nama
        self._proc: Optional[subprocess.Popen] = None
        self._cap = None

    def _tutup_sumber_aktif(self) -> None:
        with self._kunci:
            proc = self._proc
            cap = self._cap
            self._proc = None
            self._cap = None
        if proc is not None:
            _matikan_proses(proc)
        if cap is not None:
            try:
                cap.release()
            except Exception:  # noqa: BLE001
                pass

    def _jalankan_ffmpeg_satu_sesi(self, url_auth: str, transport: str, codec_hint: str, fps_hint: float) -> Tuple[str, str]:
        cmd = _perintah_ffmpeg_stream(url_auth, transport=transport, timeout=self.timeout_koneksi, satu_frame=False)
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
        )
        with self._kunci:
            self._proc = proc

        stderr_buf = bytearray()

        def _kuras_stderr():
            if not proc.stderr:
                return
            try:
                while True:
                    blok = proc.stderr.read(1024)
                    if not blok:
                        break
                    if len(stderr_buf) < 8192:
                        stderr_buf.extend(blok)
            except Exception:  # noqa: BLE001
                pass

        t_err = threading.Thread(target=_kuras_stderr, daemon=True)
        t_err.start()

        aktivitas_terakhir = [time.monotonic()]
        sudah_frame = [False]
        timeout_watchdog = [False]

        def _watchdog():
            while self._berjalan and not self._henti_event.is_set() and proc.poll() is None:
                batas = self.batas_tanpa_frame if sudah_frame[0] else (self.timeout_koneksi + 2.0)
                if (time.monotonic() - aktivitas_terakhir[0]) > batas:
                    timeout_watchdog[0] = True
                    _matikan_proses(proc)
                    break
                self._henti_event.wait(0.5)

        t_wd = threading.Thread(target=_watchdog, daemon=True)
        t_wd.start()

        try:
            while self._berjalan and not self._henti_event.is_set():
                frame = baca_frame_bmp(proc.stdout)
                if frame is None:
                    break
                aktivitas_terakhir[0] = time.monotonic()
                sudah_frame[0] = True
                self._pasang_frame(
                    frame,
                    codec=codec_hint or "RTSP",
                    transport=transport.upper(),
                    perangkat_nama=self._perangkat_nama,
                    fps_klaim=fps_hint,
                )
        finally:
            _matikan_proses(proc)
            with self._kunci:
                if self._proc is proc:
                    self._proc = None
            t_err.join(timeout=1.0)
            t_wd.join(timeout=1.0)

        teks_err = sensor_teks(stderr_buf.decode("utf-8", errors="replace"), user=self._user, sandi=self._sandi)
        if timeout_watchdog[0] and not teks_err.strip():
            return STATUS_KONEKSI_TERPUTUS, "Aliran video berhenti atau waktu tunggu koneksi habis."
        if teks_err.strip():
            return klasifikasi_galat_stream(teks_err)
        if not sudah_frame[0]:
            return STATUS_GAGAL_MENGAMBIL_FRAME, "Stream tertutup sebelum mengirim frame video."
        return STATUS_KONEKSI_TERPUTUS, "Aliran video terputus dari kamera."

    def _jalankan_opencv_satu_sesi(self, url_auth: str, transport: str, codec_hint: str, fps_hint: float) -> Tuple[str, str]:
        os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = (
            f"rtsp_transport;{transport}|stimeout;{int(self.timeout_koneksi * 1_000_000)}"
        )
        cap = cv2.VideoCapture(url_auth, cv2.CAP_FFMPEG)
        try:
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        except Exception:  # noqa: BLE001
            pass
        if not cap.isOpened():
            cap.release()
            return STATUS_PERANGKAT_TIDAK_DITEMUKAN, f"Tidak dapat membuka stream RTSP ({transport.upper()})."
        with self._kunci:
            self._cap = cap
            self._status_kode = STATUS_TERHUBUNG
            self._pesan_status = f"RTSP ({transport.upper()}) terbuka, menunggu frame..."

        terakhir_ok = time.monotonic()
        sudah_frame = False
        try:
            while self._berjalan and not self._henti_event.is_set():
                ok, frame = cap.read()
                sekarang = time.monotonic()
                if ok and frame is not None and frame.size > 0:
                    sudah_frame = True
                    terakhir_ok = sekarang
                    self._pasang_frame(
                        frame,
                        codec=codec_hint or "RTSP",
                        transport=transport.upper(),
                        perangkat_nama=self._perangkat_nama,
                        fps_klaim=fps_hint,
                    )
                else:
                    batas = self.batas_tanpa_frame if sudah_frame else self.timeout_koneksi
                    if (sekarang - terakhir_ok) > batas:
                        return (
                            STATUS_KONEKSI_TERPUTUS if sudah_frame else STATUS_GAGAL_MENGAMBIL_FRAME,
                            "Tidak menerima frame baru dari stream RTSP.",
                        )
                    time.sleep(0.03)
        finally:
            self._tutup_sumber_aktif()
        return STATUS_KONEKSI_TERPUTUS, "Koneksi dihentikan."

    def _loop(self) -> None:
        urutan = ["tcp", "udp"] if self.transport_pilihan == "auto" else [self.transport_pilihan]
        idx_tr = 0
        while self._berjalan and not self._henti_event.is_set():
            transport = urutan[idx_tr % len(urutan)]
            self._set_status(STATUS_MENGHUBUNGKAN, f"Menghubungkan RTSP ({transport.upper()})...")
            try:
                alamat = validasi_url_rtsp(self.url_dasar, kebijakan=self._kebijakan_fn())
            except keamanan_url.URLTidakAman as e:
                self._kosongkan_frame()
                self._set_status(STATUS_PERANGKAT_TIDAK_DITEMUKAN, str(e))
                if not self._tidur(15.0):
                    break
                continue

            url_auth = rakit_url_dengan_auth(alamat.url_bersih, user=self._user, sandi=self._sandi)
            codec_hint = ""
            fps_hint = 0.0
            try:
                meta = probe_stream_ffprobe(
                    url_auth,
                    transport=transport,
                    timeout=self.timeout_koneksi,
                    user=self._user,
                    sandi=self._sandi,
                )
                codec_hint = meta.get("codec", "")
                fps_hint = float(meta.get("fps") or 0.0)
            except GalatKameraTerstruktur as g:
                self._kosongkan_frame()
                self._set_status(g.status_kode, g.pesan)
                if len(urutan) > 1 and g.status_kode != "autentikasi_gagal":
                    idx_tr += 1
                if not self._tidur(10.0 if g.status_kode == "autentikasi_gagal" else self.jeda_reconnect):
                    break
                continue

            if _ffmpeg_bin():
                kode, pesan = self._jalankan_ffmpeg_satu_sesi(url_auth, transport, codec_hint, fps_hint)
            else:
                kode, pesan = self._jalankan_opencv_satu_sesi(url_auth, transport, codec_hint, fps_hint)

            if not self._berjalan or self._henti_event.is_set():
                break
            self._kosongkan_frame()
            self._set_status(kode, pesan)
            log.warning("Stream RTSP (%s) terputus [%s]: %s", alamat.url_bersih, kode, pesan)
            if len(urutan) > 1 and kode != "autentikasi_gagal":
                idx_tr += 1
            jeda = 10.0 if kode == "autentikasi_gagal" else self.jeda_reconnect
            if not self._tidur(jeda):
                break
