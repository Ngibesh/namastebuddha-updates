"""Read-only verification of receipt HTML, QR, PNG, JPG and PDF routes.

Never prints receipt tokens. Writes only anonymous sample files to the system
temp directory for optional visual inspection.
"""
import os
import sqlite3
import tempfile
import urllib.error
import urllib.request

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 8787


def main():
    conn = sqlite3.connect(
        "file:" + BASE.replace("\\", "/") + "/erp.db?mode=ro", uri=True
    )
    try:
        token = conn.execute("SELECT token FROM receipts ORDER BY id DESC LIMIT 1").fetchone()[0]
    finally:
        conn.close()

    outdir = os.path.join(tempfile.gettempdir(), "nb_receipt_verify")
    os.makedirs(outdir, exist_ok=True)
    checks = [
        ("page-en", f"/receipts/{token}?lang=en", "text/html", b"<html"),
        ("page-ne", f"/receipts/{token}?lang=ne", "text/html", "data-ne=\"आधिकारिक".encode("utf-8")),
        ("png", f"/receipts/{token}/image.png", "image/png", b"\x89PNG\r\n\x1a\n"),
        ("jpg-en", f"/receipts/{token}/download.jpg?lang=en", "image/jpeg", b"\xff\xd8\xff"),
        ("jpg-ne", f"/receipts/{token}/download.jpg?lang=ne", "image/jpeg", b"\xff\xd8\xff"),
        ("pdf-en", f"/receipts/{token}/download.pdf?lang=en", "application/pdf", b"%PDF-"),
        ("pdf-ne", f"/receipts/{token}/download.pdf?lang=ne", "application/pdf", b"%PDF-"),
        ("qr", f"/receipts/{token}/qr.png?download=1", "image/png", b"\x89PNG\r\n\x1a\n"),
    ]
    for name, path, expected_type, signature in checks:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{PORT}{path}", timeout=60) as response:
                body = response.read()
                content_type = response.headers.get("content-type", "")
                fallback = response.headers.get("X-Receipt-Language", "-")
                signature_ok = (signature in body[:20000]) if expected_type == "text/html" else (
                    body[: len(signature)] == signature
                )
                passed = signature_ok and expected_type in content_type
                print(
                    f"{name:8s} HTTP={response.status} TYPE={content_type} "
                    f"BYTES={len(body)} SIG={signature_ok} FALLBACK={fallback} PASS={passed}"
                )
                if name in ("jpg-ne", "pdf-ne", "page-ne"):
                    ext = {"jpg-ne": "jpg", "pdf-ne": "pdf", "page-ne": "html"}[name]
                    with open(os.path.join(outdir, f"sample-{name}.{ext}"), "wb") as handle:
                        handle.write(body)
        except urllib.error.HTTPError as exc:
            print(f"{name:8s} HTTP={exc.code} PASS=False")
        except Exception as exc:
            print(f"{name:8s} ERR={type(exc).__name__}:{exc} PASS=False")
    pdf_path = os.path.join(outdir, "sample-pdf-ne.pdf")
    try:
        import pypdfium2 as pdfium

        document = pdfium.PdfDocument(pdf_path)
        text = document[0].get_textpage().get_text_range()
        print("PDF_NE_HAS_DEVANAGARI=" + str("आधिकारिक" in text or "रसिद" in text))
    except Exception as exc:
        print("PDF_NE_TEXT_CHECK_UNAVAILABLE=" + type(exc).__name__)
    print("SAMPLE_DIR=" + outdir)


if __name__ == "__main__":
    main()
