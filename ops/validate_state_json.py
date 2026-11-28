import json
from pathlib import Path

path = Path("F:/.opencode/state.json")
data = json.loads(path.read_text(encoding="utf-8"))
print("STATE_JSON_OK", data["last_cycle"]["cycle_id"], len(data["dag"]))
