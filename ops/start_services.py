#!/usr/bin/env python3
"""Detached launcher for the local Namaste Buddha ERP services.

Every path is derived from this file's own location, so the script works from
any working directory and contains no drive letters or hardcoded usernames.

On Windows the child servers are started with DETACHED_PROCESS +
CREATE_NEW_PROCESS_GROUP (and CREATE_BREAKAWAY_FROM_JOB when available) so
they keep running after this launcher -- and the calling shell -- exits.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

OPS_DIR = Path(__file__).resolve().parent
REPO_ROOT = OPS_DIR.parent
STATE_PATH = OPS_DIR / "service_state.json"
BUNDLED_PYTHON = REPO_ROOT / "apk" / "devtools" / "python" / "pythonw.exe"

SERVICES = (
    {"name": "mobile", "script": "start_mobile_server.py", "port": 8789},
    {"name": "desktop", "script": "_tmp_desktop_start.py", "port": 8787},
)

HEALTH_TIMEOUT_SECONDS = 30.0
HEALTH_POLL_INTERVAL = 0.5
CONNECT_TIMEOUT = 0.4
HTTP_TIMEOUT = 2.0

# Windows process-creation flags.
DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_BREAKAWAY_FROM_JOB = 0x01000000
CREATE_NO_WINDOW = 0x08000000
IS_WINDOWS = os.name == "nt"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def relative(path: Path) -> str:
    """Return a repo-relative POSIX path; never embed an absolute username path."""
    try:
        return path.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return path.name


def select_python() -> tuple[str, str, str]:
    """Prefer the repo's bundled interpreter when it exists."""
    if BUNDLED_PYTHON.is_file():
        return str(BUNDLED_PYTHON), "bundled", relative(BUNDLED_PYTHON)
    return sys.executable, "system", "<system>"


def port_is_listening(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=CONNECT_TIMEOUT):
            return True
    except OSError:
        return False


def listener_pid(port: int) -> int | None:
    """Best-effort PID lookup for an already-listening Windows TCP port.

    Prefer a wildcard bind (0.0.0.0/::) over a loopback-only helper listener;
    the ERP servers bind wildcard so phones on the LAN can reach them.
    """
    if not IS_WINDOWS:
        return None
    try:
        result = subprocess.run(
            ["netstat", "-ano", "-p", "tcp"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except Exception:
        return None
    wildcard_pid: int | None = None
    other_pid: int | None = None
    for line in result.stdout.splitlines():
        cols = line.split()
        if len(cols) < 5 or cols[3] != "LISTENING":
            continue
        local = cols[1]
        if not local.endswith(f":{port}"):
            continue
        pid_text = cols[4]
        if not pid_text.isdigit() or int(pid_text) <= 0:
            continue
        if local.startswith(("0.0.0.0:", "[::]:")):
            wildcard_pid = int(pid_text)
            break
        if other_pid is None:
            other_pid = int(pid_text)
    return wildcard_pid if wildcard_pid is not None else other_pid


def check_health(port: int) -> dict:
    """Check /health without recording response bodies (they can expose URLs)."""
    url = f"http://127.0.0.1:{port}/health"
    checked_at = utc_now()
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "ops-start-services/1.0"})
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response:
            status_code = int(response.status)
            response.read(2048)
        return {
            "healthy": 200 <= status_code < 300,
            "status_code": status_code,
            "checked_at": checked_at,
            "error": None,
        }
    except urllib.error.HTTPError as exc:
        return {
            "healthy": False,
            "status_code": int(exc.code),
            "checked_at": checked_at,
            "error": f"HTTP {exc.code}",
        }
    except Exception as exc:
        return {
            "healthy": False,
            "status_code": None,
            "checked_at": checked_at,
            "error": f"{type(exc).__name__}: {str(exc)[:160]}",
        }


def wait_for_health(port: int, proc: subprocess.Popen | None) -> dict:
    deadline = time.monotonic() + HEALTH_TIMEOUT_SECONDS
    health = check_health(port)
    while not health["healthy"] and time.monotonic() < deadline:
        if proc is not None and proc.poll() is not None:
            health["error"] = f"process exited with code {proc.returncode} before health became ready"
            health["checked_at"] = utc_now()
            break
        time.sleep(HEALTH_POLL_INTERVAL)
        health = check_health(port)
    return health


def launch(script_path: Path, python_exe: str, name: str, port: int) -> tuple[subprocess.Popen | None, dict]:
    out_path = OPS_DIR / f"service_{name}_{port}.out.log"
    err_path = OPS_DIR / f"service_{name}_{port}.err.log"
    started_at = utc_now()
    info: dict = {
        "stdout_log": relative(out_path),
        "stderr_log": relative(err_path),
        "launched_at": started_at,
        "launch_mode": "detached" if IS_WINDOWS else "new-session",
        "pid": None,
    }
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    header = f"\n=== {started_at} launcher_pid={os.getpid()} script={script_path.name} ===\n".encode("utf-8")
    command = [python_exe, "-B", str(script_path)]

    try:
        with open(out_path, "ab") as stdout_file, open(err_path, "ab") as stderr_file:
            stdout_file.write(header)
            stderr_file.write(header)
            stdout_file.flush()
            stderr_file.flush()
            kwargs = {
                "cwd": str(REPO_ROOT),
                "stdin": subprocess.DEVNULL,
                "stdout": stdout_file,
                "stderr": stderr_file,
                "close_fds": True,
                "env": env,
            }
            if IS_WINDOWS:
                base_flags = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
                try:
                    proc = subprocess.Popen(
                        command,
                        creationflags=base_flags | CREATE_BREAKAWAY_FROM_JOB,
                        **kwargs,
                    )
                except OSError as first_exc:
                    info["breakaway_note"] = (
                        "CREATE_BREAKAWAY_FROM_JOB unavailable: " + type(first_exc).__name__
                    )
                    proc = subprocess.Popen(command, creationflags=base_flags, **kwargs)
            else:
                proc = subprocess.Popen(command, start_new_session=True, **kwargs)
    except Exception as exc:
        info["launch_error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
        return None, info

    info["pid"] = proc.pid
    return proc, info


def main() -> int:
    generated_at = utc_now()
    python_exe, python_source, python_path = select_python()
    records = []

    for spec in SERVICES:
        port = spec["port"]
        script_path = REPO_ROOT / spec["script"]
        record: dict = {
            "name": spec["name"],
            "script": spec["script"],
            "port": port,
            "health_url": f"http://127.0.0.1:{port}/health",
            "pid": None,
            "action": None,
        }

        if port_is_listening(port):
            record["already_listening"] = True
            record["pid"] = listener_pid(port)
            record["action"] = "skipped: port already listening"
            record["health"] = check_health(port)
        elif not script_path.is_file():
            record["already_listening"] = False
            record["action"] = "failed: script not found"
            record["health"] = check_health(port)
        else:
            record["already_listening"] = False
            proc, launch_info = launch(script_path, python_exe, spec["name"], port)
            record.update(launch_info)
            record["action"] = "launched detached" if proc is not None else "failed: see launch_error"
            record["health"] = wait_for_health(port, proc)
            if proc is not None and proc.poll() is not None:
                record["exit_code"] = proc.returncode

        records.append(record)

    state = {
        "schema_version": 1,
        "generated_at": generated_at,
        "finished_at": utc_now(),
        "launcher_pid": os.getpid(),
        "python": {
            "source": python_source,
            "path": python_path,
            "version": ".".join(str(part) for part in sys.version_info[:3]),
        },
        "services": records,
    }
    STATE_PATH.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    for record in records:
        health = record["health"]
        print(
            f"{record['name']:8s} port={record['port']} pid={record['pid']} "
            f"action={record['action']} health={health['status_code']} healthy={health['healthy']}"
        )
    print(f"state: {relative(STATE_PATH)}")
    return 0 if all(record["health"]["healthy"] for record in records) else 1


if __name__ == "__main__":
    raise SystemExit(main())
