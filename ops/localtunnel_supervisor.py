"""Self-healing fallback public origin for Namaste Buddha ERP.

Cloudflare account-less quick tunnels expire every few minutes. This supervisor
keeps a localtunnel process alive, publishes its current HTTPS hostname through
start_tunnel.py (which also regenerates every QR and .url file), and replaces
the process only when it actually fails. The origin is transport only; no server
address appears in any client UI.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path("F:/NamasteBuddhaERP")
OPS = ROOT / "ops"
NODE = Path(shutil.which("node") or "")
TOOL = ROOT / "tools" / "localtunnel" / "node_modules" / "localtunnel" / "bin" / "lt.js"
LOG = OPS / "localtunnel_supervisor.log"
CHILD_LOG = OPS / "localtunnel.log"
LOCK = OPS / "localtunnel_supervisor.lock"
URL_FILE = OPS / "localtunnel_url.txt"
STATE = OPS / "localtunnel_state.json"
SUBDOMAIN = "namastebuddha-erp-2026"
URL_RE = re.compile(r"https://[a-z0-9-]+\.loca\.lt")
DETACHED = 0x00000008 | 0x00000200 | 0x08000000
MANIFEST = OPS / "published" / "update_manifest.json"


def expected_release() -> tuple[int, str]:
    """Read the authoritative signed release identity instead of pinning a stale hash."""
    data = json.loads(MANIFEST.read_text(encoding="utf-8-sig"))
    return int(data.get("version_code") or 0), str(data.get("apk_sha256") or "").upper()


EXPECTED_CODE, EXPECTED_SHA = expected_release()
PROBE_SECONDS = 20
PROBE_TIMEOUT = 30


def log(message: str) -> None:
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    with LOG.open("a", encoding="utf-8") as handle:
        handle.write(f"{stamp} {message}\n")


def pid_alive(pid: int) -> bool:
    if not pid:
        return False
    try:
        check = subprocess.run(["tasklist", "/FI", f"PID eq {pid}"],
                               capture_output=True, text=True, timeout=15)
        return str(pid) in check.stdout
    except Exception:
        return False


def kill_stray_localtunnels(keep_pid: int) -> None:
    """Stop only node processes running our localtunnel tool, never other node apps."""
    ps = (
        "Get-CimInstance Win32_Process -Filter \"Name = 'node.exe'\" | "
        "Where-Object { $_.CommandLine -like '*localtunnel*bin*lt.js*' } | "
        "Select-Object -ExpandProperty ProcessId"
    )
    try:
        result = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                                capture_output=True, text=True, timeout=30)
    except Exception as exc:
        log("stray scan failed: " + type(exc).__name__)
        return
    for line in result.stdout.splitlines():
        pid_text = line.strip()
        if not pid_text.isdigit():
            continue
        pid = int(pid_text)
        if pid == keep_pid:
            continue
        subprocess.run(["taskkill", "/PID", str(pid), "/F", "/T"],
                       capture_output=True, text=True, timeout=20)
        log("killed stray localtunnel pid=" + str(pid))


def launch() -> int:
    if not NODE.is_file() or not TOOL.is_file():
        log("node or localtunnel tool missing")
        return 0
    CHILD_LOG.write_text("\n=== launch ===\n", encoding="utf-8")
    with CHILD_LOG.open("ab") as handle:
        proc = subprocess.Popen(
            [str(NODE), str(TOOL), "--port", "8789", "--subdomain", SUBDOMAIN],
            cwd=str(ROOT), stdin=subprocess.DEVNULL, stdout=handle,
            stderr=subprocess.STDOUT, creationflags=DETACHED,
        )
    log("localtunnel started pid=" + str(proc.pid))
    return proc.pid


def wait_for_url(deadline: float) -> str:
    while time.monotonic() < deadline:
        try:
            matches = URL_RE.findall(CHILD_LOG.read_text(encoding="utf-8", errors="replace"))
            if matches:
                return matches[-1]
        except OSError:
            pass
        time.sleep(1)
    return ""


def healthy(url: str) -> bool:
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/health", timeout=PROBE_TIMEOUT) as response:
            if not 200 <= response.status < 300:
                return False
            body = response.read(4096).decode("utf-8", "replace")
            if '"service":"namaste-buddha"' not in body.replace(" ", ""):
                return False
        with urllib.request.urlopen(url.rstrip("/") + "/api/app/version", timeout=PROBE_TIMEOUT) as response:
            meta = json.loads(response.read(4096).decode("utf-8", "replace"))
        return (int(meta.get("version_code") or 0) == EXPECTED_CODE
                and str(meta.get("apk_sha256") or "").upper() == EXPECTED_SHA)
    except Exception:
        return False


def publish(url: str, pid: int) -> bool:
    result = subprocess.run(
        [sys.executable, "-B", str(OPS / "start_tunnel.py"), "--url", url],
        cwd=str(ROOT), capture_output=True, text=True, timeout=300,
    )
    log("publish " + url + " exit=" + str(result.returncode))
    if result.returncode != 0:
        log((result.stdout + result.stderr).strip()[:800])
        return False
    URL_FILE.write_text(url + "\n", encoding="ascii")
    STATE.write_text(json.dumps({
        "pid": pid, "url": url, "published_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }, indent=2) + "\n", encoding="utf-8")
    return True


def acquire_lock() -> None:
    if LOCK.exists():
        try:
            age = time.time() - LOCK.stat().st_mtime
            pid = int(LOCK.read_text(encoding="ascii").strip())
        except (OSError, ValueError):
            age, pid = 10_000, 0
        if pid_alive(pid) and age < 300:
            raise SystemExit("localtunnel supervisor already running pid=" + str(pid))
        LOCK.unlink(missing_ok=True)
    LOCK.write_text(str(os.getpid()), encoding="ascii")


def main() -> int:
    acquire_lock()
    log("supervisor started pid=" + str(os.getpid()))
    try:
        while True:
            pid = int(json.loads(STATE.read_text(encoding="utf-8")).get("pid") or 0) if STATE.exists() else 0
            url = URL_FILE.read_text(encoding="ascii").strip() if URL_FILE.exists() else ""
            if pid_alive(pid) and url and healthy(url):
                kill_stray_localtunnels(pid)
                log("adopted healthy origin " + url)
                failures = 0
                while True:
                    time.sleep(PROBE_SECONDS)
                    if not pid_alive(pid):
                        log("localtunnel exited; restarting " + url)
                        break
                    if healthy(url):
                        failures = 0
                        continue
                    failures += 1
                    log(f"origin probe failure {failures}/6 for {url}")
                    if failures >= 6:
                        log("origin unhealthy; restarting " + url)
                        subprocess.run(["taskkill", "/PID", str(pid), "/F", "/T"],
                                       capture_output=True, text=True, timeout=20)
                        break
                continue

            if pid:
                subprocess.run(["taskkill", "/PID", str(pid), "/F", "/T"],
                               capture_output=True, text=True, timeout=20)
            kill_stray_localtunnels(0)
            pid = launch()
            if not pid:
                time.sleep(10)
                continue
            url = wait_for_url(time.monotonic() + 120)
            if not url:
                log("no localtunnel URL")
                subprocess.run(["taskkill", "/PID", str(pid), "/F", "/T"],
                               capture_output=True, text=True, timeout=20)
                time.sleep(5)
                continue
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline and not healthy(url):
                if not pid_alive(pid):
                    break
                time.sleep(2)
            if not healthy(url) or not publish(url, pid):
                log("published origin never became healthy: " + url)
                subprocess.run(["taskkill", "/PID", str(pid), "/F", "/T"],
                               capture_output=True, text=True, timeout=20)
                time.sleep(5)
                continue
            log("origin healthy " + url)
    finally:
        if LOCK.exists():
            try:
                if LOCK.read_text(encoding="ascii").strip() == str(os.getpid()):
                    LOCK.unlink()
            except OSError:
                pass
        log("supervisor stopped")


if __name__ == "__main__":
    raise SystemExit(main())
