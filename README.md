# Smart Fall Detection berbasis CCTV

Sistem pemantau keselamatan lansia di dalam ruangan. Kamera CCTV mengamati ruangan, komputer menganalisis gerakan tubuh, dan jika ada yang jatuh lalu tidak bergerak, keluarga langsung menerima **pesan dan foto di Telegram**. Lansia tidak perlu memakai alat apa pun di tubuhnya.

```
CCTV Wi-Fi (RTSP)  ->  Laptop/PC (Python + OpenCV + MediaPipe)  ->  Internet (Telegram)  ->  HP keluarga
```

> **Penting:** sistem ini adalah alat bantu pemantauan, bukan alat medis dan bukan pengganti pengawasan manusia. Deteksi bisa meleset (jatuh tidak terdeteksi, atau terdeteksi padahal bukan jatuh). Lihat bagian [Keterbatasan](#keterbatasan-yang-perlu-diketahui).

---

## Daftar isi

1. [Cara kerja singkat](#1-cara-kerja-singkat)
2. [Isi folder](#2-isi-folder)
3. [Persiapan perangkat keras dan posisi CCTV](#3-persiapan-perangkat-keras-dan-posisi-cctv)
4. [Mengecek alamat RTSP CCTV dengan VLC](#4-mengecek-alamat-rtsp-cctv-dengan-vlc)
5. [Membuat Bot Telegram dan mencari Chat ID](#5-membuat-bot-telegram-dan-mencari-chat-id)
6. [Instalasi Python dan program di VS Code](#6-instalasi-python-dan-program-di-vs-code)
7. [Mengisi file .env](#7-mengisi-file-env)
8. [Menjalankan program](#8-menjalankan-program)
9. [Arti tampilan layar dan tombol](#9-arti-tampilan-layar-dan-tombol)
10. [Kalibrasi sensitivitas](#10-kalibrasi-sensitivitas)
11. [Checklist persiapan demo](#11-checklist-persiapan-demo)
12. [Pemecahan masalah](#12-pemecahan-masalah)
13. [Keterbatasan yang perlu diketahui](#keterbatasan-yang-perlu-diketahui)

---

## 1. Cara kerja singkat

Program mengikuti urutan ini setiap detik:

1. **Mengambil gambar** dari CCTV, lalu memperkecilnya agar proses ringan.
2. **Mencari rangka tubuh** (titik bahu, pinggul, kepala, dan sendi lain) memakai MediaPipe Pose.
3. **Menilai postur**: apakah tubuh tegak atau terbaring, dari kemiringan garis bahu ke pinggul dan bentuk kotak tubuh.
4. **Mencari penurunan mendadak**: apakah badan turun cepat dalam waktu kurang dari 1 detik. Ini yang membedakan jatuh dari duduk pelan, membungkuk, atau rebahan biasa.
5. **Menunggu 5 detik** (bisa diubah). Jika orangnya **berdiri** lagi, peringatan dibatalkan. Duduk di lantai, setengah duduk, atau meringkuk tidak membatalkan. Jika masih bergerak di lantai, timer diulang dari awal. Jika diam, status menjadi **JATUH TERDETEKSI**.
6. **Batas 20 detik** (bisa diubah, `DURASI_MAKS_TIDAK_BANGUN`): korban yang tidak juga berdiri dalam waktu ini dianggap JATUH, walaupun terus bergerak (misalnya memegang bagian tubuh yang sakit).
7. **Mengirim notifikasi**: foto kejadian disimpan di folder `captures/` dan dikirim ke Telegram bersama pesan peringatan. Setelah terkirim, ada jeda 30 detik sebelum notifikasi berikutnya agar HP tidak dibanjiri pesan.

Status di layar:

| Warna | Status | Arti |
|---|---|---|
| Hijau | AMAN | Tidak ada tanda bahaya |
| Kuning | WASPADA / TERBARING | Orang terbaring, atau timer validasi sedang berjalan |
| Merah | JATUH TERDETEKSI | Terbaring diam setelah turun mendadak, notifikasi dikirim |

## 2. Isi folder

```
smart-fall-detection/
├── main.py               Program utama pendeteksi jatuh
├── config.py             Semua pengaturan dan parameter kalibrasi
├── telegram_notifier.py  Pengirim pesan dan foto ke Telegram (berjalan di latar belakang)
├── test_kamera.py        Alat tes koneksi kamera sebelum menjalankan program utama
├── requirements.txt      Daftar library Python
├── .env.example          Contoh file pengaturan (salin menjadi .env)
├── README.md             Panduan ini
└── captures/             Dibuat otomatis, berisi foto bukti kejadian
```

## 3. Persiapan perangkat keras dan posisi CCTV

**Yang dibutuhkan**

- 1 CCTV IP Wi-Fi yang mendukung **RTSP** (atau ONVIF). Contoh: IQVUE AI Camera atau kamera sejenis.
- 1 laptop/PC. Disarankan prosesor setara Intel Core i5 generasi 8 ke atas dengan RAM 8 GB. Kartu grafis tidak wajib.
- Router Wi-Fi. Laptop dan CCTV harus tersambung ke **jaringan yang sama**.
- Koneksi internet (hanya untuk Telegram).
- Aplikasi Telegram di HP keluarga.

> **Cek ini lebih dulu:** tidak semua CCTV Wi-Fi murah menyediakan RTSP. Beberapa hanya bisa dipakai lewat aplikasi bawaan pabrikannya. Lihat buku panduan kamera atau aplikasinya, cari kata "RTSP" atau "ONVIF". Jika kamera tidak mendukung, pakai webcam laptop atau file video untuk demo (lihat bagian 7).

**Posisi pemasangan kamera**

- Pasang di **sudut ruangan**, ketinggian sekitar **1,8 sampai 2,5 meter**.
- Miringkan ke bawah sekitar **30 sampai 45 derajat**, menghadap area lantai yang lapang.
- **Matikan fitur auto-tracking** (pan/tilt otomatis) di pengaturan kamera. Jika kamera bergerak sendiri, hasil analisis menjadi kacau.
- Pastikan seluruh tubuh orang terlihat, dari kepala sampai kaki, ketika berdiri di area pantauan. Jarak ideal 2 sampai 5 meter dari kamera.
- Hindari cahaya terang dari jendela yang tepat berada di belakang orang (gambar menjadi siluet).
- Ruangan harus cukup terang. Pada mode malam inframerah, ketepatan biasanya menurun.
- Dekatkan kamera ke router atau pastikan sinyal Wi-Fi kuat. Sinyal lemah membuat gambar putus-putus.
- Agar alamat IP kamera tidak berubah, atur **DHCP reservation** di router atau IP statis di kamera.

## 4. Mengecek alamat RTSP CCTV dengan VLC

Alamat RTSP adalah "alamat" gambar langsung dari kamera. Bentuknya:

```
rtsp://NAMAPENGGUNA:KATASANDI@ALAMAT-IP:PORT/PATH
contoh: rtsp://admin:password@192.168.1.50:554/stream1
```

**Langkah mencari tahu alamat tiap bagian**

- **Nama pengguna dan kata sandi**: yang Anda buat saat memasang kamera (sering ada di stiker atau buku panduan).
- **Alamat IP**: lihat di aplikasi kamera, atau di halaman pengaturan router (daftar perangkat yang tersambung).
- **Port**: biasanya `554`.
- **Path** (bagian setelah port) berbeda-beda tiap merek. Contoh yang umum dipakai, **belum tentu cocok** untuk kamera Anda: `/stream1`, `/Streaming/Channels/101`, `/cam/realmonitor?channel=1&subtype=1`. Cari "RTSP URL" bersama merek dan tipe kamera Anda di buku panduan atau situs resmi pabrikan.
- Jika kamera punya dua kualitas gambar (main stream dan sub stream), **pakai sub stream**. Resolusinya lebih kecil, sehingga lebih lancar lewat Wi-Fi dan lebih ringan untuk komputer.

**Tes di VLC**

1. Pasang VLC Media Player dari situs resmi videolan.org.
2. Buka VLC, pilih menu **Media > Open Network Stream** (pintasan `Ctrl + N`).
3. Tempel alamat RTSP ke kolom URL, klik **Play**.
4. Jika gambar kamera muncul, alamat sudah benar. Salin alamat yang sama ke file `.env`.
5. Jika tidak muncul, periksa nama pengguna, kata sandi, IP, dan path. Pastikan juga laptop satu jaringan dengan kamera.

> Jika kata sandi mengandung karakter khusus seperti `@`, `:`, `/`, `#`, atau `?`, ubah ke kode persen. Contoh: `@` menjadi `%40`, `#` menjadi `%23`, `:` menjadi `%3A`.

## 5. Membuat Bot Telegram dan mencari Chat ID

**A. Membuat bot (mendapat Token)**

1. Buka Telegram, cari **@BotFather** (yang bercentang biru), lalu tekan **Start**.
2. Kirim perintah `/newbot`.
3. Ketik nama bot (bebas, misalnya `Penjaga Rumah`).
4. Ketik username bot. Harus unik dan **diakhiri kata `bot`**, misalnya `penjaga_rumah_keluarga_bot`.
5. BotFather membalas pesan berisi **token**, bentuknya seperti `TOKEN_BOT_DARI_BOTFATHER`. Salin token ini.

> **Jaga token seperti kata sandi.** Siapa pun yang memegang token bisa memakai bot Anda. Jika token bocor, kirim `/revoke` ke @BotFather untuk membuat yang baru.

**B. Mendapat Chat ID**

1. Cari **@userinfobot** di Telegram, tekan **Start**.
2. Bot membalas dengan data akun Anda. Salin angka di sebelah **Id**, misalnya `123456789`. Itulah Chat ID Anda.

**C. Wajib: aktifkan bot Anda**

Buka bot yang baru Anda buat (cari username-nya), lalu tekan **Start**. Jika langkah ini terlewat, Telegram menolak pengiriman dengan pesan `chat not found`.

**D. Jika ingin notifikasi masuk ke grup keluarga**

1. Buat grup di Telegram, lalu tambahkan bot Anda sebagai anggota.
2. Kirim satu pesan apa saja di grup.
3. Buka alamat ini di browser (ganti `TOKEN_ANDA`): `https://api.telegram.org/botTOKEN_ANDA/getUpdates`
4. Cari bagian `"chat":{"id":-100...` dan salin angkanya **termasuk tanda minus**. Itu Chat ID grup.

## 6. Instalasi Python dan program di VS Code

**A. Pasang Python**

1. Unduh Python **3.10 atau 3.11** dari python.org (versi 3.9 sampai 3.11 didukung).
2. Saat memasang di Windows, **centang "Add Python to PATH"** di layar pertama.
3. Cek di terminal: `python --version` (di Mac/Linux bisa `python3 --version`).

**B. Pasang VS Code dan buka proyek**

1. Pasang Visual Studio Code dari code.visualstudio.com, lalu pasang ekstensi **Python** (dari Microsoft).
2. Salin folder `smart-fall-detection` ke komputer Anda.
3. Di VS Code: **File > Open Folder**, pilih folder `smart-fall-detection`.
4. Buka terminal: menu **Terminal > New Terminal**.

**C. Buat lingkungan virtual dan pasang library**

Windows:
```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

Mac/Linux:
```
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Jika di Windows muncul pesan bahwa skrip dilarang berjalan, jalankan `Set-ExecutionPolicy -Scope Process Bypass` di terminal yang sama, lalu ulangi perintah `activate`.

Proses pemasangan bisa memakan beberapa menit karena MediaPipe berukuran besar. Terminal yang sudah aktif menampilkan `(.venv)` di awal baris. Jika VS Code menanyakan interpreter Python, pilih yang berada di folder `.venv`.

## 7. Mengisi file .env

1. Salin `.env.example` menjadi `.env`.
   - Windows: `copy .env.example .env`
   - Mac/Linux: `cp .env.example .env`
2. Buka `.env` di VS Code dan isi:

```
VIDEO_SOURCE=rtsp://admin:password@192.168.1.50:554/stream1
TELEGRAM_BOT_TOKEN=TOKEN_BOT_DARI_BOTFATHER
TELEGRAM_CHAT_ID=123456789
NAMA_LOKASI=Ruang Tengah
```

Pilihan untuk `VIDEO_SOURCE`:

| Kebutuhan | Isi |
|---|---|
| CCTV RTSP (utama) | `rtsp://admin:password@192.168.1.50:554/stream1` |
| Webcam laptop (cadangan/tes) | `0` (coba `1` atau `2` untuk webcam USB tambahan) |
| File video (simulasi demo) | `contoh_jatuh.mp4` (taruh file di folder proyek) |

Belum punya Telegram? Biarkan `TELEGRAM_BOT_TOKEN` dan `TELEGRAM_CHAT_ID` apa adanya. Program tetap berjalan dalam **mode simulasi**: deteksi, tampilan layar, dan foto bukti tetap bekerja, hanya pesan yang tidak dikirim (isinya ditulis di terminal).

## 8. Menjalankan program

**Langkah 1: tes kamera**

```
python test_kamera.py
```

Skrip ini membuka sumber video, menampilkan resolusi dan FPS, lalu mengukur kestabilan gambar selama 15 detik. Jika hasilnya `SUMBER VIDEO SIAP DIPAKAI`, lanjut ke langkah 2. Untuk mencoba sumber lain tanpa mengubah `.env`:

```
python test_kamera.py --sumber 0
python test_kamera.py --sumber "rtsp://admin:password@192.168.1.50:554/stream1"
```

**Langkah 2: jalankan sistem**

```
python main.py
```

Jendela video akan terbuka. Di terminal akan tampil catatan kejadian. Jika Telegram sudah diisi, program mengecek token otomatis dan menulis `Koneksi Telegram OK`.

**Langkah 3: uji notifikasi**

Tekan `T` pada jendela video untuk mengirim pesan uji, atau `F` untuk mensimulasikan kejadian jatuh lengkap dengan foto. Cek HP Anda.

> Penggunaan pertama: biarkan `MODEL_COMPLEXITY` pada nilai 1 (bawaan). Nilai 0 dan 2 mengunduh model tambahan dari internet saat pertama dipakai.

## 9. Arti tampilan layar dan tombol

**Panel atas** berubah warna sesuai status dan menampilkan: status, hitung mundur validasi, FPS, status kamera (`TERHUBUNG` atau `MENYAMBUNG ULANG`), dan status Telegram (`AKTIF` atau `SIMULASI`).

**Pada tubuh**: rangka sendi (garis dan titik), kotak tubuh berwarna sesuai status, dan garis kuning dari bahu ke pinggul (garis tengah tubuh).

**Baris bawah** menampilkan angka teknis untuk membantu kalibrasi:

- `Sudut`: kemiringan badan dari tegak lurus. 0 = tegak, 90 = mendatar.
- `Rasio L/T`: lebar dibanding tinggi kotak tubuh. Di atas 1 berarti kotak lebih lebar daripada tinggi.
- `Turun`: seberapa cepat badan turun (dalam satuan tinggi tubuh). Dibandingkan dengan `AMBANG_PENURUNAN`.
- `Gerak`: kecepatan gerak sendi. Dibandingkan dengan `AMBANG_GERAK`.

| Tombol | Fungsi |
|---|---|
| `Q` atau `Esc` | Keluar |
| `R` | Reset status ke AMAN |
| `F` | Simulasi kejadian jatuh (tes notifikasi) |
| `K` | Tampil/sembunyikan rangka sendi |
| `T` | Kirim pesan uji ke Telegram |

Jika kamera terputus, jendela menampilkan `MENUNGGU GAMBAR DARI KAMERA` dan program menyambung ulang sendiri setiap beberapa detik. Anda tidak perlu menjalankan ulang.

## 10. Kalibrasi sensitivitas

Semua angka ada di `config.py` bagian "PARAMETER KALIBRASI DETEKSI", lengkap dengan penjelasan. **Nilai bawaan adalah titik awal yang masuk akal, bukan hasil pengujian pada data nyata.** Setiap ruangan, kamera, dan posisi berbeda, jadi uji dan sesuaikan.

Cara menguji: minta relawan yang sehat melakukan gerakan di atas **matras tebal**, lalu catat apakah hasilnya sesuai. Lakukan setiap gerakan beberapa kali.

| Gejala | Yang perlu diubah di `config.py` |
|---|---|
| Jatuh sungguhan tidak terdeteksi | Turunkan `AMBANG_PENURUNAN` (misalnya 0.30 menjadi 0.22). Pastikan juga baris `Sudut` bisa melewati `SUDUT_HORIZONTAL` saat terbaring |
| Duduk cepat atau membungkuk dianggap jatuh | Naikkan `AMBANG_PENURUNAN` (misalnya 0.35 sampai 0.40) dan/atau `SUDUT_HORIZONTAL` (misalnya 60) |
| Peringatan terlalu cepat atau terlalu lambat | Ubah `DURASI_TIMER_DIAM` (atau di `.env`) |
| Orang yang bergerak di lantai tetap cepat menjadi JATUH | Turunkan `AMBANG_GERAK` (misalnya 0.18) |
| Orang yang diam tapi sedikit bergetar dianggap bergerak | Naikkan `AMBANG_GERAK` (misalnya 0.35) |
| Rangka sering hilang atau melompat | Perbaiki pencahayaan, atau naikkan `MODEL_COMPLEXITY` ke 2 (lebih berat) |
| Tampilan terasa lag | Perkecil `LEBAR_FRAME` (misalnya 480), atau `MODEL_COMPLEXITY` ke 0, atau pakai sub stream kamera |
| Notifikasi terlalu sering/jarang | Ubah `COOLDOWN_NOTIFIKASI` |

Tips: saat berlatih, perhatikan angka `Turun` di baris bawah. Catat nilai tertingginya ketika relawan jatuh ke matras dan ketika duduk cepat. Tetapkan `AMBANG_PENURUNAN` di antara keduanya.

## 11. Checklist persiapan demo

**Sehari sebelumnya**

- [ ] Python dan semua library terpasang, `python main.py` pernah berjalan sampai jendela terbuka.
- [ ] Bot Telegram sudah dibuat, Anda sudah menekan **Start** pada bot, dan tombol `T` berhasil mengirim pesan uji ke HP.
- [ ] CCTV terpasang di sudut dengan tinggi dan sudut yang benar, auto-tracking **mati**.
- [ ] Alamat RTSP sudah dites di VLC dan di `python test_kamera.py`.
- [ ] Kalibrasi dilakukan di ruangan demo dengan gerakan: jatuh ke matras, duduk cepat, membungkuk, rebahan pelan, berjalan.
- [ ] Siapkan **file video cadangan** (rekaman gerakan jatuh ke matras) dan set `VIDEO_SOURCE=namafile.mp4` untuk dicoba.
- [ ] Laptop terhubung ke charger, mode hemat daya dimatikan.

**Hari H**

- [ ] Nyalakan CCTV dan router lebih awal. Tunggu kamera tersambung stabil.
- [ ] Jalankan `python test_kamera.py`, pastikan hasilnya siap.
- [ ] Tutup aplikasi lain yang memakai kamera atau CPU (Zoom, browser berat).
- [ ] Pastikan HP penerima tidak dalam mode senyap dan notifikasi Telegram aktif.
- [ ] Jalankan `python main.py`, tekan `F` sekali untuk memastikan foto dan pesan masuk, lalu `R` untuk reset.
- [ ] Pastikan relawan memakai matras tebal dan jatuh secara terkontrol. **Jangan pernah meminta lansia sungguhan mensimulasikan jatuh.**
- [ ] Rencana cadangan: jika Wi-Fi bermasalah, ganti ke webcam (`0`) atau file video. Jika internet bermasalah, program tetap menampilkan deteksi dan menyimpan foto di `captures/`.

**Urutan demo yang disarankan**

1. Berjalan dan duduk biasa: status tetap hijau.
2. Membungkuk dan duduk cepat: tidak memicu peringatan.
3. Jatuh ke matras lalu diam: kuning dengan hitung mundur, lalu merah, lalu notifikasi masuk ke HP.
4. Jatuh ke matras lalu bangun sebelum 5 detik: peringatan batal otomatis.

## 12. Pemecahan masalah

| Masalah | Penyebab dan solusi |
|---|---|
| `python` tidak dikenali | Python belum masuk PATH. Pasang ulang dan centang "Add Python to PATH" |
| Gagal pasang MediaPipe | Periksa versi Python (pakai 3.9 sampai 3.11) dan koneksi internet. Pastikan memakai `pip` dari lingkungan `.venv` |
| `Sumber video tidak bisa dibuka` | URL RTSP salah, kamera beda jaringan, atau RTSP belum aktif. Tes dulu di VLC |
| Gambar RTSP pecah atau putus-putus | Sinyal Wi-Fi lemah. Dekatkan kamera ke router atau pakai sub stream |
| Webcam tidak terbuka | Sedang dipakai aplikasi lain, atau coba `VIDEO_SOURCE=1` |
| Pesan Telegram `chat not found` | Belum menekan Start pada bot, atau Chat ID salah |
| Pesan Telegram `Unauthorized` (401) | Token salah. Salin ulang dari @BotFather |
| Tidak ada notifikasi padahal merah | Cek bagian kanan atas layar: jika tertulis `Telegram: SIMULASI`, token belum terbaca. Pastikan file bernama `.env` (bukan `.env.example` atau `.env.txt`) |
| Notifikasi hanya muncul sekali | Itu cooldown 30 detik. Jatuh yang berulang dalam jeda itu tetap difoto tapi pesan ditahan |
| Jendela tidak muncul / error GUI | Pasang ulang dengan `pip uninstall opencv-python-headless` lalu `pip install -r requirements.txt`. Jalankan di komputer yang punya layar |
| Orang tidak terdeteksi | Pastikan tubuh terlihat, ruangan terang, dan jarak tidak terlalu jauh (maksimal sekitar 5 meter) |

## Keterbatasan yang perlu diketahui

- **Parameter belum divalidasi pada data nyata.** Ambang bawaan adalah perkiraan awal. Tanpa kalibrasi dan pengujian di ruangan Anda, tingkat akurasi tidak bisa dijamin.
- **Sudut pandang memengaruhi hasil.** Jatuh searah garis pandang kamera (mendekati atau menjauhi kamera) lebih sulit dikenali karena badan terlihat memendek, bukan mendatar.
- **Hanya satu orang yang dianalisis.** Jika ada beberapa orang dalam gambar, MediaPipe memilih satu. Hasil bisa tertukar.
- **Terhalang perabot.** Jatuh di balik sofa atau meja bisa membuat rangka tidak terbaca.
- **Cahaya rendah atau mode inframerah malam** menurunkan ketepatan pembacaan rangka.
- **Bergantung pada jaringan.** Jika Wi-Fi kamera atau internet mati, tidak ada notifikasi masuk ke HP. Program menyimpan foto dan terus mencoba menyambung kamera, tetapi tidak menyimpan antrean pesan lama setelah koneksi pulih.
- **Privasi.** Video diproses di laptop Anda, tidak dikirim ke server pihak lain. Yang dikirim ke Telegram hanya satu foto dan teks saat ada kejadian. Beritahu penghuni rumah bahwa ruangan dipantau, dan simpan folder `captures/` dengan aman.
- **Bukan perangkat medis.** Jangan jadikan satu-satunya sarana pengawasan pada lansia yang berisiko tinggi.


## Mode Web Multi-Pengguna dan Deployment Online

Aplikasi web dapat dijalankan dengan `python run.py`, lalu buka `/akun` untuk membuat akun dan mengatur kamera/Telegram. Dashboard pemantauan tersedia di `/pantau`, sedangkan panduan dalam aplikasi tersedia di `/panduan`.

- Panduan pengguna: `PANDUAN_PENGGUNA.md`
- Panduan deployment GitHub + Render: `PANDUAN_DEPLOY.md`
- Ringkasan deployment: `DEPLOYMENT.md`
- Kebijakan keamanan: `SECURITY.md`

**Catatan cloud:** deployment menggunakan satu service dan SQLite pada persistent disk. Kamera HP pada jaringan privat tidak dapat diakses langsung dari cloud; siapkan VPN/relay atau edge agent terautentikasi terlebih dahulu. Jangan membuka port kamera ke internet. Aplikasi ini merupakan alat bantu, bukan pengganti pengawasan langsung.