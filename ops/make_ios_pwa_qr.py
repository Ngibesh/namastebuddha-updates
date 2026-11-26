"""Generate a dedicated iPhone/iPad PWA install QR from the current tunnel.

This does not claim a signed IPA. It points at the same device-routing /u page
used by the universal QR, with iPhone-specific instructions in the printable
sheet. The permanent Pages QR is not changed.
"""
import base64
import hashlib
import io
import os
from pathlib import Path

import cv2
import numpy
import qrcode

ROOT = Path(__file__).resolve().parent.parent
PUBLISHED = ROOT / "ops" / "published"
DESKTOP = Path.home() / "Desktop"


def current_url():
    for name in ("public_url.txt", "tunnel_url.txt"):
        path = ROOT / name
        try:
            value = path.read_text(encoding="ascii").strip().rstrip("/")
        except OSError:
            continue
        if value.startswith("https://"):
            return value + "/u"
    return "http://127.0.0.1:8787/u"


def main():
    url = current_url()
    qr = qrcode.QRCode(box_size=14, border=3, error_correction=qrcode.constants.ERROR_CORRECT_M)
    qr.add_data(url)
    qr.make(fit=True)
    png = io.BytesIO()
    qr.make_image(fill_color="black", back_color="white").save(png, format="PNG")
    data = png.getvalue()
    b64 = base64.b64encode(data).decode("ascii")

    decoded, _, _ = cv2.QRCodeDetector().detectAndDecode(
        cv2.imdecode(numpy.frombuffer(data, dtype="uint8"), cv2.IMREAD_COLOR)
    )
    if decoded != url:
        raise SystemExit("QR_DECODE_MISMATCH")

    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>iPhone / iPad install — Namaste Buddha</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="Namaste Buddha">
<style>body{{margin:0;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Arial,sans-serif;background:#0b1220;color:#eef3ff;display:flex;justify-content:center}}
.wrap{{max-width:620px;padding:32px 20px;text-align:center}}h1{{font-size:24px;margin:0 0 8px}}
.sub{{color:#9fb0c9;font-size:14px;margin-bottom:20px}}
.qr{{background:#fff;border-radius:20px;padding:16px;display:inline-block}}
.qr img{{display:block;width:290px;height:290px}}
ol{{text-align:left;line-height:1.7;margin:24px auto 0;max-width:520px}}
li{{margin:9px 0}}b{{color:#f2b632}}code{{font-size:12px;color:#8fa3c0;word-break:break-all}}
</style></head><body><div class="wrap">
<h1>Namaste Buddha — iPhone / iPad</h1>
<div class="sub">PWA install link. This is not a signed IPA; iPhone/iPad installs the web app to the Home Screen.</div>
<div class="qr"><img src="data:image/png;base64,{b64}"></div>
<ol>
<li>Open the <b>Camera</b> app on the iPhone/iPad and scan this QR.</li>
<li>Tap <b>Open web app</b> on the install page.</li>
<li>Tap <b>Share</b>, then <b>Add to Home Screen</b>.</li>
<li>Open <b>Namaste Buddha</b> from the Home Screen and sign in.</li>
</ol>
<code>{url}</code>
</div></body></html>"""

    for directory in (PUBLISHED, DESKTOP):
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "IOS-PWA-QR.png").write_bytes(data)
        (directory / "IOS-PWA-QR.html").write_text(html, encoding="utf-8")

    digest = hashlib.sha256(data).hexdigest().upper()
    print("IOS_PWA_QR_URL=" + url)
    print("IOS_PWA_QR_BYTES=" + str(len(data)))
    print("IOS_PWA_QR_SHA256=" + digest)
    print("IOS_PWA_QR_DECODE_OK=True")
    print("IOS_PWA_QR_PNG=" + str(PUBLISHED / "IOS-PWA-QR.png"))
    print("IOS_PWA_QR_HTML=" + str(PUBLISHED / "IOS-PWA-QR.html"))


if __name__ == "__main__":
    main()
