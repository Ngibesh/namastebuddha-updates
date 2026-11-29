"""Publish the verified native APK to every local install/update location.

Run from anywhere:  python ops/publish_apk.py
All paths are derived from this file so the USB drive works on any laptop.
The only source is the signed, hard-gated ops/published/NamasteBuddha.apk.
"""
import hashlib
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "ops" / "published" / "NamasteBuddha.apk"
MANIFEST = ROOT / "ops" / "published" / "update_manifest.json"


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def main() -> None:
    if not SOURCE.is_file():
        raise SystemExit(f"Missing signed native APK: {SOURCE}")
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8-sig"))
    expected_hash = str(manifest.get("apk_sha256") or "").upper()
    expected_bytes = int(manifest.get("apk_bytes") or 0)
    source_hash = digest(SOURCE)
    size = SOURCE.stat().st_size
    if source_hash != expected_hash or size != expected_bytes:
        raise SystemExit(
            f"Published APK does not match signed manifest: "
            f"sha256={source_hash} bytes={size} expected_sha256={expected_hash} "
            f"expected_bytes={expected_bytes}"
        )

    version = str(manifest.get("version_name") or manifest.get("version", {}).get("version_name") or "13.41")
    build = int(manifest.get("version_code") or manifest.get("version", {}).get("version_code") or 54)
    destinations = (
        ROOT / "NamasteBuddha.apk",
        ROOT / f"NamasteBuddha-v{version}-build{build}.apk",
        ROOT / "INSTALL-ON-PHONE" / "NamasteBuddha.apk",
        ROOT / "apk" / "NamasteBuddha.apk",
        ROOT / "ops" / "published" / "pages_upload" / "NamasteBuddha.apk",
    )
    for destination in destinations:
        if destination.resolve() == SOURCE.resolve():
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(SOURCE, destination)
        copied = digest(destination)
        if copied != source_hash or destination.stat().st_size != size:
            raise SystemExit(f"Copy verification failed: {destination}")
        print(f"OK {destination.relative_to(ROOT)} ({destination.stat().st_size} bytes)")

    print(f"APK sha256={source_hash} bytes={size}")
    print(f"Manifest verified without modification: {MANIFEST.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
