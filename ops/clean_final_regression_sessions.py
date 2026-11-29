from __future__ import annotations

import sqlite3
from pathlib import Path

DB = Path("F:/NamasteBuddhaERP/erp.db")

conn = sqlite3.connect(str(DB))
try:
    before = conn.execute(
        "SELECT COUNT(*) FROM api_sessions WHERE device_name='final-regression-qa'"
    ).fetchone()[0]
    conn.execute(
        "DELETE FROM api_sessions WHERE device_name='final-regression-qa'"
    )
    conn.commit()
    after = conn.execute(
        "SELECT COUNT(*) FROM api_sessions WHERE device_name='final-regression-qa'"
    ).fetchone()[0]
finally:
    conn.close()

print("STALE_QA_SESSIONS_BEFORE", before)
print("STALE_QA_SESSIONS_AFTER", after)
raise SystemExit(0 if after == 0 else 1)
