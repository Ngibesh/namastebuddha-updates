"""Regenerate the universal scan-to-install sheet from the live public URL.

Usage:
  python make_update_sheet.py          permanent Cloudflare Pages QR
  python make_update_sheet.py --live   current working tunnel QR (/u)

The permanent QR is the canonical, stable target. The optional live QR is a
working-now fallback for the current tunnel: it serves the current signed build
to Android and routes iPhone/iPad to the same-origin PWA. It is written under different file
names so it never overwrites the permanent sheet or its recorded hashes.
"""
import base64
import hashlib
import io
import json
import os
import re
import shutil
import sys

import qrcode

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_HOME = os.environ.get("USERPROFILE", os.path.expanduser("~"))
OUT_DIRS = [
    ROOT,
    os.path.join(ROOT, "ops", "published"),
]
# The USB drive is authoritative. External Desktop/OneDrive copies are opt-in
# only so a normal update never writes a single artifact outside F:.
if os.environ.get("NAMASTE_WRITE_EXTERNAL_SHEETS") == "1":
    OUT_DIRS.extend([
        os.path.join(_HOME, "Desktop"),
        os.path.join(_HOME, "OneDrive", "NAMASTE BUDDHA"),
    ])


PERMANENT_PAGES_URL = "https://namaste-buddha-updates.pages.dev/"


def public_url():
    # The QR always targets the permanent Cloudflare Pages URL. Do not fall
    # back to the rotating tunnel here: a tunnel restart must never change it.
    permanent = os.path.join(ROOT, "ops", "published", "PAGES_UPDATE_URL.txt")
    try:
        with open(permanent, "r", encoding="ascii") as fh:
            value = fh.read().strip().rstrip("/")
        if value.startswith("https://"):
            return value + "/"
    except OSError:
        pass
    return PERMANENT_PAGES_URL


def release_page():
    """Permanent GitHub release page; never a rotating tunnel."""
    path = os.path.join(ROOT, "ops", "published", "update_manifest.json")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            value = str(json.load(fh).get("release_page") or "").strip()
        if value.startswith("https://"):
            return value
    except (OSError, ValueError):
        pass
    return public_url()


def api_base():
    # The PWA and manifest API origin must follow the current HTTPS tunnel.
    for name in ("public_url.txt", "tunnel_url.txt"):
        path = os.path.join(ROOT, name)
        try:
            with open(path, "r", encoding="ascii") as fh:
                value = fh.read().strip().rstrip("/")
            if value.startswith("https://"):
                return value
        except OSError:
            continue
    return "http://127.0.0.1:8787"


def authoritative_manifest_url():
    """Permanent GitHub release manifest URL derived from the release page."""
    page = release_page()
    return page.replace("/releases/tag/", "/releases/download/") + "/update_manifest.json"


def local_manifest_matches(sha, code):
    try:
        with open(os.path.join(ROOT, "ops", "published", "update_manifest.json"),
                  "r", encoding="utf-8") as fh:
            meta = json.load(fh)
    except (OSError, ValueError):
        return False
    try:
        same_code = int(meta.get("version_code") or 0) == int(code)
    except (TypeError, ValueError):
        return False
    return same_code and str(meta.get("apk_sha256") or "").upper() == sha.upper()


def permanent_is_fresh(sha, code):
    """True only if a permanent source serves this exact build.

    Cloudflare Pages can stay stale without a scoped token. The authoritative
    local manifest and the GitHub release asset are checked instead; a rotating
    tunnel is never used as the freshness authority for a permanent sheet.
    """
    import urllib.request
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    request = urllib.request.Request(
        authoritative_manifest_url(),
        headers={"User-Agent": "Mozilla/5.0",
                 "Accept": "application/json,application/octet-stream;q=0.9,*/*;q=0.8"},
    )
    try:
        with opener.open(request, timeout=15) as fh:
            meta = json.loads(fh.read().decode("utf-8", "replace"))
        try:
            same_code = int(meta.get("version_code") or 0) == int(code)
        except (TypeError, ValueError):
            same_code = False
        same_sha = str(meta.get("apk_sha256") or "").upper() == sha.upper()
        if same_code and same_sha:
            return True
    except Exception:
        pass
    return local_manifest_matches(sha, code)


DESKTOP_MANIFEST_KEYS = (
    "desktop_version", "desktop_build", "desktop_zip_url",
    "desktop_sha256", "desktop_bytes",
)
PERMANENT_MANIFEST_KEYS = (
    "apk_permanent_url", "desktop_permanent_url", "release_page", "ios_ipa",
)


def carry_desktop_metadata(manifest):
    """Keep silent update fields when refreshing live-tunnel sheets."""
    path = os.path.join(ROOT, "ops", "published", "update_manifest.json")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            existing = json.load(fh)
    except (OSError, ValueError):
        return manifest
    for key in DESKTOP_MANIFEST_KEYS + PERMANENT_MANIFEST_KEYS:
        if key in existing and key not in manifest:
            manifest[key] = existing[key]
    if manifest.get("apk_permanent_url"):
        manifest["android_apk"] = manifest["apk_permanent_url"]
    return manifest


def apk_info():
    # The published native APK is the shipping artifact. The legacy
    # android/NamasteBuddha.apk is an interim WebView build and must never be
    # advertised as the current install/update target.
    native = os.path.join(ROOT, "ops", "published", "NamasteBuddha.apk")
    apk = native if os.path.isfile(native) and os.path.getsize(native) > 0 else os.path.join(ROOT, "android", "NamasteBuddha.apk")

    code = name = None
    gradle = os.path.join(ROOT, "android-native", "app", "build.gradle")
    if os.path.isfile(gradle):
        with open(gradle, "r", encoding="utf-8") as fh:
            gradle_text = fh.read()
        match = re.search(r'versionCode\s+(\d+)', gradle_text)
        if match:
            code = match
        match = re.search(r'versionName\s+[\'"]([^\'"]+)', gradle_text)
        if match:
            name = match

    if not (code and name):
        manifest = os.path.join(ROOT, "android", "AndroidManifest.xml")
        if os.path.isfile(manifest):
            with open(manifest, "r", encoding="utf-8") as fh:
                text = fh.read()
            code = code or re.search(r'android:versionCode="(\d+)"', text)
            name = name or re.search(r'android:versionName="([^"]+)"', text)

    digest = hashlib.sha256()
    with open(apk, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return (name.group(1) if name else "?"), (code.group(1) if code else "?"), os.path.getsize(apk), digest.hexdigest()


def main(live=False, force_permanent=False):
    api = api_base().rstrip("/")
    version, code, size, sha = apk_info()
    fallback = False
    if not live and not force_permanent and not permanent_is_fresh(sha, code):
        print("PERMANENT_MIRROR_STALE=yes fallback=live-tunnel")
        live = fallback = True
    if live:
        # Working-now fallback: the tunnel's /u page routes both platforms.
        base = api
        url = base + "/u"
    else:
        base = release_page().rstrip("/")
        url = base
    # Larger modules and medium error correction make the live sheet easier to
    # scan from a low-quality phone camera or a small printed copy.
    qr = qrcode.QRCode(box_size=14 if live else 10, border=3 if live else 2,
                       error_correction=qrcode.constants.ERROR_CORRECT_M if live
                       else qrcode.constants.ERROR_CORRECT_L)
    qr.add_data(url)
    qr.make(fit=True)
    png = io.BytesIO()
    qr.make_image(fill_color="black", back_color="white").save(png, format="PNG")
    data = png.getvalue()
    b64 = base64.b64encode(data).decode()
    subtitle = (
        "One QR for Android and iPhone/iPad — the current live install/update page. "
        "Android gets the signed APK; iPhone/iPad gets the PWA."
        if live else
        "One QR for Android and iPhone/iPad — signed build " + code + " "
        "on the permanent release link."
    )
    if fallback:
        subtitle = ("One QR for Android and iPhone/iPad — live build " + code + " "
                    "(the permanent mirror is behind, so this points at the current update link).")
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>Universal update — Namaste Buddha</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>body{{margin:0;font-family:Segoe UI,Arial,sans-serif;background:#0f1626;color:#eef2ff;display:flex;justify-content:center}}
.wrap{{max-width:680px;padding:34px 22px;text-align:center}}h1{{font-size:26px;margin:0 0 6px}}
.sub{{color:#9fb0c9;font-size:14px;margin-bottom:22px}}
.qr{{background:#fff;border-radius:22px;padding:18px;display:inline-block;box-shadow:0 18px 50px rgba(0,0,0,.45)}}
.qr img{{display:block;width:300px;height:300px}}
ol{{text-align:left;font-size:16px;line-height:1.7;margin:26px auto 0;max-width:520px;color:#dbe4f5}}
li{{margin:10px 0}}b{{color:#f2b632}}.meta{{margin-top:22px;font-size:12px;color:#7d8ea8;word-break:break-all}}
</style></head><body><div class="wrap">
<h1>Universal install / update link</h1>
<div class="sub">{subtitle}</div>
<div class="qr"><img src="data:image/png;base64,{b64}"></div>
<ol>
<li>Open the <b>Camera</b> app on the phone and point it at the QR above.</li>
<li><b>Android:</b> tap the red download button, allow installs from this source, open the APK and tap <b>Install</b>.</li>
<li><b>iPhone/iPad:</b> the release page shows the current signed-iOS status; no fake IPA link is generated.</li>
<li>Sign in with the same ERP username and password. Records stay safe and sync automatically.</li>
</ol>
<div class="meta">Android build {code} · {size} bytes · SHA-256 {sha.upper()}<br>
If scanning fails, open this exact link in Chrome/Safari:<br>
<b style="color:#f2b632">{url}</b></div>
</div></body></html>
"""
    if fallback:
        # Every sheet name must point at the working URL, otherwise scanning an
        # old UNIVERSAL-UPDATE / UPDATE-PHONES copy still lands on the stale mirror.
        html_names = ("UPDATE-PHONES.html", "UNIVERSAL-UPDATE.html",
                      "LIVE-UPDATE.html", "LIVE-UPDATE-PHONES.html")
        png_names = ("UPDATE-PHONES.png", "UNIVERSAL-UPDATE.png",
                     "LIVE-UPDATE.png", "LIVE-UPDATE-PHONES.png")
    else:
        html_names = (("LIVE-UPDATE.html", "LIVE-UPDATE-PHONES.html") if live else
                      ("UPDATE-PHONES.html", "UNIVERSAL-UPDATE.html"))
        png_names = (("LIVE-UPDATE.png", "LIVE-UPDATE-PHONES.png") if live else
                     ("UPDATE-PHONES.png", "UNIVERSAL-UPDATE.png"))
    for folder in OUT_DIRS:
        try:
            os.makedirs(folder, exist_ok=True)
            for name in html_names:
                with open(os.path.join(folder, name), "w", encoding="utf-8") as fh:
                    fh.write(html)
            for name in png_names:
                with open(os.path.join(folder, name), "wb") as fh:
                    fh.write(data)
        except OSError as exc:
            print("skip", folder, exc)

    published = os.path.join(ROOT, "ops", "published")
    os.makedirs(published, exist_ok=True)
    if live:
        with open(os.path.join(published, "LIVE_UPDATE_URL.txt"), "w", encoding="ascii") as fh:
            fh.write(url + "\n")
        with open(os.path.join(published, "live_update_manifest.json"), "w", encoding="utf-8") as fh:
            json.dump({"universal_update": url, "android_apk": base + "/download/NamasteBuddha.apk",
                       "ios_pwa": api + "/mobile", "version_name": version,
                       "version_code": int(code), "apk_sha256": sha.upper(),
                       "apk_bytes": size}, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        if not fallback:
            print("live sheet written for", url, "v" + version, "build", code)
            return
    manifest = {
        "app": "Namaste Buddha ERP",
        "version": {"version_name": version, "version_code": int(code)},
        "version_name": version,
        "version_code": int(code),
        "android_apk": str(json.loads(open(os.path.join(ROOT, "ops", "published", "update_manifest.json"), "r", encoding="utf-8").read()).get("apk_permanent_url") or base + "/NamasteBuddha.apk"),
        "ios_pwa": api + "/mobile",
        "universal_update": url,
        "apk_sha256": sha.upper(),
        "apk_bytes": size,
        "api_base": api,
    }
    merged_manifest = carry_desktop_metadata(manifest)
    with open(os.path.join(published, "update_manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(merged_manifest, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    with open(os.path.join(ROOT, "universal_update_url.txt"), "w", encoding="ascii") as fh:
        fh.write(url + "\n")
    print("universal sheet written for", url, "v" + version, "build", code)


if __name__ == "__main__":
    args = sys.argv[1:]
    main("--live" in args, "--force-permanent" in args)
