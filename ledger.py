"""Unified financial ledger.

Every payment is an immutable posted event with a receipt number and optional
idempotency key. Billing, enrollments and payments are updated in one transaction.
"""
import datetime
import json
import os
import secrets

from branding import clean_custom_bill_no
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


def record_payment_on_connection(conn, student_id, amount, method="Cash", notes="", course_id=None,
                                 enrollment_id=None, invoice_no=None, idempotency_key=None,
                                 date=None, user="system", custom_bill_no=None):
    """Post a payment on a caller-owned transaction.

    The caller must already have a write transaction open. This helper performs
    no transaction control and does not close the supplied connection, allowing
    the durable relay to commit ERP and ledger bookkeeping atomically.
    """
    amount = D(amount)
    if amount <= 0:
        raise ValueError("Payment amount must be greater than zero.")
    date = date or datetime.date.today().isoformat()
    student = conn.execute(
        "SELECT id, name, admission_no, custom_bill_no FROM students WHERE id=?", (student_id,)
    ).fetchone()
    if not student:
        raise ValueError("Student not found.")
    cleaned_custom_bill_no = clean_custom_bill_no(custom_bill_no)
    if not cleaned_custom_bill_no:
        cleaned_custom_bill_no = clean_custom_bill_no(student["custom_bill_no"] if "custom_bill_no" in student.keys() else "")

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

    # Idempotency check runs while the caller holds its write transaction.
    if idempotency_key:
        existing = conn.execute(
            "SELECT * FROM payments WHERE idempotency_key=?", (idempotency_key,)
        ).fetchone()
        if existing:
            return dict(existing)
    balance_before = _student_balance(conn, student_id, enrollment_id)
    credit = compute_credit(balance_before, amount) if amount > balance_before else D(0)
    balance_after = compute_due(balance_before, amount)
    receipt_no = _new_receipt_no()

    cur = conn.execute(
        """INSERT INTO payments(student_id,course_id,amount,date,method,notes,
           balance_before,balance_after,invoice_no,receipt_no,idempotency_key,credit_after,status,issued_by,custom_bill_no)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'Posted',?,?)""",
        (
            student_id, course_id, to_float(amount), date, method, notes,
            to_float(balance_before), to_float(balance_after), invoice_no,
            receipt_no, idempotency_key, to_float(credit), user or "",
            cleaned_custom_bill_no,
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
        "custom_bill_no": cleaned_custom_bill_no,
    }
    conn.execute(
        """INSERT OR IGNORE INTO sync_outbox(entity,entity_id,operation,payload,created_at,idempotency_key)
           VALUES('payment',?, 'create', ?, ?, ?)""",
        (str(payment_id), json.dumps(payload), _now(), idempotency_key or receipt_no),
    )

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
        "issued_by": user or "",
        "custom_bill_no": cleaned_custom_bill_no,
    }


def record_payment(student_id, amount, method="Cash", notes="", course_id=None,
                   enrollment_id=None, invoice_no=None, idempotency_key=None,
                   date=None, user="system", custom_bill_no=None):
    """Post a payment atomically. Returns a dict describing the posted event."""
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        result = record_payment_on_connection(
            conn, student_id, amount, method=method, notes=notes, course_id=course_id,
            enrollment_id=enrollment_id, invoice_no=invoice_no,
            idempotency_key=idempotency_key, date=date, user=user,
            custom_bill_no=custom_bill_no,
        )
        conn.commit()
        return result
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
                      COALESCE(SUM(balance),0) AS balance,
                      COALESCE(SUM(fee),0) AS package_amount,
                      COALESCE(SUM(discount),0) AS total_discount
               FROM student_courses WHERE student_id=? AND status='Active'""",
            (student_id,),
        ).fetchone()
        packages = conn.execute(
            """SELECT sc.id AS enrollment_id, c.id AS course_id, c.name AS package_name,
                      sc.fee, sc.discount, sc.total_fee, sc.deposit, sc.balance, sc.status
               FROM student_courses sc LEFT JOIN courses c ON c.id=sc.course_id
               WHERE sc.student_id=? ORDER BY sc.id DESC""",
            (student_id,),
        ).fetchall()
        posted = conn.execute(
            "SELECT COALESCE(SUM(amount),0) FROM payments WHERE student_id=? AND status='Posted'",
            (student_id,),
        ).fetchone()[0]
        deposited = conn.execute(
            "SELECT COALESCE(SUM(deposit),0) FROM student_courses WHERE student_id=?",
            (student_id,),
        ).fetchone()[0]
        credit = max(D(0), D(posted) - D(deposited))
        return {
            "total_fee": float(row["total_fee"]),
            "paid": float(row["paid"]),
            "balance": float(row["balance"]),
            "package_amount": float(row["package_amount"]),
            "total_discount": float(row["total_discount"]),
            "credit": float(credit),
            "packages": [dict(p) for p in packages],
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
        applied = min(D(original["amount"]), D(original["balance_before"] or 0))
        _reverse_payment_effect(conn, original["student_id"], original["course_id"], applied)
        _reverse_billing_effect(conn, original["invoice_no"], D(original["amount"]))
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _apply_payment_effect(conn, student_id, course_id, amount):
    """Apply a payment amount to enrollments (used when restoring a reversal)."""
    amount = D(amount)
    if amount <= 0:
        return
    if course_id:
        row = conn.execute(
            "SELECT id FROM student_courses WHERE student_id=? AND course_id=? AND status='Active' ORDER BY id LIMIT 1",
            (student_id, course_id),
        ).fetchone()
        if row:
            _apply_to_enrollment(conn, row["id"], amount)
            return
    remaining = amount
    for item in conn.execute(
        "SELECT id, balance FROM student_courses WHERE student_id=? AND status='Active' ORDER BY id",
        (student_id,),
    ).fetchall():
        if remaining <= 0:
            break
        applied = _apply_to_enrollment(conn, item["id"], remaining)
        remaining -= applied


def _reverse_payment_effect(conn, student_id, course_id, amount):
    """Remove a payment's effect from enrollments, capped so balances stay valid."""
    amount = D(amount)
    if amount <= 0:
        return
    if course_id:
        conn.execute(
            """UPDATE student_courses SET
               deposit=MAX(0, deposit-?), balance=MIN(COALESCE(total_fee,0), balance+?)
               WHERE student_id=? AND course_id=? AND status='Active'""",
            (to_float(amount), to_float(amount), student_id, course_id),
        )
        return
    remaining = amount
    for row in conn.execute(
        "SELECT id, total_fee, deposit FROM student_courses WHERE student_id=? AND status='Active' ORDER BY id",
        (student_id,),
    ).fetchall():
        if remaining <= 0:
            break
        deposit = D(row["deposit"])
        applied = min(remaining, deposit)
        if applied <= 0:
            continue
        new_deposit = max(D(0), deposit - applied)
        new_balance = max(D(0), D(row["total_fee"]) - new_deposit)
        conn.execute(
            "UPDATE student_courses SET deposit=?, balance=? WHERE id=?",
            (to_float(new_deposit), to_float(new_balance), row["id"]),
        )
        remaining -= applied


def _apply_billing_effect(conn, invoice_no, amount):
    if not invoice_no:
        return
    bill = conn.execute(
        "SELECT id,total,paid FROM billing WHERE invoice_no=?", (invoice_no,)
    ).fetchone()
    if not bill:
        return
    new_paid = max(D(0), D(bill["paid"]) + D(amount))
    new_due = compute_due(bill["total"], new_paid)
    status = "Paid" if new_due <= 0 else ("Partial" if new_paid > 0 else "Issued")
    conn.execute(
        "UPDATE billing SET paid=?, due=?, status=? WHERE id=?",
        (to_float(new_paid), to_float(new_due), status, bill["id"]),
    )


def _reverse_billing_effect(conn, invoice_no, amount):
    if not invoice_no:
        return
    bill = conn.execute(
        "SELECT id,total,paid FROM billing WHERE invoice_no=?", (invoice_no,)
    ).fetchone()
    if not bill:
        return
    new_paid = max(D(0), D(bill["paid"]) - D(amount))
    new_due = compute_due(bill["total"], new_paid)
    status = "Paid" if new_due <= 0 else ("Partial" if new_paid > 0 else "Issued")
    conn.execute(
        "UPDATE billing SET paid=?, due=?, status=? WHERE id=?",
        (to_float(new_paid), to_float(new_due), status, bill["id"]),
    )


def update_payment(payment_id, amount=None, method=None, date=None, notes=None, custom_bill_no=None, user="system"):
    """Edit a posted payment (amount/date/method/notes/custom bill no) and rebalance everything."""
    conn = get_db()
    try:
        payment = conn.execute("SELECT * FROM payments WHERE id=?", (payment_id,)).fetchone()
        if not payment:
            raise ValueError("Payment not found.")
        if (payment["status"] or "Posted") != "Posted":
            raise ValueError("Only posted payments can be edited. Reverse it first.")
        old_amount = D(payment["amount"])
        new_amount = D(amount) if amount not in (None, "") else old_amount
        if new_amount <= 0:
            raise ValueError("Payment amount must be greater than zero.")
        existing_custom = ""
        try:
            existing_custom = payment["custom_bill_no"] or ""
        except Exception:
            existing_custom = ""
        new_custom_bill_no = clean_custom_bill_no(custom_bill_no) if custom_bill_no is not None else existing_custom
        conn.execute("BEGIN IMMEDIATE")
        if new_amount != old_amount:
            old_applied = min(old_amount, D(payment["balance_before"] or 0))
            _reverse_payment_effect(conn, payment["student_id"], payment["course_id"], old_applied)
            _reverse_billing_effect(conn, payment["invoice_no"], old_amount)
            _apply_payment_effect(conn, payment["student_id"], payment["course_id"], new_amount)
            _apply_billing_effect(conn, payment["invoice_no"], new_amount)
        balance_before = D(payment["balance_before"] or 0)
        balance_after = compute_due(balance_before, new_amount)
        credit_after = compute_credit(balance_before, new_amount) if new_amount > balance_before else D(0)
        conn.execute(
            "UPDATE payments SET amount=?, method=?, date=?, notes=?, custom_bill_no=?, "
            "balance_after=?, credit_after=? WHERE id=?",
            (to_float(new_amount), method or payment["method"], date or payment["date"],
             payment["notes"] if notes is None else notes, new_custom_bill_no,
             to_float(balance_after), to_float(credit_after), payment_id),
        )
        conn.commit()
        return {
            "payment_id": payment_id,
            "amount": float(new_amount),
            "method": method or payment["method"],
            "date": date or payment["date"],
            "custom_bill_no": new_custom_bill_no,
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _delete_payment_row(conn, payment_id):
    payment = conn.execute("SELECT * FROM payments WHERE id=?", (payment_id,)).fetchone()
    if not payment:
        raise ValueError("Payment not found.")

    status = payment["status"] or "Posted"
    amount = D(payment["amount"])
    deleted_ids = [payment_id]

    if status == "Reversal":
        receipt_no = payment["receipt_no"] or ""
        original_receipt = receipt_no[4:] if receipt_no.startswith("REV-") else None
        original = conn.execute(
            "SELECT * FROM payments WHERE receipt_no=?", (original_receipt,)
        ).fetchone() if original_receipt else None
        if original:
            conn.execute("UPDATE payments SET status='Posted' WHERE id=?", (original["id"],))
            applied = min(D(original["amount"]), D(original["balance_before"] or 0))
            _apply_payment_effect(conn, original["student_id"], original["course_id"], applied)
            _apply_billing_effect(conn, original["invoice_no"], D(original["amount"]))
    else:
        if status == "Posted":
            applied = min(amount, D(payment["balance_before"] or 0))
            _reverse_payment_effect(conn, payment["student_id"], payment["course_id"], applied)
            _reverse_billing_effect(conn, payment["invoice_no"], amount)
        elif status == "Reversed":
            counter = conn.execute(
                "SELECT id FROM payments WHERE receipt_no=?",
                ("REV-" + (payment["receipt_no"] or ""),),
            ).fetchone()
            if counter:
                deleted_ids.append(counter["id"])

    receipt_paths = []
    placeholders = ",".join("?" for _ in deleted_ids)
    receipt_rows = conn.execute(
        f"SELECT file_path,pdf_path FROM receipts WHERE payment_id IN ({placeholders})",
        deleted_ids,
    ).fetchall()
    for row in receipt_rows:
        receipt_paths.extend(path for path in (row["file_path"], row["pdf_path"]) if path)
    conn.execute(f"DELETE FROM receipts WHERE payment_id IN ({placeholders})", deleted_ids)
    conn.execute(
        f"DELETE FROM sync_outbox WHERE entity='payment' AND entity_id IN ({placeholders})",
        [str(value) for value in deleted_ids],
    )
    conn.execute(f"DELETE FROM payments WHERE id IN ({placeholders})", deleted_ids)
    return {
        "deleted": True,
        "payment_id": payment_id,
        "student_id": payment["student_id"],
        "amount": float(amount),
        "status": status,
        "receipt_paths": receipt_paths,
    }


def delete_payment(payment_id, user="system"):
    """Permanently delete a payment and restore every balance it affected."""
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        result = _delete_payment_row(conn, payment_id)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    for path in result["receipt_paths"]:
        try:
            if os.path.exists(path):
                os.remove(path)
        except Exception:
            pass
    result.pop("receipt_paths", None)
    return result


def delete_invoice(billing_id, delete_payments=True, user="system"):
    """Delete an invoice and its linked payment effects in one transaction."""
    conn = get_db()
    receipt_paths = []
    try:
        conn.execute("BEGIN IMMEDIATE")
        bill = conn.execute("SELECT * FROM billing WHERE id=?", (billing_id,)).fetchone()
        if not bill:
            raise ValueError("Invoice not found.")
        invoice_no = bill["invoice_no"]
        linked = conn.execute(
            "SELECT id FROM payments WHERE invoice_no=? ORDER BY id", (invoice_no,)
        ).fetchall()
        if delete_payments:
            for row in linked:
                receipt_paths.extend(_delete_payment_row(conn, row["id"])["receipt_paths"])
        else:
            conn.execute("UPDATE payments SET invoice_no=NULL WHERE invoice_no=?", (invoice_no,))
        conn.execute("DELETE FROM billing WHERE id=?", (billing_id,))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    for path in receipt_paths:
        try:
            if os.path.exists(path):
                os.remove(path)
        except Exception:
            pass

    removed_files = []
    try:
        from invoices import delete_invoice_files
        removed_files = delete_invoice_files(invoice_no)
    except Exception:
        pass

    return {
        "deleted": True,
        "billing_id": billing_id,
        "invoice_no": invoice_no,
        "payments_deleted": len(linked) if delete_payments else 0,
        "removed_files": removed_files,
    }
