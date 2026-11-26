r"""Safely diagnose a Cloudflare API token before publishing.

The token is read from an environment variable (preferred) or from a hidden
terminal prompt. It is never written to a file, log, source tree or APK. Only
its length, shape and the API's verdict are printed.

Examples:
  $env:CF_API_TOKEN = '<paste token here>'
  python ops\cf_token_check.py

  python ops\cf_token_check.py            # then paste at the hidden prompt
"""
from __future__ import annotations

import getpass
import os
import sys

import requests

API = "https://api.cloudflare.com/client/v4"
PROJECT = os.environ.get("CF_PAGES_PROJECT", "namaste-buddha-updates").strip()


def clean(value: str) -> str:
    v = (value or "").strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"', "`"):
        v = v[1:-1].strip()
    return v.replace("\r", "").replace("\n", "").replace("\t", "").replace(" ", "")


def safe_get(url: str, token: str) -> tuple[int, dict, str]:
    try:
        resp = requests.get(url, headers={"Authorization": "Bearer " + token,
                                          "Accept": "application/json"}, timeout=30)
        try:
            body = resp.json()
        except Exception:
            body = {}
        errors = body.get("errors") or []
        msg = str(errors[0].get("message", ""))[:160] if errors and isinstance(errors[0], dict) else resp.text[:160]
        return resp.status_code, body, msg
    except Exception as exc:
        return 0, {}, type(exc).__name__ + ": " + str(exc)[:120]


def main() -> int:
    token = clean(os.environ.get("CF_API_TOKEN") or os.environ.get("CLOUDFLARE_API_TOKEN", ""))
    if not token:
        try:
            token = clean(getpass.getpass("Paste Cloudflare API token (input hidden): "))
        except Exception:
            token = ""
    if not token:
        print("RESULT=NO_TOKEN")
        return 2

    account = clean(os.environ.get("CF_ACCOUNT_ID") or os.environ.get("CLOUDFLARE_ACCOUNT_ID", ""))

    # Shape only - this is not the token value.
    print("TOKEN_FORMAT len=" + str(len(token))
          + " cfat_prefix=" + str(token.startswith("cfat_"))
          + " hex_only=" + str(all(c in "0123456789abcdefABCDEF" for c in token))
          + " account_len=" + str(len(account)))
    print("TOKEN_HINT=copy only the value; strip quotes, spaces and newlines. "
          "Create with the 'Edit Cloudflare Pages' template at "
          "https://dash.cloudflare.com/profile/api-tokens")

    # Account-scoped tokens are valid but rejected by /user/tokens/verify, so
    # check the account-scoped endpoint FIRST when an account id is available.
    checks = []
    if len(account) == 32:
        checks.append(("account-scoped", API + "/accounts/" + account + "/tokens/verify"))
    checks.append(("user-scoped", API + "/user/tokens/verify"))

    status, body, msg = 0, {}, ""
    via = ""
    for label, url in checks:
        status, body, msg = safe_get(url, token)
        print("VERIFY_" + label.upper().replace("-", "_") + "_HTTP=" + str(status))
        print("VERIFY_" + label.upper().replace("-", "_") + "_SUCCESS=" + str(bool(body.get("success"))))
        if status == 200 and body.get("success"):
            via = label
            break
    if via:
        result = body.get("result") or {}
        if isinstance(result, dict) and result.get("status"):
            print("TOKEN_STATUS=" + str(result["status"]))
        if isinstance(result, dict) and result.get("expires_on"):
            print("TOKEN_EXPIRES=" + str(result["expires_on"]))
        if isinstance(result, dict) and result.get("id"):
            print("TOKEN_ID=" + str(result["id"]))
        print("TOKEN_VERIFIED_VIA=" + via)
        print("RESULT=VALID_TOKEN")
    else:
        if msg:
            print("VERIFY_MESSAGE=" + msg)
        if "Cannot use the access token from location" in msg or "9109" in str((body.get("errors") or [{}])[0].get("code", "")):
            print("RESULT=IP_RESTRICTED_TOKEN")
            print("FIX=In Cloudflare dashboard -> My Profile -> API Tokens -> this token -> "
                  "Client IP Address Filtering: remove the restriction or add the egress IP shown "
                  "in ACCOUNT_MESSAGE above. Alternatively run the publisher from the allowed network.")
        else:
            print("RESULT=INVALID_TOKEN")
        return 1

    if len(account) == 32:
        status, body, msg = safe_get(
            API + "/accounts/" + account + "/pages/projects/" + PROJECT, token)
        print("PROJECT_HTTP=" + str(status))
        print("PROJECT_SUCCESS=" + str(bool(body.get("success"))))
        if (body.get("result") or {}).get("name"):
            print("PROJECT_NAME=" + str(body["result"]["name"]))
        if msg:
            print("PROJECT_MESSAGE=" + msg)
        if status in (401, 403):
            # A valid token can still be blocked by Client IP Address Filtering.
            # The /accounts/<id> endpoint returns the precise code 9109 reason.
            s2, b2, m2 = safe_get(API + "/accounts/" + account, token)
            if "Cannot use the access token from location" in m2:
                print("ACCOUNT_MESSAGE=" + m2)
                print("RESULT=IP_RESTRICTED_TOKEN")
                print("FIX=In Cloudflare dashboard -> My Profile -> API Tokens -> this token -> "
                      "Client IP Address Filtering: remove the restriction or add the egress IP shown "
                      "in ACCOUNT_MESSAGE above. Alternatively run the publisher from the allowed network.")
                return 1
        print("RESULT=" + ("READY" if status == 200 and body.get("success") else "NO_PROJECT_ACCESS"))
        return 0 if status == 200 and body.get("success") else 1

    print("RESULT=VALID_TOKEN_NO_ACCOUNT_ID")
    print("ACCOUNT_HINT=set CF_ACCOUNT_ID to the 32-character account id that owns "
          + PROJECT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
