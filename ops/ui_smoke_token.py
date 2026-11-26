"""Create or delete a short-lived QA admin session for the mobile UI smoke test.

Usage:
  python ops/ui_smoke_token.py create   -> prints JSON {"token": ..., "user": {...}}
  python ops/ui_smoke_token.py delete <token>
"""
import hashlib
import json
import os
import sqlite3
import sys
import uuid
from datetime import datetime, timedelta

DB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "erp.db")


def create() -> None:
    token = "QA_UI_" + uuid.uuid4().hex
    now = datetime.now().isoformat(timespec="seconds")
    later = (datetime.now() + timedelta(hours=1)).isoformat(timespec="seconds")
    conn = sqlite3.connect(DB)
    try:
        row = conn.execute("SELECT * FROM users WHERE id=1").fetchone()
        if not row:
            raise SystemExit("admin user id=1 missing")
        cols = [d[0] for d in conn.execute("SELECT * FROM users LIMIT 1").description]
        user = dict(zip(cols, row))
        user.pop("password_hash", None)
        user.pop("password", None)
        conn.execute(
            "INSERT INTO api_sessions(token_hash,user_id,device_name,created_at,expires_at,last_used_at) "
            "VALUES(?,?,?,?,?,?)",
            (hashlib.sha256(token.encode()).hexdigest(), 1, "ui-smoke-qa", now, later, now),
        )
        conn.commit()
    finally:
        conn.close()
    print(json.dumps({"token": token, "user": user}))


def delete(token: str) -> None:
    conn = sqlite3.connect(DB)
    try:
        conn.execute("DELETE FROM api_sessions WHERE token_hash=?",
                     (hashlib.sha256(token.encode()).hexdigest(),))
        conn.commit()
    finally:
        conn.close()
    print("deleted")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "create"
    if cmd == "create":
        create()
    elif cmd == "delete" and len(sys.argv) > 2:
        delete(sys.argv[2])
    else:
        raise SystemExit("usage: ui_smoke_token.py create | delete <token>")
