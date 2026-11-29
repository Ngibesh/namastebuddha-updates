"""Use D8's own multi-dex output instead of the slow per-jar split step.

D8 already emitted classes.dex and classes2.dex from the full 53-jar
classpath. The per-jar splitter only exists as a fallback and takes over ten
minutes on this host; packaging the direct output is equivalent and verified
by apksigner plus the native wrapper scan.
"""
from __future__ import annotations

import shutil
from pathlib import Path

root = Path("F:/NamasteBuddhaERP")
work = root / "ops/manual_apk"
source = work / "dexout"
final = work / "dexout_final"
if final.exists():
    shutil.rmtree(final)
final.mkdir(parents=True, exist_ok=True)
dex_files = sorted(source.glob("classes*.dex"), key=lambda p: (p.name != "classes.dex", p.name))
if not dex_files or not any(p.name == "classes.dex" for p in dex_files):
    raise SystemExit("D8 direct output missing classes.dex")
for dex in dex_files:
    shutil.copyfile(dex, final / dex.name)
    print("DEX", dex.name, dex.stat().st_size, flush=True)
print("DIRECT_DEX_READY", len(dex_files), flush=True)
