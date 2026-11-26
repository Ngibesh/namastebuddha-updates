#!/usr/bin/env python3
"""One hidden base bootstrap for every Namaste Buddha client.

The desktop app calls this before it binds its own receipt server. The script
starts the two detached ERP listeners, waits until they answer /health, then
starts/adopts one Cloudflare tunnel and publishes the current public base. All
paths derive from this file, so a laptop restores everything from F: with a
single command and no manual server setup.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

OPS_DIR = Path(__file__).resolve().parent
ROOT = OPS_DIR.parent
SERVICES_SCRIPT = OPS_DIR / "start_services.py"
TUNNEL_SCRIPT = OPS_DIR / "ensure_tunnel.py"
SERVICE_STATE = OPS_DIR / "service_state.json"
TUNNEL_STATE = OPS_DIR / "tunnel_state.json"
BASE_STATE = OPS_DIR / "base_state.json"
PUBLIC_URL_FILE = ROOT / "public_url.txt"
BUNDLED_PYTHON = ROOT / "apk" / "devtools" / "python" / "python.exe"

DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_BREAKAWAY_FROM_JOB = 0x01000000
CREATE_NO_WINDOW = 0x08000000
IS_WINDOWS = os.name == "nt"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def relative(path: Path) -> str:
    try:
        return path.relative_to(ROOT).as_posix()
    except ValueError:
        return path.name


def select_python() -> str:
    if BUNDLED_PYTHON.is_file():
        return str(BUNDLED_PYTHON)
    if getattr(sys, "frozen", False):
        return ""
    return sys.executable


def port_is_listening(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def health(url: str) -> bool:
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/health", timeout=5) as response:
            if not (200 <= response.status < 300):
                return False
            body = response.read(4096).decode("utf-8", "replace")
            return '"service":"namaste-buddha"' in body.replace(" ", "")
    except Exception:
        return False


def run_script(script: Path, python_exe: str, args: list[str], timeout: int) -> tuple[int, str]:
    if not script.is_file() or not python_exe:
        return 127, f"missing script={relative(script)} or frozen interpreter without bundled Python"
    env = os.environ.copy()
    env["NAMASTE_BUDDHA_DATA_DIR"] = str(ROOT)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    try:
        result = subprocess.run(
            [python_exe, "-B", str(script), *args],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
            creationflags=(CREATE_NO_WINDOW if IS_WINDOWS else 0),
        )
        return result.returncode, (result.stdout + result.stderr).strip()
    except Exception as exc:
        return 1, f"{type(exc).__name__}: {str(exc)[:240]}"


def read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except Exception:
        return {}


def main() -> int:
    started_at = utc_now()
    python_exe = select_python()
    services_code, services_output = run_script(SERVICES_SCRIPT, python_exe, [], 180)
    tunnel_code, tunnel_output = run_script(TUNNEL_SCRIPT, python_exe, ["1"], 300)

    services_state = read_json(SERVICE_STATE)
    records = services_state.get("services", [])
    services_healthy = bool(records) and all(
        bool(item.get("health", {}).get("healthy")) for item in records
    )

    public_url = ""
    try:
        public_url = PUBLIC_URL_FILE.read_text(encoding="ascii").strip()
    except OSError:
        pass
    tunnel_healthy = bool(public_url) and health(public_url)

    state = {
        "schema_version": 1,
        "generated_at": started_at,
        "finished_at": utc_now(),
        "python": "bundled" if python_exe == str(BUNDLED_PYTHON) else ("system" if python_exe else "unavailable"),
        "services": {
            "healthy": services_healthy,
            "ports": [item.get("port") for item in records],
            "state": relative(SERVICE_STATE),
        },
        "tunnel": {
            "healthy": tunnel_healthy,
            "url": public_url,
            "state": relative(TUNNEL_STATE),
        },
        "healthy": services_healthy and tunnel_healthy,
        "service_launcher_exit": services_code,
        "tunnel_launcher_exit": tunnel_code,
        "logs": {
            "services": services_output[-4000:],
            "tunnel": tunnel_output[-4000:],
        },
    }
    BASE_STATE.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"SERVICES_HEALTHY={services_healthy}")
    print(f"TUNNEL_HEALTHY={tunnel_healthy}")
    print("BASE_HEALTHY=" + str(state["healthy"]).lower())
    print(f"state: {relative(BASE_STATE)}")
    return 0 if state["healthy"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
