# Deployment Online

Lihat panduan lengkap: [PANDUAN_DEPLOY.md](PANDUAN_DEPLOY.md).

Ringkasan: proyek memakai FastAPI + SQLite dan membutuhkan persistent storage. Template disiapkan untuk satu Docker web service di Render dengan persistent disk pada /var/data. PostgreSQL belum dibutuhkan untuk satu instance; aplikasi saat ini belum memakai adapter PostgreSQL.

**Batasan kamera cloud:** kamera IP Webcam pada Wi-Fi lokal tidak dapat diakses langsung dari cloud. Gunakan jaringan privat/VPN atau edge relay yang terautentikasi. Jangan mengekspos port kamera ke internet. Sampai bridge disiapkan, aplikasi cloud dapat menampilkan antarmuka dan akun tetapi bukan melakukan pemantauan kamera LAN.

Sebelum deployment, buat repository GitHub Private, periksa .gitignore, tambahkan secret KUNCI_ENKRIPSI di Render, dan periksa biaya service serta disk sebelum menerapkan Blueprint.
