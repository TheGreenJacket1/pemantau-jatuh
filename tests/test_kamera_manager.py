"""Tes unit adapter kamera tanpa mengakses perangkat atau jaringan sungguhan."""
from types import SimpleNamespace

from kamera import manager, onvif


def test_normalisasi_webcam_usb_tidak_menyimpan_kredensial(monkeypatch):
    monkeypatch.setattr(manager, "usb_diizinkan", lambda: True)

    url, username, password, cfg = manager.normalisasi_input_simpan(
        {"jenis": "usb", "usb_index": 2, "usb_nama": "Webcam Uji"},
        sandi_lama="rahasia-lama",
    )

    assert url == "usb://2"
    assert username == ""
    assert password == ""
    assert cfg["jenis"] == "usb"
    assert cfg["usb_index"] == 2
    assert cfg["label_perangkat"] == "Webcam Uji"


def test_normalisasi_rtsp_memisahkan_kredensial_url(monkeypatch):
    alamat = SimpleNamespace(
        url_bersih="rtsp://192.168.1.20:554/live/main",
        host="192.168.1.20",
        port=554,
        path="/live/main",
    )
    monkeypatch.setattr(manager, "validasi_url_rtsp", lambda *args, **kwargs: alamat)

    url, username, password, cfg = manager.normalisasi_input_simpan(
        {"jenis": "rtsp", "url": "rtsp://kamera:p%40ss%3Aword@192.168.1.20/live/main"}
    )

    assert url == alamat.url_bersih
    assert username == "kamera"
    assert password == "p@ss:word"
    assert "p@ss" not in str(cfg)
    assert cfg["rtsp_transport"] == "tcp"


def test_normalisasi_onvif_mengambil_uri_dari_profil(monkeypatch):
    alamat = SimpleNamespace(
        url_bersih="http://192.168.1.30/onvif/device_service",
        host="192.168.1.30",
        port=80,
        path="/onvif/device_service",
    )
    monkeypatch.setattr(manager, "validasi_url_onvif", lambda *args, **kwargs: alamat)
    monkeypatch.setattr(manager, "validasi_url_rtsp", lambda url, **kwargs: SimpleNamespace(url_bersih=url))
    monkeypatch.setattr(
        manager,
        "ambil_info_dan_profil_onvif",
        lambda *args, **kwargs: {
            "perangkat": {"produsen": "Kamera Uji", "model": "M1"},
            "profil": [{"token": "profile-main", "nama": "Main", "rtsp_uri": "rtsp://192.168.1.30/main"}],
        },
    )

    url, username, password, cfg = manager.normalisasi_input_simpan(
        {
            "jenis": "onvif",
            "onvif_xaddr": alamat.url_bersih,
            "onvif_profile_token": "profile-main",
            "username": "operator",
            "password": "uji-sandi",
        }
    )

    assert url == "rtsp://192.168.1.30/main"
    assert username == "operator"
    assert password == "uji-sandi"
    assert cfg["onvif_profile_token"] == "profile-main"
    assert cfg["onvif_profile_nama"] == "Main"
    assert cfg["label_perangkat"] == "Kamera Uji M1"


def test_factory_rtsp_menggunakan_adapter_dengan_transport_yang_dipilih(monkeypatch):
    dibuat = {}

    class FakeRTSP:
        def __init__(self, *args, **kwargs):
            dibuat["args"] = args
            dibuat["kwargs"] = kwargs

    monkeypatch.setattr(manager, "AdapterRTSP", FakeRTSP)

    source = manager.buat_sumber_kamera(
        {"jenis": "rtsp", "url": "rtsp://192.168.1.20/live", "rtsp_transport": "udp"},
        user="operator",
        sandi="rahasia",
    )

    assert isinstance(source, FakeRTSP)
    assert dibuat["args"][0] == "rtsp://192.168.1.20/live"
    assert dibuat["kwargs"]["transport"] == "udp"
    assert dibuat["kwargs"]["user"] == "operator"
    assert dibuat["kwargs"]["sandi"] == "rahasia"


def test_factory_usb_memakai_indeks_webcam_yang_dipilih(monkeypatch):
    dibuat = {}

    class FakeUSB:
        def __init__(self, **kwargs):
            dibuat.update(kwargs)

    monkeypatch.setattr(manager, "usb_diizinkan", lambda: True)
    monkeypatch.setattr(manager, "AdapterUSB", FakeUSB)

    source = manager.buat_sumber_kamera({"jenis": "usb", "usb_index": 3, "usb_nama": "Webcam Uji"})

    assert isinstance(source, FakeUSB)
    assert dibuat["usb_index"] == 3
    assert dibuat["usb_nama"] == "Webcam Uji"


def test_factory_http_meneruskan_mode_dan_timeout(monkeypatch):
    dibuat = {}

    class FakeHTTP:
        def __init__(self, *args, **kwargs):
            dibuat["args"] = args
            dibuat["kwargs"] = kwargs

    alamat = SimpleNamespace(url_bersih="http://192.168.1.20:8080/video")
    monkeypatch.setattr(manager, "_apakah_url_ip_webcam_dasar", lambda url: False)
    monkeypatch.setattr(manager, "validasi_url_http", lambda *args, **kwargs: alamat)
    monkeypatch.setattr(manager, "AdapterHTTP", FakeHTTP)

    source = manager.buat_sumber_kamera(
        {"jenis": "http", "url": alamat.url_bersih, "http_mode": "mjpeg", "timeout_koneksi": 12},
        user="operator",
        sandi="rahasia",
    )

    assert isinstance(source, FakeHTTP)
    assert dibuat["args"][0] == alamat.url_bersih
    assert dibuat["kwargs"]["http_mode"] == "mjpeg"
    assert dibuat["kwargs"]["timeout_koneksi"] == 12
    assert dibuat["kwargs"]["user"] == "operator"
    assert dibuat["kwargs"]["sandi"] == "rahasia"


def test_parser_discovery_onvif_membaca_xaddr_dan_nama(monkeypatch):
    monkeypatch.setattr(
        onvif,
        "validasi_url_onvif",
        lambda url, **kwargs: SimpleNamespace(url_bersih=url, host="192.168.1.40", port=80),
    )
    xml = b'''<Envelope xmlns="http://www.w3.org/2003/05/soap-envelope">
      <Body><ProbeMatches><ProbeMatch>
        <XAddrs>http://192.168.1.40/onvif/device_service</XAddrs>
        <Scopes>onvif://www.onvif.org/name/Pintu%20Utama onvif://www.onvif.org/hardware/ModelX</Scopes>
      </ProbeMatch></ProbeMatches></Body></Envelope>'''

    hasil = onvif._parse_probe_matches(xml, "192.168.1.40", None)

    assert len(hasil) == 1
    assert hasil[0]["xaddr"] == "http://192.168.1.40/onvif/device_service"
    assert hasil[0]["host"] == "192.168.1.40"
    assert hasil[0]["nama"] == "Pintu Utama"

