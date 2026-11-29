"""Package the frozen desktop build and publish its update metadata.

The application launcher checks /update_manifest.json for desktop_build and
downloads desktop_zip_url only when the signed hash matches. All paths are
derived from this file so the USB drive works from any laptop.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist_v54" / "NamasteBuddha"
PUBLISHED = ROOT / "ops" / "published"
VERSION = "13.41"
BUILD = 54
ARCHIVE = PUBLISHED / f"NamasteBuddha-desktop-v{VERSION}-build{BUILD}.zip"
MANIFEST = PUBLISHED / "update_manifest.json"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def main() -> int:
    exe = DIST / "NamasteBuddha.exe"
    if not exe.is_file():
        raise SystemExit(f"Missing frozen desktop build: {exe}")

    PUBLISHED.mkdir(parents=True, exist_ok=True)
    staging = ARCHIVE.with_suffix(".staging")
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir()
    for item in DIST.iterdir():
        destination = staging / item.name
        if item.is_dir():
            shutil.copytree(item, destination)
        else:
            shutil.copy2(item, destination)
    if ARCHIVE.exists():
        ARCHIVE.unlink()
    shutil.make_archive(str(ARCHIVE.with_suffix("")), "zip", staging)
    shutil.rmtree(staging)

    digest = sha256(ARCHIVE)
    size = ARCHIVE.stat().st_size
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    manifest.update({
        "desktop_version": VERSION,
        "desktop_build": BUILD,
        "desktop_zip_url": "/download_desktop",
        "desktop_sha256": digest,
        "desktop_bytes": size,
    })
    MANIFEST.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"ARCHIVE={ARCHIVE}")
    print(f"BYTES={size}")
    print(f"SHA256={digest}")
    print("MANIFEST_UPDATED=" + str(MANIFEST.relative_to(ROOT)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
