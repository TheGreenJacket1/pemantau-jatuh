"""engine.py: mesin deteksi tanpa jendela (headless) untuk mode web.

Memakai ulang logika inti main.py, lalu menambahkan siaran JPEG, pencatatan kejadian ke database,
jejak fitur per orang, kalibrasi, skor verifier opsional, dan tombol inline Telegram.
"""
import config  # harus paling awal

import logging
import os
import shutil
import threading
import time
from collections import deque
from datetime import datetime
from typing import Any, Deque, Dict, List, Optional

import cv2

import fitur
import pengaturan
from kalibrasi import Kalibrasi
from main import (  # noqa: E402
    STATUS_AMAN, STATUS_JATUH, STATUS_VALIDASI, TEKS_STATUS,
    AplikasiDeteksi, HasilPose, OrangTerpantau, analisis_pose, buat_placeholder, gambar_hud, mp,
)
from verifier import Verifier

log = logging.getLogger("mesin")

UMUR_JEJAK_HILANG = 120.0
UMUR_DATA_MAKS = 5.0          # data status lebih tua dari ini dianggap tidak memantau
TINGKAT = {STATUS_AMAN: 0, STATUS_VALIDASI: 1, STATUS_JATUH: 2}


class MesinDeteksi(AplikasiDeteksi):
    def __init__(self, db, config_override=None, video_source=None, notifier=None):
        self.config_override = config_override
        if self.config_override is None:
            # Mode lama tetap memakai config global agar perubahan dari dashboard lama langsung berlaku.
            super().__init__(video_source=video_source, notifier=notifier)
            self.kalibrasi = Kalibrasi()
            self.verifier = Verifier.muat(config.FILE_VERIFIER)
            self.tampilkan_skeleton = config.TAMPILKAN_SKELETON
            self.lokasi = config.NAMA_LOKASI
        else:
            token_config = config.gunakan_override(self.config_override)
            try:
                super().__init__(video_source=video_source, notifier=notifier)
                self.kalibrasi = Kalibrasi()
                self.verifier = Verifier.muat(config.FILE_VERIFIER)
                self.tampilkan_skeleton = config.TAMPILKAN_SKELETON
            finally:
                config.pulihkan_override(token_config)
            self.lokasi = self.config_override.get("NAMA_LOKASI", "Pemantauan pribadi")
        self.db = db
        self.berhenti = threading.Event()
        self.pesan_sistem = ""

        self._thread: Optional[threading.Thread] = None
        self._kondisi = threading.Condition()
        self._jpeg: Optional[bytes] = None
        self._jpeg_id = 0
        self._publikasi_terakhir = 0.0

        self._kunci_status = threading.Lock()
        self._snapshot: Dict[str, Any] = self._snapshot_kosong()

        self._jejak: Dict[int, Deque] = {}
        self._status_lalu: Dict[int, str] = {}
        self._minta_reset = False
        self._minta_simulasi = False
        self._minta_terlewat = False
        self._frame_terakhir = None

    # ---- siklus hidup -------------------------------------------------
    def _siapkan_model_pose(self) -> bytes:
        varian = {0: "lite", 1: "full", 2: "heavy"}.get(config.MODEL_COMPLEXITY, "full")
        nama = f"pose_landmarker_{varian}.task"
        tujuan = config.FOLDER_MODEL / nama
        asal = config.BASE_DIR / nama
        os.makedirs(config.FOLDER_MODEL, exist_ok=True)
        if not tujuan.is_file() and asal.is_file() and asal.stat().st_size > 1_000_000:
            shutil.copyfile(asal, tujuan)
            log.info("Model disalin dari %s", asal)
        return super()._siapkan_model_pose()

    def mulai(self) -> None:
        folder_capture = (self.config_override.get("FOLDER_CAPTURE", config.FOLDER_CAPTURE)
                          if self.config_override is not None else config.FOLDER_CAPTURE)
        os.makedirs(folder_capture, exist_ok=True)
        self._thread = threading.Thread(target=self._jalankan, name=f"mesin-deteksi-{self.lokasi}", daemon=True)
        self._thread.start()

    def hidup(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def hentikan(self) -> None:
        self.berhenti.set()
        with self._kondisi:
            self._kondisi.notify_all()
        if self._thread is not None:
            self._thread.join(timeout=5.0)
        self.video.hentikan()
        if self.pose is not None:
            try:
                self.pose.close()
            except Exception:  # noqa: BLE001
                pass
        self.notifier.tutup(8.0)

    def _jalankan(self) -> None:
        if self.config_override is None:
            self._jalankan_inti()
            return
        token_config = config.gunakan_override(self.config_override)
        try:
            self._jalankan_inti()
        finally:
            config.pulihkan_override(token_config)

    def _jalankan_inti(self) -> None:
        from main import mp_tasks, mp_vision
        try:
            if self.notifier.aktif:
                self.notifier.periksa_koneksi()
            else:
                log.warning("Token/Chat ID Telegram belum diisi: MODE SIMULASI (notifikasi hanya ditulis ke log).")
            model_bytes = self._siapkan_model_pose()
            self.video.mulai()
            opsi = mp_vision.PoseLandmarkerOptions(
                base_options=mp_tasks.BaseOptions(model_asset_buffer=model_bytes),
                running_mode=mp_vision.RunningMode.VIDEO,
                num_poses=config.MAKS_ORANG,
                min_pose_detection_confidence=config.MIN_DETECTION_CONF,
                min_pose_presence_confidence=config.MIN_DETECTION_CONF,
                min_tracking_confidence=config.MIN_TRACKING_CONF,
            )
            self.pose = mp_vision.PoseLandmarker.create_from_options(opsi)
        except Exception as galat:  # noqa: BLE001
            self.pesan_sistem = f"Mesin gagal start: {galat}"
            log.exception("Mesin deteksi gagal start")
            self._publikasi(buat_placeholder("MESIN GAGAL START", str(galat)[:60], tampil_keluar=False))
            return
        log.info("Mesin deteksi siap (maks %d orang).", config.MAKS_ORANG)
        try:
            self._loop()
        except Exception as galat:  # noqa: BLE001
            self.pesan_sistem = f"Mesin berhenti: {galat}"
            log.exception("Loop mesin berhenti karena galat")

    def _loop(self) -> None:
        id_terakhir = -1
        while not self.berhenti.is_set():
            frame, id_frame = self.video.ambil_frame()
            if self.video.selesai:
                self.pesan_sistem = "File video selesai diputar."
                log.info(self.pesan_sistem)
                break
            keluaran = None
            if frame is not None and id_frame != id_terakhir:
                id_terakhir = id_frame
                try:
                    keluaran = self._proses_frame(frame)
                except Exception:  # noqa: BLE001
                    log.exception("Galat saat memproses frame (dilewati)")
                    time.sleep(0.1)
            elif frame is None or self.video.umur_frame() > 1.0:
                keluaran = buat_placeholder("MENUNGGU GAMBAR DARI KAMERA...", self.video.status_koneksi(),
                                            tampil_keluar=False)
                self._perbarui_snapshot_tanpa_frame()
                time.sleep(0.1)
            if keluaran is not None:
                self._publikasi(keluaran)
            else:
                time.sleep(0.005)

    # ---- siaran video -------------------------------------------------
    def _publikasi(self, gambar) -> None:
        sekarang = time.monotonic()
        if sekarang - self._publikasi_terakhir < 1.0 / max(1, config.FPS_STREAM_MAKS):
            return
        self._publikasi_terakhir = sekarang
        ok, buf = cv2.imencode(".jpg", gambar, [cv2.IMWRITE_JPEG_QUALITY, int(config.KUALITAS_STREAM)])
        if not ok:
            return
        with self._kondisi:
            self._jpeg = buf.tobytes()
            self._jpeg_id += 1
            self._kondisi.notify_all()

    def tunggu_jpeg(self, id_terakhir: int, timeout: float = 2.0):
        """Blok sampai ada frame JPEG baru. Return (bytes|None, id)."""
        with self._kondisi:
            if self._jpeg_id == id_terakhir and not self.berhenti.is_set():
                self._kondisi.wait(timeout)
            return self._jpeg, self._jpeg_id

    def jpeg_terbaru(self) -> Optional[bytes]:
        with self._kondisi:
            return self._jpeg

    # ---- perintah dari web / Telegram (hanya mengangkat bendera) ------
    def minta_reset(self) -> None:
        self._minta_reset = True

    def minta_simulasi(self) -> None:
        self._minta_simulasi = True

    def minta_terlewat(self) -> None:
        self._minta_terlewat = True

    def atur_skeleton(self, nilai: bool) -> None:
        self.tampilkan_skeleton = bool(nilai)

    def mulai_kalibrasi(self, durasi: float) -> None:
        self.kalibrasi.mulai(durasi, time.monotonic())
        self._minta_reset = True
        log.info("Kalibrasi dimulai (%.0f detik).", self.kalibrasi.durasi)

    def terapkan_kalibrasi(self) -> Dict[str, Any]:
        hasil = self.kalibrasi.hasil
        if not hasil or not hasil.get("ok"):
            raise ValueError("Tidak ada hasil kalibrasi yang valid.")
        if self.config_override is None:
            return pengaturan.terapkan(hasil["usulan"])
        token_config = config.gunakan_override(self.config_override)
        try:
            return pengaturan.terapkan(hasil["usulan"])
        finally:
            config.pulihkan_override(token_config)

    # ---- status untuk API ---------------------------------------------
    @staticmethod
    def _snapshot_kosong() -> Dict[str, Any]:
        return {"status": STATUS_AMAN, "tingkat": 0, "teks": TEKS_STATUS[STATUS_AMAN], "orang": [], "fps": 0.0,
                "kamera": "-", "kamera_ok": False, "diperbarui": 0.0}

    def _perbarui_snapshot_tanpa_frame(self) -> None:
        with self._kunci_status:
            self._snapshot.update({"kamera": self.video.status_koneksi(), "kamera_ok": self.video.terhubung(),
                                   "fps": 0.0, "diperbarui": time.time()})

    def status(self) -> Dict[str, Any]:
        with self._kunci_status:
            snap = dict(self._snapshot)
        snap["telegram"] = self.notifier.aktif
        snap["lokasi"] = self.lokasi
        snap["pesan_sistem"] = self.pesan_sistem
        snap["verifier"] = self.verifier is not None
        snap["skeleton"] = self.tampilkan_skeleton
        t = time.monotonic()
        snap["kalibrasi"] = self.kalibrasi.status_ringkas(t)
        umur = time.time() - snap.get("diperbarui", 0.0)
        snap["umur_data"] = round(umur, 1)
        # "memantau" = sistem benar-benar sedang bisa mendeteksi jatuh. Jangan tampilkan AMAN jika tidak.
        snap["memantau"] = bool(self.hidup() and snap["kamera_ok"] and umur < UMUR_DATA_MAKS
                                and not self.kalibrasi.aktif)
        return snap

    def _perbarui_snapshot(self, t: float) -> None:
        status_global, _ = self.pelacak.status_tertinggi()
        orang = []
        for id_orang, item in sorted(self.pelacak.orang.items()):
            h, d = item.hasil_terakhir, item.detektor
            terlihat = bool(getattr(item, "terlihat_sekarang", True) and h is not None)
            orang.append({
                "id": id_orang, "status": d.status, "tingkat": TINGKAT.get(d.status, 0), "terlihat": terlihat,
                "postur": None if not terlihat else ("TERBARING" if h.horizontal else "TEGAK"),
                "sudut": None if not terlihat else round(h.sudut_torso, 1),
                "rasio": None if not terlihat else round(h.rasio_aspek, 2),
                "turun": round(d.penurunan_terakhir, 2), "gerak": round(d.kecepatan_gerak, 2),
                "sisa_timer": round(d.sisa_timer, 1), "pesan": d.pesan,
            })
        with self._kunci_status:
            self._snapshot = {
                "status": status_global, "tingkat": TINGKAT.get(status_global, 0),
                "teks": TEKS_STATUS[status_global], "orang": orang,
                "fps": round(self.fps, 1), "kamera": self.video.status_koneksi(),
                "kamera_ok": self.video.terhubung(), "diperbarui": time.time(),
            }

    # ---- pemrosesan frame ---------------------------------------------
    def _proses_frame(self, frame):
        t = time.monotonic()
        if self._waktu_proses_lalu is not None:
            selang = t - self._waktu_proses_lalu
            if selang > 0:
                self.fps = 0.9 * self.fps + 0.1 * (1.0 / selang) if self.fps > 0 else 1.0 / selang
        self._waktu_proses_lalu = t

        tinggi0, lebar0 = frame.shape[:2]
        if lebar0 != config.LEBAR_FRAME:
            skala = config.LEBAR_FRAME / float(lebar0)
            frame = cv2.resize(frame, (config.LEBAR_FRAME, max(1, int(tinggi0 * skala))),
                               interpolation=cv2.INTER_AREA)
        tinggi, lebar = frame.shape[:2]

        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
        self._timestamp_ms_terakhir = max(self._timestamp_ms_terakhir + 1, int(t * 1000))
        keluaran = self.pose.detect_for_video(mp_image, self._timestamp_ms_terakhir)

        daftar_hasil: List[HasilPose] = []
        world_list = getattr(keluaran, "pose_world_landmarks", None) or []
        for idx_pose, lms in enumerate(keluaran.pose_landmarks):
            wlms = world_list[idx_pose] if idx_pose < len(world_list) else None
            hasil = analisis_pose(lms, lebar, tinggi, world_landmark=wlms)
            if hasil is not None:
                daftar_hasil.append(hasil)

        if self._minta_reset:
            self._minta_reset = False
            self.pelacak.reset_semua()
            self._status_lalu.clear()
            log.info("Semua status orang direset ke AMAN.")

        daftar_jatuh_baru = self.pelacak.perbarui(daftar_hasil, t)
        self._catat_jejak(t)

        kalibrasi_berjalan = self.kalibrasi.aktif
        if kalibrasi_berjalan:
            self._kumpul_kalibrasi(t)
            daftar_jatuh_baru = []

        daftar_kejadian = [(item, "jatuh") for item in daftar_jatuh_baru]
        if self._minta_simulasi:
            self._minta_simulasi = False
            if self.pelacak.orang:
                target = next(iter(self.pelacak.orang.values()))
            else:
                target = OrangTerpantau(id_orang=0, terlihat_sekarang=False, waktu_terlihat=t)
                self.pelacak.orang[0] = target
            target.detektor.paksa_jatuh()
            daftar_kejadian = [(i, j) for (i, j) in daftar_kejadian if i is not target]
            daftar_kejadian.append((target, "simulasi"))

        if not kalibrasi_berjalan:
            self._catat_pembatalan(t)
        else:
            for id_orang, item in self.pelacak.orang.items():
                self._status_lalu[id_orang] = item.detektor.status

        gambar_hud(frame, self.pelacak, fps=self.fps, status_kamera=self.video.status_koneksi(),
                   kamera_ok=self.video.terhubung(), telegram_aktif=self.notifier.aktif, t=t,
                   tampilkan_skeleton=self.tampilkan_skeleton, petunjuk="")
        if kalibrasi_berjalan:
            self._gambar_banner_kalibrasi(frame, t)

        self._frame_terakhir = frame
        self._perbarui_snapshot(t)

        if self._minta_terlewat:
            self._minta_terlewat = False
            self._catat_terlewat(frame)
        for item, jenis in daftar_kejadian:
            self._tangani_jatuh(frame, item, t, jenis)

        if self.kalibrasi.hasil is not None and not self.kalibrasi.aktif and kalibrasi_berjalan:
            self.pelacak.reset_semua()
            self._status_lalu.clear()
        return frame

    # ---- jejak, pembatalan, kalibrasi ---------------------------------
    def _catat_jejak(self, t: float) -> None:
        for id_orang, item in self.pelacak.orang.items():
            h = item.hasil_terakhir
            if not getattr(item, "terlihat_sekarang", True) or h is None:
                continue
            d = item.detektor
            dq = self._jejak.setdefault(id_orang, deque())
            dq.append((t, h.sudut_torso, h.rasio_aspek, d.penurunan_terakhir, d.kecepatan_gerak,
                       1 if h.horizontal else 0))
            while dq and t - dq[0][0] > config.DURASI_JEJAK:
                dq.popleft()
        for id_orang in list(self._jejak.keys()):
            dq = self._jejak[id_orang]
            if not dq or t - dq[-1][0] > UMUR_JEJAK_HILANG:
                del self._jejak[id_orang]

    def _catat_pembatalan(self, t: float) -> None:
        for id_orang, item in list(self.pelacak.orang.items()):
            status_baru = item.detektor.status
            lalu = self._status_lalu.get(id_orang, STATUS_AMAN)
            if lalu == STATUS_VALIDASI and status_baru == STATUS_AMAN:
                rows = list(self._jejak.get(id_orang, []))
                try:
                    self.db.tambah(jenis="dibatalkan", id_orang=id_orang, lokasi=config.NAMA_LOKASI, foto=None,
                                   pesan=item.detektor.pesan, metrik=fitur.hitung_metrik(rows),
                                   jejak=fitur.jejak_relatif(rows), skor=None, parameter=pengaturan.nilai_sekarang())
                except Exception:  # noqa: BLE001
                    log.exception("Gagal mencatat kejadian dibatalkan")
            self._status_lalu[id_orang] = status_baru
        for id_orang in list(self._status_lalu.keys()):
            if id_orang not in self.pelacak.orang:
                del self._status_lalu[id_orang]

    def _kumpul_kalibrasi(self, t: float) -> None:
        kandidat = [
            o for o in self.pelacak.orang.values()
            if getattr(o, "terlihat_sekarang", True) and o.hasil_terakhir is not None
        ]
        if not kandidat:
            if t - self.kalibrasi.mulai_t >= self.kalibrasi.durasi:
                self.kalibrasi.selesaikan_paksa()
            return
        utama = max(kandidat, key=lambda o: o.hasil_terakhir.tinggi)
        h, d = utama.hasil_terakhir, utama.detektor
        if self.kalibrasi.tambah(t, h.sudut_torso, h.rasio_aspek, d.penurunan_terakhir, d.kecepatan_gerak,
                                 h.horizontal):
            log.info("Kalibrasi selesai: %d sampel.", self.kalibrasi.jumlah())

    def _gambar_banner_kalibrasi(self, frame, t: float) -> None:
        h, w = frame.shape[:2]
        teks = f"KALIBRASI: bergerak normal ({self.kalibrasi.sisa(t):.0f} dtk). Jangan berbaring."
        cv2.rectangle(frame, (0, h - 52), (w, h - 30), (160, 80, 0), -1)
        cv2.putText(frame, teks, (8, h - 36), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1, cv2.LINE_AA)

    # ---- kejadian -----------------------------------------------------
    def _jejak_terbaik(self, id_orang: Optional[int] = None) -> List:
        if id_orang is not None and id_orang in self._jejak:
            return list(self._jejak[id_orang])
        if not self._jejak:
            return []
        return list(max(self._jejak.values(), key=lambda dq: dq[-1][0] if dq else 0.0))

    def _catat_terlewat(self, frame) -> None:
        rows = self._jejak_terbaik()
        path = self._simpan_foto(frame, datetime.now())
        try:
            id_ev = self.db.tambah(
                jenis="terlewat", id_orang=None, lokasi=config.NAMA_LOKASI, foto=path,
                pesan="Dicatat manual: jatuh nyata yang tidak terdeteksi sistem",
                metrik=fitur.hitung_metrik(rows), jejak=fitur.jejak_relatif(rows), skor=None,
                parameter=pengaturan.nilai_sekarang(), label="benar")
            log.warning("Kejadian terlewat dicatat (#%d, %d baris jejak).", id_ev, len(rows))
        except Exception:  # noqa: BLE001
            log.exception("Gagal mencatat kejadian terlewat")

    def _tangani_jatuh(self, frame, item: OrangTerpantau, t: float, jenis: str = "jatuh") -> None:
        sekarang = datetime.now()
        path_foto = self._simpan_foto(frame, sekarang)
        rows = self._jejak_terbaik(item.id_orang)
        metrik = fitur.hitung_metrik(rows)
        skor = self.verifier.skor(metrik) if (self.verifier and jenis == "jatuh") else None
        try:
            id_ev = self.db.tambah(
                jenis=jenis, id_orang=item.id_orang, lokasi=config.NAMA_LOKASI, foto=path_foto,
                pesan=item.detektor.pesan, metrik=metrik, jejak=fitur.jejak_relatif(rows),
                skor=skor, parameter=pengaturan.nilai_sekarang())
        except Exception:  # noqa: BLE001
            log.exception("Gagal menyimpan kejadian ke database")
            id_ev = None

        sisa = config.COOLDOWN_NOTIFIKASI - (t - item.waktu_notif_terakhir)
        if sisa > 0 and jenis != "simulasi":
            log.warning("ID %d jatuh terdeteksi, notifikasi ditahan (cooldown %.0f detik lagi). "
                        "Foto bukti tetap disimpan.", item.id_orang, sisa)
            return

        awalan = "[SIMULASI] " if jenis == "simulasi" else ""
        pesan = (f"{awalan}PERINGATAN: JATUH TERDETEKSI\nSubjek: Orang ID #{item.id_orang}\n"
                 f"Lokasi: {config.NAMA_LOKASI}\nWaktu: {sekarang.strftime('%d-%m-%Y %H:%M:%S')}\n"
                 f"Status: terbaring diam selama {config.DURASI_TIMER_DIAM:.0f} detik "
                 "setelah penurunan posisi mendadak.\nMohon segera cek kondisi di lokasi.")
        if skor is not None and config.VERIFIER_AMBANG > 0 and skor < config.VERIFIER_AMBANG:
            pesan += (f"\nCatatan: skor verifier rendah ({skor:.2f}), kemungkinan alarm palsu. "
                      "Tetap periksa untuk memastikan.")
        item.waktu_notif_terakhir = t

        tombol = None
        if id_ev is not None:
            tombol = [[{"text": "Sudah ditangani", "callback_data": f"b:{id_ev}"},
                       {"text": "Alarm salah", "callback_data": f"s:{id_ev}"}]]

        def setelah(ok: bool, _id=id_ev):
            if _id is not None:
                self.db.set_notif(_id, ok)

        if path_foto:
            self.notifier.kirim_foto(path_foto, pesan, tombol=tombol, setelah=setelah)
        else:
            self.notifier.kirim_teks(pesan, tombol=tombol, setelah=setelah)
