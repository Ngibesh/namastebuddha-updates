import urllib.request
from pathlib import Path

base = Path("F:/NamasteBuddhaERP/public_url.txt").read_text(encoding="ascii").strip().rstrip("/")
apk = "https://github.com/Ngibesh/namastebuddha-updates/releases/download/v13.40-build53/NamasteBuddha.apk"
release = "https://github.com/Ngibesh/namastebuddha-updates/releases/tag/v13.40-build53"
failures = []
for path, needle in (("/install", apk), ("/u", release), ("/u", apk)):
    with urllib.request.urlopen(base + path, timeout=60) as r:
        text = r.read().decode("utf-8", "replace")
    ok = needle in text
    print("CHECK", path, needle[:70], ok)
    if not ok:
        failures.append((path, needle))
print("FAILURES", len(failures))
raise SystemExit(1 if failures else 0)
