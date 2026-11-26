"""Isolated financial-edit and latest-package parity regressions.

Every database, session, payment, receipt, invoice, and form is synthetic and
stored in a temporary directory.  The production ERP database is never opened.
Run with unittest; pytest is not required.
"""
from __future__ import annotations

import gc
import json
import os
from pathlib import Path
import secrets
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True

_IMPORT_TEMP = tempfile.TemporaryDirectory(prefix="namaste-financial-integrity-import-")
_OLD_IMPORT_DATA_DIR = os.environ.get("NAMASTE_BUDDHA_DATA_DIR")
os.environ["NAMASTE_BUDDHA_DATA_DIR"] = _IMPORT_TEMP.name

import database  # noqa: E402
import invoices  # noqa: E402
import receipts  # noqa: E402
import server  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from money import D  # noqa: E402


def _cleanup_import_fixture():
    gc.collect()
    for attempt in range(20):
        try:
            _IMPORT_TEMP.cleanup()
            break
        except PermissionError:
            gc.collect()
            if attempt == 19:
                raise
            time.sleep(0.05)
    if _OLD_IMPORT_DATA_DIR is None:
        os.environ.pop("NAMASTE_BUDDHA_DATA_DIR", None)
    else:
        os.environ["NAMASTE_BUDDHA_DATA_DIR"] = _OLD_IMPORT_DATA_DIR


unittest.addModuleCleanup(_cleanup_import_fixture)


class FinancialEditIntegrityTests(unittest.TestCase):
    SNAPSHOT_TABLES = (
        "students", "student_courses", "payments", "billing", "receipts",
        "admission_forms", "audit_log", "sync_outbox",
    )

    def setUp(self):
        expected_import_db = Path(_IMPORT_TEMP.name).resolve() / "erp.db"
        self.assertEqual(Path(database.DB_PATH).resolve(), expected_import_db)
        self.assertNotEqual(Path(database.DB_PATH).resolve(), (ROOT / "erp.db").resolve())

        self.temp = tempfile.TemporaryDirectory(prefix="namaste-financial-integrity-")
        self.root = Path(self.temp.name)
        self.old_data_dir = os.environ.get("NAMASTE_BUDDHA_DATA_DIR")
        self.old_database_paths = (database.BASE_DIR, database.DB_PATH)
        self.old_invoice_dir = invoices.INVOICE_DIR
        self.old_receipt_paths = (receipts.APP_DIR, receipts.RECEIPT_DIR)
        self.client = None
        self.addCleanup(self._cleanup_fixture)

        os.environ["NAMASTE_BUDDHA_DATA_DIR"] = str(self.root)
        database.BASE_DIR = str(self.root)
        database.DB_PATH = str(self.root / "erp.db")
        invoices.INVOICE_DIR = str(self.root / "invoice")
        receipts.APP_DIR = str(self.root)
        receipts.RECEIPT_DIR = str(self.root / "receipts")
        Path(invoices.INVOICE_DIR).mkdir()
        Path(receipts.RECEIPT_DIR).mkdir()
        database.init_db()
        self._seed_catalogue_and_auth()
        self.client = TestClient(server.app, base_url="https://erp.example.test")

    def _cleanup_fixture(self):
        if self.client is not None:
            self.client.close()
            self.client = None
        database.BASE_DIR, database.DB_PATH = self.old_database_paths
        invoices.INVOICE_DIR = self.old_invoice_dir
        receipts.APP_DIR, receipts.RECEIPT_DIR = self.old_receipt_paths
        if self.old_data_dir is None:
            os.environ.pop("NAMASTE_BUDDHA_DATA_DIR", None)
        else:
            os.environ["NAMASTE_BUDDHA_DATA_DIR"] = self.old_data_dir
        gc.collect()
        for attempt in range(20):
            try:
                self.temp.cleanup()
                break
            except PermissionError:
                gc.collect()
                if attempt == 19:
                    raise
                time.sleep(0.05)

    def _conn(self):
        return database.get_db()

    def _seed_catalogue_and_auth(self):
        conn = self._conn()
        try:
            self.course = dict(conn.execute(
                "SELECT id,name,type,duration_days,fee FROM courses WHERE name='Car - 7 days'",
            ).fetchone())
            self.other_course = dict(conn.execute(
                "SELECT id,name,type,duration_days,fee FROM courses WHERE name='Car - 30 days'",
            ).fetchone())
            self.custom_course_id = conn.execute(
                """INSERT INTO courses(name,type,duration_days,fee,active,deleted)
                   VALUES('QA Financial Custom Package','QA',11,111,1,0)""",
            ).lastrowid
            self.deleted_course_id = conn.execute(
                "SELECT id FROM courses WHERE name='Bike - 1 days'",
            ).fetchone()[0]
            conn.execute(
                "UPDATE courses SET active=0,deleted=1 WHERE id=?", (self.deleted_course_id,),
            )
            user_id = conn.execute(
                """INSERT INTO users(username,password,full_name,role,active,permissions)
                   VALUES('qa-financial-admin','fixture-only','QA Financial Admin','Admin',1,'{}')""",
            ).lastrowid
            self.token = "qa-financial-admin-token"
            conn.execute(
                "INSERT INTO api_sessions(token_hash,user_id,created_at,expires_at) VALUES(?,?,?,?)",
                (server._hash_token(self.token), user_id,
                 "2026-01-01T00:00:00", "2999-01-01T00:00:00"),
            )
            conn.commit()
        finally:
            conn.close()

    def _headers(self):
        return {"Authorization": "Bearer " + self.token}

    def _insert_student(
        self, label, *, course_id=None, fee=0, discount=0, advance=0, deposit=0,
        ledger_amount=None, with_invoice=False, status="Active",
    ):
        if ledger_amount is None:
            ledger_amount = deposit
        total = float(max(D(0), D(fee) - D(discount)))
        package_name = ""
        if course_id is not None:
            conn = self._conn()
            try:
                package_name = conn.execute(
                    "SELECT name FROM courses WHERE id=?", (course_id,),
                ).fetchone()[0]
            finally:
                conn.close()
        conn = self._conn()
        try:
            student_id = conn.execute(
                """INSERT INTO students(admission_no,name,phone,status,package_name,
                   admission_amount,discount_amount,final_amount,advance_amount,admission_date,
                   created_at,updated_at,version) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,1)""",
                ("QA-FIN-" + label, "QA Financial " + label, "9800000001", status, package_name,
                 fee, discount, total, advance, "2026-01-01",
                 "2026-01-01T00:00:00", "2026-01-01T00:00:00"),
            ).lastrowid
            enrollment_id = None
            if course_id is not None:
                enrollment_id = conn.execute(
                    """INSERT INTO student_courses(student_id,course_id,start_date,end_date,status,
                       fee,discount,total_fee,deposit,balance) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                    (student_id, course_id, "2026-01-01", "2026-02-15", status,
                     fee, discount, total, deposit, max(0.0, total - float(deposit))),
                ).lastrowid
            form_id = self._insert_form(
                conn, student_id, label + "-form", package_name, fee, discount, total, advance,
            )
            payment_id = None
            if ledger_amount > 0:
                payment_id = conn.execute(
                    """INSERT INTO payments(student_id,course_id,amount,date,method,notes,
                       balance_before,balance_after,receipt_no,status,issued_by)
                       VALUES(?,?,?,'2026-01-01','Cash','QA opening ledger',?,?,?,'Posted','QA')""",
                    (student_id, course_id, ledger_amount, total,
                     max(0.0, total - float(ledger_amount)), "QA-FIN-PAY-" + label),
                ).lastrowid
                conn.execute(
                    """INSERT INTO receipts(receipt_no,payment_id,student_id,token,amount_minor,
                       created_at,published) VALUES(?,?,?,?,?,?,0)""",
                    ("QA-FIN-PAY-" + label, payment_id, student_id,
                     "qa-fin-receipt-" + label, int(D(ledger_amount) * 100),
                     "2026-01-01T00:00:00"),
                )
            billing_id = None
            if with_invoice:
                billing_id = conn.execute(
                    """INSERT INTO billing(invoice_no,student_id,amount,discount,total,paid,due,
                       method,date,status,issued_by) VALUES(?,?,?,?,?,?,?,'Cash','2026-01-01','Partial','QA')""",
                    ("QA-FIN-INV-" + label, student_id, fee, discount, total,
                     ledger_amount, max(0.0, total - float(ledger_amount))),
                ).lastrowid
            conn.commit()
            return {
                "student_id": student_id, "enrollment_id": enrollment_id,
                "form_id": form_id, "payment_id": payment_id, "billing_id": billing_id,
            }
        finally:
            conn.close()

    def _insert_form(
        self, conn, student_id, label, package_name="", fee=0, discount=0,
        total=0, advance=0, marker=None,
    ):
        data = {
            "marker": marker or label,
            "notes": "preserve unrelated form data",
            "package_name": package_name,
            "amount": float(fee),
            "admission_amount": float(fee),
            "discount_amount": float(discount),
            "final_amount": float(total),
            "advance_amount": float(advance),
        }
        suffix = secrets.token_hex(4).upper()
        return conn.execute(
            """INSERT INTO admission_forms(student_id,form_no,token,data_json,created_at,updated_at)
               VALUES(?,?,?,?,?,?)""",
            (student_id, "QA-FIN-FORM-" + label + "-" + suffix,
             "qa-fin-token-" + label + "-" + suffix.lower(),
             json.dumps(data, ensure_ascii=False), "2026-01-01T00:00:00", "2026-01-01T00:00:00"),
        ).lastrowid

    def _add_enrollment(
        self, student_id, course_id, *, fee, discount=0, deposit=0, status="Active",
        start="2026-02-01", end="2026-06-01",
    ):
        total = float(max(D(0), D(fee) - D(discount)))
        conn = self._conn()
        try:
            enrollment_id = conn.execute(
                """INSERT INTO student_courses(student_id,course_id,start_date,end_date,status,
                   fee,discount,total_fee,deposit,balance) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (student_id, course_id, start, end, status, fee, discount, total,
                 deposit, max(0.0, total - float(deposit))),
            ).lastrowid
            conn.commit()
            return enrollment_id
        finally:
            conn.close()

    def _set_summary_from_enrollment(self, student_id, enrollment_id, form_id):
        conn = self._conn()
        try:
            enrollment = conn.execute(
                """SELECT sc.fee,sc.discount,sc.total_fee,c.name AS package_name
                   FROM student_courses sc JOIN courses c ON c.id=sc.course_id WHERE sc.id=?""",
                (enrollment_id,),
            ).fetchone()
            advance = conn.execute(
                "SELECT advance_amount FROM students WHERE id=?", (student_id,),
            ).fetchone()[0]
            conn.execute(
                """UPDATE students SET package_name=?,admission_amount=?,discount_amount=?,
                   final_amount=? WHERE id=?""",
                (enrollment["package_name"], enrollment["fee"], enrollment["discount"],
                 enrollment["total_fee"], student_id),
            )
            row = conn.execute(
                "SELECT data_json FROM admission_forms WHERE id=?", (form_id,),
            ).fetchone()
            data = json.loads(row["data_json"] or "{}")
            data.update({
                "package_name": enrollment["package_name"],
                "amount": float(enrollment["fee"]),
                "admission_amount": float(enrollment["fee"]),
                "discount_amount": float(enrollment["discount"]),
                "final_amount": float(enrollment["total_fee"]),
                "advance_amount": float(advance),
            })
            conn.execute(
                "UPDATE admission_forms SET data_json=? WHERE id=?",
                (json.dumps(data, ensure_ascii=False), form_id),
            )
            conn.commit()
        finally:
            conn.close()

    def _row(self, table, row_id):
        conn = self._conn()
        try:
            row = conn.execute(f"SELECT * FROM {table} WHERE id=?", (row_id,)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def _latest_form(self, student_id):
        conn = self._conn()
        try:
            row = conn.execute(
                "SELECT * FROM admission_forms WHERE student_id=? ORDER BY id DESC LIMIT 1",
                (student_id,),
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def _snapshot(self):
        conn = self._conn()
        try:
            return {
                table: [dict(row) for row in conn.execute(
                    f"SELECT * FROM {table} ORDER BY id",
                )]
                for table in self.SNAPSHOT_TABLES
            }
        finally:
            conn.close()

    def _assert_summary(self, student_id, form_id, course, fee, discount, total, advance):
        student = self._row("students", student_id)
        self.assertEqual(
            (student["package_name"], student["admission_amount"],
             student["discount_amount"], student["final_amount"], student["advance_amount"]),
            (course["name"], float(fee), float(discount), float(total), float(advance)),
        )
        form = self._row("admission_forms", form_id)
        data = json.loads(form["data_json"])
        self.assertEqual(
            (data["package_name"], data["amount"], data["admission_amount"],
             data["discount_amount"], data["final_amount"], data["advance_amount"]),
            (course["name"], float(fee), float(fee), float(discount), float(total), float(advance)),
        )

    def test_student_advance_edits_are_rejected_atomically(self):
        main = self._insert_student(
            "advance-reject", course_id=self.course["id"], fee=5000, discount=500,
            advance=1200, deposit=1200, with_invoice=True,
        )
        unrelated = self._insert_student(
            "advance-unrelated", course_id=self.other_course["id"], fee=19500,
            advance=300, deposit=300, with_invoice=True,
        )
        before = self._snapshot()
        for value in (0, 9999):
            with self.subTest(advance_amount=value):
                response = self.client.patch(
                    f"/api/students/{main['student_id']}", headers=self._headers(),
                    json={
                        "advance_amount": value, "admission_amount": 100,
                        "discount_amount": 50, "course_id": self.other_course["id"],
                        "status": "Cancelled",
                    },
                )
                self.assertEqual(response.status_code, 409, response.text)
                self.assertIn("immutable", response.json()["detail"])
                self.assertIn("POST /api/payments", response.json()["detail"])
                self.assertEqual(self._snapshot(), before)
        self.assertEqual(
            self._row("students", unrelated["student_id"]),
            next(row for row in before["students"] if row["id"] == unrelated["student_id"]),
        )

    def test_same_student_advance_is_noop_and_recalculation_never_clamps(self):
        main = self._insert_student(
            "advance-recalculate", course_id=self.course["id"], fee=5000, discount=500,
            advance=4000, deposit=4000, with_invoice=True,
        )
        before = self._snapshot()
        same = self.client.patch(
            f"/api/students/{main['student_id']}", headers=self._headers(),
            json={"advance_amount": "4000.00"},
        )
        self.assertEqual(same.status_code, 200, same.text)
        self.assertEqual(self._snapshot(), before)

        response = self.client.patch(
            f"/api/students/{main['student_id']}", headers=self._headers(),
            json={"admission_amount": 2000, "discount_amount": 500, "final_amount": 0.01},
        )
        self.assertEqual(response.status_code, 200, response.text)
        student = self._row("students", main["student_id"])
        enrollment = self._row("student_courses", main["enrollment_id"])
        self.assertEqual((student["final_amount"], student["advance_amount"]), (1500, 4000))
        self.assertEqual(
            (enrollment["fee"], enrollment["discount"], enrollment["total_fee"],
             enrollment["deposit"], enrollment["balance"]),
            (2000, 500, 1500, 4000, 0),
        )
        self._assert_summary(
            main["student_id"], main["form_id"], self.course, 2000, 500, 1500, 4000,
        )
        after = self._snapshot()
        for table in ("payments", "billing", "receipts"):
            self.assertEqual(after[table], before[table])

    def test_enrollment_deposit_edits_are_rejected_and_payments_remain_the_money_path(self):
        main = self._insert_student(
            "deposit-reject", course_id=self.course["id"], fee=5000,
            advance=1000, deposit=1000, with_invoice=True,
        )
        before = self._snapshot()
        for value in (0, 5000):
            with self.subTest(deposit=value):
                response = self.client.patch(
                    f"/api/enrollments/{main['enrollment_id']}", headers=self._headers(),
                    json={
                        "deposit": value, "course_id": self.other_course["id"],
                        "fee": 100, "discount": 50, "status": "Cancelled",
                    },
                )
                self.assertEqual(response.status_code, 409, response.text)
                self.assertIn("immutable", response.json()["detail"])
                self.assertIn("POST /api/payments", response.json()["detail"])
                self.assertEqual(self._snapshot(), before)

        paid = self.client.post(
            "/api/payments", headers=self._headers(),
            json={
                "student_id": main["student_id"], "enrollment_id": main["enrollment_id"],
                "amount": 250, "method": "Cash", "notes": "QA actual new money",
            },
        )
        self.assertEqual(paid.status_code, 201, paid.text)
        self.assertEqual(paid.json()["amount"], 250)
        enrollment = self._row("student_courses", main["enrollment_id"])
        student = self._row("students", main["student_id"])
        self.assertEqual((enrollment["deposit"], enrollment["balance"]), (1250, 3750))
        self.assertEqual(student["advance_amount"], 1000)
        after = self._snapshot()
        self.assertEqual(after["payments"][:len(before["payments"])], before["payments"])
        self.assertEqual(after["billing"], before["billing"])
        self.assertEqual(after["receipts"][:len(before["receipts"])], before["receipts"])
        self.assertEqual(len(after["payments"]), len(before["payments"]) + 1)

    def test_same_enrollment_deposit_is_allowed_without_rewriting_it(self):
        main = self._insert_student(
            "deposit-same", course_id=self.course["id"], fee=5000,
            advance=500, deposit=500,
        )
        before = self._snapshot()
        same_only = self.client.patch(
            f"/api/enrollments/{main['enrollment_id']}", headers=self._headers(),
            json={"deposit": "500.00"},
        )
        self.assertEqual(same_only.status_code, 200, same_only.text)
        self.assertEqual(self._snapshot(), before)
        response = self.client.patch(
            f"/api/enrollments/{main['enrollment_id']}", headers=self._headers(),
            json={"deposit": "500.00", "fee": 6000, "discount": 500},
        )
        self.assertEqual(response.status_code, 200, response.text)
        enrollment = self._row("student_courses", main["enrollment_id"])
        self.assertEqual(
            (enrollment["fee"], enrollment["discount"], enrollment["total_fee"],
             enrollment["deposit"], enrollment["balance"]),
            (6000, 500, 5500, 500, 5000),
        )
        self._assert_summary(
            main["student_id"], main["form_id"], self.course, 6000, 500, 5500, 500,
        )
        after = self._snapshot()
        for table in ("payments", "billing", "receipts"):
            self.assertEqual(after[table], before[table])

    def test_latest_enrollment_syncs_summary_and_latest_form_for_money_course_and_status(self):
        main = self._insert_student(
            "latest", course_id=self.course["id"], fee=5000, discount=500,
            advance=1000, deposit=1000, with_invoice=True,
        )
        unrelated = self._insert_student(
            "latest-unrelated", course_id=self.course["id"], fee=5000,
            advance=200, deposit=200,
        )
        latest_id = self._add_enrollment(
            main["student_id"], self.other_course["id"], fee=19500,
            discount=1000, deposit=2000, end="2026-12-31",
        )
        conn = self._conn()
        try:
            latest_form_id = self._insert_form(
                conn, main["student_id"], "latest-form", self.other_course["name"],
                19500, 1000, 18500, 1000, marker="latest form marker",
            )
            conn.commit()
        finally:
            conn.close()
        self._set_summary_from_enrollment(main["student_id"], latest_id, latest_form_id)
        before = self._snapshot()
        unrelated_before = self._row("students", unrelated["student_id"])

        response = self.client.patch(
            f"/api/enrollments/{latest_id}", headers=self._headers(),
            json={
                "course_id": self.course["id"], "fee": 4321,
                "discount": 321, "status": "Completed",
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        latest = self._row("student_courses", latest_id)
        self.assertEqual(
            (latest["course_id"], latest["fee"], latest["discount"], latest["total_fee"],
             latest["deposit"], latest["balance"], latest["status"], latest["end_date"]),
            (self.course["id"], 4321, 321, 4000, 2000, 2000, "Completed", "2026-12-31"),
        )
        self._assert_summary(
            main["student_id"], latest_form_id, self.course, 4321, 321, 4000, 1000,
        )
        latest_form = json.loads(self._row("admission_forms", latest_form_id)["data_json"])
        self.assertEqual(latest_form["marker"], "latest form marker")
        self.assertEqual(latest_form["notes"], "preserve unrelated form data")
        self.assertEqual(self._row("admission_forms", main["form_id"]),
                         next(row for row in before["admission_forms"] if row["id"] == main["form_id"]))
        after = self._snapshot()
        for table in ("payments", "billing", "receipts"):
            self.assertEqual(after[table], before[table])
        self.assertEqual(self._row("students", unrelated["student_id"]), unrelated_before)

        # A status-only edit is also a synchronization trigger, even when the
        # newest enrollment is no longer Active.
        conn = self._conn()
        try:
            conn.execute(
                """UPDATE students SET package_name='STALE',admission_amount=1,
                   discount_amount=2,final_amount=3 WHERE id=?""",
                (main["student_id"],),
            )
            stale = json.loads(self._row("admission_forms", latest_form_id)["data_json"])
            stale.update({"package_name": "STALE", "admission_amount": 1,
                          "discount_amount": 2, "final_amount": 3})
            conn.execute(
                "UPDATE admission_forms SET data_json=? WHERE id=?",
                (json.dumps(stale), latest_form_id),
            )
            conn.commit()
        finally:
            conn.close()
        status_only = self.client.patch(
            f"/api/enrollments/{latest_id}", headers=self._headers(),
            json={"status": "On Hold"},
        )
        self.assertEqual(status_only.status_code, 200, status_only.text)
        self._assert_summary(
            main["student_id"], latest_form_id, self.course, 4321, 321, 4000, 1000,
        )
        self.assertEqual(self._row("student_courses", latest_id)["status"], "On Hold")

    def test_older_enrollment_changes_never_overwrite_latest_package_summary(self):
        main = self._insert_student(
            "older", course_id=self.course["id"], fee=5000, discount=500,
            advance=700, deposit=1000, with_invoice=True,
        )
        latest_id = self._add_enrollment(
            main["student_id"], self.other_course["id"], fee=19500,
            discount=1000, deposit=2000, status="Completed", end="2026-12-31",
        )
        conn = self._conn()
        try:
            latest_form_id = self._insert_form(
                conn, main["student_id"], "older-latest-form", self.other_course["name"],
                19500, 1000, 18500, 700, marker="do not replace from older enrollment",
            )
            conn.commit()
        finally:
            conn.close()
        self._set_summary_from_enrollment(main["student_id"], latest_id, latest_form_id)
        before = self._snapshot()
        response = self.client.patch(
            f"/api/enrollments/{main['enrollment_id']}", headers=self._headers(),
            json={
                "course_id": self.other_course["id"], "fee": 111,
                "discount": 11, "status": "On Hold",
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        older = self._row("student_courses", main["enrollment_id"])
        self.assertEqual(
            (older["course_id"], older["fee"], older["discount"], older["total_fee"],
             older["deposit"], older["balance"], older["status"]),
            (self.other_course["id"], 111, 11, 100, 1000, 0, "On Hold"),
        )
        after = self._snapshot()
        self.assertEqual(after["students"], before["students"])
        self.assertEqual(after["admission_forms"], before["admission_forms"])
        self.assertEqual(after["student_courses"][-1],
                         next(row for row in before["student_courses"] if row["id"] == latest_id))
        for table in ("payments", "billing", "receipts"):
            self.assertEqual(after[table], before[table])
        self._assert_summary(
            main["student_id"], latest_form_id, self.other_course, 19500, 1000, 18500, 700,
        )

    def test_student_money_edit_targets_newest_enrollment_even_when_completed(self):
        main = self._insert_student(
            "student-latest-target", course_id=self.course["id"], fee=5000, discount=500,
            advance=700, deposit=1000, with_invoice=True,
        )
        latest_id = self._add_enrollment(
            main["student_id"], self.other_course["id"], fee=19500,
            discount=1000, deposit=2000, status="Completed", end="2026-12-31",
        )
        conn = self._conn()
        try:
            latest_form_id = self._insert_form(
                conn, main["student_id"], "student-latest-form", self.other_course["name"],
                19500, 1000, 18500, 700, marker="student latest target",
            )
            conn.commit()
        finally:
            conn.close()
        self._set_summary_from_enrollment(main["student_id"], latest_id, latest_form_id)
        before = self._snapshot()

        response = self.client.patch(
            f"/api/students/{main['student_id']}", headers=self._headers(),
            json={"admission_amount": 4321, "discount_amount": 321},
        )
        self.assertEqual(response.status_code, 200, response.text)
        latest = self._row("student_courses", latest_id)
        self.assertEqual(
            (latest["course_id"], latest["fee"], latest["discount"], latest["total_fee"],
             latest["deposit"], latest["balance"], latest["status"], latest["end_date"]),
            (self.other_course["id"], 4321, 321, 4000, 2000, 2000, "Completed", "2026-12-31"),
        )
        self.assertEqual(self._row("student_courses", main["enrollment_id"]),
                         next(row for row in before["student_courses"] if row["id"] == main["enrollment_id"]))
        self._assert_summary(
            main["student_id"], latest_form_id, self.other_course, 4321, 321, 4000, 700,
        )
        after = self._snapshot()
        for table in ("payments", "billing", "receipts"):
            self.assertEqual(after[table], before[table])

    def test_unchanged_deleted_package_remains_editable_without_restoring_it(self):
        main = self._insert_student(
            "historical-edit", course_id=self.deleted_course_id, fee=5000,
            advance=500, deposit=500,
        )
        self._set_summary_from_enrollment(main["student_id"], main["enrollment_id"], main["form_id"])
        before = self._snapshot()

        enrollment_response = self.client.patch(
            f"/api/enrollments/{main['enrollment_id']}", headers=self._headers(),
            json={"course_id": self.deleted_course_id, "fee": 4321, "discount": 321},
        )
        self.assertEqual(enrollment_response.status_code, 200, enrollment_response.text)
        enrollment = self._row("student_courses", main["enrollment_id"])
        self.assertEqual(
            (enrollment["course_id"], enrollment["fee"], enrollment["discount"],
             enrollment["total_fee"], enrollment["deposit"], enrollment["balance"]),
            (self.deleted_course_id, 4321, 321, 4000, 500, 3500),
        )
        deleted = self._row("courses", self.deleted_course_id)
        self.assertEqual((deleted["active"], deleted["deleted"]), (0, 1))
        self._assert_summary(
            main["student_id"], main["form_id"], deleted, 4321, 321, 4000, 500,
        )

        student_response = self.client.patch(
            f"/api/students/{main['student_id']}", headers=self._headers(),
            json={"course_id": self.deleted_course_id, "admission_amount": 5000, "discount_amount": 500},
        )
        self.assertEqual(student_response.status_code, 200, student_response.text)
        enrollment = self._row("student_courses", main["enrollment_id"])
        self.assertEqual(
            (enrollment["course_id"], enrollment["fee"], enrollment["discount"],
             enrollment["total_fee"], enrollment["deposit"], enrollment["balance"]),
            (self.deleted_course_id, 5000, 500, 4500, 500, 4000),
        )
        self._assert_summary(
            main["student_id"], main["form_id"], deleted, 5000, 500, 4500, 500,
        )
        stable = self._snapshot()
        rejected = self.client.patch(
            f"/api/enrollments/{main['enrollment_id']}", headers=self._headers(),
            json={"course_id": self.custom_course_id, "fee": 1},
        )
        self.assertEqual(rejected.status_code, 400, rejected.text)
        self.assertEqual(self._snapshot(), stable)
        self.assertEqual((self._row("courses", self.deleted_course_id)["active"],
                          self._row("courses", self.deleted_course_id)["deleted"]), (0, 1))
        for table in ("payments", "billing", "receipts"):
            self.assertEqual(stable[table], before[table])

    def test_create_enrollment_syncs_latest_summary_and_preserves_existing_ledgers(self):
        main = self._insert_student(
            "create-sync", course_id=self.course["id"], fee=5000, discount=500,
            advance=900, deposit=1000, with_invoice=True,
        )
        unrelated = self._insert_student(
            "create-unrelated", course_id=self.course["id"], fee=5000,
            advance=100, deposit=100, with_invoice=True,
        )
        conn = self._conn()
        try:
            latest_form_id = self._insert_form(
                conn, main["student_id"], "create-latest-form", self.course["name"],
                5000, 500, 4500, 900, marker="create sync marker",
            )
            conn.commit()
        finally:
            conn.close()
        before = self._snapshot()
        response = self.client.post(
            "/api/enrollments", headers=self._headers(),
            json={
                "student_id": main["student_id"], "course_id": self.other_course["id"],
                "start_date": "2026-03-01", "end_date": "2027-12-31",
                "fee": 6000, "discount": 600, "deposit": 2500, "status": "Active",
            },
        )
        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        self.assertEqual((body["total_fee"], body["deposit"], body["balance"]), (5400, 2500, 2900))
        self.assertNotIn("error", body["payment"])
        self.assertEqual(body["payment"]["amount"], 2500)
        created = self._row("student_courses", body["id"])
        self.assertEqual(
            (created["start_date"], created["end_date"], created["deposit"], created["balance"]),
            ("2026-03-01", "2027-12-31", 2500, 2900),
        )
        self._assert_summary(
            main["student_id"], latest_form_id, self.other_course, 6000, 600, 5400, 900,
        )
        self.assertEqual(self._row("student_courses", main["enrollment_id"]),
                         next(row for row in before["student_courses"] if row["id"] == main["enrollment_id"]))
        self.assertEqual(self._row("admission_forms", main["form_id"]),
                         next(row for row in before["admission_forms"] if row["id"] == main["form_id"]))
        after = self._snapshot()
        for table in ("payments", "billing", "receipts"):
            self.assertEqual(after[table][:len(before[table])], before[table])
        self.assertEqual(len(after["payments"]), len(before["payments"]) + 1)
        self.assertEqual(self._row("students", unrelated["student_id"]),
                         next(row for row in before["students"] if row["id"] == unrelated["student_id"]))

    def test_custom_duration_and_explicit_end_dates_survive_package_sync(self):
        main = self._insert_student("duration", advance=100)
        conn = self._conn()
        try:
            conn.execute(
                "UPDATE courses SET duration_days=45 WHERE id=?", (self.course["id"],),
            )
            conn.commit()
        finally:
            conn.close()
        created = self.client.post(
            "/api/enrollments", headers=self._headers(),
            json={
                "student_id": main["student_id"], "course_id": self.course["id"],
                "start_date": "2026-01-01", "end_date": "", "deposit": 100,
            },
        )
        self.assertEqual(created.status_code, 201, created.text)
        enrollment_id = created.json()["id"]
        self.assertEqual(self._row("student_courses", enrollment_id)["end_date"], "2026-02-15")

        changed = self.client.patch(
            f"/api/enrollments/{enrollment_id}", headers=self._headers(),
            json={
                "course_id": self.other_course["id"], "fee": 20000,
                "discount": 500, "status": "Completed",
            },
        )
        self.assertEqual(changed.status_code, 200, changed.text)
        enrollment = self._row("student_courses", enrollment_id)
        self.assertEqual(
            (enrollment["end_date"], enrollment["deposit"], enrollment["balance"]),
            ("2026-02-15", 100, 19400),
        )
        self._assert_summary(
            main["student_id"], main["form_id"], self.other_course, 20000, 500, 19500, 100,
        )

        derived = self.client.patch(
            f"/api/enrollments/{enrollment_id}", headers=self._headers(),
            json={"course_id": self.course["id"], "start_date": "2026-03-01", "end_date": ""},
        )
        self.assertEqual(derived.status_code, 200, derived.text)
        enrollment = self._row("student_courses", enrollment_id)
        self.assertEqual(enrollment["end_date"], "2026-04-15")
        self.assertEqual((enrollment["fee"], enrollment["discount"], enrollment["deposit"]),
                         (20000, 500, 100))
        self._assert_summary(
            main["student_id"], main["form_id"], self.course, 20000, 500, 19500, 100,
        )

        explicit = self.client.post(
            "/api/enrollments", headers=self._headers(),
            json={
                "student_id": main["student_id"], "course_id": self.course["id"],
                "start_date": "2026-05-01", "end_date": "2026-09-09",
            },
        )
        self.assertEqual(explicit.status_code, 201, explicit.text)
        self.assertEqual(self._row("student_courses", explicit.json()["id"])["end_date"], "2026-09-09")
        self.assertEqual(self._row("student_courses", enrollment_id)["end_date"], "2026-04-15")

    def test_enrollment_course_selection_remains_mero_only_and_atomic(self):
        main = self._insert_student(
            "mero-only", course_id=self.course["id"], fee=5000,
            advance=100, deposit=100,
        )
        before = self._snapshot()
        for course_id in (self.custom_course_id, self.deleted_course_id):
            with self.subTest(operation="patch", course_id=course_id):
                response = self.client.patch(
                    f"/api/enrollments/{main['enrollment_id']}", headers=self._headers(),
                    json={"course_id": course_id, "fee": 1},
                )
                self.assertEqual(response.status_code, 400, response.text)
                self.assertEqual(self._snapshot(), before)
            with self.subTest(operation="create", course_id=course_id):
                response = self.client.post(
                    "/api/enrollments", headers=self._headers(),
                    json={
                        "student_id": main["student_id"], "course_id": course_id,
                        "start_date": "2026-01-01", "deposit": 100,
                    },
                )
                self.assertEqual(response.status_code, 400, response.text)
                self.assertEqual(self._snapshot(), before)


if __name__ == "__main__":
    unittest.main(verbosity=2)
