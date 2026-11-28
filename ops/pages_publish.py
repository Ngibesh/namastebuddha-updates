r"""Publish the permanent universal update page + signed APK to Cloudflare Pages.

This gives a stable public QR target that never changes when the local
trycloudflare tunnel rotates. Android downloads the APK directly from Pages;
iPhone/iPad is routed to the live same-origin PWA on the tunnel (the backend has
no CORS headers, so the PWA cannot be served cross-origin from Pages).

Uses the Cloudflare Pages Direct Upload API (4 stages, no Node/wrangler):

  1. POST .../pages/projects/<project>/upload-token   -> short-lived JWT
  2. POST /client/v4/pages/assets/upload              -> base64 assets by hash
  3. POST /client/v4/pages/assets/upsert-hashes       -> register hashes
  4. POST .../pages/projects/<project>/deployments    -> manifest deployment

Asset key = blake3(base64(file_bytes) + extension)[:32]  (wrangler-compatible).

Credentials come from environment variables only and are never written to disk:

  CF_API_TOKEN        Cloudflare API token (Pages:Edit)
  CF_ACCOUNT_ID       Cloudflare account id
  CF_PAGES_PROJECT    optional, default: namaste-buddha-updates

Usage:
  python ops\pages_publish.py --package-only
  python ops\pages_publish.py
"""
from __future__ import annotations

import base64
import hashlib
import html
import io
import json
import mimetypes
import os
import re
import sys
import zipfile
from pathlib import Path

import blake3
import qrcode
import requests

ROOT = Path(__file__).resolve().parent.parent
API = "https://api.cloudflare.com/client/v4"
UPLOAD_TIMEOUT = 240


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def cf_hash(data: bytes, rel_path: str) -> str:
    """Wrangler-compatible Pages asset key."""
    ext = Path(rel_path).suffix.lstrip(".")
    blob = base64.b64encode(data) + ext.encode("ascii")
    return blake3.blake3(blob).hexdigest()[:32]


def content_type(rel_path: str) -> str:
    guessed = mimetypes.guess_type(rel_path)[0]
    if rel_path.lower().endswith(".apk"):
        return "application/vnd.android.package-archive"
    if rel_path.lower().endswith(".webmanifest"):
        return "application/manifest+json"
    return guessed or "application/octet-stream"


def public_base() -> str:
    for name in ("public_url.txt", "tunnel_url.txt"):
        try:
            value = (ROOT / name).read_text(encoding="ascii").strip().rstrip("/")
            if value.startswith("https://"):
                return value
        except OSError:
            continue
    return ""


def apk_path():
    # The published native APK is the shipping artifact. The legacy
    # android/NamasteBuddha.apk is an interim WebView build and must never be
    # uploaded to the live update page.
    native = ROOT / "ops" / "published" / "NamasteBuddha.apk"
    if native.exists() and native.stat().st_size > 0:
        return native
    built = ROOT / "android-native" / "app" / "build" / "outputs" / "apk" / "release" / "app-release.apk"
    if built.exists() and built.stat().st_size > 0:
        return built
    return ROOT / "android" / "NamasteBuddha.apk"


def release_info() -> dict:
    apk = apk_path()
    data = apk.read_bytes()
    code = name = None
    gradle = ROOT / "android-native" / "app" / "build.gradle"
    if gradle.exists():
        gradle_text = gradle.read_text(encoding="utf-8", errors="ignore")
        code = re.search(r'versionCode\s+(\d+)', gradle_text)
        name = re.search(r'versionName\s+[\'"]([^\'"]+)', gradle_text)
    if not (code and name):
        manifest = ROOT / "android" / "AndroidManifest.xml"
        text = manifest.read_text(encoding="utf-8", errors="ignore") if manifest.exists() else ""
        code = code or re.search(r'android:versionCode="(\d+)"', text)
        name = name or re.search(r'android:versionName="([^"]+)"', text)
    return {
        "apk": data,
        "size": len(data),
        "sha": sha256(data),
        "code": int(code.group(1)) if code else 0,
        "name": name.group(1) if name else "",
    }


def update_page(qr_url: str, apk_url: str, pwa_url: str, info: dict) -> bytes:
    safe = html.escape
    qr = qrcode.QRCode(box_size=8, border=2)
    qr.add_data(qr_url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#12224a", back_color="white").convert("RGB")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    qr_b64 = base64.b64encode(buf.getvalue()).decode("ascii")

    page = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=5">
<meta name="theme-color" content="#12224a">
<title>Namaste Buddha — Install / Update</title>
<style>
:root{{--navy:#12224a;--red:#d9252a;--gold:#f2b632;--bg:#0f1626;--card:#182338;--line:#27374f;--text:#eef2ff;--muted:#9fb0c9}}
*{{box-sizing:border-box}}
body{{margin:0;background:radial-gradient(1100px 560px at 50% -10%,#1c2c4a 0%,var(--bg) 58%);color:var(--text);font-family:'Segoe UI',system-ui,Arial,sans-serif;min-height:100vh}}
.wrap{{max-width:620px;margin:0 auto;padding:24px 16px 44px}}
.brand{{display:flex;align-items:center;gap:13px;margin-bottom:16px}}
.logo{{width:54px;height:54px;border-radius:15px;background:linear-gradient(145deg,#d9252a,#8d0f14);display:flex;align-items:center;justify-content:center;font-weight:800;font-size:22px;color:#ffd76a;box-shadow:0 10px 26px rgba(217,37,42,.35)}}
.brand h1{{margin:0;font-size:20px}}.brand p{{margin:3px 0 0;color:var(--muted);font-size:12px}}
.card{{background:linear-gradient(180deg,rgba(255,255,255,.045),rgba(255,255,255,.015)),var(--card);border:1px solid var(--line);border-radius:18px;padding:18px;margin:13px 0;box-shadow:0 16px 44px rgba(0,0,0,.32)}}
.card.device{{border-left:4px solid var(--gold)}}.card.hidden{{display:none}}
.qrbox{{background:#fff;border-radius:14px;padding:10px;width:max-content;margin:8px auto 0}}
.qrbox img{{display:block;width:190px;height:190px;image-rendering:pixelated}}
.center{{text-align:center}}
.btn{{display:block;text-align:center;text-decoration:none;font-weight:700;border-radius:12px;padding:14px 16px;font-size:15px;margin-top:12px}}
.primary{{background:linear-gradient(135deg,#e8323a,#b31219);color:#fff;box-shadow:0 12px 28px rgba(217,37,42,.38)}}
.ghost{{background:transparent;border:1px solid var(--line);color:var(--text);font-size:13px;padding:11px}}
h2{{font-size:16px;margin:0 0 7px}}
ol{{margin:9px 0 0;padding-left:20px;color:#d7e0f2;font-size:13.5px;line-height:1.62}}li{{margin:6px 0}}
.meta{{font-size:11.5px;color:var(--muted);word-break:break-all;margin-top:8px;line-height:1.5}}
.pill{{display:inline-block;background:rgba(242,182,50,.14);color:var(--gold);border:1px solid rgba(242,182,50,.35);border-radius:999px;padding:4px 10px;font-size:11px;font-weight:700}}
.small{{font-size:12.5px;color:var(--muted);line-height:1.6}}
</style></head><body><div class="wrap">
  <div class="brand"><div class="logo">NB</div><div><h1>Namaste Buddha ERP</h1><p>One permanent link. The right app for your device.</p></div></div>
  <div class="card center">
    <span class="pill">UNIVERSAL UPDATE LINK</span>
    <h2 style="margin-top:11px">Scan once — your phone chooses</h2>
    <div class="qrbox"><img src="data:image/png;base64,{qr_b64}" alt="Universal update QR"></div>
    <div class="small" style="margin-top:11px">Android gets the signed APK. iPhone/iPad gets the web app. This link never changes.</div>
    <div class="meta">{safe(qr_url)}</div>
  </div>
  <section id="android-card" class="card device">
    <span class="pill">ANDROID</span>
    <h2 style="margin-top:10px">Install or update the APK</h2>
    <div class="small">v{safe(info['name'])} · build {info['code']} · {info['size']:,} bytes</div>
    <div class="meta">SHA-256 {safe(info['sha'])}</div>
    <a class="btn primary" href="{safe(apk_url)}" download="NamasteBuddha.apk">Download &amp; install Android APK</a>
    <ol><li>Tap the red button and allow install from this source if asked.</li><li>Open the downloaded <b>NamasteBuddha.apk</b> and tap <b>Install</b>.</li><li>Sign in with your ERP username and password.</li></ol>
  </section>
  <section id="ios-card" class="card device hidden">
    <span class="pill">IPHONE / IPAD</span>
    <h2 style="margin-top:10px">Open the iOS-ready app</h2>
    <div class="small">A signed native <b>.ipa</b> needs macOS/Xcode. This web app installs on the Home Screen and uses the same live database.</div>
    <a class="btn primary" id="ios-pwa-btn" href="{safe(pwa_url)}">Open Namaste Buddha web app</a>
    <ol><li>Tap the blue button.</li><li>Tap <b>Share → Add to Home Screen</b>.</li><li>Open <b>Namaste Buddha</b> and sign in.</li></ol>
  </section>
  <section id="desktop-card" class="card">
    <h2>Manual links</h2>
    <a class="btn ghost" href="{safe(apk_url)}">Download Android APK</a>
    <a class="btn ghost" id="manual-pwa-btn" href="{safe(pwa_url)}">Open mobile ERP / PWA</a>
  </section>
</div><script>
(function(){{
  try{{var ua=navigator.userAgent||'';var ios=/iPad|iPhone|iPod/.test(ua)||(/Macintosh/.test(ua)&&navigator.maxTouchPoints>1);var and=/Android/i.test(ua);
  var a=document.getElementById('android-card'),i=document.getElementById('ios-card');
  if(ios){{a.classList.add('hidden');i.classList.remove('hidden');}}
  else if(and){{a.classList.remove('hidden');i.classList.add('hidden');}}
  }}catch(e){{}}
  (async function(){{
    var feeds=['https://ntfy.sh/nb-erp-c58a1d72f3/json?poll=1&since=12h','https://ntfy.sh/nb-erp-b71d4e90a2/json?poll=1&since=12h'];
    function apply(v){{ v=String(v||'').trim().replace(/[\\/]+$/,'');
      if(!/^https:/.test(v))return false;
      var p=v+'/mobile', b=document.getElementById('ios-pwa-btn'), m=document.getElementById('manual-pwa-btn');
      if(b){{b.href=p;}} if(m){{m.href=p;}} return true;
    }}
    for(var i=0;i<feeds.length;i++){{
      try{{
        var r=await fetch(feeds[i],{{cache:'no-store'}});
        var txt=await r.text(), lines=txt.trim().split('\\n');
        for(var j=lines.length-1;j>=0;j--){{
          try{{ var o=JSON.parse(lines[j]); var msg=String(o.message||'').trim();
            var age=Math.floor(Date.now()/1000)-Number(o.time||0);
            if(o.event!=='message'||!Number(o.time)||age < -60||age > 900) continue;
            if(/^https:\\/\\/[^\\s]{{6,190}}$/.test(msg) && apply(msg)) return;
          }}catch(e){{}}
        }}
      }}catch(e){{}}
    }}
    try{{
      var x=new XMLHttpRequest();x.open('GET','/tunnel_url.txt',true);
      x.onload=function(){{ if(x.status===200) apply(x.responseText); }};
      x.send(null);
    }}catch(e){{}}
  }})();
}})();
</script></body></html>"""
    return page.encode("utf-8")


def build_payloads() -> tuple[dict, dict[str, bytes]]:
    base_url = public_base()
    if not base_url:
        raise RuntimeError("public_url.txt does not contain an HTTPS URL")
    info = release_info()
    site = "https://namaste-buddha-updates.pages.dev"
    qr_url = site + "/"
    apk_url = site + "/NamasteBuddha.apk"
    pwa_url = base_url + "/mobile"
    meta = {
        "app": "Namaste Buddha ERP",
        "version": {"version_name": info["name"], "version_code": info["code"]},
        "version_name": info["name"],
        "version_code": int(info["code"]),
        "android_apk": apk_url,
        "ios_pwa": pwa_url,
        "universal_update": qr_url,
        "apk_sha256": info["sha"].upper(),
        "apk_bytes": info["size"],
        "api_base": base_url,
    }
    payloads = {
        "index.html": update_page(qr_url, apk_url, pwa_url, info),
        "universal_update.html": update_page(qr_url, apk_url, pwa_url, info),
        "NamasteBuddha.apk": info["apk"],
        "update_manifest.json": (json.dumps(meta, indent=2) + "\n").encode("utf-8"),
        "tunnel_url.txt": (base_url + "\n").encode("ascii"),
    }
    return meta, payloads


def write_local_package(meta: dict, payloads: dict[str, bytes]) -> Path:
    published = ROOT / "ops" / "published"
    package = published / "pages_upload"
    package.mkdir(parents=True, exist_ok=True)
    for rel, data in payloads.items():
        (package / rel).write_bytes(data)
    # The root manifest belongs to the live tunnel publisher; only the Pages
    # deployment folder receives the Pages-specific manifest.
    (published / "PAGES_UPDATE_URL.txt").write_text(meta["universal_update"] + "\n", encoding="ascii")
    archive = published / f"PAGES-UPDATE-v{meta['version_name']}-build{meta['version_code']}.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zout:
        for rel, data in payloads.items():
            zout.writestr(rel, data)
    return archive


def api_json(resp: requests.Response) -> dict:
    try:
        return resp.json()
    except Exception:
        return {}


def err_msg(resp: requests.Response, body: dict) -> str:
    errors = body.get("errors") or []
    if errors and isinstance(errors[0], dict):
        return str(errors[0].get("message", ""))[:220]
    return resp.text[:220]


def clean_credential(value: str) -> str:
    """Strip copy/paste artefacts that make a valid token look invalid.

    Tokens pasted from a dashboard, chat, PDF or spreadsheet frequently carry
    surrounding quotes, a trailing newline or stray spaces. Cloudflare answers
    those with code 1000 "Invalid API Token", which is easy to misdiagnose as a
    revoked/incorrectly-scoped token.
    """
    v = (value or "").strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"', "`"):
        v = v[1:-1].strip()
    return v.replace("\r", "").replace("\n", "").replace("\t", "").replace(" ", "")


def verify_token(token: str, account: str = "") -> tuple[bool, str]:
    """Non-secret preflight check; never prints or stores the token itself.

    Account-scoped tokens are valid but are rejected by /user/tokens/verify with
    code 1000, so the account-scoped endpoint must be tried FIRST.
    """
    urls = []
    if account:
        urls.append((API + "/accounts/" + account + "/tokens/verify", "account-scoped"))
    urls.append((API + "/user/tokens/verify", "user-scoped"))
    last = "no endpoint reached"
    for url, label in urls:
        try:
            resp = requests.get(url,
                                headers={"Authorization": "Bearer " + token,
                                         "Accept": "application/json"}, timeout=30)
            body = api_json(resp)
        except Exception as exc:
            last = label + " network error: " + type(exc).__name__
            continue
        if resp.status_code == 200 and body.get("success"):
            result = body.get("result") or {}
            status = result.get("status", "unknown") if isinstance(result, dict) else "unknown"
            return True, "status=" + str(status) + " via=" + label
        last = label + " HTTP " + str(resp.status_code) + ": " + err_msg(resp, body)
    return False, last


TOKEN_HINT = (
    "TOKEN_HINT=create a new token at https://dash.cloudflare.com/profile/api-tokens "
    "with the 'Edit Cloudflare Pages' template (Account:Pages:Edit), or use the "
    "account Owner API token. Copy only the token value - no quotes, spaces or "
    "newlines. Confirm it belongs to the account that owns the Pages project."
)


def get_upload_jwt(token: str, account: str, project: str) -> str:
    base = f"{API}/accounts/{account}/pages/projects/{project}"
    last = ""
    for method in ("POST", "GET"):
        try:
            resp = requests.request(method, base + "/upload-token",
                                    headers={"Authorization": "Bearer " + token,
                                             "Accept": "application/json"},
                                    timeout=60)
        except Exception as exc:
            last = type(exc).__name__ + ": " + str(exc)[:120]
            continue
        body = api_json(resp)
        if resp.status_code < 300 and body.get("success") and body.get("result"):
            jwt = body["result"]
            if isinstance(jwt, dict):
                jwt = (jwt.get("jwt") or jwt.get("token") or jwt.get("value") or "")
            if isinstance(jwt, str) and jwt:
                return jwt
        last = f"HTTP {resp.status_code}: {err_msg(resp, body)}"
    raise RuntimeError("upload-token failed: " + last)


def upload_assets(jwt: str, assets: list[dict]) -> None:
    """assets: [{rel, data, hash}] in chunks under 50 MB."""
    chunk: list[dict] = []
    chunk_bytes = 0

    def flush(items: list[dict]) -> None:
        payload = [{
            "key": it["hash"],
            "value": base64.b64encode(it["data"]).decode("ascii"),
            "metadata": {"contentType": content_type(it["rel"])},
            "base64": True,
        } for it in items]
        resp = requests.post(API + "/pages/assets/upload",
                             headers={"Authorization": "Bearer " + jwt,
                                      "Content-Type": "application/json",
                                      "Accept": "application/json"},
                             data=json.dumps(payload, separators=(",", ":")),
                             timeout=UPLOAD_TIMEOUT)
        body = api_json(resp)
        if resp.status_code >= 300 or (body and body.get("success") is False):
            raise RuntimeError(f"asset upload HTTP {resp.status_code}: {err_msg(resp, body)}")

    for it in assets:
        if chunk and (chunk_bytes + len(it["data"]) > 45 * 1024 * 1024):
            flush(chunk)
            chunk, chunk_bytes = [], 0
        chunk.append(it)
        chunk_bytes += len(it["data"])
    if chunk:
        flush(chunk)


def upsert_hashes(jwt: str, hashes: list[str]) -> None:
    resp = requests.post(API + "/pages/assets/upsert-hashes",
                         headers={"Authorization": "Bearer " + jwt,
                                  "Content-Type": "application/json",
                                  "Accept": "application/json"},
                         data=json.dumps({"hashes": hashes}, separators=(",", ":")),
                         timeout=120)
    body = api_json(resp)
    if resp.status_code >= 300 or (body and body.get("success") is False):
        raise RuntimeError(f"upsert-hashes HTTP {resp.status_code}: {err_msg(resp, body)}")


def create_deployment(token: str, account: str, project: str, manifest: dict) -> dict:
    url = f"{API}/accounts/{account}/pages/projects/{project}/deployments"
    files = {
        "manifest": (None, json.dumps(manifest, separators=(",", ":")), "application/json"),
        "branch": (None, "main"),
    }
    resp = requests.post(url,
                         headers={"Authorization": "Bearer " + token,
                                  "Accept": "application/json"},
                         files=files, timeout=120)
    body = api_json(resp)
    if resp.status_code >= 300 or not body.get("success"):
        raise RuntimeError(f"deployment HTTP {resp.status_code}: {err_msg(resp, body)}")
    return body.get("result") or {}


def main() -> int:
    if "--package-only" in sys.argv[1:]:
        try:
            meta, payloads = build_payloads()
            archive = write_local_package(meta, payloads)
        except Exception as exc:
            print("ERROR: local package failed:", type(exc).__name__, str(exc)[:300])
            return 2
        print("PACKAGE_ARCHIVE=" + str(archive))
        print("PACKAGE_DIRECTORY=" + str(ROOT / "ops" / "published" / "pages_upload"))
        print("PAGES_UPDATE_URL=" + meta["universal_update"])
        print("APK_SHA256=" + meta["apk_sha256"])
        print("FILE_COUNT=" + str(len(payloads)))
        return 0

    token = clean_credential(os.environ.get("CF_API_TOKEN")
                             or os.environ.get("CLOUDFLARE_API_TOKEN", ""))
    account = clean_credential(os.environ.get("CF_ACCOUNT_ID")
                               or os.environ.get("CLOUDFLARE_ACCOUNT_ID", ""))
    project = os.environ.get("CF_PAGES_PROJECT", "namaste-buddha-updates").strip()
    if not token or not account:
        print("ERROR: CF_API_TOKEN (or CLOUDFLARE_API_TOKEN) and CF_ACCOUNT_ID are required")
        return 2

    # Safe diagnostics: format only, never the secret itself.
    print("TOKEN_FORMAT len=" + str(len(token))
          + " cfat_prefix=" + str(token.startswith("cfat_"))
          + " account_len=" + str(len(account)))
    verified, detail = verify_token(token, account)
    if verified:
        print("TOKEN_VERIFY=" + detail)
    else:
        print("TOKEN_VERIFY_WARNING=" + detail)
        print(TOKEN_HINT)

    meta, payloads = build_payloads()

    try:
        assets = [{"rel": rel, "data": data, "hash": cf_hash(data, rel)}
                  for rel, data in payloads.items()]
        jwt = get_upload_jwt(token, account, project)
        upload_assets(jwt, assets)
        upsert_hashes(jwt, [a["hash"] for a in assets])
        manifest = {"/" + a["rel"]: a["hash"] for a in assets}
        result = create_deployment(token, account, project, manifest)
    except Exception as exc:
        print("ERROR: Pages publish failed:", type(exc).__name__, str(exc)[:300])
        return 2

    (ROOT / "ops" / "published").mkdir(parents=True, exist_ok=True)
    (ROOT / "ops" / "published" / "PAGES_UPDATE_URL.txt").write_text(meta["universal_update"] + "\n", encoding="ascii")
    print("PAGES_UPDATE_URL=" + meta["universal_update"])
    print("APK_URL=" + meta["android_apk"])
    print("PWA_URL=" + meta["ios_pwa"])
    print("DEPLOYMENT_ID=" + str(result.get("id", "")))
    print("DEPLOYMENT_URL=" + str(result.get("url", "")))
    print("FILE_COUNT=" + str(result.get("file_count", "n/a")))
    print("APK_SHA256=" + meta["apk_sha256"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
