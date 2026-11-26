"""Focused isolated checks for Mero package tombstones and document fields.

Every database and rendered document lives in a temporary directory. The real
ERP database, credentials, mobile app, and Android/iOS files are never opened.
"""
from __future__ import annotations

import contextlib
import datetime
import gc
import html
import inspect
import io
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True

_IMPORT_TEMP = tempfile.TemporaryDirectory(prefix="namaste-package-fixes-import-")
_OLD_IMPORT_DATA_DIR = os.environ.get("NAMASTE_BUDDHA_DATA_DIR")
os.environ["NAMASTE_BUDDHA_DATA_DIR"] = _IMPORT_TEMP.name

import database  # noqa: E402
import invoices  # noqa: E402
import receipts  # noqa: E402
import admission_form  # noqa: E402
import server  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from ops import align_mero_course_packages as alignment  # noqa: E402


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


class FakeEntry:
    def __init__(self, value=""):
        self.value = str(value)

    def get(self):
        return self.value

    def delete(self, *_args):
        self.value = ""

    def insert(self, _index, value):
        self.value = str(value)


class CoursePackageFixTests(unittest.TestCase):
    def setUp(self):
        expected_import_db = Path(_IMPORT_TEMP.name).resolve() / "erp.db"
        self.assertEqual(Path(database.DB_PATH).resolve(), expected_import_db)
        self.assertNotEqual(Path(database.DB_PATH).resolve(), (ROOT / "erp.db").resolve())

        self.temp = tempfile.TemporaryDirectory(prefix="namaste-package-fixes-")
        self.root = Path(self.temp.name)
        self.db_path = self.root / "erp.db"
        self.old_data_dir = os.environ.get("NAMASTE_BUDDHA_DATA_DIR")
        self.old_database_paths = (database.BASE_DIR, database.DB_PATH)
        self.old_invoice_dir = invoices.INVOICE_DIR
        self.old_receipt_dir = receipts.RECEIPT_DIR
        self.old_form_paths = (admission_form.APP_DIR, admission_form.FORM_DIR)
        self.addCleanup(self._cleanup_fixture)

        os.environ["NAMASTE_BUDDHA_DATA_DIR"] = str(self.root)
        database.BASE_DIR = str(self.root)
        database.DB_PATH = str(self.db_path)
        invoices.INVOICE_DIR = str(self.root / "invoice")
        receipts.RECEIPT_DIR = str(self.root / "receipts")
        admission_form.APP_DIR = str(self.root)
        admission_form.FORM_DIR = str(self.root / "admission_forms")
        for folder in (invoices.INVOICE_DIR, receipts.RECEIPT_DIR, admission_form.FORM_DIR):
            Path(folder).mkdir(parents=True, exist_ok=True)
        database.init_db()
        self.client = TestClient(server.app, base_url="https://erp.example.test")

    def _cleanup_fixture(self):
        self.client.close()
        database.BASE_DIR, database.DB_PATH = self.old_database_paths
        invoices.INVOICE_DIR = self.old_invoice_dir
        receipts.RECEIPT_DIR = self.old_receipt_dir
        admission_form.APP_DIR, admission_form.FORM_DIR = self.old_form_paths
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

    def _admin_token(self):
        conn = self._conn()
        try:
            user_id = conn.execute(
                """INSERT INTO users(username,password,full_name,role,active,permissions)
                   VALUES(?,?,?,?,1,?)""",
                ("qa-package-admin", "fixture-only", "QA Package Admin", "Admin", "{}"),
            ).lastrowid
            token = "qa-package-admin-token"
            conn.execute(
                "INSERT INTO api_sessions(token_hash,user_id,created_at,expires_at) VALUES(?,?,?,?)",
                (server._hash_token(token), user_id, "2026-01-01T00:00:00", "2999-01-01T00:00:00"),
            )
            conn.commit()
            return token
        finally:
            conn.close()

    @staticmethod
    def _headers(token):
        return {"Authorization": "Bearer " + token}

    def test_fresh_database_seeds_authoritative_catalogue_once(self):
        with mock.patch.object(alignment, "CENTERS", ROOT / "_mero_export" / "centers.json"):
            auth = alignment.authoritative_packages()
        self.assertEqual(len(auth), 29)
        conn = self._conn()
        try:
            rows = [dict(row) for row in conn.execute(
                "SELECT id,name,type,duration_days,fee,description,active,deleted "
                "FROM courses ORDER BY id"
            )]
            self.assertEqual(len(rows), 29)
            self.assertEqual({row["name"] for row in rows}, {spec["name"] for spec in auth.values()})
            self.assertTrue(all(row["active"] == 1 and row["deleted"] == 0 for row in rows))
            self.assertEqual(sum(float(row["fee"]) for row in rows), 128625.0)
            for row in rows:
                spec = auth[alignment.norm(row["name"])]
                self.assertEqual(
                    (row["type"], row["duration_days"], row["fee"], row["description"]),
                    (spec["type"], spec["duration_days"], spec["fee"], spec["description"]),
                )
            legacy_count = conn.execute(
                "SELECT COUNT(*) FROM courses WHERE LOWER(name) IN (%s)" %
                ",".join("?" for _ in database.LEGACY_STARTER_COURSES),
                [name.lower() for name in database.LEGACY_STARTER_COURSES],
            ).fetchone()[0]
            self.assertEqual(legacy_count, 0)
            original_ids = {row["name"]: row["id"] for row in rows}
        finally:
            conn.close()

        database.init_db()
        conn = self._conn()
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM courses").fetchone()[0], 29)
            self.assertEqual(
                dict(conn.execute("SELECT name,id FROM courses").fetchall()),
                original_ids,
            )
            tombstone_name = rows[0]["name"]
            tombstone_id = rows[0]["id"]
            conn.execute(
                "UPDATE courses SET deleted=1,active=0,issued_by='QA deletion' WHERE id=?",
                (tombstone_id,),
            )
            conn.execute(
                "INSERT INTO courses(name,type,duration_days,fee,active,deleted,issued_by) "
                "VALUES(?,?,?,?,0,1,'QA deletion')",
                ("QA permanent tombstone", "QA", 1, 1),
            )
            conn.commit()
        finally:
            conn.close()

        database.init_db()
        conn = self._conn()
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM courses").fetchone()[0], 30)
            tombstone = conn.execute(
                "SELECT name,active,deleted,issued_by FROM courses WHERE id=?", (tombstone_id,),
            ).fetchone()
            self.assertEqual(dict(tombstone), {
                "name": tombstone_name, "active": 0, "deleted": 1, "issued_by": "QA deletion",
            })
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM courses WHERE name=?", (tombstone_name,),
            ).fetchone()[0], 1)
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM courses WHERE active=1 AND COALESCE(deleted,0)=0"
            ).fetchone()[0], 28)
            qa_tombstone = conn.execute(
                "SELECT active,deleted,issued_by FROM courses WHERE name='QA permanent tombstone'"
            ).fetchone()
            self.assertEqual(tuple(qa_tombstone), (0, 1, "QA deletion"))
        finally:
            conn.close()

    def test_mero_catalogue_helper_preserves_canonical_and_alias_tombstones(self):
        conn = self._conn()
        try:
            car_id = conn.execute(
                "SELECT id FROM courses WHERE name='Car - 1 days'"
            ).fetchone()[0]
            conn.execute(
                "UPDATE courses SET fee=98765,active=1,deleted=1,issued_by='QA deletion' WHERE id=?",
                (car_id,),
            )
            conn.execute("DELETE FROM courses WHERE name='Field cash bill pad Car Bike Scooter - single day'")
            alias_id = conn.execute(
                "INSERT INTO courses(name,type,duration_days,fee,active,deleted,issued_by) "
                "VALUES(?,?,?,?,0,1,'QA deletion')",
                ("Field cash bill pad Car Bike Scooter - 1 days",
                 "Field cash bill pad Car Bike Scooter", 1, 12345),
            ).lastrowid
            conn.commit()

            course_map, added = database.ensure_mero_courses(
                conn, [("Car", 1), ("Field cash bill pad Car Bike Scooter", 1), ("Bike", 1)],
            )
            # Both canonical and historical-alias tombstones occupy their keys,
            # so sync must add no replacement and keep all 29 historical rows.
            self.assertEqual(added, 0)
            self.assertEqual(course_map[("Car", 1)], car_id)
            self.assertEqual(course_map[("Field cash bill pad Car Bike Scooter", 1)], alias_id)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM courses").fetchone()[0], 29)
            self.assertEqual(tuple(conn.execute(
                "SELECT fee,active,deleted,issued_by FROM courses WHERE id=?", (car_id,),
            ).fetchone()), (98765, 1, 1, "QA deletion"))
            self.assertEqual(tuple(conn.execute(
                "SELECT fee,active,deleted,issued_by FROM courses WHERE id=?", (alias_id,),
            ).fetchone()), (12345, 0, 1, "QA deletion"))
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM courses WHERE name='Field cash bill pad Car Bike Scooter - single day'"
            ).fetchone()[0], 0)
            conn.commit()

            second_map, second_added = database.ensure_mero_courses(
                conn, [("Car", 1), ("Field cash bill pad Car Bike Scooter", 1)],
            )
            self.assertEqual(second_added, 0)
            self.assertEqual(second_map, {
                key: value for key, value in course_map.items()
                if key != ("Bike", 1)
            })
        finally:
            conn.close()

    def test_api_course_writes_store_only_canonical_mero_identity(self):
        token = self._admin_token()
        headers = self._headers(token)
        canonical = "Field cash bill pad Car Bike Scooter - single day"
        conn = self._conn()
        try:
            conn.execute("DELETE FROM courses WHERE name=?", (canonical,))
            conn.execute("DELETE FROM courses WHERE name='scooter - 3 days'")
            conn.commit()
        finally:
            conn.close()

        created = self.client.post(
            "/api/courses", headers=headers,
            json={"name": "  field   cash bill pad car bike scooter - 1 days  "},
        )
        self.assertEqual(created.status_code, 201, created.text)
        course_id = created.json()["id"]
        spec = database.find_mero_package(canonical)
        self.assertEqual(created.json()["fee"], spec["fee"])
        conn = self._conn()
        try:
            row = conn.execute(
                "SELECT name,type,duration_days,fee FROM courses WHERE id=?", (course_id,),
            ).fetchone()
            self.assertEqual(tuple(row), (
                canonical, "Field cash bill pad Car Bike Scooter", 1, spec["fee"],
            ))
        finally:
            conn.close()

        updated = self.client.patch(
            f"/api/courses/{course_id}", headers=headers,
            json={"name": " FIELD cash bill pad Car Bike Scooter - 1 days ",
                  "type": " Field cash bill pad Car Bike Scooter ", "duration_days": 1,
                  "fee": 111},
        )
        self.assertEqual(updated.status_code, 200, updated.text)
        conn = self._conn()
        try:
            row = conn.execute(
                "SELECT name,type,duration_days,fee FROM courses WHERE id=?", (course_id,),
            ).fetchone()
            self.assertEqual(tuple(row), (
                canonical, "Field cash bill pad Car Bike Scooter", 1, 111,
            ))
            # Model a historical alias tombstone, then reject a canonical replay.
            conn.execute(
                "UPDATE courses SET name=?,deleted=1,active=0,issued_by='Original deleter' WHERE id=?",
                ("Field cash bill pad Car Bike Scooter - 1 days", course_id),
            )
            conn.commit()
        finally:
            conn.close()

        for payload in (
            {"name": canonical},
            {"name": "QA Custom API Package", "fee": 1},
            {"name": "scooter - 3 days", "type": "Car", "duration_days": 3},
        ):
            with self.subTest(payload=payload):
                response = self.client.post("/api/courses", headers=headers, json=payload)
                expected = 409 if payload["name"] == canonical else 400
                self.assertEqual(response.status_code, expected, response.text)
        conn = self._conn()
        try:
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM courses WHERE name IN (?,?)",
                (canonical, "Field cash bill pad Car Bike Scooter - 1 days"),
            ).fetchone()[0], 1)
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM courses WHERE name='QA Custom API Package'"
            ).fetchone()[0], 0)
        finally:
            conn.close()

    def test_identity_lookup_and_duration_override_preserve_existing_history(self):
        import main

        canonical = "Car - 7 days"
        spec = database.find_mero_package_identity(" car - 7   days ", "CAR")
        self.assertEqual((spec["name"], spec["type"], spec["duration_days"]),
                         (canonical, "Car", 7))
        self.assertIsNone(database.find_mero_package(canonical, "Car", 45))
        self.assertTrue(database.is_authoritative_mero_course(canonical, "Car", 45))
        self.assertFalse(database.is_authoritative_mero_course(canonical, "Car", 0))

        conn = self._conn()
        try:
            course_id = conn.execute(
                "SELECT id FROM courses WHERE name=?", (canonical,),
            ).fetchone()[0]
            student_id = conn.execute(
                "INSERT INTO students(admission_no,name,status) VALUES(?,?,'Active')",
                ("QA-DURATION-HISTORY", "QA Duration History"),
            ).lastrowid
            conn.execute(
                "INSERT INTO student_courses(student_id,course_id,start_date,end_date,status,"
                "fee,discount,total_fee,deposit,balance) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (student_id, course_id, "2026-01-01", "2026-01-08", "Active",
                 4321, 0, 4321, 500, 3821),
            )
            conn.execute(
                "INSERT INTO payments(student_id,course_id,amount,status) VALUES(?,?,500,'Posted')",
                (student_id, course_id),
            )
            conn.execute(
                "INSERT INTO billing(invoice_no,student_id,amount,total,due,status) "
                "VALUES(?,?,4321,4321,3821,'Partial')",
                ("QA-DURATION-HISTORY-INVOICE", student_id),
            )
            conn.commit()
            before = {
                table: [dict(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY id")]
                for table in ("student_courses", "payments", "billing")
            }
        finally:
            conn.close()

        token = self._admin_token()
        headers = self._headers(token)
        updated = self.client.patch(
            f"/api/courses/{course_id}", headers=headers,
            json={"name": " car - 7   days ", "type": " CAR ",
                  "duration_days": 45, "fee": 111},
        )
        self.assertEqual(updated.status_code, 200, updated.text)
        fee_only = self.client.patch(
            f"/api/courses/{course_id}", headers=headers, json={"fee": 222},
        )
        self.assertEqual(fee_only.status_code, 200, fee_only.text)
        conn = self._conn()
        try:
            row = conn.execute(
                "SELECT name,type,duration_days,fee FROM courses WHERE id=?", (course_id,),
            ).fetchone()
            self.assertEqual(tuple(row), (canonical, "Car", 45, 222))
            for table, rows in before.items():
                self.assertEqual(
                    [dict(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY id")],
                    rows,
                )
        finally:
            conn.close()

        courses = self.client.get("/api/courses", headers=headers).json()["courses"]
        current = next(item for item in courses if item["id"] == course_id)
        self.assertTrue(current["selectable"])
        self.assertEqual(current["duration_days"], 45)
        self.assertIn(canonical, main.suggest_packages("Car - 7"))
        self.assertIn(f"{course_id}:{canonical}", main.suggest_courses("Car - 7"))
        suggestions = self.client.get(
            "/api/suggest?kind=course&q=Car%20-%207", headers=headers,
        ).json()["suggestions"]
        self.assertEqual([(item["label"], item["meta"]) for item in suggestions],
                         [(canonical, "NPR 222 · 45 days")])

        # Exercise the real desktop persistence helper without creating Tk widgets.
        conn = self._conn()
        try:
            saved_name = main.save_driving_package(
                conn, course_id=course_id, name=" CAR - 7 days ", course_type="car",
                duration_days="60", fee=333, description="QA desktop override",
                active=1, issued_by="QA desktop",
            )
            conn.commit()
            self.assertEqual(saved_name, canonical)
            self.assertEqual(tuple(conn.execute(
                "SELECT name,type,duration_days,fee FROM courses WHERE id=?", (course_id,),
            ).fetchone()), (canonical, "Car", 60, 333))
        finally:
            conn.close()

    def test_custom_duration_drives_activation_admission_and_enrollment_dates(self):
        import main

        canonical = "Car - 7 days"
        conn = self._conn()
        try:
            course_id = conn.execute(
                "SELECT id FROM courses WHERE name=?", (canonical,),
            ).fetchone()[0]
            conn.execute("UPDATE courses SET active=0 WHERE id=?", (course_id,))
            conn.commit()
        finally:
            conn.close()
        token = self._admin_token()
        headers = self._headers(token)
        overridden = self.client.patch(
            f"/api/courses/{course_id}", headers=headers,
            json={"duration_days": 45, "active": 0},
        )
        self.assertEqual(overridden.status_code, 200, overridden.text)
        activated = self.client.patch(
            f"/api/courses/{course_id}", headers=headers, json={"active": 1},
        )
        self.assertEqual(activated.status_code, 200, activated.text)

        conn = self._conn()
        try:
            main.set_driving_package_active(conn, course_id, 0, "QA desktop")
            main.set_driving_package_active(conn, course_id, 1, "QA desktop")
            conn.commit()
            self.assertEqual(tuple(conn.execute(
                "SELECT active,duration_days FROM courses WHERE id=?", (course_id,),
            ).fetchone()), (1, 45))
            self.assertIn(course_id, [row[0] for row in main.selectable_mero_course_rows(conn)])
        finally:
            conn.close()

        admitted = self.client.post(
            "/api/students", headers=headers,
            json={
                "admission_no": "", "name": "QA Custom Duration Admission",
                "phone": "9800000041", "package_name": canonical, "course_id": course_id,
                "admission_amount": 0, "discount_amount": 0, "advance_amount": 0,
                "admission_date": "2026-01-01",
            },
        )
        self.assertEqual(admitted.status_code, 201, admitted.text)
        conn = self._conn()
        try:
            enrollment = conn.execute(
                "SELECT start_date,end_date FROM student_courses WHERE id=?",
                (admitted.json()["enrollment_id"],),
            ).fetchone()
            self.assertEqual(tuple(enrollment), (
                "2026-01-01",
                (datetime.date(2026, 1, 1) + datetime.timedelta(days=45)).isoformat(),
            ))
            student_id = conn.execute(
                "INSERT INTO students(admission_no,name,status) VALUES(?,?,'Active')",
                ("QA-CUSTOM-DURATION-ENROLL", "QA Custom Duration Enrollment"),
            ).lastrowid
            conn.commit()
        finally:
            conn.close()
        enrolled = self.client.post(
            "/api/enrollments", headers=headers,
            json={"student_id": student_id, "course_id": course_id,
                  "start_date": "2026-03-01", "end_date": ""},
        )
        self.assertEqual(enrolled.status_code, 201, enrolled.text)
        conn = self._conn()
        try:
            self.assertEqual(conn.execute(
                "SELECT end_date FROM student_courses WHERE id=?", (enrolled.json()["id"],),
            ).fetchone()[0], "2026-04-15")
        finally:
            conn.close()

    def test_duration_override_rejects_invalid_range_type_and_identity(self):
        import main

        canonical = "Car - 7 days"
        token = self._admin_token()
        headers = self._headers(token)
        conn = self._conn()
        try:
            course_id = conn.execute(
                "SELECT id FROM courses WHERE name=?", (canonical,),
            ).fetchone()[0]
            conn.commit()
        finally:
            conn.close()
        baseline = self.client.patch(
            f"/api/courses/{course_id}", headers=headers, json={"duration_days": 45},
        )
        self.assertEqual(baseline.status_code, 200, baseline.text)
        invalid_payloads = (
            ({"duration_days": 0}, 400),
            ({"duration_days": 3651}, 400),
            ({"duration_days": "45"}, 422),
            ({"duration_days": 45.5}, 422),
            ({"type": "Bike"}, 400),
            ({"name": "QA Custom API Package", "duration_days": 45}, 400),
            ({"name": "Car - 99 days", "duration_days": 45}, 400),
        )
        for payload, status in invalid_payloads:
            with self.subTest(payload=payload):
                response = self.client.patch(
                    f"/api/courses/{course_id}", headers=headers, json=payload,
                )
                self.assertEqual(response.status_code, status, response.text)
                conn = self._conn()
                try:
                    self.assertEqual(tuple(conn.execute(
                        "SELECT name,type,duration_days FROM courses WHERE id=?", (course_id,),
                    ).fetchone()), (canonical, "Car", 45))
                finally:
                    conn.close()

        for name, typ, duration, editing in (
            (canonical, "Car", 0, True),
            (canonical, "Car", 3651, True),
            (canonical, "Car", "bad", True),
            (canonical, "Bike", 45, True),
            ("QA Custom API Package", "QA", 45, True),
            (canonical, "Car", 45, False),
        ):
            with self.subTest(desktop=(name, typ, duration, editing)):
                with self.assertRaises(ValueError):
                    main.resolve_mero_package_fields(
                        name, typ, duration, editing=editing,
                    )

        conn = self._conn()
        try:
            conn.execute("UPDATE courses SET duration_days=0 WHERE id=?", (course_id,))
            conn.commit()
            with self.assertRaises(ValueError):
                main.set_driving_package_active(conn, course_id, 1, "QA desktop")
        finally:
            conn.close()
        invalid_current = self.client.patch(
            f"/api/courses/{course_id}", headers=headers, json={"active": 1},
        )
        self.assertEqual(invalid_current.status_code, 400, invalid_current.text)

    def test_exact_create_and_import_still_reject_duration_overrides(self):
        import main

        token = self._admin_token()
        headers = self._headers(token)
        create_name = "Car - 7 days"
        import_name = "EV Rickshaw Parking - 2 days"
        conn = self._conn()
        try:
            conn.execute("DELETE FROM courses WHERE name IN (?,?)", (create_name, import_name))
            conn.commit()
        finally:
            conn.close()
        self.assertIsNone(database.find_mero_package(create_name, "Car", 7.5))
        created = self.client.post(
            "/api/courses", headers=headers,
            json={"name": create_name, "type": "Car", "duration_days": 45},
        )
        self.assertEqual(created.status_code, 400, created.text)
        imported = self.client.post(
            "/api/import/bulk", headers=headers,
            json={"courses": [
                {"name": import_name, "type": "EV Rickshaw Parking", "duration_days": 45},
                {"name": "QA Custom Bulk Package", "type": "QA", "duration_days": 4},
            ]},
        )
        self.assertEqual(imported.status_code, 201, imported.text)
        self.assertEqual((imported.json()["courses"], len(imported.json()["errors"])),
                         (0, 2))
        conn = self._conn()
        try:
            with self.assertRaises(ValueError):
                main.save_driving_package(
                    conn, course_id=None, name=create_name, course_type="Car",
                    duration_days=45, fee=1, description="", active=1,
                    issued_by="QA desktop",
                )
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM courses WHERE name IN (?,?)", (create_name, import_name),
            ).fetchone()[0], 0)
        finally:
            conn.close()
        exact_create = self.client.post(
            "/api/courses", headers=headers,
            json={"name": create_name, "type": "Car", "duration_days": 7},
        )
        self.assertEqual(exact_create.status_code, 201, exact_create.text)
        self.assertEqual(exact_create.json()["duration_days"], 7)
        exact_import = self.client.post(
            "/api/import/bulk", headers=headers,
            json={"courses": [
                {"name": import_name, "type": "EV Rickshaw Parking", "duration_days": 2},
            ]},
        )
        self.assertEqual(exact_import.json()["courses"], 1, exact_import.text)

    def test_alignment_preserves_live_duration_override_and_tombstone(self):
        canonical = "Car - 7 days"
        missing_name = "scooter - 3 days"
        conn = self._conn()
        try:
            course_id = conn.execute(
                "SELECT id FROM courses WHERE name=?", (canonical,),
            ).fetchone()[0]
            conn.execute(
                "UPDATE courses SET name=?,type=?,duration_days=?,fee=?,description=?,active=0 "
                "WHERE id=?",
                (" car - 7   days ", "CAR", 45, 111, "QA live override", course_id),
            )
            tombstone_id = conn.execute(
                "SELECT id FROM courses WHERE name='Bike - 7 days'",
            ).fetchone()[0]
            conn.execute(
                "UPDATE courses SET duration_days=22,fee=999,active=1,deleted=1,"
                "issued_by='Original deleter' WHERE id=?",
                (tombstone_id,),
            )
            conn.execute("DELETE FROM courses WHERE name=?", (missing_name,))
            student_id = conn.execute(
                "INSERT INTO students(admission_no,name,status) VALUES(?,?,'Active')",
                ("QA-ALIGN-DURATION", "QA Alignment Duration"),
            ).lastrowid
            conn.execute(
                "INSERT INTO student_courses(student_id,course_id,start_date,end_date,status,"
                "fee,total_fee,balance) VALUES(?,?,?,?,?,?,?,?)",
                (student_id, course_id, "2026-01-01", "2026-02-15", "Active",
                 4321, 4321, 3821),
            )
            conn.commit()
            tombstone_before = dict(conn.execute(
                "SELECT * FROM courses WHERE id=?", (tombstone_id,),
            ).fetchone())
            enrollment_before = dict(conn.execute(
                "SELECT * FROM student_courses WHERE student_id=?", (student_id,),
            ).fetchone())
        finally:
            conn.close()

        auth = alignment.authoritative_packages(ROOT / "_mero_export" / "centers.json")
        conn = self._conn()
        try:
            report = alignment.align_courses(conn, auth)
            conn.commit()
            self.assertEqual(report["integrity_check"], "ok")
            self.assertEqual(len(report["active_rows"]), 28)
            live = conn.execute(
                "SELECT name,type,duration_days,fee,active FROM courses WHERE id=?", (course_id,),
            ).fetchone()
            self.assertEqual(tuple(live), (
                canonical, "Car", 45, auth[database.mero_package_key(canonical)]["fee"], 1,
            ))
            self.assertEqual(dict(conn.execute(
                "SELECT * FROM courses WHERE id=?", (tombstone_id,),
            ).fetchone()), tombstone_before)
            self.assertEqual(dict(conn.execute(
                "SELECT * FROM student_courses WHERE student_id=?", (student_id,),
            ).fetchone()), enrollment_before)
            inserted = conn.execute(
                "SELECT duration_days FROM courses WHERE name=?", (missing_name,),
            ).fetchone()
            self.assertEqual(inserted[0], 3)
            alignment.align_courses(conn, auth)
            conn.commit()
            self.assertEqual(conn.execute(
                "SELECT duration_days FROM courses WHERE id=?", (course_id,),
            ).fetchone()[0], 45)
        finally:
            conn.close()

    def test_bulk_import_rejects_custom_and_tombstoned_packages(self):
        token = self._admin_token()
        valid_name = "EV Rickshaw Parking - 2 days"
        tombstone_name = "Car - 7 days"
        conn = self._conn()
        try:
            conn.execute("DELETE FROM courses WHERE name=?", (valid_name,))
            conn.execute(
                "UPDATE courses SET deleted=1,active=0,issued_by='Original deleter' WHERE name=?",
                (tombstone_name,),
            )
            conn.commit()
        finally:
            conn.close()
        response = self.client.post(
            "/api/import/bulk", headers=self._headers(token),
            json={"courses": [
                {"name": " EV   Rickshaw Parking - 2 days "},
                {"name": "QA Custom Bulk Package", "type": "QA", "duration_days": 4},
                {"name": " car - 7   days ", "type": "Car", "duration_days": 7},
            ]},
        )
        self.assertEqual(response.status_code, 201, response.text)
        report = response.json()
        self.assertEqual((report["courses"], report["skipped"]), (1, 2))
        self.assertEqual(len(report["errors"]), 1)
        conn = self._conn()
        try:
            row = conn.execute(
                "SELECT name,type,duration_days,fee FROM courses WHERE name=?", (valid_name,),
            ).fetchone()
            self.assertEqual(tuple(row), (
                valid_name, "EV Rickshaw Parking", 2,
                database.find_mero_package(valid_name)["fee"],
            ))
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM courses WHERE name='QA Custom Bulk Package'"
            ).fetchone()[0], 0)
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM courses WHERE name=?", (tombstone_name,),
            ).fetchone()[0], 1)
        finally:
            conn.close()

    def test_repeated_course_delete_preserves_attribution_and_audit(self):
        token = self._admin_token()
        headers = self._headers(token)
        conn = self._conn()
        try:
            course_id = conn.execute(
                "SELECT id FROM courses WHERE name='Car - 5 days'"
            ).fetchone()[0]
            before_audit = conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]
        finally:
            conn.close()
        first = self.client.delete(f"/api/courses/{course_id}", headers=headers)
        self.assertEqual(first.status_code, 200, first.text)
        conn = self._conn()
        try:
            conn.execute(
                "UPDATE courses SET issued_by='Original deleter' WHERE id=?", (course_id,),
            )
            conn.commit()
            after_first_audit = conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(after_first_audit, before_audit + 1)
        replay = self.client.delete(f"/api/courses/{course_id}", headers=headers)
        self.assertEqual(replay.status_code, 200, replay.text)
        conn = self._conn()
        try:
            row = conn.execute(
                "SELECT active,deleted,issued_by FROM courses WHERE id=?", (course_id,),
            ).fetchone()
            self.assertEqual(tuple(row), (0, 1, "Original deleter"))
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0],
                after_first_audit,
            )
        finally:
            conn.close()

    def test_legacy_cleanup_tombstones_enrolled_starter_without_rewriting_history(self):
        conn = self._conn()
        try:
            conn.execute("DELETE FROM settings WHERE key='courses_legacy_cleanup_v1'")
            course_id = conn.execute(
                "INSERT INTO courses(name,type,duration_days,fee,active,deleted) "
                "VALUES('Custom Course','Custom',30,100,1,0)"
            ).lastrowid
            student_id = conn.execute(
                "INSERT INTO students(admission_no,name,status) VALUES(?,?,'Active')",
                ("QA-LEGACY-COURSE", "QA Legacy Course Student"),
            ).lastrowid
            conn.execute(
                "INSERT INTO student_courses(student_id,course_id,status,fee,total_fee,balance) "
                "VALUES(?,?,'Active',100,100,50)", (student_id, course_id),
            )
            conn.commit()
        finally:
            conn.close()
        database.init_db()
        conn = self._conn()
        try:
            row = conn.execute(
                "SELECT active,deleted,issued_by FROM courses WHERE id=?", (course_id,),
            ).fetchone()
            self.assertEqual(tuple(row), (0, 1, "migration"))
            self.assertEqual(tuple(conn.execute(
                "SELECT student_id,course_id,status FROM student_courses WHERE student_id=?",
                (student_id,),
            ).fetchone()), (student_id, course_id, "Active"))
        finally:
            conn.close()

    def test_mero_sync_unknown_combo_rolls_back_and_never_creates_custom_package(self):
        conn = self._conn()
        try:
            with self.assertRaises(ValueError):
                with conn:
                    database.ensure_mero_courses(conn, [("QA Unknown", 9)])
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM courses").fetchone()[0], 29)
            historical_id = conn.execute(
                "INSERT INTO courses(name,type,duration_days,fee,active,deleted) "
                "VALUES('QA Unknown - 9 days','QA',9,900,0,0)"
            ).lastrowid
            conn.commit()
            course_map, added = database.ensure_mero_courses(conn, [("QA Unknown", 9)])
            self.assertEqual(added, 0)
            self.assertEqual(course_map, {("QA Unknown", 9): historical_id})
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM courses").fetchone()[0], 30)
        finally:
            conn.close()

    def test_alignment_alias_tombstone_blocks_active_duplicate_and_insertion(self):
        canonical = "Field cash bill pad Car Bike Scooter - single day"
        alias = "Field cash bill pad Car Bike Scooter - 1 days"
        conn = self._conn()
        try:
            conn.execute("DELETE FROM courses WHERE name=?", (canonical,))
            duplicate_id = conn.execute(
                "INSERT INTO courses(name,type,duration_days,fee,active,deleted) VALUES(?,?,?,?,1,0)",
                (canonical, "Field cash bill pad Car Bike Scooter", 1, 100),
            ).lastrowid
            tombstone_id = conn.execute(
                "INSERT INTO courses(name,type,duration_days,fee,active,deleted,issued_by) "
                "VALUES(?,?,?,?,1,1,'Original deleter')",
                (alias, "Field cash bill pad Car Bike Scooter", 1, 999),
            ).lastrowid
            case_duplicate_id = conn.execute(
                "INSERT INTO courses(name,type,duration_days,fee,active,deleted) "
                "VALUES('  car - 5   days ','Car',5,100,1,0)"
            ).lastrowid
            conn.commit()
            preserved = dict(conn.execute(
                "SELECT * FROM courses WHERE id=?", (tombstone_id,),
            ).fetchone())
            auth = alignment.authoritative_packages(ROOT / "_mero_export" / "centers.json")
            report = alignment.align_courses(conn, auth)
            conn.commit()
            self.assertEqual(report["integrity_check"], "ok")
            self.assertEqual(len(report["active_rows"]), 28)
            self.assertIn(tombstone_id, [row["id"] for row in report["preserved_deleted"]])
            self.assertIn(duplicate_id, [row["id"] for row in report["deactivated"]])
            self.assertIn(case_duplicate_id, [row["id"] for row in report["deactivated"]])
            self.assertEqual(dict(conn.execute(
                "SELECT * FROM courses WHERE id=?", (tombstone_id,),
            ).fetchone()), preserved)
            self.assertEqual(conn.execute(
                "SELECT active FROM courses WHERE id=?", (duplicate_id,),
            ).fetchone()[0], 0)
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM courses WHERE name=?", (canonical,),
            ).fetchone()[0], 1)
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM courses WHERE active=1 AND COALESCE(deleted,0)=0 "
                "AND name=?", (canonical,),
            ).fetchone()[0], 0)
        finally:
            conn.close()

    def test_empty_catalogue_is_not_reseeded_after_initialization(self):
        conn = self._conn()
        try:
            conn.execute("DELETE FROM courses")
            conn.commit()
        finally:
            conn.close()
        database.init_db()
        conn = self._conn()
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM courses").fetchone()[0], 0)
            self.assertEqual(conn.execute(
                "SELECT value FROM settings WHERE key='courses_seeded'"
            ).fetchone()[0], "1")
        finally:
            conn.close()

    def test_suggestions_and_course_mutations_exclude_tombstones(self):
        conn = self._conn()
        try:
            active_name = "Car - 1 days"
            inactive_name = "Bike - 1 days"
            tombstone_name = "scooter - 1 days"
            # Isolate the suggestion assertion from the other seeded packages.
            conn.execute("UPDATE courses SET active=0 WHERE COALESCE(deleted,0)=0")
            active_id = conn.execute(
                "SELECT id FROM courses WHERE name=?", (active_name,),
            ).fetchone()[0]
            conn.execute("UPDATE courses SET active=1 WHERE id=?", (active_id,))
            tombstone_id = conn.execute(
                "SELECT id FROM courses WHERE name=?", (tombstone_name,),
            ).fetchone()[0]
            # Even an inconsistent active/deleted row must remain hidden and
            # immutable; the deleted flag is authoritative for tombstones.
            conn.execute(
                "UPDATE courses SET active=1,deleted=1,issued_by='QA deletion' WHERE id=?",
                (tombstone_id,),
            )
            conn.commit()
        finally:
            conn.close()

        import main

        self.assertEqual(main.suggest_courses("1 days"), [f"{active_id}:{active_name}"])
        self.assertEqual(main.suggest_packages("1 days"), [active_name])
        self.assertNotIn(inactive_name, main.suggest_packages("1 days", limit=30))
        conn = self._conn()
        try:
            for kind in ("course", "package"):
                suggestions = server._suggest_items(conn, kind, "%1 days%", 30)
                self.assertEqual([item["label"] for item in suggestions], [active_name])
            # Historical idempotency replay must still resolve an old course id.
            legacy_payload = SimpleNamespace(course_id=tombstone_id, package_name="")
            self.assertEqual(server._legacy_course(conn, legacy_payload)["id"], tombstone_id)
        finally:
            conn.close()

        token = self._admin_token()
        response = self.client.get(
            "/api/suggest?kind=course&q=1%20days", headers=self._headers(token),
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([item["label"] for item in response.json()["suggestions"]],
                         [active_name])

        before = self.client.get(
            f"/api/courses?include_deleted=1", headers=self._headers(token),
        ).json()["courses"]
        before_tombstone = next(item for item in before if item["id"] == tombstone_id)
        rejected = self.client.patch(
            f"/api/courses/{tombstone_id}", headers=self._headers(token),
            json={"active": 1, "fee": 9999},
        )
        self.assertEqual(rejected.status_code, 409, rejected.text)
        duplicate = self.client.post(
            "/api/courses", headers=self._headers(token),
            json={"name": tombstone_name, "type": "scooter", "duration_days": 1, "fee": 9999},
        )
        self.assertEqual(duplicate.status_code, 409, duplicate.text)
        conn = self._conn()
        try:
            after = conn.execute(
                "SELECT id,name,type,duration_days,fee,active,deleted,issued_by "
                "FROM courses WHERE id=?", (tombstone_id,),
            ).fetchone()
            self.assertEqual(after["fee"], before_tombstone["fee"])
            self.assertEqual(after["active"], before_tombstone["active"])
            self.assertEqual(after["deleted"], 1)
            self.assertEqual(after["issued_by"], "QA deletion")
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM courses WHERE name=?", (tombstone_name,)
            ).fetchone()[0], 1)
        finally:
            conn.close()

        # Tkinter closure bodies cannot be exercised headlessly; assert the
        # actual management SQL retains the same tombstone guards.
        management_source = inspect.getsource(main.App.show_courses)
        self.assertIn("COALESCE(c.deleted,0)=0", management_source)
        self.assertGreaterEqual(management_source.count("COALESCE(deleted,0)=0"), 1)
        self.assertIn("cur.rowcount != 1", management_source)
        form_source = inspect.getsource(main.App._course_form)
        self.assertIn("save_driving_package(", form_source)
        save_source = inspect.getsource(main.save_driving_package)
        self.assertIn("WHERE id=? AND COALESCE(deleted,0)=0", save_source)
        self.assertIn("cur.rowcount != 1", save_source)
        self.assertIn("COALESCE(deleted,0)=0", inspect.getsource(main.set_driving_package_active))
        self.assertIn("COALESCE(deleted,0)=0", inspect.getsource(main.App.show_dashboard))
        self.assertIn("COALESCE(deleted,0)=0", inspect.getsource(main.App.show_search))

    def test_alignment_preserves_tombstones_and_business_rows(self):
        conn = self._conn()
        try:
            rows = [dict(row) for row in conn.execute(
                "SELECT * FROM courses ORDER BY name LIMIT 2"
            )]
            tombstone = rows[0]
            missing = rows[1]
            conn.execute(
                "UPDATE courses SET fee=?,description=?,active=0,deleted=1,issued_by='QA deletion' "
                "WHERE id=?",
                (98765.5, "QA tombstone description", tombstone["id"]),
            )
            conn.execute("DELETE FROM courses WHERE id=?", (missing["id"],))
            stale_id = conn.execute(
                "INSERT INTO courses(name,type,duration_days,fee,description,active,deleted) "
                "VALUES('QA stale non-Mero package','QA',3,300,'QA stale',1,0)"
            ).lastrowid
            student_id = conn.execute(
                "INSERT INTO students(admission_no,name,status) VALUES(?,?,'Active')",
                ("QA-ALIGNMENT-STUDENT", "QA Alignment Student"),
            ).lastrowid
            conn.execute(
                "INSERT INTO student_courses(student_id,course_id,status,fee,total_fee,balance) "
                "VALUES(?,?,'Active',100,100,50)", (student_id, tombstone["id"]),
            )
            payment_id = conn.execute(
                "INSERT INTO payments(student_id,course_id,amount,status) VALUES(?,?,100,'Posted')",
                (student_id, tombstone["id"]),
            ).lastrowid
            conn.execute(
                "INSERT INTO billing(invoice_no,student_id,amount,total,due,status) "
                "VALUES(?,?,100,100,50,'Partial')", ("QA-ALIGNMENT-INVOICE", student_id),
            )
            conn.execute(
                "INSERT INTO receipts(receipt_no,payment_id,student_id,token,amount_minor) "
                "VALUES(?,?,?,?,10000)",
                ("QA-ALIGNMENT-RECEIPT", payment_id, student_id, "qa-alignment-receipt-token"),
            )
            conn.execute(
                "INSERT INTO daily_attendance(student_id,course_id,date,status) "
                "VALUES(?,?,'2026-01-01','Present')", (student_id, tombstone["id"]),
            )
            conn.commit()
            before = alignment.snapshot(conn)
            preserved_before = dict(conn.execute(
                "SELECT * FROM courses WHERE id=?", (tombstone["id"],),
            ).fetchone())
        finally:
            conn.close()

        report_path = self.root / "alignment-report.json"
        with mock.patch.multiple(
            alignment,
            ROOT=self.root,
            DB=self.db_path,
            CENTERS=ROOT / "_mero_export" / "centers.json",
            REPORT=report_path,
        ), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(alignment.main(), None)

        report = json.loads(report_path.read_text(encoding="utf-8"))
        self.assertEqual(report["result"], "PASS")
        self.assertEqual(report["integrity_check"], "ok")
        self.assertEqual(report["active_count"], 28)
        self.assertIn(tombstone["id"], [item["id"] for item in report["preserved_deleted"]])
        conn = self._conn()
        try:
            preserved_after = dict(conn.execute(
                "SELECT * FROM courses WHERE id=?", (tombstone["id"],),
            ).fetchone())
            self.assertEqual(preserved_after, preserved_before)
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM courses WHERE active=1 AND COALESCE(deleted,0)=0"
            ).fetchone()[0], 28)
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM courses WHERE active=1 AND COALESCE(deleted,0)<>0"
            ).fetchone()[0], 0)
            self.assertEqual(conn.execute(
                "SELECT active FROM courses WHERE id=?", (stale_id,),
            ).fetchone()[0], 0)
            replacement = conn.execute(
                "SELECT id,active,deleted FROM courses WHERE name=?", (missing["name"],),
            ).fetchone()
            self.assertIsNotNone(replacement)
            self.assertNotEqual(replacement["id"], missing["id"])
            self.assertEqual((replacement["active"], replacement["deleted"]), (1, 0))
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM courses WHERE name=?", (missing["name"],),
            ).fetchone()[0], 1)
            after = alignment.snapshot(conn)
            self.assertEqual(
                {key: value for key, value in before.items() if key != "courses"},
                {key: value for key, value in after.items() if key != "courses"},
            )
            self.assertEqual(conn.execute(
                "SELECT course_id FROM student_courses WHERE student_id=?", (student_id,),
            ).fetchone()[0], tombstone["id"])
            self.assertEqual(conn.execute(
                "SELECT course_id FROM payments WHERE id=?", (payment_id,),
            ).fetchone()[0], tombstone["id"])
        finally:
            conn.close()

    def test_invoice_renders_stored_package_name_without_notes(self):
        conn = self._conn()
        try:
            student_id = conn.execute(
                "INSERT INTO students(admission_no,name,status) VALUES(?,?,'Active')",
                ("QA-PACKAGE-INVOICE-STUDENT", "QA Package Invoice Student"),
            ).lastrowid
            billing_id = conn.execute(
                """INSERT INTO billing(invoice_no,student_id,amount,total,paid,due,status,
                   package_name,notes,issued_by) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                ("QA-PACKAGE-INVOICE", student_id, 5000, 5000, 1000, 4000, "Partial",
                 "QA Stored Package Name", "QA NOTES SENTINEL", "QA Creator"),
            ).lastrowid
            conn.commit()
        finally:
            conn.close()

        drawn = []
        original_text = invoices._text

        def record_text(draw, xy, text, font, fill="#111111"):
            drawn.append(str(text))
            return original_text(draw, xy, text, font, fill)

        with mock.patch.object(invoices, "_text", record_text):
            result = invoices.render_invoice(billing_id)
        self.assertIn("QA Stored Package Name", drawn)
        self.assertNotIn("Course / training fee", drawn)
        self.assertFalse(any("QA NOTES SENTINEL" in text for text in drawn))
        self.assertEqual(drawn[-1], "Issued by: QA Creator")
        self.assertEqual(result["package_name"], "QA Stored Package Name")
        self.assertTrue(Path(result["png"]).is_file())
        self.assertTrue(Path(result["pdf"]).is_file())

    def _admission_fixture(self, student_id, use_form_fallback=False):
        conn = self._conn()
        try:
            stored = {
                "package_name": "QA Form Fallback Package",
                "admission_amount": 6000,
                "discount_amount": 600,
                "final_amount": 5400,
                "advance_amount": 1200,
                "custom_bill_no": "QA-FALLBACK-BILL",
                "notes": "QA NOTES SENTINEL",
                "description": "QA DESCRIPTION SENTINEL",
            }
            conn.execute(
                """UPDATE students SET father_name='QA Father',phone='9800000000',
                   package_name=?,admission_amount=?,discount_amount=?,
                   final_amount=?,advance_amount=?,custom_bill_no=? WHERE id=?""",
                (
                    None if use_form_fallback else "QA Admission Package",
                    None if use_form_fallback else 5000,
                    None if use_form_fallback else 500,
                    None if use_form_fallback else 4500,
                    None if use_form_fallback else 1000,
                    None if use_form_fallback else "QA-CUSTOM-BILL",
                    student_id,
                ),
            )
            conn.execute(
                "UPDATE admission_forms SET data_json=?,issued_by=? WHERE student_id=?",
                (json.dumps(stored), "QA Creator", student_id),
            )
            conn.commit()
        finally:
            conn.close()
        form = SimpleNamespace(
            app=SimpleNamespace(user={"full_name": "QA Creator", "username": "qa"}),
            student_id=student_id,
            entries={key: FakeEntry() for key in admission_form.FIELD_BOXES},
            check_vars={},
            custom_bill_entry=FakeEntry(),
            photo_path="",
            issued_by="",
            document_data={},
            image=None,
            _make_admission_qr=lambda *args: None,
            _show_admission_qr=lambda *args: None,
        )
        form._values = lambda: admission_form.AdmissionFormWindow._values(form)
        return form

    def test_admission_form_loads_and_renders_office_fields_with_creator_last(self):
        conn = self._conn()
        try:
            student_id = conn.execute(
                "INSERT INTO students(admission_no,name,status) VALUES(?,?,'Active')",
                ("QA-ADMISSION-FIELDS", "QA Admission Fields Student"),
            ).lastrowid
            conn.execute(
                """INSERT INTO admission_forms(student_id,form_no,token,data_json,created_at,updated_at)
                   VALUES(?,?,?,?,?,?)""",
                (student_id, "QA-FORM-FIELDS", "qa-admission-fields-token", "{}",
                 "2026-01-01T00:00:00", "2026-01-01T00:00:00"),
            )
            conn.commit()
        finally:
            conn.close()
        form = self._admission_fixture(student_id)
        admission_form.AdmissionFormWindow._load(form, student_id)
        values = form._values()
        self.assertEqual(values["package_name"], "QA Admission Package")
        self.assertEqual(values["custom_bill_no"], "QA-CUSTOM-BILL")
        self.assertEqual(
            [values[key] for key in admission_form.OFFICE_DATA_FIELDS[1:]],
            [5000, 500, 4500, 1000],
        )
        self.assertNotIn("notes", values)
        self.assertNotIn("description", values)

        from PIL import Image, ImageDraw

        form.image = Image.new("RGB", (admission_form.ORIGINAL_W, admission_form.ORIGINAL_H), "white")
        with mock.patch.object(admission_form.messagebox, "showinfo"), \
                mock.patch.object(admission_form.messagebox, "showerror"):
            self.assertTrue(admission_form.AdmissionFormWindow.save(form))
        conn = self._conn()
        try:
            saved = json.loads(conn.execute(
                "SELECT data_json FROM admission_forms WHERE student_id=?", (student_id,),
            ).fetchone()[0])
        finally:
            conn.close()
        self.assertEqual(saved["package_name"], "QA Admission Package")
        self.assertEqual(saved["advance_amount"], 1000)
        self.assertNotIn("notes", saved)
        self.assertNotIn("description", saved)

        drawn = []
        original_draw = ImageDraw.Draw(Image.new("RGB", (1, 1)))

        class RecordingDraw:
            def __init__(self, image):
                self.draw = original_draw.__class__(image)

            def text(self, xy, text, *args, **kwargs):
                drawn.append(str(text))
                return self.draw.text(xy, text, *args, **kwargs)

            def line(self, *args, **kwargs):
                return self.draw.line(*args, **kwargs)

            def rectangle(self, *args, **kwargs):
                return self.draw.rectangle(*args, **kwargs)

        output = self.root / "qa-admission-fields.png"
        with mock.patch.object(admission_form.ImageDraw, "Draw", RecordingDraw):
            admission_form.AdmissionFormWindow._render_full(form, str(output))
        self.assertTrue(output.is_file())
        rendered = "\n".join(drawn)
        for expected in (
            "Package: QA Admission Package",
            "Custom bill no: QA-CUSTOM-BILL",
            "Amount: Rs. 5,000.00",
            "Discount: Rs. 500.00",
            "Final amount: Rs. 4,500.00",
            "Advance: Rs. 1,000.00",
        ):
            self.assertIn(expected, rendered)
        self.assertEqual(drawn[-1], "Issued by: QA Creator")
        self.assertNotIn("QA NOTES SENTINEL", rendered)
        self.assertNotIn("QA DESCRIPTION SENTINEL", rendered)
        self.assertNotIn("description", rendered.lower())

    def test_admission_form_uses_json_fallback_for_legacy_null_fields(self):
        conn = self._conn()
        try:
            student_id = conn.execute(
                "INSERT INTO students(admission_no,name,status) VALUES(?,?,'Active')",
                ("QA-ADMISSION-FALLBACK", "QA Admission Fallback Student"),
            ).lastrowid
            conn.execute(
                """INSERT INTO admission_forms(student_id,form_no,token,data_json,created_at,updated_at)
                   VALUES(?,?,?,?,?,?)""",
                (student_id, "QA-FORM-FALLBACK", "qa-admission-fallback-token", "{}",
                 "2026-01-01T00:00:00", "2026-01-01T00:00:00"),
            )
            conn.commit()
        finally:
            conn.close()
        form = self._admission_fixture(student_id, use_form_fallback=True)
        admission_form.AdmissionFormWindow._load(form, student_id)
        values = form._values()
        self.assertEqual(values["package_name"], "QA Form Fallback Package")
        self.assertEqual(values["admission_amount"], 6000)
        self.assertEqual(values["discount_amount"], 600)
        self.assertEqual(values["final_amount"], 5400)
        self.assertEqual(values["advance_amount"], 1200)
        self.assertEqual(values["custom_bill_no"], "QA-FALLBACK-BILL")

    def test_public_admission_api_and_html_include_package_and_advance(self):
        conn = self._conn()
        try:
            student_id = conn.execute(
                """INSERT INTO students(admission_no,name,package_name,admission_amount,
                   discount_amount,final_amount,advance_amount,status,issued_by)
                   VALUES(?,?,?,?,?,?,?,'Active','QA Creator')""",
                ("QA-PUBLIC-PACKAGE", "QA Public Package Student", "QA <Package> & Advance",
                 5000, 500, 4500, 1250),
            ).lastrowid
            token = "qa-public-package-token"
            conn.execute(
                """INSERT INTO admission_forms(student_id,form_no,token,data_json,created_at,updated_at)
                   VALUES(?,?,?,?,?,?)""",
                (student_id, "QA-PUBLIC-FORM", token, "{}",
                 "2026-01-01T00:00:00", "2026-01-01T00:00:00"),
            )
            conn.commit()
        finally:
            conn.close()

        response = self.client.get(f"/api/public/admissions/{token}")
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["package_name"], "QA <Package> & Advance")
        self.assertEqual(payload["advance_amount"], 1250)
        self.assertNotIn("data_json", payload)

        page = self.client.get(f"/admissions/{token}")
        self.assertEqual(page.status_code, 200, page.text)
        labels = [html.unescape(value) for value in re.findall(r"<th>(.*?)</th>", page.text)]
        self.assertIn("Package", labels)
        self.assertIn("Advance amount", labels)
        self.assertEqual(labels[-1], "Issued by")
        self.assertLess(labels.index("Package"), labels.index("Amount"))
        self.assertLess(labels.index("Advance amount"), labels.index("Status"))
        self.assertNotIn("Notes", labels)
        self.assertNotIn("Description", labels)
        self.assertIn("QA &lt;Package&gt; &amp; Advance", page.text)

        tampered = self.client.patch(
            f"/api/public/admissions/{token}", json={"package_name": "Tampered", "advance_amount": 1},
        )
        self.assertEqual(tampered.status_code, 422, tampered.text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
