from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path("F:/NamasteBuddhaERP")
OPS = ROOT / "ops"
LOCK = OPS / "native_full_build.lock"
LOG = OPS / "native_full_build.log"


def acquire() -> bool:
    for _ in range(2):
        try:
            fd = os.open(LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, (str(os.getpid()) + "\n").encode("ascii"))
            os.close(fd)
            return True
        except FileExistsError:
            if time.time() - LOCK.stat().st_mtime > 7200:
                LOCK.unlink(missing_ok=True)
                continue
            deadline = time.monotonic() + 7200
            while LOCK.exists() and time.monotonic() < deadline:
                time.sleep(5)
            return False
    return False


if not acquire():
    print("SKIP duplicate full build")
    sys.exit(0)

STEPS = [
    "ops/manual_step1_aapt2.py",
    "ops/manual_step2_kotlinc.py",
    "ops/manual_apk/drive_manual_kotlinc.py",
    "ops/manual_step3_d8.py",
    "ops/manual_apk/drive_manual_d8.py",
    "ops/use_direct_dex_output.py",
    "ops/manual_step5_package_sign.py",
]

try:
    with LOG.open("w", encoding="utf-8") as handle:
        for name in STEPS:
            print("STEP", name, flush=True)
            result = subprocess.run(
                [sys.executable, "-B", str(ROOT / name)],
                cwd=str(ROOT), stdout=handle, stderr=subprocess.STDOUT, timeout=7200,
            )
            handle.write(f"EXIT {name} {result.returncode}\n")
            handle.flush()
            if result.returncode != 0:
                print("FAILED", name, result.returncode)
                sys.exit(result.returncode)
    lines = LOG.read_text(encoding="utf-8", errors="replace").splitlines()
    print("BUILD_LOG_LINES", len(lines))
    print("\n".join(lines[-60:]))
finally:
    LOCK.unlink(missing_ok=True)
