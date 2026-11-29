from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path("F:/NamasteBuddhaERP")
OPS = ROOT / "ops"
NODE = Path(shutil.which("node") or "")
TOOL = ROOT / "tools" / "localtunnel" / "node_modules" / "localtunnel" / "bin" / "lt.js"
LOG = OPS / "localtunnel.log"
URL_FILE = OPS / "localtunnel_url.txt"
STATE = OPS / "localtunnel_state.json"
SUBDOMAIN = "namastebuddha-erp-2026"
URL_RE = re.compile(r"https://[a-z0-9-]+\.loca\.lt")
DETACHED = 0x00000008 | 0x00000200 | 0x08000000


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def main() -> int:
    if not NODE.is_file() or not TOOL.is_file():
        print("LOCALTUNNEL_MISSING node=" + str(NODE) + " tool=" + str(TOOL))
        return 2
    LOG.write_text("\n=== " + utc_now() + " launch ===\n", encoding="utf-8")
    with LOG.open("ab") as handle:
        proc = subprocess.Popen(
            [str(NODE), str(TOOL), "--port", "8789", "--subdomain", SUBDOMAIN],
            cwd=str(ROOT), stdin=subprocess.DEVNULL, stdout=handle,
            stderr=subprocess.STDOUT, creationflags=DETACHED,
        )
    url = ""
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        text = LOG.read_text(encoding="utf-8", errors="replace")
        matches = URL_RE.findall(text)
        if matches:
            url = matches[-1]
            break
        if proc.poll() is not None:
            print("LOCALTUNNEL_EXITED", proc.returncode)
            break
        time.sleep(1)
    if not url:
        print("LOCALTUNNEL_NO_URL")
        return 1
    published = subprocess.run(
        [sys.executable, "-B", str(OPS / "start_tunnel.py"), "--url", url],
        cwd=str(ROOT), capture_output=True, text=True, timeout=300,
    )
    print((published.stdout + published.stderr).strip())
    URL_FILE.write_text(url + "\n", encoding="ascii")
    STATE.write_text(json.dumps({
        "started_at": utc_now(), "pid": proc.pid, "url": url,
        "publish_exit": published.returncode,
    }, indent=2) + "\n", encoding="utf-8")
    print("LOCALTUNNEL_URL=" + url)
    print("LOCALTUNNEL_PID=" + str(proc.pid))
    return 0 if published.returncode == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
