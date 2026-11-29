from __future__ import annotations

import json
from pathlib import Path

import cv2

ROOT = Path("F:/NamasteBuddhaERP")
record = json.loads((ROOT / "ops" / "published" / "QR-LINKS.json").read_text(encoding="utf-8"))
failures = 0
for name, path in record["qr_files"].items():
    image_path = Path(path)
    if not image_path.is_absolute():
        image_path = ROOT / "ops" / "published" / image_path
    image = cv2.imread(str(image_path))
    decoded = cv2.QRCodeDetector().detectAndDecode(image)[0] if image is not None else ""
    expected = record["links"][name]["url"]
    ok = decoded == expected
    print(("PASS" if ok else "FAIL"), name, decoded, "expected", expected)
    failures += 0 if ok else 1
print("FAILURES", failures)
raise SystemExit(1 if failures else 0)
