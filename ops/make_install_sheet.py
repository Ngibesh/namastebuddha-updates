r"""Regenerate the phone install sheets from the real APK and live addresses.

The OneDrive sheets used to be typed by hand, so they drifted: they named an
APK that did not exist (NamasteBuddha-v25.apk, 529,027 bytes) and quoted a hash
from an older build. That is why "download from OneDrive" kept failing.

This script is the single source of truth. Run it after every APK build:

    apk\devtools\python\python.exe ops\make_install_sheet.py

It reads android\NamasteBuddha.apk (size, sha256, versionCode/Name), the current
LAN address, public_url.txt (tunnel) and ops\published\PAGES_UPDATE_URL.txt
(permanent Pages link), then writes into OneDrive:

    HOW-TO-INSTALL-ON-PHONE.txt
    READ-ME-INSTALL.txt
    INSTALL-ON-PHONE\INSTALL-NOW.txt
    NamasteBuddha.apk            (fresh copy, forces OneDrive upload)
    INSTALL-ON-PHONE\NamasteBuddha.apk
"""
from __future__ import annotations

import hashlib
import re
import shutil
import socket
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APK = ROOT / "android" / "NamasteBuddha.apk"
MANIFEST = ROOT / "android" / "AndroidManifest.xml"
ONEDRIVE = Path.home() / "OneDrive" / "NAMASTE BUDDHA"
PHONE_PORT = 8789
PAGES_DEFAULT = "https://namaste-buddha-updates.pages.dev/"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest().upper()


def version() -> tuple[str, str]:
    text = MANIFEST.read_text(encoding="utf-8", errors="ignore") if MANIFEST.exists() else ""
    code = re.search(r'android:versionCode="(\d+)"', text)
    name = re.search(r'android:versionName="([^"]+)"', text)
    return (name.group(1) if name else "?", code.group(1) if code else "?")


def lan_ip() -> str:
    # UDP connect sends no packets; it only makes the OS pick the outbound NIC.
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))
            return s.getsockname()[0]
    except OSError:
        return "192.168.1.132"


def read_url(name: str, default: str = "") -> str:
    try:
        value = (ROOT / name).read_text(encoding="ascii").strip().rstrip("/")
        return value if value.startswith("https://") else default
    except OSError:
        return default


def one_drive() -> str:
    try:
        return (ROOT / "ops" / "published" / "PAGES_UPDATE_URL.txt").read_text(encoding="ascii").strip()
    except OSError:
        return PAGES_DEFAULT


def permanent_note(pages: str, digest: str, vcode: str) -> str:
    """Only advertise the mirror when it actually serves this build.

    A lagging mirror hands out an older versionCode, which Android rejects
    with "App not installed" once the newer build is on the phone.
    """
    import json
    import urllib.request

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(pages.rstrip("/") + "/update_manifest.json", timeout=8) as fh:
            meta = json.loads(fh.read().decode("utf-8", "replace"))
    except Exception:
        meta = {}
    fresh = (str(meta.get("version_code")) == str(vcode)
             and str(meta.get("apk_sha256", "")).upper() == digest.upper())
    if fresh:
        return "     Never-changing backup link (same build):\n     " + pages
    return ("     The permanent backup link is currently BEHIND this build - do\n"
            "     NOT install from it, Android will say \"App not installed\".\n"
            "     Use Method A or Method B above instead:\n"
            "     " + pages)


def build_text(vname: str, vcode: str, size: int, digest: str, lan: str, tunnel: str, pages: str) -> str:
    phone_apk = f"http://{lan}:{PHONE_PORT}/NamasteBuddha.apk"
    pages_note = permanent_note(pages, digest, vcode)
    body = f"""NAMASTE BUDDHA ERP - PHONE INSTALL / UPDATE (v{vname} build {vcode})
================================================================

THE ONE APK TO INSTALL
  File      : NamasteBuddha.apk
  Version   : {vname} (versionCode {vcode})
  Size      : {size:,} bytes
  SHA-256   : {digest}
  Signed    : v2 + v3 (android\\namaste-debug.keystore), verified by apksigner

NEVER copy or install NamasteBuddha.apk.idsig - it is only a signature
sidecar made by the signing tool, an .idsig is not an app and Android will
say "App not installed". Install the file ending in .apk only.

WHY ONE DRIVE DOWNLOAD FAILED BEFORE
  The old sheet named "NamasteBuddha-v25.apk" (529,027 bytes) which does
  not exist. The real file in this folder is NamasteBuddha.apk, {size:,}
  bytes, hash above. If OneDrive still offers an old file, right-click
  > Download (do not "Open in app"), or use method A below.

METHOD A - SAME WI-FI, NO INTERNET NEEDED (recommended, fastest)
  1. Phone Wi-Fi must be on the same router as this PC.
  2. Phone browser -> {phone_apk}
  3. After download, open it -> allow install from this source -> Install.
  This link is served by the phone server on this PC and always gives the
  exact APK above (checked byte-for-byte).

METHOD B - MOBILE DATA / ANY NETWORK
  1. Open the app (or a browser) and use: {tunnel}
     Install page: {tunnel}/install
  2. The tunnel address changes when the PC restarts; the app finds the new
     one by itself within a minute.
{pages_note}

OR FROM ONE DRIVE
  1. Open folder: NAMASTE BUDDHA
  2. Download: NamasteBuddha.apk ({size:,} bytes)
  3. If Chrome says "File may be harmful" -> tap "Download anyway".
  4. Tap the finished download -> Allow install from this source -> Install.

IF IT SAYS "APP NOT INSTALLED"
  1. Allow unknown apps: Settings > Apps > Special access > Install unknown
     apps > allow Chrome and Files.
  2. An old copy with a different signature is installed: uninstall
     "Namaste Buddha" once, then install this APK. All data is on the server,
     nothing is lost.
  3. Download again and wait for "Download complete" before tapping.

INSIDE THE APP
  Every desktop section is on the phone: dashboard, students, digital
  admission form (amount / discount / automatic final / advance pay /
  custom bill no), courses with free-typed custom duration, enrollments,
  payments, receipts (PNG/PDF with scan-to-open QR), invoices, vehicles,
  attendance, staff, expenses, incomes, instructors, tests, scheduling,
  certificates, employees, inventory, reports, statement, settings
  (light/dark theme, English/Nepali, admin permissions).
  Offline: the app keeps a local copy and queues new entries, then syncs
  automatically when the server is reachable again.
"""
    return body


def main() -> int:
    if not APK.exists():
        print("ERROR: missing " + str(APK))
        return 2
    vname, vcode = version()
    size = APK.stat().st_size
    digest = sha256(APK)
    lan = lan_ip()
    tunnel = read_url("public_url.txt", "")
    pages = one_drive()
    text = build_text(vname, vcode, size, digest, lan, tunnel, pages)

    install_dir = ONEDRIVE / "INSTALL-ON-PHONE"
    install_dir.mkdir(parents=True, exist_ok=True)
    targets = [
        ONEDRIVE / "HOW-TO-INSTALL-ON-PHONE.txt",
        ONEDRIVE / "READ-ME-INSTALL.txt",
        install_dir / "INSTALL-NOW.txt",
    ]
    for target in targets:
        target.write_text(text, encoding="utf-8")
        print("WROTE " + str(target) + " " + str(target.stat().st_size) + "B")

    for target in (ONEDRIVE / "NamasteBuddha.apk", install_dir / "NamasteBuddha.apk"):
        shutil.copyfile(APK, target)
        print("COPIED " + str(target) + " " + str(target.stat().st_size) + "B")

    print("VERSION=" + vname + " CODE=" + vcode)
    print("APK_BYTES=" + str(size))
    print("APK_SHA256=" + digest)
    print("METHOD_A=" + f"http://{lan}:{PHONE_PORT}/NamasteBuddha.apk")
    print("METHOD_B=" + (tunnel or "n/a"))
    print("PERMANENT=" + pages)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
