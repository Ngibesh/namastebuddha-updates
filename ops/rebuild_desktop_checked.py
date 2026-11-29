"""Rebuild the desktop EXE with full captured output and artifact verification."""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path("F:/NamasteBuddhaERP")
OPS = ROOT / "ops"
PYTHON = ROOT / "apk/devtools/python/python.exe"
SPEC = ROOT / "NamasteBuddha.spec"
TMP = ROOT / ".tmp" / "pyinstaller"
STAGE_DIST = ROOT / "dist_v54_rebuild"
STAGE_BUILD = ROOT / "build_v54_rebuild"
FINAL_DIST = ROOT / "dist_v54" / "NamasteBuddha"
CREATE_NO_WINDOW = 0x08000000


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def main() -> int:
    TMP.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.update({
        "TMP": str(TMP), "TEMP": str(TMP), "TMPDIR": str(TMP),
        "PYINSTALLER_CONFIG_DIR": str(TMP / "pyinstaller_config"),
        "PYTHONDONTWRITEBYTECODE": "1",
    })
    for path in (STAGE_DIST, STAGE_BUILD):
        if path.exists():
            shutil.rmtree(path)
    cmd = [
        str(PYTHON), "-B", "-m", "PyInstaller", str(SPEC),
        "--clean", "--noconfirm",
        "--distpath", str(STAGE_DIST), "--workpath", str(STAGE_BUILD),
        "--log-level", "INFO",
    ]
    print("BUILD_CMD", " ".join(cmd), flush=True)
    result = subprocess.run(
        [str(c) for c in cmd], cwd=str(ROOT), env=env,
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=2400,
        creationflags=(CREATE_NO_WINDOW if os.name == "nt" else 0),
    )
    print("PYINSTALLER_RC", result.returncode, flush=True)
    print("STDOUT_TAIL", (result.stdout or "")[-12000:], flush=True)
    print("STDERR_TAIL", (result.stderr or "")[-6000:], flush=True)
    if result.returncode != 0:
        return result.returncode
    stage_exe = STAGE_DIST / "NamasteBuddha" / "NamasteBuddha.exe"
    final_exe = FINAL_DIST / "NamasteBuddha.exe"
    if not stage_exe.is_file():
        raise SystemExit(f"missing {stage_exe}")
    print("SOURCE_MAIN_MTIME", (ROOT / "main.py").stat().st_mtime, flush=True)
    print("OLD_EXE_MTIME", final_exe.stat().st_mtime if final_exe.is_file() else None, flush=True)
    print("STAGE_EXE_MTIME", stage_exe.stat().st_mtime, flush=True)
    print("OLD_EXE_SHA", sha256(final_exe) if final_exe.is_file() else "ABSENT", flush=True)
    print("STAGE_EXE_SHA", sha256(stage_exe), flush=True)
    if not final_exe.is_file():
        raise SystemExit("missing old final EXE; refusing to publish without comparison")
    if FINAL_DIST.exists():
        shutil.rmtree(FINAL_DIST)
    shutil.copytree(STAGE_DIST / "NamasteBuddha", FINAL_DIST)
    print("COPIED_EXE_SHA", sha256(FINAL_DIST / "NamasteBuddha.exe"), flush=True)
    publish = subprocess.run(
        [str(PYTHON), "-B", str(OPS / "publish_desktop.py")],
        cwd=str(ROOT), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=900,
        creationflags=(CREATE_NO_WINDOW if os.name == "nt" else 0),
    )
    print("PUBLISH_RC", publish.returncode, flush=True)
    print("PUBLISH_STDOUT", (publish.stdout or "")[-5000:], flush=True)
    print("PUBLISH_STDERR", (publish.stderr or "")[-3000:], flush=True)
    return 0 if publish.returncode == 0 else publish.returncode


if __name__ == "__main__":
    raise SystemExit(main())
