from __future__ import annotations

import subprocess
import zipfile
from pathlib import Path

ROOT = Path("F:/NamasteBuddhaERP")
APK = ROOT / "ops/published/NamasteBuddha.apk"
BT = ROOT / "apk/devtools/android-sdk/build-tools/34.0.0"
AAPT = BT / "aapt.exe"
ZIPALIGN = BT / "zipalign.exe"

r = subprocess.run([str(AAPT), "dump", "badging", str(APK)], capture_output=True, text=True, encoding="utf-8", errors="replace")
for line in r.stdout.splitlines():
    if line.startswith("application:") or "launchable-activity" in line or "application-icon" in line or "densities" in line:
        print("BADGING", line)
with zipfile.ZipFile(APK) as z:
    icons = [n for n in z.namelist() if "ic_launcher" in n]
    print("ICON_ENTRIES", len(icons))
    for name in icons:
        print("ICON", name, z.getinfo(name).file_size)
    print("RESOURCES_ARSC", "resources.arsc" in z.namelist())
r2 = subprocess.run([str(ZIPALIGN), "-c", "4", str(APK)], capture_output=True, text=True, encoding="utf-8", errors="replace")
print("ZIPALIGN_RC", r2.returncode)
print("ZIPALIGN_OUT", r2.stdout[-500:])
print("ZIPALIGN_ERR", r2.stderr[-500:])
