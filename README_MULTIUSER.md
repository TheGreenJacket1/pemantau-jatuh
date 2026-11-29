# Modul akun multi-pengguna

## Status dan batas integrasi

Modul ini menyediakan registrasi/login akun, sesi server-side, konfigurasi kamera dan Telegram per akun, enkripsi kredensial, serta uji koneksi. Setiap akun yang memulai pemantauan mendapatkan instance mesin deteksi, stream, database kejadian, folder foto bukti, dan file parameter deteksi sendiri. Mesin akun memakai pembaca IP Webcam yang tervalidasi anti-SSRF; alamat kamera pengguna tidak diteruskan langsung ke OpenCV/FFmpeg.

Dashboard akun tersedia di `/akun` dan `/pantau`. Dashboard lama tetap dipertahankan untuk kompatibilitas dan tetap menggunakan konfigurasi global `.env` serta database lama. Mesin akun tidak berbagi database kejadian atau folder bukti dengan dashboard lama maupun akun lain.

Batas operasional: jumlah mesin akun bersamaan dibatasi `MAKS_MESIN` (bawaan 3) karena setiap mesin memuat model pose dan memakai CPU/RAM. Setiap akun yang mengaktifkan perintah/tombol Telegram harus memakai bot token unik; token yang sedang dipakai mesin akun lain ditolak untuk mencegah konflik long polling. Kamera harus dapat dijangkau dari komputer server dan menyediakan endpoint IP Webcam `/video` (MJPEG) atau `/shot.jpg` (snapshot).

## Menjalankan

1. Aktifkan virtual environment proyek.
2. Jalankan `pip install -r requirements-web.txt`.
3. Jalankan `python run.py`.
4. Buka `http://127.0.0.1:8000/akun`, lalu buat akun.
5. Pada portal akun, klik **Deteksi kamera otomatis** untuk mencari IP Webcam pada jaringan lokal (port kamera tersimpan atau 8080), atau masukkan alamat secara manual. Jika alamat kamera berubah saat pemantauan berjalan, sistem akan mencoba menemukan ulang kamera setiap 30 detik setelah koneksi terputus dan menyimpan alamat baru secara otomatis.
6. Simpan kredensial Telegram bila notifikasi diperlukan.

Deteksi otomatis memerlukan HP dan komputer server berada pada jaringan lokal yang sama, IP Webcam aktif, dan endpoint `/shot.jpg` tersedia. Pemindaian dibatasi ke subnet IPv4 lokal `/24`; jaringan terisolasi, subnet berbeda, VPN, atau port nonstandar yang belum tersimpan dapat membuat kamera tidak ditemukan.

Pendaftaran terbuka untuk pengguna yang dapat mengakses server. Untuk server yang dapat diakses jaringan publik, tempatkan di belakang HTTPS reverse proxy, batasi akses jaringan, dan jangan membuka port Uvicorn langsung ke internet.

Kunci Fernet dibuat otomatis di `data/kunci.key` saat pertama kali portal dipakai. File ini tidak boleh dihapus atau diganti setelah ada kredensial tersimpan. Cadangkan file tersebut secara aman; tanpa kunci yang sama, kredensial lama tidak dapat didekripsi. `data/` dan `.env` sudah dikecualikan dari Git.

## Kontrak API

Semua endpoint akun memakai cookie sesi HttpOnly bernama `pemantau_user`. Endpoint yang mengubah data mewajibkan header `X-Requested-With: deteksi-jatuh`. Body dan respons menggunakan JSON.

| Method | Endpoint | Auth | Fungsi |
|---|---|---|---|
| GET | `/akun` | Tidak | Portal akun |
| POST | `/api/akun/daftar` | CSRF | Registrasi {username,email,password}; password minimal 12 karakter |
| POST | `/api/akun/masuk` | CSRF | Login {username,password} |
| POST | `/api/akun/keluar` | Sesi + CSRF | Hapus sesi aktif |
| GET | `/api/akun/saya` | Sesi | Identitas akun aktif |
| GET | `/api/akun/konfigurasi` | Sesi | Konfigurasi non-rahasia dan indikator kredensial tersimpan |
| PUT | `/api/akun/konfigurasi/kamera` | Sesi + CSRF | Simpan {url,username,password}; password kosong mempertahankan nilai lama |
| DELETE | `/api/akun/konfigurasi/kamera` | Sesi + CSRF | Hapus konfigurasi kamera akun |
| POST | `/api/akun/kamera/deteksi` | Sesi + CSRF | Cari IP Webcam di subnet lokal dan simpan alamatnya otomatis |
| POST | `/api/akun/kamera/uji` | Sesi + CSRF | Uji kamera melalui snapshot JPEG/MJPEG |
| PUT | `/api/akun/konfigurasi/telegram` | Sesi + CSRF | Simpan {token,chat_id} |
| DELETE | `/api/akun/konfigurasi/telegram` | Sesi + CSRF | Hapus konfigurasi Telegram akun |
| POST | `/api/akun/telegram/uji` | Sesi + CSRF | Kirim pesan tes ke Chat ID tersimpan |
| GET | `/pantau` | Sesi | Dashboard pemantauan akun |
| GET | `/api/monitor/status` | Sesi | Status mesin akun |
| POST | `/api/monitor/mulai` | Sesi + CSRF | Jalankan mesin deteksi akun |
| POST | `/api/monitor/berhenti` | Sesi + CSRF | Hentikan mesin akun |
| GET | `/api/monitor/stream.mjpg` | Sesi | Stream kamera akun |
| GET | `/api/monitor/kejadian` | Sesi | Riwayat kejadian milik akun, tetap tersedia saat mesin berhenti |
| GET | `/api/monitor/foto/{nama}` | Sesi | Foto bukti milik akun |
| GET | `/api/monitor/statistik` | Sesi | Statistik kejadian akun |
| GET | `/api/monitor/ekspor.csv` | Sesi | Ekspor riwayat akun ke CSV |
| POST | `/api/monitor/kejadian/{id}/label` | Sesi + CSRF | Beri label benar/salah |
| POST | `/api/monitor/kejadian/{id}/ditangani` | Sesi + CSRF | Tandai alarm ditangani |
| DELETE | `/api/monitor/kejadian/{id}` | Sesi + CSRF | Hapus kejadian dan foto milik akun |
| GET/POST | `/api/monitor/pengaturan` | Sesi / Sesi + CSRF | Baca dan simpan parameter deteksi akun |
| POST | `/api/monitor/kalibrasi/mulai` | Sesi + CSRF | Mulai kalibrasi akun |
| POST | `/api/monitor/kalibrasi/batal` | Sesi + CSRF | Batalkan kalibrasi |
| GET | `/api/monitor/kalibrasi/hasil` | Sesi | Hasil kalibrasi akun |
| POST | `/api/monitor/kalibrasi/terapkan` | Sesi + CSRF | Terapkan hasil kalibrasi akun |

Respons kegagalan memakai status HTTP 4xx/5xx dan properti `detail`. Endpoint uji Telegram benar-benar mengirim pesan ke chat tujuan. Endpoint uji kamera melakukan koneksi keluar dari server ke alamat kamera.

## Keamanan

- Password akun di-hash menggunakan scrypt dengan salt acak per akun.
- Token sesi acak disimpan sebagai SHA-256 hash di database dan kedaluwarsa setelah 12 jam.
- Cookie sesi memakai HttpOnly dan SameSite=Strict; Secure aktif ketika request terdeteksi HTTPS.
- Login dibatasi 5 percobaan gagal per IP dan 10 percobaan gagal per username dalam 5 menit, sehingga brute force yang memalsukan `X-Forwarded-For` tetap tertahan. Username yang terkunci pulih otomatis setelah jendela 5 menit.
- Kredensial kamera dan Telegram dienkripsi dengan Fernet; ciphertext diikat ke ID pemilik dan nama kolom.
- Alamat kamera melewati validasi anti-SSRF di `keamanan_url.py`; localhost, link-local, port sensitif, dan redirect diblokir.
- Username/email unik; masukan dibatasi panjang dan format.
- Penghapusan akun belum tersedia melalui UI/API. Penghapusan konfigurasi kamera atau Telegram tidak menghapus akun.

## Pengujian

Jalankan `python -m pytest -q`. Tes modul akun mencakup registrasi, login/logout, validasi, isolasi konfigurasi antar-akun, enkripsi kredensial, CSRF, dan penolakan alamat kamera berisiko.
