"""Point the app at the owner's OneDrive copy of seed.json.

Steps (one time):
  1. In File Explorer open your OneDrive folder containing NAMASTE BUDDHA
  2. Right-click seed.json -> Share -> "Anyone with the link" -> Copy link
  3. Run:  apk/devtools/python/python.exe ops/set_onedrive_seed.py "PASTE_LINK"

The link is stored in onedrive_seed_url.txt and embedded in the next seed as
the first update source, so phones anywhere (mobile data, other Wi-Fi) refresh
their data from OneDrive within a minute — with no PC server running.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TARGET = os.path.join(ROOT, "onedrive_seed_url.txt")


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    url = sys.argv[1].strip()
    if not re.match(r"^https://(1drv\.ms|onedrive\.live\.com)/", url):
        print("That does not look like a OneDrive share link:", url)
        return 2
    with open(TARGET, "w", encoding="utf-8") as f:
        f.write(url + "\n")
    print("Saved:", TARGET)
    print("Re-exporting seed with the OneDrive source…")
    r = subprocess.run([sys.executable, os.path.join(ROOT, "ops", "make_apk_seed.py")], cwd=ROOT)
    return r.returncode


if __name__ == "__main__":
    sys.exit(main())
