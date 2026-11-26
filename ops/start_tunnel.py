#!/usr/bin/env python3
"""Start (or reuse) a detached Cloudflare tunnel and publish the current URL.

All paths derive from this file. No Cloudflare account, token, or secret is
needed for an account-less quick tunnel. The discovered URL is written to the
canonical URL files, the update manifest, and the QR/install sheets.

Usage:
    python -B ops/start_tunnel.py
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

OPS_DIR = Path(__file__).resolve().parent
REPO_ROOT = OPS_DIR.parent
ORIGIN = "http://127.0.0.1:8789"
LOG_PATH = OPS_DIR / "cloudflared_tunnel.log"
STATE_PATH = OPS_DIR / "tunnel_state.json"
PUBLIC_URL_FILE = REPO_ROOT / "public_url.txt"
TUNNEL_URL_FILE = REPO_ROOT / "tunnel_url.txt"
UNIVERSAL_URL_FILE = REPO_ROOT / "universal_update_url.txt"
MANIFEST_FILE = OPS_DIR / "published" / "update_manifest.json"

URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_BREAKAWAY_FROM_JOB = 0x01000000
IS_WINDOWS = os.name == "nt"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def http_ok(url: str) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=5) as response:
            response.read(512)
            return 200 <= response.status < 300
    except (urllib.error.URLError, OSError):
        return False


def read_existing_url() -> str:
    try:
        return PUBLIC_URL_FILE.read_text(encoding="ascii").strip()
    except OSError:
        return ""


def existing_url_is_live() -> bool:
    url = read_existing_url()
    return bool(url) and http_ok(url + "/health")


def find_cloudflared() -> str | None:
    """Resolve the npm shim to the real cloudflared.exe before using Popen."""
    for candidate in ("cloudflared.exe", "cloudflared", "cloudflared.cmd"):
        found = shutil.which(candidate)
        if not found:
            continue
        if found.lower().endswith(".cmd"):
            # npm places a .cmd shim in the npm root and the native binary in
            # node_modules/<pkg>/bin. Popen cannot execute .cmd without a shell.
            npm_root = Path(found).resolve().parent
            native = npm_root / "node_modules" / "cloudflared" / "bin" / "cloudflared.exe"
            if native.is_file():
                return str(native)
            continue
        return found
    return None


def launch_detached(binary: str) -> int:
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    header = f"\n=== {utc_now()} launcher_pid={os.getpid()} ===\n".encode("utf-8")
    # Truncate so URL discovery can only see this launch's tunnel, never a URL
    # left behind by an earlier process.
    with LOG_PATH.open("wb") as log_file:
        log_file.write(header)
        log_file.flush()
        command = [binary, "tunnel", "--url", ORIGIN, "--no-autoupdate"]
        kwargs = {
            "cwd": str(REPO_ROOT),
            "stdin": subprocess.DEVNULL,
            "stdout": log_file,
            "stderr": subprocess.STDOUT,
            "close_fds": True,
            "env": env,
        }
        if IS_WINDOWS:
            flags = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
            try:
                proc = subprocess.Popen(command, creationflags=flags | CREATE_BREAKAWAY_FROM_JOB, **kwargs)
            except OSError:
                proc = subprocess.Popen(command, creationflags=flags, **kwargs)
        else:
            proc = subprocess.Popen(command, start_new_session=True, **kwargs)
    return proc.pid


def wait_for_url(timeout_seconds: float = 45.0) -> str | None:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        try:
            text = LOG_PATH.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        matches = URL_RE.findall(text)
        if matches:
            return matches[-1]
        time.sleep(0.5)
    return None


def publish_url(url: str) -> None:
    PUBLIC_URL_FILE.write_text(url + "\n", encoding="ascii")
    TUNNEL_URL_FILE.write_text(url + "\n", encoding="ascii")
    UNIVERSAL_URL_FILE.write_text(url + "/u\n", encoding="ascii")
    manifest = json.loads(MANIFEST_FILE.read_text(encoding="utf-8"))
    manifest["android_apk"] = url + "/NamasteBuddha.apk"
    manifest["ios_pwa"] = url + "/mobile"
    manifest["universal_update"] = url + "/u"
    manifest["api_base"] = url
    MANIFEST_FILE.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def regenerate_sheets() -> tuple[int, str]:
    result = subprocess.run(
        [sys.executable, "-B", str(OPS_DIR / "make_update_sheet.py")],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    return result.returncode, (result.stdout + result.stderr).strip()


def main() -> int:
    started_at = utc_now()
    state: dict = {"started_at": started_at, "origin": ORIGIN}
    args = sys.argv[1:]
    provided_url = args[args.index("--url") + 1] if "--url" in args and args.index("--url") + 1 < len(args) else ""
    if provided_url:
        url = provided_url.rstrip("/")
        healthy = http_ok(url + "/health")
        state.update({"action": "adopted-url", "url": url, "healthy": healthy})
        print(f"tunnel: adopted {url} healthy={healthy}")
        if not healthy:
            STATE_PATH.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
            return 1
    elif existing_url_is_live():
        url = read_existing_url()
        healthy = True
        state.update({"action": "reused-live-url", "url": url, "healthy": healthy})
        print(f"tunnel: reused live {url}")
    else:
        binary = find_cloudflared()
        if not binary:
            state.update({"action": "failed", "error": "cloudflared not found on PATH"})
            STATE_PATH.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
            print("tunnel: cloudflared not found")
            return 1
        pid = launch_detached(binary)
        state["pid"] = pid
        url = wait_for_url()
        if not url:
            state.update({"action": "failed", "error": "no tunnel URL in log", "log": str(LOG_PATH.relative_to(REPO_ROOT))})
            STATE_PATH.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
            print(f"tunnel: no URL found; see {LOG_PATH}")
            return 1
        deadline = time.monotonic() + 60.0
        healthy = False
        while time.monotonic() < deadline:
            healthy = http_ok(url + "/health")
            if healthy:
                break
            time.sleep(0.5)
        state.update({"action": "launched-detached", "url": url, "healthy": healthy})
        print(f"tunnel: launched pid={pid} url={url} healthy={healthy}")
        if not healthy:
            STATE_PATH.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
            return 1

    publish_url(url)
    return_code, output = regenerate_sheets()
    state.update({
        "finished_at": utc_now(),
        "url": url,
        "url_files": ["public_url.txt", "tunnel_url.txt", "universal_update_url.txt"],
        "manifest": "ops/published/update_manifest.json",
        "sheet_refresh_exit": return_code,
        "sheet_refresh_output": output[:1000],
    })
    STATE_PATH.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"published: {url}/u (sheet refresh exit={return_code})")
    return 0 if return_code == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
