from __future__ import annotations

import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path("F:/NamasteBuddhaERP")
OPS = ROOT / "ops"
PYTHON = ROOT / "apk/devtools/python/python.exe"

TESTS = [
    "final_regression.py",
    "verify_live_tunnel_native.py",
    "verify_desktop_live.py",
    "verify_new_ui_requirements.py",
    "verify_ios_native_contract.py",
    "verify_no_device_project_files.py",
    "test_native_android_core.py",
    "test_mobile_workflow_parity.py",
    "test_android_security.py",
    "test_release_pipeline.py",
    "test_desktop_update.py",
    "verify_download_qr.py",
    "verify_server_links.py",
    "verify_new_apk_icon.py",
    "verify_native_no_wrapper.py",
    "validate_ios_signing_workflow.py",
    "verify_and_publish_native_apk.py",
]

TRANSPORT_GATES = {
    "final_regression.py",
    "verify_live_tunnel_native.py",
    "verify_server_links.py",
}
TRANSPORT_FAILURE = re.compile(
    r"\b530\b|\b502\b|error 1033|no healthy public origin|"
    r"public origin unreachable|tunnel never became healthy|cloudflared exited|"
    r"TUNNEL_READY=False",
    re.IGNORECASE,
)
MAX_TRANSPORT_ATTEMPTS = 4


def run(script: str, *args: str, timeout: int = 1800) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(PYTHON), "-B", str(OPS / script), *args],
        cwd=str(ROOT), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout,
    )


def print_tail(label: str, proc: subprocess.CompletedProcess[str]) -> None:
    out = (proc.stdout or "") + (proc.stderr or "")
    print(label, flush=True)
    for line in [line for line in out.splitlines() if line.strip()][-12:]:
        print("  ", line, flush=True)


def wait_for_origin_files(timeout: int = 90) -> bool:
    """Wait for the supervisor to publish both hidden-origin files."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if (ROOT / "public_url.txt").is_file() and (ROOT / "tunnel_url.txt").is_file():
            return True
        time.sleep(1)
    print("ORIGIN_FILES_MISSING", ROOT / "public_url.txt", ROOT / "tunnel_url.txt", flush=True)
    return False


def fresh_transport() -> bool:
    """Restart a single hidden origin before retrying a transport gate."""
    for script, args, attempts, timeout in (
        ("kill_tunnel_stack.py", (), 1, 600),
        ("launch_tunnel_supervisor.py", (), 3, 600),
        ("make_update_sheet.py", ("--live",), 1, 600),
    ):
        last = None
        for attempt in range(1, attempts + 1):
            last = run(script, *args, timeout=timeout)
            print("RETRY_SETUP", script, "ATTEMPT", attempt, "RC", last.returncode, flush=True)
            if last.returncode == 0:
                break
            if attempt < attempts:
                time.sleep(3)
        if last is None or last.returncode != 0:
            return False
    return wait_for_origin_files()


if "--fresh-tunnel" in sys.argv:
    for setup_name, setup_args, attempts in (
        ("kill_tunnel_stack.py", (), 1),
        ("launch_tunnel_supervisor.py", (), 3),
        ("make_update_sheet.py", ("--live",), 1),
    ):
        last = None
        for attempt in range(1, attempts + 1):
            last = run(setup_name, *setup_args, timeout=600)
            print("SETUP", setup_name, "ATTEMPT", attempt, "RC", last.returncode, flush=True)
            print_tail("SETUP_OUTPUT", last)
            if last.returncode == 0:
                break
            if attempt < attempts:
                time.sleep(3)
        if last is None or last.returncode != 0:
            raise SystemExit(f"fresh tunnel setup failed at {setup_name}")
    if not wait_for_origin_files():
        raise SystemExit("fresh tunnel setup did not publish origin files")

results = []
for name in TESTS:
    proc = run(name)
    out = (proc.stdout or "") + (proc.stderr or "")
    attempts_used = 1

    if (name in TRANSPORT_GATES and proc.returncode != 0
            and TRANSPORT_FAILURE.search(out)):
        for retry in range(2, MAX_TRANSPORT_ATTEMPTS + 1):
            print("TRANSPORT_RETRY", name, "ATTEMPT", retry, flush=True)
            if not fresh_transport():
                continue
            proc = run(name)
            out = (proc.stdout or "") + (proc.stderr or "")
            attempts_used = retry
            print("TEST", name, "RETRY_RC", proc.returncode, flush=True)
            print_tail("RETRY_OUTPUT", proc)
            if proc.returncode == 0:
                break

    tail = [line for line in out.splitlines() if line.strip()][-12:]
    results.append((name, proc.returncode))
    print(f"TEST {name} RC {proc.returncode} ATTEMPTS {attempts_used}", flush=True)
    for line in tail:
        print("  ", line, flush=True)

failures = [name for name, rc in results if rc != 0]
print("QA_SUITE_TESTS", len(results), "FAILURES", len(failures), flush=True)
for name in failures:
    print("QA_FAIL", name, flush=True)
raise SystemExit(1 if failures else 0)
