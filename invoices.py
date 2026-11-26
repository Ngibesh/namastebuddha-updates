"""Branded invoice renderer.

Every invoice generated from the Billing section is rendered to PNG and PDF and
saved inside ``<app folder>/invoice``. The billing row keeps the last known file
paths so the desktop and the mobile API can open/download the same document.
"""
import datetime
import os
import sys
import threading

from PIL import Image, ImageDraw, ImageFont

from database import DB_PATH, get_db, get_setting, get_setting_on_connection
from money import D, fmt
from branding import display_number, clean_custom_bill_no
from receipts import (
    _cleanup_staged,
    _publish_staged_files,
    _queue_publication,
    _stage_document_file,
)

APP_DIR = os.path.dirname(DB_PATH)
INVOICE_DIR = os.path.join(APP_DIR, "invoice")
os.makedirs(INVOICE_DIR, exist_ok=True)

W, H = 900, 1250
FONT_DIR = r"C:\Windows\Fonts"
REG = os.path.join(FONT_DIR, "segoeui.ttf")
BOLD = os.path.join(FONT_DIR, "segoeuib.ttf")
SEMI = os.path.join(FONT_DIR, "seguisb.ttf")

NAVY = "#12224a"
RED = "#d9252a"
GREY = "#555555"
LIGHT = "#e8ebf2"
BUSINESS_NAME = "Namaste Buddha Driving Training Center"


def _font(path, size):
    for candidate in (path, REG, os.path.join(FONT_DIR, "arial.ttf")):
        try:
            return ImageFont.truetype(candidate, size)
        except Exception:
            continue
    return ImageFont.load_default()


def _logo_path():
    """Locate the logo in a dev checkout or a frozen PyInstaller bundle."""
    candidates = []
    for attr in ("_MEIPASS", "_MEIPASS2"):
        base = getattr(sys, attr, None)
        if base:
            candidates.append(base)
    candidates.append(os.path.dirname(os.path.abspath(__file__)))
    candidates.append(APP_DIR)
    candidates.append(os.path.dirname(APP_DIR))
    for base in candidates:
        for name in ("icon/main logo.jpeg", "main logo.jpeg",
                     "namaste logo.jpeg", "namaste-logo.jpeg", "logo.png", "logo.jpg"):
            p = os.path.join(base, name)
            if os.path.exists(p):
                return p
    return None


def _text(draw, xy, text, font, fill="#111111"):
    draw.text(xy, str(text), font=font, fill=fill)


def _center(draw, y, text, font, fill="#111111"):
    bbox = draw.textbbox((0, 0), str(text), font=font)
    draw.text(((W - (bbox[2] - bbox[0])) / 2, y), str(text), font=font, fill=fill)


def _right(draw, x, y, text, font, fill="#111111"):
    bbox = draw.textbbox((0, 0), str(text), font=font)
    draw.text((x - (bbox[2] - bbox[0]), y), str(text), font=font, fill=fill)


def safe_name(value):
    cleaned = "".join(ch for ch in str(value or "") if ch.isalnum() or ch in "-_")
    return cleaned or "invoice"


def invoice_paths(invoice_no):
    base = safe_name(invoice_no)
    return (
        os.path.join(INVOICE_DIR, f"{base}.png"),
        os.path.join(INVOICE_DIR, f"{base}.pdf"),
    )


# Startup backfill and an on-demand Open Invoice can target the same missing
# document. Striped locks serialize each document without blocking unrelated
# invoice renders behind one global lock.
_MISSING_RENDER_LOCKS = tuple(threading.Lock() for _ in range(64))


def _missing_render_lock(billing_id):
    return _MISSING_RENDER_LOCKS[int(billing_id) % len(_MISSING_RENDER_LOCKS)]


def _folder_names(folder):
    """Take one filename snapshot, without a stat/network call for every row."""
    try:
        with os.scandir(folder) as entries:
            return {entry.name for entry in entries}
    except OSError:
        # Older/external folders may reject enumeration. Preserve the original
        # per-path existence check as a safe fallback.
        return None


def _invoice_pair_exists(invoice_no, available_names=None):
    png_path, pdf_path = invoice_paths(invoice_no)
    if available_names is not None:
        return (os.path.basename(png_path) in available_names
                and os.path.basename(pdf_path) in available_names)
    return os.path.exists(png_path) and os.path.exists(pdf_path)


def _get_invoice_on_connection(conn, billing_id):
    row = conn.execute(
        """SELECT b.*, s.name AS student_name, s.admission_no, s.phone,
                  s.address AS student_address
           FROM billing b LEFT JOIN students s ON b.student_id=s.id
           WHERE b.id=?""",
        (billing_id,),
    ).fetchone()
    return dict(row) if row else None


def _get_invoice(billing_id):
    conn = get_db()
    try:
        return _get_invoice_on_connection(conn, billing_id)
    finally:
        conn.close()


def invoice_summary(billing_id):
    """Return total/paid/due/credit for an invoice (safe when fields are null)."""
    inv = _get_invoice(billing_id)
    if not inv:
        return None
    total = D(inv.get("total") or 0)
    paid = D(inv.get("paid") or 0)
    due = D(inv.get("due") if inv.get("due") is not None else max(D(0), total - paid))
    credit = max(D(0), paid - total)
    inv["total"] = float(total)
    inv["paid"] = float(paid)
    inv["due"] = float(due)
    inv["credit"] = float(credit)
    return inv


def _creator_name(inv, conn=None):
    def company_name():
        if conn is not None:
            return get_setting_on_connection(conn, "company_name", BUSINESS_NAME)
        return get_setting("company_name", BUSINESS_NAME)

    return (
        str(inv.get("issued_by") or "").strip()
        or str(company_name()).strip()
        or BUSINESS_NAME
    )


def render_invoice(billing_id, conn=None):
    """Render an invoice, optionally on a caller-owned write transaction."""
    inv = (_get_invoice_on_connection(conn, billing_id)
           if conn is not None else _get_invoice(billing_id))
    if not inv:
        raise ValueError("Invoice not found.")

    def setting(key, default=None):
        if conn is not None:
            return get_setting_on_connection(conn, key, default)
        return get_setting(key, default)

    invoice_no = inv.get("invoice_no") or f"INV-{billing_id}"
    total = D(inv.get("total") or 0)
    amount = D(inv.get("amount") or 0)
    discount = D(inv.get("discount") or 0)
    tax = D(inv.get("tax") or 0)
    paid = D(inv.get("paid") or 0)
    due = D(inv.get("due") if inv.get("due") is not None else max(D(0), total - paid))
    credit = max(D(0), paid - total)
    status = inv.get("status") or ("Paid" if due <= 0 else ("Partial" if paid > 0 else "Issued"))

    img = Image.new("RGB", (W, H), "white")
    draw = ImageDraw.Draw(img)

    # Header band
    draw.rectangle([0, 0, W, 150], fill=NAVY)
    draw.rectangle([0, 150, W, 158], fill=RED)
    logo_path = _logo_path()
    if logo_path:
        try:
            logo = Image.open(logo_path).convert("RGB").resize((105, 105))
            img.paste(logo, (40, 24))
        except Exception:
            pass
    _text(draw, (165, 26), "NAMASTE BUDDHA", _font(BOLD, 30), "white")
    _text(draw, (165, 64), BUSINESS_NAME.upper(), _font(SEMI, 17), "#c9d3ea")
    company_address = setting("company_address", "Budhanilkantha-12, Kaphan, Kathmandu")
    company_phone = setting("company_phone", "9862217325 / 9801033781")
    _text(draw, (165, 94), str(company_address)[:52], _font(REG, 13), "#c9d3ea")
    _text(draw, (165, 116), str(company_phone)[:52], _font(REG, 13), "#c9d3ea")
    _text(draw, (700, 30), "INVOICE", _font(BOLD, 24), "white")
    _text(draw, (700, 62), f"No. {display_number(invoice_no)}", _font(SEMI, 13), "#ffd7d8")
    _text(draw, (700, 82), f"Date: {inv.get('date') or datetime.date.today().isoformat()}",
          _font(REG, 12), "#ffd7d8")

    y = 188
    _center(draw, y, "TAX INVOICE", _font(BOLD, 24), NAVY)
    y += 46
    _text(draw, (55, y), "BILLED TO", _font(BOLD, 13), NAVY)
    y += 24
    _text(draw, (55, y), inv.get("student_name") or "-", _font(BOLD, 18), "#111111")
    y += 26
    custom_bill_no = clean_custom_bill_no(inv.get("custom_bill_no"))
    _text(draw, (55, y), f"Admission: {inv.get('admission_no') or '-'}", _font(REG, 14), GREY)
    _text(draw, (400, y), f"Phone: {inv.get('phone') or '-'}", _font(REG, 14), GREY)
    y += 22
    if custom_bill_no:
        _text(draw, (55, y), f"Bill No: {custom_bill_no}", _font(REG, 14), GREY)
        y += 22
    _text(draw, (55, y), f"Address: {(inv.get('student_address') or '-')[:60]}", _font(REG, 14), GREY)
    y += 30

    # Items table
    draw.rectangle([55, y, W - 55, y + 250], outline=LIGHT, width=2)
    y += 18
    _text(draw, (75, y), "PARTICULARS", _font(BOLD, 14), NAVY)
    _right(draw, W - 75, y, "AMOUNT", _font(BOLD, 14), NAVY)
    y += 30
    draw.line([75, y, W - 75, y], fill=LIGHT, width=1)
    y += 16

    package_name = str(inv.get("package_name") or "").strip()
    items = [(package_name or "Course / training fee", amount)]
    if tax:
        items.append(("Additional charges / tax", tax))
    if discount:
        items.append(("Discount", -discount))
    for label, value in items:
        _text(draw, (75, y), label, _font(REG, 15), "#111111")
        _right(draw, W - 75, y, fmt(value), _font(REG, 15), "#111111")
        y += 32

    y += 6
    draw.line([75, y, W - 75, y], fill=LIGHT, width=1)
    y += 14
    totals = [
        ("Total payable", fmt(total), True),
        ("Amount paid", fmt(paid), False),
        ("Remaining due", fmt(due), True),
        ("Credit balance", fmt(credit), False),
    ]
    for label, value, strong in totals:
        _text(draw, (75, y), label, _font(BOLD if strong else REG, 15), GREY)
        _right(draw, W - 75, y, value, _font(BOLD if strong else REG, 16), NAVY if strong else "#111111")
        y += 32

    y += 10
    _text(draw, (55, y), f"Status: {status}", _font(SEMI, 15), NAVY)
    y += 28
    issued_by = _creator_name(inv, conn=conn)

    # Footer
    footer = setting("receipt_footer", f"Thank you for choosing {BUSINESS_NAME}")
    draw.line([55, 1080, W - 55, 1080], fill=LIGHT, width=2)
    _center(draw, 1100, str(footer)[:80], _font(REG, 13), GREY)
    draw.line([55, 1160, 330, 1160], fill="#999999", width=1)
    _text(draw, (55, 1170), "Authorized Signature", _font(REG, 13), GREY)
    _text(draw, (55, 1205), BUSINESS_NAME, _font(SEMI, 12), NAVY)
    _text(draw, (55, 1228), f"Issued by: {issued_by}"[:90], _font(SEMI, 14), GREY)

    png_path, pdf_path = invoice_paths(invoice_no)
    staged_files = []
    try:
        staged_png = _stage_document_file(
            png_path, lambda path: img.save(path, "PNG"),
        )
        staged_files.append((staged_png, png_path))

        def write_pdf(path):
            from reportlab.lib.pagesizes import A4
            from reportlab.pdfgen import canvas as pdfcanvas
            c = pdfcanvas.Canvas(path, pagesize=A4)
            page_w, page_h = A4
            c.drawImage(staged_png, 0, 0, width=page_w, height=page_h,
                        preserveAspectRatio=True, anchor="c")
            c.showPage()
            c.save()

        staged_pdf = _stage_document_file(pdf_path, write_pdf)
        staged_files.append((staged_pdf, pdf_path))
        saved_pdf = pdf_path

        if conn is None:
            invoice_conn = get_db()
            try:
                try:
                    invoice_conn.execute(
                        "UPDATE billing SET invoice_png=?, invoice_pdf=? WHERE id=?",
                        (png_path, saved_pdf, billing_id),
                    )
                    invoice_conn.commit()
                except Exception:
                    # Older databases may not have the columns yet; the files still exist.
                    invoice_conn.rollback()
            finally:
                invoice_conn.close()
            _publish_staged_files(staged_files)
        else:
            conn.execute(
                "UPDATE billing SET invoice_png=?, invoice_pdf=? WHERE id=?",
                (png_path, saved_pdf, billing_id),
            )
            _queue_publication(
                conn,
                "SELECT 1 FROM billing WHERE id=? AND invoice_png IS ? AND invoice_pdf IS ?",
                (billing_id, png_path, saved_pdf),
                staged_files,
            )
    except BaseException:
        _cleanup_staged(staged_files)
        raise

    return {
        "billing_id": billing_id,
        "invoice_no": invoice_no,
        "png": png_path,
        "pdf": saved_pdf,
        "folder": INVOICE_DIR,
        "total": float(total),
        "paid": float(paid),
        "due": float(due),
        "credit": float(credit),
        "status": status,
        "issued_by": issued_by,
        "custom_bill_no": custom_bill_no,
        "package_name": package_name,
    }


def get_invoice_files(billing_id):
    """Return existing invoice files, rendering them if necessary."""
    inv = _get_invoice(billing_id)
    if not inv:
        return None
    png_path, pdf_path = invoice_paths(inv.get("invoice_no"))
    if not _invoice_pair_exists(inv.get("invoice_no")):
        with _missing_render_lock(billing_id):
            # Re-check after waiting: the startup worker may have finished it.
            if not _invoice_pair_exists(inv.get("invoice_no")):
                try:
                    render_invoice(billing_id)
                except Exception:
                    pass
    return {
        "invoice_no": inv.get("invoice_no"),
        "student_name": inv.get("student_name"),
        "png": png_path if os.path.exists(png_path) else None,
        "pdf": pdf_path if os.path.exists(pdf_path) else None,
        "folder": INVOICE_DIR,
    }


def delete_invoice_files(invoice_no):
    removed = []
    for path in invoice_paths(invoice_no):
        try:
            if path and os.path.exists(path):
                os.remove(path)
                removed.append(path)
        except Exception:
            pass
    return removed


def render_missing_invoices(limit=500):
    """Render invoice files for billing rows that do not have them yet.

    Called once at application startup so every existing invoice ends up in the
    invoice folder, not just invoices created after this feature was added.
    """
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT id, invoice_no FROM billing ORDER BY id LIMIT ?", (limit,)
        ).fetchall()
    finally:
        conn.close()
    available_names = _folder_names(INVOICE_DIR)
    rendered = 0
    for row in rows:
        if _invoice_pair_exists(row["invoice_no"], available_names):
            continue
        with _missing_render_lock(row["id"]):
            # The snapshot can become stale while another thread renders.
            if _invoice_pair_exists(row["invoice_no"]):
                continue
            try:
                render_invoice(row["id"])
                rendered += 1
            except Exception:
                continue
    return rendered
