import json
from pathlib import Path

paths = [
    Path("F:/NamasteBuddhaERP/.opencode/state.json"),
    Path("F:/NamasteBuddhaERP/ops/agent_scores_summary.json"),
    Path("F:/NamasteBuddhaERP/ops/published/update_manifest.json"),
]
for path in paths:
    with path.open(encoding="utf-8") as fh:
        json.load(fh)
    print("OK", path)
