from __future__ import annotations

"""Verify the permanent legacy handoff contract after the v54 source patch.

The original one-shot patch script is retained under
``ops/patch_legacy_update_flow_v54.py`` for provenance. Running this module is
now a read-only gate: the shipped WebView handoff must use the version-independent
latest-release manifest and durable, build-specific dismissal.
"""
from pathlib import Path

ROOT = Path("F:/NamasteBuddhaERP")
FILES = (ROOT / "mobile.html", ROOT / "android/assets/mobile.html")

NEEDLES = (
    "const PERMANENT_UPDATE_BASE = 'https://github.com/Ngibesh/namastebuddha-updates/releases/latest/download';",
    "function updateDismissalKey(candidate)",
    "localStorage.getItem('nb_update_dismissed') === updateDismissalKey(candidate)",
    "native.openExternal(candidate.apk_url)",
    "saved data stays on this device and syncs when connected",
)

failures = []
for path in FILES:
    text = path.read_text(encoding="utf-8", errors="replace")
    for needle in NEEDLES:
        if needle not in text:
            failures.append(f"{path}: {needle[:70]}")
    if "updateDismissedFor(candidate.version_name)" in text:
        failures.append(f"{path}: version-only dismissal still present")

for failure in failures:
    print("FAIL", failure)
print("PATCH_GATE_FILES", len(FILES), "FAILURES", len(failures))
raise SystemExit(1 if failures else 0)
