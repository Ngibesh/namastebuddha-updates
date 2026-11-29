"""Validate the orchestrator DAG file."""
from __future__ import annotations

import json
from pathlib import Path

path = Path("F:/NamasteBuddhaERP/.opencode/state.json")
data = json.loads(path.read_text(encoding="utf-8"))
print("STATE_JSON_OK", data["updated_at"], len(data["swarm"]), flush=True)
