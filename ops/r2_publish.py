"""Publish Namaste Buddha APK/PWA update files to Cloudflare R2.

Credentials are read from environment variables only; nothing is stored here.

Required:
  CF_R2_ACCESS_KEY_ID
  CF_R2_SECRET_ACCESS_KEY
  CF_R2_ENDPOINT       e.g. https://<account>.r2.cloudflarestorage.com
  CF_R2_BUCKET         e.g. namaste-buddha-updates
  CF_R2_PUBLIC_BASE    public r2.dev or custom-domain base URL

Optional:
  CF_R2_PREFIX         default: namaste-buddha
"""
from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
OUT = BASE / "ops" / "published"
OUT.mkdir(parents=True, exist_ok=True)

REQUIRED = [
    "CF_R2_ACCESS_KEY_ID",
    "CF_R2_SECRET_ACCESS_KEY",
    "CF_R2_ENDPOINT",
    "CF_R2_BUCKET",
    "CF_R2_PUBLIC_BASE",
]

UNIVERSAL_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Namaste Buddha — Install / Update</title>
<style>
body{font-family:Segoe UI,Arial,sans-serif;background:#0f172a;color:#e2e8f0;margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;padding:24px}
.card{background:#1e293b;border-radius:18px;padding:30px;max-width:520px;width:100%;box-shadow:0 20px 60px rgba(0,0,0,.35);text-align:center}
.logo{font-size:28px;font-weight:800;color:#f59e0b;letter-spacing:.06em}
h1{font-size:20px;margin:12px 0 6px}p{color:#94a3b8;line-height:1.5}
a.btn{display:block;background:#f59e0b;color:#111827;font-weight:800;text-decoration:none;padding:14px;border-radius:10px;margin:14px 0}
a.alt{background:#334155;color:#e2e8f0}
small{color:#64748b;display:block;margin-top:14px;word-break:break-all}
</style></head><body><div class="card">
<div class="logo">NAMASTE BUDDHA</div>
<h1>Install or update the app</h1>
<p id="hint">Choose the button for your device. Android downloads the APK. iPhone/iPad opens the iOS-ready PWA.</p>
<a class="btn" id="apk" href="{apk_url}">Download Android APK</a>
<a class="btn alt" id="ios" href="{pwa_url}">Open iPhone / iPad App</a>
<small>Official update link — Namaste Buddha Motor Driving Center</small>
</div>
<script>
(function(){{
  var ua = navigator.userAgent || '';
  var ios = /iPad|iPhone|iPod/.test(ua);
  var android = /Android/i.test(ua);
  var apk = document.getElementById('apk'), pwa = document.getElementById('ios'), hint = document.getElementById('hint');
  if (ios) {{ hint.textContent='iPhone/iPad detected: tap "Open iPhone / iPad App", then Share > Add to Home Screen.'; pwa.style.order='-1'; }}
  else if (android) {{ hint.textContent='Android detected: tap "Download Android APK" and allow installation from this source.'; }}
  else {{ hint.textContent='Scan this QR with your phone, or choose the button for your device.'; }}
  apk.style.display = ios ? 'none' : 'block';
  pwa.style.display = android ? 'none' : 'block';
}})();
</script></body></html>
"""


def fail(msg: str) -> int:
    print("ERROR: " + msg)
    return 2


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    missing = [k for k in REQUIRED if not os.environ.get(k)]
    if missing:
        return fail("missing env: " + ", ".join(missing))

    import boto3
    from botocore.config import Config
    from botocore.exceptions import BotoCoreError, ClientError
    import qrcode

    endpoint = os.environ["CF_R2_ENDPOINT"].rstrip("/")
    bucket = os.environ["CF_R2_BUCKET"]
    base = os.environ["CF_R2_PUBLIC_BASE"].rstrip("/")
    prefix = os.environ.get("CF_R2_PREFIX", "namaste-buddha").strip("/")

    s3 = boto3.session.Session().client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=os.environ["CF_R2_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["CF_R2_SECRET_ACCESS_KEY"],
        region_name="auto",
        config=Config(signature_version="s3v4", retries={"max_attempts": 3}),
    )

    apk = BASE / "NamasteBuddha.apk"
    if not apk.exists():
        return fail(f"missing {apk}")

    version = {"version_name": "13.18", "version_code": 31}
    try:
        with (BASE / "android" / "AndroidManifest.xml").open(encoding="utf-8", errors="ignore") as f:
            import re
            m = re.search(r'android:versionName="([^"]+)"', f.read())
            if m:
                version["version_name"] = m.group(1)
    except OSError:
        pass

    apk_url = f"{base}/{prefix}/NamasteBuddha.apk"
    pwa_url = f"{base}/{prefix}/pwa/index.html"
    qr_url = f"{base}/{prefix}/universal_update.html"

    (OUT / "universal_update.html").write_text(
        UNIVERSAL_HTML.format(apk_url=apk_url, pwa_url=pwa_url), encoding="utf-8"
    )

    manifest = {
        "app": "Namaste Buddha ERP",
        "version": version,
        "android_apk": apk_url,
        "ios_pwa": pwa_url,
        "universal_update": qr_url,
        "apk_sha256": sha256(apk),
        "apk_bytes": apk.stat().st_size,
    }
    (OUT / "update_manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    img = qrcode.make(qr_url)
    qr_path = OUT / "UNIVERSAL_UPDATE_QR.png"
    img.save(qr_path)

    pwa_files = [BASE / "mobile.html", BASE / "manifest.webmanifest"] if (BASE / "manifest.webmanifest").exists() else [BASE / "mobile.html"]

    uploads = [
        (apk, f"{prefix}/NamasteBuddha.apk", "application/vnd.android.package-archive"),
        (OUT / "universal_update.html", f"{prefix}/universal_update.html", "text/html; charset=utf-8"),
        (OUT / "update_manifest.json", f"{prefix}/update_manifest.json", "application/json"),
        (qr_path, f"{prefix}/UNIVERSAL_UPDATE_QR.png", "image/png"),
    ]
    for p in pwa_files:
        uploads.append((p, f"{prefix}/pwa/{p.name}", mimetypes.guess_type(p.name)[0] or "application/octet-stream"))

    for src, key, ctype in uploads:
        try:
            s3.put_object(
                Bucket=bucket,
                Key=key,
                Body=src.read_bytes(),
                ContentType=ctype,
                CacheControl="no-cache, no-store, must-revalidate",
            )
            print(f"UPLOADED {key} bytes={src.stat().st_size}")
        except (BotoCoreError, ClientError) as exc:
            return fail(f"upload failed for {key}: {type(exc).__name__}: {exc}")

    # Keep this separate from tunnel_url.txt: /mobile uses that file as the
    # API base URL. Publishing must never repoint the app at a static bucket.
    (BASE / "universal_update_url.txt").write_text(qr_url + "\n", encoding="ascii")
    print("PUBLIC_UPDATE_URL=" + qr_url)
    print("APK_SHA256=" + manifest["apk_sha256"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
