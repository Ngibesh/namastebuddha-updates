"""Regression checks for ambiguous pre-ledger create retries."""
from __future__ import annotations

import base64
import gc
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True

_IMPORT_TEMP = tempfile.TemporaryDirectory(prefix="namaste-consistency-import-")
_OLD_IMPORT_DATA_DIR = os.environ.get("NAMASTE_BUDDHA_DATA_DIR")
os.environ["NAMASTE_BUDDHA_DATA_DIR"] = _IMPORT_TEMP.name

import database  # noqa: E402
import invoices  # noqa: E402
import receipts  # noqa: E402
import server  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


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


class BackendConsistencyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="namaste-consistency-test-")
        self.old_data_dir = os.environ.get("NAMASTE_BUDDHA_DATA_DIR")
        self.old_db_path = database.DB_PATH
        self.old_base_dir = database.BASE_DIR
        self.addCleanup(self._cleanup_fixture)
        os.environ["NAMASTE_BUDDHA_DATA_DIR"] = self.temp.name
        database.BASE_DIR = self.temp.name
        database.DB_PATH = str(Path(self.temp.name) / "erp.db")
        receipts.RECEIPT_DIR = str(Path(self.temp.name) / "receipts")
        invoices.INVOICE_DIR = str(Path(self.temp.name) / "invoice")
        os.makedirs(receipts.RECEIPT_DIR, exist_ok=True)
        os.makedirs(invoices.INVOICE_DIR, exist_ok=True)
        database.init_db()
        self._seed()
        self.client = TestClient(server.app, base_url="https://erp.example")
        self.receipt_patch = mock.patch.object(server, "render_receipt", self._render_receipt)
        self.invoice_patch = mock.patch.object(server, "render_invoice", self._render_invoice)
        self.receipt_patch.start()
        self.invoice_patch.start()
        self.addCleanup(self.receipt_patch.stop)
        self.addCleanup(self.invoice_patch.stop)

    def _cleanup_fixture(self):
        self.client.close()
        database.DB_PATH = self.old_db_path
        database.BASE_DIR = self.old_base_dir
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

    def _db(self):
        return database.get_db()

    def _seed(self):
        permissions = {
            "admissions": True, "enrollments": True, "students": True,
            "payments": True, "billing": True,
        }
        conn = self._db()
        try:
            user_id = conn.execute(
                """INSERT INTO users(username,password,full_name,role,active,permissions)
                   VALUES(?,?,?,?,1,?)""",
                ("consistency-staff", "fixture-only", "Consistency Staff", "Receptionist",
                 json.dumps(permissions)),
            ).lastrowid
            self.token = "consistency-token"
            conn.execute(
                """INSERT INTO api_sessions(token_hash,user_id,created_at,expires_at)
                   VALUES(?,?,?,?)""",
                (server._hash_token(self.token), user_id, "2026-01-01T00:00:00", "2999-01-01T00:00:00"),
            )
            # Use the authoritative catalogue seeded into this temporary DB;
            # admission creation rejects synthetic/custom packages.
            self.course_spec = database.find_mero_package("Car - 7 days")
            self.assertIsNotNone(self.course_spec)
            self.course_name = self.course_spec["name"]
            course = conn.execute(
                "SELECT id,name,type,duration_days,fee,active,deleted FROM courses WHERE name=?",
                (self.course_name,),
            ).fetchone()
            self.assertIsNotNone(course)
            self.assertEqual(
                (course["type"], course["duration_days"], course["fee"],
                 course["active"], course["deleted"]),
                (self.course_spec["type"], self.course_spec["duration_days"],
                 self.course_spec["fee"], 1, 0),
            )
            self.assertEqual(self.course_spec["fee"], 5000)
            self.course_id = course["id"]
            self.student_id = conn.execute(
                """INSERT INTO students(admission_no,name,phone,status)
                   VALUES(?,?,?, 'Active')""",
                ("CONSISTENCY-SEED", "Consistency Seed", "9800000000"),
            ).lastrowid
            conn.commit()
        finally:
            conn.close()

    def _headers(self, key=None):
        headers = {"Authorization": "Bearer " + self.token}
        if key is not None:
            headers["Idempotency-Key"] = key
        return headers

    def _student_payload(self, **changes):
        payload = {
            "admission_no": "", "name": "Consistency Student", "phone": "9800000001",
            "email": "student@example.test", "address": "Kathmandu",
            "license_category": "A", "package_name": self.course_name,
            "course_id": self.course_id, "admission_amount": 5000,
            "discount_amount": 0, "advance_amount": 0, "admission_date": "2026-01-01",
        }
        payload.update(changes)
        return payload

    def _billing_payload(self, **changes):
        payload = {
            "student_id": self.student_id, "amount": 5000, "additional": 0,
            "discount": 0, "paid": 0, "course_id": self.course_id,
            "package_name": self.course_name, "method": "Cash", "notes": "fixture",
            "date": "2026-01-01",
        }
        payload.update(changes)
        return payload

    def _render_receipt(self, payment_id, base_url=None, conn=None):
        payment = conn.execute("SELECT * FROM payments WHERE id=?", (payment_id,)).fetchone()
        receipt = receipts.ensure_receipt_on_connection(conn, dict(payment), "consistency-token")
        return {
            "receipt_no": receipt["receipt_no"], "token": receipt["token"],
            "url": f"/receipts/{receipt['token']}",
        }

    def _render_invoice(self, billing_id, conn=None):
        row = conn.execute("SELECT * FROM billing WHERE id=?", (billing_id,)).fetchone()
        conn.execute(
            "UPDATE billing SET invoice_png=?,invoice_pdf=? WHERE id=?",
            ("fixture-invoice.png", None, billing_id),
        )
        return {
            "billing_id": billing_id, "invoice_no": row["invoice_no"],
            "png": "fixture-invoice.png", "pdf": None, "folder": invoices.INVOICE_DIR,
            "total": float(row["total"]), "paid": float(row["paid"]),
            "due": float(row["due"]), "credit": max(0.0, float(row["paid"]) - float(row["total"])),
            "status": row["status"], "issued_by": row["issued_by"],
            "custom_bill_no": row["custom_bill_no"],
        }

    def _drop_legacy_ledger(self):
        conn = self._db()
        try:
            conn.execute("DELETE FROM api_idempotency_ledger")
            conn.commit()
        finally:
            conn.close()

    def _count(self, table):
        conn = self._db()
        try:
            return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        finally:
            conn.close()

    def _assert_replay(self, original, replay):
        expected = original.json()
        self.assertIs(expected["idempotent_replay"], False)
        expected["idempotent_replay"] = True
        self.assertEqual(replay.status_code, 201, replay.text)
        self.assertEqual(replay.json(), expected)

    def _photo_data_url(self, seed):
        from PIL import Image
        image = Image.effect_noise((256, 256), seed).convert("RGB")
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")

    def test_failed_student_advance_never_records_paid_amounts(self):
        original = server.record_payment_on_connection

        def write_payment_then_fail(*args, **kwargs):
            original(*args, **kwargs)
            raise RuntimeError("injected advance-payment failure")

        with mock.patch.object(
            server, "record_payment_on_connection", side_effect=write_payment_then_fail,
        ):
            response = self.client.post(
                "/api/students", headers=self._headers("failed-advance-consistency"),
                json=self._student_payload(advance_amount=1000),
            )
        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        self.assertEqual(body["payment"], {"error": "injected advance-payment failure"})
        self.assertEqual(body["advance_amount"], 0)
        conn = self._db()
        try:
            student = conn.execute(
                "SELECT advance_amount FROM students WHERE id=?", (body["id"],),
            ).fetchone()
            enrollment = conn.execute(
                "SELECT deposit,balance FROM student_courses WHERE id=?", (body["enrollment_id"],),
            ).fetchone()
            form = conn.execute(
                "SELECT data_json FROM admission_forms WHERE student_id=?", (body["id"],),
            ).fetchone()
        finally:
            conn.close()
        self.assertEqual(student["advance_amount"], 0)
        self.assertEqual((enrollment["deposit"], enrollment["balance"]), (0, 5000))
        self.assertEqual(json.loads(form["data_json"])["advance_amount"], 0)
        self.assertEqual(self._count("payments"), 0)

    def test_legacy_student_retry_rejects_a_different_course_id(self):
        key = "legacy-course-id"
        payload = self._student_payload(advance_amount=1000)
        first = self.client.post("/api/students", headers=self._headers(key), json=payload)
        self.assertEqual(first.status_code, 201, first.text)
        self._drop_legacy_ledger()
        replay = self.client.post("/api/students", headers=self._headers(key), json=payload)
        self._assert_replay(first, replay)
        self._drop_legacy_ledger()
        other_course_spec = database.find_mero_package("Car - 30 days")
        self.assertIsNotNone(other_course_spec)
        conn = self._db()
        try:
            other_course = conn.execute(
                "SELECT id,name,type,duration_days,fee,active,deleted FROM courses WHERE name=?",
                (other_course_spec["name"],),
            ).fetchone()
            self.assertIsNotNone(other_course)
            self.assertEqual(
                (other_course["type"], other_course["duration_days"], other_course["fee"],
                 other_course["active"], other_course["deleted"]),
                (other_course_spec["type"], other_course_spec["duration_days"],
                 other_course_spec["fee"], 1, 0),
            )
        finally:
            conn.close()
        before = self._count("students")
        changed = self.client.post(
            "/api/students", headers=self._headers(key),
            json=self._student_payload(
                course_id=other_course["id"], package_name=other_course["name"],
                advance_amount=1000,
            ),
        )
        self.assertEqual(changed.status_code, 409, changed.text)
        self.assertEqual(self._count("students"), before)

    def test_legacy_billing_retry_accepts_an_omitted_creation_date(self):
        key = "legacy-omitted-date"
        payload = self._billing_payload(date=None, paid=1000)
        first = self.client.post("/api/billing", headers=self._headers(key), json=payload)
        self.assertEqual(first.status_code, 201, first.text)
        self._drop_legacy_ledger()
        replay = self.client.post("/api/billing", headers=self._headers(key), json=payload)
        self._assert_replay(first, replay)

    def test_legacy_billing_replay_survives_staff_display_name_change(self):
        key = "legacy-renamed-staff"
        payload = self._billing_payload(paid=1000)
        first = self.client.post("/api/billing", headers=self._headers(key), json=payload)
        self.assertEqual(first.status_code, 201, first.text)
        self.assertIsNotNone(first.json()["payment"])
        self._drop_legacy_ledger()
        conn = self._db()
        try:
            conn.execute(
                "UPDATE users SET full_name=? WHERE username=?",
                ("Renamed Consistency Staff", "consistency-staff"),
            )
            conn.commit()
        finally:
            conn.close()
        replay = self.client.post("/api/billing", headers=self._headers(key), json=payload)
        self._assert_replay(first, replay)
        self.assertIsNotNone(replay.json()["payment"])

    def test_legacy_billing_retry_requires_explicit_original_date(self):
        key = "legacy-date"
        payload = self._billing_payload()
        first = self.client.post("/api/billing", headers=self._headers(key), json=payload)
        self.assertEqual(first.status_code, 201, first.text)
        self._drop_legacy_ledger()
        replay = self.client.post("/api/billing", headers=self._headers(key), json=payload)
        self._assert_replay(first, replay)
        self._drop_legacy_ledger()
        before = self._count("billing")
        ambiguous = self.client.post(
            "/api/billing", headers=self._headers(key), json=self._billing_payload(date=None),
        )
        self.assertEqual(ambiguous.status_code, 409, ambiguous.text)
        self.assertEqual(self._count("billing"), before)

    def test_legacy_student_photo_retry_requires_identical_available_bytes(self):
        key = "legacy-photo"
        original_photo = self._photo_data_url(100)
        payload = self._student_payload(photo_base64=original_photo)
        first = self.client.post("/api/students", headers=self._headers(key), json=payload)
        self.assertEqual(first.status_code, 201, first.text)
        self._drop_legacy_ledger()
        replay = self.client.post("/api/students", headers=self._headers(key), json=payload)
        self._assert_replay(first, replay)
        self._drop_legacy_ledger()
        before = self._count("students")
        changed = self.client.post(
            "/api/students", headers=self._headers(key),
            json=self._student_payload(photo_base64=self._photo_data_url(200)),
        )
        self.assertEqual(changed.status_code, 409, changed.text)
        self.assertEqual(self._count("students"), before)
        conn = self._db()
        try:
            photo_path = conn.execute(
                "SELECT photo_path FROM students WHERE id=?", (first.json()["id"],),
            ).fetchone()[0]
        finally:
            conn.close()
        Path(photo_path).unlink()
        missing = self.client.post("/api/students", headers=self._headers(key), json=payload)
        self.assertEqual(missing.status_code, 409, missing.text)
        self.assertEqual(self._count("students"), before)


if __name__ == "__main__":
    unittest.main()
