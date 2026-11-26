"""Smoke-test the embedded desktop PDF viewer with real generated documents.

Opens the viewer for an invoice, a receipt, and a statement generated from the
live database, verifies that PDFium rendered a canvas image, then closes all
windows. No financial data is written and no fake records are created.
"""
import glob
import os
import sys
import tempfile
import time
import tkinter as tk

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import main  # noqa: E402
import server  # noqa: E402


def build_sources():
    sources = []
    invoices = sorted(glob.glob(os.path.join(ROOT, "invoice", "*.pdf")))
    if invoices:
        sources.append(("invoice", invoices[-1]))
    receipt = os.path.join(tempfile.gettempdir(), "nb_receipt_verify", "sample-pdf-ne.pdf")
    if os.path.exists(receipt):
        sources.append(("receipt", receipt))
    try:
        statement_data = server._statement_data("2026-01-01", "2026-12-31")
        statement_bytes = server._render_statement_pdf(statement_data)
        statement_path = os.path.join(tempfile.gettempdir(), "nb_smoke_statement.pdf")
        with open(statement_path, "wb") as handle:
            handle.write(statement_bytes)
        sources.append(("statement", statement_path))
    except Exception as exc:
        print("STATEMENT_SOURCE_ERROR=" + type(exc).__name__)
    return sources


def main_test():
    root = tk.Tk()
    root.withdraw()
    app = main.App.__new__(main.App)
    app.root = root
    app.THEME = main.THEMES["light"]
    failures = 0
    for label, path in build_sources():
        try:
            app._view_pdf(path, f"Smoke: {label}")
            root.update()
            deadline = time.time() + 3
            opened = False
            rendered = False
            while time.time() < deadline:
                root.update()
                for child in root.winfo_children():
                    if isinstance(child, tk.Toplevel) and f"Smoke: {label}" in child.title():
                        opened = True
                        for widget in child.winfo_children():
                            if isinstance(widget, tk.Canvas) and getattr(widget, "image", None) is not None:
                                rendered = True
                if opened and rendered:
                    break
                time.sleep(0.05)
            print(f"PDF_VIEWER_{label.upper()}: open={opened} rendered={rendered}")
            if not opened or not rendered:
                failures += 1
            for child in list(root.winfo_children()):
                if isinstance(child, tk.Toplevel):
                    child.destroy()
        except Exception as exc:
            print(f"PDF_VIEWER_{label.upper()}: ERROR {type(exc).__name__}: {exc}")
            failures += 1
    root.destroy()
    print(f"PDF_VIEWER_FAILURES={failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main_test())
