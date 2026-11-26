"""Build a privacy-minimized public bootstrap seed for the APK / PWA.

The default seed is deliberately small: it contains active driving-package
reference data and safe server-discovery URLs only.  Package labels, duration
and list price remain available for offline selectors, but descriptions, notes,
identities, contacts, users/audit, financial history and report URLs are never
read or exported.  The database is opened read-only; no API calls or temporary
sessions are made, and there is no authenticated/private snapshot mode.

Private ERP data remains on the server and in a device's authenticated cache
after a real staff login.  It must never be copied into this public seed, the
APK assets, the published folder or the OneDrive bootstrap copy.

Usage (the PC server may be running or off):
    apk/devtools/python/python.exe ops/make_apk_seed.py
    apk/devtools/python/python.exe ops/make_apk_seed.py --base https://erp.example/

``--base`` only advertises a public server origin for discovery.  It is never
queried.  Credential-bearing, loopback and API/report URLs are rejected.
"""
from __future__ import annotations

import argparse
import datetime
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import socket
import sqlite3
import sys
import tempfile
import urllib.parse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from database import find_mero_package  # noqa: E402

DB_PATH = str(ROOT / "erp.db")
OUT_APK = str(ROOT / "android" / "assets" / "seed.json")
OUT_PUBLISHED = str(ROOT / "ops" / "published" / "seed.json")
ONEDRIVE = str(Path.home() / "OneDrive" / "NAMASTE BUDDHA" / "seed.json")
TOKEN_FILE = str(ROOT / "onedrive_seed_url.txt")

COURSE_PATH = "/api/courses"
PUBLIC_COURSE_KEYS = ("id", "name", "duration_days", "fee", "active", "deleted")
MAX_PUBLIC_COURSES = 500
MAX_PACKAGE_LABEL = 120

# A package label is reference text, not a notes field.  Reject labels that look
# like contact details or capability links rather than publishing them.
_UNSAFE_PACKAGE_LABEL = re.compile(
    r"https?://|www\.|[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}|"
    r"\+?\d[\d\s().-]{7,}\d",
    re.IGNORECASE,
)
_ONEDRIVE_SHORT_LINK = re.compile(r"/(?:u/|b/)?s![A-Za-z0-9_-]+$")


def _package_label(value):
    if not isinstance(value, str):
        return None
    label = " ".join(value.split())
    if not label or len(label) > MAX_PACKAGE_LABEL:
        return None
    if _UNSAFE_PACKAGE_LABEL.search(label):
        return None
    return label


def _whole_number(value):
    try:
        return max(0, int(float(value)))
    except (TypeError, ValueError, OverflowError):
        return 0


def _package_fee(value):
    try:
        fee = float(value or 0)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    if not math.isfinite(fee) or fee < 0:
        return 0.0
    return round(fee, 2)


def _package_duration(value):
    if isinstance(value, bool):
        return None
    try:
        days = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(days) or not days.is_integer() or not 1 <= days <= 3650:
        return None
    return int(days)


def load_public_courses(db_path=DB_PATH):
    """Read only the package fields that are safe for an unauthenticated seed.

    Any database/schema error fails closed to an empty catalogue.  The SELECT
    never joins student, enrollment, payment, user or audit tables.
    """
    path = Path(db_path)
    if not path.is_file():
        return []
    conn = None
    try:
        conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only = ON")
        rows = conn.execute(
            "SELECT id, name, type, duration_days, fee FROM courses "
            "WHERE COALESCE(active,0)=1 AND COALESCE(deleted,0)=0 "
            "ORDER BY name COLLATE NOCASE, id LIMIT ?",
            (MAX_PUBLIC_COURSES,),
        ).fetchall()
        courses = []
        for row in rows:
            course_id = _whole_number(row["id"])
            label = _package_label(row["name"])
            duration_days = _package_duration(row["duration_days"])
            spec = find_mero_package(label, row["type"]) if label else None
            if not course_id or spec is None or duration_days is None:
                continue
            courses.append({
                "id": course_id,
                "name": spec["name"],
                "duration_days": duration_days,
                "fee": _package_fee(row["fee"]),
                "active": 1,
                "deleted": 0,
            })
        return courses
    except (OSError, sqlite3.Error, ValueError):
        return []
    finally:
        if conn is not None:
            conn.close()


def safe_source_url(value):
    """Return a credential-free discovery URL, or ``None`` if it is unsafe."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    try:
        parts = urllib.parse.urlsplit(value)
        host = (parts.hostname or "").lower().rstrip(".")
        port = parts.port
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not host:
        return None
    if parts.username is not None or parts.password is not None:
        return None
    if parts.query or parts.fragment or (port is not None and port <= 0):
        return None
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None and (address.is_loopback or address.is_unspecified or address.is_multicast):
        return None
    if host in ("localhost", "localhost.localdomain"):
        return None

    path = parts.path.rstrip("/")
    if path in ("", "/seed.json"):
        pass
    elif host == "1drv.ms" and _ONEDRIVE_SHORT_LINK.fullmatch(parts.path):
        # A short Anyone-with-the-link discovery URL is allowed only without a
        # query string (which could contain an authkey or other credential).
        path = parts.path
    else:
        return None
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, "", ""))


def _lan_origin():
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            probe.connect(("8.8.8.8", 80))
            address = probe.getsockname()[0]
        finally:
            probe.close()
        ip = ipaddress.ip_address(address)
        if ip.is_private and not ip.is_loopback:
            return "http://%s:8789" % address
    except (OSError, ValueError):
        pass
    return ""


def _read_source(path):
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read(4096).strip()
    except (OSError, UnicodeError):
        return ""


def discover_sources(base=None, root=None):
    """Collect safe public origins without making an HTTP request."""
    if root is None:
        root = ROOT
        token_file = Path(TOKEN_FILE)
    else:
        root = Path(root)
        token_file = root / "onedrive_seed_url.txt"
    candidates = [base] if base else []
    candidates.append(_read_source(token_file))
    candidates.append(_lan_origin())
    candidates.append(_read_source(root / "tunnel_url.txt"))

    sources = []
    for candidate in candidates:
        safe = safe_source_url(candidate)
        if safe and safe not in sources:
            sources.append(safe)
    return sources


def build_public_seed(db_path=DB_PATH, sources=None):
    """Construct the public seed from an allowlist, never from an API dump."""
    safe_sources = []
    for source in sources or []:
        safe = safe_source_url(source)
        if safe and safe not in safe_sources:
            safe_sources.append(safe)
    return {
        "format": 1,
        "kind": "public-bootstrap",
        "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "product": "Namaste Buddha Driving School ERP",
        "sources": safe_sources,
        "paths": {COURSE_PATH: {"courses": load_public_courses(db_path)}},
    }


def write_public_seed(raw, destination):
    """Atomically replace one public copy with the already-sanitized JSON."""
    path = Path(destination)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".seed-", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--base",
        default=None,
        help="public server origin to advertise for discovery only (never queried)",
    )
    args = parser.parse_args(argv)

    seed = build_public_seed(DB_PATH, discover_sources(args.base))
    raw = json.dumps(seed, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    try:
        write_public_seed(raw, OUT_APK)
    except OSError as exc:
        print("Refusing to continue: APK seed could not be written (%s)." % exc)
        return 1

    for destination in (OUT_PUBLISHED, ONEDRIVE):
        try:
            write_public_seed(raw, destination)
            print("seed written    :", destination)
        except OSError as exc:
            print("skip %s (%s)" % (destination, exc))

    courses = seed["paths"][COURSE_PATH]["courses"]
    print("seed kind       : public-bootstrap (staff login required for private data)")
    print("seed package rows:", len(courses))
    print("seed sources    :", len(seed["sources"]))
    print("seed bytes      :", len(raw.encode("utf-8")))
    print("seed generated  :", seed["generated_at"])
    print("seed written    :", OUT_APK)
    return 0


if __name__ == "__main__":
    sys.exit(main())
