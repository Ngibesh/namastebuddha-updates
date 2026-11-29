from __future__ import annotations

import json
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path("F:/NamasteBuddhaERP")
STATE = ROOT / ".opencode/state.json"
DOC = ROOT / "ops/published/CLIENT_UPDATE_LINKS.md"


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=str(ROOT), check=True, capture_output=True,
                          text=True, encoding="utf-8", errors="replace").stdout.strip()


full = git("rev-parse", "HEAD")
short = git("rev-parse", "--short", "HEAD")
now = datetime.now(timezone(timedelta(hours=5, minutes=45))).replace(microsecond=0).isoformat()

state = json.loads(STATE.read_text(encoding="utf-8"))
state["updated_at"] = now
state["release"]["source_commit"] = full
state["release"]["source_commit_short"] = short
state["release"]["remote_push"] = {
    "pushed": True,
    "pushed_at": now,
    "target": "https://github.com/Ngibesh/namastebuddha-updates.git (master)",
}
STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

doc = DOC.read_text(encoding="utf-8")
doc = doc.replace(
    "- Milestone commit: release source commit on `master` with message `Release v13.40 build 53`",
    f"- Milestone commit: `{short}` (`Release v13.40 build 53`)",
)
DOC.write_text(doc, encoding="utf-8")
print("RECORDED", full, short, now)
