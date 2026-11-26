"""Apply a staged Namaste Buddha ERP desktop update after the app exits.

This helper is launched hidden by main.py. It only writes under the project
root on F: and never asks the user to click anything. It waits for the parent
PID to exit, then copies the verified staged package over the running install.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(os.environ.get("NAMASTE_BUDDHA_DATA_DIR") or Path(__file__).resolve().parent.parent)
LOG = ROOT / "ops" / "desktop_update_apply.log"
RESULT = ROOT / "ops" / "desktop_update_applied.json"


def log(message: str) -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as handle:
        handle.write(time.strftime("%Y-%m-%dT%H:%M:%S") + " " + message + "\n")


def alive(pid: int) -> bool:
    """Windows-aware PID probe; os.kill(pid, 0) reports generic OSError when gone."""
    if os.name == "nt":
        try:
            result = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                capture_output=True, text=True, timeout=5, check=False,
            )
            return str(pid) in result.stdout
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


def copy_one(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    last_error = None
    for _ in range(120):
        try:
            shutil.copy2(source, destination)
            return
        except OSError as exc:
            last_error = exc
            time.sleep(1)
    raise last_error or OSError(f"Could not copy {source}")


def merge_tree(source: Path, target: Path) -> None:
    for item in source.rglob("*"):
        relative = item.relative_to(source)
        destination = target / relative
        if item.is_dir():
            destination.mkdir(parents=True, exist_ok=True)
        elif item.is_file():
            copy_one(item, destination)


def main() -> int:
    if len(sys.argv) < 5:
        log("ERROR missing arguments: parent_pid target_dir source_dir build")
        return 2
    try:
        pid = int(sys.argv[1])
    except ValueError:
        log(f"ERROR invalid parent pid {sys.argv[1]!r}")
        return 2
    target = Path(sys.argv[2])
    source = Path(sys.argv[3])
    build = sys.argv[4]
    try:
        log(f"WAIT parent_pid={pid} build={build} source={source}")
        deadline = time.time() + 7 * 24 * 3600
        while alive(pid) and time.time() < deadline:
            time.sleep(1)
        if not source.is_dir() or not (source / "NamasteBuddha.exe").is_file():
            raise RuntimeError(f"Staged update is missing: {source}")
        log(f"APPLY build={build} target={target}")
        merge_tree(source, target)
        RESULT.write_text(json.dumps({
            "build": build,
            "target": str(target),
            "source": str(source),
            "applied_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "status": "APPLIED",
        }, indent=2) + "\n", encoding="utf-8")
        log(f"APPLIED build={build}")
        shutil.rmtree(source.parent, ignore_errors=True)
        return 0
    except Exception:
        log("ERROR\n" + traceback.format_exc())
        try:
            RESULT.write_text(json.dumps({
                "build": build,
                "status": "FAILED",
                "error": traceback.format_exc(),
            }, indent=2) + "\n", encoding="utf-8")
        except Exception:
            pass
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
