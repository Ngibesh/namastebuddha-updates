"""Publish worker_proxy.js with the current quick-tunnel URL.

Reads CLOUDFLARE_API_TOKEN / CLOUDFLARE_ACCOUNT_ID from the environment and
never prints them. Usage:
    python cf_worker_sync.py            # show worker + tunnel state only
    python cf_worker_sync.py --deploy   # repoint TARGET and deploy
"""
import json
import os
import re
import sys
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG = os.path.join(os.environ.get("USERPROFILE", os.path.expanduser("~")), "cloudflared.log")
TEMPLATE = os.path.join(ROOT, "worker_proxy.js")
SCRIPT_NAME = "namaste-erp"
PUBLIC = "https://namaste-erp.namastebuddhaerp.workers.dev"

ACCOUNT = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "")
TOKEN = os.environ.get("CLOUDFLARE_API_TOKEN", "")


def api(path, method="GET", body=None, headers=None):
    url = "https://api.cloudflare.com/client/v4" + path
    req = urllib.request.Request(url, data=body, method=method)
    req.add_header("Authorization", "Bearer " + TOKEN)
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def live_tunnel():
    try:
        with open(LOG, "r", encoding="utf-8", errors="ignore") as fh:
            urls = re.findall(r"https://(?!api\.)[a-z0-9-]+\.trycloudflare\.com", fh.read())
        return urls[-1] if urls else None
    except OSError:
        return None


def deploy(target):
    with open(TEMPLATE, "r", encoding="utf-8") as fh:
        code = re.sub(r'const FALLBACK = "[^"]*";', 'const FALLBACK = "%s";' % target, fh.read())
    boundary = "----nbworker"
    meta = json.dumps({"main_module": "worker.js", "compatibility_date": "2024-11-01"})
    parts = []
    parts.append(("--" + boundary + "\r\nContent-Disposition: form-data; name=\"metadata\"\r\n"
                  "Content-Type: application/json\r\n\r\n" + meta + "\r\n").encode())
    parts.append(("--" + boundary + "\r\nContent-Disposition: form-data; name=\"worker.js\"; "
                  "filename=\"worker.js\"\r\nContent-Type: application/javascript+module\r\n\r\n").encode())
    parts.append(code.encode())
    parts.append(("\r\n--" + boundary + "--\r\n").encode())
    body = b"".join(parts)
    status, raw = api("/accounts/%s/workers/scripts/%s" % (ACCOUNT, SCRIPT_NAME),
                      method="PUT", body=body,
                      headers={"Content-Type": "multipart/form-data; boundary=" + boundary})
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        data = {"raw": raw[:300].decode("utf-8", "replace")}
    return status, data


def main():
    if not TOKEN or not ACCOUNT:
        print("MISSING CREDENTIALS: CLOUDFLARE_API_TOKEN / CLOUDFLARE_ACCOUNT_ID not in env")
        return 1
    print("account:", ACCOUNT)
    status, raw = api("/accounts/%s/workers/scripts" % ACCOUNT)
    names = []
    if status == 200:
        names = [s.get("id") for s in json.loads(raw).get("result", [])]
    print("scripts (%s):" % status, names)
    status, raw = api("/accounts/%s/workers/subdomain" % ACCOUNT)
    if status == 200:
        print("workers.dev subdomain:", json.loads(raw)["result"].get("subdomain"))
    tunnel = live_tunnel()
    print("live tunnel:", tunnel)
    status, raw = api("/accounts/%s/workers/scripts/%s" % (ACCOUNT, SCRIPT_NAME),
                      headers={"Accept": "application/javascript"})
    if status == 200:
        m = re.search(r'const TARGET = "([^"]*)";', raw.decode("utf-8", "replace"))
        print("deployed TARGET:", m.group(1) if m else "unknown")
    else:
        print("script fetch status:", status, raw[:200])
    if "--deploy" in sys.argv and tunnel:
        status, data = deploy(tunnel)
        ok = bool(isinstance(data, dict) and data.get("success"))
        print("deploy status:", status, "success:", ok)
        if not ok:
            print("error:", str(data.get("errors"))[:400])
        return 0 if ok else 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
