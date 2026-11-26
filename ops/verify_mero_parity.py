r"""Focused verification for the Mero-parity upgrade.

Checks source-level acceptance criteria and exercises the real API on a
short-lived QA student row that is always deleted in the finally block.
No production data is modified.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import sqlite3
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "erp.db"
BASES = ["http://127.0.0.1:8787", "http://127.0.0.1:8789"]
results: list[tuple[bool, str, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((bool(ok), name, str(detail)[:160]))
    print(("PASS" if ok else "FAIL"), name, str(detail)[:160])


def http(base: str, path: str, token: str | None = None, method: str = "GET", payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8", "replace")
            try:
                return resp.status, json.loads(raw or "{}")
            except json.JSONDecodeError:
                return resp.status, {"raw": raw[:20000]}
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")[:300]


# --- source assertions -------------------------------------------------------
mobile = (ROOT / "mobile.html").read_text(encoding="utf-8")
main = (ROOT / "main.py").read_text(encoding="utf-8")
server = (ROOT / "server.py").read_text(encoding="utf-8")
receipts = (ROOT / "receipts.py").read_text(encoding="utf-8")
invoices = (ROOT / "invoices.py").read_text(encoding="utf-8")

check("mobile:dashboard section permission-gated",
      '<section id="view-dashboard" class="view" data-perm="dashboard">' in mobile)
check("mobile:boot permission aware",
      "go(canPerm('dashboard') ? 'dashboard'" in mobile)
check("mobile:unknown route fallback is settings",
      "$('#view-' + route) || $('#view-settings')" in mobile)
check("mobile:no unconditional dashboard boot", "\n  go('dashboard');\n}" not in mobile)
check("mobile:amount fields present",
      all(x in mobile for x in ('id="a-amount"', 'id="a-discount-amount"', 'id="a-final"', 'FINAL AMOUNT · AUTOMATIC')))
check("mobile:auto calculation and payload",
      "function calcAdmissionFinal()" in mobile and "admission_amount: Number($('#a-amount').value || 0)" in mobile)
check("mobile:custom bill field present", 'id="a-custom-bill"' in mobile and "custom_bill_no: cleanCustomBillNo" in mobile)
check("desktop:custom bill field present", "CUSTOM BILL NO (OPTIONAL)" in main)
check("server:custom bill sanitized/stored", "clean_custom_bill_no" in server and "custom_bill_no: str = \"\"" in server)
check("docs:custom bill rendered", "Bill No" in receipts and "Bill No" in invoices)
check("mobile:course selector active only",
      "function nbSelectableCourse(course){" in mobile
      and "course.active !== 0 && course.deleted !== 1" in mobile
      and "filter(nbSelectableCourse)" in mobile)
check("desktop:dashboard not always visible",
      'ALWAYS_VISIBLE = {"settings", "backup", "about"}' in main)
check("desktop:final amount readonly automatic",
      "final_amount" in main and "S(\"automatic\")" in main)
check("server:final amount computed server-side",
      "final_amount = _compute_total(admission_amount, 0, discount_amount)" in server
      and "Client-supplied final_amount is deliberately ignored" in server)
check("documents:no generated text",
      "computer generated" not in receipts.lower()
      and "computer generated invoice" not in invoices.lower()
      and "Generated automatically" not in server)
check("documents:issued by last",
      '_text(draw, (55, 1220), "Issued by: " + issued_by[:75]' in receipts
      and '_text(draw, (55, 1228), f"Issued by: {issued_by}"[:90]' in invoices)

conn = sqlite3.connect(str(DB))
try:
    active = conn.execute("SELECT COUNT(*) FROM courses WHERE active=1").fetchone()[0]
    report = json.loads((ROOT / "ops" / "published" / "course_package_alignment_report.json").read_text(encoding="utf-8"))
    check("catalog:29 active Mero packages", active == report["authoritative_count"] == 29, f"active={active}")
finally:
    conn.close()

# --- live API calculation test (short-lived QA row) -------------------------
base = next((b for b in BASES if http(b, "/mobile")[0] == 200), None)
if not base:
    check("api:local server reachable", False, "no local server")
else:
    now = datetime.datetime.now().isoformat(timespec="seconds")
    later = (datetime.datetime.now() + datetime.timedelta(hours=1)).isoformat(timespec="seconds")
    token = "QA_PARITY_" + uuid.uuid4().hex
    conn = sqlite3.connect(str(DB))
    admin_id = conn.execute("SELECT id FROM users WHERE lower(role)='admin' ORDER BY id LIMIT 1").fetchone()[0]
    conn.execute(
        "INSERT INTO api_sessions(token_hash,user_id,device_name,created_at,expires_at,last_used_at) VALUES(?,?,?,?,?,?)",
        (hashlib.sha256(token.encode()).hexdigest(), admin_id, "mero-parity-qa", now, later, now),
    )
    conn.commit()
    conn.close()
    student_id = None
    admission_no = "QA-PARITY-" + uuid.uuid4().hex[:8].upper()
    try:
        status, created = http(base, "/api/students", token, "POST", {
            "admission_no": admission_no,
            "name": "QA Parity Check",
            "phone": "9800000001",
            "admission_amount": 18500,
            "discount_amount": 500,
            "final_amount": 1,  # deliberately wrong client value
        })
        check("api:student create", status == 201, f"status={status} {created}")
        student_id = created.get("id")
        status, row = http(base, f"/api/students/{student_id}", token)
        check("api:amounts stored", status == 200 and float(row.get("admission_amount") or 0) == 18500
              and float(row.get("discount_amount") or 0) == 500, f"row={row}")
        check("api:final amount automatic and client value ignored",
              float(row.get("final_amount") or 0) == 18000, f"final={row.get('final_amount')}")
        status, _ = http(base, f"/api/students/{student_id}", token, "PATCH", {"discount_amount": 1000,
                                                                                "final_amount": 99999})
        status, row = http(base, f"/api/students/{student_id}", token)
        check("api:final recomputed on update", float(row.get("final_amount") or 0) == 17500,
              f"final={row.get('final_amount')}")

        # Custom bill number QA (additive, cleaned up)
        custom_bill = "QA-BILL-001/A"
        status, _ = http(base, f"/api/students/{student_id}", token, "PATCH", {"custom_bill_no": custom_bill})
        status, row = http(base, f"/api/students/{student_id}", token)
        check("api:custom bill stored on student", status == 200 and row.get("custom_bill_no") == custom_bill,
              f"custom={row.get('custom_bill_no')}")
        status, bill = http(base, "/api/billing", token, "POST", {
            "student_id": student_id, "amount": 1000, "discount": 0, "paid": 0, "method": "Cash",
            "notes": "QA custom bill", "custom_bill_no": custom_bill,
        })
        check("api:billing create with custom bill", status == 201 and bill.get("custom_bill_no") == custom_bill,
              f"status={status} custom={bill.get('custom_bill_no')}")
        billing_id = bill.get("billing_id")
        status, got = http(base, f"/api/billing/{billing_id}", token)
        check("api:billing returns custom bill", status == 200 and (got.get("billing") or {}).get("custom_bill_no") == custom_bill,
              f"custom={((got.get('billing') or {}).get('custom_bill_no'))}")
        status, pay = http(base, "/api/payments", token, "POST", {
            "student_id": student_id, "amount": 100, "method": "Cash", "custom_bill_no": custom_bill,
        })
        check("api:payment create with custom bill", status == 201 and pay.get("custom_bill_no") == custom_bill,
              f"status={status} custom={pay.get('custom_bill_no')}")
        receipt_token = ((pay.get("receipt") or {}).get("token")) or ""
        if receipt_token:
            status, html = http(base, f"/receipts/{receipt_token}", token)
            page = json.dumps(html) if isinstance(html, dict) else str(html)
            check("api:public receipt shows custom bill", custom_bill in page, f"status={status}")
        else:
            check("api:public receipt shows custom bill", False, "no receipt token")
        if billing_id:
            conn2 = sqlite3.connect(str(DB))
            try:
                conn2.execute("DELETE FROM billing WHERE id=?", (billing_id,))
                conn2.commit()
            finally:
                conn2.close()
    finally:
        conn = sqlite3.connect(str(DB))
        try:
            if student_id:
                conn.execute("DELETE FROM receipts WHERE student_id=?", (student_id,))
                conn.execute("DELETE FROM payments WHERE student_id=?", (student_id,))
                conn.execute("DELETE FROM billing WHERE student_id=?", (student_id,))
                conn.execute("DELETE FROM admission_forms WHERE student_id=?", (student_id,))
                conn.execute("DELETE FROM students WHERE id=?", (student_id,))
            conn.execute("DELETE FROM api_sessions WHERE token_hash=?", (hashlib.sha256(token.encode()).hexdigest(),))
            conn.commit()
        finally:
            conn.close()

failures = sum(1 for ok, _, _ in results if not ok)
print(f"TOTAL {len(results)} FAILURES {failures}")
sys.exit(1 if failures else 0)
