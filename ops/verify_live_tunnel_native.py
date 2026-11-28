import hashlib
import json
import sys
import urllib.request
from pathlib import Path

BASE = (sys.argv[1] if len(sys.argv) > 1 else Path("F:/NamasteBuddhaERP/public_url.txt").read_text(encoding="ascii").strip()).rstrip("/")
EXPECTED = "F53A8ACEBFCB0AFD6757A7A2A95FCD79977528B71282EFD02F09303AAC971173"
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

with opener.open(BASE + "/update_manifest.json", timeout=30) as resp:
    manifest = json.loads(resp.read().decode("utf-8", "replace"))
    print("manifest_status", resp.status)

digest = hashlib.sha256()
with opener.open(BASE + "/NamasteBuddha.apk", timeout=120) as resp:
    apk_status = resp.status
    bytes_read = 0
    for chunk in iter(lambda: resp.read(1 << 20), b""):
        digest.update(chunk)
        bytes_read += len(chunk)
print("apk_status", apk_status, "bytes", bytes_read, "sha256", digest.hexdigest().upper())
print("manifest_apk_sha256", manifest.get("apk_sha256", "").upper())

failures = []
if digest.hexdigest().upper() != EXPECTED:
    failures.append("apk_sha_mismatch")
if str(manifest.get("apk_sha256", "")).upper() != EXPECTED:
    failures.append("manifest_sha_mismatch")
if int(manifest.get("version_code") or 0) != 52:
    failures.append("manifest_version_code")
print("FAILURES", len(failures), ",".join(failures))
