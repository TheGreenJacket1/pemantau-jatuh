# Laporan Pengembangan Pengelolaan Kamera CCTV

**Tanggal:** 1 Desember 2026  
**Proyek:** Pemantau-jatuh-web

## Hasil pemeriksaan awal

Saat pemeriksaan, proyek sudah memiliki adapter USB, RTSP, ONVIF, HTTP, serta DVR/NVR; penyimpanan konfigurasi per akun; dan alur yang meneruskan sumber kamera akun ke `MesinDeteksi`. Namun halaman akun belum menampilkan pengelolaan sumber-sumber itu secara lengkap, belum ada tes unit khusus untuk adapter baru, dan belum ada laporan pengerjaan. Karena itu, implementasi sebelumnya belum tuntas.

## Perubahan dalam pengerjaan ini

- Menambahkan pengaturan kamera pada tampilan klasik dan ramah lansia: USB Webcam, RTSP, ONVIF, HTTP/HTTPS, dan DVR/NVR.
- Menambahkan pemilihan webcam terdeteksi, pilihan transport RTSP TCP/UDP/otomatis, mode HTTP, preset merek DVR/NVR dan channel, pencarian ONVIF, pemilihan profil, batas waktu koneksi, serta kolom kredensial.
- Menambahkan uji koneksi, simpan, hapus, hubungkan/mulai pemantauan, putuskan pemantauan, status berkala, detail kamera, dan pratinjau.
- Menjaga password tetap berupa kolom sandi dan memakai endpoint akun yang sudah ada. Pemrosesan dan penyimpanan kredensial tetap mengikuti validasi serta enkripsi yang sudah tersedia.
- Menambahkan tes mock untuk normalisasi USB, kredensial RTSP berkode URL, pemilihan profil ONVIF, parsing discovery, factory USB/RTSP/HTTP, dan integrasi kontrol UI.

## Berkas yang diubah dalam pengerjaan ini

- `web/akun.html`
- `web_ramah/akun.html`
- `web/aset/kamera-ui.css` (baru)
- `web/aset/kamera-ui.js` (baru)
- `tests/test_kamera_manager.py` (baru)
- `tests/test_kamera_ui.py` (baru)
- `tests/test_multiuser.py` (menyesuaikan pemeriksaan judul halaman)
- `LAPORAN_PENGEMBANGAN_KAMERA.md` (laporan ini)

Modul kamera dan endpoint backend sudah ada di working tree sebelum pengerjaan ini; berkas backend tersebut tidak diubah dalam pengerjaan ini.

## Verifikasi

- `pytest -q`: **151 lulus**, 1 peringatan deprekasi dari `Starlette`/`httpx` pada `TestClient`.
- `node --check web/aset/kamera-ui.js`: lulus.
- Pemeriksaan ID HTML, tautan aset, dan `git diff --check`: lulus.
- Tata letak diperiksa pada lebar 1280 px dan 390 px; tidak ditemukan overflow horizontal, dan panel berubah sesuai jenis kamera yang dipilih.
- Pengujian otomatis memakai mock. Tidak ada perangkat CCTV fisik yang diuji pada pengerjaan ini.

## Batas verifikasi

Belum ada verifikasi dengan kamera fisik untuk USB, RTSP TCP/UDP, ONVIF discovery/profil, HTTP MJPEG/snapshot, DVR/NVR, kredensial salah, codec, putus-sambung, dan reconnect. Codec H.264/H.265 juga bergantung pada decoder OpenCV atau FFmpeg yang tersedia pada instalasi pengguna. Karena itu, kompatibilitas merek/perangkat tertentu belum dapat diklaim hanya dari tes mock.

## Perubahan deteksi yang sudah ada sebelum pengerjaan ini

Pada awal pengerjaan, working tree sudah berisi perubahan lokal di `main.py`, `config.py`, dan `engine.py` yang mengubah logika deteksi dan perilaku peringatan. Contohnya, ada jendela gerak dan bukti transisi jatuh baru, perubahan pembatalan timer saat bergerak, serta perubahan `DURASI_BANGUN_BATAL` dari 1,0 menjadi 1,5 detik dan nilai bawaan `DURASI_MAKS_TIDAK_BANGUN` 20 detik. Perubahan ini bukan bagian dari pengerjaan antarmuka kamera dan tidak saya ubah atau pulihkan agar perubahan lokal yang sudah ada tidak hilang.

Akibatnya, laporan ini tidak menyatakan bahwa konfigurasi deteksi pada working tree sama persis dengan `HEAD` atau dengan baseline sebelum perubahan lokal tersebut. Perbedaan itu sudah ada saat audit awal dan perlu diperlakukan sebagai perubahan terpisah.

## Cara memakai pengaturan kamera

1. Masuk ke akun, lalu pilih jenis kamera.
2. Isi URL RTSP atau HTTP, pilih webcam USB, atau masukkan alamat ONVIF/DVR-NVR. Untuk ONVIF, gunakan pencarian perangkat atau isi alamat layanan, lalu ambil profil video.
3. Isi username dan password bila diperlukan. Password yang sudah tersimpan tidak ditampilkan kembali; kolom kosong mempertahankan password lama kecuali opsi hapus password dipilih.
4. Tekan **Uji koneksi** untuk memeriksa akses dan melihat pratinjau. Setelah konfigurasi sesuai, tekan **Simpan kamera**.
5. Tekan **Hubungkan dan mulai pantau** untuk memulai pemantauan akun ini. Gunakan **Putuskan pemantauan** untuk menghentikannya.

Alamat path RTSP dan dukungan ONVIF berbeda antarperangkat. Jika pencarian otomatis tidak menemukan kamera, gunakan alamat/path dari dokumentasi perangkat lalu uji koneksi.
