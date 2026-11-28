"""Launch (and, if needed, relaunch) a public quick tunnel until /health is green.

Quick tunnels rarely fail registration, but when they do cloudflared exits after
"context deadline exceeded". Regression and device update checks need a live
public base, so this wrapper retries with a fresh tunnel instead of accepting a
dead URL.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
START = HERE / "start_tunnel.py"
URL_RE = re.compile(r"https://(?!api\.)[a-z0-9-]+\.trycloudflare\.com")
TOPICS = (
    "https://ntfy.sh/nb-erp-c58a1d72f3",
    "https://ntfy.sh/nb-erp-b71d4e90a2",
)
EXPECTED_SHA = "F53A8ACEBFCB0AFD6757A7A2A95FCD79977528B71282EFD02F09303AAC971173"
EXPECTED_CODE = 52


def healthy(url: str) -> bool:
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/health", timeout=5) as response:
            if not (200 <= response.status < 300):
                return False
            body = response.read(4096).decode("utf-8", "replace")
            return '"service":"namaste-buddha"' in body.replace(" ", "")
    except Exception:
        return False


def native_ready(url: str) -> bool:
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/api/app/version", timeout=12) as response:
            meta = json.loads(response.read(4096).decode("utf-8", "replace"))
        return (int(meta.get("version_code") or 0) == EXPECTED_CODE
                and str(meta.get("apk_sha256") or "").upper() == EXPECTED_SHA)
    except Exception:
        return False


def publish_address_book(url: str) -> None:
    """Publish the healthy origin where native clients discover it."""
    for topic in TOPICS:
        try:
            request = urllib.request.Request(
                topic,
                data=url.encode("ascii"),
                headers={"Content-Type": "text/plain"},
                method="POST",
            )
            with urllib.request.urlopen(request, timeout=15) as response:
                response.read(256)
                print("ADDRESS_BOOK_OK=" + topic.rsplit("/", 1)[-1], flush=True)
        except Exception as exc:
            print("ADDRESS_BOOK_FAIL=%s %s" % (topic.rsplit("/", 1)[-1], type(exc).__name__), flush=True)


def launch_once() -> str:
    result = subprocess.run(
        [sys.executable, "-B", str(START)],
        cwd=str(ROOT), capture_output=True, text=True, timeout=240,
    )
    print((result.stdout + result.stderr).strip(), flush=True)
    matches = URL_RE.findall(result.stdout + result.stderr)
    return matches[-1] if matches else ""


def main() -> int:
    attempts = int(sys.argv[1]) if len(sys.argv) > 1 else 5
    for attempt in range(1, attempts + 1):
        current = ""
        try:
            current = (ROOT / "tunnel_url.txt").read_text(encoding="ascii").strip()
        except OSError:
            pass
        if current and healthy(current) and native_ready(current):
            publish_address_book(current)
            print("TUNNEL_READY=" + current)
            return 0

        url = launch_once()
        if not url:
            print("TUNNEL_ATTEMPT=%d no URL" % attempt, flush=True)
            continue
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            if healthy(url):
                publish = subprocess.run(
                    [sys.executable, "-B", str(START), "--url", url],
                    cwd=str(ROOT), capture_output=True, text=True, timeout=120,
                )
                print((publish.stdout + publish.stderr).strip(), flush=True)
                if publish.returncode == 0 and healthy(url) and native_ready(url):
                    publish_address_book(url)
                    print("TUNNEL_READY=" + url)
                    return 0
                print("TUNNEL_ATTEMPT=%d publish recheck failed: %s" % (attempt, url), flush=True)
                break
            time.sleep(2)
        print("TUNNEL_ATTEMPT=%d not healthy: %s" % (attempt, url), flush=True)
    print("TUNNEL_READY=False")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
