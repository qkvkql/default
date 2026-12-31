# -*- coding: utf-8 -*-
"""
Minimal local proxy server for WIGOS Search and single-station pogodaiklimat.ru lookup.
Endpoints:
- /api/oscar/search/station -> https://oscar.wmo.int/surface/rest/api/search/station
- /api/pogodaiklimat/station -> single-station HTML parse of https://www.pogodaiklimat.ru/station/<id>.htm
"""
import html as html_lib
import http.server
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

sys.stdout.reconfigure(encoding="utf-8")

HOST = "127.0.0.1"
PORT = 8765
OSCAR_SEARCH_URL = "https://oscar.wmo.int/surface/rest/api/search/station"
POGODAIKLIMAT_STATION_URL = "https://www.pogodaiklimat.ru/station/{station_id}.htm"
ALLOWED_PARAMS = {"wigosId", "territoryName", "page", "items"}
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_PK_CACHE = {}


def extract_wmo_5digit(raw):
    text = str(raw or "").strip()
    if re.fullmatch(r"\d{5}", text):
        return text
    m = re.fullmatch(r"0-20000-0-(\d{5})", text)
    if m:
        return m.group(1)
    return None


def _clean_html_text(fragment):
    text = re.sub(r"<[^>]+>", " ", fragment or "")
    text = html_lib.unescape(re.sub(r"\s+", " ", text)).strip()
    return text


def _extract_decimal_coord(value_text):
    m = re.search(r"\(\s*([+-]?\d+(?:\.\d+)?)\s*°?\s*\)", value_text)
    if m:
        return float(m.group(1))
    m2 = re.search(r"([+-]?\d+(?:\.\d+)?)", value_text)
    if m2:
        return float(m2.group(1))
    return None


def parse_pogodaiklimat_station(station_id):
    if station_id in _PK_CACHE:
        return _PK_CACHE[station_id]

    source_url = POGODAIKLIMAT_STATION_URL.format(station_id=station_id)
    req = urllib.request.Request(
        source_url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) StationAssistant/1.0",
            "Accept": "text/html,application/xhtml+xml",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        raw_html = resp.read().decode("utf-8", errors="replace")

    # Strip HTML comments so commented-out blocks are ignored
    clean_html = re.sub(r"<!--.*?-->", "", raw_html, flags=re.DOTALL)

    # Parse <b>Label:</b> Value<br> pairs from the "Общие сведения" section
    fields = {}
    info_match = re.search(
        r'Общие сведения.*?<div[^>]*class=["\']climate-text["\'][^>]*>(.*?)</div>',
        clean_html,
        re.IGNORECASE | re.DOTALL,
    )
    info_html = info_match.group(1) if info_match else clean_html

    for label, val_html in re.findall(
        r"<b>\s*([^<:]+?)\s*:\s*</b>\s*(.*?)(?:<br\s*/?>|</p>)",
        info_html,
        re.IGNORECASE | re.DOTALL,
    ):
        fields[label.strip().lower()] = _clean_html_text(val_html)

    lat_raw = fields.get("широта", "")
    lon_raw = fields.get("долгота", "")
    latitude = _extract_decimal_coord(lat_raw)
    longitude = _extract_decimal_coord(lon_raw)
    if latitude is None or longitude is None:
        return None

    elev_raw = fields.get("высота над уровнем моря", "")
    elev_match = re.search(r"([+-]?\d+(?:\.\d+)?)", elev_raw)
    elevation = float(elev_match.group(1)) if elev_match else None

    name = ""
    title_match = re.search(r'<h1[^>]*class=["\']chronicle-title["\'][^>]*>(.*?)</h1>', clean_html, re.IGNORECASE | re.DOTALL)
    if not title_match:
        title_match = re.search(r"<title[^>]*>(.*?)</title>", clean_html, re.IGNORECASE | re.DOTALL)
    if title_match:
        name = _clean_html_text(title_match.group(1))
        name = re.sub(r"^(?:Метеорологическая станция|Weather station)\s+", "", name, flags=re.IGNORECASE).strip()

    result = {
        "stationId": fields.get("индекс вмо", station_id) or station_id,
        "wigosId": f"0-20000-0-{station_id}",
        "name": name,
        "location": fields.get("страна и регион", ""),
        "address": fields.get("адрес", ""),
        "latitude": latitude,
        "longitude": longitude,
        "latitudeRaw": lat_raw,
        "longitudeRaw": lon_raw,
        "elevation": elevation,
        "dateStarted": fields.get("начало работы", ""),
        "dateEnded": fields.get("окончание работы", ""),
        "source": "pogodaiklimat.ru",
        "sourceUrl": source_url,
    }
    _PK_CACHE[station_id] = result
    return result


class WigosHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=BASE_DIR, **kwargs)

    def _send_cors_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Accept, Content-Type")

    def do_OPTIONS(self):
        self.send_response(204)
        self._send_cors_headers()
        self.end_headers()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/":
            self.path = "/" + urllib.parse.quote("站点大全.html")
            return super().do_GET()

        if parsed.path == "/api/oscar/health":
            payload = b'{"ok":true,"source":"https://oscar.wmo.int/surface/rest/api/search/station"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self._send_cors_headers()
            self.end_headers()
            self.wfile.write(payload)
            return

        if parsed.path == "/api/pogodaiklimat/station":
            qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=False)
            raw_id = qs.get("id", [""])[0]
            station_id = extract_wmo_5digit(raw_id)
            if not station_id:
                body = json.dumps({
                    "error": "Please provide a single 5-digit WMO ID (e.g. 31478) or 0-20000-0-31478."
                }, ensure_ascii=False).encode("utf-8")
                self.send_response(400)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self._send_cors_headers()
                self.end_headers()
                self.wfile.write(body)
                return

            try:
                station_data = parse_pogodaiklimat_station(station_id)
                if station_data is None:
                    body = json.dumps({
                        "error": f"No coordinates found for station {station_id} on pogodaiklimat.ru.",
                        "sourceUrl": POGODAIKLIMAT_STATION_URL.format(station_id=station_id),
                    }, ensure_ascii=False).encode("utf-8")
                    status = 404
                else:
                    body = json.dumps(station_data, ensure_ascii=False).encode("utf-8")
                    status = 200
            except urllib.error.HTTPError as exc:
                body = json.dumps({
                    "error": f"pogodaiklimat.ru returned HTTP {exc.code}",
                    "sourceUrl": POGODAIKLIMAT_STATION_URL.format(station_id=station_id),
                }, ensure_ascii=False).encode("utf-8")
                status = exc.code
            except Exception as exc:
                body = json.dumps({
                    "error": str(exc),
                    "sourceUrl": POGODAIKLIMAT_STATION_URL.format(station_id=station_id),
                }, ensure_ascii=False).encode("utf-8")
                status = 502

            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self._send_cors_headers()
            self.end_headers()
            self.wfile.write(body)
            return

        if parsed.path == "/api/oscar/search/station":
            qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=False)
            filtered = {}
            for key in ALLOWED_PARAMS:
                if key in qs and qs[key]:
                    filtered[key] = qs[key][0].strip()

            target_url = OSCAR_SEARCH_URL
            if filtered:
                target_url = f"{OSCAR_SEARCH_URL}?{urllib.parse.urlencode(filtered)}"

            req = urllib.request.Request(
                target_url,
                headers={"Accept": "application/json", "User-Agent": "StationAssistant-WIGOS-Search/1.0"},
            )
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    body = resp.read()
                    status = resp.status
                    content_type = resp.headers.get("Content-Type", "application/json; charset=utf-8")
            except urllib.error.HTTPError as exc:
                body = exc.read()
                status = exc.code
                content_type = exc.headers.get("Content-Type", "text/plain; charset=utf-8")
            except Exception as exc:
                body = f'{{"error":"{str(exc)}"}}'.encode("utf-8")
                status = 502
                content_type = "application/json; charset=utf-8"

            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self._send_cors_headers()
            self.end_headers()
            self.wfile.write(body)
            return

        return super().do_GET()

    def log_message(self, fmt, *args):
        print(f"[WIGOS Server] {self.address_string()} - {fmt % args}")


def main():
    port = PORT
    if len(sys.argv) > 1 and sys.argv[1].isdigit():
        port = int(sys.argv[1])

    server = http.server.ThreadingHTTPServer((HOST, port), WigosHandler)
    url = f"http://{HOST}:{port}/#wigos-search"
    print(f"WIGOS Search server running at http://{HOST}:{port}/")
    print(f"Open: {url}")
    print(f"Proxying strictly to: {OSCAR_SEARCH_URL}")
    print("Press Ctrl+C to stop.")
    if "--no-browser" not in sys.argv:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping server...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
