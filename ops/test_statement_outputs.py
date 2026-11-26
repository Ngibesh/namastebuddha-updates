import base64
import csv
import datetime
import os
import re
import sqlite3
import sys
import tempfile
import unittest
import zlib
from contextlib import ExitStack, contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
main = None


def _pdf_lines(path):
    data = Path(path).read_bytes()
    lines = []
    for stream in re.findall(rb"stream\r?\n(.*?)endstream", data, re.DOTALL):
        raw = stream.strip()
        try:
            stream = zlib.decompress(raw)
        except zlib.error:
            try:
                if raw.endswith(b"~>"):
                    raw = raw[:-2]
                stream = zlib.decompress(base64.a85decode(raw, adobe=False))
            except (ValueError, zlib.error):
                continue
        for raw in re.findall(rb"\(([^()]*)\)\s*Tj", stream):
            text = raw.decode("latin-1")
            text = re.sub(r"\\([\\()])", r"\1", text)
            text = re.sub(
                r"\\([0-7]{1,3})",
                lambda match: chr(int(match.group(1), 8)),
                text,
            )
            if text:
                lines.append(text)
    return lines


@contextmanager
def statement_database():
    global main
    with tempfile.TemporaryDirectory(prefix="namaste-statement-output-") as folder, ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ, {"NAMASTE_BUDDHA_DATA_DIR": folder}))
        if main is None:
            import main as main_module
            main = main_module
        database_path = Path(folder) / "erp.db"

        def connect():
            return sqlite3.connect(database_path)

        conn = connect()
        try:
            conn.executescript(
                """
                CREATE TABLE incomes (
                    id INTEGER, date TEXT, category TEXT, source TEXT, amount REAL,
                    method TEXT, description TEXT
                );
                CREATE TABLE expenses (
                    id INTEGER, date TEXT, category TEXT, amount REAL, description TEXT,
                    vendor TEXT, method TEXT
                );
                CREATE TABLE payments (
                    id INTEGER, date TEXT, amount REAL, status TEXT, notes TEXT
                );
                CREATE TABLE billing (id INTEGER, due REAL);
                CREATE TABLE student_courses (id INTEGER, status TEXT, balance REAL);
                """
            )
            today = datetime.date.today().isoformat()
            conn.execute(
                "INSERT INTO incomes VALUES(1,?,?,?,?,?,?)",
                (today, "Testing", "QA Source", 3000.00, "Bank",
                 "PRIVATE_INCOME_DESCRIPTION_SENTINEL"),
            )
            conn.execute(
                "INSERT INTO expenses VALUES(1,?,?,?,?,?,?)",
                (today, "Fuel", 1250.50, "PRIVATE_EXPENSE_DESCRIPTION_SENTINEL",
                 "QA Vendor", "Cash"),
            )
            conn.execute(
                "INSERT INTO payments VALUES(1,?,?,?,?)",
                (today, 3000.00, "Posted", "PRIVATE_PAYMENT_NOTES_SENTINEL"),
            )
            conn.execute("INSERT INTO billing VALUES(1,?)", (750.25,))
            conn.execute("INSERT INTO student_courses VALUES(1,?,?)", ("Active", 750.25))
            conn.commit()
        finally:
            conn.close()
        with patch.object(main, "DB_PATH", str(database_path)), \
                patch.object(main, "get_db", connect):
            yield Path(folder)


class StatementOutputTests(unittest.TestCase):
    def _app(self):
        app = object.__new__(main.App)
        app.user = {"full_name": "QA Issuer", "username": "qa"}
        app.lang = SimpleNamespace(
            get=lambda key, default=None, **kwargs: key if default is None else default,
        )
        app.root = SimpleNamespace()
        app.audit = lambda *args: None
        return app

    def _assert_clean(self, text):
        self.assertNotIn("description", text.lower())
        self.assertNotIn("notes", text.lower())
        self.assertNotIn("PRIVATE_INCOME_DESCRIPTION_SENTINEL", text)
        self.assertNotIn("PRIVATE_EXPENSE_DESCRIPTION_SENTINEL", text)
        self.assertNotIn("PRIVATE_PAYMENT_NOTES_SENTINEL", text)

    def _statement_csv(self, kind, folder):
        spec = main.App._STMT_KINDS[kind]
        today = datetime.date.today().isoformat()
        conn = sqlite3.connect(main.DB_PATH)
        try:
            rows = conn.execute(spec["sql"], (today, today)).fetchall()
        finally:
            conn.close()
        output = Path(folder) / f"{kind}.csv"
        main.App._write_statement_csv(output, spec["cols"], rows, "QA Issuer")
        with output.open(encoding="utf-8-sig", newline="") as handle:
            exported = list(csv.reader(handle))
        return output, exported

    def test_income_statement_csv_omits_description_and_ends_with_issuer(self):
        with statement_database() as folder:
            output, exported = self._statement_csv("incomes", folder)
            text = output.read_text(encoding="utf-8-sig")

        self.assertEqual(exported[0], ["Date", "Category", "Source", "Amount", "Method"])
        self.assertEqual(exported[1][1:3], ["Testing", "QA Source"])
        self._assert_clean(text)
        self.assertEqual([row for row in exported if row][-1], ["Issued by", "QA Issuer"])

    def test_expense_statement_csv_omits_description_and_ends_with_issuer(self):
        with statement_database() as folder:
            output, exported = self._statement_csv("expenses", folder)
            text = output.read_text(encoding="utf-8-sig")

        self.assertEqual(exported[0], ["Date", "Category", "Vendor", "Amount", "Method"])
        self.assertEqual(exported[1][2], "QA Vendor")
        self._assert_clean(text)
        self.assertEqual([row for row in exported if row][-1], ["Issued by", "QA Issuer"])

    def test_expense_report_html_and_csv_omit_description_and_end_with_issuer(self):
        with statement_database() as folder, \
                patch.object(main.webbrowser, "open"), \
                patch.object(main.messagebox, "showinfo"):
            self._app()._gen_report("expense")
            html_paths = list((folder / "reports").glob("expense_*.html"))
            csv_paths = list((folder / "reports").glob("expense_*.csv"))
            self.assertEqual(len(html_paths), 1)
            self.assertEqual(len(csv_paths), 1)
            html_text = html_paths[0].read_text(encoding="utf-8")
            csv_text = csv_paths[0].read_text(encoding="utf-8-sig")
            with csv_paths[0].open(encoding="utf-8-sig", newline="") as handle:
                exported = list(csv.reader(handle))

            self._assert_clean(html_text)
            self._assert_clean(csv_text)
            self.assertEqual(
                re.findall(r"<th>(.*?)</th>", html_text),
                ["Date", "Category", "Amount", "Vendor", "Method"],
            )
            self.assertEqual(
                re.findall(r"<p class='muted'>(.*?)</p>", html_text)[-1],
                "Issued by: QA Issuer",
            )
            self.assertEqual([row for row in exported if row][-1], ["Issued by", "QA Issuer"])

    def test_accounting_statement_pdfs_omit_notes_and_end_with_issuer(self):
        with statement_database() as folder:
            app = self._app()
            exported_pdf = folder / "accounting-export.pdf"
            today = datetime.date.today().isoformat()
            with patch.object(main.filedialog, "asksaveasfilename", return_value=str(exported_pdf)), \
                    patch.object(main.messagebox, "showinfo"):
                app._export_statement()

            with patch.object(main.tempfile, "gettempdir", return_value=str(folder)), \
                    patch.object(app, "_view_pdf") as view_pdf, \
                    patch.object(main.messagebox, "showinfo"):
                app._view_statement_pdf(
                    SimpleNamespace(get=lambda: today),
                    SimpleNamespace(get=lambda: today),
                    SimpleNamespace(get=lambda: "All categories"),
                )

            self.assertTrue(exported_pdf.is_file())
            self.assertEqual(Path(view_pdf.call_args.args[0]).parent, folder)
            for path in (exported_pdf, view_pdf.call_args.args[0]):
                lines = _pdf_lines(path)
                self.assertTrue(lines)
                self._assert_clean("\n".join(lines))
                self.assertEqual(lines[-1], "Issued by: QA Issuer")


if __name__ == "__main__":
    unittest.main()
