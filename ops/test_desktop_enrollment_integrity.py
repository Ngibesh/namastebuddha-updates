"""Focused isolated regressions for the desktop enrollment persistence helper.

The real schema, ledger.record_payment_on_connection, summary synchronizer, and
receipt renderer run only against a TemporaryDirectory database.  Application
imports are redirected before any path-binding module is loaded, every test
rebinds module-level database paths/get_db functions, and all bindings are
restored during cleanup.  The production ERP database is never opened.

Run with the bundled interpreter:

    apk/devtools/python/python.exe -B -m unittest ops.test_desktop_enrollment_integrity -v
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
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
PRODUCTION_DB = (ROOT / "erp.db").resolve()
TEMP_PREFIX = "namaste-desktop-enrollment-integrity-"
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True

_IMPORT_TEMP = tempfile.TemporaryDirectory(prefix=TEMP_PREFIX + "import-")
_OLD_IMPORT_DATA_DIR = os.environ.get("NAMASTE_BUDDHA_DATA_DIR")
_OLD_IMPORT_SYS_PATH = sys.path[:]
_OLD_IMPORT_DONT_WRITE_BYTECODE = sys.dont_write_bytecode
os.environ["NAMASTE_BUDDHA_DATA_DIR"] = _IMPORT_TEMP.name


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
    sys.path[:] = _OLD_IMPORT_SYS_PATH
    sys.dont_write_bytecode = _OLD_IMPORT_DONT_WRITE_BYTECODE
    if _OLD_IMPORT_DATA_DIR is None:
        os.environ.pop("NAMASTE_BUDDHA_DATA_DIR", None)
    else:
        os.environ["NAMASTE_BUDDHA_DATA_DIR"] = _OLD_IMPORT_DATA_DIR


unittest.addModuleCleanup(_cleanup_import_fixture)

import database  # noqa: E402
import invoices  # noqa: E402
import receipts  # noqa: E402
import admission_form  # noqa: E402
import onedrive_sync  # noqa: E402
import cloud_backup  # noqa: E402
import server  # noqa: E402
import ledger  # noqa: E402
import main  # noqa: E402


def isolated_database_path(path: str | os.PathLike[str], root: Path) -> Path:
    """Accept only this run's <temporary-root>/erp.db, never production."""
    candidate = Path(path).expanduser().resolve()
    temporary_root = Path(root).expanduser().resolve()
    if candidate == PRODUCTION_DB:
        raise AssertionError("refusing to use the production ERP database")
    try:
        relative = candidate.relative_to(temporary_root)
    except ValueError as exc:
        raise AssertionError("database path is outside the temporary fixture") from exc
    if relative.parts != ("erp.db",):
        raise AssertionError("database must be erp.db directly in the temporary root")
    return candidate


def require_temporary_binding(value: str | os.PathLike[str], root: Path, label: str) -> Path:
    path = Path(value).expanduser().resolve()
    if path == PRODUCTION_DB:
        raise AssertionError(f"{label} points at the production database")
    try:
        path.relative_to(root)
    except ValueError as exc:
        raise AssertionError(f"{label} points outside the temporary fixture: {path}") from exc
    return path


class DesktopEnrollmentPathGuardTests(unittest.TestCase):
    def test_database_guard_rejects_production_and_unowned_paths(self):
        with tempfile.TemporaryDirectory(prefix=TEMP_PREFIX + "guard-") as folder:
            root = Path(folder).resolve()
            self.assertEqual(isolated_database_path(root / "erp.db", root), root / "erp.db")
            for path in (
                PRODUCTION_DB,
                root.parent / "erp.db",
                root / "nested" / "erp.db",
                root,
            ):
                with self.subTest(path=path):
                    with self.assertRaises(AssertionError):
                        isolated_database_path(path, root)
            with self.assertRaises(AssertionError):
                require_temporary_binding(PRODUCTION_DB, root, "database.DB_PATH")


class DesktopEnrollmentIntegrityTests(unittest.TestCase):
    STATE_TABLES = (
        "students", "student_courses", "payments", "receipts", "admission_forms",
        "audit_log", "sync_outbox", "relay_change_log",
    )

    def setUp(self):
        expected_import_db = Path(_IMPORT_TEMP.name).resolve() / "erp.db"
        self.assertEqual(Path(database.DB_PATH).resolve(), expected_import_db)
        self.assertNotEqual(Path(database.DB_PATH).resolve(), PRODUCTION_DB)

        self.temp = tempfile.TemporaryDirectory(prefix=TEMP_PREFIX)
        self.root = Path(self.temp.name).resolve()
        self.db_path = isolated_database_path(self.root / "erp.db", self.root)
        self.receipt_dir = self.root / "receipts"
        self.invoice_dir = self.root / "invoice"
        self.form_dir = self.root / "admission_forms"
        self.old_data_dir = os.environ.get("NAMASTE_BUDDHA_DATA_DIR")
        self._patchers = []
        self.addCleanup(self._cleanup_fixture)

        os.environ["NAMASTE_BUDDHA_DATA_DIR"] = str(self.root)
        self._original_database_get_db = database.get_db

        def guarded_get_db():
            # Fail closed before sqlite3.connect if any binding escapes the fixture.
            self._assert_isolated_bindings()
            return self._original_database_get_db()

        self._patch(database, "BASE_DIR", str(self.root))
        self._patch(database, "DB_PATH", str(self.db_path))
        for module in (main, server, receipts, invoices, admission_form, cloud_backup):
            self._patch(module, "DB_PATH", str(self.db_path))
        for module in (database, main, server, receipts, invoices, admission_form,
                       ledger, cloud_backup):
            self._patch(module, "get_db", guarded_get_db)

        self._patch(main, "CLOUD_TOKEN_DIR", str(self.root / "cloud_tokens"))
        self._patch(main, "INVOICE_DIR", str(self.invoice_dir))
        self._patch(server, "INVOICE_DIR", str(self.invoice_dir))
        self._patch(receipts, "APP_DIR", str(self.root))
        self._patch(receipts, "RECEIPT_DIR", str(self.receipt_dir))
        self._patch(invoices, "APP_DIR", str(self.root))
        self._patch(invoices, "INVOICE_DIR", str(self.invoice_dir))
        self._patch(admission_form, "APP_DIR", str(self.root))
        self._patch(admission_form, "FORM_DIR", str(self.form_dir))
        self._patch(onedrive_sync, "APP_DIR", str(self.root))
        self._patch(onedrive_sync, "CONFIG_PATH", str(self.root / "cloud_config.json"))
        self._patch(onedrive_sync, "TOKEN_DIR", str(self.root / "cloud_tokens"))
        self._patch(cloud_backup, "APP_DIR", str(self.root))
        self._patch(cloud_backup, "CONFIG_PATH", str(self.root / "cloud_config.json"))
        self._patch(cloud_backup, "TOKEN_DIR", str(self.root / "cloud_tokens"))
        self._patch(cloud_backup, "DEFAULT_CLIENT_PATH",
                    str(self.root / "google_client_secret.json"))
        # Receipt rendering must not inspect a real tunnel log or public URL file.
        self._patch(receipts, "_live_tunnel_url", lambda: "")
        self._patch(receipts, "_public_url_override", lambda: "")

        for folder in (self.receipt_dir, self.invoice_dir, self.form_dir,
                       self.root / "cloud_tokens"):
            folder.mkdir(parents=True, exist_ok=True)
        self._assert_isolated_bindings()
        database.init_db()
        self._assert_isolated_bindings()
        self._seed_courses()
        self._assert_isolated_bindings()
        for table in ("students", "student_courses", "payments", "receipts"):
            self.assertEqual(self._count(table), 0, f"fixture unexpectedly seeded {table}")

    def _patch(self, module, name, value):
        patcher = mock.patch.object(module, name, value)
        patcher.start()
        self._patchers.append(patcher)

    def _cleanup_fixture(self):
        for patcher in reversed(self._patchers):
            patcher.stop()
        self._patchers.clear()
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

    def _assert_isolated_bindings(self):
        configured_root = Path(os.environ.get("NAMASTE_BUDDHA_DATA_DIR", "")).resolve()
        self.assertEqual(configured_root, self.root)
        self.assertEqual(isolated_database_path(database.DB_PATH, self.root), self.db_path)
        bindings = (
            ("database.BASE_DIR", database.BASE_DIR),
            ("main.DB_PATH", main.DB_PATH),
            ("main.CLOUD_TOKEN_DIR", main.CLOUD_TOKEN_DIR),
            ("main.INVOICE_DIR", main.INVOICE_DIR),
            ("server.DB_PATH", server.DB_PATH),
            ("server.INVOICE_DIR", server.INVOICE_DIR),
            ("receipts.DB_PATH", receipts.DB_PATH),
            ("receipts.APP_DIR", receipts.APP_DIR),
            ("receipts.RECEIPT_DIR", receipts.RECEIPT_DIR),
            ("invoices.APP_DIR", invoices.APP_DIR),
            ("invoices.INVOICE_DIR", invoices.INVOICE_DIR),
            ("admission_form.APP_DIR", admission_form.APP_DIR),
            ("admission_form.FORM_DIR", admission_form.FORM_DIR),
            ("onedrive_sync.APP_DIR", onedrive_sync.APP_DIR),
            ("onedrive_sync.CONFIG_PATH", onedrive_sync.CONFIG_PATH),
            ("onedrive_sync.TOKEN_DIR", onedrive_sync.TOKEN_DIR),
            ("cloud_backup.APP_DIR", cloud_backup.APP_DIR),
            ("cloud_backup.CONFIG_PATH", cloud_backup.CONFIG_PATH),
            ("cloud_backup.TOKEN_DIR", cloud_backup.TOKEN_DIR),
            ("cloud_backup.DEFAULT_CLIENT_PATH", cloud_backup.DEFAULT_CLIENT_PATH),
        )
        for label, value in bindings:
            require_temporary_binding(value, self.root, label)

    def _seed_courses(self):
        conn = self._conn()
        try:
            first = conn.execute(
                "SELECT * FROM courses WHERE name='Car - 7 days'"
            ).fetchone()
            second = conn.execute(
                "SELECT * FROM courses WHERE name='Car - 30 days'"
            ).fetchone()
            self.assertIsNotNone(first)
            self.assertIsNotNone(second)
            # The catalogue rows come from the real temporary schema; only their
            # fixture fees are normalized for deterministic financial assertions.
            conn.execute("UPDATE courses SET fee=5000,active=1,deleted=0 WHERE id=?",
                         (first["id"],))
            conn.execute("UPDATE courses SET fee=12000,active=1,deleted=0 WHERE id=?",
                         (second["id"],))
            conn.commit()
            self.course = dict(conn.execute(
                "SELECT * FROM courses WHERE id=?", (first["id"],)
            ).fetchone())
            self.other_course = dict(conn.execute(
                "SELECT * FROM courses WHERE id=?", (second["id"],)
            ).fetchone())
        finally:
            conn.close()

    def _conn(self):
        return database.get_db()

    def _row(self, table, row_id):
        conn = self._conn()
        try:
            row = conn.execute(f"SELECT * FROM {table} WHERE id=?", (row_id,)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def _count(self, table):
        conn = self._conn()
        try:
            return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        finally:
            conn.close()

    def _snapshot(self):
        conn = self._conn()
        try:
            return {
                table: [dict(row) for row in conn.execute(
                    f"SELECT * FROM {table} ORDER BY "
                    + ("revision" if table == "relay_change_log" else "id")
                )]
                for table in self.STATE_TABLES
            }
        finally:
            conn.close()

    def _insert_form(self, student_id, label, advance):
        conn = self._conn()
        try:
            data = {
                "marker": "QA marker " + label,
                "notes": "preserve unrelated synthetic form data",
                "package_name": "QA stale package",
                "amount": 1,
                "admission_amount": 1,
                "discount_amount": 2,
                "final_amount": 3,
                "advance_amount": float(advance),
            }
            form_id = conn.execute(
                """INSERT INTO admission_forms(student_id,form_no,token,data_json,created_at,updated_at)
                   VALUES(?,?,?,?,?,?)""",
                (
                    student_id, "QA-ENR-FORM-" + label, "qa-enr-token-" + label.lower(),
                    json.dumps(data), "2026-01-01T00:00:00", "2026-01-01T00:00:00",
                ),
            ).lastrowid
            conn.commit()
            return form_id
        finally:
            conn.close()

    def _insert_student(self, label, advance=0):
        conn = self._conn()
        try:
            student_id = conn.execute(
                """INSERT INTO students(admission_no,name,status,package_name,
                   admission_amount,discount_amount,final_amount,advance_amount,
                   created_at,updated_at,version) VALUES(?,?,?,?,?,?,?,?,?,?,1)""",
                (
                    "QA-ENR-" + label, "QA Synthetic " + label, "Active",
                    "QA stale package", 1, 2, 3, float(advance),
                    "2026-01-01T00:00:00", "2026-01-01T00:00:00",
                ),
            ).lastrowid
            conn.commit()
        finally:
            conn.close()
        return {"student_id": student_id,
                "form_id": self._insert_form(student_id, label, advance)}

    def _save(self, student_id, **overrides):
        payload = {
            "enrollment_id": None,
            "student_id": student_id,
            "course_id": self.course["id"],
            "start_date": "2026-02-01",
            "end_date": "",
            "status": "Active",
            "fee": "",
            "discount": "0",
            "deposit": "0",
            "idempotency_key": "qa-desktop-enrollment-" + secrets.token_hex(8),
            "issued_by": "QA Enrollment Tester",
        }
        payload.update(overrides)
        return main.save_enrollment_record(**payload)

    def _assert_summary(self, student_id, form_id, course, fee, discount, total, advance):
        student = self._row("students", student_id)
        self.assertEqual(
            (student["package_name"], student["admission_amount"],
             student["discount_amount"], student["final_amount"], student["advance_amount"]),
            (course["name"], float(fee), float(discount), float(total), float(advance)),
        )
        form = json.loads(self._row("admission_forms", form_id)["data_json"])
        self.assertEqual(
            (form["package_name"], form["amount"], form["admission_amount"],
             form["discount_amount"], form["final_amount"], form["advance_amount"]),
            (course["name"], float(fee), float(fee), float(discount),
             float(total), float(advance)),
        )

    def test_guarded_connection_refuses_production_rebinding(self):
        with mock.patch.object(database, "DB_PATH", str(PRODUCTION_DB)):
            with self.assertRaisesRegex(AssertionError, "production"):
                database.get_db()

    def test_new_zero_deposit_creates_no_payment_and_preserves_student_advance(self):
        fixture = self._insert_student("zero", advance=125)
        result = self._save(
            fixture["student_id"], fee="5000", discount="500", deposit="0",
            idempotency_key="qa-zero-deposit",
        )
        enrollment = result["enrollment"]
        self.assertIsNone(result["payment"])
        self.assertEqual(
            (enrollment["fee"], enrollment["discount"], enrollment["total_fee"],
             enrollment["deposit"], enrollment["balance"]),
            (5000, 500, 4500, 0, 4500),
        )
        self.assertEqual(enrollment["start_date"], "2026-02-01")
        self.assertEqual(enrollment["end_date"], "2026-02-08")
        self.assertEqual(self._count("payments"), 0)
        self.assertEqual(self._count("receipts"), 0)
        self._assert_summary(fixture["student_id"], fixture["form_id"], self.course,
                             5000, 500, 4500, 125)

    def test_positive_deposit_posts_one_real_payment_and_receipt_capable_id(self):
        fixture = self._insert_student("positive", advance=125)
        self.assertIs(main.record_payment_on_connection,
                      ledger.record_payment_on_connection)
        result = self._save(
            fixture["student_id"], fee="5000", discount="500", deposit="1200.50",
            idempotency_key="qa-positive-deposit",
        )
        enrollment = result["enrollment"]
        payment = result["payment"]
        self.assertIsInstance(payment, dict)
        self.assertEqual(payment["id"], payment["payment_id"])
        self.assertEqual(
            (enrollment["total_fee"], enrollment["deposit"], enrollment["balance"]),
            (4500, 1200.50, 3299.50),
        )
        self.assertEqual(self._count("payments"), 1)
        self.assertEqual(self._count("receipts"), 0)

        stored = self._row("payments", payment["id"])
        self.assertEqual(
            (stored["student_id"], stored["course_id"], stored["amount"], stored["method"],
             stored["notes"], stored["balance_before"], stored["balance_after"],
             stored["credit_after"], stored["status"], stored["issued_by"],
             stored["idempotency_key"]),
            (fixture["student_id"], self.course["id"], 1200.50, "Cash",
             "Advance payment at enrollment", 4500, 3299.50, 0, "Posted",
             "QA Enrollment Tester", "qa-positive-deposit"),
        )
        self.assertTrue(stored["receipt_no"])
        self._assert_summary(fixture["student_id"], fixture["form_id"], self.course,
                             5000, 500, 4500, 125)

        # The UI renders from the returned payment ID.  Exercise that exact path
        # with the real renderer and temporary receipt directory.
        rendered = receipts.render_receipt(
            payment["id"], base_url="https://receipts.example.test",
        )
        self.assertEqual(rendered["payment_id"], payment["id"])
        self.assertEqual(rendered["receipt_no"], stored["receipt_no"])
        for key in ("png", "pdf"):
            document = Path(rendered[key]).resolve()
            self.assertEqual(document.parent, self.receipt_dir)
            self.assertTrue(document.is_file())
        receipt = receipts.get_receipt_for_payment(payment["id"])
        self.assertEqual(receipt["payment_id"], payment["id"])
        self.assertEqual(receipt["receipt_no"], stored["receipt_no"])
        self.assertEqual(receipt["amount_minor"], 120050)
        self.assertEqual(self._count("payments"), 1)
        self.assertEqual(self._count("receipts"), 1)
        self.assertEqual(self._row("payments", payment["id"]), stored,
                         "receipt rendering rewrote the immutable payment")

    def test_edit_rejects_student_move_and_ignores_different_deposit(self):
        fixture = self._insert_student("immutable", advance=125)
        other = self._insert_student("other", advance=50)
        created = self._save(fixture["student_id"], deposit="1000")
        enrollment_id = created["enrollment"]["id"]
        before = self._snapshot()

        with self.assertRaisesRegex(ValueError, "another student"):
            self._save(
                other["student_id"], enrollment_id=enrollment_id,
                fee="6000", discount="600", deposit="0",
            )
        self.assertEqual(self._snapshot(), before)

        edited = self._save(
            fixture["student_id"], enrollment_id=enrollment_id,
            fee="6000", discount="600", deposit="9999", status="Completed",
        )
        self.assertIsNone(edited["payment"])
        self.assertEqual(
            (edited["enrollment"]["student_id"], edited["enrollment"]["deposit"],
             edited["enrollment"]["total_fee"], edited["enrollment"]["balance"],
             edited["enrollment"]["status"]),
            (fixture["student_id"], 1000, 5400, 4400, "Completed"),
        )
        self.assertEqual(self._snapshot()["payments"], before["payments"])
        self.assertEqual(self._count("payments"), 1)
        self._assert_summary(fixture["student_id"], fixture["form_id"], self.course,
                             6000, 600, 5400, 125)

    def test_fee_and_discount_recalculate_without_rewriting_historical_payment(self):
        fixture = self._insert_student("recalculate", advance=250)
        created = self._save(fixture["student_id"], deposit="1000")
        enrollment_id = created["enrollment"]["id"]
        payments_before = self._snapshot()["payments"]

        edited = self._save(
            fixture["student_id"], enrollment_id=enrollment_id,
            fee="6500.55", discount="1200.25", deposit="1",
        )
        enrollment = edited["enrollment"]
        self.assertAlmostEqual(enrollment["total_fee"], 5300.30)
        self.assertEqual(enrollment["deposit"], 1000)
        self.assertAlmostEqual(enrollment["balance"], 4300.30)
        self.assertIsNone(edited["payment"])
        self.assertEqual(self._snapshot()["payments"], payments_before)
        self.assertEqual(self._count("payments"), 1)
        self._assert_summary(fixture["student_id"], fixture["form_id"], self.course,
                             6500.55, 1200.25, 5300.30, 250)

    def test_changing_latest_enrollment_updates_student_and_latest_admission_summary(self):
        fixture = self._insert_student("latest-older", advance=300)
        older_form_id = fixture["form_id"]
        self.latest_form_id = self._insert_form(fixture["student_id"], "latest", 300)
        older_form_before = self._row("admission_forms", older_form_id)

        first = self._save(fixture["student_id"], fee="5000", discount="500")
        latest = self._save(
            fixture["student_id"], course_id=self.other_course["id"],
            fee="12000", discount="1000", deposit="2000", end_date="2026-12-31",
        )
        first_before = self._row("student_courses", first["enrollment"]["id"])
        payments_before = self._snapshot()["payments"]
        edited = self._save(
            fixture["student_id"], enrollment_id=latest["enrollment"]["id"],
            course_id=self.course["id"], fee="4321", discount="321",
            status="Completed", end_date="2026-12-31", deposit="0",
        )
        self.assertEqual(edited["enrollment"]["course_id"], self.course["id"])
        self.assertEqual(edited["enrollment"]["status"], "Completed")
        self.assertEqual(self._row("student_courses", first["enrollment"]["id"]), first_before)
        self.assertEqual(self._row("admission_forms", older_form_id), older_form_before)
        self.assertEqual(self._snapshot()["payments"], payments_before)
        self._assert_summary(fixture["student_id"], self.latest_form_id, self.course,
                             4321, 321, 4000, 300)

    def test_editing_older_enrollment_does_not_overwrite_latest_summary(self):
        fixture = self._insert_student("older", advance=700)
        older = self._save(fixture["student_id"], fee="5000", discount="500", deposit="1000")
        latest = self._save(
            fixture["student_id"], course_id=self.other_course["id"],
            fee="12000", discount="1000", deposit="2000", status="Completed",
        )
        before = self._snapshot()
        edited = self._save(
            fixture["student_id"], enrollment_id=older["enrollment"]["id"],
            course_id=self.other_course["id"], fee="111", discount="11",
            status="On Hold", deposit="9999",
        )
        self.assertEqual(
            (edited["enrollment"]["course_id"], edited["enrollment"]["fee"],
             edited["enrollment"]["discount"], edited["enrollment"]["total_fee"],
             edited["enrollment"]["deposit"], edited["enrollment"]["balance"],
             edited["enrollment"]["status"]),
            (self.other_course["id"], 111, 11, 100, 1000, 0, "On Hold"),
        )
        after = self._snapshot()
        self.assertEqual(after["students"], before["students"])
        self.assertEqual(after["admission_forms"], before["admission_forms"])
        self.assertEqual(after["payments"], before["payments"])
        self.assertEqual(
            self._row("student_courses", latest["enrollment"]["id"]),
            next(row for row in before["student_courses"]
                 if row["id"] == latest["enrollment"]["id"]),
        )
        self._assert_summary(fixture["student_id"], fixture["form_id"], self.other_course,
                             12000, 1000, 11000, 700)

    def test_invalid_course_date_status_and_missing_student_roll_back_everything(self):
        fixture = self._insert_student("invalid", advance=100)
        conn = self._conn()
        try:
            custom_course_id = conn.execute(
                """INSERT INTO courses(name,type,duration_days,fee,active,deleted)
                   VALUES('QA Invalid Custom Package','QA',7,700,1,0)"""
            ).lastrowid
            inactive_course_id = conn.execute(
                "SELECT id FROM courses WHERE name='Bike - 7 days'"
            ).fetchone()[0]
            conn.execute("UPDATE courses SET active=0 WHERE id=?", (inactive_course_id,))
            conn.commit()
        finally:
            conn.close()
        before = self._snapshot()

        invalid_calls = (
            ("missing student", {"student_id": 999999}),
            ("missing course", {"course_id": 999999}),
            ("non-Mero course", {"course_id": custom_course_id}),
            ("inactive course", {"course_id": inactive_course_id}),
            ("missing start", {"start_date": ""}),
            ("invalid start", {"start_date": "2026-02-30"}),
            ("invalid end", {"end_date": "not-a-date"}),
            ("reversed range", {"start_date": "2026-03-01", "end_date": "2026-02-01"}),
            ("invalid status", {"status": "Archived"}),
        )
        for label, overrides in invalid_calls:
            with self.subTest(label=label):
                payload = {
                    "student_id": fixture["student_id"],
                    "deposit": "700",
                    "idempotency_key": "qa-invalid-" + secrets.token_hex(8),
                }
                payload.update(overrides)
                with self.assertRaises(ValueError):
                    self._save(**payload)
                self.assertEqual(self._snapshot(), before,
                                 f"{label} left a partial enrollment/payment/summary")
        self.assertEqual(self._count("student_courses"), 0)
        self.assertEqual(self._count("payments"), 0)

    def test_payment_failure_after_real_ledger_write_rolls_back_enrollment_and_summary(self):
        fixture = self._insert_student("atomic", advance=100)
        before = self._snapshot()
        real_record_payment = main.record_payment_on_connection
        self.assertIs(real_record_payment, ledger.record_payment_on_connection)

        def write_then_fail(*args, **kwargs):
            real_record_payment(*args, **kwargs)
            raise RuntimeError("injected post-payment failure")

        with mock.patch.object(main, "record_payment_on_connection",
                               side_effect=write_then_fail):
            with self.assertRaisesRegex(RuntimeError, "injected post-payment failure"):
                self._save(fixture["student_id"], deposit="500")
        self.assertEqual(self._snapshot(), before)
        self.assertIs(main.record_payment_on_connection, real_record_payment)
        self.assertEqual(self._count("student_courses"), 0)
        self.assertEqual(self._count("payments"), 0)
        self.assertEqual(self._count("receipts"), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
