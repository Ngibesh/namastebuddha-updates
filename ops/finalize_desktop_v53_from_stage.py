from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path("F:/NamasteBuddhaERP")
STAGE = ROOT / "dist_v53_rebuild" / "NamasteBuddha"
FINAL = ROOT / "dist_v53" / "NamasteBuddha"
PREVIOUS = ROOT / "dist_v52" / "NamasteBuddha" / "NamasteBuddha.exe"
PUBLISH = ROOT / "ops" / "publish_desktop.py"
CREATE_NO_WINDOW = 0x08000000


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def main() -> int:
    stage_exe = STAGE / "NamasteBuddha.exe"
    if not stage_exe.is_file():
        raise SystemExit(f"missing staged EXE: {stage_exe}")
    if FINAL.exists():
        shutil.rmtree(FINAL)
    FINAL.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(STAGE, FINAL)
    final_exe = FINAL / "NamasteBuddha.exe"
    stage_sha, final_sha = sha256(stage_exe), sha256(final_exe)
    print("STAGE_EXE_SHA", stage_sha)
    print("FINAL_EXE_SHA", final_sha)
    print("STAGE_FINAL_MATCH", stage_sha == final_sha)
    if stage_sha != final_sha:
        return 1
    if PREVIOUS.is_file():
        print("PREVIOUS_EXE_SHA", sha256(PREVIOUS))
    result = subprocess.run(
        ["python", "-B", str(PUBLISH)],
        cwd=str(ROOT), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=900,
        creationflags=(CREATE_NO_WINDOW if os.name == "nt" else 0),
    )
    print(result.stdout)
    print(result.stderr)
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
