"""Isolated integration tests for durable API create idempotency.

Run with the project's bundled Python. Every test uses a temporary data folder,
synthetic users/sessions, and no production ERP rows.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import gc
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True

# Keep import-time document directories away from the production data folder.
_IMPORT_TEMP = tempfile.TemporaryDirectory(prefix="namaste-idempotency-import-")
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


class ServerIdempotencyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="namaste-idempotency-test-")
        self.old_data_dir = os.environ.get("NAMASTE_BUDDHA_DATA_DIR")
        self.old_db_path = database.DB_PATH
        self.old_base_dir = database.BASE_DIR
        self.old_ledger_limit = database.IDEMPOTENCY_LEDGER_LIMIT
        self.client = None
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

        # Exercise real payment/receipt SQL on the handler's transaction while
        # avoiding expensive image/PDF work unrelated to idempotency.
        self.receipt_patch = mock.patch.object(server, "render_receipt", self._render_receipt)
        self.invoice_patch = mock.patch.object(server, "render_invoice", self._render_invoice)
        self.receipt_patch.start()
        self.invoice_patch.start()
        self.addCleanup(self.receipt_patch.stop)
        self.addCleanup(self.invoice_patch.stop)

    def _cleanup_fixture(self):
        if self.client is not None:
            self.client.close()
            self.client = None
        database.DB_PATH = self.old_db_path
        database.BASE_DIR = self.old_base_dir
        database.IDEMPOTENCY_LEDGER_LIMIT = self.old_ledger_limit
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

    def _scalar(self, sql, parameters=()):
        conn = self._db()
        try:
            return conn.execute(sql, parameters).fetchone()[0]
        finally:
            conn.close()

    def _count(self, table):
        return self._scalar(f"SELECT COUNT(*) FROM {table}")

    def _table_fingerprints(self, exclude=()):
        """Hash fixture rows without exposing their contents in test output."""
        excluded = set(exclude) | {"api_idempotency_ledger"}
        conn = self._db()
        try:
            tables = [row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name",
            ) if row[0] not in excluded]
            fingerprints = {}
            for table in tables:
                quoted = '"' + table.replace('"', '""') + '"'
                rows = conn.execute(f"SELECT * FROM {quoted} ORDER BY rowid").fetchall()
                digest = hashlib.sha256()
                for row in rows:
                    digest.update(json.dumps(
                        list(row), ensure_ascii=False, allow_nan=False, default=str,
                    ).encode("utf-8"))
                    digest.update(b"\n")
                fingerprints[table] = (len(rows), digest.hexdigest())
            return fingerprints
        finally:
            conn.close()

    def _seed(self):
        permissions = {
            "admissions": True, "enrollments": True, "students": True,
            "payments": True, "billing": True,
        }
        conn = self._db()
        try:
            for username, full_name, granted in (
                ("idem-staff", "Idempotency Staff", permissions),
                ("idem-other", "Idempotency Other", permissions),
                ("idem-denied", "Idempotency Denied", {}),
            ):
                cursor = conn.execute(
                    """INSERT INTO users(username,password,full_name,role,active,permissions)
                       VALUES(?,?,?,?,1,?)""",
                    (username, "fixture-only", full_name, "Receptionist", json.dumps(granted)),
                )
                token = username + "-token"
                conn.execute(
                    """INSERT INTO api_sessions(token_hash,user_id,created_at,expires_at)
                       VALUES(?,?,?,?)""",
                    (server._hash_token(token), cursor.lastrowid,
                     "2026-01-01T00:00:00", "2999-01-01T00:00:00"),
                )
                if username == "idem-staff":
                    self.staff_id = cursor.lastrowid
                    self.staff_token = token
                elif username == "idem-other":
                    self.other_token = token
                else:
                    self.denied_token = token
            # Use the real catalogue seeded into the temporary database rather
            # than a custom package that current admission APIs must reject.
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
                ("IDEM-SEED", "Idempotency Seed", "9800000000"),
            ).lastrowid
            conn.commit()
        finally:
            conn.close()

    def _headers(self, token=None, key=None):
        headers = {"Authorization": "Bearer " + (token or self.staff_token)}
        if key is not None:
            headers["Idempotency-Key"] = key
        return headers

    def _student_payload(self, **changes):
        payload = {
            "admission_no": "", "name": "Idempotency Student",
            "phone": "9800000001", "email": "student@example.test",
            "address": "Kathmandu", "license_category": "A",
            "package_name": self.course_name, "course_id": self.course_id,
            "admission_amount": 5000, "discount_amount": 0,
            "advance_amount": 1000, "admission_date": "2026-11-17",
        }
        payload.update(changes)
        return payload

    def _enrollment_payload(self, student_id=None, **changes):
        payload = {
            "student_id": student_id or self.student_id, "course_id": self.course_id,
            "start_date": "2026-11-17", "end_date": "2026-11-24",
            "fee": 5000, "discount": 0, "deposit": 500, "status": "Active",
        }
        payload.update(changes)
        return payload

    def _billing_payload(self, student_id=None, **changes):
        payload = {
            "student_id": student_id or self.student_id, "amount": 5000,
            "additional": 0, "discount": 0, "paid": 1000,
            "course_id": self.course_id, "package_name": self.course_name,
            "method": "Cash", "notes": "fixture", "date": "2026-11-17",
        }
        payload.update(changes)
        return payload

    def _render_receipt(self, payment_id, base_url=None, conn=None):
        if conn is None or not conn.in_transaction:
            raise AssertionError("receipt render did not use the create transaction")
        payment = conn.execute("SELECT * FROM payments WHERE id=?", (payment_id,)).fetchone()
        receipt = receipts.ensure_receipt_on_connection(
            conn, dict(payment), secrets.token_urlsafe(24),
        )
        return {
            "receipt_no": receipt["receipt_no"], "token": receipt["token"],
            "url": f"/receipts/{receipt['token']}",
        }

    def _render_invoice(self, billing_id, conn=None):
        if conn is None or not conn.in_transaction:
            raise AssertionError("invoice render did not use the create transaction")
        row = conn.execute("SELECT * FROM billing WHERE id=?", (billing_id,)).fetchone()
        conn.execute(
            "UPDATE billing SET invoice_png=?,invoice_pdf=? WHERE id=?",
            ("fixture-invoice.png", None, billing_id),
        )
        total = float(row["total"])
        paid = float(row["paid"])
        due = float(row["due"])
        return {
            "billing_id": billing_id, "invoice_no": row["invoice_no"],
            "png": "fixture-invoice.png", "pdf": None, "folder": invoices.INVOICE_DIR,
            "total": total, "paid": paid, "due": due,
            "credit": max(0.0, paid - total), "status": row["status"],
            "issued_by": row["issued_by"], "custom_bill_no": row["custom_bill_no"],
        }

    def _assert_replay(self, original, replay):
        expected = original.json()
        self.assertIs(expected["idempotent_replay"], False)
        expected["idempotent_replay"] = True
        self.assertEqual(replay.status_code, 201, replay.text)
        self.assertEqual(replay.json(), expected)

    def test_exact_replays_and_canonical_payloads_for_all_create_routes(self):
        key = "student-replay"
        payload = self._student_payload()
        first = self.client.post("/api/students", headers=self._headers(key=key), json=payload)
        self.assertEqual(first.status_code, 201, first.text)
        reordered = dict(reversed(list(payload.items())))
        reordered["admission_amount"] = 5000.0
        replay_headers = self._headers(key=key)
        replay_headers["Content-Type"] = "application/json"
        replay = self.client.post(
            "/api/students", headers=replay_headers, content=json.dumps(reordered),
        )
        self._assert_replay(first, replay)
        student_id = first.json()["id"]
        self.assertEqual(self._count("students"), 2)
        self.assertEqual(self._count("student_courses"), 1)
        self.assertEqual(self._count("admission_forms"), 1)

        key = "enrollment-replay"
        payload = self._enrollment_payload(student_id, idempotency_key="body-key-one")
        first = self.client.post("/api/enrollments", headers=self._headers(key=key), json=payload)
        self.assertEqual(first.status_code, 201, first.text)
        payload["idempotency_key"] = "body-key-two"  # transport metadata is not hashed
        replay = self.client.post("/api/enrollments", headers=self._headers(key=key), json=payload)
        self._assert_replay(first, replay)
        self.assertEqual(self._count("student_courses"), 2)

        key = "billing-replay"
        payload = self._billing_payload(student_id)
        first = self.client.post("/api/billing", headers=self._headers(key=key), json=payload)
        self.assertEqual(first.status_code, 201, first.text)
        replay = self.client.post("/api/billing", headers=self._headers(key=key), json=payload)
        self._assert_replay(first, replay)
        self.assertEqual(self._count("billing"), 1)
        self.assertEqual(self._count("payments"), 3)
        self.assertEqual(self._count("receipts"), 3)
        self.assertEqual(self._count("api_idempotency_ledger"), 3)

    def test_same_key_different_payload_conflicts_before_validation_or_files(self):
        tables = (
            "students", "student_courses", "admission_forms", "billing", "payments",
            "receipts", "audit_log", "sync_outbox", "api_idempotency_ledger",
        )
        cases = []
        with mock.patch.object(server, "_save_student_photo", wraps=server._save_student_photo) as photo:
            key = "conflict-student"
            first = self.client.post(
                "/api/students", headers=self._headers(key=key), json=self._student_payload(),
            )
            self.assertEqual(first.status_code, 201, first.text)
            cases.append((
                "/api/students", key,
                self._student_payload(name="Different", phone="bad", photo_base64="not-base64"),
            ))
            before = {table: self._count(table) for table in tables}
            conflict = self.client.post(
                cases[-1][0], headers=self._headers(key=key), json=cases[-1][2],
            )
            self.assertEqual(conflict.status_code, 409, conflict.text)
            self.assertEqual(conflict.json()["detail"], server._IDEMPOTENCY_CONFLICT_DETAIL)
            self.assertEqual(photo.call_count, 1)
            self.assertEqual({table: self._count(table) for table in tables}, before)

        key = "conflict-enrollment"
        first = self.client.post(
            "/api/enrollments", headers=self._headers(key=key),
            json=self._enrollment_payload(),
        )
        self.assertEqual(first.status_code, 201, first.text)
        cases.append((
            "/api/enrollments", key, self._enrollment_payload(student_id=999999, deposit=1),
        ))
        key = "conflict-billing"
        first = self.client.post(
            "/api/billing", headers=self._headers(key=key), json=self._billing_payload(),
        )
        self.assertEqual(first.status_code, 201, first.text)
        cases.append((
            "/api/billing", key, self._billing_payload(student_id=999999, amount=1),
        ))
        for path, key, payload in cases[1:]:
            with self.subTest(path=path):
                before = {table: self._count(table) for table in tables}
                conflict = self.client.post(path, headers=self._headers(key=key), json=payload)
                self.assertEqual(conflict.status_code, 409, conflict.text)
                self.assertEqual(conflict.json()["detail"], server._IDEMPOTENCY_CONFLICT_DETAIL)
                self.assertEqual({table: self._count(table) for table in tables}, before)

    def test_user_and_route_scope_isolate_keys_and_internal_payment_keys(self):
        key = "shared-key"
        payload = self._student_payload()
        first = self.client.post("/api/students", headers=self._headers(key=key), json=payload)
        second = self.client.post(
            "/api/students", headers=self._headers(token=self.other_token, key=key), json=payload,
        )
        self.assertEqual(first.status_code, 201, first.text)
        self.assertEqual(second.status_code, 201, second.text)
        self.assertNotEqual(first.json()["id"], second.json()["id"])
        self.assertNotEqual(
            first.json()["payment"]["id"], second.json()["payment"]["id"],
        )
        invoice = self.client.post(
            "/api/billing", headers=self._headers(key=key),
            json=self._billing_payload(first.json()["id"]),
        )
        self.assertEqual(invoice.status_code, 201, invoice.text)
        self.assertEqual(self._count("students"), 3)
        self.assertEqual(self._count("billing"), 1)
        self.assertEqual(self._count("api_idempotency_ledger"), 3)

    def test_permission_revocation_precedes_replay_disclosure(self):
        key = "permission-first"
        first = self.client.post(
            "/api/students", headers=self._headers(key=key), json=self._student_payload(),
        )
        self.assertEqual(first.status_code, 201, first.text)
        conn = self._db()
        try:
            conn.execute("UPDATE users SET permissions='{}' WHERE id=?", (self.staff_id,))
            conn.commit()
        finally:
            conn.close()
        replay = self.client.post(
            "/api/students", headers=self._headers(key=key), json=self._student_payload(),
        )
        self.assertEqual(replay.status_code, 403, replay.text)
        self.assertNotIn("idempotent_replay", replay.json())
        self.assertNotIn("admission_no", replay.json())
        self.assertEqual(self._count("students"), 2)

    def _concurrent_posts(self, path, key, payload, count=4):
        barrier = threading.Barrier(count)

        def worker(_):
            client = TestClient(server.app, base_url="https://erp.example")
            try:
                barrier.wait(timeout=10)
                response = client.post(path, headers=self._headers(key=key), json=payload)
                return response.status_code, response.json()
            finally:
                client.close()

        with ThreadPoolExecutor(max_workers=count) as pool:
            return list(pool.map(worker, range(count)))

    def test_concurrent_identical_requests_serialize_for_all_routes(self):
        key = "concurrent-student"
        results = self._concurrent_posts("/api/students", key, self._student_payload())
        self.assertEqual([status for status, _ in results], [201] * 4)
        bodies = [body for _, body in results]
        self.assertEqual(sum(body["idempotent_replay"] for body in bodies), 3)
        self.assertEqual(len({body["id"] for body in bodies}), 1)
        student_id = bodies[0]["id"]
        self.assertEqual(self._count("students"), 2)

        key = "concurrent-enrollment"
        results = self._concurrent_posts(
            "/api/enrollments", key, self._enrollment_payload(student_id),
        )
        self.assertEqual([status for status, _ in results], [201] * 4)
        bodies = [body for _, body in results]
        self.assertEqual(sum(body["idempotent_replay"] for body in bodies), 3)
        self.assertEqual(len({body["id"] for body in bodies}), 1)
        self.assertEqual(self._count("student_courses"), 2)

        key = "concurrent-billing"
        results = self._concurrent_posts(
            "/api/billing", key, self._billing_payload(student_id),
        )
        self.assertEqual([status for status, _ in results], [201] * 4)
        bodies = [body for _, body in results]
        self.assertEqual(sum(body["idempotent_replay"] for body in bodies), 3)
        self.assertEqual(len({body["billing_id"] for body in bodies}), 1)
        self.assertEqual(self._count("billing"), 1)
        self.assertEqual(self._count("payments"), 3)
        self.assertEqual(self._count("receipts"), 3)

    def test_concurrent_conflicting_requests_have_one_winner(self):
        key = "concurrent-conflict"
        barrier = threading.Barrier(2)

        def worker(name):
            client = TestClient(server.app, base_url="https://erp.example")
            try:
                barrier.wait(timeout=10)
                response = client.post(
                    "/api/students", headers=self._headers(key=key),
                    json=self._student_payload(name=name),
                )
                return response.status_code, response.json()
            finally:
                client.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(worker, ("Winner A", "Winner B")))
        self.assertEqual(sorted(status for status, _ in results), [201, 409])
        self.assertEqual(self._count("students"), 2)
        self.assertEqual(self._count("api_idempotency_ledger"), 1)
        conflict = next(body for status, body in results if status == 409)
        self.assertEqual(conflict["detail"], server._IDEMPOTENCY_CONFLICT_DETAIL)

    def test_replay_survives_a_new_python_process(self):
        key = "restart-replay"
        payload = self._student_payload()
        first = self.client.post("/api/students", headers=self._headers(key=key), json=payload)
        self.assertEqual(first.status_code, 201, first.text)
        script = r"""
import json, sys
from fastapi.testclient import TestClient
import server
request = json.load(sys.stdin)
response = TestClient(server.app, base_url="https://erp.example").post(
    "/api/students",
    headers={"Authorization": "Bearer " + request["token"],
             "Idempotency-Key": request["key"]},
    json=request["payload"],
)
print(json.dumps({"status": response.status_code, "body": response.json()}))
"""
        env = os.environ.copy()
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["NAMASTE_BUDDHA_DATA_DIR"] = self.temp.name
        completed = subprocess.run(
            [sys.executable, "-c", script],
            input=json.dumps({"token": self.staff_token, "key": key, "payload": payload}),
            text=True, capture_output=True, cwd=str(ROOT), env=env, timeout=30,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        result = json.loads(completed.stdout.strip().splitlines()[-1])
        self.assertEqual(result["status"], 201)
        expected = first.json()
        expected["idempotent_replay"] = True
        self.assertEqual(result["body"], expected)
        self.assertEqual(self._count("students"), 2)
        self.assertEqual(self._count("payments"), 1)

    def test_ledger_failure_rolls_back_resource_payment_receipt_and_audit(self):
        tables = (
            "students", "student_courses", "admission_forms", "payments", "receipts",
            "audit_log", "sync_outbox", "api_idempotency_ledger",
        )
        before = {table: self._count(table) for table in tables}
        with mock.patch.object(
            database, "save_idempotency_response", side_effect=RuntimeError("ledger unavailable"),
        ):
            # server imported the symbol directly, so patch its binding as well.
            with mock.patch.object(
                server, "save_idempotency_response", side_effect=RuntimeError("ledger unavailable"),
            ):
                response = self.client.post(
                    "/api/students", headers=self._headers(key="ledger-failure"),
                    json=self._student_payload(),
                )
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual({table: self._count(table) for table in tables}, before)

    def test_pre_ledger_resource_retries_backfill_without_duplicates(self):
        cases = []
        key = "legacy-student"
        payload = self._student_payload()
        first = self.client.post("/api/students", headers=self._headers(key=key), json=payload)
        self.assertEqual(first.status_code, 201, first.text)
        cases.append((
            "/api/students", key, payload, first, "students",
            self._student_payload(name="Changed legacy student"),
        ))

        key = "legacy-enrollment"
        payload = self._enrollment_payload(idempotency_key="legacy-body-key")
        first = self.client.post("/api/enrollments", headers=self._headers(), json=payload)
        self.assertEqual(first.status_code, 201, first.text)
        cases.append((
            "/api/enrollments", key, payload, first, "student_courses",
            self._enrollment_payload(deposit=1, idempotency_key="legacy-body-key"),
        ))

        key = "legacy-billing"
        payload = self._billing_payload()
        first = self.client.post("/api/billing", headers=self._headers(key=key), json=payload)
        self.assertEqual(first.status_code, 201, first.text)
        cases.append((
            "/api/billing", key, payload, first, "billing",
            self._billing_payload(amount=1),
        ))

        # Simulate resources committed by the pre-ledger deployment.
        conn = self._db()
        try:
            conn.execute("DELETE FROM api_idempotency_ledger")
            conn.commit()
        finally:
            conn.close()
        before = {table: self._count(table) for table in (
            "students", "student_courses", "billing", "payments", "receipts",
        )}
        for path, key, payload, first, table, changed in cases:
            with self.subTest(path=path):
                headers = self._headers() if path == "/api/enrollments" else self._headers(key=key)
                replay = self.client.post(path, headers=headers, json=payload)
                self._assert_replay(first, replay)
                self.assertEqual(self._count(table), before[table])
                conflict = self.client.post(path, headers=headers, json=changed)
                self.assertEqual(conflict.status_code, 409, conflict.text)
                self.assertEqual(self._count(table), before[table])
        self.assertEqual(self._count("api_idempotency_ledger"), 3)
        self.assertEqual(self._count("payments"), before["payments"])
        self.assertEqual(self._count("receipts"), before["receipts"])

    def test_pre_ledger_key_does_not_replay_another_users_resource(self):
        key = "legacy-shared-key"
        payload = self._student_payload()
        first = self.client.post("/api/students", headers=self._headers(key=key), json=payload)
        self.assertEqual(first.status_code, 201, first.text)
        conn = self._db()
        try:
            conn.execute("DELETE FROM api_idempotency_ledger")
            conn.commit()
        finally:
            conn.close()

        other = self.client.post(
            "/api/students", headers=self._headers(token=self.other_token, key=key), json=payload,
        )
        self.assertEqual(other.status_code, 201, other.text)
        self.assertIs(other.json()["idempotent_replay"], False)
        self.assertNotEqual(other.json()["id"], first.json()["id"])
        replay = self.client.post("/api/students", headers=self._headers(key=key), json=payload)
        self._assert_replay(first, replay)
        self.assertEqual(self._count("students"), 3)
        self.assertEqual(self._count("api_idempotency_ledger"), 2)

    def test_concurrent_pre_ledger_retries_backfill_exactly_once(self):
        key = "legacy-concurrent"
        payload = self._student_payload()
        first = self.client.post("/api/students", headers=self._headers(key=key), json=payload)
        self.assertEqual(first.status_code, 201, first.text)
        conn = self._db()
        try:
            conn.execute("DELETE FROM api_idempotency_ledger")
            conn.commit()
        finally:
            conn.close()
        results = self._concurrent_posts("/api/students", key, payload)
        self.assertEqual([status for status, _ in results], [201] * 4)
        bodies = [body for _, body in results]
        self.assertEqual(sum(body["idempotent_replay"] for body in bodies), 4)
        self.assertEqual({body["id"] for body in bodies}, {first.json()["id"]})
        self.assertEqual(self._count("students"), 2)
        self.assertEqual(self._count("payments"), 1)
        self.assertEqual(self._count("receipts"), 1)
        self.assertEqual(self._count("api_idempotency_ledger"), 1)

    def test_ambiguous_legacy_owned_key_fails_closed(self):
        conn = self._db()
        try:
            for index in range(2):
                admission_no = f"IDEM-AMBIGUOUS-{index}"
                conn.execute(
                    "INSERT INTO students(admission_no,name,status,idempotency_key) "
                    "VALUES(?,?, 'Active', 'legacy-ambiguous')",
                    (admission_no, admission_no),
                )
                conn.execute(
                    "INSERT INTO audit_log(user,action,timestamp,details) VALUES(?,?,?,?)",
                    ("idem-staff", "Created student via API", "2026-01-01T00:00:00", admission_no),
                )
            conn.commit()
        finally:
            conn.close()
        before = self._count("students")
        response = self.client.post(
            "/api/students", headers=self._headers(key="legacy-ambiguous"),
            json=self._student_payload(),
        )
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self._count("students"), before)
        self.assertEqual(self._count("api_idempotency_ledger"), 0)

    def test_unprovable_pre_ledger_key_fails_closed(self):
        key = "legacy-unprovable"
        payload = self._student_payload()
        first = self.client.post("/api/students", headers=self._headers(key=key), json=payload)
        self.assertEqual(first.status_code, 201, first.text)
        conn = self._db()
        try:
            conn.execute("DELETE FROM api_idempotency_ledger")
            conn.execute(
                "DELETE FROM audit_log WHERE user=? AND action=? AND details=?",
                ("idem-staff", "Created student via API", first.json()["admission_no"]),
            )
            conn.commit()
        finally:
            conn.close()
        before = self._count("students")
        replay = self.client.post("/api/students", headers=self._headers(key=key), json=payload)
        self.assertEqual(replay.status_code, 409, replay.text)
        self.assertEqual(replay.json()["detail"], server._IDEMPOTENCY_CONFLICT_DETAIL)
        self.assertEqual(self._count("students"), before)
        self.assertEqual(self._count("api_idempotency_ledger"), 0)

    def test_advance_payment_failure_rolls_back_only_the_payment_step(self):
        original = server.record_payment_on_connection

        def write_payment_then_fail(*args, **kwargs):
            original(*args, **kwargs)
            raise RuntimeError("injected advance-payment failure")

        cases = (
            ("/api/students", "failed-student-advance", self._student_payload(), "students"),
            ("/api/enrollments", "failed-enrollment-advance", self._enrollment_payload(), "student_courses"),
            ("/api/billing", "failed-billing-advance", self._billing_payload(), "billing"),
        )
        for path, key, payload, table in cases:
            with self.subTest(path=path):
                before = {name: self._count(name) for name in (
                    "payments", "receipts", "audit_log", "api_idempotency_ledger", table,
                )}
                payment_outbox = self._scalar(
                    "SELECT COUNT(*) FROM sync_outbox WHERE entity='payment'",
                )
                with mock.patch.object(
                    server, "record_payment_on_connection", side_effect=write_payment_then_fail,
                ):
                    first = self.client.post(path, headers=self._headers(key=key), json=payload)
                self.assertEqual(first.status_code, 201, first.text)
                self.assertEqual(first.json()["payment"], {"error": "injected advance-payment failure"})
                self.assertEqual(self._count(table), before[table] + 1)
                self.assertEqual(self._count("payments"), before["payments"])
                self.assertEqual(self._count("receipts"), before["receipts"])
                self.assertEqual(self._scalar(
                    "SELECT COUNT(*) FROM sync_outbox WHERE entity='payment'",
                ), payment_outbox)
                self.assertEqual(self._count("audit_log"), before["audit_log"] + 1)
                self.assertEqual(self._count("api_idempotency_ledger"), before["api_idempotency_ledger"] + 1)
                replay = self.client.post(path, headers=self._headers(key=key), json=payload)
                self._assert_replay(first, replay)
                self.assertEqual(self._count(table), before[table] + 1)
                self.assertEqual(self._count("payments"), before["payments"])

        conn = self._db()
        try:
            bill = conn.execute("SELECT paid,due,advance_amount FROM billing").fetchone()
            enrollment = conn.execute(
                "SELECT deposit,balance FROM student_courses WHERE student_id=?", (self.student_id,),
            ).fetchone()
        finally:
            conn.close()
        self.assertEqual((bill["paid"], bill["due"], bill["advance_amount"]), (0, 5000, 0))
        self.assertEqual((enrollment["deposit"], enrollment["balance"]), (0, 5000))

    def test_failed_advance_responses_report_committed_balances(self):
        original = server.record_payment_on_connection

        def write_payment_then_fail(*args, **kwargs):
            original(*args, **kwargs)
            raise RuntimeError("injected advance-payment failure")

        cases = (
            (
                "/api/enrollments", "failed-enrollment-response", self._enrollment_payload(),
                "SELECT deposit,balance FROM student_courses WHERE id=?",
                ("deposit", "balance"),
            ),
            (
                "/api/billing", "failed-billing-response", self._billing_payload(),
                "SELECT paid,due FROM billing WHERE id=?",
                ("paid", "due"),
            ),
        )
        for path, key, payload, sql, fields in cases:
            with self.subTest(path=path):
                with mock.patch.object(
                    server, "record_payment_on_connection", side_effect=write_payment_then_fail,
                ):
                    response = self.client.post(path, headers=self._headers(key=key), json=payload)
                self.assertEqual(response.status_code, 201, response.text)
                body = response.json()
                self.assertEqual(body["payment"], {"error": "injected advance-payment failure"})
                resource_id = body["id"] if path == "/api/enrollments" else body["billing_id"]
                conn = self._db()
                try:
                    stored = conn.execute(sql, (resource_id,)).fetchone()
                finally:
                    conn.close()
                self.assertEqual(tuple(body[field] for field in fields), tuple(stored[field] for field in fields))
                if path == "/api/billing":
                    self.assertEqual(body["credit"], max(0.0, stored["paid"] - body["total"]))
                    self.assertEqual(body["invoice"]["paid"], stored["paid"])
                    self.assertEqual(body["invoice"]["due"], stored["due"])

    def test_student_create_caps_advance_to_server_derived_final_amount(self):
        response = self.client.post(
            "/api/students", headers=self._headers(key="capped-student-advance"),
            json=self._student_payload(
                admission_amount=5000, discount_amount=1000,
                final_amount=0.01, advance_amount=999999,
            ),
        )
        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        self.assertEqual((body["final_amount"], body["advance_amount"]), (4000, 4000))
        conn = self._db()
        try:
            student = conn.execute(
                "SELECT final_amount,advance_amount FROM students WHERE id=?", (body["id"],),
            ).fetchone()
            enrollment = conn.execute(
                "SELECT total_fee,deposit,balance FROM student_courses WHERE id=?",
                (body["enrollment_id"],),
            ).fetchone()
        finally:
            conn.close()
        self.assertEqual((student["final_amount"], student["advance_amount"]), (4000, 4000))
        self.assertEqual((enrollment["total_fee"], enrollment["deposit"], enrollment["balance"]), (4000, 4000, 0))
        self.assertEqual(body["payment"]["amount"], 4000)

    def test_student_update_rejects_advance_edits_and_never_clamps_recorded_money(self):
        conn = self._db()
        try:
            conn.execute(
                "UPDATE students SET admission_amount=1000,discount_amount=0,final_amount=1000,"
                "advance_amount=1000 WHERE id=?", (self.student_id,),
            )
            conn.commit()
        finally:
            conn.close()
        increased = self.client.patch(
            f"/api/students/{self.student_id}", headers=self._headers(),
            json={"admission_amount": 5000, "discount_amount": 1000},
        )
        self.assertEqual(increased.status_code, 200, increased.text)
        row = self._scalar(
            "SELECT final_amount FROM students WHERE id=?", (self.student_id,),
        )
        advance = self._scalar(
            "SELECT advance_amount FROM students WHERE id=?", (self.student_id,),
        )
        self.assertEqual((row, advance), (4000, 1000))

        rejected = self.client.patch(
            f"/api/students/{self.student_id}", headers=self._headers(),
            json={"admission_amount": 6000, "discount_amount": 0, "advance_amount": 3000},
        )
        self.assertEqual(rejected.status_code, 409, rejected.text)
        self.assertEqual(
            (self._scalar("SELECT final_amount FROM students WHERE id=?", (self.student_id,)),
             self._scalar("SELECT advance_amount FROM students WHERE id=?", (self.student_id,))),
            (4000, 1000),
        )

        decreased = self.client.patch(
            f"/api/students/{self.student_id}", headers=self._headers(),
            json={"admission_amount": 2000, "discount_amount": 500},
        )
        self.assertEqual(decreased.status_code, 200, decreased.text)
        conn = self._db()
        try:
            row = conn.execute(
                "SELECT final_amount,advance_amount FROM students WHERE id=?", (self.student_id,),
            ).fetchone()
        finally:
            conn.close()
        self.assertEqual((row["final_amount"], row["advance_amount"]), (1500, 1000))

    def test_renderers_use_caller_connection_for_settings_and_paths(self):
        conn = self._db()
        try:
            payment_id = conn.execute(
                "INSERT INTO payments(student_id,amount,date,method,receipt_no,status,issued_by) "
                "VALUES(?,100,'2026-11-17','Cash','QA-IDEM-CONN-RECEIPT','Posted','')",
                (self.student_id,),
            ).lastrowid
            billing_id = conn.execute(
                "INSERT INTO billing(invoice_no,student_id,amount,total,paid,due,status,issued_by) "
                "VALUES('QA-IDEM-CONN-INVOICE',?,5000,5000,0,5000,'Issued','')",
                (self.student_id,),
            ).lastrowid
            conn.commit()
        finally:
            conn.close()

        conn = self._db()
        self.addCleanup(conn.close)
        qr_payloads = []
        original_qr_payload = receipts._qr_payload

        def capture_qr_payload(payment, url, due, paid_now, conn=None):
            payload = original_qr_payload(payment, url, due, paid_now, conn=conn)
            qr_payloads.append(payload[0])
            return payload

        with mock.patch.object(receipts, "_public_url_override", return_value=""), \
                mock.patch.object(receipts, "get_lan_ip", return_value="127.0.0.1"), \
                mock.patch.object(receipts, "public_qr_url", return_value="http://127.0.0.1:8787/qr"), \
                mock.patch.object(receipts, "_qr_payload", side_effect=capture_qr_payload), \
                mock.patch.object(receipts, "_logo_path", return_value=None), \
                mock.patch.object(invoices, "_logo_path", return_value=None), \
                mock.patch.object(database, "get_db", wraps=database.get_db) as secondary_db:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    "UPDATE settings SET value='https://transaction.example' WHERE key='receipt_base_url'",
                )
                conn.execute(
                    "UPDATE settings SET value='Transaction Company' WHERE key='company_name'",
                )
                receipt = receipts.render_receipt(
                    payment_id, base_url=None, conn=conn,
                )
                invoice = invoices.render_invoice(billing_id, conn=conn)
                self.assertEqual(secondary_db.call_count, 0)
                self.assertEqual(receipt["url"], f"https://transaction.example/receipts/{receipt['token']}")
                self.assertEqual(receipt["issued_by"], "Transaction Company")
                self.assertEqual(invoice["issued_by"], "Transaction Company")
                self.assertEqual(len(qr_payloads), 1)
                self.assertIn("Issued by: Transaction Company", qr_payloads[0])
                self.assertTrue(conn.in_transaction)
            finally:
                conn.rollback()

    def test_receipt_render_uses_caller_transaction_for_row_and_paths(self):
        conn = self._db()
        try:
            conn.execute(
                "INSERT INTO payments(student_id,amount,date,method,receipt_no,status,issued_by) "
                "VALUES(?,100,'2026-11-17','Cash','QA-IDEM-RECEIPT','Posted','QA Creator')",
                (self.student_id,),
            )
            payment_id = conn.execute(
                "SELECT id FROM payments WHERE receipt_no='QA-IDEM-RECEIPT'",
            ).fetchone()[0]
            conn.commit()
        finally:
            conn.close()

        conn = self._db()
        self.addCleanup(conn.close)
        with mock.patch.object(receipts, "public_qr_url", return_value="https://receipts.example.test/qr"), \
                mock.patch.object(receipts, "_logo_path", return_value=None):
            conn.execute("BEGIN IMMEDIATE")
            rolled_back = receipts.render_receipt(
                payment_id, base_url="https://receipts.example.test", conn=conn,
            )
            self.assertTrue(conn.in_transaction)
            self.assertFalse(Path(rolled_back["png"]).exists())
            self.assertFalse(Path(rolled_back["pdf"]).exists())
            self.assertTrue(any(
                name.startswith(".") and name.endswith(".tmp")
                for name in os.listdir(receipts.RECEIPT_DIR)
            ))
            observer = self._db()
            try:
                self.assertIsNone(observer.execute(
                    "SELECT 1 FROM receipts WHERE payment_id=?", (payment_id,),
                ).fetchone())
            finally:
                observer.close()
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO settings(key,value) VALUES('company_name','forced duplicate')",
                )
            conn.rollback()
            self.assertEqual(self._scalar(
                "SELECT COUNT(*) FROM receipts WHERE payment_id=?", (payment_id,),
            ), 0)
            self.assertEqual(os.listdir(receipts.RECEIPT_DIR), [])

            conn.execute("BEGIN IMMEDIATE")
            rendered = receipts.render_receipt(
                payment_id, base_url="https://receipts.example.test", conn=conn,
            )
            self.assertFalse(Path(rendered["png"]).exists())
            self.assertFalse(Path(rendered["pdf"]).exists())
            conn.commit()
            self.assertEqual(
                set(os.listdir(receipts.RECEIPT_DIR)),
                {Path(rendered["png"]).name, Path(rendered["pdf"]).name},
            )
            self.assertTrue(Path(rendered["png"]).is_file())
            self.assertTrue(Path(rendered["pdf"]).is_file())
            observer = self._db()
            try:
                saved = observer.execute(
                    "SELECT file_path,pdf_path FROM receipts WHERE payment_id=?", (payment_id,),
                ).fetchone()
            finally:
                observer.close()
            self.assertEqual(saved["file_path"], rendered["png"])
            self.assertEqual(saved["pdf_path"], rendered["pdf"])
        conn.close()

    def test_invoice_render_uses_caller_transaction_for_paths(self):
        conn = self._db()
        try:
            conn.execute(
                "INSERT INTO billing(invoice_no,student_id,amount,total,paid,due,status,issued_by) "
                "VALUES('QA-IDEM-INVOICE',?,5000,5000,0,5000,'Issued','QA Creator')",
                (self.student_id,),
            )
            billing_id = conn.execute(
                "SELECT id FROM billing WHERE invoice_no='QA-IDEM-INVOICE'",
            ).fetchone()[0]
            conn.commit()
        finally:
            conn.close()

        with mock.patch.object(invoices, "_logo_path", return_value=None):
            conn = self._db()
            try:
                conn.execute("BEGIN IMMEDIATE")
                rolled_back = invoices.render_invoice(billing_id, conn=conn)
                self.assertTrue(conn.in_transaction)
                self.assertFalse(Path(rolled_back["png"]).exists())
                self.assertFalse(Path(rolled_back["pdf"]).exists())
                self.assertTrue(any(
                    name.startswith(".") and name.endswith(".tmp")
                    for name in os.listdir(invoices.INVOICE_DIR)
                ))
                observer = self._db()
                try:
                    self.assertIsNone(observer.execute(
                        "SELECT invoice_png FROM billing WHERE id=?", (billing_id,),
                    ).fetchone()[0])
                finally:
                    observer.close()
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute(
                        "INSERT INTO settings(key,value) VALUES('company_name','forced duplicate')",
                    )
                conn.rollback()
                self.assertIsNone(self._scalar(
                    "SELECT invoice_png FROM billing WHERE id=?", (billing_id,),
                ))
                self.assertEqual(os.listdir(invoices.INVOICE_DIR), [])

                conn.execute("BEGIN IMMEDIATE")
                rendered = invoices.render_invoice(billing_id, conn=conn)
                self.assertFalse(Path(rendered["png"]).exists())
                self.assertFalse(Path(rendered["pdf"]).exists())
                conn.commit()
                self.assertEqual(
                    set(os.listdir(invoices.INVOICE_DIR)),
                    {Path(rendered["png"]).name, Path(rendered["pdf"]).name},
                )
                self.assertTrue(Path(rendered["png"]).is_file())
                self.assertTrue(Path(rendered["pdf"]).is_file())
                observer = self._db()
                try:
                    saved = observer.execute(
                        "SELECT invoice_png,invoice_pdf FROM billing WHERE id=?", (billing_id,),
                    ).fetchone()
                finally:
                    observer.close()
                self.assertEqual(saved["invoice_png"], rendered["png"])
                self.assertEqual(saved["invoice_pdf"], rendered["pdf"])
            finally:
                conn.close()

    def test_failed_document_commit_does_not_publish_staged_files(self):
        conn = self._db()
        try:
            payment_id = conn.execute(
                "INSERT INTO payments(student_id,amount,date,method,receipt_no,status,issued_by) "
                "VALUES(?,100,'2026-11-17','Cash','QA-IDEM-FAILED-COMMIT-RECEIPT','Posted','QA Creator')",
                (self.student_id,),
            ).lastrowid
            billing_id = conn.execute(
                "INSERT INTO billing(invoice_no,student_id,amount,total,paid,due,status,issued_by) "
                "VALUES('QA-IDEM-FAILED-COMMIT-INVOICE',?,5000,5000,0,5000,'Issued','QA Creator')",
                (self.student_id,),
            ).lastrowid
            conn.commit()
        finally:
            conn.close()

        conn = self._db()
        self.addCleanup(conn.close)
        with mock.patch.object(receipts, "public_qr_url", return_value="https://receipts.example.test/qr"), \
                mock.patch.object(receipts, "_logo_path", return_value=None), \
                mock.patch.object(invoices, "_logo_path", return_value=None):
            conn.execute("BEGIN IMMEDIATE")
            receipt = receipts.render_receipt(
                payment_id, base_url="https://receipts.example.test", conn=conn,
            )
            invoice = invoices.render_invoice(billing_id, conn=conn)
            conn.execute("CREATE TABLE qa_commit_parent(id INTEGER PRIMARY KEY)")
            conn.execute(
                "CREATE TABLE qa_commit_child(parent_id INTEGER REFERENCES qa_commit_parent(id))",
            )
            conn.execute("PRAGMA defer_foreign_keys=ON")
            conn.execute("INSERT INTO qa_commit_child(parent_id) VALUES(999)")
            with self.assertRaises(sqlite3.IntegrityError):
                conn.commit()
            self.assertTrue(conn.in_transaction)
            self.assertFalse(Path(receipt["png"]).exists())
            self.assertFalse(Path(receipt["pdf"]).exists())
            self.assertFalse(Path(invoice["png"]).exists())
            self.assertFalse(Path(invoice["pdf"]).exists())
            conn.rollback()

        self.assertEqual(os.listdir(receipts.RECEIPT_DIR), [])
        self.assertEqual(os.listdir(invoices.INVOICE_DIR), [])

    def test_document_render_rolled_back_to_savepoint_is_not_published(self):
        conn = self._db()
        try:
            payment_id = conn.execute(
                "INSERT INTO payments(student_id,amount,date,method,receipt_no,status,issued_by) "
                "VALUES(?,100,'2026-11-17','Cash','QA-IDEM-SAVEPOINT-RECEIPT','Posted','QA Creator')",
                (self.student_id,),
            ).lastrowid
            billing_id = conn.execute(
                "INSERT INTO billing(invoice_no,student_id,amount,total,paid,due,status,issued_by) "
                "VALUES('QA-IDEM-SAVEPOINT-INVOICE',?,5000,5000,0,5000,'Issued','QA Creator')",
                (self.student_id,),
            ).lastrowid
            conn.commit()
        finally:
            conn.close()

        conn = self._db()
        self.addCleanup(conn.close)
        with mock.patch.object(receipts, "public_qr_url", return_value="https://receipts.example.test/qr"), \
                mock.patch.object(receipts, "_logo_path", return_value=None), \
                mock.patch.object(invoices, "_logo_path", return_value=None):
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("SAVEPOINT qa_document_step")
            receipt = receipts.render_receipt(
                payment_id, base_url="https://receipts.example.test", conn=conn,
            )
            invoice = invoices.render_invoice(billing_id, conn=conn)
            self.assertFalse(Path(receipt["png"]).exists())
            self.assertFalse(Path(receipt["pdf"]).exists())
            self.assertFalse(Path(invoice["png"]).exists())
            self.assertFalse(Path(invoice["pdf"]).exists())
            conn.execute("ROLLBACK TO SAVEPOINT qa_document_step")
            conn.execute("RELEASE SAVEPOINT qa_document_step")
            conn.commit()

        self.assertEqual(os.listdir(receipts.RECEIPT_DIR), [])
        self.assertEqual(os.listdir(invoices.INVOICE_DIR), [])
        self.assertEqual(self._scalar(
            "SELECT COUNT(*) FROM receipts WHERE payment_id=?", (payment_id,),
        ), 0)
        self.assertIsNone(self._scalar(
            "SELECT invoice_png FROM billing WHERE id=?", (billing_id,),
        ))

    def test_v11_to_v12_migration_preserves_duplicate_historical_resource_keys(self):
        conn = self._db()
        try:
            conn.execute("DROP TABLE api_idempotency_ledger")
            conn.execute("UPDATE app_meta SET value='11' WHERE key='schema_version'")
            for admission_no in ("IDEM-LEGACY-1", "IDEM-LEGACY-2"):
                conn.execute(
                    """INSERT INTO students(admission_no,name,status,idempotency_key)
                       VALUES(?,?, 'Active', ?)""",
                    (admission_no, admission_no, "legacy-duplicate"),
                )
            for _ in range(2):
                conn.execute(
                    """INSERT INTO student_courses(student_id,course_id,status,idempotency_key)
                       VALUES(?,?, 'Active', ?)""",
                    (self.student_id, self.course_id, "legacy-duplicate"),
                )
            for invoice_no in ("IDEM-LEGACY-INV-1", "IDEM-LEGACY-INV-2"):
                conn.execute(
                    """INSERT INTO billing(invoice_no,student_id,total,idempotency_key)
                       VALUES(?,?,5000,?)""",
                    (invoice_no, self.student_id, "legacy-duplicate"),
                )
            conn.commit()
        finally:
            conn.close()
        before = self._table_fingerprints(exclude={"app_meta"})
        database.init_db()
        self.assertEqual(self._table_fingerprints(exclude={"app_meta"}), before)
        self.assertEqual(self._scalar("SELECT value FROM app_meta WHERE key='schema_version'"), "12")
        conn = self._db()
        try:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(api_idempotency_ledger)")}
            index = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='index' AND name='idx_api_idempotency_created'",
            ).fetchone()
        finally:
            conn.close()
        self.assertEqual(columns, {
            "id", "user_id", "scope", "idempotency_key", "request_hash",
            "resource_type", "resource_id", "response_json", "created_at",
        })
        self.assertIsNotNone(index)
        database.init_db()  # Reopening an already-v12 database must be a no-op.
        self.assertEqual(self._scalar("SELECT value FROM app_meta WHERE key='schema_version'"), "12")
        self.assertEqual(self._scalar(
            "SELECT COUNT(*) FROM students WHERE idempotency_key='legacy-duplicate'",
        ), 2)
        self.assertEqual(self._scalar(
            "SELECT COUNT(*) FROM student_courses WHERE idempotency_key='legacy-duplicate'",
        ), 2)
        self.assertEqual(self._scalar(
            "SELECT COUNT(*) FROM billing WHERE idempotency_key='legacy-duplicate'",
        ), 2)
        self.assertEqual(self._count("api_idempotency_ledger"), 0)

    def test_ledger_is_bounded_and_prunes_oldest_entries(self):
        with mock.patch.object(database, "IDEMPOTENCY_LEDGER_LIMIT", 2):
            for index in range(3):
                response = self.client.post(
                    "/api/students",
                    headers=self._headers(key=f"bounded-{index}"),
                    json=self._student_payload(
                        admission_no=f"IDEM-BOUNDED-{index}", course_id=None,
                        package_name="", advance_amount=0,
                    ),
                )
                self.assertEqual(response.status_code, 201, response.text)
        conn = self._db()
        try:
            rows = conn.execute(
                "SELECT idempotency_key FROM api_idempotency_ledger ORDER BY id"
            ).fetchall()
        finally:
            conn.close()
        self.assertEqual([row[0] for row in rows], ["bounded-1", "bounded-2"])
        self.assertEqual(self._count("api_idempotency_ledger"), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
