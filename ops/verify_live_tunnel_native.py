import hashlib
import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path("F:/NamasteBuddhaERP")
URL_FILE = ROOT / "public_url.txt"
BASE = (sys.argv[1] if len(sys.argv) > 1 else URL_FILE.read_text(encoding="ascii").strip()).rstrip("/")
LOCAL_MANIFEST = json.loads((ROOT / "ops/published/update_manifest.json").read_text(encoding="utf-8"))
EXPECTED = str(LOCAL_MANIFEST.get("apk_sha256", "")).upper()
EXPECTED_CODE = int(LOCAL_MANIFEST.get("version_code") or 0)
EXPECTED_BYTES = int(LOCAL_MANIFEST.get("apk_bytes") or 0)


def download(path, timeout):
    candidates = [BASE]
    for _ in range(4):
        try:
            with urllib.request.urlopen(candidates[-1] + path, timeout=timeout) as response:
                body = response.read()
                status = response.status
            if status == 200 and body:
                return status, body
        except Exception:
            pass
        refreshed = URL_FILE.read_text(encoding="ascii").strip().rstrip("/")
        if refreshed and refreshed != candidates[-1] and refreshed not in candidates:
            candidates.append(refreshed)
            continue
        break
    raise RuntimeError("public origin unreachable after tunnel refresh")


status, manifest_body = download("/update_manifest.json", 30)
manifest = json.loads(manifest_body.decode("utf-8", "replace"))
print("manifest_status", status)
status, apk_body = download("/NamasteBuddha.apk", 180)
digest = hashlib.sha256(apk_body).hexdigest().upper()
print("apk_status", status, "bytes", len(apk_body), "sha256", digest)
print("manifest_apk_sha256", str(manifest.get("apk_sha256", "")).upper())

failures = []
if digest != EXPECTED:
    failures.append("apk_sha_mismatch")
if EXPECTED_BYTES and len(apk_body) != EXPECTED_BYTES:
    failures.append("apk_bytes_mismatch")
if str(manifest.get("apk_sha256", "")).upper() != EXPECTED:
    failures.append("manifest_sha_mismatch")
if int(manifest.get("version_code") or 0) != EXPECTED_CODE:
    failures.append("manifest_version_code")
print("FAILURES", len(failures), ",".join(failures))
raise SystemExit(1 if failures else 0)
