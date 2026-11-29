# Pemantau Jatuh: mode web

## Pasang (sekali)
1. Salin SEMUA file dan folder dari paket ini ke folder proyek Anda (yang sudah berisi main.py, config.py, telegram_notifier.py).
2. `python patch_proyek.py`  (menambal 3 file Anda, membuat cadangan `*.bak_sebelum_web`, aman diulang)
3. `pip install -r requirements-web.txt`
4. Salin `.env.example` menjadi `.env`, isi token Telegram dan `WEB_TOKEN`.
5. `python run.py`, lalu buka http://localhost:8000

Bisa dibuka dari HP: isi `WEB_HOST=0.0.0.0` dan `WEB_TOKEN` minimal 10 karakter, buka `http://IP-KOMPUTER:8000`.
Lewat internet: pasang di belakang reverse proxy HTTPS (Caddy/nginx). Jangan buka port langsung ke internet.

## Pemakaian harian
- Banner atas: hijau AMAN, kuning memvalidasi, merah JATUH (berbunyi di browser), abu-abu TIDAK MEMANTAU.
  Abu-abu berarti kamera/mesin mati: jatuh tidak akan terdeteksi. Pengawas juga mengirim Telegram bila ini berlangsung > 60 detik.
- Telegram: /status /foto /riwayat /reset. Tombol di notifikasi: Sudah ditangani, Alarm salah.
- Riwayat: nilai tiap alarm Benar atau Salah. Jatuh nyata yang lolos: tombol "Catat jatuh yang terlewat".

## Urutan penyetelan yang disarankan
1. Tab Pengaturan, Kalibrasi 30 detik dengan gerakan normal, terapkan usulan.
2. Uji: "Simulasi jatuh", lalu jatuh sungguhan yang aman (ke kasur/matras) dan gerakan duduk cepat, membungkuk, mengambil barang.
3. Pakai beberapa minggu, nilai setiap alarm. Setelah >= 15 contoh benar dan >= 15 salah/hampir alarm: `python latih_verifier.py`.
4. Isi `VERIFIER_AMBANG` (saran dicetak skrip) bila ingin catatan "mungkin alarm palsu" di notifikasi. Notifikasi tidak pernah diblokir.

## Jalan otomatis saat komputer menyala
Linux: `deploy/deteksi-jatuh.service`. Windows: pintasan `deploy/mulai_windows.bat` di folder Startup.

## Pengujian
`pip install pytest httpx` lalu `python -m pytest tests` (31 tes, tanpa kamera dan tanpa mediapipe).

## Batasan
- Rule-based: akurasinya bergantung ruangan dan sudut kamera. Tidak ada bukti ia lebih baik dari manusia yang mengawasi.
- Alat bantu, bukan alat medis dan bukan pengganti pengawasan langsung.
- Tidak ada deteksi jatuh di luar bidang pandang kamera.
