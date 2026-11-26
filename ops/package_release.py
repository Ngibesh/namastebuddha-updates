"""Package the verified Android and portable Windows release artifacts."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path


def digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest().upper()


def atomic_copy(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=target.parent)
    os.close(fd)
    temporary_path = Path(temporary)
    try:
        with source.open("rb") as src, temporary_path.open("wb") as dst:
            while block := src.read(1024 * 1024):
                dst.write(block)
        os.replace(temporary_path, target)
    finally:
        temporary_path.unlink(missing_ok=True)


def release_version(root: Path) -> tuple[str, int]:
    manifest = ET.parse(root / "android" / "AndroidManifest.xml").getroot()
    namespace = "{http://schemas.android.com/apk/res/android}"
    name = manifest.get(namespace + "versionName")
    code = manifest.get(namespace + "versionCode")
    if not name or not code or not code.isdigit():
        raise ValueError("Android release identifiers are missing or invalid")
    return name, int(code)


def package_desktop(source: Path, target: Path) -> int:
    files = sorted(path for path in source.rglob("*") if path.is_file())
    if not (source / "NamasteBuddha.exe").is_file():
        raise FileNotFoundError(source / "NamasteBuddha.exe")
    for path in source.rglob("*"):
        if path.is_symlink():
            raise ValueError(f"Release bundle contains a symbolic link: {path}")
    fd, temporary = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=target.parent)
    os.close(fd)
    temporary_path = Path(temporary)
    try:
        with zipfile.ZipFile(temporary_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            for path in files:
                archive.write(path, path.relative_to(source).as_posix())
        with zipfile.ZipFile(temporary_path) as archive:
            if archive.testzip() is not None:
                raise ValueError("Packaged Windows ZIP failed CRC verification")
            for path in files:
                entry = path.relative_to(source).as_posix()
                if hashlib.sha256(archive.read(entry)).hexdigest().upper() != digest(path):
                    raise ValueError(f"Packaged file differs from build output: {entry}")
        os.replace(temporary_path, target)
    finally:
        temporary_path.unlink(missing_ok=True)
    return len(files)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    args = parser.parse_args()
    root = args.root.resolve()
    version, code = release_version(root)
    apk = root / "android" / "NamasteBuddha.apk"
    desktop = root / "dist_v48" / "NamasteBuddha"
    if not apk.is_file() or not desktop.is_dir():
        raise FileNotFoundError("Verified APK or desktop build output is missing")

    stem = f"NamasteBuddha-v{version}-build{code}"
    named_apk = root / f"{stem}.apk"
    root_apk = root / "NamasteBuddha.apk"
    windows_zip = root / f"{stem}-Windows.zip"
    atomic_copy(apk, named_apk)
    atomic_copy(apk, root_apk)
    count = package_desktop(desktop, windows_zip)

    artifacts = {}
    for path in (apk, named_apk, root_apk, windows_zip, desktop / "NamasteBuddha.exe",
                 root / "mobile.html", desktop / "_internal" / "mobile.html",
                 root / "lang" / "en.json", desktop / "_internal" / "lang" / "en.json",
                 root / "lang" / "np.json", desktop / "_internal" / "lang" / "np.json"):
        artifacts[path.relative_to(root).as_posix()] = {"bytes": path.stat().st_size, "sha256": digest(path)}
    if artifacts["android/NamasteBuddha.apk"]["sha256"] != artifacts[named_apk.name]["sha256"]:
        raise ValueError("Named APK differs from verified Android APK")
    if artifacts["android/NamasteBuddha.apk"]["sha256"] != artifacts["NamasteBuddha.apk"]["sha256"]:
        raise ValueError("Root APK differs from verified Android APK")
    if artifacts["mobile.html"]["sha256"] != artifacts["dist_v48/NamasteBuddha/_internal/mobile.html"]["sha256"]:
        raise ValueError("Packaged desktop UI differs from source")

    evidence = {
        "version_name": version,
        "version_code": code,
        "windows_zip_entries": count,
        "windows_zip_crc": "pass",
        "apk_idsig_present": apk.with_name(apk.name + ".idsig").exists(),
        "artifacts": artifacts,
    }
    if evidence["apk_idsig_present"]:
        raise ValueError("APK signature sidecar must not be distributed")
    output = root / "ops" / "published" / f"release_{version.replace('.', '_')}_build{code}_evidence.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    print(f"VERSION={version}/{code}")
    print(f"APK={named_apk} {named_apk.stat().st_size} bytes")
    print(f"APK_SHA256={digest(named_apk)}")
    print(f"WINDOWS_ZIP={windows_zip} {windows_zip.stat().st_size} bytes")
    print(f"WINDOWS_ZIP_SHA256={digest(windows_zip)}")
    print(f"WINDOWS_ZIP_ENTRIES={count} CRC=PASS")
    print(f"EVIDENCE={output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
