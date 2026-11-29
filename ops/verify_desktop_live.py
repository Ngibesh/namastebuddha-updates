from __future__ import annotations

import hashlib
import json
import time
import urllib.request
from pathlib import Path

ROOT = Path("F:/NamasteBuddhaERP")
MANIFEST = json.loads((ROOT / "ops" / "published" / "update_manifest.json").read_text(encoding="utf-8"))
PART = ROOT / ".tmp" / "desktop_download_verify.part"
PART.parent.mkdir(exist_ok=True)
EXPECTED_SHA = str(MANIFEST["desktop_sha256"]).upper()
EXPECTED_BYTES = int(MANIFEST["desktop_bytes"])
MAX_ATTEMPTS = 24


def current_url() -> str:
    # Desktop clients use the permanent release asset; the live origin is
    # transport only and account-less tunnels can expire during a 95 MB download.
    permanent = str(MANIFEST.get("desktop_permanent_url") or "")
    if permanent.startswith("https://"):
        return permanent
    base = (ROOT / "public_url.txt").read_text(encoding="ascii").strip().rstrip("/")
    return base + "/download/NamasteBuddha-desktop.zip"


PART.unlink(missing_ok=True)
attempts = 0
while attempts < MAX_ATTEMPTS:
    attempts += 1
    downloaded = PART.stat().st_size if PART.exists() else 0
    if downloaded >= EXPECTED_BYTES:
        break
    url = current_url()
    try:
        headers = {"Range": f"bytes={downloaded}-"}
        request = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(request, timeout=90) as response:
            if response.status == 200 and downloaded:
                PART.unlink(missing_ok=True)
                downloaded = 0
            with PART.open("ab") as handle:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    handle.write(chunk)
                    downloaded += len(chunk)
        print("CHUNK", attempts, "downloaded", downloaded, "of", EXPECTED_BYTES, "url", url)
    except Exception as exc:
        print("RETRY", attempts, type(exc).__name__, str(exc)[:160], "downloaded", downloaded)
        time.sleep(2)

actual_bytes = PART.stat().st_size if PART.exists() else 0
digest = hashlib.sha256()
if PART.exists():
    with PART.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
actual = digest.hexdigest().upper()
print("desktop_bytes", actual_bytes, "expected", EXPECTED_BYTES)
print("desktop_sha256", actual)
print("manifest_sha256", EXPECTED_SHA)
print("attempts", attempts)
print("FAILURES", 0 if actual_bytes == EXPECTED_BYTES and actual == EXPECTED_SHA else 1)
PART.unlink(missing_ok=True)
raise SystemExit(0 if actual_bytes == EXPECTED_BYTES and actual == EXPECTED_SHA else 1)
