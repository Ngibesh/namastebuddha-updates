from __future__ import annotations

import os
from pathlib import Path

HOME = Path.home()
ROOT = Path("F:/NamasteBuddhaERP")
CANDIDATES = [
    HOME / ".gradle",
    HOME / ".gradle-f",
    HOME / ".android",
    HOME / ".m2",
    HOME / "AppData" / "Local" / "Temp" / "opencode",
    HOME / "AppData" / "Local" / "Microsoft" / "Windows" / "INetCache",
    HOME / ".cache" / "pip",
    HOME / "AppData" / "Local" / "pip" / "Cache",
]
print("ROOT_EXISTS", ROOT.exists())
failures = 0
for path in CANDIDATES:
    exists = path.exists()
    count = 0
    if exists and path.is_dir():
        try:
            count = sum(1 for _ in path.rglob("*"))
        except OSError:
            count = -1
    print(f"{'PRESENT' if exists else 'ABSENT'} {path} entries={count}")
    if path.name in {".gradle", ".gradle-f", ".android"} and exists:
        failures += 1
print("FAILURES", failures)
raise SystemExit(1 if failures else 0)
