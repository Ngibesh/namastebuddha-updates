"""Isolated regression checks for receipt QR admission redirects."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class ReceiptAdmissionRedirectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._temp_dir = tempfile.TemporaryDirectory(prefix="namaste-receipt-admission-")
        cls._previous_data_dir = os.environ.get("NAMASTE_BUDDHA_DATA_DIR")
        os.environ["NAMASTE_BUDDHA_DATA_DIR"] = cls._temp_dir.name
        try:
            import database

            expected_db = Path(cls._temp_dir.name).resolve() / "erp.db"
            cls._previous_database_path = database.DB_PATH
            database.DB_PATH = str(expected_db)

            import receipts
            cls._previous_receipt_paths = (receipts.DB_PATH, receipts.APP_DIR, receipts.RECEIPT_DIR)
            receipts.DB_PATH = str(expected_db)
            receipts.APP_DIR = cls._temp_dir.name
            receipts.RECEIPT_DIR = os.path.join(cls._temp_dir.name, "receipts")
            os.makedirs(receipts.RECEIPT_DIR, exist_ok=True)
            if Path(database.DB_PATH).resolve() != expected_db:
                raise RuntimeError("Refusing to run receipt tests outside the temporary data directory")
            import server
            from fastapi.testclient import TestClient

            database.init_db()
            conn = database.get_db()
            try:
                student_id = conn.execute(
                    "INSERT INTO students(admission_no,name,status) VALUES(?,?,'Active')",
                    ("QA-RECEIPT-ADMISSION", "QA Receipt Admission Student"),
                ).lastrowid
                no_form_student_id = conn.execute(
                    "INSERT INTO students(admission_no,name,status) VALUES(?,?,'Active')",
                    ("QA-RECEIPT-NO-FORM", "QA Receipt Without Form Student"),
                ).lastrowid
                payment_id = conn.execute(
                    """INSERT INTO payments(student_id,amount,date,method,balance_before,balance_after,
                                            receipt_no,status,issued_by)
                       VALUES(?,?,?,?,?,?,?,'Posted',?)""",
                    (student_id, 1250.50, "2026-11-20", "Cash", 2000.00, 750.25,
                     "QA-RECEIPT-ADMISSION", "QA Cashier"),
                ).lastrowid
                no_form_payment_id = conn.execute(
                    """INSERT INTO payments(student_id,amount,date,method,balance_before,balance_after,
                                            receipt_no,status,issued_by)
                       VALUES(?,?,?,?,?,?,?,'Posted',?)""",
                    (no_form_student_id, 500.00, "2026-11-20", "Cash", 500.00, 0.00,
                     "QA-RECEIPT-NO-FORM", "QA Cashier"),
                ).lastrowid
                conn.execute(
                    "INSERT INTO receipts(receipt_no,payment_id,student_id,token,amount_minor) VALUES(?,?,?,?,?)",
                    ("QA-RECEIPT-ADMISSION", payment_id, student_id,
                     "receipt-with-admission-token", 1000),
                )
                conn.execute(
                    "INSERT INTO receipts(receipt_no,payment_id,student_id,token,amount_minor) VALUES(?,?,?,?,?)",
                    ("QA-RECEIPT-NO-FORM", no_form_payment_id, no_form_student_id,
                     "receipt-without-admission-token", 1000),
                )
                conn.execute(
                    """INSERT INTO admission_forms(student_id,form_no,token,created_at,updated_at)
                       VALUES(?,?,?,?,?)""",
                    (student_id, "QA-FORM-OLD", "admission-old-token",
                     "2026-01-01T09:00:00", "2026-01-01T09:00:00"),
                )
                conn.execute(
                    """INSERT INTO admission_forms(student_id,form_no,token,created_at,updated_at)
                       VALUES(?,?,?,?,?)""",
                    (student_id, "QA-FORM-LATEST", "admission-latest-token",
                     "2026-02-01T09:00:00", "2026-02-01T09:00:00"),
                )
                html_student_id = conn.execute(
                    "INSERT INTO students(admission_no,name,status) VALUES(?,?,'Active')",
                    ("QA-ADMISSION-HTML", "QA <script>alert('x')</script> & Student"),
                ).lastrowid
                conn.execute(
                    """INSERT INTO admission_forms(student_id,form_no,token,created_at,updated_at)
                       VALUES(?,?,?,?,?)""",
                    (html_student_id, "QA-FORM-HTML", "admission-html-token",
                     "2026-03-01T09:00:00", "2026-03-01T09:00:00"),
                )
                conn.commit()
            finally:
                conn.close()

            cls.database = database
            cls.receipts = receipts
            cls.server = server
            cls.client = TestClient(server.app)
            cls.payment_id = payment_id
        except BaseException:
            if hasattr(cls, "_previous_database_path"):
                database.DB_PATH = cls._previous_database_path
            if hasattr(cls, "_previous_receipt_paths"):
                receipts.DB_PATH, receipts.APP_DIR, receipts.RECEIPT_DIR = cls._previous_receipt_paths
            if cls._previous_data_dir is None:
                os.environ.pop("NAMASTE_BUDDHA_DATA_DIR", None)
            else:
                os.environ["NAMASTE_BUDDHA_DATA_DIR"] = cls._previous_data_dir
            cls._temp_dir.cleanup()
            raise

    @classmethod
    def tearDownClass(cls):
        try:
            cls.client.close()
        finally:
            cls.database.DB_PATH = cls._previous_database_path
            cls.receipts.DB_PATH, cls.receipts.APP_DIR, cls.receipts.RECEIPT_DIR = cls._previous_receipt_paths
            if cls._previous_data_dir is None:
                os.environ.pop("NAMASTE_BUDDHA_DATA_DIR", None)
            else:
                os.environ["NAMASTE_BUDDHA_DATA_DIR"] = cls._previous_data_dir
            cls._temp_dir.cleanup()

    def test_valid_receipt_redirects_to_latest_admission(self):
        response = self.client.get(
            "/receipts/receipt-with-admission-token/admission",
            follow_redirects=False,
        )
        self.assertEqual(response.status_code, 307)
        self.assertEqual(response.headers["location"], "/admissions/admission-latest-token")

    def test_receipt_without_admission_creates_and_redirects_to_form(self):
        response = self.client.get(
            "/receipts/receipt-without-admission-token/admission",
            follow_redirects=False,
        )
        self.assertEqual(response.status_code, 307, response.text)
        location = response.headers["location"]
        self.assertTrue(location.startswith("/admissions/"), location)
        form_token = location.rsplit("/", 1)[-1]
        admission = self.client.get("/api/public/admissions/" + form_token)
        self.assertEqual(admission.status_code, 200, admission.text)
        self.assertEqual(admission.json()["name"], "QA Receipt Without Form Student")
        conn = self.database.get_db()
        try:
            stored = conn.execute(
                "SELECT COUNT(*) FROM admission_forms WHERE token=?", (form_token,)
            ).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(stored, 1)

    def test_invalid_receipt_token_returns_404(self):
        response = self.client.get(
            "/receipts/missing-receipt-token/admission",
            follow_redirects=False,
        )
        self.assertEqual(response.status_code, 404)
        self.assertNotIn("location", response.headers)

    def test_public_admission_get_uses_form_token_without_auth(self):
        response = self.client.get("/api/public/admissions/admission-latest-token")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["name"], "QA Receipt Admission Student")
        self.assertEqual(payload["form_no"], "QA-FORM-LATEST")
        self.assertNotIn("data_json", payload)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.headers["referrer-policy"], "no-referrer")

    def test_public_admission_patch_persists_contact_fields_and_audit(self):
        payload = {
            "father_name": "QA Father",
            "mother_name": "QA Mother",
            "phone": "9812-345-678",
            "email": "parent@example.test",
            "address": "Kathmandu",
            "temporary_address": "Lalitpur",
            "guardian": "QA Guardian",
            "emergency_contact": "9800000000",
            "dob": "2000-02-29",
            "blood_group": "O+",
            "citizenship": "Nepali",
            "license_category": "A",
            "medical_notes": "QA medical information",
        }
        response = self.client.patch(
            "/api/public/admissions/admission-latest-token", json=payload,
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["fields"]["phone"], "9812345678")
        conn = self.database.get_db()
        try:
            student = conn.execute(
                "SELECT * FROM students WHERE admission_no='QA-RECEIPT-ADMISSION'"
            ).fetchone()
            form = conn.execute(
                "SELECT data_json FROM admission_forms WHERE token='admission-latest-token'"
            ).fetchone()
            audit = conn.execute(
                "SELECT action,details FROM audit_log WHERE user='Public admission form' "
                "ORDER BY id DESC LIMIT 1"
            ).fetchone()
        finally:
            conn.close()
        self.assertEqual(student["father_name"], "QA Father")
        self.assertEqual(student["phone"], "9812345678")
        self.assertEqual(student["dob"], "2000-02-29")
        stored = json.loads(form["data_json"])
        self.assertEqual(stored["email"], "parent@example.test")
        self.assertIn("public_updated_at", stored)
        self.assertEqual(audit["action"], "Updated contact details")
        self.assertIn(f"student_id={student['id']}", audit["details"])

    def test_public_admission_patch_rejects_financial_tampering(self):
        conn = self.database.get_db()
        try:
            before = conn.execute(
                "SELECT package_name,status,admission_no,final_amount,issued_by "
                "FROM students WHERE admission_no='QA-RECEIPT-ADMISSION'"
            ).fetchone()
        finally:
            conn.close()
        response = self.client.patch(
            "/api/public/admissions/admission-latest-token",
            json={"final_amount": 1, "package_name": "Tampered", "status": "Deleted",
                  "admission_no": "TAMPERED", "issued_by": "Tester"},
        )
        self.assertEqual(response.status_code, 422, response.text)
        conn = self.database.get_db()
        try:
            after = conn.execute(
                "SELECT package_name,status,admission_no,final_amount,issued_by "
                "FROM students WHERE admission_no='QA-RECEIPT-ADMISSION'"
            ).fetchone()
        finally:
            conn.close()
        self.assertEqual(dict(after), dict(before))

    def test_public_admission_patch_validates_contact_fields_atomically(self):
        invalid_payloads = (
            {"phone": "123"},
            {"emergency_contact": "abcdefghij"},
            {"dob": "2000-02-30"},
            {"dob": "2999-01-01"},
            {"email": "not-an-email"},
            {"father_name": "x" * 101},
            {"address": "QA valid address", "phone": "123"},
        )
        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                response = self.client.patch(
                    "/api/public/admissions/admission-latest-token", json=payload,
                )
                self.assertEqual(response.status_code, 400, response.text)
        conn = self.database.get_db()
        try:
            row = conn.execute(
                "SELECT address,phone FROM students WHERE admission_no='QA-RECEIPT-ADMISSION'"
            ).fetchone()
        finally:
            conn.close()
        self.assertNotEqual(row["address"], "QA valid address")
        self.assertEqual(row["phone"], "9812345678")

    def test_public_admission_rejects_invalid_token_and_empty_patch(self):
        self.assertEqual(
            self.client.get("/api/public/admissions/missing-token").status_code, 404,
        )
        self.assertEqual(
            self.client.patch(
                "/api/public/admissions/missing-token", json={"phone": "9812345678"},
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.patch(
                "/api/public/admissions/admission-latest-token", json={},
            ).status_code,
            400,
        )

    def test_public_admission_page_escapes_values_and_renders_save_form(self):
        response = self.client.get("/admissions/admission-html-token")
        self.assertEqual(response.status_code, 200)
        page = response.text
        self.assertIn("QA &lt;script&gt;alert(&#x27;x&#x27;)&lt;/script&gt; &amp; Student", page)
        self.assertNotIn("QA <script>alert('x')</script>", page)
        self.assertIn('id="public-admission-form"', page)
        self.assertIn('id="admission-save"', page)
        self.assertIn("fetch(\"/api/public/admissions/admission-html-token\"", page)
        self.assertIn("method:'PATCH'", page)
        self.assertNotIn("<th>Notes</th>", page)
        self.assertNotIn("<th>Description</th>", page)
        self.assertLess(page.index("<th>Status</th>"), page.index("<th>Issued by</th>"))
        self.assertIn("</table>", page[page.index("<th>Issued by</th>"):])

    def _decode_qr(self, content):
        import cv2
        import numpy as np

        image = cv2.imdecode(np.frombuffer(content, dtype=np.uint8), cv2.IMREAD_COLOR)
        self.assertIsNotNone(image)
        payload, points, _ = cv2.QRCodeDetector().detectAndDecode(image)
        self.assertIsNotNone(points)
        return payload

    def test_receipt_qr_png_decodes_admission_redirect_url(self):
        public_base = "https://receipts.example.test"
        with patch.object(self.receipts, "receipt_base_url", return_value=public_base):
            response = self.client.get(
                "/receipts/receipt-with-admission-token/qr.png",
                follow_redirects=False,
            )
            download = self.client.get(
                "/receipts/receipt-with-admission-token/qr.png?download=1",
                follow_redirects=False,
            )

        expected = public_base + "/receipts/receipt-with-admission-token/admission"
        for result in (response, download):
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.headers["content-type"], "image/png")
            self.assertEqual(result.headers["cache-control"], "public, max-age=300")
            self.assertEqual(result.headers["x-content-type-options"], "nosniff")
            self.assertTrue(result.content.startswith(b"\x89PNG\r\n\x1a\n"))
            self.assertEqual(self._decode_qr(result.content), expected)
        self.assertNotIn("content-disposition", response.headers)
        self.assertEqual(
            download.headers["content-disposition"],
            'attachment; filename="NamasteBuddha_QA-RECEIPT-ADMISSION_QR"',
        )

    def test_lan_receipt_qr_png_decodes_offline_payment_details(self):
        for base in ("http://192.168.1.25:8787", "https://192.168.1.25:8787"):
            with self.subTest(base=base), patch.object(
                self.receipts, "receipt_base_url", return_value=base,
            ):
                response = self.client.get("/receipts/receipt-with-admission-token/qr.png")

            self.assertEqual(response.status_code, 200, response.text)
            payload = self._decode_qr(response.content)
            lines = payload.splitlines()
            self.assertIn("RECEIPT QA-RECEIPT-ADMISSION", lines)
            self.assertIn("Date: 2026-11-20", lines)
            self.assertIn("Student: QA Receipt Admission Student", lines)
            self.assertIn("Paid now: Rs. 1,250.50", lines)
            self.assertIn("Balance due: Rs. 750.25", lines)
            self.assertNotIn("Rs Rs.", payload)
            self.assertNotIn("1,000.00", payload)
            self.assertNotIn("http://", payload)
            self.assertNotIn("https://", payload)
            self.assertEqual(lines[-1], "Issued by: QA Cashier")

    def test_embedded_receipt_qr_matches_endpoint_offline_payload(self):
        from PIL import Image

        lan_base = "http://192.168.1.25:8787"
        with patch.object(self.receipts, "receipt_base_url", return_value=lan_base):
            response = self.client.get("/receipts/receipt-with-admission-token/qr.png")
            with patch.object(self.receipts, "_logo_path", return_value=None):
                receipt = self.receipts.render_receipt(self.payment_id)

        self.assertEqual(response.status_code, 200, response.text)
        with Image.open(receipt["png"]) as image:
            qr_image = image.crop((655, 965, 845, 1155)).resize((760, 760), Image.Resampling.NEAREST)
            buffer = io.BytesIO()
            qr_image.save(buffer, "PNG")
        self.assertEqual(self._decode_qr(buffer.getvalue()), self._decode_qr(response.content))

    def test_invalid_receipt_qr_returns_404(self):
        response = self.client.get("/receipts/missing-receipt-token/qr.png")
        self.assertEqual(response.status_code, 404)
        self.assertNotIn("location", response.headers)


if __name__ == "__main__":
    unittest.main()
