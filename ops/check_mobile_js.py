"""Best-effort syntax check for inline scripts in mobile.html.

Matches the down-levelling used by ops/final_regression.py so the pure-Python
esprima 4 parser can handle the ES2020 punctuation used by the app.
"""
import re
import sys
from pathlib import Path

import esprima

path = Path(__file__).resolve().parent.parent / "mobile.html"
text = path.read_text(encoding="utf-8", errors="ignore")
blocks = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", text, re.S | re.I)
failed = 0
for index, code in enumerate(blocks, 1):
    if not code.strip():
        continue
    compatible = re.sub(r"\?\.\[", "[", code)
    compatible = re.sub(r"\?\.(?=[A-Za-z_$])", ".", compatible)
    compatible = re.sub(r"\?\?", "||", compatible)
    try:
        esprima.parseScript(compatible, tolerant=False)
        print(f"BLOCK {index}: OK ({len(code)} chars)")
    except Exception as exc:
        failed += 1
        message = str(exc).replace("\n", " ")[:220]
        print(f"BLOCK {index}: PARSE_ERROR {type(exc).__name__}: {message}")
print(f"BLOCKS={len(blocks)} FAILURES={failed}")
sys.exit(1 if failed else 0)
