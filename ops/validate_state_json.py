import json
from pathlib import Path

path = Path(r"F:\.opencode\state.json")
with path.open(encoding="utf-8") as handle:
    json.load(handle)
print("STATE_JSON_OK")
