import json
import urllib.request
from datetime import datetime, timezone

feeds = [
    "https://ntfy.sh/nb-erp-c58a1d72f3/json?poll=1&since=12h",
    "https://ntfy.sh/nb-erp-b71d4e90a2/json?poll=1&since=12h",
]
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
for feed in feeds:
    print("FEED", feed.rsplit("/", 1)[-1])
    try:
        with opener.open(feed, timeout=20) as resp:
            text = resp.read().decode("utf-8", "replace")
        rows = []
        for line in text.splitlines():
            try:
                obj = json.loads(line)
            except Exception:
                continue
            ts = datetime.fromtimestamp(int(obj.get("time", 0)), timezone.utc).isoformat()
            rows.append((ts, obj.get("message", "")))
        for ts, msg in rows[-8:]:
            print(ts, msg)
    except Exception as exc:
        print("ERROR", type(exc).__name__, str(exc)[:160])
