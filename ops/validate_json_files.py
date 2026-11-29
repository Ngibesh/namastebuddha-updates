import json
from pathlib import Path

root = Path("F:/NamasteBuddhaERP")
for rel in (".opencode/state.json", "ops/FINAL_STATUS.json", "ops/agent_scores_summary.json",
            "ops/published/update_manifest.json"):
    path = root / rel
    with path.open(encoding="utf-8") as handle:
        json.load(handle)
    print("JSON_OK", rel)
