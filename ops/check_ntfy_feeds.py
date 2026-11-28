import json
import urllib.request

feeds = [
    "https://ntfy.sh/nb-erp-c58a1d72f3/json?poll=1&since=12h",
    "https://ntfy.sh/nb-erp-b71d4e90a2/json?poll=1&since=12h",
]
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
for feed in feeds:
    print("FEED", feed)
    try:
        with opener.open(feed, timeout=20) as resp:
            text = resp.read().decode("utf-8", "replace")
        lines = [line for line in text.splitlines() if line.strip()]
        print("MESSAGES", len(lines))
        for line in lines[-5:]:
            try:
                msg = json.loads(line).get("message", "")
            except Exception:
                msg = line[:120]
            print("MSG", msg)
    except Exception as exc:
        print("ERROR", type(exc).__name__, str(exc)[:160])
