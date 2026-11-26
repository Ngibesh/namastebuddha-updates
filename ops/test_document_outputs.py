"""Isolated receipt and invoice rendering checks."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class DocumentOutputTests(unittest.TestCase):
    def test_receipt_and_invoice_finish_with_creator_and_use_admission_qr(self):
        with tempfile.TemporaryDirectory(prefix="namaste-documents-") as temp:
            os.environ["NAMASTE_BUDDHA_DATA_DIR"] = temp
            os.environ["NAMASTE_PUBLIC_URL"] = "https://receipts.example.test"
            import database
            import invoices
            import receipts

            database.init_db()
            conn = database.get_db()
            try:
                conn.execute("INSERT INTO students(admission_no,name,phone,address,status) VALUES(?,?,?,?, 'Active')",
                             ("QA-DOC-1", "QA Document Student", "9800000000", "Kathmandu"))
                student_id = conn.execute("SELECT id FROM students WHERE admission_no='QA-DOC-1'").fetchone()[0]
                conn.execute("INSERT INTO courses(name,type,duration_days,fee,active,deleted) VALUES(?,?,?,?,1,0)",
                             ("QA Document Package", "Package", 37, 4500))
                course_id = conn.execute("SELECT id FROM courses WHERE name='QA Document Package'").fetchone()[0]
                conn.execute("INSERT INTO student_courses(student_id,course_id,status,fee,discount,total_fee,deposit,balance) "
                             "VALUES(?,?,'Active',4500,0,4500,1000,3500)", (student_id, course_id))
                conn.execute("INSERT INTO billing(invoice_no,student_id,amount,discount,total,paid,due,status,issued_by,package_name,notes) "
                             "VALUES(?,?,4500,0,4500,1000,3500,'Partial',?,?,?)",
                             ("QA-DOC-INVOICE", student_id, "QA Creator", "QA Document Package", "QA NOTES SENTINEL"))
                billing_id = conn.execute("SELECT id FROM billing WHERE invoice_no='QA-DOC-INVOICE'").fetchone()[0]
                conn.execute("INSERT INTO payments(student_id,course_id,amount,date,method,balance_before,balance_after,"
                             "invoice_no,receipt_no,status,issued_by,notes) VALUES(?,?,1000,date('now'),'Cash',4500,3500,"
                             "?,?,'Posted',?,?)",
                             (student_id, course_id, "QA-DOC-INVOICE", "QA-DOC-RECEIPT", "QA Creator", "QA NOTES SENTINEL"))
                payment_id = conn.execute("SELECT id FROM payments WHERE receipt_no='QA-DOC-RECEIPT'").fetchone()[0]
                conn.execute("UPDATE students SET issued_by=? WHERE id=?", ("QA Creator", student_id))
                conn.execute("""INSERT INTO admission_forms(student_id,form_no,token,data_json,issued_by,created_at,updated_at)
                                VALUES(?,?,?,?,?,?,?)""",
                             (student_id, "QA-FORM-DOC", "qa-form-doc-token", "{}", "QA Creator",
                              "2026-01-01T00:00:00", "2026-01-01T00:00:00"))
                conn.commit()
            finally:
                conn.close()

            receipt_text = []
            invoice_text = []
            qr_payloads = []
            original_receipt_text = receipts._text
            original_invoice_text = invoices._text
            original_qr = receipts.qrcode.QRCode

            class CapturingQR(original_qr):
                def add_data(self, data, *args, **kwargs):
                    qr_payloads.append(str(data))
                    return super().add_data(data, *args, **kwargs)

            def receipt_text_recorder(draw, xy, text, font, fill="#111111"):
                receipt_text.append(str(text))
                return original_receipt_text(draw, xy, text, font, fill)

            def invoice_text_recorder(draw, xy, text, font, fill="#111111"):
                invoice_text.append(str(text))
                return original_invoice_text(draw, xy, text, font, fill)

            with patch.object(receipts, "_text", receipt_text_recorder), \
                    patch.object(invoices, "_text", invoice_text_recorder), \
                    patch.object(receipts.qrcode, "QRCode", CapturingQR):
                receipt = receipts.render_receipt(payment_id)
                invoice = invoices.render_invoice(billing_id)

            self.assertTrue(receipt_text[-1].startswith("Issued by: QA Creator"), receipt_text[-1])
            self.assertTrue(invoice_text[-1].startswith("Issued by: QA Creator"), invoice_text[-1])
            self.assertIn("QA Document Package", invoice_text)
            self.assertNotIn("Course / training fee", invoice_text)
            for text in receipt_text + invoice_text:
                self.assertNotIn("QA NOTES SENTINEL", text)
                self.assertNotIn("description", text.lower())
            expected_qr = "https://receipts.example.test/receipts/%s/admission" % receipt["token"]
            self.assertEqual(qr_payloads, [expected_qr])
            self.assertEqual(Path(receipt["png"]).name, "QA-DOC-RECEIPT.png")
            self.assertEqual(Path(invoice["png"]).name, "QA-DOC-INVOICE.png")
            self.assertTrue(Path(receipt["png"]).is_file())
            self.assertTrue(Path(receipt["pdf"]).is_file())
            self.assertTrue(Path(invoice["png"]).is_file())
            self.assertTrue(Path(invoice["pdf"]).is_file())

            conn = database.get_db()
            try:
                conn.execute("UPDATE payments SET issued_by='' WHERE id=?", (payment_id,))
                conn.execute("UPDATE billing SET issued_by='' WHERE id=?", (billing_id,))
                conn.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('company_name',?)",
                             ("QA Legacy Creator",))
                conn.commit()
            finally:
                conn.close()
            receipt_text.clear()
            invoice_text.clear()
            with patch.object(receipts, "_text", receipt_text_recorder), \
                    patch.object(invoices, "_text", invoice_text_recorder):
                legacy_receipt = receipts.render_receipt(payment_id)
                legacy_invoice = invoices.render_invoice(billing_id)
            self.assertEqual(receipt_text[-1], "Issued by: QA Legacy Creator")
            self.assertEqual(invoice_text[-1], "Issued by: QA Legacy Creator")
            self.assertEqual(legacy_receipt["issued_by"], "QA Legacy Creator")
            self.assertEqual(legacy_invoice["issued_by"], "QA Legacy Creator")

            from PIL import Image, ImageDraw
            import admission_form

            values = {
                "name": "QA Document Student", "father_name": "QA Father",
                "address": "Kathmandu", "temporary_address": "Lalitpur",
                "citizenship": "Nepali", "contact1": "9800000000",
                "email": "parent@example.test", "blood_group": "O+",
                "dob": "2000-02-29", "admission_date": "2026-01-01",
                "custom_bill_no": "QA-CUSTOM-BILL", "package_name": "QA Document Package",
                "admission_amount": 4500, "discount_amount": 500,
                "final_amount": 4000, "advance_amount": 1000,
                "notes": "QA NOTES SENTINEL",
            }
            form = SimpleNamespace(
                app=SimpleNamespace(user={"full_name": "QA Creator", "username": "qa"}),
                student_id=student_id, photo_path="", issued_by="", check_vars={},
                image=Image.new("RGB", (admission_form.ORIGINAL_W, admission_form.ORIGINAL_H), "white"),
                _values=lambda: dict(values), _make_admission_qr=lambda *args: None,
                _show_admission_qr=lambda *args: None,
            )
            with patch.object(admission_form.messagebox, "showinfo"), \
                    patch.object(admission_form.messagebox, "showerror"):
                self.assertTrue(admission_form.AdmissionFormWindow.save(form))
            conn = database.get_db()
            try:
                saved = conn.execute(
                    "SELECT issued_by,data_json FROM admission_forms WHERE token='qa-form-doc-token'"
                ).fetchone()
            finally:
                conn.close()
            self.assertEqual(saved["issued_by"], "QA Creator")
            self.assertEqual(json.loads(saved["data_json"])["issued_by"], "QA Creator")

            qr_path = Path(temp) / "qa-form-qr.png"
            Image.new("RGB", (40, 40), "white").save(qr_path)
            values["qr_path"] = str(qr_path)
            form.issued_by = saved["issued_by"]
            output = Path(temp) / "qa-admission-form.png"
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

            with patch.object(admission_form.ImageDraw, "Draw", RecordingDraw):
                admission_form.AdmissionFormWindow._render_full(form, str(output))
            self.assertTrue(output.is_file())
            self.assertEqual(drawn[-1], "Issued by: QA Creator")
            rendered = "\n".join(drawn)
            self.assertIn("Package: QA Document Package", rendered)
            self.assertIn("Custom bill no: QA-CUSTOM-BILL", rendered)
            self.assertIn("Amount: Rs. 4,500.00", rendered)
            self.assertIn("Discount: Rs. 500.00", rendered)
            self.assertIn("Final amount: Rs. 4,000.00", rendered)
            self.assertIn("Advance: Rs. 1,000.00", rendered)
            self.assertFalse(any("QA NOTES SENTINEL" in text for text in drawn))


if __name__ == "__main__":
    unittest.main()
