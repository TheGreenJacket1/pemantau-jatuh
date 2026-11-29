# Panduan Pengguna Pemantau Jatuh

## 1. Membuat akun
1. Buka URL aplikasi dan pilih Buat akun.
2. Isi username 3–32 karakter, email, dan kata sandi minimal 12 karakter.
3. Klik Daftar. Akun akan masuk otomatis.
4. Gunakan akun sendiri. Riwayat, konfigurasi, kredensial, dan foto dipisahkan per akun.

## 2. Menyiapkan kamera IP Webcam
1. Hubungkan HP dan server aplikasi ke jaringan yang sama atau ke jaringan privat yang memang saling terhubung.
2. Buka aplikasi IP Webcam pada HP, atur kualitas/resolusi, lalu pilih Start Server.
3. Catat alamat IP dan port yang ditampilkan. Biasanya formatnya http://IP-HP:8080.
4. Di halaman Akun & Perangkat, masukkan alamat dasar kamera, misalnya http://192.168.1.10:8080. Jangan menambahkan /video.
5. Isi username/password kamera jika autentikasi diaktifkan.
6. Klik Simpan kamera, lalu Uji koneksi. Hasil tes harus menyatakan kamera mengirim gambar JPEG.

Jika kamera tidak terjangkau, pastikan IP tidak berubah, server IP Webcam aktif, port tepat, dan jaringan tidak memblokir komunikasi antarperangkat. Jangan membuka port kamera langsung ke internet.

**Untuk aplikasi yang di-host di cloud:** alamat LAN HP seperti 192.168.x.x atau 10.x.x.x tidak dapat dijangkau secara langsung dari cloud. Deployment template juga memblokir alamat privat demi mitigasi SSRF. Diperlukan VPN/relay privat atau edge agent yang terautentikasi sebelum kamera dapat dipakai. Jangan mengubah pembatasan keamanan hanya untuk membuat IP privat bisa disimpan.

## 3. Menyiapkan Telegram (opsional)
1. Buat bot melalui akun resmi @BotFather di Telegram.
2. Simpan Bot Token secara privat.
3. Dapatkan Chat ID akun atau grup tujuan.
4. Masukkan Bot Token dan Chat ID pada halaman Akun & Perangkat.
5. Klik Simpan Telegram, lalu Uji notifikasi.
6. Pastikan pesan tes diterima. Satu token bot harus digunakan oleh satu akun pemantauan.

Jangan membagikan Bot Token. Jika token bocor, cabut/ganti token melalui BotFather lalu perbarui konfigurasi.

## 4. Menjalankan pemantauan
1. Buka Dashboard pemantauan.
2. Periksa status kamera dan integrasi Telegram.
3. Klik Mulai pemantauan.
4. Pastikan gambar tampil dan status berubah menjadi AMAN/MEMANTAU. Jangan menganggap sistem memantau bila kamera belum terhubung.
5. Pertahankan kamera menyala, posisi kamera stabil, pencahayaan cukup, dan area orang terpantau tidak tertutup.

## 5. Memahami status
- MESIN BERHENTI: mesin pemantauan belum berjalan.
- MESIN AKTIF, KAMERA BELUM SIAP: proses aktif tetapi belum menerima frame; jatuh tidak sedang dipantau.
- AMAN: frame masuk dan tidak ada indikasi jatuh.
- WASPADA: postur terbaring terdeteksi, tetapi belum memenuhi seluruh kondisi alarm.
- VALIDASI: indikasi jatuh sedang menunggu validasi kondisi diam/gerakan.
- JATUH TERDETEKSI: alarm jatuh telah dipicu.

Status kamera harus tetap TERHUBUNG dan FPS bergerak. Bila layar kosong, status terputus, atau FPS 0, periksa kamera. Koneksi kembali tidak membuktikan bahwa semua kejadian selama kamera putus berhasil direkam.

## 6. Riwayat dan tindakan
- Benar: tandai alarm yang sesuai kejadian jatuh nyata.
- Alarm salah: tandai alarm yang bukan kejadian jatuh.
- Sudah ditangani: tandai alarm setelah kondisi di lokasi diperiksa.
- Catat jatuh terlewat: masukkan kejadian jatuh nyata yang tidak dideteksi sistem agar dapat dievaluasi.
- Unduh riwayat CSV: ekspor data kejadian untuk analisis.
- Hapus: menghapus kejadian dan foto buktinya dari riwayat akun. Tindakan ini tidak dapat dibatalkan.

## 7. Kalibrasi dan parameter
1. Jalankan kamera dan mulai pemantauan.
2. Klik Mulai kalibrasi 30 detik.
3. Selama kalibrasi, lakukan gerakan normal yang lazim terjadi di area pantau. Jangan sengaja melakukan jatuh.
4. Jika hasil tersedia, klik Terapkan hasil.
5. Parameter deteksi dapat diubah secara manual; klik Simpan parameter setelah perubahan.

Kalibrasi adalah titik awal, bukan jaminan akurasi. Uji kembali dengan aktivitas normal dan skenario yang aman.

## 8. Simulasi, reset, dan berhenti
- Uji simulasi jatuh mengirim perintah simulasi ke mesin. Gunakan untuk memeriksa alur alarm dan Telegram; ini bukan bukti kamera mampu mengenali jatuh nyata.
- Reset status mengatur ulang status pelacakan saat ini, bukan menghapus riwayat.
- Hentikan menghentikan mesin pemantauan akun.

## 9. Keamanan dan keterbatasan
- Gunakan kata sandi unik dan jangan berbagi akun.
- Logout setelah menggunakan perangkat bersama.
- Kredensial kamera dan Telegram dienkripsi ketika disimpan. Pemilik server harus menjaga kunci enkripsi dan backup.
- Video dan foto bukti bersifat sensitif. Beri akses hanya kepada pengguna yang berwenang.
- Sistem memerlukan kamera aktif, jaringan stabil, dan posisi kamera yang tepat.
- Sistem ini alat bantu, bukan perangkat medis dan bukan pengganti pengawasan langsung. Tetap sediakan pemeriksaan manusia dan prosedur darurat.
