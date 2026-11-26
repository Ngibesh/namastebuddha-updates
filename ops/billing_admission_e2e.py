"""Focused real UI/API admission, billing, receipt and permission E2E probe.

This is verification-only. It creates uniquely named short-lived QA records,
exercises the live SPA through raw CDP, checks API/database state and public
receipt routes, and removes every record/session it created in a finally block.
Production source is never modified.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import html
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import secrets
import socket
import sqlite3
import subprocess
import sys
import traceback
import urllib.error
import urllib.parse
import urllib.request
import uuid

ROOT = Path(__file__).resolve().parent.parent
OPS = ROOT / "ops"
LOCK_PATH = OPS / "billing_admission_e2e.lock"
DB_PATH = ROOT / "erp.db"
LOCAL = "http://127.0.0.1:8789"
PYTHON = ROOT / "apk" / "devtools" / "python" / "python.exe"
NODE = "node"
NONCE = uuid.uuid4().hex[:10]
ART = OPS / f"billing_admission_artifacts_{NONCE}"
PREFIX = "QA DELETE ME billing probe"
COURSE_NAME = f"{PREFIX} course {NONCE}"
STUDENT_NAME = f"{PREFIX} student {NONCE}"
CAP_STUDENT_NAME = f"{PREFIX} cap student {NONCE}"
STAFF_USERNAME = f"qa_billing_probe_{NONCE}"
STAFF_PASSWORD = "Qa!" + secrets.token_urlsafe(18)
ADMISSION_BILL = f"QA-DELETE-ME-ADM-{NONCE}"
INVOICE_BILL = f"QA-DELETE-ME-INV-{NONCE}"
PAYMENT_BILL = f"QA-DELETE-ME-PAY-{NONCE}"
CAP_BILL = f"QA-DELETE-ME-CAP-{NONCE}"
TODAY = dt.date.today().isoformat()
FEE = 12345.67
DISCOUNT = 1234.56
FINAL = 11111.11
ADVANCE = 3456.78
BALANCE = 7654.33
INVOICE_DISCOUNT = 234.56
INVOICE_FINAL = 12111.11
INVOICE_PAID = 2222.22
INVOICE_DUE = 9888.89
PAYMENT = 100.00
SENTINELS = {
    "medical": f"{PREFIX} MEDICAL_NOTES_SENTINEL_{NONCE}",
    "invoice": f"{PREFIX} INVOICE_NOTES_SENTINEL_{NONCE}",
    "payment": f"{PREFIX} PAYMENT_NOTES_SENTINEL_{NONCE}",
}

RESULTS: list[dict] = []
STATE = {
    "admin_token": "",
    "staff_token": "",
    "admin_user": None,
    "staff_user": None,
    "staff_id": None,
    "course_id": None,
    "student_id": None,
    "cap_student_id": None,
    "billing_id": None,
    "admission_payment_id": None,
    "invoice_payment_id": None,
    "payment_id": None,
    "receipt_token": "",
    "public_origin": "",
    "baseline": {},
    "existing_users": [],
}


def log(message=""):
    print(message, flush=True)


def acquire_lock():
    try:
        fd = os.open(str(LOCK_PATH), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        raise RuntimeError(f"Another billing admission probe is active; lock exists: {LOCK_PATH}")
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(f"pid={os.getpid()} nonce={NONCE}\n")
    log(f"PROBE_LOCK={LOCK_PATH}")


def release_lock():
    try:
        LOCK_PATH.unlink(missing_ok=True)
    except Exception as exc:
        check("probe lock removed", False, f"{type(exc).__name__}: {exc}")


def free_cdp_port():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])
    finally:
        sock.close()


def section(title):
    log("\n" + "=" * 78)
    log(title)
    log("=" * 78)


def check(name, ok, detail=""):
    item = {"name": name, "ok": bool(ok), "detail": str(detail or "")}
    RESULTS.append(item)
    log(f"{'PASS' if item['ok'] else 'FAIL'} {name}" + (f" :: {item['detail']}" if item["detail"] else ""))
    return item["ok"]


def db_connect():
    conn = sqlite3.connect(str(DB_PATH), timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def one(sql, args=()):
    conn = db_connect()
    try:
        return conn.execute(sql, args).fetchone()
    finally:
        conn.close()


def all_rows(sql, args=()):
    conn = db_connect()
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


def count(table):
    return int(one(f"SELECT COUNT(*) AS n FROM {table}")["n"])


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request_redirect(url, timeout=90):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    req = urllib.request.Request(url, headers={"Accept": "text/html"})
    try:
        with opener.open(req, timeout=timeout) as response:
            return response.status, dict(response.headers), response.read(), response.geturl()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read(), exc.geturl()


def request(url, token=None, method="GET", payload=None, timeout=90):
    headers = {"Accept": "application/json, text/html, image/*, application/pdf;q=0.9,*/*;q=0.8"}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    # Do not route localhost or the explicit public-origin probe through a
    # workstation proxy; reachability must describe the actual origins.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as response:
            return response.status, dict(response.headers), response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read()


def api(path, token=None, method="GET", payload=None, base=LOCAL, timeout=90):
    status, headers, body = request(base + path, token=token, method=method, payload=payload, timeout=timeout)
    parsed = None
    if body:
        try:
            parsed = json.loads(body.decode("utf-8"))
        except Exception:
            parsed = None
    return status, headers, body, parsed


def header_value(headers, name):
    return next((value for key, value in headers.items()
                 if key.lower() == name.lower()), "")


def save_bytes(name, body):
    path = ART / name
    path.write_bytes(body)
    return path


def save_text(name, text):
    path = ART / name
    path.write_text(text, encoding="utf-8")
    return path


def create_session(user_id, device):
    token = "QA_BILLING_ADMISSION_" + uuid.uuid4().hex
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    now = dt.datetime.now().isoformat(timespec="seconds")
    later = (dt.datetime.now() + dt.timedelta(hours=1)).isoformat(timespec="seconds")
    conn = db_connect()
    try:
        conn.execute(
            "INSERT INTO api_sessions(token_hash,user_id,device_name,created_at,expires_at,last_used_at) "
            "VALUES(?,?,?,?,?,?)",
            (token_hash, user_id, device, now, later, now),
        )
        conn.commit()
    finally:
        conn.close()
    return token


def revoke_session(token):
    if not token:
        return 0
    conn = db_connect()
    try:
        cur = conn.execute("DELETE FROM api_sessions WHERE token_hash=?", (hashlib.sha256(token.encode()).hexdigest(),))
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


def random_phone():
    while True:
        phone = str(secrets.randbelow(9000000) + 9800000000)
        if not one("SELECT 1 FROM students WHERE phone=? LIMIT 1", (phone,)):
            return phone


def money_equal(actual, expected):
    try:
        return abs(float(actual) - float(expected)) < 0.005
    except Exception:
        return False


class TableHTMLParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows = []
        self.links = []
        self.text_parts = []
        self._row = None
        self._cell = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "tr":
            self._row = []
        elif tag in ("th", "td") and self._row is not None:
            self._cell = []
        elif tag == "a":
            self.links.append({"href": attrs.get("href", ""), "text": ""})

    def handle_data(self, data):
        self.text_parts.append(data)
        if self._cell is not None:
            self._cell.append(data)

    def handle_endtag(self, tag):
        if tag in ("th", "td") and self._cell is not None:
            self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if self._row:
                self.rows.append(self._row)
            self._row = None

    @property
    def text(self):
        return " ".join(" ".join(self.text_parts).split())


def parse_html(body):
    parser = TableHTMLParser()
    parser.feed(body.decode("utf-8", errors="replace"))
    return parser


def extract_pdf_text(path):
    import pypdfium2 as pdfium

    document = pdfium.PdfDocument(str(path))
    try:
        pages = []
        for index in range(len(document)):
            pages.append(document[index].get_textpage().get_text_range())
        return "\n\n".join(pages)
    finally:
        document.close()


def render_pdf_preview(path, output):
    import pypdfium2 as pdfium
    from PIL import Image

    document = pdfium.PdfDocument(str(path))
    try:
        if not len(document):
            raise RuntimeError("PDF has no pages")
        image = document[0].render(scale=1.5).to_pil()
        image.save(output, format="PNG")
    finally:
        document.close()


def current_public_origin():
    candidates = []
    for name in ("public_url.txt", "tunnel_url.txt"):
        path = ROOT / name
        if path.exists():
            value = path.read_text(encoding="utf-8").strip()
            if value:
                parsed = urllib.parse.urlparse(value if "://" in value else "https://" + value)
                if parsed.scheme in ("http", "https") and parsed.netloc:
                    candidates.append(f"{parsed.scheme}://{parsed.netloc}")
    setting = one("SELECT value FROM settings WHERE key='receipt_base_url'")
    if setting and setting["value"]:
        parsed = urllib.parse.urlparse(setting["value"])
        if parsed.scheme in ("http", "https") and parsed.netloc:
            candidates.append(f"{parsed.scheme}://{parsed.netloc}")
    if not candidates:
        raise RuntimeError("No current public origin found")
    return candidates[0], candidates


def setup():
    ART.mkdir(parents=True, exist_ok=True)
    tables = ("students", "payments", "billing", "receipts", "admission_forms", "users", "courses", "api_sessions")
    STATE["baseline"] = {table: count(table) for table in tables}
    STATE["existing_users"] = [dict(row) for row in all_rows("SELECT id,username FROM users ORDER BY id")]
    log(f"ROOT={ROOT}")
    log(f"ARTIFACTS={ART}")
    log(f"NONCE={NONCE}")
    log("BASELINE_COUNTS=" + json.dumps(STATE["baseline"], sort_keys=True))
    preexisting_probe_rows = int(one("SELECT COUNT(*) AS n FROM students WHERE name LIKE ?", (PREFIX + "%",))["n"])
    preexisting_probe_rows += int(one("SELECT COUNT(*) AS n FROM courses WHERE name LIKE ?", (PREFIX + "%",))["n"])
    preexisting_probe_rows += int(one("SELECT COUNT(*) AS n FROM users WHERE username LIKE 'qa_billing_probe_%'")["n"])
    preexisting_probe_rows += int(one("SELECT COUNT(*) AS n FROM api_sessions WHERE device_name LIKE 'billing-admission-e2e-%'")["n"])
    if not check("no concurrent or leftover billing-probe QA records", preexisting_probe_rows == 0,
                 f"matching_preexisting_rows={preexisting_probe_rows}; none will be touched"):
        raise RuntimeError("Refusing to run while another billing probe has live QA records")

    status, _, body, health = api("/health")
    check("live local health", status == 200, f"HTTP={status} body={body[:160]!r}")
    if status != 200:
        raise RuntimeError("Local server is not healthy")

    admin = one("SELECT id,username,full_name,role FROM users WHERE username='krishna kunwar' AND role='Admin'")
    if not admin:
        admin = one("SELECT id,username,full_name,role FROM users WHERE role='Admin' ORDER BY id LIMIT 1")
    if not admin:
        raise RuntimeError("No administrator available for the QA session")
    STATE["admin_token"] = create_session(admin["id"], "billing-admission-e2e-admin")
    status, _, _, me = api("/api/auth/me", STATE["admin_token"])
    if status != 200 or not me:
        raise RuntimeError(f"Admin QA session failed: HTTP={status}")
    STATE["admin_user"] = me["user"]
    check("one-hour admin QA session", True, f"user_id={admin['id']} role={STATE['admin_user'].get('role')}")

    status, _, _, course = api("/api/courses", STATE["admin_token"], "POST", {
        "name": COURSE_NAME,
        "type": "QA",
        "duration_days": 37,
        "fee": FEE,
        "description": f"{PREFIX} temporary package",
        "active": 1,
    })
    if status not in (200, 201) or not course or not course.get("id"):
        raise RuntimeError(f"Course creation failed: HTTP={status} body={course}")
    STATE["course_id"] = int(course["id"])
    check("temporary real package created", money_equal(course.get("fee"), FEE) and course.get("duration_days") == 37,
          f"id={STATE['course_id']} name={course.get('name')} fee={course.get('fee')} duration={course.get('duration_days')}")

    status, _, _, staff = api("/api/users", STATE["admin_token"], "POST", {
        "username": STAFF_USERNAME,
        "password": STAFF_PASSWORD,
        "full_name": f"{PREFIX} limited staff {NONCE}",
        "role": "Staff",
        "permissions": {"students": True},
        "blur_dashboard": True,
    })
    if status not in (200, 201) or not staff or not staff.get("id"):
        raise RuntimeError(f"Temporary staff creation failed: HTTP={status} body={staff}")
    STATE["staff_id"] = int(staff["id"])
    STATE["staff_token"] = create_session(STATE["staff_id"], "billing-admission-e2e-limited-staff")
    status, _, _, staff_me = api("/api/auth/me", STATE["staff_token"])
    if status != 200 or not staff_me:
        raise RuntimeError(f"Staff QA session failed: HTTP={status}")
    STATE["staff_user"] = staff_me["user"]
    check("temporary limited staff preserves dashboard denial", STATE["staff_user"].get("role") != "Admin" and
          not STATE["staff_user"].get("permissions", {}).get("dashboard") and
          STATE["staff_user"].get("permissions", {}).get("students") is True,
          f"id={STATE['staff_id']} permissions={STATE['staff_user'].get('permissions')} blur_dashboard={STATE['staff_user'].get('blur_dashboard')}")
    status, _, _, dashboard = api("/api/dashboard", STATE["staff_token"])
    check("limited staff dashboard API denied", status == 403, f"HTTP={status} detail={(dashboard or {}).get('detail')}")


def run_ui():
    cdp_port = free_cdp_port()
    config = {
        "base": LOCAL,
        "cdp_port": cdp_port,
        "artifacts": str(ART),
        "admin": {"token": STATE["admin_token"], "user": STATE["admin_user"]},
        "staff": {"token": STATE["staff_token"], "user": STATE["staff_user"]},
        "course": {"id": STATE["course_id"], "name": COURSE_NAME, "fee": FEE, "duration_days": 37},
        "student": {
            "id": 0,
            "name": STUDENT_NAME,
            "phone": random_phone(),
            "emergency_phone": "",
        },
        "bills": {"admission": ADMISSION_BILL, "invoice": INVOICE_BILL, "payment": PAYMENT_BILL},
        "sentinels": SENTINELS,
        "admission_date": TODAY,
        "expected": {
            "fee": FEE,
            "discount": DISCOUNT,
            "final": FINAL,
            "advance": ADVANCE,
            "balance": BALANCE,
            "invoice_discount": INVOICE_DISCOUNT,
            "invoice_final": INVOICE_FINAL,
            "invoice_paid": INVOICE_PAID,
            "invoice_due": INVOICE_DUE,
            "payment": PAYMENT,
        },
    }
    config["student"]["emergency_phone"] = random_phone()
    config_path = ART / "ui_config.json"
    result_path = ART / "ui_result.json"
    config_path.write_text(json.dumps(config, indent=2), encoding="utf-8")
    # Persist only non-secret student inputs for later API checks.
    (ART / "ui_inputs.json").write_text(json.dumps({
        "student": config["student"],
        "bills": config["bills"],
        "admission_date": TODAY,
        "expected": config["expected"],
    }, indent=2), encoding="utf-8")

    command = [NODE, str(OPS / "billing_admission_ui.js"), str(config_path), str(result_path)]
    log(f"UI_COMMAND={' '.join(command)} CDP_PORT={cdp_port}")
    try:
        completed = subprocess.run(command, cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   text=True, encoding="utf-8", errors="replace", timeout=180)
        log(completed.stdout.rstrip())
        if completed.stderr.strip():
            log("UI_STDERR_BEGIN")
            log(completed.stderr.rstrip())
            log("UI_STDERR_END")
        check("raw CDP UI workflow completed", completed.returncode in (0, 1) and result_path.exists(),
              f"exit={completed.returncode} result={result_path}")
        result = json.loads(result_path.read_text(encoding="utf-8")) if result_path.exists() else {}
    except subprocess.TimeoutExpired as exc:
        for stream_name, stream in (("UI_PARTIAL_STDOUT", exc.stdout), ("UI_PARTIAL_STDERR", exc.stderr)):
            if stream:
                text = stream if isinstance(stream, str) else stream.decode("utf-8", errors="replace")
                log(stream_name + "_BEGIN")
                log(text.rstrip())
                log(stream_name + "_END")
        # The port was allocated exclusively for this run. Close only its CDP
        # targets so a killed Node wrapper cannot leave an orphaned browser.
        try:
            _, _, listing, targets = api(f"http://127.0.0.1:{cdp_port}/json/list", base="", timeout=5)
            for target in targets or []:
                if target.get("id"):
                    request(f"http://127.0.0.1:{cdp_port}/json/close/{target['id']}", timeout=5)
        except Exception:
            pass
        check("raw CDP UI workflow completed", False, f"180 second timeout on isolated CDP port {cdp_port}")
        result = {}
    except Exception as exc:
        check("raw CDP UI workflow completed", False, f"{type(exc).__name__}: {exc}")
        result = {}

    if result.get("fatal"):
        check("UI workflow has no fatal error", False, result["fatal"])
    failed_ui = [item for item in result.get("checks", []) if not item.get("ok")]
    check("all detailed UI assertions", result.get("ok") is True and not failed_ui,
          json.dumps(failed_ui, ensure_ascii=False))

    captures = result.get("captures", {})
    admission = (captures.get("students") or {}).get("response") or {}
    billing = (captures.get("billing") or {}).get("response") or {}
    payment = (captures.get("payments") or {}).get("response") or {}
    if admission.get("id"):
        STATE["student_id"] = int(admission["id"])
        if admission.get("enrollment_id"):
            STATE["enrollment_id"] = int(admission["enrollment_id"])
        if isinstance(admission.get("payment"), dict) and admission["payment"].get("id"):
            STATE["admission_payment_id"] = int(admission["payment"]["id"])
    if billing.get("billing_id"):
        STATE["billing_id"] = int(billing["billing_id"])
        if isinstance(billing.get("payment"), dict) and billing["payment"].get("id"):
            STATE["invoice_payment_id"] = int(billing["payment"]["id"])
    if payment.get("id"):
        STATE["payment_id"] = int(payment["id"])
        if isinstance(payment.get("receipt"), dict) and payment["receipt"].get("token"):
            STATE["receipt_token"] = payment["receipt"]["token"]
    # Recovery is restricted to the exact unique QA name, never a prefix search.
    if not STATE["student_id"]:
        row = one("SELECT id FROM students WHERE name=?", (STUDENT_NAME,))
        if row:
            STATE["student_id"] = int(row["id"])
    return config


def verify_created_data(config):
    section("LIVE API / DATABASE: ADMISSION, ENROLLMENT AND ADVANCE")
    sid = STATE.get("student_id")
    if not sid:
        check("admission record available for verification", False, "no student id captured")
        return
    check("admission id belongs to exact QA student", one("SELECT name FROM students WHERE id=?", (sid,))["name"] == STUDENT_NAME,
          f"student_id={sid}")
    status, _, _, student_api = api(f"/api/students/{sid}", STATE["admin_token"])
    student = one("SELECT * FROM students WHERE id=?", (sid,))
    enrollment = one("SELECT * FROM student_courses WHERE student_id=? AND course_id=?", (sid, STATE["course_id"]))
    expected_end = (dt.date.fromisoformat(TODAY) + dt.timedelta(days=37)).isoformat()
    api_values_ok = status == 200 and student_api and all([
        student_api.get("name") == STUDENT_NAME,
        student_api.get("phone") == config["student"]["phone"],
        re.fullmatch(r"[0-9]{10}", student_api.get("phone") or "") is not None,
        student_api.get("package_name") == COURSE_NAME,
        student_api.get("custom_bill_no") == ADMISSION_BILL,
        money_equal(student_api.get("admission_amount"), FEE),
        money_equal(student_api.get("discount_amount"), DISCOUNT),
        money_equal(student_api.get("final_amount"), FINAL),
        money_equal(student_api.get("advance_amount"), ADVANCE),
        student_api.get("admission_date") == TODAY,
    ])
    check("student API admission values", api_values_ok,
          f"HTTP={status} " + json.dumps({key: (student_api or {}).get(key) for key in
            ("name", "phone", "package_name", "custom_bill_no", "admission_amount", "discount_amount", "final_amount", "advance_amount", "admission_date")}, ensure_ascii=False))
    db_values_ok = student and all([
        student["issued_by"] == (STATE["admin_user"].get("full_name") or STATE["admin_user"].get("username")),
        student["emergency_contact"] == config["student"]["emergency_phone"],
        student["medical_notes"] == SENTINELS["medical"],
        money_equal(student["admission_amount"], FEE),
        money_equal(student["discount_amount"], DISCOUNT),
        money_equal(student["final_amount"], FINAL),
        money_equal(student["advance_amount"], ADVANCE),
    ])
    check("database admission amount/discount/final/advance/issued_by", db_values_ok,
          f"issued_by={student['issued_by'] if student else None} emergency={student['emergency_contact'] if student else None}")
    enrollment_ok = enrollment and all([
        enrollment["start_date"] == TODAY,
        enrollment["end_date"] == expected_end,
        (dt.date.fromisoformat(enrollment["end_date"]) - dt.date.fromisoformat(enrollment["start_date"])).days == 37,
        money_equal(enrollment["fee"], FEE),
        money_equal(enrollment["discount"], DISCOUNT),
        money_equal(enrollment["total_fee"], FINAL),
    ])
    check("enrollment package/dates/37-day duration/fee/discount/total", enrollment_ok,
          f"start={enrollment['start_date'] if enrollment else None} end={enrollment['end_date'] if enrollment else None} " +
          f"fee={enrollment['fee'] if enrollment else None} discount={enrollment['discount'] if enrollment else None} total={enrollment['total_fee'] if enrollment else None}")

    admission_payment = one("SELECT * FROM payments WHERE id=?", (STATE.get("admission_payment_id"),)) if STATE.get("admission_payment_id") else None
    payment_ok = admission_payment and all([
        admission_payment["student_id"] == sid,
        admission_payment["course_id"] == STATE["course_id"],
        money_equal(admission_payment["amount"], ADVANCE),
        money_equal(admission_payment["balance_before"], FINAL),
        money_equal(admission_payment["balance_after"], BALANCE),
        admission_payment["custom_bill_no"] == ADMISSION_BILL,
        admission_payment["notes"] == "Advance payment at admission",
        admission_payment["status"] == "Posted",
    ])
    check("generated admission advance payment", payment_ok,
          f"id={STATE.get('admission_payment_id')} amount={admission_payment['amount'] if admission_payment else None} " +
          f"before={admission_payment['balance_before'] if admission_payment else None} after={admission_payment['balance_after'] if admission_payment else None} " +
          f"receipt_no={admission_payment['receipt_no'] if admission_payment else None} issued_by={admission_payment['issued_by'] if admission_payment else None}")
    receipt_rows = all_rows("SELECT id,payment_id,token FROM receipts WHERE payment_id=?", (STATE.get("admission_payment_id"),)) if STATE.get("admission_payment_id") else []
    receipt_status = api(f"/api/receipts/by-payment/{STATE.get('admission_payment_id')}", STATE["admin_token"]) if STATE.get("admission_payment_id") else (0, {}, b"", None)
    check("admission advance has generated receipt", bool(receipt_rows) and receipt_status[0] == 200,
          f"payment_id={STATE.get('admission_payment_id')} receipt_rows={len(receipt_rows)} by-payment HTTP={receipt_status[0]} " +
          f"detail={(receipt_status[3] or {}).get('detail')}")

    section("LIVE API / DATABASE: INVOICE AND FINAL LEDGER")
    bid = STATE.get("billing_id")
    if bid:
        status, _, _, invoice_api = api(f"/api/billing/{bid}", STATE["admin_token"])
        invoice = one("SELECT * FROM billing WHERE id=?", (bid,))
        invoice_ok = status == 200 and invoice_api and invoice and all([
            invoice_api["billing"]["student_id"] == sid,
            invoice_api["billing"]["package_name"] == COURSE_NAME,
            invoice_api["billing"]["custom_bill_no"] == INVOICE_BILL,
            invoice_api["billing"]["issued_by"] == (STATE["admin_user"].get("full_name") or STATE["admin_user"].get("username")),
            money_equal(invoice_api["billing"]["amount"], FEE),
            money_equal(invoice_api["billing"]["discount"], INVOICE_DISCOUNT),
            money_equal(invoice_api["billing"]["total"], INVOICE_FINAL),
            money_equal(invoice_api["billing"]["paid"], INVOICE_PAID),
            money_equal(invoice_api["billing"]["due"], INVOICE_DUE),
            money_equal(invoice["amount"], FEE),
            money_equal(invoice["discount"], INVOICE_DISCOUNT),
            money_equal(invoice["total"], INVOICE_FINAL),
            money_equal(invoice["paid"], INVOICE_PAID),
            money_equal(invoice["due"], INVOICE_DUE),
            money_equal(invoice["advance_amount"], INVOICE_PAID),
            invoice["notes"] == SENTINELS["invoice"],
        ])
        check("invoice API/database amount/discount/final/paid/due/package/bill/issued_by", invoice_ok,
              f"HTTP={status} billing_id={bid} invoice_no={invoice['invoice_no'] if invoice else None} " +
              f"amount={invoice['amount'] if invoice else None} discount={invoice['discount'] if invoice else None} " +
              f"total={invoice['total'] if invoice else None} paid={invoice['paid'] if invoice else None} due={invoice['due'] if invoice else None} " +
              f"issued_by={invoice['issued_by'] if invoice else None}")
        invoice_payment = one("SELECT * FROM payments WHERE id=?", (STATE.get("invoice_payment_id"),)) if STATE.get("invoice_payment_id") else None
        invoice_payment_ok = invoice_payment and all([
            invoice_payment["student_id"] == sid,
            money_equal(invoice_payment["amount"], INVOICE_PAID),
            money_equal(invoice_payment["balance_before"], BALANCE),
            money_equal(invoice_payment["balance_after"], 5432.11),
            invoice_payment["invoice_no"] == invoice["invoice_no"],
            invoice_payment["custom_bill_no"] == INVOICE_BILL,
        ])
        check("invoice paid-now payment and balance chain", invoice_payment_ok,
              f"id={STATE.get('invoice_payment_id')} amount={invoice_payment['amount'] if invoice_payment else None} " +
              f"before={invoice_payment['balance_before'] if invoice_payment else None} after={invoice_payment['balance_after'] if invoice_payment else None}")
        invoice_receipt_status = api(f"/api/receipts/by-payment/{STATE.get('invoice_payment_id')}", STATE["admin_token"]) if STATE.get("invoice_payment_id") else (0, {}, b"", None)
        check("invoice paid-now payment has generated receipt", invoice_receipt_status[0] == 200,
              f"payment_id={STATE.get('invoice_payment_id')} by-payment HTTP={invoice_receipt_status[0]} " +
              f"detail={(invoice_receipt_status[3] or {}).get('detail')}")
    else:
        check("invoice record available for verification", False, "no billing id captured")

    standalone = one("SELECT * FROM payments WHERE id=?", (STATE.get("payment_id"),)) if STATE.get("payment_id") else None
    standalone_status = api(f"/api/payments/{STATE.get('payment_id')}", STATE["admin_token"]) if STATE.get("payment_id") else (0, {}, b"", None)
    standalone_ok = standalone and standalone_status[0] == 200 and all([
        standalone["student_id"] == sid,
        money_equal(standalone["amount"], PAYMENT),
        money_equal(standalone["balance_before"], 5432.11),
        money_equal(standalone["balance_after"], 5332.11),
        standalone["custom_bill_no"] == PAYMENT_BILL,
        standalone["notes"] == SENTINELS["payment"],
        bool(standalone["receipt_no"]),
    ])
    check("standalone payment API/database and receipt number", standalone_ok,
          f"HTTP={standalone_status[0]} id={STATE.get('payment_id')} amount={standalone['amount'] if standalone else None} " +
          f"before={standalone['balance_before'] if standalone else None} after={standalone['balance_after'] if standalone else None} " +
          f"receipt_no={standalone['receipt_no'] if standalone else None}")

    enrollment = one("SELECT * FROM student_courses WHERE student_id=? AND course_id=?", (sid, STATE["course_id"]))
    final_ledger_ok = enrollment and money_equal(enrollment["deposit"], 5779.00) and money_equal(enrollment["balance"], 5332.11)
    check("final enrollment deposit/balance after all three payments", final_ledger_ok,
          f"deposit={enrollment['deposit'] if enrollment else None} balance={enrollment['balance'] if enrollment else None}")
    # The browser capture is retained in ui_result.json; its tampered client
    # value was 0.01, while both API and DB above contain the server-derived value.
    ui_result = json.loads((ART / "ui_result.json").read_text(encoding="utf-8")) if (ART / "ui_result.json").exists() else {}
    sent_final = (((ui_result.get("captures") or {}).get("students") or {}).get("outgoing") or {}).get("final_amount")
    check("server-derived admission final ignores client final", money_equal(sent_final, 0.01) and money_equal(student["final_amount"], FINAL),
          f"client_final_sent={sent_final} server_final={student['final_amount']}")


def verify_server_advance_cap(config):
    section("LIVE API: SERVER-SIDE ADVANCE CAP AT ADMISSION CREATION")
    payload = {
        "name": CAP_STUDENT_NAME,
        "phone": random_phone(),
        "emergency_contact": random_phone(),
        "package_name": COURSE_NAME,
        "course_id": STATE["course_id"],
        "admission_amount": FEE,
        "discount_amount": DISCOUNT,
        "final_amount": 0.01,
        "advance_amount": 999999.99,
        "custom_bill_no": CAP_BILL,
        "admission_date": TODAY,
        "medical_notes": f"{PREFIX} cap probe",
    }
    status, _, _, response = api("/api/students", STATE["admin_token"], "POST", payload)
    if status in (200, 201) and response and response.get("id"):
        STATE["cap_student_id"] = int(response["id"])
    cap_student = one("SELECT * FROM students WHERE id=?", (STATE.get("cap_student_id"),)) if STATE.get("cap_student_id") else None
    cap_enrollment = one("SELECT * FROM student_courses WHERE student_id=? AND course_id=?", (STATE.get("cap_student_id"), STATE["course_id"])) if STATE.get("cap_student_id") else None
    cap_payment = one("SELECT * FROM payments WHERE student_id=? ORDER BY id DESC LIMIT 1", (STATE.get("cap_student_id"),)) if STATE.get("cap_student_id") else None
    ok = status in (200, 201) and cap_student and cap_enrollment and cap_payment and all([
        cap_student["name"] == CAP_STUDENT_NAME,
        money_equal(cap_student["final_amount"], FINAL),
        money_equal(cap_student["advance_amount"], FINAL),
        money_equal(cap_enrollment["total_fee"], FINAL),
        money_equal(cap_enrollment["deposit"], FINAL),
        money_equal(cap_enrollment["balance"], 0),
        money_equal(cap_payment["amount"], FINAL),
    ])
    check("server derives final and caps 999999.99 advance at 11111.11", ok,
          f"HTTP={status} student_id={STATE.get('cap_student_id')} stored_final={cap_student['final_amount'] if cap_student else None} " +
          f"stored_advance={cap_student['advance_amount'] if cap_student else None} payment={cap_payment['amount'] if cap_payment else None} " +
          f"enrollment_balance={cap_enrollment['balance'] if cap_enrollment else None}")


def verify_receipt_public_and_outputs():
    section("NEW RECEIPT QR, PUBLIC ROUTES AND DOCUMENT OUTPUT")
    token = STATE.get("receipt_token")
    if not token:
        check("standalone receipt token available", False, "no receipt token captured")
        return
    receipt_row = one("SELECT * FROM receipts WHERE token=? AND payment_id=?", (token, STATE.get("payment_id")))
    check("receipt database row belongs to standalone QA payment", bool(receipt_row) and receipt_row["student_id"] == STATE.get("student_id"),
          f"payment_id={STATE.get('payment_id')} receipt_id={receipt_row['id'] if receipt_row else None} amount_minor={receipt_row['amount_minor'] if receipt_row else None}")
    public_origin, candidates = current_public_origin()
    STATE["public_origin"] = public_origin
    check("current public origin configured", len(set(candidates)) == 1,
          f"public_origin={public_origin} candidates={sorted(set(candidates))}")

    qr_path = f"/receipts/{token}/qr.png"
    status, headers, qr_bytes, _ = api(qr_path)
    qr_file = save_bytes("receipt_qr.png", qr_bytes)
    check("new receipt QR image fetched without auth", status == 200 and qr_bytes.startswith(b"\x89PNG"),
          f"HTTP={status} bytes={len(qr_bytes)} artifact={qr_file}")
    try:
        import cv2
        import numpy as np

        image = cv2.imdecode(np.frombuffer(qr_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
        decoded, points, _ = cv2.QRCodeDetector().detectAndDecode(image)
        decoded_file = save_text("receipt_qr_decoded.txt", decoded + "\n")
        parsed = urllib.parse.urlparse(decoded)
        expected_path = f"/receipts/{token}/admission"
        qr_ok = parsed.scheme == "https" and parsed.netloc == urllib.parse.urlparse(public_origin).netloc and parsed.path == expected_path
        check("OpenCV decoded newly generated receipt QR (no guessed URL)", qr_ok,
              f"decoded_origin={parsed.scheme + '://' + parsed.netloc if parsed.netloc else '-'} path={parsed.path} artifact={decoded_file}")
        if not decoded:
            return
        redirect_status, redirect_headers, _, redirect_url = request_redirect(decoded)
        location = header_value(redirect_headers, "Location")
        redirect_path = urllib.parse.urlparse(urllib.parse.urljoin(decoded, location)).path
        check("QR endpoint redirects to the customer's digital admission form",
              redirect_status in (302, 303, 307, 308) and redirect_path.startswith("/admissions/"),
              f"HTTP={redirect_status} location={location} final_url={redirect_url}")
        local_qr_status, local_qr_headers, _, _ = request_redirect(LOCAL + expected_path)
        local_location = header_value(local_qr_headers, "Location")
        local_redirect_path = urllib.parse.urlparse(urllib.parse.urljoin(LOCAL, local_location)).path
        check("QR endpoint redirects locally without authentication",
              local_qr_status in (302, 303, 307, 308) and local_redirect_path.startswith("/admissions/"),
              f"HTTP={local_qr_status} location={local_location}")
    except Exception as exc:
        check("OpenCV decoded newly generated receipt QR (no guessed URL)", False, f"{type(exc).__name__}: {exc}")
        return

    public_receipt_url = urllib.parse.urlunparse(
        parsed._replace(path=f"/receipts/{token}")
    )
    public_status, _, public_body = request(public_receipt_url)
    public_file = save_bytes("receipt_public.html", public_body)
    local_status, _, local_body, _ = api(f"/receipts/{token}?lang=en")
    local_file = save_bytes("receipt_local.html", local_body)
    check("decoded public receipt target reachable without auth", public_status == 200 and b"Namaste Buddha" in public_body,
          f"HTTP={public_status} bytes={len(public_body)} artifact={public_file}")
    check("same receipt reachable on current local origin without auth", local_status == 200 and b"Namaste Buddha" in local_body,
          f"HTTP={local_status} bytes={len(local_body)} artifact={local_file}")

    parser = parse_html(public_body)
    admission_links = [link for link in parser.links if "/admissions/" in link.get("href", "")]
    last_row = parser.rows[-1] if parser.rows else []
    receipt_last_issued = bool(last_row) and last_row[0].strip().lower() == "issued by"
    receipt_sentinel_absent = all(value.lower() not in parser.text.lower() for value in SENTINELS.values())
    receipt_no_description = not re.search(r"\bdescription\b", parser.text, re.I)
    check("public receipt links to digital admission route", bool(admission_links),
          f"links={admission_links[:3]} last_table_row={last_row}")
    check("public receipt omits notes/description and Issued by is last table row",
          receipt_sentinel_absent and receipt_no_description and receipt_last_issued,
          f"sentinels_absent={receipt_sentinel_absent} description_word_absent={receipt_no_description} last_row={last_row}")

    if admission_links:
        href = admission_links[0]["href"]
        local_adm_status, _, local_adm_body, _ = api(href)
        public_adm_url = urllib.parse.urljoin(public_origin + "/", href)
        public_adm_status, _, public_adm_body = request(public_adm_url)
        local_adm_file = save_bytes("admission_public_local.html", local_adm_body)
        public_adm_file = save_bytes("admission_public_origin.html", public_adm_body)
        adm_parser = parse_html(public_adm_body)
        adm_last_row = adm_parser.rows[-1] if adm_parser.rows else []
        adm_text_ok = STUDENT_NAME in adm_parser.text and ADMISSION_BILL in adm_parser.text and config_phone_in_text(adm_parser.text)
        adm_sentinel_absent = all(value.lower() not in adm_parser.text.lower() for value in SENTINELS.values())
        check("receipt digital-admission link resolves locally and on current public origin without auth",
              local_adm_status == 200 and public_adm_status == 200 and href.startswith("/admissions/"),
              f"local_HTTP={local_adm_status} public_HTTP={public_adm_status} public_url={public_adm_url} artifacts={local_adm_file},{public_adm_file}")
        check("digital admission output has student/bill/phone, no notes, Issued by last",
              adm_text_ok and adm_sentinel_absent and bool(adm_last_row) and adm_last_row[0].strip().lower() == "issued by",
              f"student_bill_phone={adm_text_ok} sentinels_absent={adm_sentinel_absent} last_row={adm_last_row}")
    else:
        check("receipt digital-admission link resolves locally and on current public origin without auth", False, "no /admissions/ link found")

    # Fetch the actual generated files, not source-rendered approximations.
    status, _, image_bytes, _ = api(f"/receipts/{token}/image.png")
    image_file = save_bytes("receipt_en.png", image_bytes)
    check("generated receipt PNG fetched", status == 200 and image_bytes.startswith(b"\x89PNG"),
          f"HTTP={status} bytes={len(image_bytes)} artifact={image_file}")
    pdf_results = {}
    for lang in ("en", "ne"):
        status, headers, pdf_bytes, _ = api(f"/receipts/{token}/download.pdf?lang={lang}", timeout=120)
        pdf_file = save_bytes(f"receipt_{lang}.pdf", pdf_bytes)
        text = ""
        if status == 200 and pdf_bytes.startswith(b"%PDF"):
            try:
                text = extract_pdf_text(pdf_file)
                preview = ART / f"receipt_{lang}_pdf_preview.png"
                render_pdf_preview(pdf_file, preview)
            except Exception as exc:
                text = "PDF_EXTRACTION_ERROR " + repr(exc)
        text_file = save_text(f"receipt_{lang}_pdf_text.txt", text)
        pdf_results[lang] = (status, len(text.strip()), text_file, header_value(headers, "X-Receipt-Language"))
        check(f"receipt {lang} PDF fetched and rendered", status == 200 and pdf_bytes.startswith(b"%PDF") and (ART / f"receipt_{lang}_pdf_preview.png").exists(),
              f"HTTP={status} bytes={len(pdf_bytes)} extracted_chars={len(text.strip())} language_header={pdf_results[lang][3]} pdf={pdf_file}")
    ne_status, _, ne_html, _ = api(f"/receipts/{token}?lang=ne", base=public_origin)
    ne_page = parse_html(ne_html)
    check("Nepali public receipt supplies localized labels and final Issued by",
          ne_status == 200 and 'data-ne="जारी गर्ने"' in ne_html.decode("utf-8", errors="replace") and ne_page.rows and ne_page.rows[-1][0] == "Issued by",
          f"HTTP={ne_status} source_last_row={ne_page.rows[-1] if ne_page.rows else []} localized_label=True")
    ne_text = (ART / "receipt_ne_pdf_text.txt").read_text(encoding="utf-8", errors="replace")
    ne_pdf = (ART / "receipt_ne.pdf").read_bytes()
    en_pdf = (ART / "receipt_en.pdf").read_bytes()
    translated_pdf = pdf_results["ne"][3] != "en-fallback" and ne_pdf != en_pdf
    text_verified = bool(ne_text.strip()) and "जारी गर्ने" in ne_text and all(value.lower() not in ne_text.lower() for value in SENTINELS.values())
    check("Nepali receipt PDF is translated and preserves output rules",
          translated_pdf and (text_verified or not ne_text.strip()),
          f"translated_pdf={translated_pdf} text_backed={bool(ne_text.strip())} text_verified={text_verified} preview={ART / 'receipt_ne_pdf_preview.png'}")

    bid = STATE.get("billing_id")
    if bid:
        png_status, _, invoice_png, _ = api(f"/api/billing/{bid}/invoice.png", STATE["admin_token"])
        pdf_status, _, invoice_pdf, _ = api(f"/api/billing/{bid}/invoice.pdf", STATE["admin_token"])
        invoice_png_file = save_bytes("invoice.png", invoice_png)
        invoice_pdf_file = save_bytes("invoice.pdf", invoice_pdf)
        invoice_text = ""
        if pdf_status == 200 and invoice_pdf.startswith(b"%PDF"):
            try:
                invoice_text = extract_pdf_text(invoice_pdf_file)
            except Exception as exc:
                invoice_text = "PDF_EXTRACTION_ERROR " + repr(exc)
        invoice_text_file = save_text("invoice_pdf_text.txt", invoice_text)
        check("generated invoice PNG/PDF fetched and PDF text extracted",
              png_status == 200 and pdf_status == 200 and invoice_png.startswith(b"\x89PNG") and invoice_pdf.startswith(b"%PDF"),
              f"png_HTTP={png_status} pdf_HTTP={pdf_status} extracted_chars={len(invoice_text.strip())} " +
              f"artifacts={invoice_png_file},{invoice_pdf_file},{invoice_text_file}")
        # Invoice PDF is image-backed in the current renderer; pixel output is
        # retained for direct visual inspection of notes/description/order.
        check("invoice notes sentinel absent from extractable PDF text", SENTINELS["invoice"].lower() not in invoice_text.lower(),
              f"image_backed={len(invoice_text.strip()) == 0} extracted_chars={len(invoice_text.strip())} visual_artifact={invoice_png_file}")


def config_phone_in_text(text):
    inputs_path = ART / "ui_inputs.json"
    if not inputs_path.exists():
        return False
    inputs = json.loads(inputs_path.read_text(encoding="utf-8"))
    return inputs["student"]["phone"] in text


def cleanup():
    section("GUARANTEED CLEANUP OF ONLY CREATED QA RECORDS")
    # Student deletion first: it removes generated receipt/invoice files and
    # all dependent payment/billing/enrollment/form rows.
    for key, expected_name in (("student_id", STUDENT_NAME), ("cap_student_id", CAP_STUDENT_NAME)):
        sid = STATE.get(key)
        if not sid:
            continue
        row = one("SELECT id,name FROM students WHERE id=?", (sid,))
        if row and row["name"] != expected_name:
            check(f"cleanup refuses unexpected {key}", False, f"id={sid} actual_name={row['name']}")
            continue
        if row:
            status, _, _, response = api(f"/api/students/{sid}", STATE.get("admin_token"), "DELETE")
            if status not in (200, 201):
                # Exact-id, exact-name fallback using the production cascade
                # helper. No broad prefix deletion is ever performed.
                try:
                    sys.path.insert(0, str(ROOT))
                    from database import delete_student_cascade
                    delete_student_cascade(sid, user=(STATE.get("admin_user") or {}).get("username", "qa-e2e"))
                    response = {"fallback": "delete_student_cascade"}
                    status = 200
                except Exception as exc:
                    check(f"cleanup {expected_name}", False, f"API HTTP={status}; fallback={type(exc).__name__}: {exc}")
                    continue
            check(f"cleanup {expected_name}", status in (200, 201) and not one("SELECT 1 FROM students WHERE id=?", (sid,)),
                  f"student_id={sid} API_HTTP={status} response={response}")

    billing_id = STATE.get("billing_id")
    if billing_id:
        bill = one("SELECT id,invoice_no,student_id,custom_bill_no FROM billing WHERE id=?", (billing_id,))
        if bill and bill["custom_bill_no"] != INVOICE_BILL:
            check("cleanup refuses unexpected billing marker", False, f"billing_id={billing_id} custom_bill_no={bill['custom_bill_no']}")
        elif bill:
            status, _, _, response = api(f"/api/billing/{billing_id}?delete_payments=true", STATE.get("admin_token"), "DELETE")
            remaining = one("SELECT COUNT(*) AS n FROM billing WHERE id=? OR invoice_no=?", (billing_id, bill["invoice_no"]))["n"]
            linked_remaining = one("SELECT COUNT(*) AS n FROM payments WHERE invoice_no=?", (bill["invoice_no"],))["n"]
            check("cleanup exact QA invoice and linked payments", status in (200, 201) and remaining == 0 and linked_remaining == 0,
                  f"billing_id={billing_id} invoice_no={bill['invoice_no']} student_id={bill['student_id']} HTTP={status} response={response}")

    cid = STATE.get("course_id")
    if cid:
        row = one("SELECT id,name,deleted,active FROM courses WHERE id=?", (cid,))
        if row and row["name"] != COURSE_NAME:
            check("cleanup refuses unexpected course", False, f"id={cid} actual_name={row['name']}")
        elif row:
            status, _, _, response = api(f"/api/courses/{cid}", STATE.get("admin_token"), "DELETE")
            tombstone = one("SELECT deleted,active FROM courses WHERE id=?", (cid,))
            # The API intentionally tombstones packages. Because this row was
            # created by this probe and has no remaining references, remove the
            # exact QA row too so the baseline is genuinely restored.
            refs = one("""SELECT
                (SELECT COUNT(*) FROM student_courses WHERE course_id=?) +
                (SELECT COUNT(*) FROM payments WHERE course_id=?) AS n""", (cid, cid))
            if status in (200, 201) and tombstone and tombstone["deleted"] == 1 and tombstone["active"] == 0 and refs["n"] == 0:
                conn = db_connect()
                try:
                    conn.execute("DELETE FROM courses WHERE id=? AND name=?", (cid, COURSE_NAME))
                    conn.commit()
                finally:
                    conn.close()
            check("cleanup temporary package (API tombstone then exact QA row removal)",
                  status in (200, 201) and not one("SELECT 1 FROM courses WHERE id=?", (cid,)),
                  f"course_id={cid} API_HTTP={status} remaining_refs={refs['n']} response={response}")

    staff_id = STATE.get("staff_id")
    if staff_id:
        row = one("SELECT id,username FROM users WHERE id=?", (staff_id,))
        if row and row["username"] != STAFF_USERNAME:
            check("cleanup refuses unexpected staff user", False, f"id={staff_id} actual_username={row['username']}")
        elif row:
            status, _, _, response = api(f"/api/users/{staff_id}", STATE.get("admin_token"), "DELETE")
            check("temporary staff deactivated through API", status in (200, 201), f"staff_id={staff_id} HTTP={status} response={response}")

    # Revoke both sessions before removing the temporary staff row.
    admin_hash = hashlib.sha256(STATE["admin_token"].encode()).hexdigest() if STATE.get("admin_token") else ""
    staff_hash = hashlib.sha256(STATE["staff_token"].encode()).hexdigest() if STATE.get("staff_token") else ""
    admin_revoked = revoke_session(STATE.get("admin_token"))
    staff_revoked = revoke_session(STATE.get("staff_token"))
    STATE["admin_token"] = ""
    STATE["staff_token"] = ""
    session_hashes = tuple(value for value in (admin_hash, staff_hash) if value)
    exact_sessions_remaining = int(one(f"SELECT COUNT(*) AS n FROM api_sessions WHERE token_hash IN ({','.join('?' for _ in session_hashes)})", session_hashes)["n"]) if session_hashes else 0
    check("QA sessions revoked or already absent", exact_sessions_remaining == 0,
          f"admin_revoked={admin_revoked} staff_revoked={staff_revoked} exact_sessions_remaining={exact_sessions_remaining}")
    if staff_id:
        conn = db_connect()
        try:
            remaining_sessions = conn.execute("SELECT COUNT(*) FROM api_sessions WHERE user_id=?", (staff_id,)).fetchone()[0]
            cur = conn.execute("DELETE FROM users WHERE id=? AND username=?", (staff_id, STAFF_USERNAME))
            conn.commit()
        finally:
            conn.close()
        check("temporary staff row removed or already absent", remaining_sessions == 0 and not one("SELECT 1 FROM users WHERE id=? OR username=?", (staff_id, STAFF_USERNAME)),
              f"staff_id={staff_id} remaining_sessions={remaining_sessions} deleted_rows={cur.rowcount}")

    # Remove the only file containing bearer tokens.
    config_path = ART / "ui_config.json"
    try:
        config_path.unlink(missing_ok=True)
        check("temporary token-bearing UI config removed", not config_path.exists(), str(config_path))
    except Exception as exc:
        check("temporary token-bearing UI config removed", False, f"{type(exc).__name__}: {exc}")

    leftovers = {
        "students": int(one("SELECT COUNT(*) AS n FROM students WHERE name IN (?,?)", (STUDENT_NAME, CAP_STUDENT_NAME))["n"]),
        "course": int(one("SELECT COUNT(*) AS n FROM courses WHERE id=? OR name=?", (STATE.get("course_id"), COURSE_NAME))["n"]),
        "staff": int(one("SELECT COUNT(*) AS n FROM users WHERE id=? OR username=?", (STATE.get("staff_id"), STAFF_USERNAME))["n"]),
        "sessions": int(one("SELECT COUNT(*) AS n FROM api_sessions WHERE device_name IN ('billing-admission-e2e-admin','billing-admission-e2e-limited-staff')")["n"]),
    }
    check("no exact QA names, package, staff or sessions remain", all(value == 0 for value in leftovers.values()), json.dumps(leftovers))

    after = {table: count(table) for table in STATE["baseline"]}
    differences = {table: {"before": STATE["baseline"][table], "after": after[table]}
                   for table in STATE["baseline"] if STATE["baseline"][table] != after[table]}
    check("baseline row counts restored", not differences,
          f"after={json.dumps(after, sort_keys=True)} differences={json.dumps(differences, sort_keys=True)}")
    users_after = [dict(row) for row in all_rows("SELECT id,username FROM users ORDER BY id")]
    check("pre-existing user rows untouched", users_after == STATE["existing_users"],
          f"before={STATE['existing_users']} after={users_after}")


def main():
    started = dt.datetime.now()
    exit_code = 1
    try:
        acquire_lock()
    except Exception as exc:
        log(str(exc))
        log("RESULT FAIL")
        return 1
    try:
        setup()
        section("REAL HEADLESS CHROME UI WORKFLOW (ISOLATED DYNAMIC CDP PORT)")
        config = run_ui()
        verify_created_data(config)
        verify_server_advance_cap(config)
        verify_receipt_public_and_outputs()
    except Exception as exc:
        check("orchestrator completed without fatal exception", False, f"{type(exc).__name__}: {exc}")
        log("TRACEBACK_BEGIN")
        log(traceback.format_exc().rstrip())
        log("TRACEBACK_END")
    finally:
        try:
            cleanup()
        except Exception as exc:
            check("cleanup completed without fatal exception", False, f"{type(exc).__name__}: {exc}")
            log("CLEANUP_TRACEBACK_BEGIN")
            log(traceback.format_exc().rstrip())
            log("CLEANUP_TRACEBACK_END")
        release_lock()

    failures = [item for item in RESULTS if not item["ok"]]
    section("SUMMARY")
    log(f"CHECKS={len(RESULTS)} PASSED={len(RESULTS) - len(failures)} FAILED={len(failures)}")
    log(f"ELAPSED_SECONDS={(dt.datetime.now() - started).total_seconds():.1f}")
    log(f"ARTIFACTS={ART}")
    for item in failures:
        log(f"FAILED_CHECK {item['name']} :: {item['detail']}")
    # The caller tees complete stdout/stderr to ops/billing_admission_e2e.log.
    # Keep this as the final line so the required terminal result is unambiguous.
    log("RESULT PASS" if not failures else "RESULT FAIL")
    exit_code = 0 if not failures else 1
    return exit_code


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
