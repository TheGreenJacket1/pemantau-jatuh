"""run.py: titik masuk mode web.  python run.py"""
import config  # harus paling awal

import logging
import logging.handlers
import os
import secrets
import sys

import uvicorn

import pengaturan
from database import DB


def siapkan_log() -> None:
    os.makedirs(config.FOLDER_DATA, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    akar = logging.getLogger()
    akar.setLevel(logging.INFO)
    for h in (logging.StreamHandler(),
              logging.handlers.RotatingFileHandler(config.FILE_LOG, maxBytes=2_000_000, backupCount=5,
                                                   encoding="utf-8")):
        h.setFormatter(fmt)
        akar.addHandler(h)
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)   # polling status tiap detik memenuhi log


def main() -> int:
    siapkan_log()
    log = logging.getLogger("run")
    lokal = config.WEB_HOST in ("127.0.0.1", "localhost", "::1")
    token = config.WEB_TOKEN
    if not token:
        token = secrets.token_urlsafe(9)
        if getattr(config, "ENABLE_LEGACY_MONITOR", True):
            print(f"[INFO] WEB_TOKEN kosong. Kata sandi sementara untuk sesi ini: {token}  (isi WEB_TOKEN di .env agar tetap)",
                  file=sys.stderr, flush=True)
            log.warning("WEB_TOKEN kosong; kata sandi sementara ditampilkan di konsol saja (tidak ditulis ke log file).")
    elif not lokal and len(token) < 10:
        log.error("WEB_TOKEN minimal 10 karakter bila WEB_HOST bukan 127.0.0.1. Server tidak dijalankan.")
        return 2

    from server import buat_app

    if getattr(config, "ENABLE_LEGACY_MONITOR", True):
        pengaturan.muat()
        from engine import MesinDeteksi          # import berat (mediapipe) setelah pemeriksaan di atas
        from pengawas import Pengawas
        from telegram_bot import BotTelegram

        db = DB(config.FILE_DB)
        try:
            from kamera.manager import buat_sumber_dari_env
            sumber_env = buat_sumber_dari_env(config.VIDEO_SOURCE)
        except Exception:  # noqa: BLE001
            sumber_env = None
        mesin = MesinDeteksi(db, video_source=sumber_env)
        app = buat_app(mesin, db, token, bot=BotTelegram(mesin, db, mesin.notifier),
                       pengawas=Pengawas(mesin, db, mesin.notifier))
    else:
        app = buat_app(None, None, token)
    alamat = "localhost" if lokal else config.WEB_HOST
    log.info("Dashboard: http://%s:%d", alamat, config.WEB_PORT)
    uvicorn.run(
        app,
        host=config.WEB_HOST,
        port=config.WEB_PORT,
        log_level="info",
        proxy_headers=True,
        forwarded_allow_ips=config.FORWARDED_ALLOW_IPS,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
