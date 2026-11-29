"""Self-healing public tunnel for Namaste Buddha ERP.

Runs from the USB drive only. It keeps cloudflared alive through a WMI-detached
launcher, republishes the current quick-tunnel URL into the app's signed address
book (ntfy), and restarts the tunnel whenever health actually fails. No server
address is exposed in the client UI.
"""
from __future__ import annotations

import json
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
CLOUD = ROOT / "tools" / "cloudflared.exe"
ORIGIN = "http://127.0.0.1:8789"
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008
CREATE_BREAKAWAY_FROM_JOB = 0x01000000
URL_RE = re.compile(r"https://(?!api\.)[a-z0-9-]+\.trycloudflare\.com")
MANIFEST = OPS / "published" / "update_manifest.json"


def expected_release() -> tuple[int, str]:
    """Read the authoritative signed release identity instead of pinning a stale hash."""
    data = json.loads(MANIFEST.read_text(encoding="utf-8-sig"))
    return int(data.get("version_code") or 0), str(data.get("apk_sha256") or "").upper()


EXPECTED_CODE, EXPECTED_SHA = expected_release()
PROBE_INTERVAL_SECONDS = 20
PROBE_TIMEOUT_SECONDS = 30
# A large APK/ZIP download can briefly starve the edge probe. Do not discard a
# live quick-tunnel hostname because of transient congestion: the hostname is
# bound to the cloudflared process, and killing it guarantees a new URL (and a
# 1033 error for every QR code already printed).
MAX_CONSECUTIVE_PROBE_FAILURES = 30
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
        with urllib.request.urlopen(url.rstrip("/") + "/health", timeout=PROBE_TIMEOUT_SECONDS) as response:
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
        with urllib.request.urlopen(url.rstrip("/") + "/api/app/version", timeout=PROBE_TIMEOUT_SECONDS) as response:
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


def cloudflared_pids() -> list[int]:
    """Return live cloudflared PIDs without relying on a fragile shell quote."""
    try:
        check = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq cloudflared.exe", "/FO", "CSV", "/NH"],
            capture_output=True, text=True, timeout=15,
        )
    except Exception:
        return []
    pids: list[int] = []
    for line in check.stdout.splitlines():
        columns = [part.strip('"') for part in line.split('","')]
        if len(columns) < 2:
            continue
        try:
            pids.append(int(columns[1]))
        except ValueError:
            continue
    return pids


def adopted_cloudflared_pid() -> int:
    """Find the process behind an adopted tunnel, if one is still running."""
    try:
        import json
        state = json.loads((OPS / "tunnel_state.json").read_text(encoding="utf-8"))
        pid = int(state.get("pid") or 0)
    except (OSError, ValueError, TypeError):
        pid = 0
    if pid_alive(pid):
        return pid
    pids = cloudflared_pids()
    return pids[0] if pids else 0


def terminate_pid(pid: int) -> None:
    try:
        subprocess.run(["taskkill", "/PID", str(pid), "/F", "/T"],
                       capture_output=True, text=True, timeout=20)
    except Exception as exc:
        log("terminate failed pid=" + str(pid) + " " + str(exc))


def terminate_all_cloudflared() -> None:
    try:
        subprocess.run(["taskkill", "/IM", "cloudflared.exe", "/F", "/T"],
                       capture_output=True, text=True, timeout=30)
    except Exception as exc:
        log("terminate all cloudflared failed: " + str(exc))


def current_url() -> str:
    try:
        return (ROOT / "tunnel_url.txt").read_text(encoding="ascii").strip()
    except OSError:
        return ""


def launch_cloudflared() -> int:
    """Launch cloudflared directly with no console window and no cmd.exe hop."""
    command = [str(CLOUD), "tunnel", "--url", ORIGIN, "--no-autoupdate",
               "--protocol", "http2", "--edge-ip-version", "4"]
    flags = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
    try:
        # Truncate stale URLs from earlier tunnels before discovering this
        # launch's hostname. Otherwise find_url() adopts a dead URL.
        with CLOUD_LOG.open("wb") as log_file:
            try:
                proc = subprocess.Popen(
                    command, cwd=str(ROOT), stdin=subprocess.DEVNULL,
                    stdout=log_file, stderr=subprocess.STDOUT, close_fds=True,
                    env=env(), creationflags=flags | CREATE_BREAKAWAY_FROM_JOB,
                )
            except OSError:
                proc = subprocess.Popen(
                    command, cwd=str(ROOT), stdin=subprocess.DEVNULL,
                    stdout=log_file, stderr=subprocess.STDOUT, close_fds=True,
                    env=env(), creationflags=flags,
                )
        return proc.pid
    except Exception as exc:
        log("cloudflared launch failed: " + str(exc))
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
            adopted = current_url()
            if adopted and http_ok(adopted) and native_ready(adopted):
                # A healthy existing tunnel (for example one just established by
                # ensure_tunnel.py) must be adopted instead of starting a second
                # cloudflared. Competing quick tunnels die within minutes.
                log("adopted healthy tunnel " + adopted)
                publish(adopted)
                pid = adopted_cloudflared_pid()
                log("adopted cloudflared pid=" + str(pid))
                failures = 0
                while True:
                    time.sleep(PROBE_INTERVAL_SECONDS)
                    if LOCK.exists():
                        try:
                            LOCK.write_text(str(os.getpid()), encoding="ascii")
                        except OSError:
                            pass
                    live_pid = pid if pid_alive(pid) else adopted_cloudflared_pid()
                    if not live_pid:
                        log("adopted cloudflared exited; restarting " + adopted)
                        break
                    pid = live_pid
                    if http_ok(adopted) and native_ready(adopted):
                        if failures:
                            log("adopted tunnel recovered after " + str(failures) + " probe failures")
                        failures = 0
                        continue
                    failures += 1
                    log(f"adopted health probe failure {failures}/{MAX_CONSECUTIVE_PROBE_FAILURES} for {adopted}")
                    if failures >= MAX_CONSECUTIVE_PROBE_FAILURES:
                        log("adopted tunnel unhealthy for too long; restarting " + adopted)
                        terminate_all_cloudflared()
                        time.sleep(5)
                        break
                continue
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
                time.sleep(PROBE_INTERVAL_SECONDS)
                if LOCK.exists():
                    try:
                        LOCK.write_text(str(os.getpid()), encoding="ascii")
                    except OSError:
                        pass
                if not pid_alive(pid):
                    log("cloudflared exited; restarting " + url)
                    break
                # A large file transfer can make the edge probe slow. Keep the
                # same hostname while the cloudflared process is alive; only
                # recycle it after a sustained outage, never after one timeout.
                if http_ok(url) and native_ready(url):
                    if failures:
                        log("tunnel recovered after " + str(failures) + " probe failures")
                    failures = 0
                    continue
                failures += 1
                log(f"health probe failure {failures}/{MAX_CONSECUTIVE_PROBE_FAILURES} for {url}")
                if failures >= MAX_CONSECUTIVE_PROBE_FAILURES:
                    log("tunnel lost for too long: " + url + "; restarting")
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
