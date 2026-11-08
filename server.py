"""Local receipt verification service.

Serves the tokenized receipt page and downloadable PNG/PDF. The QR code on every
printed receipt points at ``/receipts/<token>``. This service binds to localhost
by default; it can be exposed on a LAN or behind an HTTPS reverse proxy.

This is a real, runnable service. Public internet exposure still requires a
domain, TLS certificate and hosting, which are deployment concerns.
"""
import datetime
import hashlib
import html
import os
import secrets
import threading
import uuid

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, Field

from database import (
    get_db, hash_password, needs_rehash, record_audit, validate_password,
    verify_password,
)
from ledger import record_payment, reverse_payment
from receipts import get_receipt_by_token, render_receipt

app = FastAPI(title="Namaste Buddha Service", docs_url="/api/docs", redoc_url=None)

_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


def _payment_for_receipt(payment_id):
    conn = get_db()
    try:
        row = conn.execute(
            """SELECT p.*, s.name AS student_name, s.admission_no, s.phone,
                      c.name AS course_name
               FROM payments p
               LEFT JOIN students s ON p.student_id=s.id
               LEFT JOIN courses c ON p.course_id=c.id
               WHERE p.id=?""",
            (payment_id,),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


@app.get("/health")
def health():
    return {"status": "ok", "service": "namaste-buddha"}


def _iso_now():
    return datetime.datetime.now().isoformat(timespec="seconds")


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _public_user(row):
    if not row:
        return None
    return {
        "id": row["id"],
        "username": row["username"],
        "full_name": row["full_name"],
        "role": row["role"],
        "must_change_password": bool(row["must_change_password"]),
    }


class LoginRequest(BaseModel):
    username: str
    password: str
    device_name: str = "Android app"


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str
    confirm_password: str


class StudentCreateRequest(BaseModel):
    admission_no: str = ""
    name: str
    father_name: str = ""
    mother_name: str = ""
    phone: str = ""
    email: str = ""
    address: str = ""
    license_category: str = ""
    package_name: str = ""
    guardian: str = ""
    emergency_contact: str = ""
    admission_date: str = Field(default_factory=lambda: datetime.date.today().isoformat())


class StudentUpdateRequest(BaseModel):
    admission_no: str | None = None
    name: str | None = None
    father_name: str | None = None
    mother_name: str | None = None
    phone: str | None = None
    email: str | None = None
    address: str | None = None
    license_category: str | None = None
    package_name: str | None = None
    guardian: str | None = None
    emergency_contact: str | None = None
    status: str | None = None


class EnrollmentCreateRequest(BaseModel):
    student_id: int
    course_id: int
    start_date: str = Field(default_factory=lambda: datetime.date.today().isoformat())
    end_date: str = ""
    fee: float | None = None
    discount: float = 0
    deposit: float = 0
    status: str = "Active"


class PaymentCreateRequest(BaseModel):
    student_id: int
    amount: float
    method: str = "Cash"
    course_id: int | None = None
    enrollment_id: int | None = None
    invoice_no: str | None = None
    notes: str = ""
    date: str | None = None
    idempotency_key: str = ""


class PaymentReverseRequest(BaseModel):
    reason: str = "Reversal"


def _current_user(authorization: str = Header(None)):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing bearer token")
    token = authorization[7:].strip()
    conn = get_db()
    try:
        row = conn.execute(
            """SELECT u.id, u.username, u.full_name, u.role, u.active,
                      u.must_change_password, s.expires_at
               FROM api_sessions s JOIN users u ON u.id=s.user_id
               WHERE s.token_hash=?""",
            (_hash_token(token),),
        ).fetchone()
        if not row or not row["active"]:
            raise HTTPException(status_code=401, detail="Invalid session")
        if row["expires_at"] < _iso_now():
            raise HTTPException(status_code=401, detail="Session expired")
        conn.execute("UPDATE api_sessions SET last_used_at=? WHERE token_hash=?",
                     (_iso_now(), _hash_token(token)))
        conn.commit()
        return _public_user(row)
    finally:
        conn.close()


@app.post("/api/auth/login")
def api_login(payload: LoginRequest):
    username = payload.username.strip()
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT * FROM users WHERE username=? AND active=1", (username,)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=401, detail="Invalid credentials")
        locked = row["locked_until"]
        if locked and datetime.datetime.fromisoformat(locked) > datetime.datetime.now():
            raise HTTPException(status_code=423, detail="Account locked")
        if not verify_password(payload.password, row["password"]):
            failed = int(row["failed_attempts"] or 0) + 1
            locked_until = None
            if failed >= 5:
                locked_until = (datetime.datetime.now() + datetime.timedelta(minutes=15)).isoformat(timespec="seconds")
                failed = 0
            conn.execute("UPDATE users SET failed_attempts=?, locked_until=? WHERE id=?",
                         (failed, locked_until, row["id"]))
            conn.commit()
            raise HTTPException(status_code=401, detail="Invalid credentials")
        new_hash = row["password"]
        force_change = bool(row["must_change_password"])
        if needs_rehash(row["password"]):
            new_hash = hash_password(payload.password)
            force_change = True
        conn.execute(
            """UPDATE users SET password=?, password_algo=?, failed_attempts=0,
               locked_until=NULL, last_login=?, must_change_password=? WHERE id=?""",
            (new_hash, "bcrypt" if new_hash.startswith("$2") else "pbkdf2",
             _iso_now(), 1 if force_change else 0, row["id"]),
        )
        token = secrets.token_urlsafe(32)
        expires = (datetime.datetime.now() + datetime.timedelta(days=30)).isoformat(timespec="seconds")
        conn.execute(
            "INSERT INTO api_sessions(token_hash,user_id,device_name,created_at,expires_at,last_used_at) VALUES(?,?,?,?,?,?)",
            (_hash_token(token), row["id"], payload.device_name[:120], _iso_now(), expires, _iso_now()),
        )
        conn.commit()
        user = _public_user(row) or {}
        user["must_change_password"] = force_change
        return {"access_token": token, "token_type": "bearer", "user": user}
    finally:
        conn.close()


@app.get("/api/auth/me")
def api_me(user=Depends(_current_user)):
    return {"user": user}


@app.post("/api/auth/change-password")
def api_change_password(payload: ChangePasswordRequest, user=Depends(_current_user)):
    ok, message = validate_password(payload.new_password)
    if not ok:
        raise HTTPException(status_code=400, detail=message)
    if payload.new_password != payload.confirm_password:
        raise HTTPException(status_code=400, detail="Passwords do not match")
    conn = get_db()
    try:
        row = conn.execute("SELECT password FROM users WHERE id=?", (user["id"],)).fetchone()
        if not row or not verify_password(payload.current_password, row["password"]):
            raise HTTPException(status_code=401, detail="Current password is incorrect")
        conn.execute("UPDATE users SET password=?,password_algo='bcrypt',must_change_password=0 WHERE id=?",
                     (hash_password(payload.new_password), user["id"]))
        conn.commit()
        record_audit(user["username"], "Changed password via API")
        return {"status": "ok"}
    finally:
        conn.close()


@app.post("/api/auth/logout", status_code=204)
def api_logout(authorization: str = Header(None)):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing bearer token")
    token = authorization[7:].strip()
    conn = get_db()
    try:
        conn.execute("DELETE FROM api_sessions WHERE token_hash=?", (_hash_token(token),))
        conn.commit()
    finally:
        conn.close()
    return {"status": "ok"}


@app.get("/api/dashboard")
def api_dashboard(user=Depends(_current_user)):
    today = datetime.date.today().isoformat()
    month_start = datetime.date.today().replace(day=1).isoformat()
    year_start = datetime.date.today().replace(month=1, day=1).isoformat()
    conn = get_db()
    try:
        def one(sql, args=()):
            return conn.execute(sql, args).fetchone()[0]
        return {
            "today_revenue": one("SELECT COALESCE(SUM(amount),0) FROM payments WHERE date=? AND status='Posted'", (today,)),
            "today_expenses": one("SELECT COALESCE(SUM(amount),0) FROM expenses WHERE date=?", (today,)),
            "month_revenue": one("SELECT COALESCE(SUM(amount),0) FROM payments WHERE date>=? AND status='Posted'", (month_start,)),
            "year_revenue": one("SELECT COALESCE(SUM(amount),0) FROM payments WHERE date>=? AND status='Posted'", (year_start,)),
            "lifetime_revenue": one("SELECT COALESCE(SUM(amount),0) FROM payments WHERE status='Posted'"),
            "lifetime_expenses": one("SELECT COALESCE(SUM(amount),0) FROM expenses"),
            "active_students": one("SELECT COUNT(*) FROM students WHERE status='Active'"),
            "today_attendance": one("SELECT COUNT(*) FROM daily_attendance WHERE date=? AND status='Present'", (today,)),
            "outstanding_fees": one("SELECT COALESCE(SUM(balance),0) FROM student_courses WHERE status='Active'"),
            "pending_sync": one("SELECT COUNT(*) FROM sync_outbox WHERE synced=0"),
        }
    finally:
        conn.close()


@app.get("/api/students")
def api_students(q: str = "", limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0),
                 user=Depends(_current_user)):
    conn = get_db()
    try:
        if q.strip():
            like = f"%{q.strip()}%"
            rows = conn.execute(
                """SELECT id,admission_no,name,father_name,phone,email,license_category,
                          package_name,status,admission_date,version
                   FROM students
                   WHERE name LIKE ? OR admission_no LIKE ? OR phone LIKE ?
                   ORDER BY id DESC LIMIT ? OFFSET ?""",
                (like, like, like, limit, offset),
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT id,admission_no,name,father_name,phone,email,license_category,
                          package_name,status,admission_date,version
                   FROM students ORDER BY id DESC LIMIT ? OFFSET ?""",
                (limit, offset),
            ).fetchall()
        return {"students": [dict(r) for r in rows], "count": len(rows)}
    finally:
        conn.close()


@app.post("/api/students", status_code=201)
def api_create_student(payload: StudentCreateRequest, user=Depends(_current_user)):
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Name is required")
    admission_no = payload.admission_no.strip() or f"ADM-{datetime.date.today().strftime('%Y%m%d')}-{secrets.token_hex(2).upper()}"
    now = _iso_now()
    conn = get_db()
    try:
        cur = conn.execute(
            """INSERT INTO students(admission_no,name,father_name,mother_name,address,phone,email,
               license_category,package_name,admission_date,guardian,emergency_contact,status,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (admission_no, name, payload.father_name.strip(), payload.mother_name.strip(),
             payload.address.strip(), payload.phone.strip(), payload.email.strip(),
             payload.license_category.strip(), payload.package_name.strip(),
             payload.admission_date.strip() or datetime.date.today().isoformat(),
             payload.guardian.strip(), payload.emergency_contact.strip(), "Active", now, now),
        )
        conn.commit()
        record_audit(user["username"], "Created student via API", admission_no)
        row = conn.execute("SELECT id,admission_no,name,status FROM students WHERE id=?", (cur.lastrowid,)).fetchone()
        return dict(row)
    except Exception as exc:
        conn.rollback()
        if "UNIQUE" in str(exc).upper():
            raise HTTPException(status_code=409, detail="Admission number already exists")
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        conn.close()


@app.get("/api/students/{student_id}")
def api_student(student_id: int, user=Depends(_current_user)):
    conn = get_db()
    try:
        row = conn.execute(
            """SELECT id,admission_no,name,father_name,mother_name,phone,email,address,
                      license_category,package_name,status,admission_date,guardian,emergency_contact,version
               FROM students WHERE id=?""",
            (student_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Student not found")
        return dict(row)
    finally:
        conn.close()


@app.patch("/api/students/{student_id}")
def api_update_student(student_id: int, payload: StudentUpdateRequest, user=Depends(_current_user)):
    updates = {k: v for k, v in payload.dict(exclude_unset=True).items() if v is not None}
    if not updates:
        raise HTTPException(status_code=400, detail="No fields to update")
    if "name" in updates and not updates["name"].strip():
        raise HTTPException(status_code=400, detail="Name cannot be empty")
    allowed = {"admission_no", "name", "father_name", "mother_name", "phone", "email", "address",
               "license_category", "package_name", "guardian", "emergency_contact", "status"}
    fields = [k for k in updates if k in allowed]
    if not fields:
        raise HTTPException(status_code=400, detail="No editable fields supplied")
    assignments = ", ".join(f"{field}=?" for field in fields)
    values = [str(updates[field]).strip() for field in fields]
    conn = get_db()
    try:
        row = conn.execute("SELECT id FROM students WHERE id=?", (student_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Student not found")
        conn.execute(f"UPDATE students SET {assignments}, updated_at=?, version=COALESCE(version,1)+1 WHERE id=?",
                     (*values, _iso_now(), student_id))
        conn.commit()
        record_audit(user["username"], "Updated student via API", str(student_id))
        return {"status": "ok", "id": student_id}
    except Exception as exc:
        conn.rollback()
        if "UNIQUE" in str(exc).upper():
            raise HTTPException(status_code=409, detail="Admission number already exists")
        if str(exc) in {"Student not found"}:
            raise
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        conn.close()


@app.delete("/api/students/{student_id}")
def api_archive_student(student_id: int, user=Depends(_current_user)):
    conn = get_db()
    try:
        cur = conn.execute(
            "UPDATE students SET status='Archived', updated_at=?, version=COALESCE(version,1)+1 WHERE id=?",
            (_iso_now(), student_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Student not found")
        conn.commit()
        record_audit(user["username"], "Archived student via API", str(student_id))
        return {"status": "ok", "id": student_id}
    finally:
        conn.close()


RECORD_TABLES = {
    "instructors": ["id", "name", "license_no", "phone", "salary", "email", "status"],
    "vehicles": ["id", "reg_no", "type", "model", "insurance_date", "fitness_date", "status"],
    "billing": ["id", "invoice_no", "student_id", "total", "paid", "due", "method", "date", "status"],
    "expenses": ["id", "category", "amount", "date", "description", "vendor", "method", "status"],
    "attendance": ["id", "student_id", "course_id", "date", "status", "check_in", "check_out"],
    "scheduling": ["id", "student_id", "instructor_id", "vehicle_id", "date", "time", "type", "status"],
    "license_tests": ["id", "student_id", "test_type", "date", "result", "score", "notes"],
    "certificates": ["id", "student_id", "type", "issue_date", "cert_no"],
    "inventory": ["id", "item", "category", "quantity", "unit_price", "supplier", "min_stock"],
    "employees": ["id", "name", "role", "phone", "salary", "join_date", "status"],
    "notifications": ["id", "message", "type", "date", "read"],
}


@app.get("/api/records")
def api_records(table: str, limit: int = Query(200, ge=1, le=1000), user=Depends(_current_user)):
    if table not in RECORD_TABLES:
        raise HTTPException(status_code=400, detail="Unsupported table")
    table_name = "daily_attendance" if table == "attendance" else table
    columns = RECORD_TABLES[table]
    sql = f"SELECT {','.join(columns)} FROM {table_name} ORDER BY id DESC LIMIT ?"
    conn = get_db()
    try:
        rows = conn.execute(sql, (limit,)).fetchall()
        return {"table": table, "records": [dict(r) for r in rows]}
    finally:
        conn.close()


@app.get("/api/courses")
def api_courses(user=Depends(_current_user)):
    conn = get_db()
    try:
        rows = conn.execute("SELECT id,name,type,duration_days,fee,description,active FROM courses ORDER BY name").fetchall()
        return {"courses": [dict(r) for r in rows]}
    finally:
        conn.close()


@app.get("/api/enrollments")
def api_enrollments(user=Depends(_current_user)):
    conn = get_db()
    try:
        rows = conn.execute(
            """SELECT sc.id, sc.student_id, s.name AS student_name, sc.course_id, c.name AS course_name,
                      sc.start_date, sc.end_date, sc.status, sc.fee, sc.discount, sc.total_fee,
                      sc.deposit, sc.balance
               FROM student_courses sc
               JOIN students s ON s.id=sc.student_id
               JOIN courses c ON c.id=sc.course_id
               ORDER BY sc.id DESC LIMIT 500""",
        ).fetchall()
        return {"enrollments": [dict(r) for r in rows]}
    finally:
        conn.close()


@app.post("/api/enrollments", status_code=201)
def api_create_enrollment(payload: EnrollmentCreateRequest, user=Depends(_current_user)):
    conn = get_db()
    try:
        course = conn.execute("SELECT id,fee,duration_days FROM courses WHERE id=? AND active=1", (payload.course_id,)).fetchone()
        student = conn.execute("SELECT id FROM students WHERE id=?", (payload.student_id,)).fetchone()
        if not student:
            raise HTTPException(status_code=404, detail="Student not found")
        if not course:
            raise HTTPException(status_code=404, detail="Course not found")
        fee = float(payload.fee if payload.fee is not None else course["fee"] or 0)
        discount = float(payload.discount or 0)
        deposit = float(payload.deposit or 0)
        total = max(0.0, fee - discount)
        balance = max(0.0, total - deposit)
        end_date = payload.end_date.strip()
        if not end_date:
            try:
                end_date = (datetime.date.fromisoformat(payload.start_date) + datetime.timedelta(days=int(course["duration_days"] or 0))).isoformat()
            except Exception:
                end_date = ""
        cur = conn.execute(
            """INSERT INTO student_courses(student_id,course_id,start_date,end_date,status,fee,discount,total_fee,deposit,balance)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (payload.student_id, payload.course_id, payload.start_date, end_date,
             payload.status, fee, discount, total, deposit, balance),
        )
        conn.commit()
        record_audit(user["username"], "Created enrollment via API", str(cur.lastrowid))
        return {"id": cur.lastrowid}
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        conn.close()


@app.get("/api/payments")
def api_payments(user=Depends(_current_user)):
    conn = get_db()
    try:
        rows = conn.execute(
            """SELECT p.id,p.student_id,s.name AS student_name,s.admission_no,p.course_id,p.amount,
                      p.date,p.method,p.balance_before,p.balance_after,p.invoice_no,p.receipt_no,p.status
               FROM payments p LEFT JOIN students s ON s.id=p.student_id
               ORDER BY p.id DESC LIMIT 500""",
        ).fetchall()
        return {"payments": [dict(r) for r in rows]}
    finally:
        conn.close()


@app.post("/api/payments", status_code=201)
def api_create_payment(payload: PaymentCreateRequest, user=Depends(_current_user)):
    idempotency_key = payload.idempotency_key.strip() or f"mobile:{uuid.uuid4()}"
    try:
        payment = record_payment(
            student_id=payload.student_id,
            amount=payload.amount,
            method=payload.method or "Cash",
            notes=payload.notes or "",
            course_id=payload.course_id,
            enrollment_id=payload.enrollment_id,
            invoice_no=payload.invoice_no,
            idempotency_key=idempotency_key,
            date=payload.date or None,
            user=user["username"],
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    record_audit(user["username"], "Recorded payment via API", payment.get("receipt_no", ""))
    receipt = None
    receipt_error = None
    try:
        receipt = render_receipt(payment["id"])
        payment["receipt"] = {
            "receipt_no": receipt["receipt_no"],
            "token": receipt["token"],
            "url": receipt["url"],
            "image_url": f"/receipts/{receipt['token']}/image.png",
            "pdf_url": f"/receipts/{receipt['token']}/download.pdf",
        }
    except Exception as exc:
        receipt_error = str(exc)
    payment["receipt_error"] = receipt_error
    return payment


@app.post("/api/payments/{payment_id}/reverse")
def api_reverse_payment(payment_id: int, payload: PaymentReverseRequest, user=Depends(_current_user)):
    try:
        result = reverse_payment(payment_id, reason=payload.reason or "Reversal", user=user["username"])
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    record_audit(user["username"], "Reversed payment via API", str(payment_id))
    return {"status": "ok", "reversal": result}


@app.get("/api/events")
def api_events(since: str = "", user=Depends(_current_user)):
    since_value = since.strip() or "1970-01-01T00:00:00"
    conn = get_db()
    try:
        payments = conn.execute(
            """SELECT id, student_id, amount, date, method, receipt_no, status
               FROM payments WHERE date >= ? ORDER BY id DESC LIMIT 100""",
            (since_value[:10],),
        ).fetchall()
        audit = conn.execute(
            "SELECT id,user,action,details,timestamp FROM audit_log WHERE timestamp>=? ORDER BY id DESC LIMIT 100",
            (since_value,),
        ).fetchall()
        pending = conn.execute("SELECT COUNT(*) FROM sync_outbox WHERE synced=0").fetchone()[0]
        return {
            "payments": [dict(r) for r in payments],
            "audit": [dict(r) for r in audit],
            "pending_sync": pending,
        }
    finally:
        conn.close()



@app.get("/receipts/{token}", response_class=HTMLResponse)
def receipt_page(token: str):
    receipt = get_receipt_by_token(token)
    if not receipt:
        raise HTTPException(status_code=404, detail="Receipt not found")
    payment = _payment_for_receipt(receipt["payment_id"]) or {}
    png_url = f"/receipts/{token}/image.png"
    pdf_url = f"/receipts/{token}/download.pdf"
    safe = lambda value: html.escape("" if value is None else str(value))
    rows = [
        ("Receipt number", receipt.get("receipt_no")),
        ("Date", payment.get("date")),
        ("Student", payment.get("student_name")),
        ("Admission number", payment.get("admission_no")),
        ("Course", payment.get("course_name") or "General / multiple courses"),
        ("Amount paid", f"Rs. {float(receipt.get('amount_minor') or 0) / 100:,.2f}"),
        ("Payment method", payment.get("method")),
        ("Remaining balance", f"Rs. {float(payment.get('balance_after') or 0):,.2f}"),
    ]
    table = "".join(
        f"<tr><th>{safe(label)}</th><td>{safe(value)}</td></tr>" for label, value in rows
    )
    page = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow">
<title>Receipt {safe(receipt.get('receipt_no'))} - Namaste Buddha</title>
<style>
body{{margin:0;background:#f0f2f5;font-family:'Segoe UI',Arial,sans-serif;color:#1a1a2e}}
.header{{background:#12224a;color:#fff;padding:22px 28px;border-bottom:5px solid #d9252a}}
.header h1{{margin:0;font-size:22px;letter-spacing:1px}}
.header p{{margin:4px 0 0;color:#c9d3ea;font-size:13px}}
.wrap{{max-width:860px;margin:28px auto;padding:0 16px}}
.card{{background:#fff;border-radius:10px;box-shadow:0 6px 24px rgba(18,34,74,.12);padding:26px}}
h2{{margin:0 0 6px;color:#12224a}}
.muted{{color:#667085;font-size:13px;margin-top:0}}
table{{width:100%;border-collapse:collapse;margin:18px 0}}
th,td{{text-align:left;padding:10px 12px;border-bottom:1px solid #e8ebf2;font-size:14px}}
th{{width:42%;color:#667085;font-weight:600}}
.actions{{display:flex;gap:12px;flex-wrap:wrap;margin-top:18px}}
a.button{{display:inline-block;padding:11px 18px;border-radius:7px;background:#12224a;color:#fff;
text-decoration:none;font-weight:600;font-size:14px}}
a.secondary{{background:#d9252a}}
.footer{{text-align:center;color:#667085;font-size:12px;margin:22px 0}}
</style></head><body>
<div class="header"><h1>NAMASTE BUDDHA</h1><p>Motor Driving Center &middot; Budhanilkantha-12, Kaphan, Kathmandu</p></div>
<div class="wrap"><div class="card">
<h2>Official payment receipt</h2>
<p class="muted">Verified record from the Namaste Buddha management system.</p>
<table>{table}</table>
<div class="actions">
<a class="button" href="{safe(png_url)}">View receipt image</a>
<a class="button secondary" href="{safe(pdf_url)}">Download PDF</a>
</div>
</div><div class="footer">This page was generated automatically. Receipt tokens are private and unguessable.</div>
</div></body></html>"""
    return HTMLResponse(content=page, headers=_SECURITY_HEADERS)


@app.get("/receipts/{token}/image.png")
def receipt_image(token: str):
    return _receipt_file_response(token, kind="image")


@app.get("/receipts/{token}/download.png")
def receipt_image_download(token: str):
    return _receipt_file_response(token, kind="image", attachment=True)


def _receipt_file_response(token: str, kind="image", attachment=False):
    receipt = get_receipt_by_token(token)
    if not receipt:
        raise HTTPException(status_code=404, detail="Receipt not found")
    if kind == "image":
        path = receipt.get("file_path")
        media_type = "image/png"
        filename = f"{receipt['receipt_no']}.png"
    else:
        path = receipt.get("pdf_path")
        media_type = "application/pdf"
        filename = f"{receipt['receipt_no']}.pdf"
    if not path or not os.path.exists(path):
        raise HTTPException(status_code=404, detail="Receipt file not found")
    headers = dict(_SECURITY_HEADERS)
    if attachment:
        headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    return FileResponse(path, media_type=media_type, filename=filename, headers=headers)


@app.get("/receipts/{token}/download.pdf")
def receipt_pdf(token: str):
    return _receipt_file_response(token, kind="pdf", attachment=True)


@app.get("/admissions/{token}", response_class=HTMLResponse)
def admission_page(token: str):
    conn = get_db()
    try:
        row = conn.execute(
            """SELECT a.id, a.student_id, a.form_no, a.token, s.name AS student_name,
                      s.admission_no, s.phone, s.admission_date, s.status
               FROM admission_forms a LEFT JOIN students s ON s.id=a.student_id
               WHERE a.token=?""",
            (token,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Admission form not found")
        form = dict(row)
    finally:
        conn.close()
    safe = lambda value: html.escape("" if value is None else str(value))
    rows = [
        ("Form number", form.get("form_no")),
        ("Student", form.get("student_name")),
        ("Admission number", form.get("admission_no")),
        ("Phone", form.get("phone")),
        ("Admission date", form.get("admission_date")),
        ("Status", form.get("status")),
    ]
    table = "".join(f"<tr><th>{safe(k)}</th><td>{safe(v)}</td></tr>" for k, v in rows)
    page = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow"><title>Admission {safe(form.get('form_no'))} - Namaste Buddha</title>
<style>body{{margin:0;background:#f0f2f5;font-family:'Segoe UI',Arial,sans-serif;color:#1a1a2e}}
.header{{background:#12224a;color:#fff;padding:22px 28px;border-bottom:5px solid #d9252a}}
.wrap{{max-width:780px;margin:28px auto;padding:0 16px}}.card{{background:#fff;border-radius:10px;padding:26px;box-shadow:0 6px 24px rgba(18,34,74,.12)}}
table{{width:100%;border-collapse:collapse;margin-top:18px}}th,td{{text-align:left;padding:10px 12px;border-bottom:1px solid #e8ebf2}}th{{color:#667085;width:44%}}
</style></head><body><div class="header"><h1>NAMASTE BUDDHA</h1><p>Motor Driving Center</p></div>
<div class="wrap"><div class="card"><h2>Admission form verified</h2><table>{table}</table></div></div></body></html>"""
    return HTMLResponse(content=page, headers=_SECURITY_HEADERS)


class ReceiptServer:
    def __init__(self, host="127.0.0.1", port=8787):
        self.host = host
        self.port = port
        self.server = None
        self.thread = None
        self.error = None

    def start(self):
        import uvicorn
        config = uvicorn.Config(app, host=self.host, port=self.port,
                                log_level="warning", access_log=False)
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self._run, name="receipt-server", daemon=True)
        self.thread.start()
        return self

    def _run(self):
        try:
            self.server.run()
        except Exception as exc:  # port in use, missing socket permission, etc.
            self.error = str(exc)

    @property
    def url(self):
        return f"http://{self.host}:{self.port}"


def start_receipt_server(host="127.0.0.1", port=8787):
    return ReceiptServer(host=host, port=port).start()
