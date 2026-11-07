"""Unified financial ledger.

Every payment is an immutable posted event with a receipt number and optional
idempotency key. Billing, enrollments and payments are updated in one transaction.
"""
import datetime
import json
import secrets

from database import get_db
from money import D, to_float, compute_due, compute_credit


def _now():
    return datetime.datetime.now().isoformat(timespec="seconds")


def _new_receipt_no():
    return "RCPT-" + datetime.datetime.now().strftime("%Y%m%d") + "-" + secrets.token_hex(3).upper()


def _student_balance(conn, student_id, enrollment_id=None):
    if enrollment_id:
        row = conn.execute(
            "SELECT COALESCE(SUM(balance),0) FROM student_courses WHERE student_id=? AND id=? AND status='Active'",
            (student_id, enrollment_id),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT COALESCE(SUM(balance),0) FROM student_courses WHERE student_id=? AND status='Active'",
            (student_id,),
        ).fetchone()
    return D(row[0] if row else 0)


def _apply_to_enrollment(conn, enrollment_id, amount):
    row = conn.execute(
        "SELECT total_fee, deposit FROM student_courses WHERE id=?", (enrollment_id,)
    ).fetchone()
    if not row:
        return D(0)
    total = D(row[0])
    deposit = D(row[1])
    applied = min(D(amount), max(D(0), total - deposit))
    new_deposit = deposit + applied
    new_balance = max(D(0), total - new_deposit)
    conn.execute(
        "UPDATE student_courses SET deposit=?, balance=? WHERE id=?",
        (to_float(new_deposit), to_float(new_balance), enrollment_id),
    )
    return applied


def record_payment(student_id, amount, method="Cash", notes="", course_id=None,
                   enrollment_id=None, invoice_no=None, idempotency_key=None,
                   date=None, user="system"):
    """Post a payment atomically. Returns a dict describing the posted event."""
    amount = D(amount)
    if amount <= 0:
        raise ValueError("Payment amount must be greater than zero.")
    date = date or datetime.date.today().isoformat()
    conn = get_db()
    try:
        student = conn.execute(
            "SELECT id, name, admission_no FROM students WHERE id=?", (student_id,)
        ).fetchone()
        if not student:
            raise ValueError("Student not found.")

        if idempotency_key:
            existing = conn.execute(
                "SELECT * FROM payments WHERE idempotency_key=?", (idempotency_key,)
            ).fetchone()
            if existing:
                return dict(existing)

        # Resolve enrollment -> course.
        if enrollment_id:
            enrollment = conn.execute(
                "SELECT id, course_id, total_fee, deposit, balance FROM student_courses WHERE id=? AND student_id=?",
                (enrollment_id, student_id),
            ).fetchone()
            if not enrollment:
                raise ValueError("Enrollment not found for this student.")
            course_id = enrollment["course_id"]
        elif course_id:
            enrollment = conn.execute(
                "SELECT id, course_id, total_fee, deposit, balance FROM student_courses WHERE student_id=? AND course_id=? AND status='Active' ORDER BY id LIMIT 1",
                (student_id, course_id),
            ).fetchone()
            if enrollment:
                enrollment_id = enrollment["id"]
            else:
                enrollment = None

        conn.execute("BEGIN IMMEDIATE")
        balance_before = _student_balance(conn, student_id, enrollment_id)
        credit = compute_credit(balance_before, amount) if amount > balance_before else D(0)
        balance_after = compute_due(balance_before, amount)
        receipt_no = _new_receipt_no()

        cur = conn.execute(
            """INSERT INTO payments(student_id,course_id,amount,date,method,notes,
               balance_before,balance_after,invoice_no,receipt_no,idempotency_key,credit_after,status)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'Posted')""",
            (
                student_id, course_id, to_float(amount), date, method, notes,
                to_float(balance_before), to_float(balance_after), invoice_no,
                receipt_no, idempotency_key, to_float(credit),
            ),
        )
        payment_id = cur.lastrowid

        if enrollment_id:
            _apply_to_enrollment(conn, enrollment_id, amount)
        else:
            # Distribute across the oldest active enrollments first.
            remaining = amount
            enrollments = conn.execute(
                "SELECT id, balance FROM student_courses WHERE student_id=? AND status='Active' ORDER BY id",
                (student_id,),
            ).fetchall()
            for item in enrollments:
                if remaining <= 0:
                    break
                applied = _apply_to_enrollment(conn, item["id"], remaining)
                remaining -= applied

        if invoice_no:
            bill = conn.execute(
                "SELECT id,total,paid FROM billing WHERE invoice_no=?", (invoice_no,)
            ).fetchone()
            if bill:
                new_paid = D(bill["paid"]) + amount
                new_due = compute_due(bill["total"], new_paid)
                status = "Paid" if new_due <= 0 else "Partial"
                conn.execute(
                    "UPDATE billing SET paid=?, due=?, status=? WHERE id=?",
                    (to_float(new_paid), to_float(new_due), status, bill["id"]),
                )

        payload = {
            "payment_id": payment_id,
            "student_id": student_id,
            "amount": str(amount),
            "receipt_no": receipt_no,
            "date": date,
        }
        conn.execute(
            """INSERT OR IGNORE INTO sync_outbox(entity,entity_id,operation,payload,created_at,idempotency_key)
               VALUES('payment',?, 'create', ?, ?, ?)""",
            (str(payment_id), json.dumps(payload), _now(), idempotency_key or receipt_no),
        )
        conn.commit()

        return {
            "id": payment_id,
            "payment_id": payment_id,
            "student_id": student_id,
            "student_name": student["name"],
            "admission_no": student["admission_no"],
            "amount": float(amount),
            "method": method,
            "date": date,
            "notes": notes,
            "course_id": course_id,
            "enrollment_id": enrollment_id,
            "invoice_no": invoice_no,
            "receipt_no": receipt_no,
            "balance_before": float(balance_before),
            "balance_after": float(balance_after),
            "credit_after": float(credit),
            "status": "Posted",
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def student_financials(student_id):
    conn = get_db()
    try:
        row = conn.execute(
            """SELECT COALESCE(SUM(total_fee),0) AS total_fee,
                      COALESCE(SUM(deposit),0) AS paid,
                      COALESCE(SUM(balance),0) AS balance
               FROM student_courses WHERE student_id=? AND status='Active'""",
            (student_id,),
        ).fetchone()
        credit = conn.execute(
            "SELECT COALESCE(SUM(credit_after),0) FROM payments WHERE student_id=? AND status='Posted'",
            (student_id,),
        ).fetchone()[0]
        return {
            "total_fee": float(row["total_fee"]),
            "paid": float(row["paid"]),
            "balance": float(row["balance"]),
            "credit": float(credit),
        }
    finally:
        conn.close()


def reverse_payment(payment_id, reason="Reversal", user="system"):
    """Immutable reversal: mark original reversed and post a negative counter-entry."""
    conn = get_db()
    try:
        original = conn.execute("SELECT * FROM payments WHERE id=?", (payment_id,)).fetchone()
        if not original:
            raise ValueError("Payment not found.")
        if original["status"] == "Reversed":
            raise ValueError("Payment is already reversed.")
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("UPDATE payments SET status='Reversed' WHERE id=?", (payment_id,))
        conn.execute(
            """INSERT INTO payments(student_id,course_id,amount,date,method,notes,
               balance_before,balance_after,invoice_no,receipt_no,status)
               VALUES(?,?,?,?,?,?,?,?,?,?,'Reversal')""",
            (
                original["student_id"], original["course_id"], -abs(original["amount"]),
                datetime.date.today().isoformat(), original["method"],
                f"Reversal of {original['receipt_no']}: {reason}",
                original["balance_after"], original["balance_before"],
                original["invoice_no"], "REV-" + original["receipt_no"],
            ),
        )
        if original["course_id"]:
            conn.execute(
                """UPDATE student_courses SET
                   deposit=MAX(0,deposit-?), balance=MIN(total_fee,balance+?)
                   WHERE student_id=? AND course_id=? AND status='Active'""",
                (original["amount"], original["amount"],
                 original["student_id"], original["course_id"]),
            )
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
