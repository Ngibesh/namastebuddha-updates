from __future__ import annotations

import json
from pathlib import Path

ROOT = Path("F:/NamasteBuddhaERP")
manifest = json.loads((ROOT / "ops/published/update_manifest.json").read_text(encoding="utf-8"))
APK_SHA = str(manifest["apk_sha256"]).upper()
DESKTOP_SHA = str(manifest["desktop_sha256"]).upper()

files = [
    "ops/tunnel_supervisor.py",
    "ops/localtunnel_supervisor.py",
    "ops/ensure_tunnel.py",
    "ops/update_final_state.py",
    "ops/finalize_state.py",
]
old_shas = [
    "82443FB8A28134ED6C16A78F9AAEC388E732F014B3A797251FE6A81103952018",
    "7749BEC6709E557D4E374BD8E2BBE6F89A66400D27858032B8398963ACDC93A5",
]
for rel in files:
    path = ROOT / rel
    if not path.is_file():
        print("SKIP", rel)
        continue
    text = path.read_text(encoding="utf-8", errors="replace")
    before = text
    for old in old_shas:
        text = text.replace(old, APK_SHA if old.startswith("82443") else DESKTOP_SHA)
    if text != before:
        path.write_text(text, encoding="utf-8")
    print("SYNCED", rel, text != before)
