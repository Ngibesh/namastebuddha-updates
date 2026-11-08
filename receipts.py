"""Branded receipt renderer with QR code and secure token.

The QR encodes a configurable HTTPS endpoint (receipt_base_url). When the local
receipt service is running, /receipts/<token> serves the PNG and /receipts/<token>/download
serves it as an attachment. Public deployment requires a real HTTPS host.
"""
import datetime
import os
import secrets
import socket
import sqlite3

from PIL import Image, ImageDraw, ImageFont
import qrcode

from database import DB_PATH, get_db, get_setting
from money import D, fmt, to_minor

APP_DIR = os.path.dirname(DB_PATH)
RECEIPT_DIR = os.path.join(APP_DIR, "receipts")
os.makedirs(RECEIPT_DIR, exist_ok=True)

W, H = 900, 1250
FONT_DIR = r"C:\Windows\Fonts"
REG = os.path.join(FONT_DIR, "segoeui.ttf")
BOLD = os.path.join(FONT_DIR, "segoeuib.ttf")
SEMI = os.path.join(FONT_DIR, "seguisb.ttf")


def _font(path, size):
    for candidate in (path, REG, os.path.join(FONT_DIR, "arial.ttf")):
        try:
            return ImageFont.truetype(candidate, size)
        except Exception:
            continue
    return ImageFont.load_default()


def _logo_path():
    base = os.path.dirname(os.path.abspath(__file__))
    for name in ("namaste logo.jpeg", "logo.png", "logo.jpg"):
        p = os.path.join(base, name)
        if os.path.exists(p):
            return p
    return None


def _text(draw, xy, text, font, fill="#111111"):
    draw.text(xy, str(text), font=font, fill=fill)


def _center(draw, y, text, font, fill="#111111"):
    bbox = draw.textbbox((0, 0), str(text), font=font)
    draw.text(((W - (bbox[2] - bbox[0])) / 2, y), str(text), font=font, fill=fill)


def _get_payment(payment_id):
    conn = get_db()
    try:
        row = conn.execute(
            """SELECT p.*, s.name AS student_name, s.admission_no, s.phone,
                      c.name AS course_name, sc.total_fee, sc.deposit, sc.balance
               FROM payments p
               LEFT JOIN students s ON p.student_id=s.id
               LEFT JOIN courses c ON p.course_id=c.id
               LEFT JOIN student_courses sc ON sc.student_id=p.student_id
                    AND sc.course_id=p.course_id AND sc.status='Active'
               WHERE p.id=? ORDER BY sc.id DESC LIMIT 1""",
            (payment_id,),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def _ensure_receipt_row(payment, token):
    conn = get_db()
    try:
        existing = conn.execute(
            "SELECT * FROM receipts WHERE payment_id=?", (payment["id"],)
        ).fetchone()
        if existing:
            if not existing["token"]:
                conn.execute("UPDATE receipts SET token=? WHERE id=?", (token, existing["id"]))
                conn.commit()
            return dict(existing)
        conn.execute(
            """INSERT INTO receipts(receipt_no,payment_id,student_id,token,amount_minor,created_at)
               VALUES(?,?,?,?,?,?)""",
            (
                payment["receipt_no"], payment["id"], payment["student_id"], token,
                to_minor(payment["amount"]),
                datetime.datetime.now().isoformat(timespec="seconds"),
            ),
        )
        conn.commit()
        return dict(conn.execute("SELECT * FROM receipts WHERE payment_id=?", (payment["id"],)).fetchone())
    finally:
        conn.close()


def get_lan_ip():
    """Return the best non-loopback IPv4 address for this PC."""
    candidates = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127."):
                candidates.append(ip)
    except Exception:
        pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            candidates.append(sock.getsockname()[0])
    except Exception:
        pass
    for ip in candidates:
        if ip and not ip.startswith("127.") and ip != "0.0.0.0":
            return ip
    return "127.0.0.1"


def receipt_base_url():
    """Return the phone-reachable receipt base URL.

    A loopback QR can never open on a phone. If the configured base points to
    localhost/127.0.0.1, use the PC LAN address instead. If the base points
    to 0.0.0.0, also replace it with the LAN address.
    """
    base = (get_setting("receipt_base_url", "http://127.0.0.1:8787") or "").strip().rstrip("/")
    if not base:
        base = f"http://{get_lan_ip()}:8787"
    host = get_setting("receipt_host", "127.0.0.1") or "127.0.0.1"
    base_host = base.split("://", 1)[-1].split(":", 1)[0].split("/", 1)[0]
    if base_host in ("127.0.0.1", "localhost", "0.0.0.0") or host in ("0.0.0.0", "::"):
        lan = get_lan_ip()
        if "://" in base:
            scheme, rest = base.split("://", 1)
            port_part = ""
            if ":" in rest.split("/", 1)[0]:
                port_part = ":" + rest.split("/", 1)[0].split(":", 1)[1]
            path = "/" + rest.split("/", 1)[1] if "/" in rest else ""
            base = f"{scheme}://{lan}{port_part}{path}".rstrip("/")
    return base


def public_url(token):
    # QR scans download the receipt image directly; the HTML page remains at
    # /receipts/{token} for verification.
    return f"{receipt_base_url()}/receipts/{token}/download.png"


def render_receipt(payment_id, base_url=None):
    payment = _get_payment(payment_id)
    if not payment:
        raise ValueError("Payment not found.")
    token = secrets.token_urlsafe(24)
    receipt = _ensure_receipt_row(payment, token)
    token = receipt["token"]

    url = (base_url or "").rstrip("/") + f"/receipts/{token}" if base_url else public_url(token)

    img = Image.new("RGB", (W, H), "white")
    draw = ImageDraw.Draw(img)
    navy = "#12224a"
    red = "#d9252a"
    grey = "#555555"
    light = "#e8ebf2"

    # Header band
    draw.rectangle([0, 0, W, 150], fill=navy)
    draw.rectangle([0, 150, W, 158], fill=red)
    logo_path = _logo_path()
    if logo_path:
        try:
            logo = Image.open(logo_path).convert("RGB").resize((105, 105))
            img.paste(logo, (40, 24))
        except Exception:
            pass
    _text(draw, (165, 30), "NAMASTE BUDDHA", _font(BOLD, 34), "white")
    _text(draw, (165, 72), "MOTOR DRIVING CENTER", _font(SEMI, 18), "#c9d3ea")
    _text(draw, (165, 98), "Budhanilkantha-12, Kaphan, Kathmandu", _font(REG, 13), "#c9d3ea")
    _text(draw, (165, 118), "9862217325 / 9801033781", _font(REG, 13), "#c9d3ea")
    _text(draw, (690, 34), "PAYMENT RECEIPT", _font(BOLD, 20), "white")
    _text(draw, (690, 62), f"No. {payment['receipt_no']}", _font(SEMI, 13), "#ffd7d8")

    y = 190
    _center(draw, y, "OFFICIAL PAYMENT RECEIPT", _font(BOLD, 24), navy)
    y += 48
    _text(draw, (55, y), f"Date: {payment['date']}", _font(REG, 15), grey)
    _text(draw, (520, y), f"Method: {payment['method']}", _font(REG, 15), grey)
    y += 40
    draw.line([55, y, W - 55, y], fill=light, width=2)
    y += 22

    rows = [
        ("Student", payment["student_name"] or "-"),
        ("Admission No", payment["admission_no"] or "-"),
        ("Course", payment["course_name"] or "General / multiple courses"),
    ]
    for label, value in rows:
        _text(draw, (55, y), label, _font(SEMI, 15), grey)
        _text(draw, (300, y), value, _font(REG, 16), "#111111")
        y += 34
    y += 8
    draw.rectangle([55, y, W - 55, y + 250], outline=light, width=2)
    y += 20
    _text(draw, (75, y), "AMOUNT DETAILS", _font(BOLD, 15), navy)
    y += 34

    total_fee = D(payment.get("total_fee") or 0)
    previous = D(payment.get("balance_before") or 0)
    paid_now = D(payment.get("amount") or 0)
    total_paid = D(payment.get("deposit") or 0)
    credit = D(payment.get("credit_after") or 0)
    due = D(payment.get("balance_after") or 0)

    details = [
        ("Total course fee", fmt(total_fee)),
        ("Previous balance", fmt(previous)),
        ("Amount paid now", fmt(paid_now)),
        ("Total amount paid", fmt(total_paid)),
        ("Credit available", fmt(credit)),
        ("Remaining amount due", fmt(due)),
    ]
    for label, value in details:
        _text(draw, (75, y), label, _font(REG, 15), grey)
        _text(draw, (560, y), value, _font(BOLD if "paid now" in label or "due" in label else REG, 15), navy if "due" in label else "#111111")
        y += 32

    y = 760
    if payment.get("notes"):
        _text(draw, (55, y), "Notes", _font(SEMI, 14), grey)
        _text(draw, (130, y), str(payment["notes"])[:90], _font(REG, 14), "#111111")
        y += 34
    _text(draw, (55, y), "Received with thanks. This receipt is computer generated.", _font(REG, 13), grey)

    # QR code
    qr = qrcode.QRCode(version=None, box_size=8, border=2)
    qr.add_data(url)
    qr.make(fit=True)
    qr_img = qr.make_image(fill_color="#12224a", back_color="white").convert("RGB")
    qr_img = qr_img.resize((190, 190))
    img.paste(qr_img, (W - 245, 965))
    _text(draw, (W - 245, 1162), "Scan to verify / download", _font(REG, 12), grey)

    # Signature
    draw.line([55, 1110, 330, 1110], fill="#999999", width=1)
    _text(draw, (55, 1120), "Authorized Signature", _font(REG, 13), grey)
    _text(draw, (55, 1180), "Namaste Buddha Motor Driving Center", _font(SEMI, 12), navy)

    safe_no = "".join(ch for ch in payment["receipt_no"] if ch.isalnum() or ch in "-_")
    png_path = os.path.join(RECEIPT_DIR, f"{safe_no}.png")
    img.save(png_path, "PNG")

    pdf_path = os.path.join(RECEIPT_DIR, f"{safe_no}.pdf")
    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.pdfgen import canvas as pdfcanvas
        c = pdfcanvas.Canvas(pdf_path, pagesize=A4)
        page_w, page_h = A4
        c.drawImage(png_path, 0, 0, width=page_w, height=page_h, preserveAspectRatio=True, anchor="c")
        c.showPage()
        c.save()
    except Exception:
        pdf_path = None

    conn = get_db()
    try:
        conn.execute(
            "UPDATE receipts SET file_path=?, pdf_path=?, remote_url=?, token=? WHERE payment_id=?",
            (png_path, pdf_path, url, token, payment_id),
        )
        conn.commit()
    finally:
        conn.close()

    return {
        "payment_id": payment_id,
        "receipt_no": payment["receipt_no"],
        "token": token,
        "url": url,
        "png": png_path,
        "pdf": pdf_path,
        "amount": float(paid_now),
        "due": float(due),
        "credit": float(credit),
    }


def get_receipt_by_token(token):
    conn = get_db()
    try:
        row = conn.execute("SELECT * FROM receipts WHERE token=?", (token,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def get_receipt_for_payment(payment_id):
    conn = get_db()
    try:
        row = conn.execute("SELECT * FROM receipts WHERE payment_id=?", (payment_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()
