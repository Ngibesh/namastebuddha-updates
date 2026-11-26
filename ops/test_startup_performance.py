"""Focused, isolated regressions for ERP startup/runtime performance."""
from __future__ import annotations

import datetime
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

_TEMP = tempfile.TemporaryDirectory(prefix="namaste-performance-")
os.environ["NAMASTE_BUDDHA_DATA_DIR"] = _TEMP.name
os.environ["NAMASTE_PUBLIC_URL"] = "https://receipts.example.test"

import database
import invoices
import main
import receipts

database.init_db()


class FakeRows:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows


class FakeConnection:
    def __init__(self, rows, statements):
        self.rows = rows
        self.statements = statements

    def execute(self, sql, params=()):
        self.statements.append((sql, params))
        return FakeRows(self.rows)

    def close(self):
        pass


class NameEntries:
    def __init__(self, names):
        self.names = names

    def __enter__(self):
        return iter(SimpleNamespace(name=name) for name in self.names)

    def __exit__(self, exc_type, exc, tb):
        return False


class DataPathTests(unittest.TestCase):
    def test_versioned_dist_uses_the_project_database(self):
        exe = os.path.join(str(ROOT), "dist_v48", "NamasteBuddha", "NamasteBuddha.exe")
        with patch.dict(os.environ, {"NAMASTE_BUDDHA_DATA_DIR": ""}), \
                patch.object(sys, "frozen", True, create=True), \
                patch.object(sys, "executable", exe):
            self.assertEqual(database._base_dir(), str(ROOT))

    def test_installed_copy_keeps_data_beside_the_executable(self):
        installed = os.path.join(str(ROOT), "installed", "NamasteBuddha", "NamasteBuddha.exe")
        with patch.dict(os.environ, {"NAMASTE_BUDDHA_DATA_DIR": ""}), \
                patch.object(sys, "frozen", True, create=True), \
                patch.object(sys, "executable", installed):
            self.assertEqual(database._base_dir(), os.path.dirname(installed))


class DocumentScanTests(unittest.TestCase):
    def test_healthy_invoice_scan_uses_one_directory_snapshot(self):
        rows = [{"id": i, "invoice_no": f"PERF-INV-{i}"} for i in range(1, 501)]
        names = [f"PERF-INV-{i}.{suffix}" for i in range(1, 501) for suffix in ("png", "pdf")]
        statements = []
        with patch.object(invoices, "get_db", return_value=FakeConnection(rows, statements)), \
                patch.object(invoices.os, "scandir", return_value=NameEntries(names)) as scan, \
                patch.object(invoices.os.path, "exists", side_effect=AssertionError("per-row stat")), \
                patch.object(invoices, "render_invoice") as render:
            self.assertEqual(invoices.render_missing_invoices(), 0)
        scan.assert_called_once_with(invoices.INVOICE_DIR)
        render.assert_not_called()
        self.assertEqual(len(statements), 1)
        self.assertEqual(statements[0][1], (500,))

    def test_missing_invoice_pdf_is_rechecked_and_rendered_once(self):
        rows = [{"id": 1, "invoice_no": "PERF-MISSING"},
                {"id": 2, "invoice_no": "PERF-HEALTHY"}]
        names = ["PERF-MISSING.png", "PERF-HEALTHY.png", "PERF-HEALTHY.pdf"]
        files = set(names)
        rendered = []

        def render(billing_id):
            rendered.append(billing_id)
            files.update(("PERF-MISSING.png", "PERF-MISSING.pdf"))

        with patch.object(invoices, "get_db", return_value=FakeConnection(rows, [])), \
                patch.object(invoices.os, "scandir", return_value=NameEntries(names)), \
                patch.object(invoices.os.path, "exists", side_effect=lambda path: Path(path).name in files), \
                patch.object(invoices, "render_invoice", side_effect=render):
            self.assertEqual(invoices.render_missing_invoices(), 1)
        self.assertEqual(rendered, [1])

    def test_invoice_scan_falls_back_when_directory_enumeration_fails(self):
        rows = [{"id": 1, "invoice_no": "PERF-FALLBACK"}]
        with patch.object(invoices, "get_db", return_value=FakeConnection(rows, [])), \
                patch.object(invoices, "_folder_names", return_value=None), \
                patch.object(invoices.os.path, "exists", return_value=True) as exists, \
                patch.object(invoices, "render_invoice") as render:
            self.assertEqual(invoices.render_missing_invoices(), 0)
        self.assertEqual(exists.call_count, 2)
        render.assert_not_called()

    def test_healthy_receipt_scan_uses_one_directory_snapshot(self):
        paths = [os.path.join(receipts.RECEIPT_DIR, f"PERF-RECEIPT-{i}.png") for i in range(1, 101)]
        rows = [{"id": i, "file_path": path} for i, path in enumerate(paths, 1)]
        statements = []
        names = [os.path.basename(path) for path in paths]
        with patch.object(receipts, "get_db", return_value=FakeConnection(rows, statements)), \
                patch.object(receipts.os, "scandir", return_value=NameEntries(names)) as scan, \
                patch.object(receipts.os.path, "exists", side_effect=AssertionError("per-row stat")), \
                patch.object(receipts, "render_receipt") as render:
            self.assertEqual(receipts.render_missing_receipts(), 0)
        scan.assert_called_once_with(receipts.RECEIPT_DIR)
        render.assert_not_called()
        self.assertEqual(len(statements), 1)
        self.assertEqual(statements[0][1], (2000,))

    def test_concurrent_receipt_repairs_render_once(self):
        path = os.path.join(receipts.RECEIPT_DIR, "PERF-CONCURRENT-RECEIPT.png")
        rows = [{"id": 1, "file_path": path}]
        entered = threading.Event()
        release = threading.Event()
        rendered = []
        result = []

        def render(payment_id):
            rendered.append(payment_id)
            entered.set()
            if not release.wait(5):
                raise RuntimeError("test render timed out")
            Path(path).touch()

        def worker():
            result.append(receipts.render_missing_receipts())

        try:
            with patch.object(receipts, "get_db", side_effect=lambda: FakeConnection(rows, [])), \
                    patch.object(receipts, "_folder_paths", return_value=set()), \
                    patch.object(receipts, "render_receipt", side_effect=render):
                first = threading.Thread(target=worker)
                second = threading.Thread(target=worker)
                first.start()
                self.assertTrue(entered.wait(5))
                second.start()
                time.sleep(0.05)
                release.set()
                first.join(5)
                second.join(5)
            self.assertEqual(rendered, [1])
            self.assertEqual(sorted(result), [0, 1])
        finally:
            release.set()
            Path(path).unlink(missing_ok=True)

    def test_open_invoice_and_startup_repair_do_not_duplicate_render(self):
        png, pdf = invoices.invoice_paths("PERF-CONCURRENT-INVOICE")
        entered = threading.Event()
        release = threading.Event()
        rendered = []
        results = []

        def render(_billing_id):
            rendered.append(_billing_id)
            entered.set()
            if not release.wait(5):
                raise RuntimeError("test render timed out")
            Path(png).touch()
            Path(pdf).touch()

        def worker():
            results.append(invoices.get_invoice_files(1))

        try:
            with patch.object(invoices, "_get_invoice", return_value={"invoice_no": "PERF-CONCURRENT-INVOICE"}), \
                    patch.object(invoices, "render_invoice", side_effect=render):
                first = threading.Thread(target=worker)
                second = threading.Thread(target=worker)
                first.start()
                self.assertTrue(entered.wait(5))
                second.start()
                time.sleep(0.05)
                release.set()
                first.join(5)
                second.join(5)
            self.assertEqual(rendered, [1])
            self.assertEqual(len(results), 2)
            self.assertTrue(all(item["png"] == png and item["pdf"] == pdf for item in results))
        finally:
            release.set()
            Path(png).unlink(missing_ok=True)
            Path(pdf).unlink(missing_ok=True)


class FakeRoot:
    def title(self, _value):
        pass

    def iconbitmap(self, **_kwargs):
        pass

    def state(self, _value):
        pass

    def geometry(self, _value):
        pass

    def minsize(self, _width, _height):
        pass

    def protocol(self, _name, _callback):
        pass

    def withdraw(self):
        pass


class StartupThreadTests(unittest.TestCase):
    def test_app_starts_one_sequential_document_worker(self):
        threads = []

        class FakeThread:
            def __init__(self, target, name=None, daemon=None):
                self.target = target
                self.name = name
                self.daemon = daemon
                threads.append(self)

            def start(self):
                pass

        with patch.object(main.threading, "Thread", FakeThread), \
                patch.object(main, "init_db"), \
                patch.object(main.App, "_remove_normal_exit_flag"), \
                patch.object(main.App, "load_settings"), \
                patch.object(main.App, "_ensure_network_defaults"), \
                patch.object(main, "SplashScreen"):
            app = main.App(FakeRoot())
        self.addCleanup(app._close_db_watch)
        self.assertEqual(len(threads), 1)
        self.assertEqual(threads[0].name, "document-backfill")
        self.assertTrue(threads[0].daemon)
        self.assertEqual(threads[0].target.__self__, app)

        calls = []
        with patch.object(main, "render_missing_invoices", side_effect=lambda: calls.append("invoice")), \
                patch.object(main, "render_missing_receipts", side_effect=lambda: calls.append("receipt")):
            threads[0].target()
        self.assertEqual(calls, ["invoice", "receipt"])

    def test_receipt_backfill_still_runs_if_invoice_scan_fails(self):
        app = main.App.__new__(main.App)
        app.exit_requested = False
        calls = []
        with patch.object(main, "render_missing_invoices", side_effect=sqlite3.OperationalError("probe")), \
                patch.object(main, "render_missing_receipts", side_effect=lambda: calls.append("receipt")):
            app._backfill_documents()
        self.assertEqual(calls, ["receipt"])


class ChangeCacheTests(unittest.TestCase):
    def setUp(self):
        self.app = main.App.__new__(main.App)
        self.app.exit_requested = False
        self.connections = 0
        real_get_db = database.get_db

        def counted_get_db():
            self.connections += 1
            return real_get_db()

        self.get_db_patch = patch.object(main, "get_db", side_effect=counted_get_db)
        self.get_db_patch.start()

    def tearDown(self):
        self.app._close_db_watch()
        self.get_db_patch.stop()

    def test_idle_signatures_and_alert_counters_do_not_rescan_database(self):
        first = self.app._db_signature(deep=False)
        for _ in range(10):
            self.assertEqual(self.app._db_signature(deep=False), first)
        self.assertEqual(self.connections, 1)
        first_alerts = self.app._notify_snapshot()
        for _ in range(10):
            self.assertEqual(self.app._notify_snapshot(), first_alerts)
        self.assertEqual(self.connections, 2)

    def test_setting_defaults_are_cached_and_external_writes_invalidate(self):
        self.assertEqual(self.app._get_setting("perf_missing_setting", "first"), "first")
        self.assertEqual(self.app._get_setting("perf_missing_setting", "first"), "first")
        self.assertEqual(self.app._get_setting("perf_missing_setting", "other"), "other")
        self.assertEqual(self.connections, 1)
        database.set_setting("perf_missing_setting", "external")
        self.assertEqual(self.app._get_setting("perf_missing_setting", "first"), "external")
        self.assertEqual(self.app._get_setting("perf_missing_setting", "first"), "external")
        self.assertEqual(self.connections, 2)
        self.app._set_setting("perf_missing_setting", "local")
        self.assertEqual(self.app._get_setting("perf_missing_setting", "first"), "local")
        self.assertEqual(self.connections, 3)

    def test_commits_invalidate_cache_and_deep_update_is_detected(self):
        self.app._db_signature(deep=False)
        conn = database.get_db()
        try:
            conn.execute("INSERT INTO expenses(category,amount,date) VALUES('PERF',1.25,date('now'))")
            conn.commit()
            expense_id = conn.execute("SELECT id FROM expenses WHERE category='PERF' ORDER BY id DESC LIMIT 1").fetchone()[0]
        finally:
            conn.close()
        self.app._db_signature(deep=False)
        self.assertEqual(self.connections, 2)
        deep_before = self.app._db_signature(deep=True)
        self.assertEqual(self.app._db_signature(deep=True), deep_before)
        self.assertEqual(self.connections, 3)

        conn = database.get_db()
        try:
            # Same rowid/count: only the deep content hash can detect this edit.
            conn.execute("UPDATE expenses SET amount=2.5 WHERE id=?", (expense_id,))
            conn.commit()
        finally:
            conn.close()
        deep_after = self.app._db_signature(deep=True)
        self.assertNotEqual(deep_after, deep_before)
        self.assertEqual(self.connections, 4)

        alerts_before = self.app._notify_snapshot()
        self.assertEqual(self.app._notify_snapshot(), alerts_before)
        self.assertEqual(self.connections, 5)
        conn = database.get_db()
        try:
            conn.execute("INSERT INTO settings(key,value) VALUES('perf_probe','1') ON CONFLICT(key) DO UPDATE SET value=excluded.value")
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(self.app._notify_snapshot(), alerts_before)
        self.assertEqual(self.connections, 6)


def legacy_financials(conn, today_d):
    """Original one-query-per-metric dashboard calculation."""
    today_s = today_d.isoformat()
    month_start = today_d.replace(day=1).isoformat()
    prev_month = today_d.replace(day=1) - datetime.timedelta(days=1)
    prev_month_start = prev_month.replace(day=1).isoformat()
    prev_month_end = today_d.replace(day=1).isoformat()
    year_start = today_d.replace(month=1, day=1).isoformat()
    prev_year_start = today_d.replace(year=today_d.year - 1, month=1, day=1).isoformat()
    prev_year_end = today_d.replace(year=today_d.year - 1, month=12, day=31).isoformat()
    result = {}
    result["today_rev"] = conn.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE date=? AND status='Posted'", (today_s,)).fetchone()[0]
    result["today_exp"] = conn.execute("SELECT COALESCE(SUM(amount),0) FROM expenses WHERE date=?", (today_s,)).fetchone()[0]
    result["month_rev"] = conn.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE date>=? AND status='Posted'", (month_start,)).fetchone()[0]
    result["month_exp"] = conn.execute("SELECT COALESCE(SUM(amount),0) FROM expenses WHERE date>=?", (month_start,)).fetchone()[0]
    result["prev_month_rev"] = conn.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE date>=? AND date<? AND status='Posted'", (prev_month_start, prev_month_end)).fetchone()[0]
    result["year_rev"] = conn.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE date>=? AND status='Posted'", (year_start,)).fetchone()[0]
    result["prev_year_rev"] = conn.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE date>=? AND date<=? AND status='Posted'", (prev_year_start, prev_year_end)).fetchone()[0]
    result["lifetime_rev"] = conn.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE status='Posted'").fetchone()[0]
    result["lifetime_exp"] = conn.execute("SELECT COALESCE(SUM(amount),0) FROM expenses").fetchone()[0]
    months = []
    for i in range(12, -1, -1):
        d = today_d.replace(day=1)
        if i > 0:
            for _ in range(i):
                d = d.replace(day=1) - datetime.timedelta(days=1)
                d = d.replace(day=1)
        ms = d.isoformat()
        if i == 0:
            me = (today_d + datetime.timedelta(days=1)).isoformat()
        else:
            nd = d.replace(month=d.month + 1, day=1) if d.month < 12 else d.replace(year=d.year + 1, month=1, day=1)
            me = nd.isoformat()
        value = conn.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE date>=? AND date<? AND status='Posted'", (ms, me)).fetchone()[0]
        months.append((d.strftime("%b %Y"), value))
    years = []
    for i in range(4, -1, -1):
        year = today_d.year - i
        value = conn.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE date>=? AND date<=? AND status='Posted'",
                             (datetime.date(year, 1, 1).isoformat(), datetime.date(year, 12, 31).isoformat())).fetchone()[0]
        years.append((str(year), value))
    result["month_data"] = months
    result["year_data"] = years
    return result


class DashboardQueryTests(unittest.TestCase):
    def test_financial_output_matches_legacy_with_two_scans(self):
        today = datetime.date(2026, 11, 17)
        conn = database.get_db()
        try:
            conn.execute("INSERT INTO students(admission_no,name,status) VALUES('PERF-FIN-1','Perf Student','Active')")
            student_id = conn.execute("SELECT id FROM students WHERE admission_no='PERF-FIN-1'").fetchone()[0]
            dates = [today.isoformat(), today.replace(day=1).isoformat(),
                     (today.replace(day=1) - datetime.timedelta(days=15)).isoformat(),
                     today.replace(month=1, day=1).isoformat(),
                     datetime.date(today.year - 1, 12, 31).isoformat(),
                     datetime.date(today.year - 2, 1, 1).isoformat(),
                     (today + datetime.timedelta(days=2)).isoformat(), None]
            for index, date_value in enumerate(dates):
                conn.execute("INSERT INTO payments(student_id,amount,date,status,receipt_no) VALUES(?,?,?,?,?)",
                             (student_id, index + 0.1, date_value, "Draft" if index == 3 else "Posted", f"PERF-FIN-P{index}"))
                conn.execute("INSERT INTO expenses(category,amount,date) VALUES('PERF',?,?)", (index + 0.2, date_value))
            conn.commit()
            expected = legacy_financials(conn, today)
            statements = []
            conn.set_trace_callback(statements.append)
            actual = main._dashboard_financials(conn, today)
        finally:
            conn.close()
        for key, value in expected.items():
            self.assertEqual(actual[key], value, key)
        self.assertEqual(len(statements), 2)
        self.assertEqual(sum("FROM payments" in sql for sql in statements), 1)
        self.assertEqual(sum("FROM expenses" in sql for sql in statements), 1)

    def test_enrollment_series_matches_legacy_with_one_grouped_scan(self):
        today = datetime.date(2026, 11, 17)
        dates = [today, today - datetime.timedelta(days=1), today - datetime.timedelta(days=29),
                 today - datetime.timedelta(days=30), today - datetime.timedelta(days=400), None]
        conn = database.get_db()
        try:
            for index, value in enumerate(dates):
                conn.execute("INSERT INTO students(admission_no,name,admission_date,status) VALUES(?,?,?,?)",
                             (f"PERF-ENROLL-{index}", f"Perf {index}", value.isoformat() if value else None,
                              "Archived" if index == 1 else "Active"))
            conn.commit()
            expected = []
            for i in range(29, -1, -1):
                day = today - datetime.timedelta(days=i)
                count = conn.execute("SELECT COUNT(*) FROM students WHERE admission_date=?", (day.isoformat(),)).fetchone()[0]
                expected.append((day.strftime("%d %b"), count))
            statements = []
            conn.set_trace_callback(statements.append)
            actual = main._dashboard_enrollments(conn, today)
        finally:
            conn.close()
        self.assertEqual(actual, expected)
        self.assertEqual(len(statements), 1)
        self.assertIn("GROUP BY admission_date", statements[0])


def tearDownModule():
    _TEMP.cleanup()


if __name__ == "__main__":
    unittest.main(verbosity=2)
