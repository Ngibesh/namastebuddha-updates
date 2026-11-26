r"""Prepare a drag-and-drop Cloudflare Pages upload folder (no API token needed).

Generates the six assets for a token-free Pages deployment, including the iOS
discovery document, and atomically refreshes ops\published\pages_upload.zip.
The owner can upload the folder or ZIP from the Cloudflare dashboard:
Workers & Pages -> namaste-buddha-updates -> Create a new deployment -> Save
and Deploy.

Usage:
  python ops\prepare_pages_upload.py
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import pages_publish as pp  # noqa: E402

PROJECT = "namaste-buddha-updates"
SITE = "https://" + PROJECT + ".pages.dev"
SERVICE = "namaste-buddha"
ASSETS = (
    "index.html",
    "universal_update.html",
    "NamasteBuddha.apk",
    "update_manifest.json",
    "discovery.json",
    "tunnel_url.txt",
)
FILE_SHARE_HOSTS = (
    "1drv.ms", "1drv.com", "onedrive.live.com", "onedrive.com",
    "sharepoint.com", "storage.live.com",
)


def valid_https_backend(value: str) -> bool:
    """Match the iOS shell's credential-free HTTP URL acceptance rules."""
    if not value or any(char.isspace() for char in value):
        return False
    try:
        parsed = urlsplit(value)
        parsed.port  # Reject malformed ports, as URL() does in the shell.
        hostname = (parsed.hostname or "").lower().rstrip(".")
    except ValueError:
        return False
    return (
        parsed.scheme == "https"
        and bool(hostname)
        and not parsed.username
        and not parsed.password
        and not parsed.query
        and not parsed.fragment
        and not any(hostname == host or hostname.endswith("." + host)
                    for host in FILE_SHARE_HOSTS)
    )


def write_package_zip(path: Path, payloads: dict[str, bytes]) -> None:
    """Replace path only after a complete ZIP has been written beside it."""
    fd, temporary = tempfile.mkstemp(
        prefix=path.name + ".", suffix=".tmp", dir=path.parent
    )
    os.close(fd)
    temp_path = Path(temporary)
    try:
        with zipfile.ZipFile(temp_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for name in ASSETS:
                entry = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                entry.compress_type = zipfile.ZIP_DEFLATED
                entry.external_attr = 0o100644 << 16
                archive.writestr(entry, payloads[name])
        os.replace(temp_path, path)
    finally:
        temp_path.unlink(missing_ok=True)


def main() -> int:
    out = pp.ROOT / "ops" / "published" / "pages_upload"
    out.mkdir(parents=True, exist_ok=True)

    base = pp.public_base()
    if not valid_https_backend(base):
        print("ERROR: no valid credential-free HTTPS tunnel URL in public_url.txt / tunnel_url.txt")
        return 2

    info = pp.release_info()
    page = pp.update_page(SITE + "/", SITE + "/NamasteBuddha.apk", base + "/mobile", info)
    meta = {
        "app": "Namaste Buddha ERP",
        "version": {"version_name": info["name"], "version_code": info["code"]},
        "version_name": info["name"],
        "version_code": int(info["code"]),
        "android_apk": SITE + "/NamasteBuddha.apk",
        "ios_pwa": base + "/mobile",
        "universal_update": SITE + "/",
        "apk_sha256": info["sha"].upper(),
        "apk_bytes": info["size"],
        "api_base": base,
    }

    discovery = {
        "service": SERVICE,
        "public": base,
        "urls": [base],
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
    }
    payloads = {
        "index.html": page,
        "universal_update.html": page,
        "NamasteBuddha.apk": info["apk"],
        "update_manifest.json": (json.dumps(meta, indent=2) + "\n").encode("utf-8"),
        "discovery.json": (json.dumps(discovery, indent=2) + "\n").encode("utf-8"),
        "tunnel_url.txt": (base + "\n").encode("ascii"),
    }
    for name in ASSETS:
        (out / name).write_bytes(payloads[name])

    # Only the Pages deployment folder owns the Pages manifest. The root
    # update_manifest.json tracks the live tunnel and desktop update package;
    # overwriting it here would drop those fields and desync the clients.
    zip_path = out.parent / "pages_upload.zip"
    write_package_zip(zip_path, payloads)

    print("UPLOAD_FOLDER=" + str(out))
    print("FILES=" + ",".join(ASSETS))
    print("VERSION=" + str(info["name"]) + "/" + str(info["code"]))
    print("APK_SHA256=" + info["sha"].upper())
    print("APK_BYTES=" + str(info["size"]))
    print("ZIP=" + str(zip_path))
    print("ZIP_SHA256=" + hashlib.sha256(zip_path.read_bytes()).hexdigest().upper())
    print("ACTION=drag this folder or ZIP into Cloudflare dashboard -> Create a new deployment")
    return 0


if __name__ == "__main__":
    sys.exit(main())
