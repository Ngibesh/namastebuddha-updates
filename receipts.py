"""Branded receipt renderer with QR code and secure token.

The QR encodes a configurable HTTPS endpoint (receipt_base_url). When the local
receipt service is running, /receipts/<token> serves the PNG and /receipts/<token>/download
serves it as an attachment. Public deployment requires a real HTTPS host.
"""
import datetime
import json
import os
import re
import secrets
import shutil
import socket
import sys
import tempfile
import threading
import time

from PIL import Image, ImageDraw, ImageFont
import qrcode

from database import DB_PATH, get_db, get_setting, get_setting_on_connection
from money import D, fmt, from_minor, to_minor
from branding import display_number, clean_custom_bill_no

APP_DIR = os.path.dirname(DB_PATH)
RECEIPT_DIR = os.path.join(APP_DIR, "receipts")
os.makedirs(RECEIPT_DIR, exist_ok=True)

W, H = 900, 1250
BUSINESS_NAME = "Namaste Buddha Driving Training Center"
FONT_DIR = r"C:\Windows\Fonts"
REG = os.path.join(FONT_DIR, "segoeui.ttf")
BOLD = os.path.join(FONT_DIR, "segoeuib.ttf")
SEMI = os.path.join(FONT_DIR, "seguisb.ttf")

# Concurrent startup repairs must not both write the same receipt after
# observing the same missing file. Stripes avoid blocking unrelated payments.
_MISSING_RENDER_LOCKS = tuple(threading.Lock() for _ in range(64))


# Document files are replaced under a striped lock so concurrent renders of the
# same receipt/invoice cannot interleave the PNG and PDF replacements.
_DOCUMENT_LOCKS = tuple(threading.Lock() for _ in range(64))


def _document_lock(files):
    key = tuple(os.path.normcase(os.path.abspath(final)) for _staged, final in files)
    return _DOCUMENT_LOCKS[hash(key) % len(_DOCUMENT_LOCKS)]


def _unlink_staged(path):
    if not path:
        return
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    except OSError:
        pass


def _cleanup_staged(files):
    for staged, _final in files:
        _unlink_staged(staged)


def _stage_document_file(final_path, writer):
    """Write beside the final file so ``os.replace`` stays on one filesystem."""
    folder = os.path.dirname(final_path) or "."
    os.makedirs(folder, exist_ok=True)
    fd, staged = tempfile.mkstemp(
        prefix="." + os.path.basename(final_path) + ".",
        suffix=".tmp",
        dir=folder,
    )
    os.close(fd)
    try:
        writer(staged)
    except BaseException:
        _unlink_staged(staged)
        raise
    return staged


def _backup_document_file(final_path):
    if not os.path.exists(final_path):
        return None
    fd, backup = tempfile.mkstemp(
        prefix="." + os.path.basename(final_path) + ".",
        suffix=".bak",
        dir=os.path.dirname(final_path) or ".",
    )
    os.close(fd)
    try:
        shutil.copy2(final_path, backup)
    except BaseException:
        _unlink_staged(backup)
        raise
    return backup


def _publish_staged_files(files):
    with _document_lock(files):
        backups = []
        replaced = []
        try:
            for _staged, final in files:
                backups.append((final, _backup_document_file(final)))
            for staged, final in files:
                os.replace(staged, final)
                replaced.append(final)
        except BaseException:
            backup_by_path = {os.path.normcase(os.path.abspath(path)): backup
                              for path, backup in backups}
            restored = set()
            replaced_keys = {os.path.normcase(os.path.abspath(path)) for path in replaced}
            for final in reversed(replaced):
                key = os.path.normcase(os.path.abspath(final))
                backup = backup_by_path.get(key)
                try:
                    if backup:
                        os.replace(backup, final)
                    else:
                        _unlink_staged(final)
                except OSError:
                    continue
                restored.add(key)
            _cleanup_staged(files)
            for final, backup in backups:
                key = os.path.normcase(os.path.abspath(final))
                if backup and key in replaced_keys and key not in restored:
                    continue
                _unlink_staged(backup)
            raise
        else:
            for _final, backup in backups:
                _unlink_staged(backup)


def _queue_publication(conn, verify_sql, verify_params, files):
    def finish(committed):
        matches = False
        if committed:
            try:
                matches = conn.execute(verify_sql, verify_params).fetchone() is not None
            except Exception:
                matches = False
        if matches:
            _publish_staged_files(files)
        else:
            _cleanup_staged(files)

    if not hasattr(conn, "add_document_callback"):
        raise TypeError("Transactional document rendering requires an ERPConnection")
    conn.add_document_callback(finish)


def _missing_render_lock(payment_id):
    return _MISSING_RENDER_LOCKS[int(payment_id) % len(_MISSING_RENDER_LOCKS)]


def _path_key(path):
    return os.path.normcase(os.path.abspath(path))


def _folder_paths(folder):
    """Snapshot full paths once instead of probing every database row."""
    try:
        with os.scandir(folder) as entries:
            return {_path_key(os.path.join(folder, entry.name)) for entry in entries}
    except OSError:
        return None


def _receipt_file_exists(path, available_paths=None):
    if not path:
        return False
    if available_paths is not None:
        return _path_key(path) in available_paths
    return os.path.exists(path)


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


def _get_payment_on_connection(conn, payment_id):
    row = conn.execute(
        """SELECT p.*, s.name AS student_name, s.admission_no, s.phone,
                  c.name AS course_name, sc.total_fee, sc.deposit, sc.balance
           FROM payments p
           LEFT JOIN students s ON s.id=p.student_id
           LEFT JOIN courses c ON c.id=p.course_id
           LEFT JOIN student_courses sc ON sc.student_id=p.student_id
                AND sc.course_id=p.course_id AND sc.status='Active'
           WHERE p.id=? ORDER BY sc.id DESC LIMIT 1""",
        (payment_id,),
    ).fetchone()
    return dict(row) if row else None


def _get_payment(payment_id):
    conn = get_db()
    try:
        return _get_payment_on_connection(conn, payment_id)
    finally:
        conn.close()


def ensure_receipt_on_connection(conn, payment, token):
    """Create/reuse the receipt row on a caller-owned transaction."""
    existing = conn.execute(
        "SELECT * FROM receipts WHERE payment_id=?", (payment["id"],)
    ).fetchone()
    if existing:
        if not existing["token"]:
            conn.execute("UPDATE receipts SET token=? WHERE id=?", (token, existing["id"]))
            existing = conn.execute(
                "SELECT * FROM receipts WHERE payment_id=?", (payment["id"],)
            ).fetchone()
        return dict(existing)
    custom_bill_no = clean_custom_bill_no(payment.get("custom_bill_no"))
    created_at = datetime.datetime.now().isoformat(timespec="seconds")
    try:
        conn.execute(
            """INSERT INTO receipts(receipt_no,payment_id,student_id,token,amount_minor,created_at,custom_bill_no)
               VALUES(?,?,?,?,?,?,?)""",
            (
                payment["receipt_no"], payment["id"], payment["student_id"], token,
                to_minor(payment["amount"]), created_at, custom_bill_no,
            ),
        )
    except Exception:
        conn.execute(
            """INSERT INTO receipts(receipt_no,payment_id,student_id,token,amount_minor,created_at)
               VALUES(?,?,?,?,?,?)""",
            (
                payment["receipt_no"], payment["id"], payment["student_id"], token,
                to_minor(payment["amount"]), created_at,
            ),
        )
    return dict(conn.execute("SELECT * FROM receipts WHERE payment_id=?", (payment["id"],)).fetchone())


def _ensure_receipt_row(payment, token):
    conn = get_db()
    try:
        receipt = ensure_receipt_on_connection(conn, payment, token)
        conn.commit()
        return receipt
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


_TUNNEL_LOG = os.path.join(APP_DIR, "ops", "cloudflared_tunnel.log")
_LEGACY_TUNNEL_LOG = os.path.join(os.environ.get("USERPROFILE", os.path.expanduser("~")), "cloudflared.log")
_tunnel_cache = {"url": "", "at": 0.0}


def _tunnel_alive(base):
    try:
        import urllib.request
        with urllib.request.urlopen(base.rstrip("/") + "/health", timeout=2) as resp:
            if not (200 <= resp.status < 300):
                return False
            body = resp.read(4096).decode("utf-8", "replace")
            return '"service":"namaste-buddha"' in body.replace(" ", "")
    except Exception:
        return False


def _live_tunnel_url():
    """Newest trycloudflare URL that currently answers /health.

    The quick tunnel rotates its address on every restart, so public_url.txt
    can lag behind. Reading the tunnel log (newest last) and probing it keeps
    fresh QR codes pointing at a reachable host within about a minute.
    """
    now = time.time()
    if now - _tunnel_cache["at"] < 45:
        return _tunnel_cache["url"]
    found = ""
    for log_path in (_TUNNEL_LOG, _LEGACY_TUNNEL_LOG):
        try:
            with open(log_path, "r", encoding="utf-8", errors="ignore") as fh:
                urls = re.findall(r"https://(?!api\.)[a-z0-9-]+\.trycloudflare\.com", fh.read())
            for candidate in reversed(urls[-5:]):
                if _tunnel_alive(candidate):
                    found = candidate
                    break
        except OSError:
            pass
        if found:
            break
    _tunnel_cache.update(url=found, at=now)
    return found


def _public_url_override():
    """Return an operator-provided public base URL, if any.

    Order: NAMASTE_PUBLIC_URL env var, newest reachable tunnel from the
    cloudflared log, then ``public_url.txt`` in the app folder (rewritten by
    the tunnel watchdog). Only non-loopback values are honored.
    """
    candidates = []
    env = (os.environ.get("NAMASTE_PUBLIC_URL") or "").strip()
    if env:
        candidates.append(env)
    live = _live_tunnel_url()
    if live:
        candidates.append(live)
    try:
        with open(os.path.join(APP_DIR, "public_url.txt"), "r", encoding="utf-8") as fh:
            candidates.append(fh.read().strip())
    except Exception:
        pass
    for name in ("tunnel_url.txt", "TUNNEL-URL.txt"):
        try:
            with open(os.path.join(APP_DIR, name), "r", encoding="utf-8") as fh:
                val = fh.read().strip()
                if val:
                    candidates.append(val)
        except Exception:
            pass
    try:
        import re as _re
        with open(os.path.join(APP_DIR, "tunnel_url.txt"), "r", encoding="utf-8") as fh:
            m = _re.findall(r"https://(?!api\.)[A-Za-z0-9-]+\.trycloudflare\.com", fh.read())
            if m:
                candidates.append(m[-1])
    except Exception:
        pass
    for value in candidates:
        if not value:
            continue
        base = value.rstrip("/")
        host = base.split("://", 1)[-1].split(":", 1)[0].split("/", 1)[0]
        if host and host not in ("127.0.0.1", "localhost", "0.0.0.0"):
            return base
    return ""


def receipt_base_url(conn=None):
    """Return the phone-reachable receipt base URL.

    A loopback QR can never open on a phone. The public override (tunnel or
    permanent host) wins; otherwise use the configured base and rewrite
    loopback/0.0.0.0 hosts to the PC LAN address. When ``conn`` is supplied,
    settings are read from that connection's transaction snapshot.
    """
    def setting(key, default=None):
        if conn is not None:
            return get_setting_on_connection(conn, key, default)
        return get_setting(key, default)

    override = _public_url_override()
    if override:
        return override
    base = (setting("receipt_base_url", "") or "").strip().rstrip("/")
    if not base:
        base = _public_url_override()
    if not base:
        try:
            import urllib.request as _ur
            with _ur.urlopen("http://127.0.0.1:8789/health", timeout=2) as _r:
                if _r.status == 200:
                    _h = json.loads(_r.read().decode("utf-8", "ignore") or "{}")
                    if _h.get("public") and _h["public"].lower().startswith("https://"):
                        base = _h["public"].rstrip("/")
        except Exception:
            base = ""
    if not base:
        base = f"http://{get_lan_ip()}:8787"
    host = setting("receipt_host", "127.0.0.1") or "127.0.0.1"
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


def public_url(token, conn=None):
    return f"{receipt_base_url(conn=conn)}/receipts/{token}"


def public_qr_url(token, conn=None):
    return f"{receipt_base_url(conn=conn)}/receipts/{token}/admission"


_PRIVATE_HOST = re.compile(
    r"^(10\.|127\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|169\.254\.|localhost$|0\.0\.0\.0$)"
)


def _creator_name(payment, conn=None):
    def company_name():
        if conn is not None:
            return get_setting_on_connection(conn, "company_name", BUSINESS_NAME)
        return get_setting("company_name", BUSINESS_NAME)

    return (
        str(payment.get("issued_by") or "").strip()
        or str(company_name()).strip()
        or BUSINESS_NAME
    )


def _qr_payload(payment, url, due, paid_now, conn=None):
    """Never-dead QR: a link only when the link can actually open anywhere.

    A LAN or loopback URL leads a customer to a browser error page once they
    leave the office Wi-Fi. In that case the QR stores the receipt as text so
    every scanner (online or offline, no app) shows the real numbers.
    """
    host = url.split("://", 1)[-1].split("/", 1)[0].split(":", 1)[0].lower()
    if url.startswith("https://") and not _PRIVATE_HOST.match(host):
        return url, "Scan for digital admission"
    lines = [
        "NAMASTE BUDDHA " + BUSINESS_NAME,
        "Budhanilkantha-12, Kathmandu",
        "9862217325 / 9801033781",
        "RECEIPT " + display_number(payment.get("receipt_no") or ""),
        "Date: " + str(payment.get("date") or ""),
        "Student: " + str(payment.get("student_name") or "-")[:40],
        "Paid now: " + fmt(paid_now),
        "Balance due: " + fmt(due),
    ]
    lines.append("Issued by: " + _creator_name(payment, conn=conn)[:40])
    return "\n".join(lines), "Scan for receipt details (works offline)"


def _qr_payload_for_payment(payment, token, conn=None):
    due = D(payment.get("balance_after") or 0)
    paid_now = D(payment.get("amount") or 0)
    return _qr_payload(
        payment, public_qr_url(token, conn=conn), due, paid_now, conn=conn
    )


def render_receipt(payment_id, base_url=None, conn=None):
    payment = (_get_payment_on_connection(conn, payment_id)
               if conn is not None else _get_payment(payment_id))
    if not payment:
        raise ValueError("Payment not found.")
    token = secrets.token_urlsafe(24)
    receipt = (ensure_receipt_on_connection(conn, payment, token)
               if conn is not None else _ensure_receipt_row(payment, token))
    token = receipt["token"]

    url = (base_url or "").rstrip("/") + f"/receipts/{token}" if base_url else public_url(token, conn=conn)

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
    _text(draw, (165, 26), "NAMASTE BUDDHA", _font(BOLD, 30), "white")
    _text(draw, (165, 64), BUSINESS_NAME.upper(), _font(SEMI, 17), "#c9d3ea")
    _text(draw, (165, 94), "Budhanilkantha-12, Kaphan, Kathmandu", _font(REG, 13), "#c9d3ea")
    _text(draw, (165, 116), "9862217325 / 9801033781", _font(REG, 13), "#c9d3ea")
    _text(draw, (690, 34), "PAYMENT RECEIPT", _font(BOLD, 20), "white")
    _text(draw, (690, 62), f"No. {display_number(payment['receipt_no'])}", _font(SEMI, 13), "#ffd7d8")

    y = 190
    _center(draw, y, "OFFICIAL PAYMENT RECEIPT", _font(BOLD, 24), navy)
    y += 48
    _text(draw, (55, y), f"Date: {payment['date']}", _font(REG, 15), grey)
    _text(draw, (520, y), f"Method: {payment['method']}", _font(REG, 15), grey)
    y += 40
    draw.line([55, y, W - 55, y], fill=light, width=2)
    y += 22

    custom_bill_no = clean_custom_bill_no(payment.get("custom_bill_no") or receipt.get("custom_bill_no"))
    rows = [
        ("Student", payment["student_name"] or "-"),
        ("Admission No", payment["admission_no"] or "-"),
    ]
    if custom_bill_no:
        rows.append(("Bill No", custom_bill_no))
    rows.append(("Course", payment["course_name"] or "General / multiple courses"))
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

    issued_by = _creator_name(payment, conn=conn)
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

    # QR code. A LAN-only URL is useless once the customer leaves the office
    # Wi-Fi, so when no public host is reachable the QR carries the receipt
    # itself as text: every scanner shows the details with zero network and
    # the code can never open a dead page.
    qr_payload, qr_label = _qr_payload_for_payment(payment, token, conn=conn)
    qr = qrcode.QRCode(version=None, box_size=8, border=2)
    qr.add_data(qr_payload)
    qr.make(fit=True)
    qr_img = qr.make_image(fill_color="#12224a", back_color="white").convert("RGB")
    qr_img = qr_img.resize((190, 190))
    img.paste(qr_img, (W - 245, 965))
    _text(draw, (W - 245, 1160), qr_label, _font(REG, 11), grey)

    # Signature
    draw.line([55, 1110, 330, 1110], fill="#999999", width=1)
    _text(draw, (55, 1120), "Authorized Signature", _font(REG, 13), grey)
    _text(draw, (55, 1180), BUSINESS_NAME, _font(SEMI, 12), navy)
    _text(draw, (55, 1220), "Issued by: " + issued_by[:75], _font(SEMI, 14), "#111111")

    safe_no = "".join(ch for ch in payment["receipt_no"] if ch.isalnum() or ch in "-_")
    png_path = os.path.join(RECEIPT_DIR, f"{safe_no}.png")
    pdf_path = os.path.join(RECEIPT_DIR, f"{safe_no}.pdf")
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
            receipt_conn = get_db()
            try:
                try:
                    receipt_conn.execute(
                        "UPDATE receipts SET file_path=?, pdf_path=?, remote_url=?, token=? WHERE payment_id=?",
                        (png_path, saved_pdf, url, token, payment_id),
                    )
                    receipt_conn.commit()
                except Exception:
                    receipt_conn.rollback()
                    raise
            finally:
                receipt_conn.close()
            _publish_staged_files(staged_files)
        else:
            conn.execute(
                "UPDATE receipts SET file_path=?, pdf_path=?, remote_url=?, token=? WHERE payment_id=?",
                (png_path, saved_pdf, url, token, payment_id),
            )
            _queue_publication(
                conn,
                "SELECT 1 FROM receipts WHERE id=? AND file_path IS ? AND pdf_path IS ?",
                (receipt["id"], png_path, saved_pdf),
                staged_files,
            )
    except BaseException:
        _cleanup_staged(staged_files)
        raise

    return {
        "payment_id": payment_id,
        "receipt_no": payment["receipt_no"],
        "token": token,
        "url": url,
        "png": png_path,
        "pdf": saved_pdf,
        "amount": float(paid_now),
        "due": float(due),
        "credit": float(credit),
        "issued_by": issued_by,
        "custom_bill_no": custom_bill_no,
    }


def get_receipt_by_token(token):
    conn = get_db()
    try:
        row = conn.execute("SELECT * FROM receipts WHERE token=?", (token,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def get_receipt_qr_payload(receipt, conn=None):
    """Return the same never-dead payload used by the embedded receipt QR."""
    owns_conn = conn is None
    if owns_conn:
        conn = get_db()
    try:
        payment_id = receipt.get("payment_id")
        payment = (_get_payment_on_connection(conn, payment_id)
                   if payment_id else None)
        if payment:
            return _qr_payload_for_payment(payment, receipt["token"], conn=conn)[0]
        student = (conn.execute("SELECT name FROM students WHERE id=?", (receipt.get("student_id"),)).fetchone()
                   if receipt.get("student_id") else None)
        payment = {
            "receipt_no": receipt.get("receipt_no") or "",
            "date": receipt.get("created_at") or "",
            "student_name": student["name"] if student else "",
            "issued_by": "",
        }
        return _qr_payload(
            payment,
            public_qr_url(receipt["token"], conn=conn),
            D(0),
            from_minor(receipt.get("amount_minor")),
            conn=conn,
        )[0]
    finally:
        if owns_conn:
            conn.close()


def get_receipt_for_payment(payment_id):
    conn = get_db()
    try:
        row = conn.execute("SELECT * FROM receipts WHERE payment_id=?", (payment_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def receipt_artifact_path(receipt, kind="pdf"):
    """Resolve a stored receipt PNG/PDF, including installs moved to another drive.

    Historically receipts saved absolute paths such as ``D:\\...\\receipts\\R.pdf``.
    When the app is copied to a new drive those paths remain in the database while
    the real files live in ``RECEIPT_DIR``. Candidates here come only from the
    stored receipt row (never from a request), and fallback names are reduced to a
    bare basename before being joined to ``RECEIPT_DIR``, so a stored path cannot
    escape the receipt folder.
    """
    if not receipt:
        return None
    is_pdf = kind == "pdf"
    ext = ".pdf" if is_pdf else ".png"
    key = "pdf_path" if is_pdf else "file_path"
    stored = str(receipt.get(key) or "").strip()
    if stored and os.path.isfile(stored):
        return stored
    candidates = []
    safe_no = "".join(
        ch for ch in str(receipt.get("receipt_no") or "")
        if ch.isalnum() or ch in "-_"
    )
    if safe_no:
        candidates.append(os.path.join(RECEIPT_DIR, safe_no + ext))
    if stored:
        name = os.path.basename(stored.replace("\\", "/").rstrip("/"))
        if name and name not in (".", "..") and name.lower().endswith(ext):
            candidates.append(os.path.join(RECEIPT_DIR, name))
    for candidate in candidates:
        if os.path.isfile(candidate):
            return candidate
    return None


def _remember_receipt_artifact_path(payment_id, kind, path):
    """Repair a stale file_path/pdf_path recorded by an older install location."""
    column = "pdf_path" if kind == "pdf" else "file_path"
    try:
        conn = get_db()
        try:
            conn.execute(
                f"UPDATE receipts SET {column}=? "
                f"WHERE payment_id=? AND ({column} IS NULL OR {column}<>?)",
                (path, payment_id, path),
            )
            conn.commit()
        finally:
            conn.close()
    except Exception:
        pass


def ensure_receipt_artifact(receipt, kind="pdf"):
    """Return a readable receipt artefact, regenerating it from stored data if absent.

    The public receipt page is rendered from database rows, so an existing receipt
    stays reachable even when its PNG/PDF is deleted or its recorded path points at
    a previous installation drive. This helper uses the same ``render_receipt``
    renderer used at payment time, producing a real document from the stored
    payment/receipt data rather than a placeholder. Concurrent requests for the
    same receipt share the existing per-payment render lock.
    """
    path = receipt_artifact_path(receipt, kind)
    if path:
        if receipt and receipt.get("payment_id"):
            _remember_receipt_artifact_path(receipt["payment_id"], kind, path)
        return path
    payment_id = receipt.get("payment_id") if receipt else None
    if not payment_id:
        return None
    try:
        lock = _missing_render_lock(payment_id)
    except (TypeError, ValueError):
        return None
    with lock:
        fresh = get_receipt_for_payment(payment_id) or receipt
        path = receipt_artifact_path(fresh, kind)
        if not path:
            try:
                render_receipt(payment_id)
            except Exception:
                return None
            fresh = get_receipt_for_payment(payment_id) or fresh
            path = receipt_artifact_path(fresh, kind)
        if not path:
            return None
        _remember_receipt_artifact_path(payment_id, kind, path)
        return path


def render_missing_receipts(limit=2000):
    """Render receipt files for every posted payment that lacks a usable PNG.

    Runs once at startup so historical payments can be opened by double-click
    even when they were recorded before receipts were saved to disk.
    """
    conn = get_db()
    try:
        rows = conn.execute(
            """SELECT p.id, r.file_path
               FROM payments p
               LEFT JOIN receipts r ON r.payment_id=p.id
               WHERE p.status='Posted'
               ORDER BY p.id LIMIT ?""",
            (limit,),
        ).fetchall()
    finally:
        conn.close()
    available_paths = _folder_paths(RECEIPT_DIR)
    rendered = 0
    for row in rows:
        existing = row["file_path"]
        if _receipt_file_exists(existing, available_paths):
            continue
        with _missing_render_lock(row["id"]):
            # Another worker may have repaired the row since the snapshot.
            if _receipt_file_exists(existing):
                continue
            try:
                render_receipt(row["id"])
                rendered += 1
            except Exception:
                continue
    return rendered
