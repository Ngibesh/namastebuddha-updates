"""Isolated API regressions for student, enrollment, and instructor contracts.

All rows, sessions, documents, and databases are synthetic and temporary. The
production ERP database and credentials are never opened.
"""
from __future__ import annotations

import datetime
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

_IMPORT_TEMP = tempfile.TemporaryDirectory(prefix="namaste-api-contracts-import-")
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


class StudentEnrollmentApiContractTests(unittest.TestCase):
    def setUp(self):
        expected_import_db = Path(_IMPORT_TEMP.name).resolve() / "erp.db"
        self.assertEqual(Path(database.DB_PATH).resolve(), expected_import_db)
        self.assertNotEqual(Path(database.DB_PATH).resolve(), (ROOT / "erp.db").resolve())

        self.temp = tempfile.TemporaryDirectory(prefix="namaste-api-contracts-test-")
        self.root = Path(self.temp.name)
        self.old_data_dir = os.environ.get("NAMASTE_BUDDHA_DATA_DIR")
        self.old_database_paths = (database.BASE_DIR, database.DB_PATH)
        self.old_invoice_dir = invoices.INVOICE_DIR
        self.old_receipt_dir = receipts.RECEIPT_DIR
        self.client = None
        self.addCleanup(self._cleanup_fixture)

        os.environ["NAMASTE_BUDDHA_DATA_DIR"] = str(self.root)
        database.BASE_DIR = str(self.root)
        database.DB_PATH = str(self.root / "erp.db")
        invoices.INVOICE_DIR = str(self.root / "invoice")
        receipts.RECEIPT_DIR = str(self.root / "receipts")
        Path(invoices.INVOICE_DIR).mkdir()
        Path(receipts.RECEIPT_DIR).mkdir()
        database.init_db()
        self._seed()
        self.client = TestClient(server.app, base_url="https://erp.example.test")

    def _cleanup_fixture(self):
        if self.client is not None:
            self.client.close()
            self.client = None
        database.BASE_DIR, database.DB_PATH = self.old_database_paths
        invoices.INVOICE_DIR = self.old_invoice_dir
        receipts.RECEIPT_DIR = self.old_receipt_dir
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

    def _seed(self):
        self.tokens = {}
        accounts = (
            ("contract-staff", "Receptionist", {
                "admissions": True, "students": True, "enrollments": True,
            }),
            ("ref-students", "Receptionist", {"students": True}),
            ("ref-admissions", "Receptionist", {"admissions": True}),
            ("ref-enrollments", "Receptionist", {"enrollments": True}),
            ("ref-schedule", "Instructor", {"schedule": True}),
            ("ref-attendance", "Instructor", {"attendance": True}),
            ("ref-instructors", "Instructor", {"instructors": True}),
            ("ref-denied", "Accountant", {"payments": True}),
        )
        conn = self._conn()
        try:
            for username, role, permissions in accounts:
                cursor = conn.execute(
                    """INSERT INTO users(username,password,full_name,role,active,permissions)
                       VALUES(?,?,?,?,1,?)""",
                    (username, "fixture-only", username, role, json.dumps(permissions)),
                )
                token = username + "-token"
                conn.execute(
                    "INSERT INTO api_sessions(token_hash,user_id,created_at,expires_at) "
                    "VALUES(?,?,?,?)",
                    (server._hash_token(token), cursor.lastrowid,
                     "2026-01-01T00:00:00", "2999-01-01T00:00:00"),
                )
                self.tokens[username] = token

            self.instructor_ids = []
            for name, status in (
                ("Zulu Instructor", "Active"),
                ("Alpha Instructor", "Active"),
                ("Hidden Instructor", "Inactive"),
            ):
                cursor = conn.execute(
                    """INSERT INTO instructors(name,license_no,phone,salary,address,email,status)
                       VALUES(?,?,?,?,?,?,?)""",
                    (name, "PRIVATE-LICENSE-" + name, "9800000099", 123456.75,
                     "PRIVATE-ADDRESS-" + name, "private-" + name + "@example.test", status),
                )
                self.instructor_ids.append(cursor.lastrowid)

            self.course_spec = database.find_mero_package("Car - 7 days")
            self.other_course_spec = database.find_mero_package("Car - 30 days")
            self.assertIsNotNone(self.course_spec)
            self.assertIsNotNone(self.other_course_spec)
            self.course = conn.execute(
                "SELECT id,name,type,duration_days,fee,active,deleted FROM courses WHERE name=?",
                (self.course_spec["name"],),
            ).fetchone()
            self.other_course = conn.execute(
                "SELECT id,name,type,duration_days,fee,active,deleted FROM courses WHERE name=?",
                (self.other_course_spec["name"],),
            ).fetchone()
            self.assertIsNotNone(self.course)
            self.assertIsNotNone(self.other_course)
            for row, spec in ((self.course, self.course_spec),
                              (self.other_course, self.other_course_spec)):
                self.assertEqual(
                    (row["type"], row["duration_days"], row["fee"],
                     row["active"], row["deleted"]),
                    (spec["type"], spec["duration_days"], spec["fee"], 1, 0),
                )
            self.course_id = self.course["id"]
            self.other_course_id = self.other_course["id"]

            self.custom_course_id = conn.execute(
                """INSERT INTO courses(name,type,duration_days,fee,active,deleted)
                   VALUES(?,?,?,?,1,0)""",
                ("QA Custom API Package", "QA", 11, 111),
            ).lastrowid
            self.deleted_course = conn.execute(
                "SELECT id,name FROM courses WHERE name=?",
                (database.find_mero_package("Bike - 1 days")["name"],),
            ).fetchone()
            self.assertIsNotNone(self.deleted_course)
            conn.execute(
                "UPDATE courses SET active=0,deleted=1,issued_by='QA deletion' WHERE id=?",
                (self.deleted_course["id"],),
            )
            conn.commit()
        finally:
            conn.close()

    def _headers(self, account="contract-staff"):
        return {"Authorization": "Bearer " + self.tokens[account]}

    def _student_payload(self, **changes):
        payload = {
            "admission_no": "",
            "name": "Contract Student",
            "phone": "9800000001",
            "package_name": self.course["name"],
            "course_id": self.course_id,
            "admission_amount": 0,
            "discount_amount": 0,
            "final_amount": 0.01,
            "advance_amount": 0,
            "admission_date": "2026-11-17",
            "instructor_id": None,
            "notes": "",
        }
        payload.update(changes)
        return payload

    def _create_student(self, **changes):
        response = self.client.post(
            "/api/students", headers=self._headers(), json=self._student_payload(**changes),
        )
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def _student_row(self, student_id):
        conn = self._conn()
        try:
            return dict(conn.execute(
                "SELECT * FROM students WHERE id=?", (student_id,),
            ).fetchone())
        finally:
            conn.close()

    def _enrollment_row(self, enrollment_id):
        conn = self._conn()
        try:
            return dict(conn.execute(
                "SELECT * FROM student_courses WHERE id=?", (enrollment_id,),
            ).fetchone())
        finally:
            conn.close()

    def _active_enrollment(self, student_id):
        conn = self._conn()
        try:
            row = conn.execute(
                "SELECT * FROM student_courses WHERE student_id=? AND status='Active' "
                "ORDER BY id LIMIT 1",
                (student_id,),
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def _student_count(self):
        conn = self._conn()
        try:
            return conn.execute("SELECT COUNT(*) FROM students").fetchone()[0]
        finally:
            conn.close()

    @staticmethod
    def _end_date(start_date, duration_days):
        return (datetime.date.fromisoformat(start_date) +
                datetime.timedelta(days=duration_days)).isoformat()

    def _insert_historical_student(self, course_id, package_name, fee, discount, deposit):
        total = max(0.0, fee - discount)
        conn = self._conn()
        try:
            admission_no = "HIST-" + secrets.token_hex(4).upper()
            student_id = conn.execute(
                """INSERT INTO students(admission_no,name,phone,status,package_name,
                   admission_amount,discount_amount,final_amount,advance_amount,admission_date,
                   instructor_id,notes) VALUES(?,?,?,'Active',?,?,?,?,0,?,?,?)""",
                (admission_no, "Historical Contract Student", "9800000002", package_name,
                 fee, discount, total, "2026-01-01", self.instructor_ids[0], "before"),
            ).lastrowid
            enrollment_id = conn.execute(
                """INSERT INTO student_courses(student_id,course_id,start_date,end_date,status,
                   fee,discount,total_fee,deposit,balance) VALUES(?,?,?,?, 'Active',?,?,?,?,?)""",
                (student_id, course_id, "2026-01-01", "2026-01-12", fee, discount,
                 total, deposit, max(0.0, total - deposit)),
            ).lastrowid
            conn.commit()
            return student_id, enrollment_id
        finally:
            conn.close()

    def test_create_and_patch_accept_admission_date_instructor_and_notes(self):
        created = self._create_student(
            admission_date="2026-02-28", instructor_id=self.instructor_ids[0],
            notes="  Intake notes  ",
        )
        student_id = created["id"]
        detail = self.client.get(f"/api/students/{student_id}", headers=self._headers())
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(
            (detail.json()["admission_date"], detail.json()["instructor_id"],
             detail.json()["instructor_name"], detail.json()["notes"]),
            ("2026-02-28", self.instructor_ids[0], "Zulu Instructor", "Intake notes"),
        )
        enrollment = self._active_enrollment(student_id)
        self.assertEqual(
            (enrollment["start_date"], enrollment["end_date"]),
            ("2026-02-28", self._end_date("2026-02-28", self.course["duration_days"])),
        )

        patched = self.client.patch(
            f"/api/students/{student_id}", headers=self._headers(),
            json={"admission_date": "2026-03-01", "instructor_id": self.instructor_ids[1],
                  "notes": "  Follow-up notes  "},
        )
        self.assertEqual(patched.status_code, 200, patched.text)
        detail = self.client.get(f"/api/students/{student_id}", headers=self._headers())
        self.assertEqual(
            (detail.json()["admission_date"], detail.json()["instructor_id"],
             detail.json()["instructor_name"], detail.json()["notes"]),
            ("2026-03-01", self.instructor_ids[1], "Alpha Instructor", "Follow-up notes"),
        )
        enrollment = self._active_enrollment(student_id)
        self.assertEqual(
            (enrollment["start_date"], enrollment["end_date"]),
            ("2026-03-01", self._end_date("2026-03-01", self.course["duration_days"])),
        )

    def test_invalid_admission_date_is_rejected_on_create_and_patch(self):
        student_id = self._create_student()["id"]
        before_student = self._student_row(student_id)
        before_enrollment = self._active_enrollment(student_id)
        before_count = self._student_count()
        for value in ("2026-02-30", "not-a-date"):
            with self.subTest(value=value, operation="create"):
                response = self.client.post(
                    "/api/students", headers=self._headers(),
                    json=self._student_payload(admission_date=value),
                )
                self.assertEqual(response.status_code, 400, response.text)
                self.assertEqual(self._student_count(), before_count)
            with self.subTest(value=value, operation="patch"):
                response = self.client.patch(
                    f"/api/students/{student_id}", headers=self._headers(),
                    json={"admission_date": value},
                )
                self.assertEqual(response.status_code, 400, response.text)
                self.assertEqual(self._student_row(student_id), before_student)
                self.assertEqual(self._active_enrollment(student_id), before_enrollment)

    def test_nonexistent_instructor_is_rejected_on_create_and_patch(self):
        missing_id = max(self.instructor_ids) + 1000
        before_count = self._student_count()
        created = self.client.post(
            "/api/students", headers=self._headers(),
            json=self._student_payload(instructor_id=missing_id),
        )
        self.assertEqual(created.status_code, 400, created.text)
        self.assertEqual(created.json()["detail"], "Instructor not found")
        self.assertEqual(self._student_count(), before_count)

        student_id = self._create_student(instructor_id=self.instructor_ids[0])["id"]
        before_student = self._student_row(student_id)
        before_enrollment = self._active_enrollment(student_id)
        patched = self.client.patch(
            f"/api/students/{student_id}", headers=self._headers(),
            json={"instructor_id": missing_id},
        )
        self.assertEqual(patched.status_code, 400, patched.text)
        self.assertEqual(patched.json()["detail"], "Instructor not found")
        self.assertEqual(self._student_row(student_id), before_student)
        self.assertEqual(self._active_enrollment(student_id), before_enrollment)

    def test_notes_accept_2000_characters_and_reject_longer_values(self):
        accepted = "n" * 2000
        student_id = self._create_student(notes=accepted)["id"]
        self.assertEqual(self._student_row(student_id)["notes"], accepted)
        patched = self.client.patch(
            f"/api/students/{student_id}", headers=self._headers(),
            json={"notes": "p" * 2000},
        )
        self.assertEqual(patched.status_code, 200, patched.text)
        self.assertEqual(self._student_row(student_id)["notes"], "p" * 2000)

        before_count = self._student_count()
        created = self.client.post(
            "/api/students", headers=self._headers(),
            json=self._student_payload(notes="n" * 2001),
        )
        self.assertEqual(created.status_code, 422, created.text)
        self.assertEqual(self._student_count(), before_count)
        before_student = self._student_row(student_id)
        patched = self.client.patch(
            f"/api/students/{student_id}", headers=self._headers(),
            json={"notes": "p" * 2001},
        )
        self.assertEqual(patched.status_code, 422, patched.text)
        self.assertEqual(self._student_row(student_id), before_student)

    def test_zero_instructor_and_null_notes_clear_existing_values(self):
        student_id = self._create_student(
            instructor_id=self.instructor_ids[0], notes="Notes to clear",
        )["id"]
        response = self.client.patch(
            f"/api/students/{student_id}", headers=self._headers(),
            json={"instructor_id": 0, "notes": None},
        )
        self.assertEqual(response.status_code, 200, response.text)
        detail = self.client.get(f"/api/students/{student_id}", headers=self._headers())
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertIsNone(detail.json()["instructor_id"])
        self.assertIsNone(detail.json()["instructor_name"])
        self.assertEqual(detail.json()["notes"], "")
        stored = self._student_row(student_id)
        self.assertIsNone(stored["instructor_id"])
        self.assertEqual(stored["notes"], "")

    def test_client_final_amount_is_ignored_and_recomputed(self):
        created = self._create_student(
            admission_amount=5000, discount_amount=500, final_amount=0.01,
        )
        student_id = created["id"]
        self.assertEqual(created["final_amount"], 4500)
        enrollment = self._active_enrollment(student_id)
        self.assertEqual(
            (enrollment["fee"], enrollment["discount"], enrollment["total_fee"]),
            (5000, 500, 4500),
        )
        for payload in (
            {"admission_amount": 6000, "discount_amount": 1000, "final_amount": 1},
            {"final_amount": 0.01},
        ):
            with self.subTest(payload=payload):
                response = self.client.patch(
                    f"/api/students/{student_id}", headers=self._headers(), json=payload,
                )
                self.assertEqual(response.status_code, 200, response.text)
                student = self._student_row(student_id)
                enrollment = self._active_enrollment(student_id)
                self.assertEqual(student["final_amount"], 5000)
                self.assertEqual(enrollment["total_fee"], 5000)
        student = self._student_row(student_id)
        enrollment = self._active_enrollment(student_id)
        self.assertEqual(
            (student["admission_amount"], student["discount_amount"]), (6000, 1000),
        )
        self.assertEqual(
            (enrollment["fee"], enrollment["discount"], enrollment["total_fee"]),
            (6000, 1000, 5000),
        )

    def test_student_create_and_patch_reject_deleted_and_custom_packages(self):
        invalid_packages = (
            {"course_id": self.custom_course_id, "package_name": ""},
            {"course_id": self.deleted_course["id"], "package_name": ""},
            {"course_id": None, "package_name": "QA Custom API Package"},
            {"course_id": None, "package_name": self.deleted_course["name"]},
        )
        before_count = self._student_count()
        for changes in invalid_packages:
            with self.subTest(operation="create", changes=changes):
                response = self.client.post(
                    "/api/students", headers=self._headers(),
                    json=self._student_payload(**changes),
                )
                self.assertEqual(response.status_code, 400, response.text)
                self.assertEqual(self._student_count(), before_count)

        student_id = self._create_student()["id"]
        before_student = self._student_row(student_id)
        before_enrollment = self._active_enrollment(student_id)
        for changes in invalid_packages:
            with self.subTest(operation="patch", changes=changes):
                response = self.client.patch(
                    f"/api/students/{student_id}", headers=self._headers(), json=changes,
                )
                self.assertEqual(response.status_code, 400, response.text)
                self.assertEqual(self._student_row(student_id), before_student)
                self.assertEqual(self._active_enrollment(student_id), before_enrollment)

    def test_invalid_course_id_is_not_masked_by_valid_package_name_on_create(self):
        for course_id in (self.custom_course_id, self.deleted_course["id"]):
            with self.subTest(course_id=course_id):
                before_count = self._student_count()
                response = self.client.post(
                    "/api/students", headers=self._headers(),
                    json=self._student_payload(course_id=course_id),
                )
                self.assertEqual(response.status_code, 400, response.text)
                self.assertEqual(self._student_count(), before_count)

    def test_unchanged_historical_package_and_fee_are_preserved(self):
        cases = (
            (self.custom_course_id, "QA Custom API Package", 111, 11, 25),
            (self.course_id, self.course["name"], 4321, 0, 500),
        )
        for course_id, package_name, fee, discount, deposit in cases:
            with self.subTest(package_name=package_name):
                student_id, enrollment_id = self._insert_historical_student(
                    course_id, package_name, fee, discount, deposit,
                )
                before_student = self._student_row(student_id)
                before_enrollment = self._enrollment_row(enrollment_id)
                response = self.client.patch(
                    f"/api/students/{student_id}", headers=self._headers(),
                    json={"package_name": package_name, "notes": "Historical note"},
                )
                self.assertEqual(response.status_code, 200, response.text)
                after_student = self._student_row(student_id)
                for field in ("package_name", "admission_amount", "discount_amount",
                              "final_amount", "advance_amount"):
                    self.assertEqual(after_student[field], before_student[field])
                self.assertEqual(after_student["notes"], "Historical note")
                self.assertEqual(self._enrollment_row(enrollment_id), before_enrollment)

    def test_student_package_change_adopts_new_catalogue_fee_and_duration(self):
        student_id = self._create_student()["id"]
        response = self.client.patch(
            f"/api/students/{student_id}", headers=self._headers(),
            json={"course_id": self.other_course_id},
        )
        self.assertEqual(response.status_code, 200, response.text)
        student = self._student_row(student_id)
        enrollment = self._active_enrollment(student_id)
        self.assertEqual(student["package_name"], self.other_course["name"])
        self.assertEqual(
            (student["admission_amount"], student["final_amount"]),
            (self.other_course["fee"], self.other_course["fee"]),
        )
        self.assertEqual(enrollment["course_id"], self.other_course_id)
        self.assertEqual(
            (enrollment["fee"], enrollment["total_fee"]),
            (self.other_course["fee"], self.other_course["fee"]),
        )
        self.assertEqual(
            (enrollment["start_date"], enrollment["end_date"]),
            (student["admission_date"], self._end_date(
                student["admission_date"], self.other_course["duration_days"],
            )),
        )

    def test_student_package_change_preserves_negotiated_historical_fee(self):
        student_id, enrollment_id = self._insert_historical_student(
            self.course_id, self.course["name"], 4321, 0, 500,
        )
        response = self.client.patch(
            f"/api/students/{student_id}", headers=self._headers(),
            json={"course_id": self.other_course_id},
        )
        self.assertEqual(response.status_code, 200, response.text)
        student = self._student_row(student_id)
        enrollment = self._enrollment_row(enrollment_id)
        self.assertEqual(student["package_name"], self.other_course["name"])
        self.assertEqual((student["admission_amount"], student["final_amount"]), (4321, 4321))
        self.assertEqual(enrollment["course_id"], self.other_course_id)
        self.assertEqual((enrollment["fee"], enrollment["total_fee"]), (4321, 4321))
        self.assertEqual((enrollment["deposit"], enrollment["balance"]), (500, 3821))

    def test_admission_date_only_patch_synchronizes_only_active_enrollment(self):
        student_id = self._create_student()["id"]
        active_id = self._active_enrollment(student_id)["id"]
        conn = self._conn()
        try:
            conn.execute(
                "UPDATE student_courses SET end_date='2099-12-31' WHERE id=?", (active_id,),
            )
            completed_id = conn.execute(
                """INSERT INTO student_courses(student_id,course_id,start_date,end_date,status,
                   fee,discount,total_fee,deposit,balance) VALUES(?,?,?,?, 'Completed',1,0,1,0,1)""",
                (student_id, self.course_id, "2025-01-01", "2025-01-08"),
            ).lastrowid
            conn.commit()
        finally:
            conn.close()
        before_completed = self._enrollment_row(completed_id)
        response = self.client.patch(
            f"/api/students/{student_id}", headers=self._headers(),
            json={"admission_date": "2027-01-02"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        active = self._enrollment_row(active_id)
        self.assertEqual(active["course_id"], self.course_id)
        self.assertEqual(
            (active["start_date"], active["end_date"]),
            ("2027-01-02", self._end_date("2027-01-02", self.course["duration_days"])),
        )
        self.assertEqual(self._enrollment_row(completed_id), before_completed)

    def test_enrollment_course_patch_fee_and_end_date_behavior(self):
        student_id = self._create_student(course_id=None, package_name="")["id"]
        created = self.client.post(
            "/api/enrollments", headers=self._headers(),
            json={"student_id": student_id, "course_id": self.course_id,
                  "start_date": "2026-01-01", "end_date": "", "discount": 500,
                  "deposit": 100},
        )
        self.assertEqual(created.status_code, 201, created.text)
        enrollment_id = created.json()["id"]
        enrollment = self._enrollment_row(enrollment_id)
        self.assertEqual(
            (enrollment["fee"], enrollment["total_fee"], enrollment["balance"],
             enrollment["end_date"]),
            (5000, 4500, 4400, "2026-01-08"),
        )

        # Omitting end_date retains the stored date; an explicitly blank date
        # asks the server to derive it from the selected package duration.
        changed = self.client.patch(
            f"/api/enrollments/{enrollment_id}", headers=self._headers(),
            json={"course_id": self.other_course_id},
        )
        self.assertEqual(changed.status_code, 200, changed.text)
        enrollment = self._enrollment_row(enrollment_id)
        self.assertEqual(enrollment["course_id"], self.other_course_id)
        self.assertEqual(
            (enrollment["fee"], enrollment["total_fee"], enrollment["balance"],
             enrollment["end_date"]),
            (19500, 19000, 18900, "2026-01-08"),
        )

        derived = self.client.patch(
            f"/api/enrollments/{enrollment_id}", headers=self._headers(),
            json={"course_id": self.course_id, "end_date": ""},
        )
        self.assertEqual(derived.status_code, 200, derived.text)
        enrollment = self._enrollment_row(enrollment_id)
        self.assertEqual(enrollment["end_date"], "2026-01-08")
        self.assertEqual((enrollment["fee"], enrollment["total_fee"]), (5000, 4500))

        explicit = self.client.patch(
            f"/api/enrollments/{enrollment_id}", headers=self._headers(),
            json={"course_id": self.other_course_id, "end_date": "2026-03-01"},
        )
        self.assertEqual(explicit.status_code, 200, explicit.text)
        enrollment = self._enrollment_row(enrollment_id)
        self.assertEqual(enrollment["end_date"], "2026-03-01")
        self.assertEqual(enrollment["fee"], 19500)

        before = self._enrollment_row(enrollment_id)
        invalid = self.client.patch(
            f"/api/enrollments/{enrollment_id}", headers=self._headers(),
            json={"start_date": "2026-04-01", "end_date": "2026-03-31"},
        )
        self.assertEqual(invalid.status_code, 400, invalid.text)
        self.assertEqual(self._enrollment_row(enrollment_id), before)

    def test_enrollment_create_and_patch_reject_deleted_and_custom_packages(self):
        student_id = self._create_student(course_id=None, package_name="")["id"]
        created = self.client.post(
            "/api/enrollments", headers=self._headers(),
            json={"student_id": student_id, "course_id": self.course_id,
                  "start_date": "2026-01-01"},
        )
        self.assertEqual(created.status_code, 201, created.text)
        enrollment_id = created.json()["id"]
        before = self._enrollment_row(enrollment_id)
        for course_id in (self.custom_course_id, self.deleted_course["id"]):
            with self.subTest(operation="patch", course_id=course_id):
                response = self.client.patch(
                    f"/api/enrollments/{enrollment_id}", headers=self._headers(),
                    json={"course_id": course_id},
                )
                self.assertEqual(response.status_code, 400, response.text)
                self.assertEqual(self._enrollment_row(enrollment_id), before)
        conn = self._conn()
        try:
            before_count = conn.execute("SELECT COUNT(*) FROM student_courses").fetchone()[0]
        finally:
            conn.close()
        for course_id in (self.custom_course_id, self.deleted_course["id"]):
            with self.subTest(operation="create", course_id=course_id):
                response = self.client.post(
                    "/api/enrollments", headers=self._headers(),
                    json={"student_id": student_id, "course_id": course_id,
                          "start_date": "2026-01-01"},
                )
                self.assertEqual(response.status_code, 400, response.text)
                conn = self._conn()
                try:
                    self.assertEqual(
                        conn.execute("SELECT COUNT(*) FROM student_courses").fetchone()[0],
                        before_count,
                    )
                finally:
                    conn.close()

    def test_instructor_references_accept_each_minimal_permission(self):
        expected = {
            "instructors": [
                {"id": self.instructor_ids[1], "name": "Alpha Instructor"},
                {"id": self.instructor_ids[0], "name": "Zulu Instructor"},
            ],
        }
        for account in ("ref-students", "ref-admissions", "ref-enrollments",
                        "ref-schedule", "ref-attendance", "ref-instructors"):
            with self.subTest(account=account):
                response = self.client.get(
                    "/api/references/instructors", headers=self._headers(account),
                )
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json(), expected)
        denied = self.client.get(
            "/api/references/instructors", headers=self._headers("ref-denied"),
        )
        self.assertEqual(denied.status_code, 403, denied.text)
        unauthenticated = self.client.get("/api/references/instructors")
        self.assertEqual(unauthenticated.status_code, 401, unauthenticated.text)

    def test_instructor_references_expose_only_active_id_and_name(self):
        response = self.client.get(
            "/api/references/instructors", headers=self._headers("ref-students"),
        )
        self.assertEqual(response.status_code, 200, response.text)
        instructors = response.json()["instructors"]
        self.assertEqual(
            instructors,
            [{"id": self.instructor_ids[1], "name": "Alpha Instructor"},
             {"id": self.instructor_ids[0], "name": "Zulu Instructor"}],
        )
        for instructor in instructors:
            self.assertEqual(set(instructor), {"id", "name"})
        for private_value in (
            "Hidden Instructor", "PRIVATE-LICENSE", "PRIVATE-ADDRESS", "9800000099",
            "123456.75", "@example.test", "Inactive",
        ):
            self.assertNotIn(private_value, response.text)
        for field in ("license_no", "phone", "salary", "address", "email", "status"):
            self.assertNotIn(field, response.text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
