from __future__ import annotations

import html
import json
import socket
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import qrcode
from qrcode.constants import ERROR_CORRECT_Q

ROOT = Path("F:/NamasteBuddhaERP")
PUBLISHED = ROOT / "ops" / "published"
BASE = (ROOT / "public_url.txt").read_text(encoding="ascii").strip().rstrip("/")
MANIFEST = json.loads((PUBLISHED / "update_manifest.json").read_text(encoding="utf-8"))
VERSION = str(MANIFEST.get("version_name", "unknown"))
BUILD = int(MANIFEST.get("version_code") or 0)
TAG = f"{VERSION}-build{BUILD}"


def local_ipv4() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"


LAN_IP = local_ipv4()
LAN_BASE = f"http://{LAN_IP}:8787"

apk_url = MANIFEST.get("apk_permanent_url") or MANIFEST.get("android_apk") or BASE + "/NamasteBuddha.apk"
desktop_url = MANIFEST.get("desktop_permanent_url") or MANIFEST.get("desktop_zip_url") or BASE + "/download/NamasteBuddha-desktop.zip"
if desktop_url.startswith("/"):
    desktop_url = BASE + desktop_url
links = {
    "apk": apk_url,
    "desktop": desktop_url,
    "universal_update": MANIFEST.get("release_page") or BASE + "/u",
    "apk_lan": LAN_BASE + "/NamasteBuddha.apk",
    "desktop_lan": LAN_BASE + "/download/NamasteBuddha-desktop.zip",
}


def probe(url: str, *, ranged: bool) -> dict:
    headers = {"User-Agent": "Mozilla/5.0", "Accept": "application/octet-stream,text/html;q=0.9,*/*;q=0.8"}
    attempts = []
    if ranged:
        attempts.append(dict(headers, Range="bytes=0-0"))
    attempts.append(headers)
    last_exc = None
    for attempt_headers in attempts:
        try:
            request = urllib.request.Request(url, headers=attempt_headers)
            with urllib.request.urlopen(request, timeout=45) as response:
                body = response.read(64)
                return {
                    "url": url,
                    "status": response.status,
                    "content_type": response.headers.get("Content-Type", ""),
                    "content_length": response.headers.get("Content-Length", ""),
                    "content_range": response.headers.get("Content-Range", ""),
                    "probe_bytes": len(body),
                }
        except Exception as exc:
            last_exc = exc
            # GitHub signed asset redirects reject Range with 404; retry plain GET.
            if "404" not in str(exc):
                break
    raise last_exc


probes: dict[str, dict] = {}
for name, url in links.items():
    try:
        probes[name] = probe(url, ranged=not name.endswith("update"))
    except Exception as exc:
        probes[name] = {"url": url, "error": f"{type(exc).__name__}: {exc}"}

bad = {name: item for name, item in probes.items() if item.get("status") not in (200, 206)}
if bad:
    raise SystemExit("Refusing to generate QR codes for unhealthy links: " + json.dumps(bad, indent=2))

files: dict[str, str] = {}
for name, url in links.items():
    code = qrcode.QRCode(error_correction=ERROR_CORRECT_Q, box_size=12, border=4)
    code.add_data(url)
    code.make(fit=True)
    image = code.make_image(fill_color="black", back_color="white").convert("RGB")
    path = PUBLISHED / f"QR-{name.upper()}-{TAG}.png"
    image.save(path)
    files[name] = path.name
    print("QR", name, path, url, probes[name]["status"], probes[name].get("content_range", ""))

ios_status = {
    "available": False,
    "reason": "No signed IPA exists. Signed IPA requires macOS xcodebuild and Apple signing secrets; Windows cannot produce it.",
    "source": "ios-native/",
    "qr_generated": False,
}
record = {
    "generated_at": datetime.now(timezone.utc).isoformat(),
    "base": BASE,
    "lan_base": LAN_BASE,
    "links": probes,
    "qr_files": files,
    "ios_ipa": ios_status,
    "note": "APK/desktop QR links use permanent GitHub release assets when configured; the release page is permanent. LAN links work only while this laptop and the client device are on the same Wi-Fi. The live API origin can rotate but is never shown in client UI.",
}
(PUBLISHED / "QR-LINKS.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")


def card(title: str, name: str, description: str, *, warn: bool = False) -> str:
    item = probes[name]
    url = html.escape(item["url"])
    size = item.get("content_range", "") or item.get("content_length", "")
    return f"""
  <div class="card{' warn' if warn else ''}">
    <h2>{html.escape(title)}</h2>
    <img src="{html.escape(files[name])}" alt="{html.escape(title)} QR">
    <p><a href="{url}">{url}</a></p>
    <p>{html.escape(description)}</p>
    <p>HTTP {item['status']} {html.escape(str(size))}</p>
  </div>"""


sheet = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Namaste Buddha {VERSION} build {BUILD} - Download QR</title>
<style>
body{{font-family:Segoe UI,Arial,sans-serif;background:#0f172a;color:#f8fafc;margin:0;padding:28px}}
h1{{font-size:24px;margin:0 0 8px}}.note{{color:#cbd5e1;line-height:1.5;margin:0 0 22px}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:18px}}
.card{{background:#1e293b;border:1px solid #334155;border-radius:14px;padding:16px}}
.card h2{{font-size:17px;margin:0 0 8px}}.card p{{color:#cbd5e1;font-size:13px;line-height:1.45;word-break:break-all}}
img{{width:100%;max-width:260px;background:#fff;border-radius:10px;display:block;margin:0 auto 10px}}
.warn{{border-color:#b45309;background:#291b0b}}.warn h2{{color:#fbbf24}}
code{{color:#93c5fd;font-size:12px}} a{{color:#93c5fd}}
</style>
</head>
<body>
<h1>Namaste Buddha {VERSION} build {BUILD}</h1>
<p class="note">Generated {html.escape(record['generated_at'])}. HTTPS links use a quick tunnel and can expire; re-run <code>python -B ops\\generate_download_qr.py</code> after refreshing it. LAN links work only on the same Wi-Fi as this laptop.</p>
<div class="grid">
{card('Android APK', 'apk', f"SHA-256 {MANIFEST['apk_sha256']}")}
{card('Client laptop / desktop ZIP', 'desktop', f"SHA-256 {MANIFEST['desktop_sha256']}")}
{card('Universal update page', 'universal_update', 'Android install and update instructions.')}
{card('Android APK - same Wi-Fi', 'apk_lan', 'Use only while this laptop and the phone are on the same Wi-Fi.')}
{card('Desktop ZIP - same Wi-Fi', 'desktop_lan', 'Use only while this laptop and the client laptop are on the same Wi-Fi.')}
  <div class="card warn"><h2>iPhone / iPad IPA</h2><p>No signed IPA exists yet. A QR to an IPA is intentionally not generated because it would be a fake or broken install link. Signing requires macOS <code>xcodebuild</code> and Apple signing secrets.</p><p>Native SwiftUI source: <code>ios-native/</code></p></div>
</div>
</body>
</html>
"""
(PUBLISHED / "DOWNLOAD-QR-SHEET.html").write_text(sheet, encoding="utf-8")

shortcuts = {
    "ACER update LAN.url": links["desktop_lan"],
    "ACER update internet.url": links["desktop"],
    "Android APK LAN.url": links["apk_lan"],
    "Android APK internet.url": links["apk"],
    "Universal update internet.url": links["universal_update"],
}
for filename, url in shortcuts.items():
    (PUBLISHED / filename).write_text(
        "[InternetShortcut]\r\nURL=" + url + "\r\n", encoding="ascii"
    )

print("QR_LINKS", PUBLISHED / "QR-LINKS.json")
print("QR_SHEET", PUBLISHED / "DOWNLOAD-QR-SHEET.html")
print("SHORTCUTS", len(shortcuts))
print("IOS_IPA_AVAILABLE", ios_status["available"], ios_status["reason"])
