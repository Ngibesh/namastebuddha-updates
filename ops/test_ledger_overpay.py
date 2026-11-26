"""Isolated ledger regression checks for overpayment edit, reversal and credit."""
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
        conn.execute("INSERT INTO students(admission_no,name,status) VALUES(?,?, 'Active')", ("QA-LEDGER-OVERPAY", "QA ledger overpay"))
        student_id = conn.execute("SELECT id FROM students WHERE admission_no='QA-LEDGER-OVERPAY'").fetchone()[0]
        conn.execute("INSERT INTO courses(name,type,duration_days,fee,active,deleted) VALUES(?,?,?,?,1,0)", ("QA ledger course", "Package", 37, 4500))
        course_id = conn.execute("SELECT id FROM courses WHERE name='QA ledger course'").fetchone()[0]
        conn.execute(
            "INSERT INTO student_courses(student_id,course_id,status,fee,discount,total_fee,deposit,balance) VALUES(?,?,'Active',4500,0,4500,2500,2000)",
            (student_id, course_id),
        )
        enrollment_id = conn.execute("SELECT id FROM student_courses WHERE student_id=?", (student_id,)).fetchone()[0]
        conn.execute(
            "INSERT INTO billing(invoice_no,student_id,amount,discount,total,paid,due,status) VALUES(?,?,4500,0,4500,2500,2000,'Partial')",
            ("QA-LEDGER-INVOICE", student_id),
        )
        conn.execute(
            "INSERT INTO payments(student_id,course_id,amount,date,method,balance_before,balance_after,invoice_no,receipt_no,status) VALUES(?,?,2500,date('now'),'Cash',4500,2000,'QA-LEDGER-INVOICE','QA-LEDGER-OPENING','Posted')",
            (student_id, course_id),
        )
        conn.commit()
    finally:
        conn.close()

    def state():
        conn = database.get_db()
        try:
            enrollment = conn.execute("SELECT deposit,balance FROM student_courses WHERE id=?", (enrollment_id,)).fetchone()
            bill = conn.execute("SELECT paid,due,status FROM billing WHERE invoice_no='QA-LEDGER-INVOICE'").fetchone()
            return enrollment, bill
        finally:
            conn.close()

    payment = ledger.record_payment(student_id, "2222.22", course_id=course_id,
                                    enrollment_id=enrollment_id, invoice_no="QA-LEDGER-INVOICE")
    enrollment, bill = state()
    close(enrollment["deposit"], 4500, "overpay deposit")
    close(enrollment["balance"], 0, "overpay balance")
    close(bill["paid"], 4722.22, "overpay invoice paid")
    close(bill["due"], 0, "overpay invoice due")
    close(payment["credit_after"], 222.22, "overpay credit")

    extra = ledger.record_payment(student_id, "100", course_id=course_id,
                                  enrollment_id=enrollment_id, invoice_no="QA-LEDGER-INVOICE")
    close(ledger.student_financials(student_id)["credit"], 322.22, "credit before edit")
    ledger.update_payment(payment["id"], amount="1000")
    enrollment, bill = state()
    close(enrollment["deposit"], 3500, "edited deposit")
    close(enrollment["balance"], 1000, "edited balance")
    close(bill["paid"], 3600, "edited invoice paid")
    close(bill["due"], 900, "edited invoice due")
    close(ledger.student_financials(student_id)["credit"], 100, "credit after edit")
    conn = database.get_db()
    try:
        edited = conn.execute("SELECT balance_before,balance_after,credit_after FROM payments WHERE id=?", (payment["id"],)).fetchone()
    finally:
        conn.close()
    close(edited["balance_before"], 2000, "edited balance_before")
    close(edited["balance_after"], 1000, "edited balance_after")
    close(edited["credit_after"], 0, "edited credit_after")

    ledger.update_payment(payment["id"], amount="2222.22")
    ledger.delete_payment(extra["id"])
    enrollment, bill = state()
    close(enrollment["deposit"], 4500, "delete extra deposit")
    close(enrollment["balance"], 0, "delete extra balance")
    close(bill["paid"], 4722.22, "delete extra invoice paid")
    ledger.delete_payment(payment["id"])
    enrollment, bill = state()
    close(enrollment["deposit"], 2500, "delete overpay deposit")
    close(enrollment["balance"], 2000, "delete overpay balance")
    close(bill["paid"], 2500, "delete overpay invoice paid")
    close(bill["due"], 2000, "delete overpay invoice due")

    payment = ledger.record_payment(student_id, "2222.22", course_id=course_id,
                                    enrollment_id=enrollment_id, invoice_no="QA-LEDGER-INVOICE")
    ledger.reverse_payment(payment["id"], reason="QA regression")
    enrollment, bill = state()
    close(enrollment["deposit"], 2500, "reverse overpay deposit")
    close(enrollment["balance"], 2000, "reverse overpay balance")
    close(bill["paid"], 2500, "reverse overpay invoice paid")
    close(bill["due"], 2000, "reverse overpay invoice due")
    conn = database.get_db()
    try:
        reversal_id = conn.execute("SELECT id FROM payments WHERE receipt_no=?", ("REV-" + payment["receipt_no"],)).fetchone()[0]
    finally:
        conn.close()
    ledger.delete_payment(reversal_id)
    enrollment, bill = state()
    close(enrollment["deposit"], 4500, "restore reversal deposit")
    close(enrollment["balance"], 0, "restore reversal balance")
    close(bill["paid"], 4722.22, "restore reversal invoice paid")
    close(bill["due"], 0, "restore reversal invoice due")
    print("PASS overpay edit, delete, reversal, restore and current credit")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="namaste-ledger-overpay-") as temp:
        run(Path(temp))
    print("TOTAL 1 FAILURES 0")
