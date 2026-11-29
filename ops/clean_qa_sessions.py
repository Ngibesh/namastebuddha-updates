import sqlite3
from pathlib import Path

db = Path("F:/NamasteBuddhaERP/erp.db")
conn = sqlite3.connect(str(db))
try:
    before = conn.execute(
        "SELECT COUNT(*) FROM api_sessions WHERE device_name='final-regression-qa'"
    ).fetchone()[0]
    conn.execute("DELETE FROM api_sessions WHERE device_name='final-regression-qa'")
    conn.commit()
    after = conn.execute(
        "SELECT COUNT(*) FROM api_sessions WHERE device_name='final-regression-qa'"
    ).fetchone()[0]
finally:
    conn.close()
print("QA_SESSIONS_BEFORE", before)
print("QA_SESSIONS_AFTER", after)
