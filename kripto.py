"""kripto.py: enkripsi kredensial pengguna (token Telegram, kata sandi kamera, Chat ID) saat disimpan di database.

Fernet (AES-128-CBC + HMAC-SHA256). Setiap nilai diikat ke (user_id, nama kolom) di dalam plaintext, sehingga
ciphertext yang dipindahkan ke baris/kolom lain (mis. lewat penyuntingan database) ditolak saat didekripsi.
Kunci: variabel KUNCI_ENKRIPSI di .env, atau dibuat otomatis di data/kunci.key (izin hanya pemilik).
"""
import base64
import logging
import os
import stat
import subprocess
from pathlib import Path
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken

log = logging.getLogger("kripto")


class Kripto:
    def __init__(self, kunci: bytes):
        self._f = Fernet(kunci)

    @staticmethod
    def kunci_baru() -> bytes:
        return Fernet.generate_key()

    def enkripsi(self, user_id: int, kolom: str, nilai: Optional[str]) -> Optional[str]:
        if nilai is None or nilai == "":
            return None
        data = f"{int(user_id)}\x1f{kolom}\x1f{nilai}".encode("utf-8")
        return self._f.encrypt(data).decode("ascii")

    def dekripsi(self, user_id: int, kolom: str, token: Optional[str]) -> Optional[str]:
        """Return plaintext, atau None bila kosong/rusak/tidak cocok dengan (user_id, kolom)."""
        if not token:
            return None
        try:
            mentah = self._f.decrypt(token.encode("ascii")).decode("utf-8")
        except (InvalidToken, ValueError, UnicodeError):
            log.error("Kredensial pengguna %s kolom %s tidak bisa didekripsi (kunci berubah atau data rusak).",
                      user_id, kolom)
            return None
        bagian = mentah.split("\x1f", 2)
        if len(bagian) != 3 or bagian[0] != str(int(user_id)) or bagian[1] != kolom:
            log.error("Kredensial pengguna %s kolom %s tidak cocok dengan pemiliknya (ditolak).", user_id, kolom)
            return None
        return bagian[2]


def _batasi_izin(path: Path) -> None:
    """Batasi file kunci hanya untuk pemilik (best effort)."""
    try:
        if os.name == "nt":
            pengguna = os.environ.get("USERNAME")
            if pengguna:
                subprocess.run(["icacls", str(path), "/inheritance:r", "/grant:r", f"{pengguna}:F"],
                               capture_output=True, timeout=10, check=False)
        else:
            os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    except Exception:  # noqa: BLE001
        log.warning("Tidak bisa membatasi izin file kunci %s. Batasi aksesnya secara manual.", path)


def _kunci_valid(teks: str) -> Optional[bytes]:
    try:
        k = teks.strip().encode("ascii")
        if len(base64.urlsafe_b64decode(k)) == 32:
            return k
    except Exception:  # noqa: BLE001
        pass
    return None


def muat_kripto(kunci_env: str = "", file_kunci: Optional[Path] = None) -> Kripto:
    """KUNCI_ENKRIPSI dari .env bila ada; selain itu baca/buat file kunci."""
    if kunci_env:
        k = _kunci_valid(kunci_env)
        if k is None:
            raise RuntimeError("KUNCI_ENKRIPSI tidak valid. Buat yang baru dengan: "
                               "python -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\"")
        return Kripto(k)
    if file_kunci is None:
        raise RuntimeError("Tidak ada KUNCI_ENKRIPSI dan lokasi file kunci tidak ditentukan.")
    file_kunci = Path(file_kunci)
    if file_kunci.is_file():
        k = _kunci_valid(file_kunci.read_text(encoding="ascii"))
        if k is None:
            raise RuntimeError(f"File kunci {file_kunci} rusak. Pulihkan dari cadangan; jangan dibuat ulang "
                               "karena kredensial tersimpan tidak akan bisa dibaca.")
        return Kripto(k)
    os.makedirs(file_kunci.parent, exist_ok=True)
    k = Kripto.kunci_baru()
    fd = os.open(str(file_kunci), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(k)
    _batasi_izin(file_kunci)
    log.warning("Kunci enkripsi baru dibuat di %s. CADANGKAN file ini: tanpanya token Telegram dan kata sandi "
                "kamera yang tersimpan tidak bisa dibaca lagi.", file_kunci)
    return Kripto(k)
