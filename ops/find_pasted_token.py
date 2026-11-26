"""Find pasted Cloudflare API tokens in the project transcript and verify them.
Prints only masked fingerprints and verification results — never the values."""
import glob
import json
import re
import urllib.request

PATHS = glob.glob(r"C:\Users\acer\.qoder\projects\C--Users-acer-Documents-Qoder-2026-11-17-7ac6d7ba\*.jsonl")
cand = set()
line_re = re.compile(r"(?i)cloudflare[^\n]{0,200}?([A-Za-z0-9_-]{40,64})")
tok_re = re.compile(r"\b[A-Za-z0-9_-]{53}\b")
for path in PATHS:
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                for m in line_re.finditer(line):
                    cand.add(m.group(1))
                if "token" in line.lower():
                    for m in tok_re.finditer(line):
                        cand.add(m.group(0))
    except OSError:
        continue
# also the env value
import os
cand.add(os.environ.get("CLOUDFLARE_API_TOKEN", ""))

print("candidates:", len(cand))


def check(tok):
    req = urllib.request.Request("https://api.cloudflare.com/client/v4/user/tokens/verify")
    req.add_header("Authorization", "Bearer " + tok)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, resp.read()[:160].decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()[:160].decode("utf-8", "replace")
    except Exception as exc:
        return 0, str(exc)[:80]


good = []
for tok in cand:
    if not tok:
        continue
    status, body = check(tok)
    tag = tok[:3] + "…" + tok[-2:] + " len=" + str(len(tok))
    print(tag, "->", status, body[:120])
    if status == 200 and '"active":true' in body:
        good.append(tok)

if good:
    with open(r"D:\NamasteBuddhaERP\ops\token_found.txt", "w", encoding="utf-8") as fh:
        fh.write(good[0])
    print("VALID TOKEN FOUND and stored in ops/token_found.txt")
else:
    print("NO valid token found")
