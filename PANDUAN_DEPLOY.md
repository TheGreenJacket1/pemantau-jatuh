# Panduan Deployment Online

## 1. Arsitektur dan batasan

Repository ini disiapkan untuk deployment Docker di Render. Aplikasi memakai FastAPI, MediaPipe/OpenCV, dan penyimpanan SQLite. Database akun, konfigurasi terenkripsi, database kejadian per akun, dan foto disimpan di direktori DATA_DIR.

Untuk deployment satu instance, SQLite cukup dan tidak memerlukan proyek PostgreSQL baru. Render harus memakai Persistent Disk; tanpa disk, file database dan foto dapat hilang ketika aplikasi di-deploy ulang. Jumlah instance dipatok satu karena SQLite dan file data tidak dirancang untuk dibagi lintas instance.

**PENTING: deployment cloud belum otomatis dapat melihat kamera HP di Wi-Fi rumah.** IP seperti 192.168.x.x atau 10.x.x.x hanya dapat dijangkau di jaringan privat. Template cloud memblokir alamat privat/CGNAT untuk mengurangi SSRF. Jangan membuka port IP Webcam ke internet. Untuk deteksi kamera sungguhan dari cloud, siapkan VPN/relay privat atau edge agent terautentikasi; komponen relay tersebut belum termasuk dalam proyek ini. Tanpa komponen itu, halaman akun bisa online tetapi pemantauan kamera tidak akan berjalan.

## 2. Siapkan kunci enkripsi

Buka PowerShell di folder proyek dan jalankan:

~~~powershell
.\.venv\Scripts\python.exe -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
~~~

Salin hasilnya ke password manager. Nilai ini adalah secret, jangan kirim ke chat, issue, README, atau repository. Gunakan nilai yang sama selama aplikasi memakai database yang sama. Kehilangan atau mengganti kunci membuat token Telegram dan password kamera yang sudah tersimpan tidak dapat didekripsi.
## 3. Buat repository GitHub privat

GitHub CLI tidak tersedia di komputer ini, jadi buat repository melalui browser:

1. Buka https://github.com/new dan masuk ke akun GitHub.
2. Repository name: pemantau-jatuh-web.
3. Pilih **Private**. Jangan pilih Public karena proyek memproses konfigurasi perangkat dan data pemantauan.
4. Jangan centang Add a README, .gitignore, atau license; folder lokal sudah berisi berkas tersebut.
5. Klik **Create repository**.

Kembali ke PowerShell. Repository lokal sudah diinisialisasi dan commit awal sudah dibuat. Periksa statusnya:

~~~powershell
cd "D:/Code/01-Proyek/AI-ML/pemantau-jatuh-web"
git status --short
git log -1 --oneline
~~~

Periksa sekali lagi bahwa rahasia tetap diabaikan:

~~~powershell
git check-ignore .env data/pengguna.db data/kunci.key
~~~

Repository GitHub dibuat kosong pada langkah sebelumnya. Hubungkan dan push commit awal (owner GitHub sudah disesuaikan):

~~~powershell
git remote add origin https://github.com/TheGreenJacket1/pemantau-jatuh-web.git
git push -u origin main
~~~

Saat diminta autentikasi, gunakan Git Credential Manager/browser sign-in. Jangan menempelkan Personal Access Token ke source code atau command yang tersimpan di history. Jangan mengunggah `.env`, folder `data/`, foto, database, atau file kunci secara manual.

## 4. Aktifkan perlindungan GitHub

Di halaman repository:

1. Buka **Settings → Code security and analysis**.
2. Aktifkan Dependabot alerts dan Dependabot security updates jika tersedia.
3. Aktifkan Secret scanning dan Push protection jika tersedia pada paket akun/repository.
4. Buka **Settings → Branches** dan buat ruleset untuk main: wajibkan pull request serta status check CI sebelum merge.
5. Buka tab **Actions**. Workflow CI akan menjalankan compile, tes aplikasi, dan audit dependensi setiap push/pull request.

Repository tetap Private. Jangan mengubah ke Public hanya untuk mengaktifkan fitur gratis.

## 5. Deploy dengan Render Blueprint

1. Buka https://render.com dan login menggunakan GitHub.
2. Dari dashboard Render pilih **New + → Blueprint**.
3. Hubungkan GitHub jika diminta, lalu pilih repository pemantau-jatuh-web.
4. Render membaca render.yaml. Periksa service, region Singapore, Dockerfile, disk 10 GB, dan plan Standard.
5. Periksa estimasi biaya yang tampil di dashboard sebelum klik Apply/Deploy. Template menggunakan service 1 CPU/2 GB dan disk persisten. Ini bukan deployment gratis.
6. Setujui pembuatan service hanya setelah biaya sesuai. Tunggu build dan deploy selesai.
## 6. Isi secret Render

Blueprint menghasilkan WEB_TOKEN secara otomatis. Variabel KUNCI_ENKRIPSI sengaja tidak disinkronkan dari Git. Setelah service dibuat:

1. Buka service pemantau-jatuh-web → **Environment**.
2. Tambahkan variable KUNCI_ENKRIPSI.
3. Paste nilai Fernet yang dibuat pada langkah 2, lalu klik Save Changes.
4. Pastikan variable ini tersimpan sebagai secret dan tidak tampil di file proyek.
5. Jangan mengganti WEB_TOKEN atau KUNCI_ENKRIPSI sembarangan setelah akun mulai dipakai.

Variabel utama lain sudah ada di render.yaml: DATA_DIR=/var/data, ENABLE_LEGACY_MONITOR=0, MAKS_MESIN=1, RETENSI_FOTO_HARI=30, dan KAMERA_IZINKAN_PRIVAT=0. Jangan mengubah KAMERA_IZINKAN_PRIVAT menjadi 1 pada deployment publik tanpa rancangan jaringan privat dan mitigasi SSRF.

## 7. Verifikasi setelah deploy

Buka URL service Render:

- /readyz harus merespons HTTP 200 dan JSON {"ok":true}.
- /akun harus menampilkan halaman masuk/daftar.
- Buat satu akun uji, keluar, lalu masuk kembali.
- Buka /pantau; mesin hanya dapat dijalankan setelah konfigurasi kamera dapat dijangkau dan valid.
- Uji route, isolasi data, foto, ekspor CSV, dan notifikasi hanya dengan perangkat/akun milik sendiri.

Status /healthz mengukur apakah mesin benar-benar memantau; ia dapat merespons 503 saat kamera belum tersambung. Render memakai /readyz sebagai readiness check agar service tidak restart hanya karena kamera belum terhubung.

## 8. Backup dan pemulihan

Semua data runtime berada di /var/data pada persistent disk: pengguna.db, kunci.key bila dibuat otomatis, folder pengguna/, SQLite kejadian, dan foto. Cadangkan database serta foto secara berkala dan simpan KUNCI_ENKRIPSI di lokasi aman terpisah. Uji pemulihan pada salinan sebelum mengandalkannya. Jangan menghapus disk atau mengganti kunci tanpa backup.

## 9. Kapan perlu PostgreSQL?

Belum perlu untuk satu instance awal. Migrasi ke PostgreSQL (mis. Supabase) baru dilakukan jika ingin menjalankan beberapa instance, butuh akses database lintas service, atau butuh fitur backup/HA terkelola. Kode aplikasi saat ini masih memakai SQLite; membuat tabel Supabase saja tidak akan membuat aplikasi otomatis menggunakannya. Jika beralih, lakukan migrasi adapter database, schema, migrasi data, dan pengujian isolasi tenant terlebih dahulu.
