"""Restart the localtunnel supervisor with no visible console."""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path("F:/NamasteBuddhaERP")
OPS = ROOT / "ops"
LOCK = OPS / "localtunnel_supervisor.lock"
LOG = OPS / "localtunnel_supervisor_restart.log"
PYTHONW = ROOT / "apk" / "devtools" / "python" / "pythonw.exe"
DETACHED = 0x00000008 | 0x00000200 | 0x08000000


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "restart"
    if mode in ("kill", "restart"):
        if LOCK.is_file():
            try:
                pid = int(LOCK.read_text(encoding="ascii").strip())
                subprocess.run(["taskkill", "/PID", str(pid), "/F", "/T"],
                               capture_output=True, timeout=30)
                print("KILLED_SUPERVISOR", pid, flush=True)
            except Exception as exc:
                print("SUPERVISOR_KILL_NOTE", type(exc).__name__, flush=True)
            LOCK.unlink(missing_ok=True)
    if mode not in ("start", "restart"):
        return 0
    env = os.environ.copy()
    tmp = ROOT / ".tmp"
    tmp.mkdir(exist_ok=True)
    env.update({"TMP": str(tmp), "TEMP": str(tmp), "TMPDIR": str(tmp),
                "PYTHONDONTWRITEBYTECODE": "1"})
    with LOG.open("ab") as log_file:
        proc = subprocess.Popen(
            [str(PYTHONW), "-B", str(OPS / "localtunnel_supervisor.py")],
            cwd=str(ROOT), stdin=subprocess.DEVNULL, stdout=log_file,
            stderr=subprocess.STDOUT, creationflags=DETACHED, env=env,
        )
    print("SUPERVISOR_PID", proc.pid, flush=True)
    time.sleep(3)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
