"""Adversarial transaction and filesystem checks for receipt/invoice publication."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import gc
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True

_IMPORT_TEMP = tempfile.TemporaryDirectory(prefix="namaste-publication-import-")
_OLD_IMPORT_DATA_DIR = os.environ.get("NAMASTE_BUDDHA_DATA_DIR")
os.environ["NAMASTE_BUDDHA_DATA_DIR"] = _IMPORT_TEMP.name

import database  # noqa: E402
import invoices  # noqa: E402
import receipts  # noqa: E402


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


def dict_row_factory(cursor, row):
    return {column[0]: row[index] for index, column in enumerate(cursor.description)}


class TransactionPublicationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="namaste-publication-txn-")
        self.addCleanup(self.temp.cleanup)
        self.conn = sqlite3.connect(
            ":memory:", check_same_thread=False, factory=database.ERPConnection,
        )
        self.addCleanup(self.conn.close)
        self.conn.execute("CREATE TABLE documents(id INTEGER PRIMARY KEY, png TEXT, pdf TEXT)")
        self.conn.execute("INSERT INTO documents(id) VALUES(1)")
        self.conn.commit()
        self.png = str(Path(self.temp.name) / "document.png")
        self.pdf = str(Path(self.temp.name) / "document.pdf")

    def _stage_pair(self, label):
        files = []
        for final, payload in ((self.png, label + "-png"), (self.pdf, label + "-pdf")):
            staged = receipts._stage_document_file(
                final,
                lambda path, payload=payload: Path(path).write_text(payload, encoding="utf-8"),
            )
            files.append((staged, final))
        return files

    def _queue(self, label):
        files = self._stage_pair(label)
        self.conn.execute("UPDATE documents SET png=?, pdf=? WHERE id=1", (self.png, self.pdf))
        receipts._queue_publication(
            self.conn,
            "SELECT 1 FROM documents WHERE id=? AND png IS ? AND pdf IS ?",
            (1, self.png, self.pdf),
            files,
        )
        return files

    def test_commit_publishes_with_dictionary_row_factory(self):
        self.conn.row_factory = dict_row_factory
        self.conn.execute("BEGIN")
        files = self._queue("committed")
        self.assertTrue(all(Path(staged).is_file() for staged, _final in files))
        self.assertFalse(Path(self.png).exists())
        self.conn.commit()
        self.assertEqual(Path(self.png).read_text(encoding="utf-8"), "committed-png")
        self.assertEqual(Path(self.pdf).read_text(encoding="utf-8"), "committed-pdf")

    def test_rollback_and_close_clean_staged_files_immediately(self):
        self.conn.execute("BEGIN")
        rolled_back = self._queue("rollback")
        self.conn.execute("ROLLBACK")
        self.assertTrue(all(not Path(staged).exists() for staged, _final in rolled_back))
        self.assertFalse(Path(self.png).exists())

        self.conn.execute("BEGIN")
        closed = self._queue("closed")
        self.conn.close()
        self.assertTrue(all(not Path(staged).exists() for staged, _final in closed))
        self.assertFalse(Path(self.png).exists())
        self.assertFalse(Path(self.pdf).exists())

    def test_case_insensitive_nested_savepoint_rollback_keeps_outer_work(self):
        self.conn.execute("BEGIN")
        base = self._queue("base")
        self.conn.execute('SAVEPOINT "Outer"')
        outer = self._queue("outer")
        self.conn.execute("SAVEPOINT Inner")
        inner = self._queue("inner")
        self.conn.execute('ROLLBACK TO SAVEPOINT "oUtEr"')
        self.conn.execute('RELEASE SAVEPOINT "Outer"')
        self.conn.commit()
        self.assertTrue(all(not Path(staged).exists() for staged, _final in base))
        self.assertTrue(all(not Path(staged).exists() for staged, _final in outer + inner))
        self.assertEqual(Path(self.png).read_text(encoding="utf-8"), "base-png")
        self.assertEqual(Path(self.pdf).read_text(encoding="utf-8"), "base-pdf")

    def test_rollback_to_inner_savepoint_preserves_outer_publication(self):
        self.conn.execute("BEGIN")
        self._queue("base")
        self.conn.execute("SAVEPOINT outer_step")
        outer = self._queue("outer")
        self.conn.execute("SAVEPOINT inner_step")
        inner = self._queue("inner")
        self.conn.execute("ROLLBACK TO SAVEPOINT inner_step")
        self.conn.execute("RELEASE SAVEPOINT inner_step")
        self.conn.execute("RELEASE SAVEPOINT outer_step")
        self.conn.commit()
        self.assertTrue(all(not Path(staged).exists() for staged, _final in outer))
        self.assertTrue(all(not Path(staged).exists() for staged, _final in inner))
        self.assertEqual(Path(self.png).read_text(encoding="utf-8"), "outer-png")

    def test_same_path_rerender_rolled_back_to_savepoint_does_not_publish(self):
        self.conn.execute("BEGIN")
        first = self._queue("first")
        self.conn.execute("SAVEPOINT rerender_step")
        second = self._queue("second")
        self.conn.execute("ROLLBACK TO SAVEPOINT rerender_step")
        self.conn.execute("RELEASE SAVEPOINT rerender_step")
        self.conn.commit()
        self.assertTrue(all(not Path(staged).exists() for staged, _final in first))
        self.assertTrue(all(not Path(staged).exists() for staged, _final in second))
        self.assertEqual(Path(self.png).read_text(encoding="utf-8"), "first-png")
        self.assertEqual(Path(self.pdf).read_text(encoding="utf-8"), "first-pdf")

    def test_autocommit_registration_publishes_immediately(self):
        self.conn.close()
        self.conn = sqlite3.connect(
            ":memory:", check_same_thread=False, factory=database.ERPConnection,
            isolation_level=None,
        )
        self.conn.row_factory = dict_row_factory
        self.conn.execute("CREATE TABLE documents(id INTEGER PRIMARY KEY, png TEXT, pdf TEXT)")
        self.conn.execute("INSERT INTO documents(id) VALUES(1)")
        self._queue("autocommit")
        self.assertEqual(Path(self.png).read_text(encoding="utf-8"), "autocommit-png")
        self.assertEqual(Path(self.pdf).read_text(encoding="utf-8"), "autocommit-pdf")

    def test_release_outermost_savepoint_and_sql_end_commit(self):
        self.conn.execute("SAVEPOINT root_step")
        self._queue("released")
        self.conn.execute("RELEASE SAVEPOINT root_step")
        self.assertEqual(Path(self.png).read_text(encoding="utf-8"), "released-png")

        self.conn.execute("BEGIN")
        self._queue("ended")
        self.conn.execute("END TRANSACTION")
        self.assertEqual(Path(self.png).read_text(encoding="utf-8"), "ended-png")
        self.assertEqual(Path(self.pdf).read_text(encoding="utf-8"), "ended-pdf")


class FilePublicationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="namaste-publication-files-")
        self.addCleanup(self.temp.cleanup)
        self.png = str(Path(self.temp.name) / "document.png")
        self.pdf = str(Path(self.temp.name) / "document.pdf")

    def _stage_pair(self, label):
        files = []
        for final, payload in ((self.png, label + "-png"), (self.pdf, label + "-pdf")):
            staged = receipts._stage_document_file(
                final,
                lambda path, payload=payload: Path(path).write_text(payload, encoding="utf-8"),
            )
            files.append((staged, final))
        return files

    def test_second_replace_failure_restores_original_pair(self):
        Path(self.png).write_text("old-png", encoding="utf-8")
        Path(self.pdf).write_text("old-pdf", encoding="utf-8")
        files = self._stage_pair("new")
        original_replace = os.replace
        calls = []

        def fail_second_replace(source, destination):
            calls.append((source, destination))
            if len(calls) == 2:
                raise OSError("QA injected second replacement failure")
            return original_replace(source, destination)

        with mock.patch.object(receipts.os, "replace", side_effect=fail_second_replace):
            with self.assertRaisesRegex(OSError, "QA injected"):
                receipts._publish_staged_files(files)
        self.assertEqual(Path(self.png).read_text(encoding="utf-8"), "old-png")
        self.assertEqual(Path(self.pdf).read_text(encoding="utf-8"), "old-pdf")
        self.assertEqual(sorted(path.name for path in Path(self.temp.name).iterdir()),
                         ["document.pdf", "document.png"])

    def test_concurrent_same_document_publication_never_mixes_pair(self):
        pairs = [self._stage_pair("writer-%02d" % index) for index in range(12)]
        with ThreadPoolExecutor(max_workers=6) as pool:
            futures = [pool.submit(receipts._publish_staged_files, files) for files in pairs]
            for future in futures:
                future.result()
        png = Path(self.png).read_text(encoding="utf-8")
        pdf = Path(self.pdf).read_text(encoding="utf-8")
        self.assertEqual(png.removesuffix("-png"), pdf.removesuffix("-pdf"))
        self.assertEqual(sorted(path.name for path in Path(self.temp.name).iterdir()),
                         ["document.pdf", "document.png"])


class RenderFailureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="namaste-publication-render-")
        self.addCleanup(self._cleanup)
        self.old_data_dir = os.environ.get("NAMASTE_BUDDHA_DATA_DIR")
        self.old_db_path = database.DB_PATH
        self.old_base_dir = database.BASE_DIR
        self.old_receipt_dir = receipts.RECEIPT_DIR
        self.old_invoice_dir = invoices.INVOICE_DIR
        os.environ["NAMASTE_BUDDHA_DATA_DIR"] = self.temp.name
        database.BASE_DIR = self.temp.name
        database.DB_PATH = str(Path(self.temp.name) / "erp.db")
        receipts.RECEIPT_DIR = str(Path(self.temp.name) / "receipts")
        invoices.INVOICE_DIR = str(Path(self.temp.name) / "invoice")
        os.makedirs(receipts.RECEIPT_DIR, exist_ok=True)
        os.makedirs(invoices.INVOICE_DIR, exist_ok=True)
        database.init_db()
        conn = database.get_db()
        try:
            conn.execute(
                "INSERT INTO students(admission_no,name,phone,address,status) VALUES(?,?,?,?,'Active')",
                ("QA-PUBLICATION", "QA Publication Student", "9800000000", "Kathmandu"),
            )
            self.student_id = conn.execute(
                "SELECT id FROM students WHERE admission_no='QA-PUBLICATION'"
            ).fetchone()[0]
            conn.execute(
                "INSERT INTO payments(student_id,amount,date,method,receipt_no,status,issued_by) "
                "VALUES(?,100,'2026-11-17','Cash','QA-PUBLICATION-RECEIPT','Posted','QA Creator')",
                (self.student_id,),
            )
            self.payment_id = conn.execute(
                "SELECT id FROM payments WHERE receipt_no='QA-PUBLICATION-RECEIPT'"
            ).fetchone()[0]
            conn.execute(
                "INSERT INTO billing(invoice_no,student_id,amount,total,paid,due,status,issued_by) "
                "VALUES('QA-PUBLICATION-INVOICE',?,100,100,0,100,'Issued','QA Creator')",
                (self.student_id,),
            )
            self.billing_id = conn.execute(
                "SELECT id FROM billing WHERE invoice_no='QA-PUBLICATION-INVOICE'"
            ).fetchone()[0]
            conn.commit()
        finally:
            conn.close()

    def _cleanup(self):
        database.DB_PATH = self.old_db_path
        database.BASE_DIR = self.old_base_dir
        receipts.RECEIPT_DIR = self.old_receipt_dir
        invoices.INVOICE_DIR = self.old_invoice_dir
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

    @staticmethod
    def _fail_pdf(original):
        def stage(final_path, writer):
            if str(final_path).lower().endswith(".pdf"):
                raise RuntimeError("QA injected PDF failure")
            return original(final_path, writer)
        return stage

    def test_pdf_failure_aborts_render_and_preserves_existing_pair(self):
        receipt_png = Path(receipts.RECEIPT_DIR) / "QA-PUBLICATION-RECEIPT.png"
        receipt_pdf = Path(receipts.RECEIPT_DIR) / "QA-PUBLICATION-RECEIPT.pdf"
        receipt_png.write_text("old-receipt-png", encoding="utf-8")
        receipt_pdf.write_text("old-receipt-pdf", encoding="utf-8")
        with mock.patch.object(receipts, "_logo_path", return_value=None), \
                mock.patch.object(receipts, "public_qr_url", return_value="https://receipts.example.test/qr"), \
                mock.patch.object(receipts, "_stage_document_file",
                                  side_effect=self._fail_pdf(receipts._stage_document_file)):
            with self.assertRaisesRegex(RuntimeError, "QA injected PDF"):
                receipts.render_receipt(
                    self.payment_id, base_url="https://receipts.example.test",
                )
        self.assertEqual(receipt_png.read_text(encoding="utf-8"), "old-receipt-png")
        self.assertEqual(receipt_pdf.read_text(encoding="utf-8"), "old-receipt-pdf")
        self.assertEqual(sorted(path.name for path in Path(receipts.RECEIPT_DIR).iterdir()),
                         [receipt_pdf.name, receipt_png.name])

        invoice_png = Path(invoices.INVOICE_DIR) / "QA-PUBLICATION-INVOICE.png"
        invoice_pdf = Path(invoices.INVOICE_DIR) / "QA-PUBLICATION-INVOICE.pdf"
        invoice_png.write_text("old-invoice-png", encoding="utf-8")
        invoice_pdf.write_text("old-invoice-pdf", encoding="utf-8")
        with mock.patch.object(invoices, "_logo_path", return_value=None), \
                mock.patch.object(invoices, "_stage_document_file",
                                  side_effect=self._fail_pdf(invoices._stage_document_file)):
            with self.assertRaisesRegex(RuntimeError, "QA injected PDF"):
                invoices.render_invoice(self.billing_id)
        self.assertEqual(invoice_png.read_text(encoding="utf-8"), "old-invoice-png")
        self.assertEqual(invoice_pdf.read_text(encoding="utf-8"), "old-invoice-pdf")
        self.assertEqual(sorted(path.name for path in Path(invoices.INVOICE_DIR).iterdir()),
                         [invoice_pdf.name, invoice_png.name])


if __name__ == "__main__":
    unittest.main()
