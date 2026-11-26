"""Publish the freshly built APK to every install/update location.

Run from anywhere:  python ops/publish_apk.py
All paths are derived from this file so the USB drive works on any laptop.
No credentials are read or written by this script.
"""
import hashlib
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "android" / "NamasteBuddha.apk"

DESTINATIONS = (
    ROOT / "NamasteBuddha.apk",
    ROOT / "NamasteBuddha-v13.38-build51.apk",
    ROOT / "INSTALL-ON-PHONE" / "NamasteBuddha.apk",
    ROOT / "apk" / "NamasteBuddha.apk",
    ROOT / "ops" / "published" / "NamasteBuddha.apk",
    ROOT / "ops" / "published" / "pages_upload" / "NamasteBuddha.apk",
)
MANIFEST = ROOT / "ops" / "published" / "update_manifest.json"


def main() -> None:
    if not SOURCE.is_file():
        raise SystemExit(f"Missing built APK: {SOURCE}")
    digest = hashlib.sha256(SOURCE.read_bytes()).hexdigest().upper()
    size = SOURCE.stat().st_size
    for destination in DESTINATIONS:
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(SOURCE, destination)
        copied = hashlib.sha256(destination.read_bytes()).hexdigest().upper()
        if copied != digest:
            raise SystemExit(f"Copy verification failed: {destination}")
        print(f"OK {destination.relative_to(ROOT)} ({destination.stat().st_size} bytes)")

    manifest = json.loads(MANIFEST.read_text(encoding="utf-8-sig"))
    manifest["apk_sha256"] = digest
    manifest["apk_bytes"] = size
    MANIFEST.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"APK sha256={digest} bytes={size}")
    print(f"Updated {MANIFEST.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
