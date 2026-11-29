from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path("F:/NamasteBuddhaERP")


def listener_pid(port: int) -> int | None:
    result = subprocess.run(["netstat", "-ano", "-p", "tcp"], capture_output=True, text=True, timeout=15)
    for line in result.stdout.splitlines():
        cols = line.split()
        if len(cols) >= 5 and cols[3] == "LISTENING" and cols[1].endswith(f":{port}"):
            pid = int(cols[4])
            if pid > 0:
                return pid
    return None


for port in (8787, 8789):
    pid = listener_pid(port)
    if pid:
        subprocess.run(["taskkill", "/PID", str(pid), "/F", "/T"], capture_output=True, timeout=30)
        print("KILLED", port, pid)

result = subprocess.run(
    [sys.executable, "-B", str(ROOT / "ops" / "start_services.py")],
    cwd=str(ROOT), capture_output=True, text=True, timeout=300,
)
print((result.stdout + result.stderr).strip())
print("START_EXIT", result.returncode)
raise SystemExit(result.returncode)
