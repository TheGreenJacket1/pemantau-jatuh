"""Penemuan (WS-Discovery) dan klien ONVIF SOAP aman untuk CCTV, IP Camera, dan NVR."""
import base64
from datetime import datetime, timedelta, timezone
import hashlib
import ipaddress
import logging
import os
import socket
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote, urlsplit
import uuid

import defusedxml.ElementTree as ET
import requests
from requests.auth import HTTPDigestAuth

from kamera.dasar import GalatKameraTerstruktur
from kamera.keamanan import validasi_url_onvif, validasi_url_rtsp
from kamera.model import (
    STATUS_AUTENTIKASI_GAGAL,
    STATUS_KONEKSI_TERPUTUS,
    STATUS_PERANGKAT_TIDAK_DITEMUKAN,
    pisah_kredensial_url,
    sensor_teks,
)
import keamanan_url

log = logging.getLogger("kamera.onvif")

NS_SOAP12 = "http://www.w3.org/2003/05/soap-envelope"
NS_SOAP11 = "http://schemas.xmlsoap.org/soap/envelope/"
NS_TDS = "http://www.onvif.org/ver10/device/wsdl"
NS_TRT = "http://www.onvif.org/ver10/media/wsdl"
NS_TR2 = "http://www.onvif.org/ver20/media/wsdl"
NS_TT = "http://www.onvif.org/ver10/schema"
NS_WSSE = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd"
NS_WSU = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd"
NS_WSA = "http://schemas.xmlsoap.org/ws/2004/08/addressing"
NS_WSD = "http://schemas.xmlsoap.org/ws/2005/04/discovery"

MULTICAST_ADDR = "239.255.255.250"
MULTICAST_PORT = 3702


def _xml_escape(teks: str) -> str:
    return (
        str(teks)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )


def _tag_lokal(elem) -> str:
    tag = elem.tag or ""
    return tag.split("}", 1)[1] if "}" in tag else tag


def _cari_semua(root, nama_lokal: str) -> list:
    return [e for e in root.iter() if _tag_lokal(e) == nama_lokal]


def _cari_pertama(root, nama_lokal: str):
    for e in root.iter():
        if _tag_lokal(e) == nama_lokal:
            return e
    return None


def _teks_anak(elem, nama_lokal: str) -> str:
    if elem is None:
        return ""
    for e in elem:
        if _tag_lokal(e) == nama_lokal:
            return (e.text or "").strip()
    return ""


def _teks_dalam(elem, nama_lokal: str) -> str:
    if elem is None:
        return ""
    f = _cari_pertama(elem, nama_lokal)
    return (f.text or "").strip() if f is not None else ""


def _ip_lokal_privat() -> List[str]:
    ips = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET, socket.SOCK_DGRAM):
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private and not ip.is_loopback and not ip.is_link_local:
                ips.add(str(ip))
    except OSError:
        pass
    sock = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect(("192.0.2.1", 9))
        ip = ipaddress.ip_address(sock.getsockname()[0])
        if ip.is_private:
            ips.add(str(ip))
    except OSError:
        pass
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
    return sorted(ips)


def _probe_wsd_xml(msg_id: str, tipe: str = "dn:NetworkVideoTransmitter") -> bytes:
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<e:Envelope xmlns:e="{NS_SOAP12}" xmlns:w="{NS_WSA}" '
        f'xmlns:d="{NS_WSD}" xmlns:dn="http://www.onvif.org/ver10/network/wsdl">'
        "<e:Header>"
        f"<w:MessageID>uuid:{_xml_escape(msg_id)}</w:MessageID>"
        "<w:To>urn:schemas-xmlsoap-org:ws:2005:04:discovery</w:To>"
        "<w:Action>http://schemas.xmlsoap.org/ws/2005/04/discovery/Probe</w:Action>"
        "</e:Header>"
        "<e:Body>"
        f"<d:Probe><d:Types>{_xml_escape(tipe)}</d:Types></d:Probe>"
        "</e:Body>"
        "</e:Envelope>"
    )
    return xml.encode("utf-8")


def _parse_scopes_onvif(scopes_teks: str) -> Dict[str, str]:
    nama = ""
    hardware = ""
    lokasi = ""
    for token in (scopes_teks or "").split():
        rendah = token.lower()
        if "onvif://www.onvif.org/name/" in rendah:
            nama = unquote(token.split("/name/", 1)[1]).strip()
        elif "onvif://www.onvif.org/hardware/" in rendah:
            hardware = unquote(token.split("/hardware/", 1)[1]).strip()
        elif "onvif://www.onvif.org/location/" in rendah:
            lokasi = unquote(token.split("/location/", 1)[1]).strip()
    return {"nama": nama, "hardware": hardware, "lokasi": lokasi}


def _parse_probe_matches(data: bytes, pengirim_ip: str, kebijakan: Optional[keamanan_url.KebijakanURL]) -> List[Dict[str, Any]]:
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return []
    hasil: List[Dict[str, Any]] = []
    for match in _cari_semua(root, "ProbeMatch"):
        xaddrs_raw = _teks_dalam(match, "XAddrs")
        scopes_raw = _teks_dalam(match, "Scopes")
        info_scope = _parse_scopes_onvif(scopes_raw)
        for cand in xaddrs_raw.split():
            try:
                alamat = validasi_url_onvif(cand, kebijakan=kebijakan)
            except keamanan_url.URLTidakAman:
                continue
            hasil.append({
                "xaddr": alamat.url_bersih,
                "host": alamat.host,
                "port": alamat.port,
                "ip_pengirim": pengirim_ip,
                "nama": info_scope["nama"] or info_scope["hardware"] or f"Perangkat ONVIF ({alamat.host})",
                "hardware": info_scope["hardware"],
                "lokasi": info_scope["lokasi"],
            })
    return hasil


def temukan_perangkat_onvif(
    timeout: float = 2.5,
    kebijakan: Optional[keamanan_url.KebijakanURL] = None,
) -> List[Dict[str, Any]]:
    """Temukan perangkat ONVIF di jaringan lokal menggunakan WS-Discovery UDP multicast."""
    keb = kebijakan or keamanan_url.kebijakan_saat_ini()
    if not keb.izinkan_privat and not keb.cidr_izin:
        return []

    bind_ips = _ip_lokal_privat() or ["0.0.0.0"]
    ditemukan: Dict[str, Dict[str, Any]] = {}
    t_akhir = time.monotonic() + max(0.8, min(8.0, float(timeout)))

    sockets: List[socket.socket] = []
    try:
        for ip_lokal in bind_ips:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
                if ip_lokal != "0.0.0.0":
                    sock.bind((ip_lokal, 0))
                    try:
                        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(ip_lokal))
                    except OSError:
                        pass
                else:
                    sock.bind(("", 0))
                sock.settimeout(0.25)
                for tipe in ("dn:NetworkVideoTransmitter", "tds:Device"):
                    payload = _probe_wsd_xml(str(uuid.uuid4()), tipe=tipe)
                    sock.sendto(payload, (MULTICAST_ADDR, MULTICAST_PORT))
                sockets.append(sock)
            except OSError:
                sock.close()

        while time.monotonic() < t_akhir and sockets:
            for sock in list(sockets):
                if time.monotonic() >= t_akhir:
                    break
                try:
                    data, addr = sock.recvfrom(65535)
                except socket.timeout:
                    continue
                except OSError:
                    continue
                for item in _parse_probe_matches(data, addr[0], keb):
                    ditemukan[item["xaddr"]] = item
    finally:
        for sock in sockets:
            try:
                sock.close()
            except OSError:
                pass

    return sorted(ditemukan.values(), key=lambda x: (x["host"], x["port"]))


def _ws_security_header(user: str, sandi: str, offset_detik: float = 0.0) -> str:
    if not user and not sandi:
        return ""
    nonce_bytes = os.urandom(16)
    created = (datetime.now(timezone.utc) + timedelta(seconds=offset_detik)).strftime("%Y-%m-%dT%H:%M:%SZ")
    sha1 = hashlib.sha1()
    sha1.update(nonce_bytes)
    sha1.update(created.encode("utf-8"))
    sha1.update((sandi or "").encode("utf-8"))
    digest_b64 = base64.b64encode(sha1.digest()).decode("ascii")
    nonce_b64 = base64.b64encode(nonce_bytes).decode("ascii")
    return (
        "<s:Header>"
        f'<wsse:Security s:mustUnderstand="1" xmlns:wsse="{NS_WSSE}" xmlns:wsu="{NS_WSU}">'
        "<wsse:UsernameToken>"
        f"<wsse:Username>{_xml_escape(user)}</wsse:Username>"
        '<wsse:Password Type="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0#PasswordDigest">'
        f"{_xml_escape(digest_b64)}</wsse:Password>"
        '<wsse:Nonce EncodingType="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-base64-soap-message-security#Base64Binary">'
        f"{_xml_escape(nonce_b64)}</wsse:Nonce>"
        f"<wsu:Created>{_xml_escape(created)}</wsu:Created>"
        "</wsse:UsernameToken>"
        "</wsse:Security>"
        "</s:Header>"
    )


def _bangun_envelope(body_xml: str, user: str = "", sandi: str = "", offset_detik: float = 0.0, soap11: bool = False) -> str:
    ns_soap = NS_SOAP11 if soap11 else NS_SOAP12
    hdr = _ws_security_header(user, sandi, offset_detik)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<s:Envelope xmlns:s="{ns_soap}" xmlns:tds="{NS_TDS}" xmlns:trt="{NS_TRT}" '
        f'xmlns:tr2="{NS_TR2}" xmlns:tt="{NS_TT}">'
        f"{hdr}<s:Body>{body_xml}</s:Body></s:Envelope>"
    )


def _normalisasi_xaddr_onvif(host_atau_url: str, port: Optional[int] = None, path: str = "") -> str:
    teks = (host_atau_url or "").strip()
    if not teks:
        raise keamanan_url.URLTidakAman("Alamat perangkat ONVIF wajib diisi.")
    if "://" not in teks:
        p = int(port or 80)
        ep = path or "/onvif/device_service"
        if not ep.startswith("/"):
            ep = "/" + ep
        host_fmt = f"[{teks}]" if ":" in teks and not teks.startswith("[") else teks
        return f"http://{host_fmt}:{p}{ep}"
    sp = urlsplit(teks)
    if not sp.path or sp.path == "/":
        ep = path or "/onvif/device_service"
        if not ep.startswith("/"):
            ep = "/" + ep
        basis = f"{sp.scheme}://{sp.netloc}"
        return basis + ep
    return teks


class KlienONVIF:
    """Klien SOAP ONVIF ringkas (Device + Media/Media2) dengan validasi SSRF dan XML aman."""

    def __init__(
        self,
        host_atau_url: str,
        *,
        port: Optional[int] = None,
        path: str = "",
        user: str = "",
        sandi: str = "",
        timeout: float = 6.0,
        kebijakan: Optional[keamanan_url.KebijakanURL] = None,
    ):
        self.kebijakan = kebijakan or keamanan_url.kebijakan_saat_ini()
        kandidat_url = _normalisasi_xaddr_onvif(host_atau_url, port=port, path=path)
        alamat = validasi_url_onvif(kandidat_url, kebijakan=self.kebijakan)
        self.device_xaddr = alamat.url_bersih
        self.user = user or ""
        self.sandi = sandi or ""
        self.timeout = max(2.0, float(timeout))
        self.clock_offset = 0.0
        self.session = requests.Session()
        self.session.trust_env = False

    def close(self) -> None:
        self.session.close()

    def _panggil_soap(self, url: str, body_xml: str, soap_action: str = "", auth_wajib: bool = True):
        alamat = validasi_url_onvif(url, kebijakan=self.kebijakan)
        target_url = alamat.url_bersih
        user = self.user if auth_wajib else ""
        sandi = self.sandi if auth_wajib else ""

        last_resp = None
        for soap11 in (False, True):
            envelope = _bangun_envelope(body_xml, user=user, sandi=sandi, offset_detik=self.clock_offset, soap11=soap11)
            headers = {
                "Content-Type": (
                    f'text/xml; charset=utf-8; action="{soap_action}"'
                    if soap11 and soap_action
                    else ('text/xml; charset=utf-8' if soap11 else 'application/soap+xml; charset=utf-8')
                ),
            }
            if soap11 and soap_action:
                headers["SOAPAction"] = f'"{soap_action}"'

            try:
                resp = self.session.post(
                    target_url,
                    data=envelope.encode("utf-8"),
                    headers=headers,
                    timeout=self.timeout,
                    allow_redirects=False,
                    verify=True,
                )
                if resp.status_code == 401 and (user or sandi):
                    resp = self.session.post(
                        target_url,
                        data=envelope.encode("utf-8"),
                        headers=headers,
                        auth=HTTPDigestAuth(user, sandi),
                        timeout=self.timeout,
                        allow_redirects=False,
                        verify=True,
                    )
                    if resp.status_code == 401:
                        resp = self.session.post(
                            target_url,
                            data=envelope.encode("utf-8"),
                            headers=headers,
                            auth=(user, sandi),
                            timeout=self.timeout,
                            allow_redirects=False,
                            verify=True,
                        )
            except requests.exceptions.SSLError as e:
                raise GalatKameraTerstruktur(
                    STATUS_KONEKSI_TERPUTUS,
                    "Sertifikat HTTPS perangkat ONVIF tidak valid. Gunakan http:// untuk jaringan lokal.",
                ) from e
            except (requests.exceptions.Timeout, requests.exceptions.ConnectTimeout) as e:
                raise GalatKameraTerstruktur(
                    STATUS_KONEKSI_TERPUTUS,
                    "Perangkat ONVIF tidak merespons (waktu tunggu habis).",
                ) from e
            except requests.exceptions.ConnectionError as e:
                raise GalatKameraTerstruktur(
                    STATUS_PERANGKAT_TIDAK_DITEMUKAN,
                    "Tidak dapat terhubung ke layanan ONVIF perangkat. Periksa IP, port, dan jaringan.",
                ) from e
            except requests.RequestException as e:
                raise GalatKameraTerstruktur(
                    STATUS_KONEKSI_TERPUTUS,
                    f"Gagal menghubungi perangkat ONVIF: {sensor_teks(e, self.user, self.sandi)}",
                ) from e

            last_resp = resp
            if resp.status_code in (415, 405) and not soap11:
                continue
            break

        assert last_resp is not None
        if last_resp.status_code in (401, 403):
            raise GalatKameraTerstruktur(
                STATUS_AUTENTIKASI_GAGAL,
                "Autentikasi ONVIF gagal. Periksa username dan kata sandi perangkat.",
            )
        if last_resp.status_code == 404:
            raise GalatKameraTerstruktur(
                STATUS_PERANGKAT_TIDAK_DITEMUKAN,
                "Endpoint layanan ONVIF tidak ditemukan di alamat ini.",
            )

        try:
            root = ET.fromstring(last_resp.content)
        except ET.ParseError as e:
            if last_resp.status_code >= 400:
                raise GalatKameraTerstruktur(
                    STATUS_PERANGKAT_TIDAK_DITEMUKAN,
                    f"Perangkat menjawab HTTP {last_resp.status_code}, bukan respons ONVIF yang valid.",
                ) from e
            raise GalatKameraTerstruktur(
                STATUS_PERANGKAT_TIDAK_DITEMUKAN,
                "Respons perangkat bukan XML ONVIF yang valid.",
            ) from e

        fault = _cari_pertama(root, "Fault")
        if fault is not None:
            alasan = (_teks_dalam(fault, "Text") or _teks_dalam(fault, "faultstring") or "").strip()
            rendah = alasan.lower()
            subcode = _teks_dalam(fault, "Value").lower()
            if any(k in rendah or k in subcode for k in ("notauthorized", "failedauthentication", "unauthorized", "security", "password", "auth")):
                raise GalatKameraTerstruktur(
                    STATUS_AUTENTIKASI_GAGAL,
                    "Autentikasi ONVIF ditolak oleh kamera. Periksa username dan kata sandi.",
                )
            raise GalatKameraTerstruktur(
                STATUS_KONEKSI_TERPUTUS,
                f"Perangkat ONVIF menolak perintah: {sensor_teks(alasan or 'SOAP Fault', self.user, self.sandi)[:160]}",
            )

        if last_resp.status_code >= 400:
            raise GalatKameraTerstruktur(
                STATUS_PERANGKAT_TIDAK_DITEMUKAN,
                f"Layanan ONVIF mengembalikan status HTTP {last_resp.status_code}.",
            )
        return root

    def sinkron_waktu(self) -> None:
        try:
            root = self._panggil_soap(
                self.device_xaddr,
                "<tds:GetSystemDateAndTime/>",
                soap_action="http://www.onvif.org/ver10/device/wsdl/GetSystemDateAndTime",
                auth_wajib=False,
            )
            utc = _cari_pertama(root, "UTCDateTime")
            if utc is None:
                return
            t = _cari_pertama(utc, "Time")
            d = _cari_pertama(utc, "Date")
            if t is None or d is None:
                return
            cam_dt = datetime(
                int(_teks_anak(d, "Year")),
                int(_teks_anak(d, "Month")),
                int(_teks_anak(d, "Day")),
                int(_teks_anak(t, "Hour")),
                int(_teks_anak(t, "Minute")),
                int(_teks_anak(t, "Second")),
                tzinfo=timezone.utc,
            )
            self.clock_offset = (cam_dt - datetime.now(timezone.utc)).total_seconds()
        except Exception:  # noqa: BLE001
            self.clock_offset = 0.0

    def info_perangkat(self) -> Dict[str, str]:
        root = self._panggil_soap(
            self.device_xaddr,
            "<tds:GetDeviceInformation/>",
            soap_action="http://www.onvif.org/ver10/device/wsdl/GetDeviceInformation",
        )
        return {
            "produsen": _teks_dalam(root, "Manufacturer"),
            "model": _teks_dalam(root, "Model"),
            "firmware": _teks_dalam(root, "FirmwareVersion"),
            "serial": _teks_dalam(root, "SerialNumber"),
            "hardware_id": _teks_dalam(root, "HardwareId"),
        }

    def cari_media_xaddr(self) -> Tuple[Optional[str], Optional[str]]:
        """Kembalikan (media1_xaddr, media2_xaddr)."""
        media1 = None
        media2 = None
        try:
            root = self._panggil_soap(
                self.device_xaddr,
                "<tds:GetServices><tds:IncludeCapability>false</tds:IncludeCapability></tds:GetServices>",
                soap_action="http://www.onvif.org/ver10/device/wsdl/GetServices",
            )
            for svc in _cari_semua(root, "Service"):
                ns = _teks_anak(svc, "Namespace")
                xa = _teks_anak(svc, "XAddr")
                if ns == NS_TRT and xa:
                    media1 = xa
                elif ns == NS_TR2 and xa:
                    media2 = xa
        except GalatKameraTerstruktur as g:
            if g.status_kode == STATUS_AUTENTIKASI_GAGAL:
                raise

        if not media1:
            try:
                root = self._panggil_soap(
                    self.device_xaddr,
                    "<tds:GetCapabilities><tds:Category>Media</tds:Category></tds:GetCapabilities>",
                    soap_action="http://www.onvif.org/ver10/device/wsdl/GetCapabilities",
                )
                media_el = _cari_pertama(root, "Media")
                xa = _teks_anak(media_el, "XAddr")
                if xa:
                    media1 = xa
            except GalatKameraTerstruktur as g:
                if g.status_kode == STATUS_AUTENTIKASI_GAGAL:
                    raise

        return media1, media2

    def _ambil_stream_uri_v1(self, media_xaddr: str, token: str) -> str:
        body = (
            "<trt:GetStreamUri>"
            "<trt:StreamSetup>"
            "<tt:Stream>RTP-Unicast</tt:Stream>"
            "<tt:Transport><tt:Protocol>RTSP</tt:Protocol></tt:Transport>"
            "</trt:StreamSetup>"
            f"<trt:ProfileToken>{_xml_escape(token)}</trt:ProfileToken>"
            "</trt:GetStreamUri>"
        )
        root = self._panggil_soap(media_xaddr, body, soap_action="http://www.onvif.org/ver10/media/wsdl/GetStreamUri")
        return _teks_dalam(root, "Uri")

    def _ambil_stream_uri_v2(self, media2_xaddr: str, token: str) -> str:
        body = (
            "<tr2:GetStreamUri>"
            "<tr2:Protocol>RTSP</tr2:Protocol>"
            f"<tr2:ProfileToken>{_xml_escape(token)}</tr2:ProfileToken>"
            "</tr2:GetStreamUri>"
        )
        root = self._panggil_soap(media2_xaddr, body, soap_action="http://www.onvif.org/ver20/media/wsdl/GetStreamUri")
        return _teks_dalam(root, "Uri")

    def _ambil_snapshot_uri_v1(self, media_xaddr: str, token: str) -> str:
        try:
            body = f"<trt:GetSnapshotUri><trt:ProfileToken>{_xml_escape(token)}</trt:ProfileToken></trt:GetSnapshotUri>"
            root = self._panggil_soap(
                media_xaddr, body, soap_action="http://www.onvif.org/ver10/media/wsdl/GetSnapshotUri"
            )
            return _teks_dalam(root, "Uri")
        except GalatKameraTerstruktur:
            return ""

    def daftar_profil(self) -> List[Dict[str, Any]]:
        media1, media2 = self.cari_media_xaddr()
        hasil: List[Dict[str, Any]] = []

        if media1:
            root = self._panggil_soap(
                media1,
                "<trt:GetProfiles/>",
                soap_action="http://www.onvif.org/ver10/media/wsdl/GetProfiles",
            )
            for p in _cari_semua(root, "Profiles")[:24]:
                token = (p.attrib.get("token") or "").strip()
                if not token:
                    continue
                nama = _teks_anak(p, "Name") or token
                venc = _cari_pertama(p, "VideoEncoderConfiguration")
                codec = _teks_anak(venc, "Encoding")
                res_el = _cari_pertama(venc, "Resolution")
                lebar = _teks_anak(res_el, "Width")
                tinggi = _teks_anak(res_el, "Height")
                rate_el = _cari_pertama(venc, "RateControl")
                fps = _teks_anak(rate_el, "FrameRateLimit")
                rtsp_uri = ""
                try:
                    raw_uri = self._ambil_stream_uri_v1(media1, token)
                    if raw_uri:
                        bersih, _, _ = pisah_kredensial_url(raw_uri)
                        valid = validasi_url_rtsp(bersih, kebijakan=self.kebijakan)
                        rtsp_uri = valid.url_bersih
                except (GalatKameraTerstruktur, keamanan_url.URLTidakAman):
                    rtsp_uri = ""
                snap_uri = ""
                raw_snap = self._ambil_snapshot_uri_v1(media1, token)
                if raw_snap:
                    try:
                        s_bersih, _, _ = pisah_kredensial_url(raw_snap)
                        valid_s = validasi_url_onvif(s_bersih, kebijakan=self.kebijakan)
                        snap_uri = valid_s.url_bersih
                    except keamanan_url.URLTidakAman:
                        snap_uri = ""
                w_i = int(lebar) if lebar.isdigit() else 0
                h_i = int(tinggi) if tinggi.isdigit() else 0
                hasil.append({
                    "token": token,
                    "nama": nama,
                    "codec": codec.upper() if codec else "",
                    "lebar": w_i,
                    "tinggi": h_i,
                    "resolusi": f"{w_i}x{h_i}" if w_i > 0 and h_i > 0 else "",
                    "fps": int(fps) if fps.isdigit() else 0,
                    "rtsp_uri": rtsp_uri,
                    "snapshot_uri": snap_uri,
                    "versi_media": "media1",
                })
        elif media2:
            root = self._panggil_soap(
                media2,
                "<tr2:GetProfiles><tr2:Type>VideoEncoder</tr2:Type></tr2:GetProfiles>",
                soap_action="http://www.onvif.org/ver20/media/wsdl/GetProfiles",
            )
            for p in _cari_semua(root, "Profiles")[:24]:
                token = (p.attrib.get("token") or "").strip()
                if not token:
                    continue
                nama = _teks_anak(p, "Name") or token
                venc = _cari_pertama(p, "VideoEncoder") or _cari_pertama(p, "VideoEncoderConfiguration")
                codec = _teks_anak(venc, "Encoding")
                res_el = _cari_pertama(venc, "Resolution")
                lebar = _teks_anak(res_el, "Width")
                tinggi = _teks_anak(res_el, "Height")
                rtsp_uri = ""
                try:
                    raw_uri = self._ambil_stream_uri_v2(media2, token)
                    if raw_uri:
                        bersih, _, _ = pisah_kredensial_url(raw_uri)
                        valid = validasi_url_rtsp(bersih, kebijakan=self.kebijakan)
                        rtsp_uri = valid.url_bersih
                except (GalatKameraTerstruktur, keamanan_url.URLTidakAman):
                    rtsp_uri = ""
                w_i = int(lebar) if lebar.isdigit() else 0
                h_i = int(tinggi) if tinggi.isdigit() else 0
                hasil.append({
                    "token": token,
                    "nama": nama,
                    "codec": codec.upper() if codec else "",
                    "lebar": w_i,
                    "tinggi": h_i,
                    "resolusi": f"{w_i}x{h_i}" if w_i > 0 and h_i > 0 else "",
                    "fps": 0,
                    "rtsp_uri": rtsp_uri,
                    "snapshot_uri": "",
                    "versi_media": "media2",
                })
        return hasil


def ambil_info_dan_profil_onvif(
    host_atau_url: str,
    *,
    port: Optional[int] = None,
    path: str = "",
    user: str = "",
    sandi: str = "",
    timeout: float = 6.0,
    kebijakan: Optional[keamanan_url.KebijakanURL] = None,
) -> Dict[str, Any]:
    """Hubungkan ke perangkat ONVIF, ambil info perangkat, profil video, dan URI RTSP."""
    klien = KlienONVIF(
        host_atau_url,
        port=port,
        path=path,
        user=user,
        sandi=sandi,
        timeout=timeout,
        kebijakan=kebijakan,
    )
    try:
        klien.sinkron_waktu()
        perangkat = klien.info_perangkat()
        profil = klien.daftar_profil()
        return {
            "xaddr": klien.device_xaddr,
            "perangkat": perangkat,
            "profil": profil,
        }
    finally:
        klien.close()
