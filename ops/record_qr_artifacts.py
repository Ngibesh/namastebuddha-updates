from __future__ import annotations

import json
from pathlib import Path

path = Path("F:/NamasteBuddhaERP/.opencode/state.json")
state = json.loads(path.read_text(encoding="utf-8"))
nodes = {item["id"]: item for item in state["swarm"]}
qa = nodes["qa_verification"]
qa["evidence"] += [
    "Generated and decoded QR links for the current live origin: QR-APK-13.39-build52.png, QR-DESKTOP-13.39-build52.png, QR-UNIVERSAL_UPDATE-13.39-build52.png; verify_download_qr.py -> FAILURES 0.",
    "QR-LINKS.json records the live APK 21,844,429 bytes, desktop ZIP 94,975,144 bytes, and universal update URL.",
    "No iOS IPA QR was generated because no signed IPA exists; a fake IPA link was refused.",
]
blocker = (
    "No signed IPA exists and Windows cannot run xcodebuild; no IPA QR/link is offered. "
    "The current QR origin is a quick tunnel, not a permanent host."
)
if blocker not in qa["blockers"]:
    qa["blockers"].append(blocker)
path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print("QR_ARTIFACTS_RECORDED")
