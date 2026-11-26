"""Gate: the APK must ship the exact web UI that the servers serve.

Any Qoder/agent that rebuilds the APK UI must keep mobile.html byte-identical
unless the change is approved here. Run:  apk/devtools/python/python.exe ops/verify_apk_ui_parity.py
Exit 0 = UI parity holds, 1 = drift.
"""
import hashlib
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "mobile.html"
APK = ROOT / "android" / "NamasteBuddha.apk"
MANIFEST = ROOT / "android" / "AndroidManifest.xml"

REQUIRED_ROUTES = {
    "login", "dashboard", "students", "payments", "billing",
    "expenses", "debtors", "reports", "statement", "more", "admission",
}
REQUIRED_MARKERS = {
    "advance pay": "advance",
    "final amount": "final",
    "custom bill no": "bill_no",
    "editable duration": "duration",
    "theme toggle": "theme",
    "nepali language": "नेपाली",
    "qr scanner": "openQrScanner",
    "admission form button": "sd-admission",
    "receipt deep link": "/receipts/",
    "update check": "checkUpdate",
    "offline queue": "nb_offline_queue",
    "read cache": "nb_read_cache",
    "native bridge": "NamasteNative",
}

failures = []


def fail(msg):
    failures.append(msg)
    print("FAIL", msg)


def main():
    src = SRC.read_text(encoding="utf-8")
    src_sha = hashlib.sha256(src.encode("utf-8")).hexdigest()

    if not APK.exists():
        fail(f"missing APK {APK}")
        return
    with zipfile.ZipFile(APK) as z:
        try:
            apk_html = z.read("assets/mobile.html")
        except KeyError:
            fail("APK has no assets/mobile.html")
            return
    apk_sha = hashlib.sha256(apk_html).hexdigest()

    if src_sha != apk_sha:
        fail(f"UI drift: repo mobile.html {src_sha[:16]} != apk asset {apk_sha[:16]}")
    else:
        print(f"PASS ui:apk_asset identical sha256={src_sha[:16]} bytes={len(apk_html)}")

    for route in sorted(REQUIRED_ROUTES):
        if f"go('{route}')" not in src and f'go("{route}")' not in src:
            fail(f"route missing: {route}")
    print(f"PASS ui:routes {len(REQUIRED_ROUTES)} present")

    for label, needle in REQUIRED_MARKERS.items():
        if needle not in src:
            fail(f"marker missing: {label} ({needle})")
    print(f"PASS ui:markers {len(REQUIRED_MARKERS)} present")

    manifest = MANIFEST.read_text(encoding="utf-8")
    if 'android:allowBackup' not in manifest:
        fail("manifest: allowBackup not set")
    if 'android.permission.CAMERA' not in manifest:
        fail("manifest: CAMERA permission missing (QR scan)")
    print("PASS ui:manifest permissions")

    # Server-less boot needs only the sanitized public catalogue. Private ERP
    # records and credentials must never be embedded in the distributed APK.
    import json
    java_src = (ROOT / "android" / "src" / "com" / "namastebuddha" / "app" / "MainActivity.java").read_text(encoding="utf-8")
    try:
        with zipfile.ZipFile(APK) as apk_zip:
            seed = json.loads(apk_zip.read("assets/seed.json").decode("utf-8"))
        if seed.get("format") != 1 or seed.get("kind") != "public-bootstrap":
            fail("seed: expected sanitized public-bootstrap format")
        if seed.get("user") or "token" in seed or "password" in seed:
            fail("seed: private credentials must not be embedded")
        paths = seed.get("paths") or {}
        if set(paths) != {"/api/courses"}:
            fail(f"seed: unexpected private or missing paths: {sorted(paths)}")
        courses = (paths.get("/api/courses") or {}).get("courses")
        if not isinstance(courses, list):
            fail("seed: public course catalogue missing")
        allowed = {"id", "name", "duration_days", "fee", "active", "deleted"}
        for course in courses:
            if not isinstance(course, dict) or not set(course).issubset(allowed):
                fail("seed: package row contains non-public fields")
        print(f"PASS seed: {len(courses)} public packages; no private records or credentials")
    except KeyError:
        fail("seed: assets/seed.json not in APK — run ops/make_apk_seed.py")
    except Exception as exc:
        fail(f"seed: {exc}")

    if "readSeed" not in java_src:
        fail("native: NamasteNative.readSeed() missing (seed cannot load in APK)")
    print("PASS native: readSeed bridge present")

    if failures:
        print(f"RESULT FAILED ({len(failures)})")
        sys.exit(1)
    print("RESULT OK — APK UI matches the software UI exactly")


if __name__ == "__main__":
    main()
