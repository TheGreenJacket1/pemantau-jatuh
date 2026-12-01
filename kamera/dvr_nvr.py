"""Pembantu format stream DVR dan NVR lintas merek melalui RTSP atau ONVIF."""
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from kamera.keamanan import validasi_host_port, validasi_url_rtsp
from kamera.model import pisah_kredensial_url


MEREK_DVR: List[Dict[str, Any]] = [
    {
        "id": "generik",
        "nama": "Generik / Kustom",
        "port_bawaan": 554,
        "pola_main": "/stream{ch}",
        "pola_sub": "/stream{ch}",
        "catatan": "Gunakan jika Anda sudah mengetahui path RTSP perangkat.",
    },
    {
        "id": "hikvision",
        "nama": "Hikvision / HiLook",
        "port_bawaan": 554,
        "pola_main": "/Streaming/Channels/{ch}01",
        "pola_sub": "/Streaming/Channels/{ch}02",
        "catatan": "Channel 1 sub-stream biasanya /Streaming/Channels/102.",
    },
    {
        "id": "dahua",
        "nama": "Dahua / Imou / Amcrest",
        "port_bawaan": 554,
        "pola_main": "/cam/realmonitor?channel={ch}&subtype=0",
        "pola_sub": "/cam/realmonitor?channel={ch}&subtype=1",
        "catatan": "Subtype 0 untuk utama, subtype 1 untuk sub-stream ringan.",
    },
    {
        "id": "uniview",
        "nama": "Uniview (UNV)",
        "port_bawaan": 554,
        "pola_main": "/unicast/c{ch}/s0/live",
        "pola_sub": "/unicast/c{ch}/s1/live",
        "catatan": "s0 untuk main-stream, s1 untuk sub-stream.",
    },
    {
        "id": "reolink",
        "nama": "Reolink",
        "port_bawaan": 554,
        "pola_main": "/h264Preview_{ch:02d}_main",
        "pola_sub": "/h264Preview_{ch:02d}_sub",
        "catatan": "Channel diformat dua digit, misal h264Preview_01_sub.",
    },
    {
        "id": "tplink",
        "nama": "TP-Link Vigi / Tapo",
        "port_bawaan": 554,
        "pola_main": "/stream1",
        "pola_sub": "/stream2",
        "catatan": "stream1 resolusi utama, stream2 sub-stream.",
    },
    {
        "id": "axis",
        "nama": "Axis",
        "port_bawaan": 554,
        "pola_main": "/axis-media/media.amp?camera={ch}",
        "pola_sub": "/axis-media/media.amp?camera={ch}&resolution=640x480",
        "catatan": "Mendukung parameter camera=channel.",
    },
    {
        "id": "xiongmai",
        "nama": "XiongMai / XMeye / NetSurveillance",
        "port_bawaan": 554,
        "pola_main": "/user={user_enc}&password={pass_enc}&channel={ch}&stream=0.sdp",
        "pola_sub": "/user={user_enc}&password={pass_enc}&channel={ch}&stream=1.sdp",
        "catatan": "Sebagian DVR memakai parameter kredensial di path; pastikan memakai jaringan lokal privat.",
    },
]

_PETA_MEREK = {m["id"]: m for m in MEREK_DVR}


def daftar_preset_dvr() -> List[Dict[str, Any]]:
    return [dict(m) for m in MEREK_DVR]


def rakit_url_dvr_rtsp(
    host: str,
    port: Optional[int] = None,
    *,
    merek: str = "generik",
    channel: int = 1,
    substream: int = 2,
    path_kustom: str = "",
    user: str = "",
    sandi: str = "",
    kebijakan=None,
) -> str:
    """Bangun URL RTSP DVR/NVR yang aman (tanpa menyematkan password ke URL dasar kecuali wajib oleh preset)."""
    ch = max(1, min(256, int(channel or 1)))
    sub = 1 if int(substream or 2) == 1 else 2
    preset = _PETA_MEREK.get((merek or "generik").lower(), _PETA_MEREK["generik"])
    port_pakai = int(port or preset["port_bawaan"] or 554)

    if path_kustom and path_kustom.strip():
        p = path_kustom.strip()
        if not p.startswith("/"):
            p = "/" + p
    else:
        pola = preset["pola_main"] if sub == 1 else preset["pola_sub"]
        p = pola.format(
            ch=ch,
            user_enc=quote(user or "", safe=""),
            pass_enc=quote(sandi or "", safe=""),
        )

    alamat = validasi_host_port(host, port_pakai, "rtsp", p, kebijakan=kebijakan)
    return alamat.url_bersih


def bangun_url_dvr_tersimpan(
    url_atau_host: str,
    port: Optional[int] = None,
    *,
    merek: str = "generik",
    channel: int = 1,
    substream: int = 2,
    path_kustom: str = "",
    kebijakan=None,
) -> str:
    """Bangun URL bersih tanpa kredensial untuk disimpan di database konfigurasi."""
    teks = (url_atau_host or "").strip()
    if teks.lower().startswith(("rtsp://", "rtsps://")):
        bersih, _, _ = pisah_kredensial_url(teks)
        return validasi_url_rtsp(bersih, kebijakan=kebijakan).url_bersih
    if merek == "xiongmai" and not path_kustom:
        ch = max(1, min(256, int(channel or 1)))
        sub = 0 if int(substream or 2) == 1 else 1
        alamat = validasi_host_port(
            teks,
            int(port or 554),
            "rtsp",
            f"/ch{ch}/stream{sub}",
            kebijakan=kebijakan,
        )
        return alamat.url_bersih
    return rakit_url_dvr_rtsp(
        teks,
        port=port,
        merek=merek,
        channel=channel,
        substream=substream,
        path_kustom=path_kustom,
        kebijakan=kebijakan,
    )
