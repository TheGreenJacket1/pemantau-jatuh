"""
test_kamera.py
==============
Skrip ringan untuk mengetes sumber video SEBELUM menjalankan sistem deteksi utama.

Contoh pemakaian:
    python test_kamera.py                      -> memakai VIDEO_SOURCE dari file .env
    python test_kamera.py --sumber 0           -> webcam laptop
    python test_kamera.py --sumber "rtsp://admin:pass@192.168.1.50:554/stream1"
    python test_kamera.py --sumber contoh.mp4
    python test_kamera.py --tanpa-jendela      -> tanpa jendela video (mode terminal saja)

Skrip ini memeriksa: apakah sumber bisa dibuka, resolusi, FPS asli, dan apakah frame
datang dengan stabil. Satu foto contoh disimpan ke captures/tes_kamera.jpg.
"""

import config  # harus paling awal (mengatur RTSP lewat TCP sebelum OpenCV dipakai)

import argparse
import os
import sys
import time

try:
    import cv2
except ImportError:
    print("[GALAT] OpenCV belum terpasang. Jalankan: pip install -r requirements.txt")
    sys.exit(1)


def buka_sumber(sumber):
    """Buka sumber video dengan backend yang sesuai jenisnya."""
    if isinstance(sumber, int):
        if os.name == "nt":
            cap = cv2.VideoCapture(sumber, cv2.CAP_DSHOW)
            if cap.isOpened():
                return cap
            cap.release()
        return cv2.VideoCapture(sumber)
    if str(sumber).lower().startswith(("rtsp://", "rtsps://", "http://", "https://")):
        cap = cv2.VideoCapture(sumber, cv2.CAP_FFMPEG)
    else:
        cap = cv2.VideoCapture(sumber)
    try:
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    except Exception:  # noqa: BLE001
        pass
    return cap


def main() -> int:
    parser = argparse.ArgumentParser(description="Tes sumber video untuk Smart Fall Detection")
    parser.add_argument("--sumber", default=None, help="URL RTSP, angka webcam, atau path file video")
    parser.add_argument("--durasi", type=float, default=15.0, help="Lama pengujian dalam detik (bawaan 15)")
    parser.add_argument("--tanpa-jendela", action="store_true", help="Jangan tampilkan jendela video")
    args = parser.parse_args()

    sumber = config.parse_sumber(args.sumber) if args.sumber is not None else config.VIDEO_SOURCE
    print("=" * 60)
    print("TES KAMERA - Smart Fall Detection")
    print("=" * 60)
    print(f"Sumber video : {config.sembunyikan_kredensial(sumber)}")

    if isinstance(sumber, str) and not sumber.lower().startswith(("rtsp://", "rtsps://", "http://", "https://")):
        if not os.path.isfile(sumber):
            print(f"[GAGAL] File video tidak ditemukan: {sumber}")
            print("        Periksa nama file dan lokasinya.")
            return 1

    print("Membuka sumber video... (untuk RTSP bisa memakan waktu hingga 10-20 detik)")
    mulai_buka = time.monotonic()
    cap = buka_sumber(sumber)
    waktu_buka = time.monotonic() - mulai_buka

    if not cap.isOpened():
        print(f"[GAGAL] Sumber video tidak bisa dibuka (setelah {waktu_buka:.1f} detik).")
        print("Kemungkinan penyebab:")
        print("  1. URL RTSP salah (nama pengguna, kata sandi, IP, port, atau path stream).")
        print("  2. Laptop dan CCTV tidak berada di jaringan Wi-Fi yang sama.")
        print("  3. Kamera tidak mendukung RTSP, atau RTSP belum diaktifkan di pengaturan kamera.")
        print("  4. Webcam sedang dipakai aplikasi lain (Zoom, Meet, dll).")
        print("Tips: tes dulu URL yang sama di VLC (Media > Open Network Stream).")
        return 1

    print(f"[OK] Sumber terbuka dalam {waktu_buka:.1f} detik.")

    # Tunggu frame pertama
    frame = None
    batas = time.monotonic() + 10.0
    while time.monotonic() < batas:
        ok, frame = cap.read()
        if ok and frame is not None:
            break
        time.sleep(0.05)
    if frame is None:
        print("[GAGAL] Sumber terbuka tetapi tidak ada gambar yang diterima dalam 10 detik.")
        cap.release()
        return 1

    tinggi, lebar = frame.shape[:2]
    fps_klaim = cap.get(cv2.CAP_PROP_FPS)
    print(f"[OK] Resolusi gambar : {lebar} x {tinggi}")
    print(f"     FPS dilaporkan  : {fps_klaim:.1f}" if fps_klaim and fps_klaim > 0 else "     FPS dilaporkan  : tidak diketahui")

    os.makedirs(config.FOLDER_CAPTURE, exist_ok=True)
    jalur_foto = config.FOLDER_CAPTURE / "tes_kamera.jpg"
    sukses_simpan, buf = cv2.imencode(".jpg", frame)
    if sukses_simpan:
        with open(jalur_foto, "wb") as f:
            f.write(buf.tobytes())
        print(f"[OK] Foto contoh disimpan di: {jalur_foto}")

    # Ukur kestabilan frame
    adalah_file = isinstance(sumber, str) and os.path.isfile(sumber)
    tampilkan = not args.tanpa_jendela
    jumlah_frame = 1
    jumlah_gagal = 0
    selang_terpanjang = 0.0
    mulai = time.monotonic()
    terakhir_ok = mulai
    print(f"Mengukur kestabilan selama {args.durasi:.0f} detik. "
          f"{'Tekan Q pada jendela video untuk berhenti lebih awal.' if tampilkan else ''}")

    while time.monotonic() - mulai < args.durasi:
        ok, frame = cap.read()
        sekarang = time.monotonic()
        if ok and frame is not None:
            jumlah_frame += 1
            selang_terpanjang = max(selang_terpanjang, sekarang - terakhir_ok)
            terakhir_ok = sekarang
            if tampilkan:
                try:
                    tampil = frame.copy()
                    sisa = args.durasi - (sekarang - mulai)
                    cv2.putText(tampil, f"TES KAMERA - sisa {sisa:.0f} dtk - tekan Q untuk keluar",
                                (10, 25), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2)
                    cv2.imshow("Tes Kamera", tampil)
                    if (cv2.waitKey(1) & 0xFF) in (ord("q"), 27):
                        break
                except cv2.error:
                    print("[INFO] Jendela video tidak tersedia di lingkungan ini. Lanjut tanpa jendela.")
                    tampilkan = False
        elif adalah_file:
            # Akhir file video: putar ulang dari awal, bukan dihitung sebagai kegagalan.
            cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
        else:
            jumlah_gagal += 1
            time.sleep(0.05)
            if sekarang - terakhir_ok > 5.0:
                print("[GAGAL] Tidak ada frame selama lebih dari 5 detik. Koneksi terputus.")
                break

    lama = max(time.monotonic() - mulai, 0.001)
    fps_asli = jumlah_frame / lama
    cap.release()
    if tampilkan:
        cv2.destroyAllWindows()

    print("-" * 60)
    print(f"Frame diterima       : {jumlah_frame}")
    print(f"Pembacaan gagal      : {jumlah_gagal}")
    print(f"FPS terukur          : {fps_asli:.1f}" + ("  (untuk file video, ini kecepatan baca, bukan FPS asli)" if adalah_file else ""))
    print(f"Jeda antar-frame maks: {selang_terpanjang:.2f} detik")
    print("-" * 60)

    if jumlah_frame < 5 or selang_terpanjang > 3.0:
        print("[HASIL] KURANG STABIL. Gambar sering terputus.")
        print("        Dekatkan CCTV ke router, atau pakai stream resolusi lebih kecil (sub-stream).")
        return 1
    if fps_asli < 8:
        print("[HASIL] BISA DIPAKAI, tetapi FPS rendah. Deteksi jatuh mungkin terlambat.")
        print("        Coba stream resolusi lebih kecil atau perkuat sinyal Wi-Fi kamera.")
        return 0
    print("[HASIL] SUMBER VIDEO SIAP DIPAKAI. Lanjutkan dengan: python main.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
