import hashlib
from pathlib import Path

ROOT = Path("F:/NamasteBuddhaERP")
for rel in (
    "ops/published/NamasteBuddha.apk",
    "dist_v53/NamasteBuddha/NamasteBuddha.exe",
    "ops/published/NamasteBuddha-desktop-v13.40-build53.zip",
):
    path = ROOT / rel
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    print(rel, path.stat().st_size, digest.hexdigest().upper())
