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

URL_RE = re.compile(r"https://(?!api\.)[a-z0-9-]+\.trycloudflare\.com")
IS_WINDOWS = os.name == "nt"
VBS_PATH = OPS_DIR / "launch_tunnel_detached.vbs"
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008
CREATE_BREAKAWAY_FROM_JOB = 0x01000000


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def http_ok(url: str) -> bool:
    try:
        # A cache-buster prevents an intermediary from pinning an early 530
        # while the quick tunnel's edge hostname is still propagating.
        separator = "&" if "?" in url else "?"
        request = urllib.request.Request(
            url + separator + "_nb_probe=" + str(int(time.time() * 1000)),
            headers={"User-Agent": "NamasteBuddhaTunnelProbe/1.0"},
        )
        with urllib.request.urlopen(request, timeout=5) as response:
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
    if not url or not http_ok(url + "/health"):
        return False
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/health", timeout=5) as response:
            body = response.read(4096).decode("utf-8", "replace")
            return '"service":"namaste-buddha"' in body.replace(" ", "")
    except Exception:
        return False


def find_cloudflared() -> str | None:
    """Prefer the repo-local binary, then resolve the npm shim to its real exe."""
    for local in (REPO_ROOT / "tools" / "cloudflared.exe", OPS_DIR / "cloudflared.exe"):
        if local.is_file():
            return str(local)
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
    if IS_WINDOWS:
        # Kill any prior tunnel before reopening its log; otherwise Windows
        # refuses to truncate the file while the old process still holds it.
        subprocess.run(["taskkill", "/IM", "cloudflared.exe", "/F"],
                       capture_output=True, text=True, timeout=30, check=False)
    # Truncate so URL discovery can only see this launch's tunnel, never a URL
    # left behind by an earlier process.
    LOG_PATH.write_bytes(header)
    if IS_WINDOWS:
        # Launch cloudflared directly with CREATE_NO_WINDOW: no cmd.exe process,
        # no flashing console, and no WMI/VBS dependency. Breakaway keeps the
        # tunnel alive after the launcher shell exits.
        command = [binary, "tunnel", "--url", ORIGIN, "--no-autoupdate",
                   "--protocol", "http2", "--edge-ip-version", "4"]
        flags = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
        with LOG_PATH.open("ab") as log_file:
            try:
                proc = subprocess.Popen(
                    command, cwd=str(REPO_ROOT), stdin=subprocess.DEVNULL,
                    stdout=log_file, stderr=subprocess.STDOUT, close_fds=True,
                    env=env, creationflags=flags | CREATE_BREAKAWAY_FROM_JOB,
                )
            except OSError:
                proc = subprocess.Popen(
                    command, cwd=str(REPO_ROOT), stdin=subprocess.DEVNULL,
                    stdout=log_file, stderr=subprocess.STDOUT, close_fds=True,
                    env=env, creationflags=flags,
                )
        return proc.pid
    command = [binary, "tunnel", "--url", ORIGIN, "--no-autoupdate",
               "--protocol", "http2", "--edge-ip-version", "4"]
    with LOG_PATH.open("ab") as log_file:
        proc = subprocess.Popen(
            command,
            cwd=str(REPO_ROOT),
            stdin=subprocess.DEVNULL,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            close_fds=True,
            env=env,
            start_new_session=True,
        )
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
        # On Windows a detached `start /B` child can own the log handle while
        # its stdout lines stay buffered. cloudflared's local metrics endpoint
        # is authoritative and always exposes the assigned user hostname.
        try:
            with urllib.request.urlopen("http://127.0.0.1:20241/metrics", timeout=2) as response:
                metrics = response.read().decode("utf-8", "replace")
            hosts = URL_RE.findall(metrics)
            if hosts:
                return hosts[-1]
        except Exception:
            pass
        time.sleep(0.5)
    return None


def publish_url(url: str) -> None:
    PUBLIC_URL_FILE.write_text(url + "\n", encoding="ascii")
    TUNNEL_URL_FILE.write_text(url + "\n", encoding="ascii")
    UNIVERSAL_URL_FILE.write_text(url + "/u\n", encoding="ascii")
    manifest = json.loads(MANIFEST_FILE.read_text(encoding="utf-8"))
    # A permanent release asset (GitHub/Pages) must survive origin rotations.
    manifest["android_apk"] = manifest.get("apk_permanent_url") or url + "/NamasteBuddha.apk"
    manifest["ios_pwa"] = url + "/mobile"
    manifest["universal_update"] = url + "/u"
    manifest["api_base"] = url
    MANIFEST_FILE.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def regenerate_sheets() -> tuple[int, str]:
    """Refresh every published link and QR with the newly adopted origin."""
    outputs: list[str] = []
    return_code = 0
    for script in ("make_update_sheet.py", "generate_download_qr.py"):
        result = subprocess.run(
            [sys.executable, "-B", str(OPS_DIR / script)],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
        return_code = return_code or result.returncode
        outputs.append((result.stdout + result.stderr).strip())
    return return_code, "\n".join(outputs)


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
        deadline = time.monotonic() + 180.0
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
