from collections import Counter
from html.parser import HTMLParser
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class IDParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = []

    def handle_starttag(self, tag, attrs):
        value = dict(attrs).get("id")
        if value:
            self.ids.append(value)


def test_pengaturan_kamera_ada_di_kedua_tema():
    for relative in ("web/akun.html", "web_ramah/akun.html"):
        html = (ROOT / relative).read_text(encoding="utf-8")
        parser = IDParser()
        parser.feed(html)

        assert not [key for key, count in Counter(parser.ids).items() if count > 1]
        assert '/aset/kamera-ui.css' in html
        assert '/aset/kamera-ui.js' in html
        for source_type in ("http", "rtsp", "onvif", "usb", "dvr_nvr"):
            assert f'value="{source_type}"' in html
        for control in (
            "camera-usb-device",
            "camera-onvif-scan",
            "camera-onvif-profiles",
            "camera-dvr-channel",
            "camera-test",
            "camera-connect",
            "camera-disconnect",
            "camera-delete",
            "camera-status",
            "camera-preview",
        ):
            assert f'id="{control}"' in html


def test_pengaturan_kamera_memakai_endpoint_berautentikasi_yang_tersedia():
    js = (ROOT / "web/aset/kamera-ui.js").read_text(encoding="utf-8")
    for route in (
        "/api/akun/konfigurasi/kamera",
        "/api/akun/kamera/usb",
        "/api/akun/kamera/onvif/temukan",
        "/api/akun/kamera/onvif/profil",
        "/api/akun/kamera/uji",
        "/api/akun/kamera/status",
        "/api/akun/kamera/pratinjau.jpg",
        "/api/monitor/mulai",
        "/api/monitor/berhenti",
    ):
        assert route in js
    assert "X-Requested-With" in js
    assert "credentials:'same-origin'" in js


def test_asset_pengaturan_kamera_disajikan_oleh_aplikasi(klien):
    js = klien.get("/aset/kamera-ui.js")
    css = klien.get("/aset/kamera-ui.css")

    assert js.status_code == 200
    assert "camera-connect" in js.text
    assert css.status_code == 200
    assert "prefers-reduced-motion" in css.text

