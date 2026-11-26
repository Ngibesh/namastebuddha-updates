"""Re-render stored receipts so their printed QR points at the current public host.

This is a non-destructive repair: it keeps each receipt number, token, payment
link and stored financial values. It only regenerates the PNG/PDF image files
and the remote_url field using the currently reachable public base URL.

Usage:
  python ops/fix_receipt_qr.py           # only receipts whose QR host is stale
  python ops/fix_receipt_qr.py --all     # regenerate every stored receipt
"""
import os
import sys
import urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from receipts import get_db, receipt_base_url, render_receipt  # noqa: E402


def host_of(value):
    try:
        return urllib.parse.urlparse(value or "").netloc.lower()
    except Exception:
        return ""


def main():
    force_all = "--all" in sys.argv[1:]
    current = host_of(receipt_base_url())
    if not current:
        print("RESULT=NO_PUBLIC_BASE")
        return 2

    conn = get_db()
    try:
        rows = list(conn.execute(
            "SELECT payment_id, remote_url FROM receipts ORDER BY id"
        ))
    finally:
        conn.close()

    stale = [pid for pid, url in rows
             if force_all or host_of(url) != current]
    ok = failed = 0
    for idx, pid in enumerate(stale, 1):
        try:
            render_receipt(pid)
            ok += 1
        except Exception as exc:
            failed += 1
            # Never print receipt tokens, URLs, or customer details.
            print("FAIL_PAYMENT_ID={} ERROR={}".format(pid, type(exc).__name__))
        if idx % 100 == 0:
            print("PROGRESS={}/{}".format(idx, len(stale)))

    print("CURRENT_HOST=" + current)
    print("TOTAL={}".format(len(rows)))
    print("REGENERATED={}".format(ok))
    print("FAILED={}".format(failed))
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
