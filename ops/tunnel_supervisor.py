"""Self-healing public tunnel for Namaste Buddha ERP.

Runs from the USB drive only. It keeps cloudflared alive through a WMI-detached
launcher, republishes the current quick-tunnel URL into the app's signed address
book (ntfy), and restarts the tunnel whenever health actually fails. No server
address is exposed in the client UI.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OPS = ROOT / "ops"
LOG = OPS / "tunnel_supervisor.log"
CLOUD_LOG = OPS / "cloudflared_supervisor.log"
LOCK = OPS / "tunnel_supervisor.lock"
START = OPS / "start_tunnel.py"
SERVICES = OPS / "start_services.py"
LAUNCHER = OPS / "launch_cloudflared_detached.vbs"
ORIGIN = "http://127.0.0.1:8789"
URL_RE = re.compile(r"https://(?!api\.)[a-z0-9-]+\.trycloudflare\.com")
EXPECTED_SHA = "A333A43976F41D559ACE9380CE6A772A478AC75A05CDFA76EFDC32E08EF71CD8"
EXPECTED_CODE = 52
TOPICS = (
    "https://ntfy.sh/nb-erp-c58a1d72f3",
    "https://ntfy.sh/nb-erp-b71d4e90a2",
)


def log(message: str) -> None:
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    with LOG.open("a", encoding="utf-8") as handle:
        handle.write(f"{stamp} {message}\n")


def env() -> dict[str, str]:
    result = dict(os.environ)
    result["TMP"] = str(ROOT / ".tmp")
    result["TEMP"] = str(ROOT / ".tmp")
    (ROOT / ".tmp").mkdir(exist_ok=True)
    return result


def http_ok(url: str) -> bool:
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/health", timeout=12) as response:
            if not 200 <= response.status < 300:
                return False
            body = response.read(4096).decode("utf-8", "replace")
            return '"service":"namaste-buddha"' in body.replace(" ", "")
    except Exception:
        return False


def native_ready(url: str) -> bool:
    """Only publish origins that serve the verified signed native APK."""
    import json
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/api/app/version", timeout=12) as response:
            if response.status != 200:
                return False
            meta = json.loads(response.read(4096).decode("utf-8", "replace"))
        return (int(meta.get("version_code") or 0) == EXPECTED_CODE
                and str(meta.get("apk_sha256") or "").upper() == EXPECTED_SHA)
    except Exception:
        return False


def pid_alive(pid: int) -> bool:
    if not pid:
        return False
    try:
        check = subprocess.run(["tasklist", "/FI", f"PID eq {pid}"],
                               capture_output=True, text=True, timeout=15)
        return str(pid) in check.stdout
    except Exception:
        return False


def terminate_pid(pid: int) -> None:
    try:
        subprocess.run(["taskkill", "/PID", str(pid), "/F", "/T"],
                       capture_output=True, text=True, timeout=20)
    except Exception as exc:
        log("terminate failed pid=" + str(pid) + " " + str(exc))


def launch_cloudflared() -> int:
    try:
        result = subprocess.run(
            ["cscript", "//nologo", str(LAUNCHER)], cwd=str(ROOT),
            capture_output=True, text=True, timeout=30, env=env(),
        )
        match = re.search(r"PID=(\d+)", result.stdout + result.stderr)
        if match:
            return int(match.group(1))
        log("launcher returned no PID: " + (result.stdout + result.stderr).strip()[:400])
    except Exception as exc:
        log("launcher failed: " + str(exc))
    return 0


def ensure_services() -> None:
    if http_ok(ORIGIN):
        return
    log("local mobile server down; starting services")
    subprocess.run([sys.executable, "-B", str(SERVICES)], cwd=str(ROOT),
                   capture_output=True, text=True, timeout=180, env=env())


def find_url(deadline: float) -> str:
    while time.monotonic() < deadline:
        try:
            text = CLOUD_LOG.read_text(encoding="utf-8", errors="replace")
            matches = URL_RE.findall(text)
            if matches:
                return matches[-1]
        except OSError:
            pass
        time.sleep(0.5)
    return ""


def publish(url: str) -> bool:
    result = subprocess.run(
        [sys.executable, "-B", str(START), "--url", url],
        cwd=str(ROOT), capture_output=True, text=True, timeout=180, env=env(),
    )
    log("publish " + url + " exit=" + str(result.returncode))
    if result.returncode != 0:
        log((result.stdout + result.stderr).strip()[:800])
        return False
    payload = url.encode("ascii")
    for topic in TOPICS:
        try:
            request = urllib.request.Request(
                topic, data=payload, headers={"Content-Type": "text/plain"}, method="POST"
            )
            with urllib.request.urlopen(request, timeout=10) as response:
                response.read(256)
            log("address-book publish ok " + topic.rsplit("/", 1)[-1])
        except Exception as exc:
            log("address-book publish failed " + topic.rsplit("/", 1)[-1] + ": " + str(exc))
    return True


def acquire_lock() -> None:
    if LOCK.exists():
        try:
            age = time.time() - LOCK.stat().st_mtime
            pid = int(LOCK.read_text(encoding="ascii").strip())
        except (OSError, ValueError):
            age, pid = 10_000, 0
        if pid_alive(pid) and age < 300:
            raise SystemExit("tunnel supervisor already running pid=" + str(pid))
        log("removing stale lock pid=" + str(pid))
        LOCK.unlink(missing_ok=True)
    LOCK.write_text(str(os.getpid()), encoding="ascii")


def main() -> int:
    acquire_lock()
    log("supervisor started pid=" + str(os.getpid()))
    try:
        while True:
            ensure_services()
            pid = launch_cloudflared()
            if not pid:
                time.sleep(5)
                continue
            log("cloudflared started pid=" + str(pid))
            url = find_url(time.monotonic() + 120)
            if not url:
                log("no tunnel URL; restarting")
                terminate_pid(pid)
                time.sleep(5)
                continue
            deadline = time.monotonic() + 180
            while time.monotonic() < deadline and not http_ok(url):
                if not pid_alive(pid):
                    break
                time.sleep(1)
            if not http_ok(url):
                log("tunnel never became healthy: " + url)
                terminate_pid(pid)
                time.sleep(5)
                continue
            if not native_ready(url):
                log("tunnel healthy but not serving native build " + str(EXPECTED_CODE) + ": " + url)
                terminate_pid(pid)
                time.sleep(5)
                continue
            if not publish(url):
                terminate_pid(pid)
                time.sleep(5)
                continue
            log("tunnel healthy " + url)
            failures = 0
            while True:
                time.sleep(10)
                if LOCK.exists():
                    try:
                        LOCK.write_text(str(os.getpid()), encoding="ascii")
                    except OSError:
                        pass
                if not pid_alive(pid):
                    log("cloudflared exited; restarting " + url)
                    break
                # A single slow edge probe is not an outage. Require three
                # consecutive failures before discarding a live URL.
                if http_ok(url) and native_ready(url):
                    failures = 0
                    continue
                failures += 1
                log(f"health probe failure {failures}/3 for {url}")
                if failures >= 3:
                    log("tunnel lost: " + url + "; restarting")
                    terminate_pid(pid)
                    time.sleep(5)
                    break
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
