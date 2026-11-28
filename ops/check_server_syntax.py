import ast
from pathlib import Path

path = Path("F:/NamasteBuddhaERP/server.py")
ast.parse(path.read_text(encoding="utf-8"))
print("SERVER_SYNTAX_OK")
