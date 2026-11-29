"""Hidden helper for preparing the ACER/client-laptop desktop setup link.

Reads the authoritative signed manifest from F:\\NamasteBuddhaERP\\ops\\published,
verifies the matching desktop ZIP with SHA-256, and creates a Windows shortcut
under ops\\published. It never installs, launches, or silently upgrades
anything: the shortcut is only a manual setup link for the client laptop.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path("F:/NamasteBuddhaERP")
PUBLISHED = ROOT / "ops" / "published"
MANIFEST = PUBLISHED / "update_manifest.json"
CHUNK = 1024 * 1024


def require_f_drive(path: Path) -> Path:
    """Resolve a path but refuse anything outside the F: project tree."""
    raw = str(path).replace("\\", "/")
    if not raw.upper().startswith("F:/"):
        raise RuntimeError(f"Refusing non-F: path: {path}")
    resolved = Path(os.path.abspath(raw)).resolve()
    if os.name == "nt" and os.path.splitdrive(str(resolved))[0].upper() != "F:":
        raise RuntimeError(f"Refusing non-F: path: {resolved}")
    return resolved


def is_within(path: Path, parent: Path) -> bool:
    try:
        return os.path.commonpath([str(path), str(parent)]).upper() == str(parent).upper()
    except ValueError:
        return False


def ps_quote(value: object) -> str:
    """Quote a literal string for a PowerShell -Command argument."""
    return "'" + str(value).replace("'", "''") + "'"


def manifest_value(manifest: dict, name: str, fallback_name: str | None = None) -> str:
    value = manifest.get(name)
    if value is None and fallback_name:
        value = (manifest.get("version") or {}).get(fallback_name)
    return str(value or "").strip()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(CHUNK)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest().upper()


def create_shortcut(shortcut: Path, zip_path: Path, folder: Path, description: str) -> None:
    command = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$lnk = $ws.CreateShortcut({ps_quote(shortcut)}); "
        f"$lnk.TargetPath = {ps_quote(zip_path)}; "
        f"$lnk.WorkingDirectory = {ps_quote(folder)}; "
        f"$lnk.Description = {ps_quote(description)}; "
        "$lnk.Save()"
    )
    options = {
        "capture_output": True,
        "text": True,
        "check": True,
    }
    if os.name == "nt":
        options["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", command],
        **options,
    )


def main() -> int:
    try:
        manifest_path = require_f_drive(MANIFEST)
        published = require_f_drive(PUBLISHED)
        if not manifest_path.is_file():
            raise RuntimeError(f"Missing signed manifest: {manifest_path}")
        with manifest_path.open("r", encoding="utf-8") as handle:
            manifest = json.load(handle)
        if not isinstance(manifest, dict):
            raise RuntimeError("Signed manifest is not a JSON object")

        version = manifest_value(manifest, "desktop_version", "version_name")
        build = manifest_value(manifest, "desktop_build", "version_code")
        expected = manifest_value(manifest, "desktop_sha256").upper()
        if not version or not build or not expected:
            raise RuntimeError("Signed manifest lacks desktop version, build, or SHA-256")
        if not re.fullmatch(r"[A-Za-z0-9._+-]+", version):
            raise RuntimeError(f"Unsafe desktop version in manifest: {version!r}")
        if not re.fullmatch(r"[A-Za-z0-9._+-]+", build):
            raise RuntimeError(f"Unsafe desktop build in manifest: {build!r}")

        zip_name = f"NamasteBuddha-desktop-v{version}-build{build}.zip"
        zip_path = require_f_drive(published / zip_name)
        shortcut = require_f_drive(
            published / f"ACER client laptop setup - v{version} build {build}.lnk"
        )
        if not is_within(zip_path, published) or not is_within(shortcut, published):
            raise RuntimeError("Desktop ZIP and shortcut must stay under ops/published on F:")
        if not zip_path.is_file():
            raise RuntimeError(f"Missing desktop ZIP: {zip_path}")

        actual = sha256_file(zip_path)
        print(f"MANIFEST {manifest_path}")
        print(f"DESKTOP_ZIP {zip_path}")
        print(f"SHA256_EXPECTED {expected}")
        print(f"SHA256_ACTUAL {actual}")
        if actual != expected:
            print("HASH_MATCH False")
            print("SHORTCUT_CREATED False")
            print("No link was offered because the signed hash did not match.")
            return 2
        print("HASH_MATCH True")

        create_shortcut(
            shortcut,
            zip_path,
            published,
            f"Namaste Buddha desktop setup v{version} build {build} - manual install",
        )
        if not shortcut.is_file():
            raise RuntimeError(f"PowerShell did not create the shortcut: {shortcut}")
        print(f"SHORTCUT_CREATED {shortcut}")
        print("SETUP_MODE manual")
        print(
            "Open this shortcut on the ACER/client laptop to reach the verified ZIP, "
            "then extract and run NamasteBuddha.exe yourself. "
            "This script does not install, launch, or silently upgrade anything."
        )
        return 0
    except Exception as exc:
        print(f"ERROR {exc}")
        print("SHORTCUT_CREATED False")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
