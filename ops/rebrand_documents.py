"""Regenerate existing invoice/receipt documents with current branding.

This is additive maintenance: it never deletes records or changes balances.
Existing receipt tokens and QR URLs are preserved.
"""
import os
import sys
import time

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

from database import get_db  # noqa: E402
from invoices import BUSINESS_NAME, render_invoice  # noqa: E402
from receipts import render_receipt  # noqa: E402


def receipt_base(remote_url):
    """Recover the original base URL so existing QR URLs stay unchanged."""
    value = (remote_url or "").strip()
    marker = "/receipts/"
    if marker in value:
        return value.rsplit(marker, 1)[0].rstrip("/") or None
    return value.rstrip("/") or None


def main():
    started = time.time()
    inv_ok = inv_fail = 0
    rec_ok = rec_fail = 0
    errors = []

    conn = get_db()
    try:
        # Only replace the legacy default wording; custom owner text is preserved.
        conn.execute(
            "UPDATE settings SET value=? WHERE key='company_name' AND value=?",
            (BUSINESS_NAME, "Namaste Buddha Motor Driving Center"),
        )
        conn.execute(
            "UPDATE settings SET value=? WHERE key='receipt_footer' AND value=?",
            (f"Thank you for choosing {BUSINESS_NAME}",
             "Thank you for choosing Namaste Buddha Motor Driving Center"),
        )
        conn.commit()
        billing_ids = [r[0] for r in conn.execute("SELECT id FROM billing ORDER BY id")]
        receipts = conn.execute(
            "SELECT payment_id, remote_url FROM receipts "
            "WHERE payment_id IS NOT NULL ORDER BY payment_id"
        ).fetchall()
    finally:
        conn.close()

    for billing_id in billing_ids:
        try:
            render_invoice(billing_id)
            inv_ok += 1
        except Exception as exc:
            inv_fail += 1
            if len(errors) < 20:
                errors.append(f"invoice {billing_id}: {type(exc).__name__}: {exc}")

    for row in receipts:
        try:
            render_receipt(row["payment_id"], base_url=receipt_base(row["remote_url"]))
            rec_ok += 1
        except Exception as exc:
            rec_fail += 1
            if len(errors) < 20:
                errors.append(f"receipt payment {row['payment_id']}: {type(exc).__name__}: {exc}")

    print(f"INVOICES_OK={inv_ok} FAIL={inv_fail}")
    print(f"RECEIPTS_OK={rec_ok} FAIL={rec_fail}")
    print(f"ELAPSED_SEC={time.time() - started:.1f}")
    for line in errors:
        print("ERROR " + line)
    return 0 if inv_fail == 0 and rec_fail == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
