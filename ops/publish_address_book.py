import urllib.request
from pathlib import Path

url = Path("F:/NamasteBuddhaERP/public_url.txt").read_text(encoding="ascii").strip().rstrip("/")
topics = (
    "https://ntfy.sh/nb-erp-c58a1d72f3",
    "https://ntfy.sh/nb-erp-b71d4e90a2",
)
print("PUBLISH", url)
for topic in topics:
    try:
        request = urllib.request.Request(
            topic,
            data=url.encode("ascii"),
            headers={"Content-Type": "text/plain"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=20) as response:
            print("OK", topic.rsplit("/", 1)[-1], response.status, response.read(256).decode("utf-8", "replace")[:120])
    except Exception as exc:
        print("FAIL", topic.rsplit("/", 1)[-1], type(exc).__name__, str(exc)[:160])
