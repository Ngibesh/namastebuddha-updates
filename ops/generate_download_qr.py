from __future__ import annotations

import json
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import qrcode

ROOT = Path("F:/NamasteBuddhaERP")
PUBLISHED = ROOT / "ops" / "published"
BASE = (ROOT / "public_url.txt").read_text(encoding="ascii").strip().rstrip("/")

links = {
    "apk": BASE + "/NamasteBuddha.apk",
    "desktop": BASE + "/download/NamasteBuddha-desktop.zip",
    "universal_update": BASE + "/u",
}


def probe(url: str) -> dict:
    for method in ("HEAD", "GET"):
        try:
            request = urllib.request.Request(url, method=method)
            with urllib.request.urlopen(request, timeout=45) as response:
                return {
                    "url": url,
                    "status": response.status,
                    "content_type": response.headers.get("Content-Type", ""),
                    "content_length": response.headers.get("Content-Length", ""),
                }
        except Exception as exc:
            last = {"url": url, "error": f"{type(exc).__name__}: {exc}"}
    return last


probes = {name: probe(url) for name, url in links.items()}
if any(item.get("status") != 200 for item in probes.values()):
    raise SystemExit("Refusing to generate QR codes for unhealthy links: " + json.dumps(probes, indent=2))

files = {}
for name, url in links.items():
    image = qrcode.make(url)
    path = PUBLISHED / f"QR-{name.upper()}-13.39-build52.png"
    image.save(path)
    files[name] = str(path)
    print("QR", name, path, url, probes[name]["status"], probes[name]["content_length"])

ios_status = {
    "available": False,
    "reason": "No signed IPA exists. Signed IPA requires macOS xcodebuild and Apple signing secrets; Windows cannot produce it.",
    "source": "ios-native/",
}
record = {
    "generated_at": datetime.now(timezone.utc).isoformat(),
    "base": BASE,
    "links": probes,
    "qr_files": files,
    "ios_ipa": ios_status,
    "note": "The current HTTPS origin is a quick tunnel and is not permanent. Re-run this script after refreshing the tunnel.",
}
path = PUBLISHED / "QR-LINKS.json"
path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
print("QR_LINKS", path)
print("IOS_IPA_AVAILABLE", ios_status["available"], ios_status["reason"])
