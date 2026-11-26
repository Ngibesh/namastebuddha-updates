"""Exercise the public admission form in a real isolated Chrome session."""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
import unittest
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ops"))
sys.dont_write_bytecode = True

from test_mobile_permission_matrix import HeadlessBrowser, free_port


class PublicAdmissionUITests(unittest.TestCase):
    def test_mobile_save_reload_and_persistence(self) -> None:
        with tempfile.TemporaryDirectory(prefix="nb-admission-ui-") as folder:
            temp_root = Path(folder)
            data_dir = temp_root / "data"
            data_dir.mkdir()
            previous_data_dir = os.environ.get("NAMASTE_BUDDHA_DATA_DIR")
            os.environ["NAMASTE_BUDDHA_DATA_DIR"] = str(data_dir)
            browser = None
            receipt_server = None
            try:
                reused = [name for name in ("database", "server") if name in sys.modules]
                self.assertFalse(reused, "run directly in a fresh Python process")
                sys.path.insert(0, str(ROOT))

                import database
                import server

                expected_db = (data_dir / "erp.db").resolve()
                self.assertEqual(Path(database.DB_PATH).resolve(), expected_db)
                self.assertNotEqual(expected_db, (ROOT / "erp.db").resolve())
                database.init_db()
                token = "qa-public-admission-ui-token"
                conn = database.get_db()
                try:
                    student_id = conn.execute(
                        "INSERT INTO students(admission_no,name,status,issued_by) VALUES(?,?,?,?)",
                        ("QA-ADMISSION-UI", "QA Browser Admission Student", "Active", "QA Administrator"),
                    ).lastrowid
                    conn.execute(
                        """INSERT INTO admission_forms(student_id,form_no,token,created_at,updated_at)
                           VALUES(?,?,?,?,?)""",
                        (student_id, "QA-FORM-UI", token, "2026-03-01T09:00:00", "2026-03-01T09:00:00"),
                    )
                    conn.commit()
                finally:
                    conn.close()

                port = free_port()
                base_url = f"http://127.0.0.1:{port}"
                receipt_server = server.ReceiptServer(host="127.0.0.1", port=port).start()
                deadline = time.monotonic() + 20
                while time.monotonic() < deadline:
                    if receipt_server.error:
                        self.fail("ReceiptServer failed: " + receipt_server.error)
                    try:
                        with urllib.request.urlopen(base_url + "/health", timeout=2) as response:
                            if response.status == 200:
                                break
                    except Exception:
                        time.sleep(0.05)
                else:
                    self.fail("ReceiptServer readiness timeout")

                browser = HeadlessBrowser(temp_root, base_url).start()
                browser.cdp.call(
                    "Page.addScriptToEvaluateOnNewDocument",
                    {"source": """
                        window.__qaErrors=[];
                        window.__qaDocumentId=Math.random().toString(36);
                        window.addEventListener('error',e=>window.__qaErrors.push(String(e.message||e.error||'error')));
                        window.addEventListener('unhandledrejection',e=>window.__qaErrors.push(String(e.reason||'rejection')));
                    """},
                )
                browser.cdp.call("Page.navigate", {"url": base_url + "/admissions/" + token})
                browser.cdp.wait_eval(
                    "document.readyState==='complete' && !!document.querySelector('#public-admission-form')",
                    "public admission form",
                    timeout=25,
                )
                layout = browser.cdp.evaluate("""
                    (()=>({
                      width:innerWidth,
                      scrollWidth:document.documentElement.scrollWidth,
                      fields:document.querySelectorAll('#public-admission-form input').length,
                      rows:[...document.querySelectorAll('table tr')].map(row=>row.querySelector('th')?.textContent.trim()),
                      text:document.querySelector('.card')?.innerText||''
                    }))()
                """)
                self.assertEqual(layout["fields"], 13)
                self.assertLessEqual(layout["scrollWidth"], layout["width"] + 1)
                self.assertNotIn("Notes", layout["rows"])
                self.assertNotIn("Description", layout["rows"])
                self.assertEqual(layout["rows"][-1], "Issued by")
                self.assertIn("QA Browser Admission Student", layout["text"])

                document_id = browser.cdp.evaluate("window.__qaDocumentId")
                browser.cdp.evaluate("""
                    (()=>{
                      const values={
                        father_name:'QA Browser Father', phone:'9812345678',
                        email:'browser.parent@example.test', address:'Kathmandu QA Ward 10'
                      };
                      for(const [name,value] of Object.entries(values)){
                        const input=document.querySelector(`[name="${name}"]`);
                        input.value=value;
                        input.dispatchEvent(new Event('input',{bubbles:true}));
                      }
                      document.querySelector('#public-admission-form').requestSubmit();
                      return true;
                    })()
                """)
                browser.cdp.wait_eval(
                    "document.readyState==='complete' && "
                    f"window.__qaDocumentId!=={json.dumps(document_id)} && "
                    "document.querySelector('[name=\"father_name\"]')?.value==='QA Browser Father'",
                    "saved admission reload",
                    timeout=25,
                )
                persisted = browser.cdp.evaluate("""
                    (()=>{
                      const value=name=>document.querySelector(`[name="${name}"]`)?.value||'';
                      return {father:value('father_name'),phone:value('phone'),email:value('email'),address:value('address')};
                    })()
                """)
                self.assertEqual(persisted, {
                    "father": "QA Browser Father", "phone": "9812345678",
                    "email": "browser.parent@example.test", "address": "Kathmandu QA Ward 10",
                })

                conn = sqlite3.connect(expected_db, timeout=15)
                conn.row_factory = sqlite3.Row
                try:
                    row = conn.execute(
                        """SELECT s.father_name,s.phone,s.email,s.address,a.data_json
                           FROM students s JOIN admission_forms a ON a.student_id=s.id WHERE a.token=?""",
                        (token,),
                    ).fetchone()
                    audit = conn.execute(
                        "SELECT action,details FROM audit_log WHERE user='Public admission form' ORDER BY id DESC LIMIT 1"
                    ).fetchone()
                finally:
                    conn.close()
                self.assertEqual(row["father_name"], "QA Browser Father")
                self.assertEqual(row["phone"], "9812345678")
                self.assertEqual(row["email"], "browser.parent@example.test")
                self.assertEqual(row["address"], "Kathmandu QA Ward 10")
                self.assertEqual(json.loads(row["data_json"])["father_name"], "QA Browser Father")
                self.assertEqual(audit["action"], "Updated contact details")
                self.assertIn(f"student_id={student_id}", audit["details"])

                browser.cdp.evaluate("""
                    (()=>{
                      const phone=document.querySelector('[name="phone"]');
                      phone.value='123';
                      document.querySelector('#public-admission-form').requestSubmit();
                      return true;
                    })()
                """)
                time.sleep(0.25)
                invalid = browser.cdp.evaluate("""
                    (()=>({
                      phone:document.querySelector('[name="phone"]').value,
                      status:document.querySelector('#admission-save-status').textContent,
                      valid:document.querySelector('#public-admission-form').checkValidity()
                    }))()
                """)
                self.assertFalse(invalid["valid"])
                self.assertEqual(invalid["phone"], "123")
                self.assertEqual(invalid["status"], "")

                screenshot = browser.cdp.call(
                    "Page.captureScreenshot", {"format": "png", "captureBeyondViewport": False}
                )["data"]
                screenshot_path = ROOT / "ops" / "public_admission_ui.png"
                screenshot_path.write_bytes(base64.b64decode(screenshot))
                errors = browser.cdp.evaluate("window.__qaErrors")
                self.assertEqual(errors, [])
                self.assertTrue(screenshot_path.is_file())
                self.assertGreater(screenshot_path.stat().st_size, 1000)
            finally:
                if browser:
                    browser.close()
                if receipt_server:
                    if receipt_server.server:
                        receipt_server.server.should_exit = True
                    if receipt_server.thread:
                        receipt_server.thread.join(timeout=10)
                if previous_data_dir is None:
                    os.environ.pop("NAMASTE_BUDDHA_DATA_DIR", None)
                else:
                    os.environ["NAMASTE_BUDDHA_DATA_DIR"] = previous_data_dir


if __name__ == "__main__":
    unittest.main(verbosity=2)
