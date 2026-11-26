"""Keep the APK seed current while the PC is on.

Watches erp.db. Whenever data changes, re-exports android/assets/seed.json and
the OneDrive copy (ops/make_apk_seed.py). Phones pull the new seed from the LAN
server or from the owner's OneDrive share within a minute.

Run it by double-clicking START-SEED-SYNC.bat. Stop with Ctrl+C.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, "erp.db")
SEED = os.path.join(ROOT, "android", "assets", "seed.json")
INTERVAL = 15


def stamp():
    return time.strftime("%H:%M:%S")


def main():
    last_db = 0.0
    print("[seed-sync] watching", DB, "->", SEED, flush=True)
    while True:
        try:
            db_mtime = os.path.getmtime(DB) if os.path.exists(DB) else 0.0
            seed_mtime = os.path.getmtime(SEED) if os.path.exists(SEED) else 0.0
            if db_mtime and (db_mtime > seed_mtime or db_mtime > last_db):
                last_db = db_mtime
                print("[%s] change detected — exporting seed…" % stamp(), flush=True)
                r = subprocess.run([sys.executable, os.path.join(ROOT, "ops", "make_apk_seed.py")],
                                   cwd=ROOT, capture_output=True, text=True)
                tail = (r.stdout or "").strip().splitlines()[-3:]
                for line in tail:
                    print("[%s] %s" % (stamp(), line), flush=True)
                if r.returncode != 0:
                    print("[%s] export failed: %s" % (stamp(), (r.stderr or "").strip()[-300:]), flush=True)
                last_db = os.path.getmtime(DB)
        except KeyboardInterrupt:
            print("\n[seed-sync] stopped", flush=True)
            return 0
        except Exception as exc:
            print("[%s] error: %s" % (stamp(), exc), flush=True)
        try:
            time.sleep(INTERVAL)
        except KeyboardInterrupt:
            print("\n[seed-sync] stopped", flush=True)
            return 0


if __name__ == "__main__":
    sys.exit(main())
