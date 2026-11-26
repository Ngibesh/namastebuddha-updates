"""Isolated rollback and balance checks for invoice/payment deletion."""
from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def close(actual, expected, label):
    assert abs(float(actual) - float(expected)) < 0.000001, f"{label}: {actual} != {expected}"


def run(folder: Path):
    os.environ["NAMASTE_BUDDHA_DATA_DIR"] = str(folder)
    import database
    import ledger

    database.init_db()
    conn = database.get_db()
    try:
        conn.execute("INSERT INTO students(admission_no,name,status) VALUES(?,?,'Active')", ("QA-INVOICE-ATOMIC", "QA invoice atomic"))
        student_id = conn.execute("SELECT id FROM students WHERE admission_no='QA-INVOICE-ATOMIC'").fetchone()[0]
        conn.execute("INSERT INTO courses(name,type,duration_days,fee,active,deleted) VALUES(?,?,?,?,1,0)", ("QA invoice course", "Package", 30, 2000))
        course_id = conn.execute("SELECT id FROM courses WHERE name='QA invoice course'").fetchone()[0]
        conn.execute(
            "INSERT INTO student_courses(student_id,course_id,status,fee,discount,total_fee,deposit,balance) VALUES(?,?,'Active',2000,0,2000,0,2000)",
            (student_id, course_id),
        )
        enrollment_id = conn.execute("SELECT id FROM student_courses WHERE student_id=?", (student_id,)).fetchone()[0]
        for invoice_no in ("QA-ATOMIC-INVOICE", "QA-KEEP-INVOICE"):
            conn.execute(
                "INSERT INTO billing(invoice_no,student_id,amount,discount,total,paid,due,status) VALUES(?,?,2000,0,2000,0,2000,'Issued')",
                (invoice_no, student_id),
            )
        conn.commit()
    finally:
        conn.close()

    def add_payment(invoice_no, amount):
        payment = ledger.record_payment(student_id, str(amount), course_id=course_id,
                                        enrollment_id=enrollment_id, invoice_no=invoice_no)
        conn = database.get_db()
        try:
            conn.execute(
                "INSERT INTO receipts(receipt_no,payment_id,student_id,token,amount_minor,created_at) VALUES(?,?,?,?,?,?)",
                (payment["receipt_no"], payment["id"], student_id, "qa-" + payment["receipt_no"],
                 round(amount * 100), "2026-01-01T00:00:00"),
            )
            conn.commit()
        finally:
            conn.close()
        return payment

    first = add_payment("QA-ATOMIC-INVOICE", 400)
    second = add_payment("QA-ATOMIC-INVOICE", 600)

    def state():
        conn = database.get_db()
        try:
            enrollment = conn.execute("SELECT deposit,balance FROM student_courses WHERE id=?", (enrollment_id,)).fetchone()
            bill = conn.execute("SELECT paid,due,status FROM billing WHERE invoice_no='QA-ATOMIC-INVOICE'").fetchone()
            payments = conn.execute("SELECT id,status,amount FROM payments ORDER BY id").fetchall()
            receipts = conn.execute("SELECT payment_id FROM receipts ORDER BY payment_id").fetchall()
            outbox = conn.execute("SELECT entity_id FROM sync_outbox WHERE entity='payment' ORDER BY entity_id").fetchall()
            return enrollment, bill, payments, receipts, outbox
        finally:
            conn.close()

    before = state()
    original_delete = ledger._delete_payment_row
    calls = []

    def fail_after_first(conn, payment_id):
        result = original_delete(conn, payment_id)
        calls.append(payment_id)
        if len(calls) == 2:
            raise RuntimeError("QA injected second-payment failure")
        return result

    ledger._delete_payment_row = fail_after_first
    try:
        try:
            ledger.delete_invoice(one_billing_id("QA-ATOMIC-INVOICE"), delete_payments=True)
        except RuntimeError as exc:
            assert "QA injected" in str(exc)
        else:
            raise AssertionError("injected invoice deletion failure did not surface")
    finally:
        ledger._delete_payment_row = original_delete

    after_failure = state()
    assert [tuple(row) for row in after_failure[2]] == [tuple(row) for row in before[2]], "payment rows changed after rollback"
    assert [tuple(row) for row in after_failure[3]] == [tuple(row) for row in before[3]], "receipt rows changed after rollback"
    assert [tuple(row) for row in after_failure[4]] == [tuple(row) for row in before[4]], "outbox rows changed after rollback"
    close(after_failure[0]["deposit"], before[0]["deposit"], "rollback deposit")
    close(after_failure[0]["balance"], before[0]["balance"], "rollback balance")
    close(after_failure[1]["paid"], before[1]["paid"], "rollback invoice paid")
    close(after_failure[1]["due"], before[1]["due"], "rollback invoice due")

    result = ledger.delete_invoice(one_billing_id("QA-ATOMIC-INVOICE"), delete_payments=True)
    assert result["payments_deleted"] == 2
    conn = database.get_db()
    try:
        assert conn.execute("SELECT 1 FROM billing WHERE invoice_no='QA-ATOMIC-INVOICE'").fetchone() is None
        assert conn.execute("SELECT 1 FROM payments WHERE id IN (?,?)", (first["id"], second["id"])).fetchone() is None
        assert conn.execute("SELECT 1 FROM receipts WHERE payment_id IN (?,?)", (first["id"], second["id"])).fetchone() is None
        assert conn.execute("SELECT 1 FROM sync_outbox WHERE entity='payment' AND entity_id IN (?,?)", (str(first["id"]), str(second["id"]))).fetchone() is None
        enrollment = conn.execute("SELECT deposit,balance FROM student_courses WHERE id=?", (enrollment_id,)).fetchone()
    finally:
        conn.close()
    close(enrollment["deposit"], 0, "deleted deposit")
    close(enrollment["balance"], 2000, "deleted balance")

    kept = add_payment("QA-KEEP-INVOICE", 250)
    ledger.delete_invoice(one_billing_id("QA-KEEP-INVOICE"), delete_payments=False)
    conn = database.get_db()
    try:
        payment = conn.execute("SELECT invoice_no,status FROM payments WHERE id=?", (kept["id"],)).fetchone()
        assert payment["invoice_no"] is None and payment["status"] == "Posted"
        assert conn.execute("SELECT 1 FROM billing WHERE invoice_no='QA-KEEP-INVOICE'").fetchone() is None
        enrollment = conn.execute("SELECT deposit,balance FROM student_courses WHERE id=?", (enrollment_id,)).fetchone()
    finally:
        conn.close()
    close(enrollment["deposit"], 250, "kept deposit")
    close(enrollment["balance"], 1750, "kept balance")
    print("PASS atomic invoice delete, rollback, linked receipts/outbox and keep-payment mode")


def one_billing_id(invoice_no):
    import database
    conn = database.get_db()
    try:
        return conn.execute("SELECT id FROM billing WHERE invoice_no=?", (invoice_no,)).fetchone()[0]
    finally:
        conn.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="namaste-invoice-delete-") as temp:
        run(Path(temp))
    print("TOTAL 1 FAILURES 0")
