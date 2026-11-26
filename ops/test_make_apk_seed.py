"""Isolated privacy tests for the public APK bootstrap seed.

These tests use a temporary SQLite database and temporary output directories.
They make no network requests and never open the real ERP database.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ops import make_apk_seed as seed_script  # noqa: E402


class PublicSeedPrivacyTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="namaste-public-seed-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.db = self.root / "erp.db"
        self._make_database()

    def _make_database(self):
        conn = sqlite3.connect(self.db)
        try:
            conn.executescript("""
                CREATE TABLE courses(
                    id INTEGER PRIMARY KEY, name TEXT, type TEXT,
                    duration_days INTEGER, fee REAL, description TEXT,
                    active INTEGER, deleted INTEGER, issued_by TEXT,
                    enrolled INTEGER, fee_total REAL, paid_total REAL,
                    due_total REAL, notes TEXT, report_url TEXT
                );
                CREATE TABLE users(
                    id INTEGER PRIMARY KEY, username TEXT, full_name TEXT,
                    phone TEXT, email TEXT, permissions TEXT
                );
                CREATE TABLE audit_log(id INTEGER PRIMARY KEY, user TEXT, details TEXT);
                CREATE TABLE students(
                    id INTEGER PRIMARY KEY, admission_no TEXT, name TEXT, phone TEXT
                );
                CREATE TABLE payments(
                    id INTEGER PRIMARY KEY, student_id INTEGER, amount REAL,
                    receipt_no TEXT, notes TEXT
                );
                CREATE TABLE api_sessions(id INTEGER PRIMARY KEY, token_hash TEXT, user_id INTEGER);
            """)
            conn.execute(
                "INSERT INTO courses VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    7, "Car - 1 days", "Car", 1, 800,
                    "FAKE_PRIVATE_NOTE: FAKE_STUDENT_IDENTITY +977-9812345670",
                    1, 0, "FAKE_STAFF_IDENTITY", 99, 987654.32,
                    543210.99, 444443.33, "FAKE_AUDIT_DETAIL",
                    "https://erp.example/api/reports/summary-link?token=FAKE_REPORT_CAPABILITY",
                ),
            )
            conn.execute(
                "INSERT INTO courses VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    8, "FAKE_STUDENT_IDENTITY +977-9812345670 https://erp.example/api/reports",
                    "Package", 10, 1, "FAKE_PRIVATE_NOTE", 1, 0,
                    "FAKE_STAFF_IDENTITY", 1, 1, 1, 1, "FAKE_AUDIT_DETAIL",
                    "https://erp.example/api/reports/summary",
                ),
            )
            conn.execute(
                "INSERT INTO courses VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (9, "Deleted Package", "Package", 1, 2, "FAKE_PRIVATE_NOTE", 1, 1,
                 "FAKE_STAFF_IDENTITY", 1, 1, 1, 1, "FAKE_AUDIT_DETAIL", ""),
            )
            conn.execute(
                "INSERT INTO users VALUES(1,'FAKE_ADMIN_LOGIN','FAKE_ADMIN_IDENTITY',"
                "'+977-9800000000','fake-admin@example.invalid','{\"reports\":true}')"
            )
            conn.execute(
                "INSERT INTO audit_log VALUES(1,'FAKE_ADMIN_LOGIN','FAKE_AUDIT_DETAIL')"
            )
            conn.execute(
                "INSERT INTO students VALUES(1,'FAKE-ADMISSION-001','FAKE_STUDENT_IDENTITY',"
                "'+977-9812345670')"
            )
            conn.execute(
                "INSERT INTO payments VALUES(1,1,987654.32,'FAKE-RECEIPT-001','FAKE_PRIVATE_NOTE')"
            )
            conn.execute(
                "INSERT INTO api_sessions VALUES(1,'FAKE_EXISTING_SESSION_HASH',1)"
            )
            conn.commit()
        finally:
            conn.close()

    def test_public_seed_allowlists_package_data_and_excludes_private_values(self):
        seed = seed_script.build_public_seed(
            self.db,
            [
                "https://updates.example/",
                "https://user:FAKE_PASSWORD@updates.example/",
                "https://erp.example/api/reports/summary-link",
                "https://updates.example/?authkey=FAKE_AUTHKEY",
            ],
        )
        raw = json.dumps(seed, ensure_ascii=False)
        self.assertEqual(
            set(seed), {"format", "kind", "generated_at", "product", "sources", "paths"}
        )
        self.assertEqual(seed["kind"], "public-bootstrap")
        self.assertNotIn("user", seed)
        self.assertEqual(set(seed["paths"]), {"/api/courses"})
        self.assertEqual(seed["sources"], ["https://updates.example"])

        courses = seed["paths"]["/api/courses"]["courses"]
        self.assertEqual(len(courses), 1)
        self.assertEqual(set(courses[0]), set(seed_script.PUBLIC_COURSE_KEYS))
        self.assertEqual(courses[0]["name"], "Car - 1 days")
        self.assertEqual(courses[0]["duration_days"], 1)
        self.assertEqual(courses[0]["fee"], 800)

        forbidden_values = (
            "FAKE_PRIVATE_NOTE", "FAKE_STUDENT_IDENTITY", "FAKE_ADMIN_LOGIN",
            "FAKE_ADMIN_IDENTITY", "FAKE_STAFF_IDENTITY", "FAKE_AUDIT_DETAIL",
            "+977-9812345670", "+977-9800000000", "fake-admin@example.invalid",
            "FAKE-ADMISSION-001", "FAKE-RECEIPT-001", "987654.32",
            "543210.99", "444443.33", "FAKE_REPORT_CAPABILITY", "FAKE_AUTHKEY",
            "FAKE_PASSWORD", "/api/reports", "Deleted Package",
        )
        for value in forbidden_values:
            self.assertNotIn(value, raw)
        forbidden_keys = {
            "user", "users", "audit_log", "students", "student_name", "phone",
            "email", "admission_no", "description", "notes", "issued_by",
            "permissions", "enrolled", "fee_total", "paid_total", "due_total",
            "report_url", "token", "token_hash", "amount", "receipt_no",
        }

        def keys(value):
            if isinstance(value, dict):
                for key, child in value.items():
                    yield key
                    yield from keys(child)
            elif isinstance(value, list):
                for child in value:
                    yield from keys(child)

        self.assertFalse(set(keys(seed)) & forbidden_keys)

    def test_public_seed_retains_valid_duration_overrides_only_for_mero_identities(self):
        conn = sqlite3.connect(self.db)
        try:
            conn.executemany(
                "INSERT INTO courses(id,name,type,duration_days,fee,active,deleted) "
                "VALUES(?,?,?,?,?,?,?)",
                [
                    (10, "Car - 5 days", "Car", 6, 5001, 1, 0),
                    (11, "Bike - 5 days", "Car", 7, 1, 1, 0),
                    (12, "QA Custom", "QA", 5, 1, 1, 0),
                    (13, "scooter - 5 days", "scooter", 0, 1, 1, 0),
                    (14, "EV Rickshaw Parking - 2 days", "EV Rickshaw Parking", 3651, 1, 1, 0),
                    (15, "Car vehicle Parking - single day", "Car vehicle Parking", 3.5, 1, 1, 0),
                    (16, "Bike - 5 days", "Bike", 9, 1, 1, 1),
                    (17, "Bike - 7 days", "Bike", 3650, 1, 1, 0),
                ],
            )
            conn.commit()
        finally:
            conn.close()

        courses = seed_script.load_public_courses(self.db)
        self.assertEqual(
            {row["id"]: (row["name"], row["duration_days"]) for row in courses},
            {
                7: ("Car - 1 days", 1),
                10: ("Car - 5 days", 6),
                17: ("Bike - 7 days", 3650),
            },
        )

    def test_main_writes_only_sanitized_copies_without_network_or_database_writes(self):
        apk = self.root / "apk" / "assets" / "seed.json"
        published = self.root / "published" / "seed.json"
        onedrive = self.root / "onedrive" / "seed.json"
        before = hashlib.sha256(self.db.read_bytes()).hexdigest()
        output = io.StringIO()
        with mock.patch.multiple(
            seed_script,
            DB_PATH=str(self.db), OUT_APK=str(apk), OUT_PUBLISHED=str(published),
            ONEDRIVE=str(onedrive),
        ), mock.patch.object(
            seed_script, "discover_sources", return_value=["https://updates.example/"]
        ), mock.patch.object(
            seed_script.socket, "socket", side_effect=AssertionError("network access attempted")
        ), mock.patch.object(sys, "argv", ["make_apk_seed.py"]), contextlib.redirect_stdout(output):
            result = seed_script.main()

        self.assertEqual(result, 0)
        self.assertEqual(hashlib.sha256(self.db.read_bytes()).hexdigest(), before)
        self.assertEqual(apk.read_bytes(), published.read_bytes())
        self.assertEqual(apk.read_bytes(), onedrive.read_bytes())
        raw = apk.read_text(encoding="utf-8")
        self.assertNotIn("FAKE_", raw)
        self.assertNotIn("/api/reports", raw)
        self.assertIn("Car - 1 days", raw)
        self.assertIn("800", raw)
        self.assertNotIn("FAKE_ADMIN_LOGIN", output.getvalue())

        conn = sqlite3.connect(self.db)
        try:
            self.assertEqual(
                conn.execute("SELECT token_hash FROM api_sessions").fetchall(),
                [("FAKE_EXISTING_SESSION_HASH",)],
            )
        finally:
            conn.close()

    def test_source_discovery_keeps_public_origins_and_drops_credential_links(self):
        (self.root / "tunnel_url.txt").write_text("https://updates.example/\n", encoding="utf-8")
        (self.root / "onedrive_seed_url.txt").write_text(
            "https://onedrive.live.com/redir?resid=FAKE_RESOURCE&authkey=FAKE_AUTHKEY\n",
            encoding="utf-8",
        )
        probe = mock.Mock()
        probe.getsockname.return_value = ("192.168.1.44", 12345)
        with mock.patch.object(seed_script.socket, "socket", return_value=probe):
            sources = seed_script.discover_sources(root=self.root)
        self.assertEqual(sources, ["http://192.168.1.44:8789", "https://updates.example"])
        self.assertNotIn("FAKE_AUTHKEY", json.dumps(sources))

        self.assertEqual(
            seed_script.safe_source_url("https://1drv.ms/u/s!FAKE_PUBLIC_LINK"),
            "https://1drv.ms/u/s!FAKE_PUBLIC_LINK",
        )
        for unsafe in (
            "https://erp.example/api/reports/summary",
            "https://erp.example/api/students?limit=500",
            "https://updates.example/?token=FAKE_TOKEN",
            "https://updates.example/#FAKE_FRAGMENT",
            "https://FAKE_USER:FAKE_PASSWORD@updates.example/",
            "http://127.0.0.1:8789",
            "file:///tmp/seed.json",
            "https://updates.example:invalid/",
        ):
            self.assertIsNone(seed_script.safe_source_url(unsafe), unsafe)

    def test_missing_database_fails_closed_to_empty_public_catalogue(self):
        seed = seed_script.build_public_seed(
            self.root / "missing.db", ["https://updates.example/"]
        )
        self.assertEqual(seed["paths"], {"/api/courses": {"courses": []}})
        self.assertNotIn("user", seed)


if __name__ == "__main__":
    unittest.main(verbosity=2)
