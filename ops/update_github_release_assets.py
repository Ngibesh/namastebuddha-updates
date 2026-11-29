from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path("F:/NamasteBuddhaERP")
PUBLISHED = ROOT / "ops/published"
API = "https://api.github.com"
UPLOADS = "https://uploads.github.com"
OWNER = "Ngibesh"
REPO = "namastebuddha-updates"
TAG = "v13.40-build53"
MANIFEST = json.loads((PUBLISHED / "update_manifest.json").read_text(encoding="utf-8"))

ASSETS = {
    "NamasteBuddha.apk": PUBLISHED / "NamasteBuddha.apk",
    "update_manifest.json": PUBLISHED / "update_manifest.json",
    "QR-LINKS.json": PUBLISHED / "QR-LINKS.json",
    "DOWNLOAD-QR-SHEET.html": PUBLISHED / "DOWNLOAD-QR-SHEET.html",
}
EXPECTED_APK = MANIFEST["apk_sha256"]


def auth_header() -> str:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    result = subprocess.run(
        ["git", "credential", "fill"],
        input="protocol=https\nhost=github.com\n\n",
        capture_output=True, text=True, timeout=30, env=env,
    )
    values = {}
    for line in result.stdout.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
    if not values.get("username") or not values.get("password"):
        raise SystemExit("GitHub credential unavailable")
    raw = (values["username"] + ":" + values["password"]).encode("utf-8")
    return "Basic " + base64.b64encode(raw).decode("ascii")


AUTH = auth_header()


def request(method: str, url: str, *, payload=None, body: bytes | None = None,
            content_type: str | None = None, timeout: int = 600) -> tuple[int, dict | str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "namaste-buddha-release-updater/1.0",
        "Authorization": AUTH,
    }
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        content_type = "application/json"
    if content_type:
        headers["Content-Type"] = content_type
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            text = response.read().decode("utf-8", "replace")
            try:
                return response.status, json.loads(text)
            except json.JSONDecodeError:
                return response.status, text
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")[:600]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


actual = sha256(ASSETS["NamasteBuddha.apk"])
if actual != EXPECTED_APK:
    raise SystemExit(f"APK hash mismatch: {actual} != {EXPECTED_APK}")

status, release = request("GET", f"{API}/repos/{OWNER}/{REPO}/releases/tags/{TAG}")
if status != 200:
    raise SystemExit(f"release lookup failed: HTTP {status}: {release}")

for asset in release.get("assets", []):
    if asset.get("name") in ASSETS:
        status, deleted = request("DELETE", f"{API}/repos/{OWNER}/{REPO}/releases/assets/{asset['id']}")
        if status not in (200, 204):
            raise SystemExit(f"asset delete failed {asset['name']}: HTTP {status}: {deleted}")
        print("DELETED", asset["name"])

for name, path in ASSETS.items():
    content_type = {
        ".apk": "application/vnd.android.package-archive",
        ".json": "application/json",
        ".html": "text/html",
    }.get(path.suffix.lower(), "application/octet-stream")
    status, uploaded = request(
        "POST",
        f"{UPLOADS}/repos/{OWNER}/{REPO}/releases/{release['id']}/assets?name={name}",
        body=path.read_bytes(), content_type=content_type, timeout=900,
    )
    if status not in (200, 201):
        raise SystemExit(f"asset upload failed {name}: HTTP {status}: {uploaded}")
    print("UPLOADED", name, uploaded.get("browser_download_url"))

status, patched = request("PATCH", f"{API}/repos/{OWNER}/{REPO}/releases/{release['id']}", payload={
    "body": (
        "Permanent signed artifacts. Android package com.namastebuddha.nativeapp, "
        "signature CN=Namaste Buddha ERP, version 13.40/build 53. "
        f"APK SHA-256 {EXPECTED_APK}, bytes {MANIFEST['apk_bytes']}. "
        "No signed IPA exists; iOS source is in ios-native/."
    ),
})
print("RELEASE_PATCH", status)
print("RELEASE", release.get("html_url"))
