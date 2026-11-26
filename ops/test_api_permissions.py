"""Isolated least-privilege API tests using synthetic staff and temporary SQLite."""
from __future__ import annotations

import gc
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True

_IMPORT_TEMP = tempfile.TemporaryDirectory(prefix="namaste-permissions-import-")
_OLD_IMPORT_DATA_DIR = os.environ.get("NAMASTE_BUDDHA_DATA_DIR")
os.environ["NAMASTE_BUDDHA_DATA_DIR"] = _IMPORT_TEMP.name

import database  # noqa: E402
import invoices  # noqa: E402
import receipts  # noqa: E402
import server  # noqa: E402
from fastapi.routing import APIRoute  # noqa: E402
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


class ApiPermissionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="namaste-permissions-test-")
        self.old_data_dir = os.environ.get("NAMASTE_BUDDHA_DATA_DIR")
        self.old_db_path = database.DB_PATH
        self.old_base_dir = database.BASE_DIR
        self.client = None
        self.addCleanup(self._cleanup_fixture)
        os.environ["NAMASTE_BUDDHA_DATA_DIR"] = self.temp.name
        database.BASE_DIR = self.temp.name
        database.DB_PATH = str(Path(self.temp.name) / "erp.db")
        receipts.RECEIPT_DIR = str(Path(self.temp.name) / "receipts")
        invoices.INVOICE_DIR = str(Path(self.temp.name) / "invoice")
        database.init_db()
        self._seed_users()
        self.client = TestClient(server.app, base_url="https://erp.example")

    def _cleanup_fixture(self):
        if self.client is not None:
            self.client.close()
            self.client = None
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

    def _seed_users(self):
        self.tokens = {}
        self.user_ids = {}
        accounts = (
            ("perm-admin", "Administrator", None),
            ("perm-dashboard", "Receptionist", {"dashboard": True}),
            ("perm-students", "Receptionist", {"students": True}),
            ("perm-payments", "Accountant", {"payments": True}),
            ("perm-billing", "Accountant", {"billing": True}),
            ("perm-expenses", "Accountant", {"expenses": True}),
            ("perm-schedule", "Instructor", {"schedule": True}),
            ("perm-denied", "Receptionist", {}),
        )
        conn = database.get_db()
        try:
            for username, role, permissions in accounts:
                cursor = conn.execute(
                    """INSERT INTO users(username,password,full_name,role,active,permissions)
                       VALUES(?,?,?,?,1,?)""",
                    (username, "fixture-only", username, role,
                     json.dumps(permissions or {})),
                )
                token = username + "-token"
                conn.execute(
                    """INSERT INTO api_sessions(token_hash,user_id,created_at,expires_at)
                       VALUES(?,?,?,?)""",
                    (server._hash_token(token), cursor.lastrowid,
                     "2026-01-01T00:00:00", "2999-01-01T00:00:00"),
                )
                self.tokens[username] = token
                self.user_ids[username] = cursor.lastrowid
            conn.commit()
        finally:
            conn.close()

    def _headers(self, account):
        return {"Authorization": "Bearer " + self.tokens[account]}

    def _get(self, account, path):
        return self.client.get(path, headers=self._headers(account))

    def test_permission_mapping_is_granular_and_defaults_to_deny(self):
        expected = {
            "/api/attendance": ("attendance",),
            "/api/scheduling": ("schedule",),
            "/api/instructors": ("instructors",),
            "/api/vehicles": ("vehicles",),
            "/api/employees": ("employees",),
            "/api/inventory": ("inventory",),
            "/api/certificates": ("certificates",),
            "/api/license_tests": ("tests",),
            "/api/dashboard": ("dashboard",),
            "/api/reports/summary": ("reports",),
            "/api/statement": ("statement",),
        }
        for path, permission in expected.items():
            with self.subTest(path=path):
                self.assertEqual(
                    server._required_permission_for_api(path, "GET", {}),
                    permission,
                )
        self.assertEqual(
            server._required_permission_for_api(
                "/api/records", "GET", {"table": "not_a_module"}
            ),
            ("__deny__",),
        )
        self.assertEqual(
            server._required_permission_for_api("/api/future-module", "GET", {}),
            ("__deny__",),
        )
        self.assertEqual(
            server._required_permission_for_api(
                "/api/suggest", "GET", {"kind": "not_a_kind"}
            ),
            ("__deny__",),
        )

    def test_every_registered_api_route_has_an_explicit_policy(self):
        missing = []
        for route in server.app.routes:
            if not isinstance(route, APIRoute) or not route.path.startswith("/api/"):
                continue
            if route.path in server._API_PUBLIC_PATHS:
                continue
            if route.path.startswith("/api/public/admissions/"):
                continue
            path = route.path
            query = {}
            if path == "/api/records":
                query["table"] = "students"
            elif path.startswith("/api/records/"):
                path = "/api/records/students"
            method = next(iter(route.methods - {"HEAD", "OPTIONS"}))
            required = server._required_permission_for_api(path, method, query)
            if required == ("__deny__",):
                missing.append(f"{method} {route.path}")
        self.assertEqual(missing, [])

    def test_staff_cannot_cross_module_boundaries_or_open_unmapped_routes(self):
        for path in (
            "/api/payments", "/api/billing", "/api/reports/summary",
            "/api/statement", "/api/scheduling", "/api/instructors",
            "/api/records?table=expenses", "/api/records?table=unknown",
            "/api/future-module",
        ):
            with self.subTest(path=path):
                self.assertEqual(self._get("perm-dashboard", path).status_code, 403)
        self.assertEqual(self._get("perm-denied", "/api/dashboard").status_code, 403)
        self.assertEqual(self._get("perm-denied", "/api/students").status_code, 403)
        self.assertEqual(self._get("perm-students", "/api/payments").status_code, 403)
        self.assertEqual(self._get("perm-payments", "/api/billing").status_code, 403)
        self.assertEqual(self._get("perm-billing", "/api/payments").status_code, 403)
        self.assertEqual(self._get("perm-students", "/api/records?table=expenses").status_code, 403)
        self.assertEqual(self._get("perm-expenses", "/api/records?table=expenses").status_code, 200)
        self.assertEqual(self._get("perm-dashboard", "/api/dashboard").status_code, 200)

    def test_realtime_feed_only_contains_permitted_modules(self):
        expected = {
            "perm-denied": (set(), set()),
            "perm-dashboard": (set(), set()),
            "perm-students": ({"students"}, {"last_student"}),
            "perm-payments": ({"payments", "receipts"}, {"last_payment", "last_receipt"}),
            "perm-billing": ({"invoices", "invoice_due"}, {"last_invoice"}),
            "perm-expenses": ({"expenses"}, {"last_expense"}),
            "perm-schedule": ({"schedules"}, {"last_schedule"}),
        }
        latest_fields = {
            "last_payment", "last_student", "last_admission", "last_schedule",
            "last_receipt", "last_invoice", "last_expense",
        }
        for account, (count_keys, latest_keys) in expected.items():
            with self.subTest(account=account):
                response = self._get(account, "/api/rt/events")
                self.assertEqual(response.status_code, 200)
                body = response.json()
                self.assertEqual(set(body["counts"]), count_keys)
                self.assertEqual(set(body) - {"server_time", "counts"}, latest_keys)
                self.assertFalse((set(body) & latest_fields) - latest_keys)

    def test_event_feed_hides_payments_audit_and_sync_from_unauthorized_staff(self):
        denied = self._get("perm-denied", "/api/events").json()
        self.assertEqual(denied, {})
        payments = self._get("perm-payments", "/api/events").json()
        self.assertEqual(set(payments), {"payments"})
        dashboard = self._get("perm-dashboard", "/api/events").json()
        self.assertEqual(dashboard, {})
        admin = self._get("perm-admin", "/api/events").json()
        self.assertEqual(set(admin), {"payments", "audit", "pending_sync"})

    def test_permission_revocation_applies_to_an_existing_session(self):
        before = self._get("perm-payments", "/api/rt/events").json()
        self.assertEqual(set(before["counts"]), {"payments", "receipts"})
        conn = database.get_db()
        try:
            conn.execute(
                "UPDATE users SET permissions='{}' WHERE id=?",
                (self.user_ids["perm-payments"],),
            )
            conn.commit()
        finally:
            conn.close()
        after = self._get("perm-payments", "/api/rt/events").json()
        self.assertEqual(after["counts"], {})
        self.assertEqual(set(after), {"server_time", "counts"})
        self.assertEqual(self._get("perm-payments", "/api/payments").status_code, 403)


if __name__ == "__main__":
    unittest.main(verbosity=2)
