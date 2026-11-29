import urllib.request
from pathlib import Path

URL_FILE = Path("F:/NamasteBuddhaERP/public_url.txt")
base = URL_FILE.read_text(encoding="ascii").strip().rstrip("/")
apk = "https://github.com/Ngibesh/namastebuddha-updates/releases/download/v13.41-build54/NamasteBuddha.apk"
release = "https://github.com/Ngibesh/namastebuddha-updates/releases/tag/v13.41-build54"
failures = []


def fetch(path):
    """Retry once against a freshly published origin if a quick tunnel rotates."""
    global base
    candidates = [base]
    for _ in range(3):
        try:
            with urllib.request.urlopen(candidates[-1] + path, timeout=60) as response:
                return response.read().decode("utf-8", "replace")
        except Exception:
            refreshed = URL_FILE.read_text(encoding="ascii").strip().rstrip("/")
            if refreshed and refreshed != candidates[-1] and refreshed not in candidates:
                base = refreshed
                candidates.append(refreshed)
                continue
            raise
    raise RuntimeError("public origin unreachable after tunnel refresh")


for path, needle in (("/install", apk), ("/u", release), ("/u", apk)):
    text = fetch(path)
    ok = needle in text
    print("CHECK", path, needle[:70], ok)
    if not ok:
        failures.append((path, needle))
print("FAILURES", len(failures))
raise SystemExit(1 if failures else 0)
