from __future__ import annotations

import json
from pathlib import Path

path = Path("F:/NamasteBuddhaERP/ops/published/update_manifest.json")
manifest = json.loads(path.read_text(encoding="utf-8"))
apk = "https://github.com/Ngibesh/namastebuddha-updates/releases/download/v13.41-build54/NamasteBuddha.apk"
desktop = "https://github.com/Ngibesh/namastebuddha-updates/releases/download/v13.41-build54/NamasteBuddha-desktop-v13.41-build54.zip"
release = "https://github.com/Ngibesh/namastebuddha-updates/releases/tag/v13.41-build54"
manifest.update({
    "apk_permanent_url": apk,
    "android_apk": apk,
    "desktop_permanent_url": desktop,
    "desktop_zip_url": desktop,
    "release_page": release,
    "ios_ipa": {
        "available": False,
        "reason": "No signed IPA exists. Signed IPA requires macOS xcodebuild and Apple signing secrets.",
    },
})
path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
print("MANIFEST_RESTAMPED")
print("APK_URL", apk)
print("DESKTOP_URL", desktop)
print("RELEASE_URL", release)
