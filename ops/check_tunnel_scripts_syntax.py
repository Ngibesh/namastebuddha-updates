import ast
from pathlib import Path

for name in ("ensure_tunnel.py", "tunnel_supervisor.py"):
    path = Path("F:/NamasteBuddhaERP/ops") / name
    ast.parse(path.read_text(encoding="utf-8"))
    print("OK", name)
