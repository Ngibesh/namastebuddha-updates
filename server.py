"""Local receipt verification service.

Serves the tokenized receipt page and downloadable PNG/PDF. The QR code on every
printed receipt points at ``/receipts/<token>/admission``, which opens the
student's latest digital admission form or falls back to the receipt page. This
service binds to localhost by default; it can be exposed on a LAN or behind an
HTTPS reverse proxy.

This is a real, runnable service. Public internet exposure still requires a
domain, TLS certificate and hosting, which are deployment concerns.
"""
import base64
import csv
import datetime
import asyncio
import hashlib
import hmac
import html
import io
import json
import logging
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
import uuid
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from PIL import Image

from database import (
    DB_PATH, IdempotencyConflict, backup_database, canonical_request_hash, get_db,
    get_idempotency_record, hash_password, idempotency_response, needs_rehash,
    record_audit, record_audit_on_connection, save_idempotency_response,
    validate_database, validate_password, verify_password, delete_student_cascade,
    find_course_name_match, find_mero_package, find_mero_package_identity,
    is_authoritative_mero_course, is_valid_mero_duration, mero_package_key,
    tombstone_course_keys,
)
from ledger import (
    delete_invoice, delete_payment, record_payment, record_payment_on_connection,
    reverse_payment, update_payment,
)
from receipts import (
    BUSINESS_NAME, ensure_receipt_artifact, get_receipt_by_token,
    get_receipt_qr_payload, render_receipt, receipt_base_url,
)
import invoices
from invoices import render_invoice, get_invoice_files, INVOICE_DIR
from branding import display_number, display_label, display_filename, clean_custom_bill_no

app = FastAPI(title="Namaste Buddha Service", docs_url="/api/docs", redoc_url=None)


# ---------------------------------------------------------------------------
# Narrow CORS policy for fixed app origins and ordinary same-origin UI
# ---------------------------------------------------------------------------
BUNDLED_APP_ORIGIN = "https://appassets.androidplatform.net"
IOS_APP_ORIGIN = "capacitor://localhost"
_CORS_METHODS = ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS")
_CORS_HEADERS = "Accept, Content-Type, Authorization, Idempotency-Key"


def _normalized_origin(raw):
    """Return a fixed app origin or strict HTTP(S) origin without path/userinfo."""
    try:
        value = str(raw or "").strip()
        if value.lower() == IOS_APP_ORIGIN:
            return IOS_APP_ORIGIN
        parsed = urlsplit(value)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return None
        if parsed.username is not None or parsed.password is not None or parsed.query or parsed.fragment:
            return None
        if parsed.path not in ("", "/"):
            return None
        port = parsed.port
        if port is not None and not 1 <= port <= 65535:
            return None
        default = 443 if parsed.scheme == "https" else 80
        host = parsed.hostname.lower()
        if ":" in host:
            host = "[" + host + "]"
        return parsed.scheme + "://" + host + ("" if port in (None, default) else ":" + str(port))
    except (TypeError, ValueError):
        return None


def _allowed_cors_origin(request):
    origin = _normalized_origin(request.headers.get("origin"))
    if not origin:
        return None
    if origin in (BUNDLED_APP_ORIGIN, IOS_APP_ORIGIN):
        return origin
    target = _normalized_origin(str(request.base_url))
    return origin if target is not None and origin == target else None


def _append_vary(headers, value):
    current = headers.get("Vary", "")
    values = [item.strip() for item in current.split(",") if item.strip()]
    if value not in values:
        values.append(value)
    headers["Vary"] = ", ".join(values)


# ---------------------------------------------------------------------------
# Central API permission gate
# ---------------------------------------------------------------------------
# Older endpoints each implemented their own checks, which left several write
# routes unprotected. This middleware enforces granular permissions for every
# /api route before the endpoint runs. Admin always bypasses. It never touches
# public routes (login, health, version, receipt downloads, PWA shell).
_API_PUBLIC_PATHS = {
    "/api/auth/login", "/api/auth/change-password", "/api/auth/logout",
    "/api/app/version", "/api/tts.mp3", "/api/net", "/api/devices",
}

# One source of truth for suggestion permissions: the central API gate and
# the grouped (kind=all) endpoint both use these keys so a caller can never
# receive a group it is not allowed to read.
_SUGGEST_PERMISSIONS = {
    # Attendance staff pick students by name/phone, never by raw student ID.
    "student": ("students", "admissions", "attendance"),
    "course": ("courses", "students"),
    "package": ("courses", "students"),
    "receipt": ("payments",),
    "invoice": ("billing",),
}
_SUGGEST_ORDER = ("student", "course", "package", "receipt", "invoice")
_SUGGEST_ROUTES = {
    "student": "students",
    "course": "courses",
    "package": "students",
    "receipt": "payments",
    "invoice": "billing",
}


def _required_permission_for_api(path, method, query):
    """Return ('__admin__',) or accepted permission keys for an API path."""
    # User management and audit are strictly administrator-only.
    if path.startswith("/api/users") or path.startswith("/api/audit"):
        return ("__admin__",)
    if path == "/api/backup":
        return ("__admin__",)
    if path.startswith("/api/import"):
        return ("__admin__",)
    if path in ("/api/auth/me", "/api/reminders/due", "/api/rt/events", "/api/events", "/api/stream"):
        return ()  # authenticated users only; feeds filter records by permission
    if path == "/api/relay/runtime" or path == "/api/reminders/config":
        return ("__admin__",)

    # Financial corrections and reversals are administrator-only actions.
    if "/reverse" in path or (
        method in ("PATCH", "PUT", "DELETE")
        and (path.startswith("/api/payments") or path.startswith("/api/billing"))
    ):
        return ("__admin__",)

    if path.startswith("/api/payments") or path.startswith("/api/receipts"):
        return ("payments",)
    if path.startswith("/api/billing") or "/invoice" in path:
        return ("billing",)
    if path.startswith("/api/debtors"):
        return ("debtors",)
    if path.startswith("/api/students") or path.startswith("/api/admissions"):
        if method in ("GET", "HEAD"):
            return ("students", "admissions", "payments", "billing", "debtors")
        return ("students", "admissions")
    if path.startswith("/api/enrollments"):
        if method in ("GET", "HEAD"):
            return ("enrollments", "students", "admissions", "payments", "billing")
        return ("enrollments", "students")
    if path.startswith("/api/suggest"):
        kind = (query.get("kind") or "student").lower()
        if kind == "all":
            # Any one relevant permission can open global search; the endpoint
            # still filters each group with the same keys below.
            return tuple(dict.fromkeys(
                key for keys in _SUGGEST_PERMISSIONS.values() for key in keys
            ))
        return _SUGGEST_PERMISSIONS.get(kind, ("__deny__",))
    if path == "/api/references/instructors":
        return ("students", "admissions", "enrollments", "schedule", "attendance", "instructors")
    table = None
    if path == "/api/records":
        table = (query.get("table") or "").strip()
    elif path.startswith("/api/records/"):
        table = path[len("/api/records/"):].strip("/").split("/")[0]
    if table is not None:
        if table in ("users", "audit_log") or (
            table in ("billing", "payments")
            and method in ("PATCH", "PUT", "DELETE")
        ):
            return ("__admin__",)
        from_record = {
            "students": ("students", "admissions"),
            "billing": ("billing",), "payments": ("payments",),
            "courses": ("courses",), "services": ("services",),
            "expenses": ("expenses",), "incomes": ("incomes",),
            "attendance": ("attendance",), "staff_attendance": ("staff",),
            "scheduling": ("schedule",), "license_tests": ("tests",),
            "certificates": ("certificates",), "instructors": ("instructors",),
            "vehicles": ("vehicles",), "employees": ("employees",),
            "inventory": ("inventory",), "assets": ("assets",),
            "inquiries": ("inquiries",), "notifications": ("notifications",),
        }
        return from_record.get(table, ("__deny__",))
    if path.startswith("/api/courses"):
        if method in ("GET", "HEAD"):
            return ("courses", "students", "admissions", "payments", "billing", "enrollments")
        return ("courses",)
    if path.startswith("/api/services"):
        return ("services",)
    if path.startswith("/api/expenses"):
        return ("expenses",)
    if path.startswith("/api/incomes"):
        return ("incomes",)
    if path.startswith("/api/attendance"):
        return ("attendance",)
    if path.startswith("/api/scheduling"):
        return ("schedule",)
    if path.startswith("/api/staff"):
        return ("staff",)
    if path.startswith("/api/reliability"):
        return ("__admin__",)
    if path.startswith("/api/dashboard"):
        return ("dashboard",)
    if path.startswith("/api/reports"):
        return ("reports",)
    if path.startswith("/api/statement"):
        return ("statement",)
    if path.startswith("/api/instructors"):
        return ("instructors",)
    if path.startswith("/api/vehicles"):
        return ("vehicles",)
    if path.startswith("/api/employees"):
        return ("employees",)
    if path.startswith("/api/inventory"):
        return ("inventory",)
    if path.startswith("/api/certificates"):
        return ("certificates",)
    if path.startswith("/api/license_tests"):
        return ("tests",)
    if path.startswith("/api/relay/"):
        return ()  # relay router applies device/admin authorization
    return ("__deny__",)


@app.middleware("http")
async def _api_permission_gate(request: Request, call_next):
    path = request.url.path
    if (not path.startswith("/api/") or path in _API_PUBLIC_PATHS
            or path.startswith("/api/public/admissions/")):
        return await call_next(request)
    auth = request.headers.get("authorization", "")
    if not auth.startswith("Bearer "):
        return await call_next(request)  # endpoint returns the canonical 401
    token = auth[7:].strip()
    conn = None
    try:
        conn = get_db()
        row = conn.execute(
            """SELECT u.id, u.username, u.full_name, u.role, u.active,
                      u.must_change_password, u.permissions, u.blur_dashboard
                 FROM api_sessions s JOIN users u ON u.id=s.user_id
                WHERE s.token_hash=?""",
            (_hash_token(token),),
        ).fetchone()
    except Exception:
        row = None
    finally:
        if conn is not None:
            conn.close()
    if not row or not row["active"]:
        return await call_next(request)
    user = _public_user(row)
    required = _required_permission_for_api(path, request.method, request.query_params)
    if required:
        if required == ("__admin__",):
            if not _is_admin(user):
                return JSONResponse({"detail": "Only the administrator can perform this action"}, status_code=403)
        elif required == ("__deny__",):
            return JSONResponse({"detail": "Permission denied"}, status_code=403)
        elif not any(_has_perm(user, key) for key in required):
            return JSONResponse({"detail": "Permission denied"}, status_code=403)
    return await call_next(request)


@app.middleware("http")
async def _bundled_cors_middleware(request: Request, call_next):
    origin = request.headers.get("origin")
    allowed = _allowed_cors_origin(request)
    if request.method == "OPTIONS":
        response = Response(status_code=204)
        if allowed:
            requested_method = request.headers.get("access-control-request-method", "").upper()
            if requested_method in _CORS_METHODS:
                response.headers["Access-Control-Allow-Origin"] = allowed
                response.headers["Access-Control-Allow-Methods"] = ", ".join(_CORS_METHODS)
                response.headers["Access-Control-Allow-Headers"] = _CORS_HEADERS
                response.headers["Access-Control-Max-Age"] = "600"
        _append_vary(response.headers, "Origin")
        _append_vary(response.headers, "Access-Control-Request-Method")
        _append_vary(response.headers, "Access-Control-Request-Headers")
        return response
    response = await call_next(request)
    if origin is not None:
        _append_vary(response.headers, "Origin")
    if allowed:
        response.headers["Access-Control-Allow-Origin"] = allowed
    # Bearer tokens are explicit headers; cookies/credentials are deliberately not enabled.
    return response


@app.get("/", response_class=HTMLResponse)
@app.get("/login", response_class=HTMLResponse)
def root_login_page(request: Request):
    # Desktop/Software entry: serve software login page; also mobile app is served on /mobile.
    try:
        from fastapi.responses import HTMLResponse as _HR
        data = ""
        if not data:
            for f in ("dist/NamasteBuddha/NamasteBuddha.html", "NamasteBuddha.html", "index.html"):
                if os.path.exists(f):
                    data = open(f, encoding="utf-8", errors="ignore").read()
                    break
        if not data:
            # Minimal desktop/software login page (English; user can log in here).
            data = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>Namaste Buddha — Login</title>
<style>
body{font-family:Segoe UI,Arial,sans-serif;background:#0f172a;color:#fff;margin:0;display:flex;align-items:center;justify-content:center;min-height:100vh}
.box{background:#1e293b;padding:32px;border-radius:12px;box-shadow:0 8px 32px rgba(0,0,0,.3);width:320px;text-align:center}
.logo{font-size:22px;font-weight:700;letter-spacing:1px;margin-bottom:8px}
.sub{color:#94a3b8;font-size:13px;margin-bottom:24px}
input{width:100%;padding:12px;margin:8px 0;border-radius:6px;border:none;background:#334155;color:#fff}
button{width:100%;padding:12px;margin-top:12px;border:none;border-radius:6px;background:#f59e0b;color:#111827;font-weight:700;cursor:pointer}
.row{display:flex;gap:8px;margin:8px 0}
.row button{flex:1}
</style></head><body><div class="box"><div class="logo">NAMASTE BUDDHA</div><div class="sub">Motor Driving Center — Software Login</div>
<form id="f"><input id="u" placeholder="Username" autocomplete="username" required/><div class="row"><input id="p" type="password" placeholder="Password" autocomplete="current-password" required/><button type="button" id="tog">Show</button></div><button type="submit" id="loginbtn" style="width:100%;padding:12px;margin-top:12px;border:none;border-radius:6px;background:#f59e0b;color:#111827;font-weight:700;cursor:pointer;font-size:15px">LOGIN</button></form>
<div id="e" style="margin-top:12px;color:#ef4444;font-size:13px"></div><script>
const $=s=>document.querySelector(s); const f=$('#f'); f.onsubmit=async e=>{e.preventDefault();
const u=$('#u')?$('#u').value.trim():''; const p=$('#p')?$('#p').value:'';
try { const r=await fetch('/api/auth/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({username:u,password:p,device_name:'Namaste Buddha Software'})});
const d=await r.json(); const token=d.access_token||d.token; if(r.ok&&token){ localStorage.setItem('nb_token',token); localStorage.setItem('nb_user',JSON.stringify(d.user||{})); location.assign('/dashboard'); } else { $('#e').textContent=d.detail||'Login failed'; }
}catch(err){ $('#e').textContent='Could not connect to server.'; }
}; $('#tog').onclick=()=>{ const pw=$('#p'); pw.type=$('#tog').textContent==='Show'?'text':'password'; $('#tog').textContent=$('#tog').textContent==='Show'?'Hide':'Show'; };
</script></div></body></html>"""
        return _HR(data)
    except Exception:
        return HTMLResponse('<html><body>Namaste Buddha ERP Server</body></html>')

_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}

# Which phone (IP + user agent) opened the app or pulled an update — small rolling log.
_CLIENT_LOG_PATH = os.path.join(
    os.environ.get("NAMASTE_BUDDHA_DATA_DIR") or os.path.dirname(os.path.abspath(__file__)),
    "client_access.jsonl",
)
_CLIENT_LOG_LOCK = threading.Lock()
_CLIENT_LOG_LAST = {}
_CLIENT_LOG_PATHS = {"/mobile", "/install", "/api/app/version", "/download/NamasteBuddha.apk", "/api/rt/events"}


def _log_client(request: Request, status: int):
    try:
        path = request.url.path
        if path not in _CLIENT_LOG_PATHS:
            return
        ip = request.client.host if request.client else ""
        ua = (request.headers.get("user-agent") or "")[:180]
        now = time.time()
        if path == "/api/rt/events":
            # the background watcher polls every 15 s; keep one presence line per 2 min per device
            key = (ip, ua)
            with _CLIENT_LOG_LOCK:
                if now - _CLIENT_LOG_LAST.get(key, 0) < 120:
                    return
                _CLIENT_LOG_LAST[key] = now
        entry = {
            "ts": datetime.datetime.now().isoformat(timespec="seconds"),
            "ip": ip,
            "ua": ua,
            "path": path,
            "q": (request.url.query or "")[:120],
            "status": status,
        }
        with _CLIENT_LOG_LOCK:
            with open(_CLIENT_LOG_PATH, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry) + "\n")
            if os.path.getsize(_CLIENT_LOG_PATH) > 400_000:
                with open(_CLIENT_LOG_PATH, "r", encoding="utf-8") as handle:
                    keep = handle.readlines()[-2000:]
                with open(_CLIENT_LOG_PATH, "w", encoding="utf-8") as handle:
                    handle.writelines(keep)
    except Exception:
        pass


@app.middleware("http")
async def _client_access_middleware(request: Request, call_next):
    response = await call_next(request)
    _log_client(request, response.status_code)
    return response


def _device_snapshot():
    devices = {}
    try:
        with open(_CLIENT_LOG_PATH, "r", encoding="utf-8") as handle:
            lines = handle.readlines()[-4000:]
    except Exception:
        lines = []
    for line in lines:
        try:
            entry = json.loads(line)
        except Exception:
            continue
        ua = entry.get("ua") or ""
        if "Android" not in ua:
            continue
        m = re.search(r";\s*([^;()]+?)\s+Build/([^\s;)]*)", ua)
        model = m.group(1).strip() if m else "Android"
        firmware = m.group(2).strip() if m else ""
        if "NamasteBuddha/" in ua:
            kind = "App"
        elif ua.startswith("Dalvik/"):
            kind = "Background service"
        elif "wv" in ua:
            kind = "In-app browser"
        else:
            kind = "Phone browser"
        key = (model, firmware, kind)
        dev = devices.setdefault(key, {"model": model, "firmware": firmware, "kind": kind, "last": "", "build": "", "hits": 0})
        dev["hits"] += 1
        if entry.get("ts", "") > dev["last"]:
            dev["last"] = entry.get("ts", "")
        q = entry.get("q") or ""
        if q.startswith("b=") and q != "b=test":
            dev["build"] = q[2:]
    out = sorted(devices.values(), key=lambda d: d["last"], reverse=True)
    return out


@app.get("/api/devices")
def api_devices():
    return {"devices": _device_snapshot()}


@app.get("/devices", response_class=HTMLResponse)
def devices_page():
    rows = _device_snapshot()
    latest = ""
    latest_code = 0
    try:
        release = _apk_release_info()
        latest = str(release.get("version_name") or "")
        latest_code = int(release.get("version_code") or 0)
    except Exception:
        latest = ""
        latest_code = 0

    def is_current(build):
        code, _, _name = (build or "").partition("-")
        return code.isdigit() and latest_code and int(code) >= latest_code

    cards = []
    updated_models = {(d["model"], d.get("firmware", "")) for d in rows if d["kind"] == "App" and is_current(d["build"])}
    for d in rows:
        b = d["build"]
        if d["kind"] != "App" and (d["model"], d.get("firmware", "")) in updated_models:
            state, cls = "Up to date", "okb"
            detail = "This phone's app window reports the current build."
        elif not b:
            state, cls = "No build report yet", "warnb"
            detail = "Open the app on this phone to report its build."
        elif is_current(b):
            state, cls = "Up to date", "okb"
            code, _, name = b.partition("-")
            detail = "Running v" + (name or code) + " · build " + code
        elif b == "old":
            state, cls = "Old build — update needed", "warnb"
            detail = "Tap the gold update banner, then Install."
        else:
            state, cls = "Outdated", "warnb"
            detail = "Reported build " + b
        cards.append(
            '<div class="card"><div class="row"><b>' + html.escape(d["model"]) + '</b><span class="badge ' + cls + '">' + state + "</span></div>"
            + '<div class="muted">' + html.escape(d["kind"]) + ((" · fw " + html.escape(d["firmware"])) if d.get("firmware") else "") + " · last seen " + html.escape(d["last"]) + " · " + str(d["hits"]) + " hits</div>"
            + '<div class="detail">' + html.escape(detail) + "</div></div>"
        )
    cutoff = (datetime.datetime.now() - datetime.timedelta(minutes=60)).isoformat(timespec="seconds")
    phones = [d for d in rows if d["kind"] == "App" and d["last"] >= cutoff]
    if phones:
        updated = [d for d in phones if is_current(d["build"])]
        summary = f"{len(updated)} of {len(phones)} phones opened the app in the last hour and run v{latest or 'current'}"
    else:
        known = [d for d in rows if d["kind"] == "App"]
        updated = [d for d in known if is_current(d["build"])]
        summary = ("No phone has opened the app in the last hour. Last known: "
                   + f"{len(updated)} of {len(known)} app sessions run v{latest or 'current'}") if known \
            else "No phone has reported yet — open the app on each phone."
    return HTMLResponse("""<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">
<title>Connected phones</title><style>
body{margin:0;background:#0f1626;color:#eef2ff;font-family:'Segoe UI',system-ui,Arial,sans-serif;padding:22px}
.wrap{max-width:620px;margin:0 auto}h1{font-size:20px;margin:0 0 4px}
.sub{color:#9fb0c9;font-size:13px;margin-bottom:18px}
.card{background:#182338;border:1px solid #27374f;border-radius:14px;padding:14px 16px;margin:10px 0}
.row{display:flex;justify-content:space-between;align-items:center;gap:10px}
.muted{color:#9fb0c9;font-size:12px;margin-top:4px}
.detail{font-size:13px;margin-top:8px;color:#d7e0f2}
.badge{font-size:11px;font-weight:700;border-radius:999px;padding:3px 10px;white-space:nowrap}
.okb{background:rgba(46,204,113,.16);color:#7ef0b0;border:1px solid rgba(46,204,113,.4)}
.warnb{background:rgba(242,182,50,.15);color:#f2b632;border:1px solid rgba(242,182,50,.4)}
a{color:#8ab4ff}</style></head><body><div class="wrap">
<h1>Connected phones</h1><div class="sub">""" + html.escape(summary) + """</div>"""
        + "".join(cards) + """<div class="card"><div class="muted">Updates: the phone updates itself from this server. <a href="/install">Installer page</a></div></div>
</div></body></html>""")


_DOC_LINK_TTL = 7 * 24 * 3600


def _doc_link_secret():
    conn = get_db()
    try:
        row = conn.execute("SELECT value FROM settings WHERE key='doc_link_secret'").fetchone()
        if row and row[0]:
            return row[0]
        value = secrets.token_hex(32)
        conn.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('doc_link_secret',?)", (value,))
        conn.commit()
        return value
    finally:
        conn.close()


def _mint_doc_link(kind, ref):
    exp = int(time.time()) + _DOC_LINK_TTL
    payload = f"{kind}:{ref}:{exp}".encode()
    sig = hmac.new(_doc_link_secret().encode(), payload, hashlib.sha256).hexdigest()[:32]
    raw = base64.urlsafe_b64encode(f"{kind}:{ref}:{exp}:{sig}".encode()).decode().rstrip("=")
    return raw


def _verify_doc_link(token):
    try:
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)).decode()
        kind, ref, exp, sig = raw.rsplit(":", 3)
        payload = f"{kind}:{ref}:{exp}".encode()
        want = hmac.new(_doc_link_secret().encode(), payload, hashlib.sha256).hexdigest()[:32]
        if not hmac.compare_digest(sig, want) or int(exp) < int(time.time()):
            return None
        return kind, int(ref) if str(ref).isdigit() else str(ref)
    except Exception:
        return None


def _parse_iso_date(value):
    try:
        return datetime.date.fromisoformat(str(value).strip()[:10])
    except Exception:
        return None


def _date_where(column, date_from, date_to, fallback_column=""):
    """Inclusive date-range SQL fragment ('' when no range is given)."""
    d1, d2 = _parse_iso_date(date_from), _parse_iso_date(date_to)
    if d1 and d2 and d1 > d2:
        d1, d2 = d2, d1
    expression = f"COALESCE({column},substr({fallback_column},1,10))" if fallback_column else column
    parts, args = [], []
    if d1:
        parts.append(f"{expression} >= ?")
        args.append(d1.isoformat())
    if d2:
        parts.append(f"{expression} <= ?")
        args.append(d2.isoformat())
    return ("WHERE " + " AND ".join(parts), tuple(args)) if parts else ("", ())


def _attach_receipt(payment, conn=None):
    if not isinstance(payment, dict) or not payment.get("id"):
        return payment
    try:
        receipt = render_receipt(payment["id"], conn=conn)
        payment["receipt"] = {
            "receipt_no": receipt["receipt_no"],
            "token": receipt["token"],
            "url": receipt["url"],
            "image_url": f"/receipts/{receipt['token']}/image.png",
            "pdf_url": f"/receipts/{receipt['token']}/view.pdf",
        }
    except Exception as exc:
        payment["receipt_error"] = str(exc)
    return payment


_IDEMPOTENCY_CONFLICT_DETAIL = "Idempotency-Key was already used for a different payload"


def _payment_step(conn, savepoint, operation):
    """Roll back only a failed advance step, preserving legacy create semantics.

    The parent resource and its idempotent success response still commit with
    ``payment.error``; no partial payment, receipt, or payment-outbox row remains.
    """
    conn.execute(f"SAVEPOINT {savepoint}")
    try:
        result = operation()
    except Exception as exc:
        conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
        conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        return {"error": str(exc)}
    conn.execute(f"RELEASE SAVEPOINT {savepoint}")
    return result


def _advance_payment_key(conn, base_key, user_id):
    """Preserve legacy keys while isolating a second user's reused key."""
    if conn.execute(
        "SELECT 1 FROM payments WHERE idempotency_key=?", (base_key,)
    ).fetchone() is None:
        return base_key
    return f"{base_key}:user:{user_id}"


_LEGACY_IDEMPOTENCY_RESOURCES = {
    "POST /api/students": ("students", "admission_no", "Created student via API", "student"),
    "POST /api/enrollments": ("student_courses", "id", "Created enrollment via API", "enrollment"),
    "POST /api/billing": ("billing", "invoice_no", "Created invoice via API", "billing"),
}


def _legacy_owned_resource(conn, user, scope, idem):
    """Find a unique pre-ledger resource whose audit row proves API ownership."""
    table, detail_column, action, _ = _LEGACY_IDEMPOTENCY_RESOURCES[scope]
    rows = conn.execute(
        f"""SELECT resource.*, audit.user AS legacy_audit_user,
                  audit.timestamp AS legacy_audit_timestamp
             FROM {table} resource
             LEFT JOIN audit_log audit
               ON audit.action=? AND audit.details=CAST(resource.{detail_column} AS TEXT)
             WHERE resource.idempotency_key=?
             ORDER BY resource.id, audit.id""",
        (action, idem),
    ).fetchall()
    resources = {}
    owners = {}
    for row in rows:
        resource = dict(row)
        owner = resource.pop("legacy_audit_user")
        resource_id = resource["id"]
        resources[resource_id] = resource
        owners.setdefault(resource_id, set())
        if owner:
            owners[resource_id].add(owner)
    if not resources:
        return None
    if any(not owners[resource_id] for resource_id in resources):
        # A surviving resource key without audit proof may be an earlier API
        # success. Recreating it would duplicate data, so fail closed.
        raise IdempotencyConflict("Legacy idempotency key cannot be verified")
    owned = [resources[resource_id] for resource_id in resources
             if user["username"] in owners[resource_id]]
    if len(owned) > 1:
        # Historical duplicate keys are preserved by migration, but guessing
        # which one won a retry would be unsafe.
        raise IdempotencyConflict("Legacy idempotency key is ambiguous")
    # Proven keys belonging only to other users remain isolated.
    return owned[0] if owned else None


def _legacy_course(conn, payload):
    if payload.course_id:
        return conn.execute(
            "SELECT id,name,duration_days,fee FROM courses WHERE id=?",
            (payload.course_id,),
        ).fetchone()
    if payload.package_name.strip():
        return conn.execute(
            "SELECT id,name,duration_days,fee FROM courses "
            "WHERE LOWER(name)=LOWER(?) ORDER BY active DESC,id DESC LIMIT 1",
            (payload.package_name.strip(),),
        ).fetchone()
    return None


def _legacy_payment(conn, user, scope, idem, resource):
    if scope == "POST /api/students":
        base_key = f"student-advance:{idem}"
        condition = "p.student_id=?"
        parameters = [resource["id"]]
    elif scope == "POST /api/enrollments":
        base_key = f"{idem}:pay"
        condition = "p.notes='Advance payment at enrollment'"
        parameters = []
    else:
        base_key = f"api-billing:{idem}"
        condition = "p.invoice_no=?"
        parameters = [resource["invoice_no"]]
    keys = (base_key, f"{base_key}:user:{user['id']}")
    row = conn.execute(
        f"""SELECT p.*,s.name AS student_name,s.admission_no
              FROM payments p LEFT JOIN students s ON s.id=p.student_id
             WHERE p.idempotency_key IN (?,?) AND ({condition})
             ORDER BY p.id LIMIT 1""",
        (*keys, *parameters),
    ).fetchone()
    if row is None:
        return None
    fields = (
        "id", "student_id", "amount", "method", "date", "notes", "course_id",
        "invoice_no", "receipt_no", "balance_before", "balance_after",
        "credit_after", "status", "issued_by", "custom_bill_no",
    )
    payment = {field: row[field] for field in fields}
    if scope == "POST /api/students":
        enrollment = conn.execute(
            "SELECT id FROM student_courses WHERE student_id=? AND idempotency_key=?",
            (resource["id"], f"{idem}:enroll"),
        ).fetchone()
        payment["enrollment_id"] = enrollment["id"] if enrollment else None
    elif scope == "POST /api/enrollments":
        payment["enrollment_id"] = resource["id"]
    else:
        payment["enrollment_id"] = None
    payment["payment_id"] = row["id"]
    payment["student_name"] = row["student_name"]
    payment["admission_no"] = row["admission_no"]
    receipt = conn.execute(
        "SELECT * FROM receipts WHERE payment_id=?", (row["id"],),
    ).fetchone()
    if receipt:
        token = receipt["token"]
        payment["receipt"] = {
            "receipt_no": receipt["receipt_no"],
            "token": token,
            "url": receipt["remote_url"] or f"/receipts/{token}",
            "image_url": f"/receipts/{token}/image.png",
            "pdf_url": f"/receipts/{token}/view.pdf",
        }
    return payment


def _legacy_photo_matches(resource, data_url):
    stored_path = str(resource.get("photo_path") or "").strip()
    supplied = str(data_url or "").strip()
    if not stored_path or not supplied:
        return not stored_path and not supplied
    try:
        raw_data = supplied
        if raw_data.lower().startswith("data:image/"):
            raw_data = raw_data.split(",", 1)[1]
        supplied_bytes = base64.b64decode(raw_data, validate=True)
        if not os.path.isabs(stored_path):
            from database import DB_PATH as _db_path
            stored_path = os.path.join(os.path.dirname(_db_path), stored_path)
        with open(stored_path, "rb") as handle:
            stored_bytes = handle.read()
        return hmac.compare_digest(
            hashlib.sha256(supplied_bytes).digest(),
            hashlib.sha256(stored_bytes).digest(),
        )
    except Exception:
        return False


def _legacy_request_matches(conn, user, scope, idem, payload, resource):
    """Compare retried input with fields that survived the pre-ledger commit."""
    from money import D as _money_d, compute_total as _compute_total

    def text_matches(actual, expected):
        return str(actual or "").strip() == str(expected or "").strip()

    def money_matches(actual, expected):
        return _money_d(actual or 0) == _money_d(expected or 0)

    course = _legacy_course(conn, payload)
    if scope == "POST /api/students":
        enrollment = conn.execute(
            "SELECT course_id FROM student_courses WHERE student_id=? AND idempotency_key=?",
            (resource["id"], f"{idem}:enroll"),
        ).fetchone()
        original_course_id = enrollment["course_id"] if enrollment else None
        if payload.course_id:
            if payload.course_id != original_course_id:
                return False
        elif course:
            if course["id"] != original_course_id:
                return False
        elif original_course_id is not None:
            return False
        for field in (
            "name", "father_name", "mother_name", "address", "temporary_address",
            "citizenship", "dob", "blood_group", "medical_notes", "email",
            "license_category", "guardian",
        ):
            if not text_matches(resource[field], getattr(payload, field)):
                return False
        if not text_matches(resource["phone"], _normalize_phone(payload.phone, "Phone")):
            return False
        if not text_matches(
            resource["emergency_contact"],
            _normalize_phone(payload.emergency_contact, "Emergency contact"),
        ):
            return False
        if payload.admission_no.strip() and resource["admission_no"] != payload.admission_no.strip():
            return False
        if payload.admission_date.strip() and resource["admission_date"] != payload.admission_date.strip():
            return False
        package_name = payload.package_name.strip() or (course["name"] if course else "")
        if not text_matches(resource["package_name"], package_name):
            return False
        amount = _money_d(payload.admission_amount)
        if amount <= 0 and course:
            amount = _money_d(course["fee"])
        discount = _money_d(payload.discount_amount)
        final = _compute_total(amount, 0, discount)
        advance = min(max(_money_d(payload.advance_amount), _money_d(0)), final)
        payment = _legacy_payment(conn, user, scope, idem, resource)
        recorded_advance = payment["amount"] if payment else resource["advance_amount"]
        if not all((
            money_matches(resource["admission_amount"], amount),
            money_matches(resource["discount_amount"], discount),
            money_matches(resource["final_amount"], final),
            money_matches(resource["advance_amount"], recorded_advance),
            money_matches(recorded_advance, advance),
            text_matches(resource["custom_bill_no"], clean_custom_bill_no(payload.custom_bill_no)),
        )):
            return False
        return _legacy_photo_matches(resource, payload.photo_base64)

    if course is None:
        return False
    if scope == "POST /api/enrollments":
        if (resource["student_id"] != payload.student_id or
                resource["course_id"] != payload.course_id or
                resource["start_date"] != payload.start_date or
                resource["status"] != payload.status):
            return False
        end_date = payload.end_date.strip()
        if not end_date:
            try:
                end_date = (
                    datetime.date.fromisoformat(payload.start_date)
                    + datetime.timedelta(days=int(course["duration_days"] or 0))
                ).isoformat()
            except Exception:
                end_date = ""
        fee = payload.fee if payload.fee is not None else course["fee"] or 0
        discount = payload.discount or 0
        total = max(0.0, fee - discount)
        if not all((
            resource["end_date"] == end_date,
            money_matches(resource["fee"], fee),
            money_matches(resource["discount"], discount),
            money_matches(resource["total_fee"], total),
        )):
            return False
        # Payment posting mutates deposit/balance. Prefer the original payment
        # amount when it still exists; otherwise compare the stored deposit.
        payment = _legacy_payment(conn, user, scope, idem, resource)
        original_deposit = payment["amount"] if payment else resource["deposit"]
        return money_matches(original_deposit, payload.deposit or 0)

    amount = _money_d(payload.amount)
    if amount <= 0 and course:
        amount = _money_d(course["fee"])
    additional = _money_d(payload.additional)
    discount = _money_d(payload.discount)
    total = _compute_total(amount, additional, discount)
    package_name = payload.package_name.strip() or (course["name"] if course else "")
    payment = _legacy_payment(conn, user, scope, idem, resource)
    recorded_advance = payment["amount"] if payment else resource["advance_amount"]
    checks = (
        resource["student_id"] == payload.student_id,
        text_matches(resource["package_name"], package_name),
        text_matches(resource["method"], payload.method or "Cash"),
        text_matches(resource["notes"], payload.notes or ""),
        text_matches(resource["custom_bill_no"], clean_custom_bill_no(payload.custom_bill_no)),
        money_matches(resource["amount"], amount),
        money_matches(resource["discount"], discount),
        money_matches(resource["tax"], additional),
        money_matches(resource["total"], total),
        money_matches(resource["advance_amount"], recorded_advance),
        money_matches(recorded_advance, min(
            max(_money_d(payload.advance_amount), _money_d(payload.paid), _money_d(0)), total,
        )),
    )
    if payload.date:
        checks += (resource["date"] == payload.date,)
    elif str(resource.get("legacy_audit_timestamp") or "")[:10] != resource["date"]:
        return False
    return all(checks)


def _legacy_create_response(conn, user, scope, idem, resource):
    payment = _legacy_payment(conn, user, scope, idem, resource)
    if scope == "POST /api/students":
        enrollment = conn.execute(
            "SELECT id FROM student_courses WHERE student_id=? AND idempotency_key=?",
            (resource["id"], f"{idem}:enroll"),
        ).fetchone()
        admission = conn.execute(
            "SELECT token FROM admission_forms WHERE student_id=? ORDER BY id LIMIT 1",
            (resource["id"],),
        ).fetchone()
        token = admission["token"] if admission else None
        return {
            "id": resource["id"], "admission_no": resource["admission_no"],
            "name": resource["name"], "status": resource["status"],
            "custom_bill_no": resource["custom_bill_no"],
            "advance_amount": resource["advance_amount"],
            "final_amount": resource["final_amount"],
            "admission_token": token,
            "admission_url": f"/admissions/{token}" if token else None,
            "enrollment_id": enrollment["id"] if enrollment else None,
            "payment": payment, "idempotent_replay": False,
        }
    if scope == "POST /api/enrollments":
        total = float(resource["total_fee"] or 0)
        deposit = float(payment["amount"] if payment else resource["deposit"] or 0)
        return {
            "id": resource["id"], "total_fee": resource["total_fee"],
            "deposit": deposit, "balance": max(0.0, total - deposit),
            "payment": payment, "idempotent_replay": False,
        }
    from money import compute_due as _compute_due, compute_credit as _compute_credit
    total = float(resource["total"] or 0)
    paid = float(resource["paid"] or 0)
    return {
        "status": "ok", "billing_id": resource["id"],
        "invoice_no": resource["invoice_no"], "total": total, "paid": paid,
        "due": float(_compute_due(total, paid)),
        "credit": float(_compute_credit(total, paid)),
        "package_name": resource["package_name"], "payment": payment,
        "invoice": {
            "billing_id": resource["id"], "invoice_no": resource["invoice_no"],
            "png": resource["invoice_png"], "pdf": resource["invoice_pdf"],
            "folder": invoices.INVOICE_DIR, "total": total,
            "paid": float(resource["paid"] or 0), "due": float(resource["due"] or 0),
            "credit": max(0.0, float(resource["paid"] or 0) - total),
            "status": resource["status"], "issued_by": resource["issued_by"],
            "custom_bill_no": resource["custom_bill_no"],
        },
        "invoice_png_url": f"/api/billing/{resource['id']}/invoice.png",
        "invoice_pdf_url": f"/api/billing/{resource['id']}/invoice.pdf",
        "custom_bill_no": resource["custom_bill_no"],
        "idempotent_replay": False,
    }


def _replay_legacy_idempotency(conn, user, scope, idem, request_hash, payload):
    """Lazily backfill a proven pre-ledger retry inside BEGIN IMMEDIATE."""
    resource = _legacy_owned_resource(conn, user, scope, idem)
    if resource is None:
        return None
    if not _legacy_request_matches(conn, user, scope, idem, payload, resource):
        raise IdempotencyConflict("Legacy idempotency key was used for a different payload")
    response = _legacy_create_response(conn, user, scope, idem, resource)
    save_idempotency_response(
        conn, user["id"], scope, idem, request_hash,
        _LEGACY_IDEMPOTENCY_RESOURCES[scope][3], resource["id"], response,
    )
    conn.commit()
    response["idempotent_replay"] = True
    return response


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
    # Broad but safe health check; never throws (APK "never crash" hard line).
    pub = ""
    try:
        from receipts import receipt_base_url
        pub = receipt_base_url()
    except Exception:
        pub = ""
    try:
        import socket as _socket
        _socket.setdefaulttimeout(2)
        _socket.create_connection(("127.0.0.1", 8789), timeout=2).close()
        phone_up = True
    except Exception:
        phone_up = False
    return {
        "status": "ok",
        "service": "namaste-buddha",
        "ports": {"phone": 8789, "desktop": 8787},
        "public": pub,
        "tunnel": pub,
        "phone_up": phone_up,
        "live_cloud_sync": _public_live_cloud_sync_status(),
    }


@app.exception_handler(Exception)
async def _desktop_exception_guard(request, exc):
    # Return a real error status; keep internals server-side, never fake success.
    try:
        import traceback
        with open(os.path.join(os.path.dirname(DB_PATH), "server_errors.log"), "a", encoding="utf-8") as fh:
            fh.write(f"\n{request.url.path} {datetime.datetime.now().isoformat(timespec='seconds')}\n")
            fh.write(traceback.format_exc())
    except Exception:
        pass
    return JSONResponse(
        {"status": "error", "service": "namaste-buddha", "detail": "Internal server error"},
        status_code=500,
    )


@app.get("/tunnel_url.txt")
def public_tunnel_url():
    """Public HTTPS base URL for the current tunnel (no credentials)."""
    root = os.path.dirname(DB_PATH)
    for name in ("public_url.txt", "tunnel_url.txt"):
        path = os.path.join(root, name)
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as fh:
                url = fh.read().strip()
            if url.startswith("https://"):
                return Response(content=url + "\n", media_type="text/plain; charset=utf-8",
                                headers={"Cache-Control": "no-store"})
        except OSError:
            continue
    return Response(content="\n", media_type="text/plain; charset=utf-8",
                    headers={"Cache-Control": "no-store"})


@app.get("/seed.json")
def api_seed(request: Request):
    """Server-less seed snapshot for the APK/PWA on the same Wi-Fi/LAN.

    Never served through the public tunnel: the file contains student data, so
    remote access must use the owner's own OneDrive share link instead.
    """
    if request.headers.get("cf-connecting-ip") or request.headers.get("x-forwarded-for") \
            or "trycloudflare" in (request.headers.get("host") or ""):
        raise HTTPException(status_code=404, detail="Not found")
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "android", "assets", "seed.json")
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="seed not exported — run ops/make_apk_seed.py")
    return FileResponse(path, media_type="application/json",
                        headers={"Cache-Control": "no-store"})


def _lan_addresses():
    """All non-loopback IPv4 addresses of this PC, primary interface first."""
    import socket as _socket
    found = []
    try:
        probe = _socket.socket(_socket.AF_INET, _socket.SOCK_DGRAM)
        try:
            probe.connect(("8.8.8.8", 80))
            found.append(probe.getsockname()[0])
        finally:
            probe.close()
    except Exception:
        pass
    try:
        for info in _socket.getaddrinfo(_socket.gethostname(), None, _socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127.") and ip not in found:
                found.append(ip)
    except Exception:
        pass
    return found


@app.get("/api/net")
def api_net():
    """Connection hints so the phone app can rediscover the PC when its IP changes."""
    ips = _lan_addresses()
    lan = []
    for port in (8789, 8787):
        for ip in ips:
            lan.append("http://%s:%s" % (ip, port))
    from receipts import receipt_base_url
    return {"lan": lan, "public": receipt_base_url().rstrip("/")}


def _iso_now():
    return datetime.datetime.now().isoformat(timespec="seconds")


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _public_user(row):
    if not row:
        return None
    import json as _json
    perms = {}
    try:
        raw = row["permissions"] if "permissions" in row.keys() else ""
        perms = _json.loads(raw) if raw else {}
    except Exception:
        perms = {}
    return {
        "id": row["id"],
        "username": row["username"],
        "full_name": row["full_name"],
        "role": row["role"],
        "must_change_password": bool(row["must_change_password"]),
        "permissions": perms if isinstance(perms, dict) else {},
        "blur_dashboard": bool(row["blur_dashboard"]) if "blur_dashboard" in row.keys() else False,
    }


def _require_perm(user, keys, name="Permission denied"):
    """Raise 403 unless admin or user has any of the given permission keys."""
    if not _is_admin(user):
        try:
            perms = (user or {}).get("permissions") or {}
            if isinstance(perms, str):
                import json as _j
                perms = _j.loads(perms or "{}")
            has = any(perms.get(k) for k in keys)
        except Exception:
            has = False
        if not has:
            raise HTTPException(status_code=403, detail=name)
    return True


def _is_admin(user):
    role = str((user or {}).get("role") or "").strip().lower()
    return role in ("admin", "administrator", "super administrator")


def _has_perm(user, key):
    if _is_admin(user):
        return True
    perms = (user or {}).get("permissions") or {}
    return bool(perms.get(key))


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
    temporary_address: str = ""
    citizenship: str = ""
    dob: str = ""
    blood_group: str = ""
    medical_notes: str = ""
    license_category: str = ""
    package_name: str = ""
    admission_amount: float = 0
    discount_amount: float = 0
    final_amount: float = 0
    advance_amount: float = 0
    course_id: int | None = None
    guardian: str = ""
    emergency_contact: str = ""
    photo_base64: str = ""
    custom_bill_no: str = ""
    admission_date: str = Field(default_factory=lambda: datetime.date.today().isoformat())
    admission_time: str = ""
    instructor_id: int | None = None
    notes: str = Field(default="", max_length=2000)


class StudentUpdateRequest(BaseModel):
    admission_no: str | None = None
    name: str | None = None
    father_name: str | None = None
    mother_name: str | None = None
    phone: str | None = None
    email: str | None = None
    address: str | None = None
    temporary_address: str | None = None
    citizenship: str | None = None
    dob: str | None = None
    blood_group: str | None = None
    medical_notes: str | None = None
    photo_base64: str | None = None
    license_category: str | None = None
    package_name: str | None = None
    admission_amount: float | None = None
    discount_amount: float | None = None
    final_amount: float | None = None
    advance_amount: float | None = None
    course_id: int | None = None
    guardian: str | None = None
    emergency_contact: str | None = None
    custom_bill_no: str | None = None
    status: str | None = None
    admission_date: str | None = None
    admission_time: str | None = None
    instructor_id: int | None = None
    notes: str | None = Field(default=None, max_length=2000)


class PublicAdmissionUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    father_name: str | None = None
    mother_name: str | None = None
    phone: str | None = None
    email: str | None = None
    address: str | None = None
    temporary_address: str | None = None
    guardian: str | None = None
    emergency_contact: str | None = None
    dob: str | None = None
    blood_group: str | None = None
    citizenship: str | None = None
    license_category: str | None = None
    medical_notes: str | None = None


class EnrollmentCreateRequest(BaseModel):
    student_id: int
    course_id: int
    start_date: str = Field(default_factory=lambda: datetime.date.today().isoformat())
    end_date: str = ""
    fee: float | None = None
    discount: float = 0
    deposit: float = 0
    status: str = "Active"
    idempotency_key: str = ""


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
    custom_bill_no: str = ""


class PaymentReverseRequest(BaseModel):
    reason: str = "Reversal"


class BillingCreateRequest(BaseModel):
    student_id: int
    amount: float
    additional: float = 0
    discount: float = 0
    paid: float = 0
    advance_amount: float = 0
    course_id: int | None = None
    package_name: str = ""
    method: str = "Cash"
    notes: str = ""
    date: str | None = None
    custom_bill_no: str = ""


def _current_user(authorization: str = Header(None)):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing bearer token")
    token = authorization[7:].strip()
    conn = get_db()
    try:
        row = conn.execute(
            """SELECT u.id, u.username, u.full_name, u.role, u.active,
                      u.must_change_password, u.permissions, u.blur_dashboard,
                      s.expires_at, s.last_used_at
               FROM api_sessions s JOIN users u ON u.id=s.user_id
               WHERE s.token_hash=?""",
            (_hash_token(token),),
        ).fetchone()
        if not row or not row["active"]:
            raise HTTPException(status_code=401, detail="Invalid session")
        if row["expires_at"] < _iso_now():
            raise HTTPException(status_code=401, detail="Session expired")
        # Touch at most once a minute: every mobile poll is a GET, and a
        # write+commit per poll was adding ~100 ms of SQLite fsync to each.
        cutoff = (datetime.datetime.now() - datetime.timedelta(seconds=60)
                  ).isoformat(timespec="seconds")
        if not row["last_used_at"] or row["last_used_at"] < cutoff:
            conn.execute("UPDATE api_sessions SET last_used_at=? WHERE token_hash=?",
                         (_iso_now(), _hash_token(token)))
            conn.commit()
        return _public_user(row)
    finally:
        conn.close()


from server_relay import create_relay_router, get_relay_store, initialize_relay
from sync_worker import relay_runtime_status, start_relay_runtime, stop_relay_runtime

app.include_router(create_relay_router(_current_user, _is_admin))


@app.get("/api/relay/runtime")
def api_relay_runtime(user=Depends(_current_user)):
    if not _is_admin(user):
        raise HTTPException(status_code=403, detail="Admin permission required")
    return JSONResponse(relay_runtime_status(), headers={"Cache-Control": "no-store"})


@app.on_event("startup")
def _initialize_durable_relay():
    """Cover direct ``server:app`` Uvicorn launches as well as the desktop server."""
    try:
        from database import init_db
        init_db()
        initialize_relay(is_admin=_is_admin)
        start_relay_runtime(store=get_relay_store(_is_admin))
    except Exception:
        # Relay init must never abort the receipt/mobile API service. The
        # relay runtime retries independently, so keep serving local data.
        logging.getLogger("namaste.relay").exception(
            "Durable relay startup failed; continuing without relay")


@app.on_event("shutdown")
def _stop_durable_relay():
    stop_relay_runtime()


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


class StaffCreateRequest(BaseModel):
    username: str
    password: str
    full_name: str = ""
    role: str = "Staff"
    permissions: dict = {}
    blur_dashboard: bool = False


class StaffUpdateRequest(BaseModel):
    password: str | None = None
    full_name: str | None = None
    role: str | None = None
    permissions: dict | None = None
    blur_dashboard: bool | None = None
    active: int | None = None


def _staff_row(row):
    import json as _json
    try:
        perms = _json.loads(row["permissions"] or "{}")
    except Exception:
        perms = {}
    return {
        "id": row["id"], "username": row["username"], "full_name": row["full_name"],
        "role": row["role"], "active": int(row["active"] or 0),
        "permissions": perms if isinstance(perms, dict) else {},
        "blur_dashboard": bool(row["blur_dashboard"]),
        "last_login": row["last_login"], "created_at": row["created_at"],
    }


@app.get("/api/users")
def api_users_list(user=Depends(_current_user)):
    if not _is_admin(user):
        raise HTTPException(status_code=403, detail="Admin permission required")
    conn = get_db()
    try:
        rows = conn.execute(
            """SELECT id,username,full_name,role,active,permissions,blur_dashboard,last_login,created_at
               FROM users ORDER BY id"""
        ).fetchall()
        return {"users": [_staff_row(r) for r in rows]}
    finally:
        conn.close()


@app.post("/api/users", status_code=201)
def api_users_create(payload: StaffCreateRequest, user=Depends(_current_user)):
    if not _is_admin(user):
        raise HTTPException(status_code=403, detail="Admin permission required")
    import json as _json
    username = payload.username.strip()
    if len(username) < 3:
        raise HTTPException(status_code=400, detail="Username must be at least 3 characters")
    ok, message = validate_password(payload.password)
    if not ok:
        raise HTTPException(status_code=400, detail=message)
    role = "Admin" if payload.role.strip().lower() == "admin" else "Staff"
    conn = get_db()
    try:
        if conn.execute("SELECT 1 FROM users WHERE lower(username)=lower(?)", (username,)).fetchone():
            raise HTTPException(status_code=409, detail="That username already exists")
        cur = conn.execute(
            """INSERT INTO users(username,password,full_name,role,active,permissions,blur_dashboard,
               must_change_password,password_algo,created_at)
               VALUES(?,?,?,?,1,?,?,0,'bcrypt',?)""",
            (username, hash_password(payload.password), payload.full_name.strip() or username,
             role, _json.dumps(payload.permissions or {}), 1 if payload.blur_dashboard else 0, _iso_now()),
        )
        conn.commit()
        record_audit(user["username"], "Created staff user via API", username)
        row = conn.execute("SELECT * FROM users WHERE id=?", (cur.lastrowid,)).fetchone()
        return _staff_row(row)
    finally:
        conn.close()


@app.patch("/api/users/{user_id}")
def api_users_update(user_id: int, payload: StaffUpdateRequest, user=Depends(_current_user)):
    if not _is_admin(user):
        raise HTTPException(status_code=403, detail="Admin permission required")
    import json as _json
    if user_id == user["id"] and payload.active == 0:
        raise HTTPException(status_code=400, detail="You cannot deactivate your own account")
    conn = get_db()
    try:
        row = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="User not found")
        sets, args = [], []
        if payload.password:
            ok, message = validate_password(payload.password)
            if not ok:
                raise HTTPException(status_code=400, detail=message)
            sets += ["password=?", "password_algo='bcrypt'", "must_change_password=0", "failed_attempts=0", "locked_until=NULL"]
            args.append(hash_password(payload.password))
        if payload.full_name is not None:
            sets.append("full_name=?"); args.append(payload.full_name.strip())
        if payload.role is not None:
            if user_id == user["id"] and payload.role.strip().lower() != "admin":
                raise HTTPException(status_code=400, detail="You cannot remove your own admin role")
            sets.append("role=?"); args.append("Admin" if payload.role.strip().lower() == "admin" else "Staff")
        if payload.permissions is not None:
            sets.append("permissions=?"); args.append(_json.dumps(payload.permissions or {}))
        if payload.blur_dashboard is not None:
            sets.append("blur_dashboard=?"); args.append(1 if payload.blur_dashboard else 0)
        if payload.active is not None:
            sets.append("active=?"); args.append(1 if payload.active else 0)
        if not sets:
            raise HTTPException(status_code=400, detail="Nothing to update")
        conn.execute("UPDATE users SET " + ", ".join(sets) + " WHERE id=?", tuple(args) + (user_id,))
        conn.commit()
        record_audit(user["username"], "Updated staff user via API", str(user_id))
        return _staff_row(conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone())
    finally:
        conn.close()


@app.delete("/api/users/{user_id}")
def api_users_deactivate(user_id: int, user=Depends(_current_user)):
    if not _is_admin(user):
        raise HTTPException(status_code=403, detail="Admin permission required")
    if user_id == user["id"]:
        raise HTTPException(status_code=400, detail="You cannot deactivate your own account")
    conn = get_db()
    try:
        conn.execute("UPDATE users SET active=0 WHERE id=?", (user_id,))
        conn.execute("DELETE FROM api_sessions WHERE user_id=?", (user_id,))
        conn.commit()
        record_audit(user["username"], "Deactivated staff user via API", str(user_id))
        return {"status": "ok", "active": 0}
    finally:
        conn.close()


_TTS_VOICES = {"ne": "ne-NP-HemkalaNeural", "en": "en-US-AriaNeural"}
_tts_cache_dir = None


def _tts_cache_path(key: str) -> str:
    """Disk cache so a repeated reminder does not call the voice service again."""
    global _tts_cache_dir
    if _tts_cache_dir is None:
        base = os.environ.get("NAMASTE_BUDDHA_DATA_DIR") or os.path.dirname(os.path.abspath(__file__))
        _tts_cache_dir = os.path.join(base, "tts_cache")
        try:
            os.makedirs(_tts_cache_dir, exist_ok=True)
        except OSError:
            _tts_cache_dir = ""
    return os.path.join(_tts_cache_dir, key + ".mp3") if _tts_cache_dir else ""


@app.get("/api/tts.mp3")
async def api_tts(text: str = Query(..., min_length=1, max_length=400), lang: str = "en"):
    """Neural voice (Microsoft Edge: ne-NP-HemkalaNeural / en-US-AriaNeural).

    Used by the desktop app and the phone UI for reminders and announcements.
    Clients fall back to their offline voice when this returns an error.
    """
    voice = _TTS_VOICES["ne" if str(lang).lower().startswith("ne") else "en"]
    digest = hashlib.sha1((voice + "|" + text).encode("utf-8")).hexdigest()[:20]
    cache = _tts_cache_path(digest)
    if cache and os.path.isfile(cache) and os.path.getsize(cache) > 0:
        return FileResponse(cache, media_type="audio/mpeg",
                            headers={"Cache-Control": "private, max-age=86400",
                                     "X-Content-Type-Options": "nosniff"})
    try:
        import edge_tts
    except Exception:
        raise HTTPException(status_code=503, detail="Neural voice is not installed in this build")
    audio = bytearray()
    try:
        communicate = edge_tts.Communicate(text, voice)
        async for chunk in communicate.stream():
            if chunk.get("type") == "audio" and chunk.get("data"):
                audio.extend(chunk["data"])
    except Exception:
        raise HTTPException(status_code=502, detail="Neural voice service is unreachable")
    if not audio:
        raise HTTPException(status_code=502, detail="Neural voice returned no audio")
    data = bytes(audio)
    if cache:
        try:
            tmp = cache + ".tmp"
            with open(tmp, "wb") as fh:
                fh.write(data)
            os.replace(tmp, cache)
        except OSError:
            pass
    return Response(content=data, media_type="audio/mpeg",
                    headers={"Cache-Control": "private, max-age=86400",
                             "X-Content-Type-Options": "nosniff"})


@app.get("/api/reminders/due")
def api_reminders_due(days: int = 2, user=Depends(_current_user)):
    """Fee/debtor reminders for admin and staff.

    Returns students whose enrollment still has a balance and whose admission
    is at least ``days`` old (default 2), plus today's schedules.
    """
    from money import D as _D
    cutoff = (datetime.date.today() - datetime.timedelta(days=max(0, days))).isoformat()
    today = datetime.date.today().isoformat()
    conn = get_db()
    try:
        rows = conn.execute(
            """SELECT s.id, s.name, s.admission_no, s.phone, s.admission_date,
                      sc.total_fee, sc.deposit, sc.balance,
                      (SELECT MAX(p.date) FROM payments p
                        WHERE p.student_id=s.id AND p.status='Posted') AS last_payment
               FROM students s JOIN student_courses sc ON sc.student_id=s.id
               WHERE COALESCE(sc.balance,0) > 0 AND s.status='Active'
                 AND date(COALESCE(s.admission_date,'1970-01-01')) <= date(?)
               ORDER BY sc.balance DESC LIMIT 300""",
            (cutoff,),
        ).fetchall()
        students = []
        total = 0.0
        for r in rows:
            bal = float(_D(r["balance"]))
            total += bal
            students.append({
                "id": r["id"], "name": r["name"], "admission_no": r["admission_no"],
                "phone": r["phone"], "admission_date": r["admission_date"],
                "balance": bal, "total_fee": float(_D(r["total_fee"])),
                "paid": float(_D(r["deposit"])), "last_payment": r["last_payment"],
            })
        sched = conn.execute(
            """SELECT * FROM scheduling WHERE date <= ? AND COALESCE(status,'') NOT IN ('Completed','Cancelled')
               ORDER BY date, time LIMIT 100""",
            (today,),
        ).fetchall()
        return {
            "days": days, "count": len(students), "total_due": round(total, 2),
            "students": students, "schedules": [dict(x) for x in sched],
        }
    finally:
        conn.close()


@app.get("/api/reminders/config")
def api_reminders_config(user=Depends(_current_user)):
    """Admin-only reminder timing/permission configuration."""
    if not _is_admin(user):
        raise HTTPException(status_code=403, detail="Only the administrator can change reminder settings")
    from database import get_setting
    return {
        "enabled": (get_setting("reminder_enabled", "1") or "1") == "1",
        "days": int(get_setting("reminder_days", "3") or 3),
        "times": [x.strip() for x in str(get_setting("reminder_times", "08:00,18:00") or "").split(",") if x.strip()],
        "roles": get_setting("reminder_roles", "Admin,Staff"),
        "voice": (get_setting("reminder_voice", "1") or "1") == "1",
    }


@app.put("/api/reminders/config")
def api_reminders_config_update(payload: dict, user=Depends(_current_user)):
    if not _is_admin(user):
        raise HTTPException(status_code=403, detail="Only the administrator can change reminder settings")
    from database import get_setting, set_setting
    allowed = ("reminder_enabled", "reminder_days", "reminder_times", "reminder_roles", "reminder_voice")
    for key in allowed:
        if key in payload:
            value = payload[key]
            if isinstance(value, bool):
                value = "1" if value else "0"
            set_setting(key, str(value))
    set_setting("reminder_last_slot", "")
    return api_reminders_config(user)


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
        series = []
        base = datetime.date.today().replace(day=1)
        for offset in range(5, -1, -1):
            year = base.year
            month = base.month - offset
            while month <= 0:
                month += 12
                year -= 1
            start = datetime.date(year, month, 1)
            end = datetime.date(year + (1 if month == 12 else 0), 1 if month == 12 else month + 1, 1)
            series.append({
                "label": start.strftime("%b"),
                "revenue": one("SELECT COALESCE(SUM(amount),0) FROM payments WHERE status='Posted' AND date>=? AND date<?", (start.isoformat(), end.isoformat())),
                "expenses": one("SELECT COALESCE(SUM(amount),0) FROM expenses WHERE date>=? AND date<?", (start.isoformat(), end.isoformat())),
            })
        course_mix = [
            dict(r) for r in conn.execute(
                """SELECT c.name AS name, COUNT(sc.id) AS students, COALESCE(c.fee,0) AS fee
                   FROM courses c LEFT JOIN student_courses sc ON sc.course_id=c.id
                   GROUP BY c.id ORDER BY students DESC, c.name LIMIT 6"""
            )
        ]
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
            "students_total": one("SELECT COUNT(*) FROM students WHERE COALESCE(status,'Active')<>'Archived'"),
            "vehicles_total": one("SELECT COUNT(*) FROM vehicles"),
            "vehicles_available": one("SELECT COUNT(*) FROM vehicles WHERE LOWER(COALESCE(status,'available')) IN ('available','active','ready','free')"),
            "courses_total": one("SELECT COUNT(*) FROM courses WHERE COALESCE(active,1)=1 AND COALESCE(deleted,0)=0"),
            "instructors_total": one("SELECT COUNT(*) FROM instructors"),
            "invoices_today": one("SELECT COUNT(*) FROM billing WHERE date=?", (today,)),
            "invoices_month": one("SELECT COUNT(*) FROM billing WHERE date>=?", (month_start,)),
            "invoices_total": one("SELECT COUNT(*) FROM billing"),
            "invoices_due_total": one("SELECT COALESCE(SUM(due),0) FROM billing WHERE due>0"),
            "attendance_today_total": one("SELECT COUNT(*) FROM daily_attendance WHERE date=?", (today,)),
            "dues_count": one("SELECT COUNT(*) FROM student_courses WHERE balance>0"),
            "receipts_total": one("SELECT COUNT(*) FROM receipts"),
            "certificates_total": one("SELECT COUNT(*) FROM certificates"),
            "revenue_series": series,
            "course_mix": course_mix,
        }
    finally:
        conn.close()


@app.get("/api/rt/events")
def api_rt_events(user=Depends(_current_user)):
    """Single lightweight feed: every 60 s poll detects new money, students,
    admissions and schedules for the phone ring alerts and all-section sync."""
    conn = get_db()
    try:
        def row(sql, args=()):
            r = conn.execute(sql, args).fetchone()
            return dict(r) if r else None
        counts = conn.execute(
            """SELECT (SELECT COUNT(*) FROM students),
                      (SELECT COUNT(*) FROM payments WHERE status='Posted'),
                      (SELECT COUNT(*) FROM admission_forms),
                      (SELECT COUNT(*) FROM scheduling),
                      (SELECT COUNT(*) FROM receipts),
                      (SELECT COUNT(*) FROM billing),
                      (SELECT COALESCE(SUM(due),0) FROM billing WHERE due>0),
                      (SELECT COALESCE(SUM(balance),0) FROM student_courses WHERE status='Active'),
                      (SELECT COUNT(*) FROM expenses)"""
        ).fetchone()
        feed = {
            "server_time": _iso_now(),
            "counts": {
                "students": counts[0], "payments": counts[1], "admissions": counts[2],
                "schedules": counts[3], "receipts": counts[4], "invoices": counts[5],
                "invoice_due": counts[6], "fee_due": counts[7], "expenses": counts[8],
            },
            "last_payment": row(
                """SELECT p.id, p.amount, p.date, p.method, COALESCE(p.issued_by,'') AS issued_by, s.name AS student
                   FROM payments p LEFT JOIN students s ON s.id=p.student_id
                   WHERE p.status='Posted' ORDER BY p.id DESC LIMIT 1"""
            ),
            "last_student": row(
                "SELECT id, name, admission_no, admission_date, COALESCE(issued_by,'') AS issued_by FROM students ORDER BY id DESC LIMIT 1"
            ),
            "last_admission": row(
                """SELECT a.id, a.form_no, a.created_at, COALESCE(s.issued_by,'') AS issued_by, s.name AS student
                   FROM admission_forms a LEFT JOIN students s ON s.id=a.student_id
                   ORDER BY a.id DESC LIMIT 1"""
            ),
            "last_schedule": row(
                """SELECT sc.id, sc.date, sc.time, sc.type, s.name AS student, i.name AS instructor
                   FROM scheduling sc LEFT JOIN students s ON s.id=sc.student_id
                   LEFT JOIN instructors i ON i.id=sc.instructor_id
                   ORDER BY sc.id DESC LIMIT 1"""
            ),
            "last_receipt": row("SELECT id, receipt_no FROM receipts ORDER BY id DESC LIMIT 1"),
            "last_invoice": row("SELECT id, invoice_no, total, due FROM billing ORDER BY id DESC LIMIT 1"),
            "last_expense": row("SELECT id, category, amount, date, vendor FROM expenses ORDER BY id DESC LIMIT 1"),
        }
        count_permissions = {
            "students": _has_perm(user, "students") or _has_perm(user, "admissions"),
            "payments": _has_perm(user, "payments"),
            "admissions": _has_perm(user, "admissions"),
            "schedules": _has_perm(user, "schedule"),
            "receipts": _has_perm(user, "payments"),
            "invoices": _has_perm(user, "billing"),
            "invoice_due": _has_perm(user, "billing"),
            "fee_due": _has_perm(user, "debtors"),
            "expenses": _has_perm(user, "expenses"),
        }
        feed["counts"] = {key: value for key, value in feed["counts"].items()
                          if count_permissions[key]}
        field_permissions = {
            "last_payment": _has_perm(user, "payments"),
            "last_receipt": _has_perm(user, "payments"),
            "last_student": _has_perm(user, "students") or _has_perm(user, "admissions"),
            "last_admission": _has_perm(user, "admissions"),
            "last_schedule": _has_perm(user, "schedule"),
            "last_invoice": _has_perm(user, "billing"),
            "last_expense": _has_perm(user, "expenses"),
        }
        for field, allowed in field_permissions.items():
            if not allowed:
                feed.pop(field, None)
        return feed
    finally:
        conn.close()


@app.get("/logo.png")
def logo_image():
    from receipts import _logo_path
    path = _logo_path()
    if not path or not os.path.exists(path):
        raise HTTPException(status_code=404, detail="Logo not found")
    media_type = "image/png" if path.lower().endswith(".png") else "image/jpeg"
    return FileResponse(path, media_type=media_type, headers={"Cache-Control": "public, max-age=3600"})


@app.get("/pdfjs/{filename}")
def pdfjs_asset(filename: str):
    """Serve the bundled open-source PDF.js viewer assets from this server."""
    allowed = {
        "pdf.min.js": "application/javascript",
        "pdf.worker.min.js": "application/javascript",
        "LICENSE": "text/plain; charset=utf-8",
    }
    if filename not in allowed:
        raise HTTPException(status_code=404, detail="PDF viewer asset not found")
    bases = []
    try:
        from database import DB_PATH as _db_path
        bases.append(os.path.join(os.path.dirname(_db_path), "pdfjs"))
    except Exception:
        pass
    bases.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "pdfjs"))
    for base in bases:
        path = os.path.join(base, filename)
        if os.path.exists(path):
            return FileResponse(
                path,
                media_type=allowed[filename],
                headers={"Cache-Control": "public, max-age=86400", "X-Content-Type-Options": "nosniff"},
            )
    raise HTTPException(status_code=404, detail="PDF viewer asset not found")


@app.get("/admission-form.jpg")
def admission_form_image():
    for base in (os.getcwd(), os.path.dirname(os.path.abspath(__file__))):
        for name in ("admission form.jpeg", "admission form.jpg", "admission form.png"):
            path = os.path.join(base, name)
            if os.path.exists(path):
                media_type = "image/png" if path.lower().endswith(".png") else "image/jpeg"
                return FileResponse(path, media_type=media_type, headers={"Cache-Control": "public, max-age=3600"})
    raise HTTPException(status_code=404, detail="Admission form image not found")


def _course_group(*names) -> str:
    text = " ".join(str(n or "") for n in names).strip().lower()
    if "car" in text:
        return "Car"
    if "scoot" in text:
        return "Scooter"
    if "bike" in text or "motor" in text:
        return "Bike"
    return "Other"


def _invoice_status(stored, date_s, due, paid) -> str:
    stored = (stored or "").strip()
    if stored.lower() in ("cancelled", "draft"):
        return stored.capitalize()
    try:
        due_f = float(due or 0)
        paid_f = float(paid or 0)
    except (TypeError, ValueError):
        return stored or "Issued"
    if due_f <= 0 and paid_f > 0:
        return "Paid"
    if paid_f > 0 and due_f > 0:
        return "Partially Paid"
    if due_f > 0 and date_s:
        try:
            created = datetime.date.fromisoformat(str(date_s)[:10])
            if (datetime.date.today() - created).days > 30:
                return "Overdue"
        except ValueError:
            pass
    return stored or "Issued"


@app.get("/api/students")
def api_students(q: str = "", course: str = "", sort: str = "",
                 limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0),
                 user=Depends(_current_user)):
    _require_perm(user, ["students", "admissions", "payments", "billing", "debtors"], "Permission denied for students")
    order_by = ("ORDER BY s.admission_date DESC, s.name COLLATE NOCASE ASC, s.id ASC"
                if sort == "date" else
                "ORDER BY s.name COLLATE NOCASE ASC, s.id ASC")
    conn = get_db()
    try:
        args = []
        where = ""
        if q.strip():
            like = f"%{q.strip()}%"
            where = "WHERE s.name LIKE ? OR s.admission_no LIKE ? OR s.phone LIKE ?"
            args += [like, like, like]
        select = (
            "SELECT s.id,s.admission_no,s.name,s.father_name,s.phone,s.email,s.license_category,"
            "       s.package_name,s.admission_amount,s.discount_amount,s.final_amount,s.advance_amount,"
            "       s.status,s.admission_date,s.admission_time,s.version,s.custom_bill_no,"
            "       (SELECT c.name FROM student_courses sc JOIN courses c ON c.id=sc.course_id"
            "         WHERE sc.student_id=s.id ORDER BY sc.id DESC LIMIT 1) AS course_name,"
            "       (SELECT c.type FROM student_courses sc JOIN courses c ON c.id=sc.course_id"
            "         WHERE sc.student_id=s.id ORDER BY sc.id DESC LIMIT 1) AS course_type"
            " FROM students s "
        )
        uc = (course or "").strip()
        if uc and uc.lower() != "all":
            # Course grouping is derived in Python, so the filtered path still
            # needs the full scan — but only the All path runs on every poll.
            rows = conn.execute(select + where + " " + order_by,
                                tuple(args)).fetchall()
            result = [dict(r) for r in rows
                      if _course_group(r.get("course_name"), r.get("course_type")) == uc]
            total = len(result)
            result = result[offset:offset + limit]
        else:
            total = conn.execute("SELECT COUNT(*) FROM students s " + where,
                                 tuple(args)).fetchone()[0]
            rows = conn.execute(select + where + " " + order_by + " LIMIT ? OFFSET ?",
                                tuple(args + [limit, offset])).fetchall()
            result = [dict(r) for r in rows]
        for r in result:
            r["course_group"] = _course_group(r.get("course_name"), r.get("course_type"))
        return {"students": result, "count": len(result), "total": total}
    finally:
        conn.close()


@app.get("/api/debtors")
def api_debtors(q: str = "", course: str = "", user=Depends(_current_user)):
    if not _has_any_perm(user, "debtors", "payments", "students"):
        raise HTTPException(status_code=403, detail="Permission denied for debtors")
    conn = get_db()
    try:
        like = f"%{q.strip()}%"
        where = ["COALESCE(sc.status,'Active')='Active'"]
        args = []
        if q.strip():
            where.append("(s.name LIKE ? OR s.admission_no LIKE ? OR s.phone LIKE ?)")
            args += [like, like, like]
        rows = conn.execute(
            "SELECT s.id, s.name, s.admission_no, s.phone, s.package_name,"
            "       COALESCE(c.name,'-') AS course_name, COALESCE(c.type,'') AS course_type,"
            "       SUM(COALESCE(sc.total_fee,0)) AS total_fee,"
            "       SUM(COALESCE(sc.deposit,0)) AS deposit,"
            "       SUM(COALESCE(sc.balance,0)) AS balance"
            " FROM student_courses sc"
            " JOIN students s ON s.id=sc.student_id"
            " LEFT JOIN courses c ON c.id=sc.course_id"
            " WHERE " + " AND ".join(where) +
            " GROUP BY s.id HAVING SUM(COALESCE(sc.balance,0))>0",
            tuple(args),
        ).fetchall()
        paid_map = {int(r["student_id"]): float(r["total"] or 0) for r in conn.execute(
            "SELECT student_id, SUM(amount) AS total FROM payments "
            "WHERE COALESCE(status,'Posted')='Posted' GROUP BY student_id")}
        last_map = {int(r["student_id"]): (r["last"] or "") for r in conn.execute(
            "SELECT student_id, MAX(date) AS last FROM payments "
            "WHERE COALESCE(status,'Posted')='Posted' GROUP BY student_id")}
        debtors = []
        for r in rows:
            d = dict(r)
            balance = float(d.get("balance") or 0)
            paid = paid_map.get(int(d["id"]), 0.0)
            d["paid"] = paid
            d["last_payment"] = last_map.get(int(d["id"]), "")
            d["course_group"] = _course_group(d.get("course_name"), d.get("course_type"))
            d["payment_status"] = "Unpaid" if paid <= 0 else "Partial"
            d["balance"] = balance
            debtors.append(d)
        debtors.sort(key=lambda d: str(d.get("name") or "").casefold())
        by_course = {"Car": 0.0, "Bike": 0.0, "Scooter": 0.0, "Other": 0.0}
        for d in debtors:
            by_course[d["course_group"]] = by_course.get(d["course_group"], 0.0) + d["balance"]
        wanted = (course or "").strip()
        selected = debtors
        if wanted and wanted.lower() != "all":
            selected = [d for d in debtors if d["course_group"] == wanted]
        return {
            "debtors": selected,
            "count": len(selected),
            "summary": {
                "debtors": len(selected),
                "total": sum(d["balance"] for d in selected),
                "by_course": by_course,
                "all_debtors": len(debtors),
                "all_total": sum(d["balance"] for d in debtors),
            },
        }
    finally:
        conn.close()


def _qr_png(payload: str) -> bytes:
    import qrcode

    # border=4 is the ISO quiet zone; phone scanners reject smaller margins.
    qr = qrcode.QRCode(version=None, box_size=10, border=4, error_correction=qrcode.constants.ERROR_CORRECT_Q)
    qr.add_data(payload)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white").convert("RGB")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _ensure_admission_form(conn, student_id: int, data: dict | None = None):
    row = conn.execute(
        "SELECT id,form_no,token FROM admission_forms WHERE student_id=? ORDER BY id DESC LIMIT 1",
        (student_id,),
    ).fetchone()
    if row and row["token"]:
        return dict(row)
    token = secrets.token_urlsafe(24)
    form_no = "FORM-" + datetime.date.today().strftime("%Y%m%d") + "-" + secrets.token_hex(2).upper()
    now = _iso_now()
    cur = conn.execute(
        """INSERT INTO admission_forms(student_id,form_no,token,data_json,image_path,created_at,updated_at)
           VALUES(?,?,?,?,?,?,?)""",
        (student_id, form_no, token, json.dumps(data or {}, ensure_ascii=False), "", now, now),
    )
    return {"id": cur.lastrowid, "form_no": form_no, "token": token}


def _sync_latest_enrollment_summary(conn, student_id: int, enrollment_id: int):
    """Mirror the newest enrollment into the student and latest admission form.

    Callers hold the enrollment write transaction.  The explicit ID check keeps
    historical enrollment edits from replacing the student's current package.
    Payment-backed advance and deposit values are deliberately not rewritten.
    """
    from money import D as _money_d

    latest = conn.execute(
        """SELECT sc.id,sc.fee,sc.discount,sc.total_fee,c.name AS course_name
           FROM student_courses sc JOIN courses c ON c.id=sc.course_id
           WHERE sc.student_id=? ORDER BY sc.id DESC LIMIT 1""",
        (student_id,),
    ).fetchone()
    if not latest or int(latest["id"]) != int(enrollment_id):
        return False
    student = conn.execute(
        "SELECT advance_amount FROM students WHERE id=?", (student_id,),
    ).fetchone()
    if not student:
        return False
    package_name = str(latest["course_name"] or "").strip()
    admission_amount = _money_d(latest["fee"] or 0)
    discount_amount = _money_d(latest["discount"] or 0)
    final_amount = _money_d(latest["total_fee"] or 0)
    advance_amount = _money_d(student["advance_amount"] or 0)
    now = _iso_now()
    conn.execute(
        """UPDATE students SET package_name=?,admission_amount=?,discount_amount=?,
                  final_amount=?,updated_at=?,version=COALESCE(version,1)+1
           WHERE id=?""",
        (package_name, float(admission_amount), float(discount_amount),
         float(final_amount), now, student_id),
    )
    form = conn.execute(
        "SELECT id,data_json FROM admission_forms WHERE student_id=? ORDER BY id DESC LIMIT 1",
        (student_id,),
    ).fetchone()
    if form:
        try:
            form_data = json.loads(form["data_json"] or "{}")
        except (TypeError, ValueError):
            form_data = {}
        if not isinstance(form_data, dict):
            form_data = {}
        form_data.update({
            "package_name": package_name,
            "amount": float(admission_amount),
            "admission_amount": float(admission_amount),
            "discount_amount": float(discount_amount),
            "final_amount": float(final_amount),
            "advance_amount": float(advance_amount),
        })
        conn.execute(
            "UPDATE admission_forms SET data_json=?,updated_at=? WHERE id=?",
            (json.dumps(form_data, ensure_ascii=False), now, form["id"]),
        )
    return True


def _save_student_photo(data_url: str, admission_no: str) -> str:
    """Persist a camera/gallery photo sent by the mobile app.

    Accepts a data URL (``data:image/jpeg;base64,...``) or raw base64. Only
    real JPEG/PNG payloads are stored, so a phone cannot smuggle arbitrary
    files into the data directory.
    """
    raw_data = (data_url or "").strip()
    if not raw_data:
        return ""
    if raw_data.lower().startswith("data:image/"):
        try:
            _header, raw_data = raw_data.split(",", 1)
        except ValueError:
            raise HTTPException(status_code=400, detail="Malformed photo data")
    if len(raw_data) > 12_000_000:
        raise HTTPException(status_code=400, detail="Photo is too large")
    try:
        blob = base64.b64decode(raw_data, validate=True)
    except Exception:
        raise HTTPException(status_code=400, detail="Photo is not valid base64")
    if not (2_000 <= len(blob) <= 8_000_000):
        raise HTTPException(status_code=400, detail="Photo size must be between 2 KB and 8 MB")
    if blob.startswith(b"\xff\xd8\xff"):
        ext = "jpg"
    elif blob.startswith(b"\x89PNG\r\n\x1a\n"):
        ext = "png"
    else:
        raise HTTPException(status_code=400, detail="Photo must be a JPEG or PNG image")
    try:
        from database import DB_PATH as _db_path
        base_dir = os.path.dirname(_db_path)
    except Exception:
        base_dir = os.path.dirname(os.path.abspath(__file__))
    photos_dir = os.path.join(base_dir, "photos")
    os.makedirs(photos_dir, exist_ok=True)
    stem = "".join(ch for ch in (admission_no or "student") if ch.isalnum() or ch in "-_")[:40] or "student"
    target = os.path.join(photos_dir, f"{stem}_{secrets.token_hex(4)}.{ext}")
    with open(target, "wb") as handle:
        handle.write(blob)
    return target


def _normalize_phone(value, label="Phone"):
    """Nepal mobile numbers are 10 digits. Accept formatting, store digits only."""
    digits = re.sub(r"\D", "", str(value or ""))
    if not digits:
        return ""
    if len(digits) != 10:
        raise HTTPException(status_code=400, detail=f"{label} must be exactly 10 digits")
    return digits


def _validated_iso_date(value, label, *, allow_empty=False):
    text = str(value or "").strip()
    if not text and allow_empty:
        return ""
    if not text:
        text = datetime.date.today().isoformat()
    try:
        return datetime.date.fromisoformat(text).isoformat()
    except ValueError:
        raise HTTPException(status_code=400, detail=f"{label} must be a valid date")


def _validated_instructor_id(conn, value):
    if value in (None, "", 0, "0"):
        return None
    try:
        instructor_id = int(value)
    except (TypeError, ValueError, OverflowError):
        raise HTTPException(status_code=400, detail="Instructor must be a valid instructor")
    if instructor_id < 1 or not conn.execute(
        "SELECT 1 FROM instructors WHERE id=?", (instructor_id,),
    ).fetchone():
        raise HTTPException(status_code=400, detail="Instructor not found")
    return instructor_id


def _selectable_mero_course(conn, *, course_id=None, package_name=""):
    deleted_keys = tombstone_course_keys(conn)
    requested_key = mero_package_key(package_name) if str(package_name or "").strip() else ""
    rows = conn.execute(
        "SELECT id,name,type,duration_days,fee FROM courses "
        "WHERE COALESCE(active,0)=1 AND COALESCE(deleted,0)=0 ORDER BY id",
    ).fetchall()
    if course_id is not None:
        try:
            requested_id = int(course_id)
        except (TypeError, ValueError, OverflowError):
            raise HTTPException(status_code=400, detail="Choose a valid Mero Driving package")
        for row in rows:
            if not is_authoritative_mero_course(
                row["name"], row["type"], row["duration_days"],
            ) or mero_package_key(row["name"]) in deleted_keys:
                continue
            if int(row["id"]) == requested_id and (
                not requested_key or requested_key == mero_package_key(row["name"])
            ):
                return row
    else:
        for row in rows:
            if not is_authoritative_mero_course(
                row["name"], row["type"], row["duration_days"],
            ) or mero_package_key(row["name"]) in deleted_keys:
                continue
            if requested_key and requested_key == mero_package_key(row["name"]):
                return row
    raise HTTPException(
        status_code=400,
        detail="Choose an active Mero Driving package; deleted and custom packages cannot be used.",
    )


@app.post("/api/students", status_code=201)
def api_create_student(payload: StudentCreateRequest, user=Depends(_current_user),
                       idempotency_key: str | None = Header(None, alias="Idempotency-Key")):
    if not _has_perm(user, "admissions"):
        raise HTTPException(status_code=403, detail="Permission denied for admissions")
    from money import D as _money_d, compute_total as _compute_total

    scope = "POST /api/students"
    idem = (idempotency_key or "").strip()[:120]
    request_hash = canonical_request_hash(payload.model_dump(mode="json")) if idem else None
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if idem:
            existing = get_idempotency_record(conn, user["id"], scope, idem, request_hash)
            if existing:
                conn.rollback()
                return idempotency_response(existing)
            legacy = _replay_legacy_idempotency(
                conn, user, scope, idem, request_hash, payload,
            )
            if legacy is not None:
                return legacy

        name = payload.name.strip()
        if not name:
            raise HTTPException(status_code=400, detail="Name is required")
        phone = _normalize_phone(payload.phone, "Phone")
        emergency = _normalize_phone(payload.emergency_contact, "Emergency contact")
        admission_no = payload.admission_no.strip() or f"ADM-{datetime.date.today().strftime('%Y%m%d')}-{secrets.token_hex(2).upper()}"
        photo_path = _save_student_photo(payload.photo_base64, admission_no)
        custom_bill_no = clean_custom_bill_no(payload.custom_bill_no)
        now = _iso_now()
        admission_date = _validated_iso_date(payload.admission_date, "Admission date")
        instructor_id = _validated_instructor_id(conn, payload.instructor_id)
        course = None
        if payload.course_id is not None or payload.package_name.strip():
            course = _selectable_mero_course(
                conn, course_id=payload.course_id, package_name=payload.package_name,
            )
        admission_amount = _money_d(payload.admission_amount)
        if admission_amount <= 0 and course:
            admission_amount = _money_d(course["fee"])
        discount_amount = _money_d(payload.discount_amount)
        # Client-supplied final_amount is deliberately ignored; it is derived here.
        final_amount = _compute_total(admission_amount, 0, discount_amount)
        advance_amount = min(max(_money_d(payload.advance_amount), _money_d(0)), final_amount)
        package_name = payload.package_name.strip() or (course["name"] if course else "")
        cur = conn.execute(
            """INSERT INTO students(admission_no,name,father_name,mother_name,address,temporary_address,
               citizenship,dob,blood_group,medical_notes,phone,email,license_category,package_name,
               admission_amount,discount_amount,final_amount,advance_amount,
               admission_date,admission_time,guardian,emergency_contact,photo_path,status,created_at,updated_at,
               issued_by,custom_bill_no,idempotency_key,instructor_id,notes)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (admission_no, name, payload.father_name.strip(), payload.mother_name.strip(),
             payload.address.strip(), payload.temporary_address.strip(), payload.citizenship.strip(),
             payload.dob.strip(), payload.blood_group.strip(), payload.medical_notes.strip(),
             phone, payload.email.strip(),
             payload.license_category.strip(), package_name,
             float(admission_amount), float(discount_amount), float(final_amount), 0.0,
             admission_date, payload.admission_time.strip(), payload.guardian.strip(), emergency, photo_path,
             "Active", now, now, user.get("full_name") or user["username"], custom_bill_no, idem,
             instructor_id, payload.notes.strip()),
        )
        student_id = cur.lastrowid
        enrollment_id = None
        if course:
            start_dt = datetime.date.fromisoformat(admission_date)
            end_dt = start_dt + datetime.timedelta(days=max(1, int(course["duration_days"] or 30)))
            enr = conn.execute(
                """INSERT INTO student_courses(student_id,course_id,start_date,end_date,status,
                   fee,discount,total_fee,deposit,balance,idempotency_key)
                   VALUES(?,?,?,?,?,?,?,?,0,?,?)""",
                (student_id, course["id"], start_dt.isoformat(), end_dt.isoformat(), "Active",
                 float(admission_amount), float(discount_amount), float(final_amount),
                 float(final_amount), (idem + ":enroll") if idem else ""),
            )
            enrollment_id = enr.lastrowid
        admission = _ensure_admission_form(conn, student_id, {
            "name": name, "admission_no": admission_no,
            "father_name": payload.father_name.strip(), "mother_name": payload.mother_name.strip(),
            "phone": phone, "email": payload.email.strip(),
            "license_category": payload.license_category.strip(), "package_name": package_name,
            "amount": float(admission_amount), "discount_amount": float(discount_amount),
            "final_amount": float(final_amount), "advance_amount": 0.0,
            "admission_date": admission_date,
            "admission_time": payload.admission_time.strip(),
            "custom_bill_no": custom_bill_no,
        })
        payment = None
        if advance_amount > 0:
            payment_key = _advance_payment_key(
                conn, f"student-advance:{idem or student_id}", user["id"],
            )

            def post_advance():
                posted = record_payment_on_connection(
                    conn, student_id, float(advance_amount), method="Cash",
                    notes="Advance payment at admission", enrollment_id=enrollment_id,
                    idempotency_key=payment_key, user=user["username"],
                    custom_bill_no=custom_bill_no,
                )
                return _attach_receipt(posted, conn=conn)

            payment = _payment_step(conn, "student_advance", post_advance)
            if "error" not in payment:
                conn.execute(
                    "UPDATE students SET advance_amount=? WHERE id=?",
                    (float(advance_amount), student_id),
                )
                form_row = conn.execute(
                    "SELECT data_json FROM admission_forms WHERE id=?", (admission["id"],),
                ).fetchone()
                form_data = json.loads(form_row["data_json"] or "{}")
                form_data["advance_amount"] = float(advance_amount)
                conn.execute(
                    "UPDATE admission_forms SET data_json=?,updated_at=? WHERE id=?",
                    (json.dumps(form_data, ensure_ascii=False), now, admission["id"]),
                )
        record_audit_on_connection(conn, user["username"], "Created student via API", admission_no)
        row = conn.execute(
            "SELECT id,admission_no,name,status,custom_bill_no,advance_amount,final_amount "
            "FROM students WHERE id=?", (student_id,)
        ).fetchone()
        result = dict(row)
        result["admission_token"] = admission["token"]
        result["admission_url"] = f"/admissions/{admission['token']}"
        result["enrollment_id"] = enrollment_id
        result["payment"] = payment
        result["idempotent_replay"] = False
        if idem:
            save_idempotency_response(
                conn, user["id"], scope, idem, request_hash,
                "student", student_id, result,
            )
        conn.commit()
        return result
    except IdempotencyConflict:
        conn.rollback()
        raise HTTPException(status_code=409, detail=_IDEMPOTENCY_CONFLICT_DETAIL)
    except HTTPException:
        conn.rollback()
        raise
    except sqlite3.IntegrityError as exc:
        conn.rollback()
        if "students.admission_no" in str(exc):
            raise HTTPException(status_code=409, detail="Admission number already exists")
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        conn.close()


@app.get("/api/students/{student_id}")
def api_student(student_id: int, user=Depends(_current_user)):
    _require_perm(user, ["students", "debtors", "payments", "admissions"], "Permission denied for students")
    if not _has_any_perm(user, "students", "debtors", "payments", "admissions"):
        raise HTTPException(status_code=403, detail="Permission denied for students")
    conn = get_db()
    try:
        row = conn.execute(
            """SELECT s.id,s.admission_no,s.name,s.father_name,s.mother_name,s.phone,s.email,
                      s.address,s.temporary_address,s.citizenship,s.dob,s.blood_group,s.medical_notes,
                      s.photo_path,s.license_category,s.package_name,s.admission_amount,
                      s.discount_amount,s.final_amount,s.advance_amount,s.status,s.admission_date,
                      s.guardian,s.emergency_contact,s.version,s.custom_bill_no,s.instructor_id,
                      i.name AS instructor_name,s.notes,COALESCE(s.issued_by,'') AS issued_by,
                      (SELECT sc.course_id FROM student_courses sc WHERE sc.student_id=s.id
                       AND sc.status='Active' ORDER BY sc.id LIMIT 1) AS course_id
               FROM students s LEFT JOIN instructors i ON i.id=s.instructor_id
               WHERE s.id=?""",
            (student_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Student not found")
        return dict(row)
    finally:
        conn.close()


@app.patch("/api/students/{student_id}")
def api_update_student(student_id: int, payload: StudentUpdateRequest, user=Depends(_current_user)):
    _require_perm(user, ["students", "admissions"], "Permission denied for student edits")
    updates = payload.model_dump(exclude_unset=True)
    photo_data = updates.pop("photo_base64", None)
    advance_supplied = "advance_amount" in updates
    recalculate_final = "final_amount" in updates
    updates.pop("final_amount", None)
    course_supplied = "course_id" in updates and updates["course_id"] is not None
    course_id = updates.pop("course_id", None)
    if not updates and not photo_data and not course_supplied and not recalculate_final and not advance_supplied:
        raise HTTPException(status_code=400, detail="No fields to update")
    if "name" in updates and not str(updates["name"] or "").strip():
        raise HTTPException(status_code=400, detail="Name cannot be empty")
    allowed = {"admission_no", "name", "father_name", "mother_name", "phone", "email", "address",
               "temporary_address", "citizenship", "dob", "blood_group", "medical_notes",
               "license_category", "package_name", "admission_amount", "discount_amount",
               "guardian", "emergency_contact", "custom_bill_no", "status",
               "admission_date", "admission_time", "instructor_id", "notes"}
    fields = [key for key in updates if key in allowed]
    if photo_data:
        updates["photo_path"] = _save_student_photo(photo_data, f"student-{student_id}")
        fields.append("photo_path")
    if not fields and not course_supplied and not recalculate_final and not advance_supplied:
        raise HTTPException(status_code=400, detail="No editable fields supplied")
    for key in list(updates):
        if key in allowed and key != "instructor_id" and updates[key] is None:
            updates[key] = ""
    if "phone" in updates:
        updates["phone"] = _normalize_phone(updates["phone"], "Phone")
    if "emergency_contact" in updates:
        updates["emergency_contact"] = _normalize_phone(updates["emergency_contact"], "Emergency contact")
    if "custom_bill_no" in updates:
        updates["custom_bill_no"] = clean_custom_bill_no(updates["custom_bill_no"])
    if "admission_date" in updates:
        updates["admission_date"] = _validated_iso_date(updates["admission_date"], "Admission date")
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM students WHERE id=?", (student_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Student not found")
        if advance_supplied:
            from money import D as _money_d
            requested_advance = updates.pop("advance_amount")
            if (requested_advance is None
                    or _money_d(requested_advance) != _money_d(row["advance_amount"] or 0)):
                raise HTTPException(
                    status_code=409,
                    detail="Student advance_amount is immutable; record new money with POST /api/payments.",
                )
            if not fields and not photo_data and not course_supplied and not recalculate_final:
                conn.rollback()
                return {"status": "ok", "id": student_id}
        active = conn.execute(
            "SELECT * FROM student_courses WHERE student_id=? AND status='Active' ORDER BY id LIMIT 1",
            (student_id,),
        ).fetchone()
        latest = conn.execute(
            "SELECT * FROM student_courses WHERE student_id=? ORDER BY id DESC LIMIT 1",
            (student_id,),
        ).fetchone()
        summary_target = latest or active
        selected_course = None
        if course_supplied:
            try:
                unchanged_course = bool(
                    summary_target and int(course_id) == int(summary_target["course_id"])
                )
            except (TypeError, ValueError, OverflowError):
                unchanged_course = False
            if unchanged_course:
                selected_course = conn.execute(
                    "SELECT id,name,type,duration_days,fee FROM courses WHERE id=?",
                    (summary_target["course_id"],),
                ).fetchone()
                if not selected_course:
                    raise HTTPException(status_code=400, detail="Enrollment course not found")
            else:
                selected_course = _selectable_mero_course(conn, course_id=course_id)
        elif "package_name" in updates:
            package_name = str(updates["package_name"] or "").strip()
            if mero_package_key(package_name) != mero_package_key(row["package_name"] or ""):
                selected_course = _selectable_mero_course(conn, package_name=package_name)
            else:
                updates["package_name"] = row["package_name"] or package_name
        if selected_course:
            updates["package_name"] = selected_course["name"]
            if "package_name" not in fields:
                fields.append("package_name")
        course_changed = bool(
            summary_target and selected_course
            and int(selected_course["id"]) != int(summary_target["course_id"])
        )
        if course_changed and "admission_amount" not in updates:
            previous_course = conn.execute(
                "SELECT fee FROM courses WHERE id=?", (summary_target["course_id"],),
            ).fetchone()
            if previous_course and float(summary_target["fee"] or 0) == float(previous_course["fee"] or 0):
                updates["admission_amount"] = float(selected_course["fee"] or 0)
                fields.append("admission_amount")
        if "instructor_id" in updates:
            updates["instructor_id"] = _validated_instructor_id(conn, updates["instructor_id"])
        from money import D as _money_d, compute_total as _compute_total
        recalculate_final = recalculate_final or "admission_amount" in updates or "discount_amount" in updates
        if recalculate_final:
            amount = max(_money_d(0), _money_d(updates.get("admission_amount", row["admission_amount"] or 0)))
            discount = max(_money_d(0), _money_d(updates.get("discount_amount", row["discount_amount"] or 0)))
            final_amount = _compute_total(amount, 0, discount)
            updates["admission_amount"] = float(amount)
            updates["discount_amount"] = float(discount)
            updates["final_amount"] = float(final_amount)
            for field in ("admission_amount", "discount_amount", "final_amount"):
                if field not in fields:
                    fields.append(field)
        assignments = ", ".join(f"{field}=?" for field in fields)
        numeric = {"admission_amount", "discount_amount", "final_amount", "instructor_id"}
        values = [updates[field] if field in numeric else str(updates[field]).strip() for field in fields]
        conn.execute(f"UPDATE students SET {assignments}, updated_at=?, version=COALESCE(version,1)+1 WHERE id=?",
                     (*values, _iso_now(), student_id))
        enrollment_target = None
        if summary_target and (selected_course or recalculate_final):
            enrollment_target = summary_target
        elif active and "admission_date" in updates:
            enrollment_target = active
        if enrollment_target:
            enrollment_course_id = selected_course["id"] if selected_course else enrollment_target["course_id"]
            fee = updates.get("admission_amount", enrollment_target["fee"] or 0)
            discount = updates.get("discount_amount", enrollment_target["discount"] or 0)
            total = updates.get("final_amount", enrollment_target["total_fee"] or 0)
            balance = max(0.0, float(total) - float(enrollment_target["deposit"] or 0))
            if course_changed or "admission_date" in updates:
                start_date = updates.get("admission_date", row["admission_date"] or enrollment_target["start_date"])
                duration_course = selected_course or conn.execute(
                    "SELECT duration_days FROM courses WHERE id=?", (enrollment_target["course_id"],),
                ).fetchone()
                duration = max(1, int((duration_course or {"duration_days": 1})["duration_days"] or 1))
                end_date = (datetime.date.fromisoformat(start_date) + datetime.timedelta(days=duration)).isoformat()
                conn.execute(
                    """UPDATE student_courses SET course_id=?,start_date=?,end_date=?,fee=?,discount=?,
                          total_fee=?,balance=? WHERE id=?""",
                    (enrollment_course_id, start_date, end_date, fee, discount, total, balance,
                     enrollment_target["id"]),
                )
            else:
                conn.execute(
                    "UPDATE student_courses SET course_id=?,fee=?,discount=?,total_fee=?,balance=? WHERE id=?",
                    (enrollment_course_id, fee, discount, total, balance, enrollment_target["id"]),
                )
        form = conn.execute(
            "SELECT id,data_json FROM admission_forms WHERE student_id=? ORDER BY id DESC LIMIT 1",
            (student_id,),
        ).fetchone()
        if form:
            form_data = json.loads(form["data_json"] or "{}")
            for field in ("package_name", "custom_bill_no", "admission_date"):
                if field in updates:
                    form_data[field] = updates[field]
            for field in ("admission_amount", "discount_amount", "final_amount"):
                if field in updates:
                    form_data[field] = updates[field]
            if "admission_amount" in updates:
                form_data["amount"] = updates["admission_amount"]
            form_data.pop("notes", None)
            form_data.pop("description", None)
            conn.execute(
                "UPDATE admission_forms SET data_json=?,updated_at=? WHERE id=?",
                (json.dumps(form_data, ensure_ascii=False), _iso_now(), form["id"]),
            )
        record_audit_on_connection(conn, user["username"], "Updated student via API", str(student_id))
        conn.commit()
        return {"status": "ok", "id": student_id}
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        if "UNIQUE" in str(exc).upper():
            raise HTTPException(status_code=409, detail="Admission number already exists")
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        conn.close()


@app.get("/api/students/{student_id}/photo")
def api_student_photo(student_id: int, user=Depends(_current_user)):
    conn = get_db()
    try:
        row = conn.execute("SELECT photo_path FROM students WHERE id=?", (student_id,)).fetchone()
    finally:
        conn.close()
    if not row or not row["photo_path"]:
        raise HTTPException(status_code=404, detail="No photo on file")
    path = str(row["photo_path"])
    if not os.path.isabs(path):
        try:
            from database import DB_PATH as _db_path
            path = os.path.join(os.path.dirname(_db_path), path)
        except Exception:
            path = os.path.abspath(path)
    if not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="Photo file missing")
    ext = os.path.splitext(path)[1].lower()
    media = "image/png" if ext == ".png" else "image/jpeg"
    return FileResponse(path, media_type=media, headers={"Cache-Control": "private, max-age=300"})


@app.get("/api/students/{student_id}/admission")
def api_student_admission(student_id: int, user=Depends(_current_user)):
    if not _has_any_perm(user, "students", "admissions"):
        raise HTTPException(status_code=403, detail="Permission denied for admission forms")
    conn = get_db()
    try:
        student = conn.execute("SELECT id,name,admission_no FROM students WHERE id=?", (student_id,)).fetchone()
        if not student:
            raise HTTPException(status_code=404, detail="Student not found")
        form = _ensure_admission_form(conn, student_id, {"name": student["name"], "admission_no": student["admission_no"]})
        conn.commit()
        return {
            "student_id": student_id,
            "form_no": form["form_no"],
            "token": form["token"],
            "page_url": f"/admissions/{form['token']}",
            "qr_url": f"/admissions/{form['token']}/qr.png",
        }
    finally:
        conn.close()


@app.get("/api/students/{student_id}/financials")
def api_student_financials(student_id: int, user=Depends(_current_user)):
    if not _has_any_perm(user, "students", "debtors", "payments", "billing", "statement"):
        raise HTTPException(status_code=403, detail="Permission denied for student financials")
    conn = get_db()
    try:
        student = conn.execute("SELECT id,name,admission_no FROM students WHERE id=?", (student_id,)).fetchone()
        if not student:
            raise HTTPException(status_code=404, detail="Student not found")
        enrollments = conn.execute(
            """SELECT id, course_id, status, fee, discount, total_fee, deposit, balance
               FROM student_courses WHERE student_id=? ORDER BY id""",
            (student_id,),
        ).fetchall()
        payments = conn.execute(
            """SELECT id, date, amount, method, balance_before, balance_after, invoice_no,
                      receipt_no, COALESCE(credit_after,0) AS credit_after, status
               FROM payments WHERE student_id=? ORDER BY id DESC""",
            (student_id,),
        ).fetchall()
        invoices = conn.execute(
            """SELECT id, invoice_no, date, total, paid, due,
                      MAX(0, COALESCE(paid,0)-COALESCE(total,0)) AS credit, method, status
               FROM billing WHERE student_id=? ORDER BY id DESC""",
            (student_id,),
        ).fetchall()
        total_fee = sum(float(r["total_fee"] or 0) for r in enrollments)
        total_paid = sum(float(r["deposit"] or 0) for r in enrollments)
        total_due = sum(float(r["balance"] or 0) for r in enrollments)
        credit = max(0.0, total_paid - total_fee)
        return {
            "student": dict(student),
            "total_fee": total_fee,
            "total_paid": total_paid,
            "total_due": total_due,
            "credit": credit,
            "enrollments": [dict(r) for r in enrollments],
            "payments": [dict(r) for r in payments],
            "invoices": [dict(r) for r in invoices],
        }
    finally:
        conn.close()


@app.delete("/api/students/{student_id}")
def api_delete_student(student_id: int, archive: bool = Query(False), user=Depends(_current_user)):
    _require_perm(user, ["students"], "Permission denied for students")
    if archive:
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
            return {"status": "ok", "id": student_id, "archived": True}
        finally:
            conn.close()
    try:
        result = delete_student_cascade(student_id, user=user["username"])
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    record_audit(user["username"], "Deleted student via API (cascade)", str(student_id))
    return {"status": "ok", **result}


RECORD_TABLES = {
    "instructors": ["id", "name", "license_no", "phone", "salary", "email", "status"],
    "vehicles": ["id", "reg_no", "type", "model", "insurance_date", "fitness_date", "status", "notes", "issued_by"],
    "billing": ["id", "invoice_no", "student_id", "total", "paid", "due", "method", "date", "status", "notes", "issued_by", "custom_bill_no"],
    "expenses": ["id", "category", "amount", "date", "description", "vendor", "method", "status", "issued_by"],
    "incomes": ["id", "category", "amount", "date", "description", "source", "method", "status", "issued_by"],
    "attendance": ["id", "student_id", "course_id", "date", "status", "check_in", "check_out", "notes", "issued_by"],
    "scheduling": ["id", "student_id", "instructor_id", "vehicle_id", "date", "time", "type", "status", "notes", "issued_by"],
    "license_tests": ["id", "student_id", "test_type", "date", "result", "score", "notes", "issued_by"],
    "certificates": ["id", "student_id", "type", "issue_date", "cert_no"],
    "inventory": ["id", "item", "category", "quantity", "unit_price", "supplier", "min_stock", "issued_by"],
    "employees": ["id", "name", "role", "phone", "salary", "join_date", "status"],
    "notifications": ["id", "message", "type", "date", "read"],
    "users": ["id", "username", "full_name", "role", "phone", "email", "active", "last_login", "created_at"],
    "audit_log": ["id", "user", "action", "timestamp", "details"],
    "services": ["id", "name", "type", "duration_days", "price_per_day", "total_price", "description", "active", "created_at", "issued_by"],
    "inquiries": ["id", "name", "phone", "email", "address", "interested_course", "source", "status", "follow_up_date", "notes", "created_at", "updated_at", "issued_by"],
    "assets": ["id", "asset_no", "name", "category", "purchase_date", "cost", "status", "notes", "created_at", "issued_by"],
    "staff_attendance": ["id", "user_id", "staff_name", "date", "status", "check_in", "check_out", "notes", "created_by", "created_at", "issued_by"],
}

RECORD_DATE_COLUMNS = {
    "billing": "date",
    "expenses": "date",
    "incomes": "date",
    "attendance": "date",
    "scheduling": "date",
    "license_tests": "date",
    "certificates": "issue_date",
    "notifications": "date",
    "inquiries": "follow_up_date",
    "assets": "purchase_date",
    "staff_attendance": "date",
}

RECORD_DATE_FALLBACK_COLUMNS = {"inquiries": "created_at", "assets": "created_at"}

RECORD_REQUIRED = {
    "services": ["name"],
    "inquiries": ["name"],
    "assets": ["name"],
}

RECORD_PERMS = {
    "billing": "billing",
    "expenses": "expenses",
    "incomes": "incomes",
    "attendance": "attendance",
    "staff_attendance": "staff",
    "scheduling": "schedule",
    "license_tests": "tests",
    "certificates": "certificates",
    "vehicles": "vehicles",
    "employees": "employees",
    "instructors": "instructors",
    "inventory": "inventory",
    "assets": "assets",
    "inquiries": "inquiries",
    "notifications": "notifications",
    "services": "services",
    "users": "users",
}


def _has_any_perm(user, *keys):
    return any(_has_perm(user, k) for k in keys)


def _record_guard(table, user, write=False):
    """Admin bypasses; staff must hold the module permission. Deleting users is admin-only."""
    if table == "audit_log":
        if not _is_admin(user):
            raise HTTPException(status_code=403, detail="Only the administrator can view the audit log")
        return
    if write and table in ("billing", "payments") and not _is_admin(user):
        raise HTTPException(status_code=403, detail="Only the administrator can modify financial records")
    need = RECORD_PERMS.get(table)
    if not need:
        return
    if table == "users":
        if not _is_admin(user):
            raise HTTPException(status_code=403, detail="Only the administrator can manage users")
        return
    if not _has_perm(user, need):
        raise HTTPException(status_code=403, detail=f"Permission denied for {table}")


@app.post("/api/records/{table}", status_code=201)
def api_create_record(table: str, payload: dict, user=Depends(_current_user)):
    if table not in RECORD_TABLES or table == "audit_log":
        raise HTTPException(status_code=400, detail="Unsupported table")
    _record_guard(table, user, write=True)
    table_name = "daily_attendance" if table == "attendance" else table
    allowed = [c for c in RECORD_TABLES[table] if c != "id"]
    values = {k: v for k, v in (payload or {}).items() if k in allowed}
    values = {k: (None if (isinstance(v, str) and not v.strip()) else v) for k, v in values.items()}
    if "issued_by" in allowed:
        # Attribution is always taken from the signed-in user, never the client.
        values["issued_by"] = user.get("full_name") or user["username"]
    for required in RECORD_REQUIRED.get(table, []):
        if values.get(required) in (None, ""):
            raise HTTPException(status_code=400, detail=f"{required} is required")
    if table == "services" and values.get("total_price") in (None, 0):
        try:
            days = float(values.get("duration_days") or 0)
            rate = float(values.get("price_per_day") or 0)
            if days > 0 and rate > 0:
                values["total_price"] = round(days * rate, 2)
        except (TypeError, ValueError):
            pass
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for col in ("created_at", "updated_at"):
        if col in allowed:
            values.setdefault(col, now)
    if table == "staff_attendance":
        values.setdefault("created_by", user.get("full_name") or user["username"])
        values.setdefault("staff_name", user.get("full_name") or user["username"])
        values.setdefault("date", datetime.date.today().isoformat())
    if not values:
        raise HTTPException(status_code=400, detail="No fields supplied")
    columns = ", ".join(values.keys())
    placeholders = ", ".join("?" for _ in values)
    conn = get_db()
    try:
        cur = conn.execute(
            f"INSERT INTO {table_name}({columns}) VALUES({placeholders})",
            tuple(values.values()),
        )
        conn.commit()
        record_audit(user["username"], f"Added {table} record via API", str(cur.lastrowid))
        return {"id": cur.lastrowid, "table": table, **values}
    except Exception as exc:
        conn.rollback()
        if "UNIQUE" in str(exc).upper():
            raise HTTPException(status_code=409, detail="A record with that number already exists")
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        conn.close()


@app.get("/api/records")
def api_records(table: str, limit: int = Query(200, ge=1, le=2000), user=Depends(_current_user),
                date_from: str = Query(None, alias="from"),
                date_to: str = Query(None, alias="to")):
    if table not in RECORD_TABLES:
        raise HTTPException(status_code=400, detail="Unsupported table")
    _record_guard(table, user)
    table_name = "daily_attendance" if table == "attendance" else table
    columns = RECORD_TABLES[table]
    where, args = "", ()
    if table in RECORD_DATE_COLUMNS:
        where, args = _date_where(
            RECORD_DATE_COLUMNS[table], date_from, date_to,
            RECORD_DATE_FALLBACK_COLUMNS.get(table, ""),
        )
    if table == "attendance":
        # Enrich attendance rows with readable student identity without changing
        # the write allowlist or the stored attendance schema.
        display_columns = [
            "a.id AS id", "a.student_id AS student_id", "a.course_id AS course_id",
            "a.date AS date", "a.status AS status", "a.check_in AS check_in",
            "a.check_out AS check_out", "a.notes AS notes",
            "s.name AS student_name", "s.phone AS student_phone",
            "s.admission_no AS admission_no",
        ]
        sql = (f"SELECT {','.join(display_columns)} FROM daily_attendance a "
               f"LEFT JOIN students s ON s.id=a.student_id {where} "
               f"ORDER BY a.id DESC LIMIT ?")
    elif "student_id" in columns:
        # Read-only enrichment for student-linked forms: IDs stay numeric in the
        # payload, while the UI can show a real name/phone and prefill pickers.
        display_columns = [f"{table_name}.{c}" for c in columns] + [
            "s.name AS student_name", "s.phone AS student_phone",
            "s.admission_no AS admission_no",
        ]
        sql = (f"SELECT {','.join(display_columns)} FROM {table_name} "
               f"LEFT JOIN students s ON s.id={table_name}.student_id {where} "
               f"ORDER BY {table_name}.id DESC LIMIT ?")
    else:
        sql = f"SELECT {','.join(columns)} FROM {table_name} {where} ORDER BY id DESC LIMIT ?"
    conn = get_db()
    try:
        rows = conn.execute(sql, args + (limit,)).fetchall()
        return {"table": table, "records": [dict(r) for r in rows]}
    finally:
        conn.close()


@app.get("/api/references/instructors")
def api_instructor_references(user=Depends(_current_user)):
    _require_perm(
        user,
        ["students", "admissions", "enrollments", "schedule", "attendance", "instructors"],
        "Permission denied for instructor references",
    )
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT id,name FROM instructors WHERE COALESCE(status,'Active')='Active' ORDER BY name,id"
        ).fetchall()
        return {"instructors": [dict(row) for row in rows]}
    finally:
        conn.close()


@app.get("/api/courses")
def api_courses(include_deleted: int = 0, user=Depends(_current_user)):
    conn = get_db()
    try:
        where = "" if include_deleted else " WHERE COALESCE(c.deleted,0)=0"
        rows = conn.execute(
            "SELECT c.id,c.name,c.type,c.duration_days,c.fee,c.description,c.active,"
            "COALESCE(c.deleted,0) AS deleted,"
            "COUNT(sc.id) AS enrolled,"
            "COALESCE(SUM(sc.total_fee),0) AS fee_total,"
            "COALESCE(SUM(COALESCE(sc.total_fee,0)-COALESCE(sc.balance,0)),0) AS paid_total,"
            "COALESCE(SUM(COALESCE(sc.balance,0)),0) AS due_total "
            "FROM courses c LEFT JOIN student_courses sc ON sc.course_id=c.id" + where +
            " GROUP BY c.id ORDER BY c.name"
        ).fetchall()
        deleted_keys = tombstone_course_keys(conn)
        courses = []
        for row in rows:
            item = dict(row)
            item["selectable"] = bool(
                int(item["active"] or 0) and not int(item["deleted"] or 0)
                and is_authoritative_mero_course(
                    item["name"], item["type"], item["duration_days"],
                )
                and mero_package_key(item["name"]) not in deleted_keys
            )
            courses.append(item)
        return {"courses": courses}
    finally:
        conn.close()


@app.post("/api/import/bulk", status_code=201)
def api_import_bulk(payload: dict, user=Depends(_current_user)):
    """Additive, de-duplicated transfer of an external export into erp.db.

    Body: {"courses": [...], "services": [...], "students": [...], "payments": [...]}
    Existing rows are skipped (never updated or deleted) and counted in the report.
    """
    def as_int(v, d=0):
        try:
            return int(float(v))
        except (TypeError, ValueError):
            return d

    def as_float(v, d=0.0):
        try:
            return float(v)
        except (TypeError, ValueError):
            return d

    issued_by = user.get("full_name") or user["username"]
    conn = get_db()
    report = {"courses": 0, "services": 0, "students": 0, "payments": 0,
              "skipped": 0, "errors": []}
    try:
        for item in payload.get("courses") or []:
            name = str(item.get("name") or "").strip()
            if not name or find_course_name_match(conn, name):
                report["skipped"] += 1
                continue
            spec = find_mero_package(
                name, str(item.get("type") or "").strip(), item.get("duration_days"),
            )
            if spec is None:
                report["errors"].append(f"course {name!r}: only authoritative Mero Driving packages may be added")
                report["skipped"] += 1
                continue
            fee = as_float(item.get("fee"), spec["fee"])
            if fee < 0:
                report["errors"].append(f"course {name!r}: fee cannot be negative")
                report["skipped"] += 1
                continue
            conn.execute(
                "INSERT INTO courses(name,type,duration_days,fee,description,active,issued_by) VALUES(?,?,?,?,?,1,?)",
                (spec["name"], spec["type"], spec["duration_days"], fee,
                 item.get("description") or spec["description"], issued_by),
            )
            report["courses"] += 1
        for item in payload.get("services") or []:
            name = str(item.get("name") or "").strip()
            if not name or conn.execute(
                    "SELECT 1 FROM services WHERE LOWER(name)=LOWER(?)", (name,)).fetchone():
                report["skipped"] += 1
                continue
            days = as_int(item.get("duration_days"), 0)
            per_day = as_float(item.get("price_per_day"))
            conn.execute(
                """INSERT INTO services(name,type,duration_days,price_per_day,total_price,description,active,created_at,issued_by)
                   VALUES(?,?,?,?,?,?,1,datetime('now'),?)""",
                (name, item.get("type"), days, per_day,
                 as_float(item.get("total_price")) or round(days * per_day, 2),
                 item.get("description"), issued_by),
            )
            report["services"] += 1
        for item in payload.get("students") or []:
            name = str(item.get("name") or "").strip()
            if not name:
                report["skipped"] += 1
                continue
            adm = str(item.get("admission_no") or "").strip() or None
            phone = str(item.get("phone") or "").strip() or None
            if adm:
                dup = conn.execute("SELECT 1 FROM students WHERE admission_no=?", (adm,)).fetchone()
            else:
                dup = conn.execute(
                    "SELECT 1 FROM students WHERE LOWER(name)=LOWER(?) AND COALESCE(phone,'')=COALESCE(?,'')",
                    (name, phone)).fetchone()
            if dup:
                report["skipped"] += 1
                continue
            if not adm:
                nxt = as_int(conn.execute(
                    "SELECT COALESCE(MAX(id),0)+1 FROM students").fetchone()[0], 1)
                while conn.execute("SELECT 1 FROM students WHERE admission_no=?",
                                   ("IMP-%05d" % nxt,)).fetchone():
                    nxt += 1
                adm = "IMP-%05d" % nxt
            conn.execute(
                """INSERT INTO students(admission_no,name,father_name,mother_name,address,temporary_address,
                        phone,guardian,emergency_contact,email,license_category,package_name,admission_date,admission_time,
                        status,progress,notes,created_at,updated_at,version,issued_by)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,datetime('now'),datetime('now'),1,?)""",
                (adm, name, item.get("father_name"), item.get("mother_name"), item.get("address"),
                 item.get("temporary_address"), phone, item.get("guardian"),
                 item.get("emergency_contact"), item.get("email"), item.get("license_category"),
                 item.get("package_name"), item.get("admission_date") or datetime.date.today().isoformat(),
                 item.get("admission_time") or "",
                 item.get("status") or "Active", as_int(item.get("progress"), 0),
                 item.get("notes"), issued_by),
            )
            report["students"] += 1
        for item in payload.get("payments") or []:
            amount = as_float(item.get("amount"))
            if amount <= 0:
                report["skipped"] += 1
                continue
            sid = as_int(item.get("student_id"), 0)
            if not sid:
                nm = str(item.get("student_name") or item.get("student") or "").strip()
                if nm:
                    r = conn.execute(
                        "SELECT id FROM students WHERE LOWER(name)=LOWER(?) ORDER BY id LIMIT 1",
                        (nm,)).fetchone()
                    sid = r[0] if r else 0
            if not sid:
                report["errors"].append("payment %.2f: student not found" % amount)
                report["skipped"] += 1
                continue
            date_s = str(item.get("date") or datetime.date.today().isoformat())[:10]
            given = str(item.get("receipt_no") or "").strip()
            if given:
                dup_pay = conn.execute(
                    "SELECT 1 FROM payments WHERE receipt_no=?", (given,)).fetchone()
            else:
                dup_pay = conn.execute(
                    "SELECT 1 FROM payments WHERE student_id=? AND amount=? AND date=?",
                    (sid, amount, date_s)).fetchone()
            if dup_pay:
                report["skipped"] += 1
                continue
            receipt_no = given or (
                "IMP-%s-%06d" % (date_s.replace("-", ""), int(time.time() * 1000) % 1000000))
            conn.execute(
                """INSERT INTO payments(student_id,course_id,amount,date,method,notes,receipt_no,status,issued_by)
                   VALUES(?,?,?,?,?,?,?,'Posted',?)""",
                (sid, as_int(item.get("course_id"), 0) or None, amount, date_s,
                 item.get("method") or "Cash", item.get("notes"), receipt_no, issued_by),
            )
            report["payments"] += 1
        conn.commit()
    except Exception as ex:
        conn.rollback()
        report["errors"].append(str(ex))
    finally:
        conn.close()
    _record_audit_api(user["username"], "Bulk import",
                      "courses=%s students=%s payments=%s" % (
                          report["courses"], report["students"], report["payments"]))
    return report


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
def api_create_enrollment(payload: EnrollmentCreateRequest, user=Depends(_current_user),
                          idempotency_key: str | None = Header(None, alias="Idempotency-Key")):
    if not _has_any_perm(user, "enrollments", "students"):
        raise HTTPException(status_code=403, detail="Permission denied for enrollments")
    scope = "POST /api/enrollments"
    idem = (idempotency_key or payload.idempotency_key or "").strip()[:120]
    request_hash = (
        canonical_request_hash(payload.model_dump(mode="json", exclude={"idempotency_key"}))
        if idem else None
    )
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if idem:
            existing = get_idempotency_record(conn, user["id"], scope, idem, request_hash)
            if existing:
                conn.rollback()
                return idempotency_response(existing)
            legacy = _replay_legacy_idempotency(
                conn, user, scope, idem, request_hash, payload,
            )
            if legacy is not None:
                return legacy
        student = conn.execute("SELECT id FROM students WHERE id=?", (payload.student_id,)).fetchone()
        if not student:
            raise HTTPException(status_code=404, detail="Student not found")
        course = _selectable_mero_course(conn, course_id=payload.course_id)
        from money import D as _money_d, compute_total as _compute_total
        fee = max(_money_d(0), _money_d(
            payload.fee if payload.fee is not None else course["fee"] or 0,
        ))
        discount = max(_money_d(0), _money_d(payload.discount or 0))
        deposit = max(_money_d(0), _money_d(payload.deposit or 0))
        total = _compute_total(fee, 0, discount)
        balance = max(_money_d(0), total - deposit)
        end_date = payload.end_date.strip()
        if not end_date:
            try:
                end_date = (datetime.date.fromisoformat(payload.start_date) + datetime.timedelta(days=int(course["duration_days"] or 0))).isoformat()
            except Exception:
                end_date = ""
        cur = conn.execute(
            """INSERT INTO student_courses(student_id,course_id,start_date,end_date,status,fee,discount,total_fee,deposit,balance,idempotency_key)
               VALUES(?,?,?,?,?,?,?,?,0,?,?)""",
            (payload.student_id, payload.course_id, payload.start_date, end_date,
             payload.status, float(fee), float(discount), float(total), float(total), idem),
        )
        enrollment_id = cur.lastrowid
        payment = None
        if deposit > 0:
            payment_key = _advance_payment_key(
                conn, f"{idem}:pay" if idem else f"enrollment-advance:{enrollment_id}", user["id"],
            )

            def post_deposit():
                posted = record_payment_on_connection(
                    conn, payload.student_id, deposit, method="Cash",
                    notes="Advance payment at enrollment", enrollment_id=enrollment_id,
                    idempotency_key=payment_key, user=user["username"],
                )
                return _attach_receipt(posted, conn=conn)

            payment = _payment_step(conn, "enrollment_deposit", post_deposit)
        committed = conn.execute(
            "SELECT deposit,balance FROM student_courses WHERE id=?", (enrollment_id,),
        ).fetchone()
        _sync_latest_enrollment_summary(conn, payload.student_id, enrollment_id)
        record_audit_on_connection(conn, user["username"], "Created enrollment via API", str(enrollment_id))
        result = {"id": enrollment_id, "total_fee": float(total),
                  "deposit": float(committed["deposit"] or 0),
                  "balance": float(committed["balance"] or 0), "payment": payment,
                  "idempotent_replay": False}
        if idem:
            save_idempotency_response(
                conn, user["id"], scope, idem, request_hash,
                "enrollment", enrollment_id, result,
            )
        conn.commit()
        return result
    except IdempotencyConflict:
        conn.rollback()
        raise HTTPException(status_code=409, detail=_IDEMPOTENCY_CONFLICT_DETAIL)
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        conn.close()


@app.patch("/api/enrollments/{enrollment_id}")
def api_update_enrollment(enrollment_id: int, payload: dict, user=Depends(_current_user)):
    _require_perm(user, ["enrollments", "students"], "Permission denied for enrollments")
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM student_courses WHERE id=?", (enrollment_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Enrollment not found")
        if "deposit" in payload:
            from money import D as _money_d
            requested_deposit = payload["deposit"]
            if (requested_deposit not in (None, "")
                    and _money_d(requested_deposit) != _money_d(row["deposit"] or 0)):
                raise HTTPException(
                    status_code=409,
                    detail="Enrollment deposit is immutable; record new money with POST /api/payments.",
                )
            if set(payload) == {"deposit"}:
                conn.rollback()
                return {
                    "ok": True, "id": enrollment_id, "course_id": int(row["course_id"]),
                    "total_fee": float(row["total_fee"] or 0),
                    "balance": float(row["balance"] or 0),
                }
        course = conn.execute("SELECT * FROM courses WHERE id=?", (row["course_id"],)).fetchone()
        course_id = int(row["course_id"])
        if payload.get("course_id") not in (None, ""):
            try:
                unchanged_course = int(payload["course_id"]) == course_id
            except (TypeError, ValueError, OverflowError):
                unchanged_course = False
            if unchanged_course:
                course = conn.execute(
                    "SELECT * FROM courses WHERE id=?", (course_id,),
                ).fetchone()
            else:
                course = _selectable_mero_course(conn, course_id=payload["course_id"])
                course_id = int(course["id"])
        if not course:
            raise HTTPException(status_code=400, detail="Enrollment course not found")
        start = str(payload.get("start_date", row["start_date"] or "")).strip()
        if not start:
            raise HTTPException(status_code=400, detail="Start date is required")
        start_date = _validated_iso_date(start, "Start date")
        end_supplied = "end_date" in payload
        end = str(payload.get("end_date") or "").strip() if end_supplied else str(row["end_date"] or "").strip()
        if not end:
            end = (datetime.date.fromisoformat(start_date) + datetime.timedelta(
                days=max(1, int(course["duration_days"] or 1)),
            )).isoformat()
        end_date = _validated_iso_date(end, "End date")
        if end_date < start_date:
            raise HTTPException(status_code=400, detail="End date cannot be before start date")
        status = str(payload.get("status", row["status"] or "Active")).strip()
        if status not in {"Active", "Completed", "Cancelled", "On Hold"}:
            raise HTTPException(status_code=400, detail="Invalid enrollment status")
        from money import D as _money_d, compute_total as _compute_total
        fee_value = payload.get("fee")
        if fee_value in (None, "") and course_id != int(row["course_id"]):
            previous = conn.execute("SELECT fee FROM courses WHERE id=?", (row["course_id"],)).fetchone()
            if previous and float(row["fee"] or 0) == float(previous["fee"] or 0):
                fee_value = course["fee"]
        fee = max(_money_d(0), _money_d(
            row["fee"] or 0 if fee_value in (None, "") else fee_value,
        ))
        discount_value = payload.get("discount")
        discount = max(_money_d(0), _money_d(
            row["discount"] or 0 if discount_value in (None, "") else discount_value,
        ))
        total = _compute_total(fee, 0, discount)
        deposit = row["deposit"] or 0
        balance = max(_money_d(0), total - _money_d(deposit))
        conn.execute(
            """UPDATE student_courses SET course_id=?,start_date=?,end_date=?,status=?,fee=?,discount=?,
                      total_fee=?,balance=? WHERE id=?""",
            (course_id, start_date, end_date, status, float(fee), float(discount), float(total),
             float(balance), enrollment_id),
        )
        if any(field in payload for field in ("course_id", "fee", "discount", "status")):
            _sync_latest_enrollment_summary(conn, row["student_id"], enrollment_id)
        record_audit_on_connection(conn, user["username"], "Updated enrollment via API", str(enrollment_id))
        conn.commit()
        return {"ok": True, "id": enrollment_id, "course_id": course_id,
                "total_fee": float(total), "balance": float(balance)}
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        conn.close()


@app.delete("/api/enrollments/{enrollment_id}")
def api_delete_enrollment(enrollment_id: int, user=Depends(_current_user)):
    conn = get_db()
    try:
        row = conn.execute("SELECT id FROM student_courses WHERE id=?", (enrollment_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Enrollment not found")
        conn.execute("DELETE FROM student_courses WHERE id=?", (enrollment_id,))
        conn.commit()
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        conn.close()
    record_audit(user["username"], "Deleted enrollment via API", str(enrollment_id))
    return {"status": "ok", "id": enrollment_id}


@app.get("/api/payments")
def api_payments(limit: int = Query(500, ge=1, le=1000),
                 offset: int = Query(0, ge=0),
                 user=Depends(_current_user),
                 date_from: str = Query(None, alias="from"),
                 date_to: str = Query(None, alias="to")):
    if not _has_any_perm(user, "payments", "statement", "reports"):
        raise HTTPException(status_code=403, detail="Permission denied for payments")
    where, args = _date_where("p.date", date_from, date_to)
    conn = get_db()
    try:
        total = conn.execute(
            "SELECT COUNT(*) FROM payments p " + where, args).fetchone()[0]
        rows = conn.execute(
            """SELECT p.id,p.student_id,s.name AS student_name,s.admission_no,p.course_id,p.amount,
                      p.date,p.method,p.balance_before,p.balance_after,p.invoice_no,p.receipt_no,p.status,
                      COALESCE(p.credit_after,0) AS credit_after, COALESCE(p.issued_by,'') AS issued_by,
                      COALESCE(p.custom_bill_no,'') AS custom_bill_no
               FROM payments p LEFT JOIN students s ON s.id=p.student_id
               """ + where + """
               ORDER BY p.id DESC LIMIT ? OFFSET ?""",
            args + (limit, offset),
        ).fetchall()
        return {"payments": [dict(r) for r in rows],
                "count": len(rows), "total": total}
    finally:
        conn.close()


@app.get("/api/payments/{payment_id}")
def api_payment_one(payment_id: int, user=Depends(_current_user)):
    if not _has_any_perm(user, "payments", "statement", "reports"):
        raise HTTPException(status_code=403, detail="Permission denied for payments")
    conn = get_db()
    try:
        r = conn.execute(
            """SELECT p.id,p.student_id,s.name AS student_name,s.admission_no,p.course_id,p.amount,
                      p.date,p.method,p.balance_before,p.balance_after,p.invoice_no,p.receipt_no,p.status,
                      COALESCE(p.credit_after,0) AS credit_after, COALESCE(p.issued_by,'') AS issued_by,
                      COALESCE(p.custom_bill_no,'') AS custom_bill_no
               FROM payments p LEFT JOIN students s ON s.id=p.student_id
               WHERE p.id=?""", (payment_id,)).fetchone()
        if not r:
            raise HTTPException(status_code=404, detail="Payment not found")
        return {"payment": dict(r)}
    finally:
        conn.close()


@app.post("/api/payments", status_code=201)
def api_create_payment(payload: PaymentCreateRequest, user=Depends(_current_user),
                       idempotency_key: str | None = Header(None, alias="Idempotency-Key")):
    if not _has_perm(user, "payments"):
        raise HTTPException(status_code=403, detail="Permission denied for payments")
    idempotency_key = (idempotency_key or payload.idempotency_key or "").strip() or f"mobile:{uuid.uuid4()}"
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
            user=user.get("full_name") or user["username"],
            custom_bill_no=payload.custom_bill_no,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    audit_detail = payment.get("receipt_no", "")
    if payment.get("custom_bill_no"):
        audit_detail = f"{audit_detail} custom_bill_no={payment['custom_bill_no']}".strip()
    record_audit(user["username"], "Recorded payment via API", audit_detail)
    return _attach_receipt(payment)


@app.post("/api/payments/{payment_id}/reverse")
def api_reverse_payment(payment_id: int, payload: PaymentReverseRequest, user=Depends(_current_user)):
    if not _has_perm(user, "payments"):
        raise HTTPException(status_code=403, detail="Permission denied for payments")
    try:
        result = reverse_payment(payment_id, reason=payload.reason or "Reversal", user=user["username"])
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    record_audit(user["username"], "Reversed payment via API", str(payment_id))
    return {"status": "ok", "reversal": result}


@app.patch("/api/payments/{payment_id}")
def api_update_payment(payment_id: int, payload: dict, user=Depends(_current_user)):
    try:
        result = update_payment(
            payment_id,
            amount=payload.get("amount"),
            method=payload.get("method"),
            date=payload.get("date"),
            notes=payload.get("notes"),
            custom_bill_no=payload.get("custom_bill_no"),
            user=user["username"],
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    record_audit(user["username"], "Edited payment via API", str(payment_id))
    try:
        render_receipt(payment_id)
    except Exception:
        pass
    return {"status": "ok", **result}


@app.delete("/api/payments/{payment_id}")
def api_delete_payment(payment_id: int, user=Depends(_current_user)):
    try:
        result = delete_payment(payment_id, user=user["username"])
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    record_audit(user["username"], "Deleted payment via API", str(payment_id))
    return {"status": "ok", **result}


@app.get("/api/billing")
def api_billing(limit: int = Query(200, ge=1, le=1000),
                offset: int = Query(0, ge=0),
                user=Depends(_current_user),
                date_from: str = Query(None, alias="from"),
                date_to: str = Query(None, alias="to")):
    if not _has_any_perm(user, "billing", "statement", "reports"):
        raise HTTPException(status_code=403, detail="Permission denied for billing")
    where, wargs = _date_where("b.date", date_from, date_to)
    conn = get_db()
    try:
        billing_total = conn.execute(
            "SELECT COUNT(*) FROM billing b " + where, wargs).fetchone()[0]
        rows = conn.execute(
            """SELECT b.id,b.invoice_no,b.student_id,s.name AS student_name,s.admission_no,
                      b.date,b.amount,b.discount,b.tax,b.total,b.paid,b.due,
                      MAX(0, COALESCE(b.paid,0)-COALESCE(b.total,0)) AS credit,
                      b.method,b.notes,COALESCE(b.status,'Issued') AS status,
                      COALESCE(b.issued_by,'') AS issued_by,
                      COALESCE(b.custom_bill_no,'') AS custom_bill_no,
                      COALESCE(b.advance_amount,0) AS advance_amount,
                      COALESCE(b.package_name,'') AS package_name,
                      b.invoice_png,b.invoice_pdf
               FROM billing b LEFT JOIN students s ON s.id=b.student_id
               """ + where + """
               ORDER BY b.id DESC LIMIT ? OFFSET ?""",
            wargs + (limit, offset),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["status"] = _invoice_status(d.get("status"), d.get("date"), d.get("due"), d.get("paid"))
            out.append(d)
        return {"billing": out, "count": len(out), "total": billing_total}
    finally:
        conn.close()


@app.post("/api/billing", status_code=201)
def api_create_billing(payload: BillingCreateRequest, user=Depends(_current_user),
                       idempotency_key: str | None = Header(None, alias="Idempotency-Key")):
    if not _has_perm(user, "billing"):
        raise HTTPException(status_code=403, detail="Permission denied for billing")
    from money import D, compute_total, compute_due, compute_credit
    scope = "POST /api/billing"
    idem = (idempotency_key or "").strip()[:120]
    request_hash = canonical_request_hash(payload.model_dump(mode="json")) if idem else None
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if idem:
            existing = get_idempotency_record(conn, user["id"], scope, idem, request_hash)
            if existing:
                conn.rollback()
                return idempotency_response(existing)
            legacy = _replay_legacy_idempotency(
                conn, user, scope, idem, request_hash, payload,
            )
            if legacy is not None:
                return legacy
        student = conn.execute("SELECT id,name,custom_bill_no FROM students WHERE id=?", (payload.student_id,)).fetchone()
        if not student:
            raise HTTPException(status_code=404, detail="Student not found")
        custom_bill_no = clean_custom_bill_no(payload.custom_bill_no)
        if not custom_bill_no:
            custom_bill_no = clean_custom_bill_no(student["custom_bill_no"] if "custom_bill_no" in student.keys() else "")
        course = None
        if payload.course_id:
            course = conn.execute(
                "SELECT id,name,fee FROM courses WHERE id=? AND COALESCE(deleted,0)=0",
                (payload.course_id,),
            ).fetchone()
        if not course and payload.package_name.strip():
            course = conn.execute(
                "SELECT id,name,fee FROM courses WHERE LOWER(name)=LOWER(?) AND COALESCE(deleted,0)=0 "
                "ORDER BY active DESC, id DESC LIMIT 1", (payload.package_name.strip(),)
            ).fetchone()
        amount = D(payload.amount)
        if amount <= 0 and course:
            amount = D(course["fee"])
        additional = D(payload.additional)
        discount = D(payload.discount)
        total = compute_total(amount, additional, discount)
        if total <= 0:
            raise HTTPException(status_code=400, detail="Invoice total must be greater than zero")
        paid = min(max(D(payload.advance_amount), D(payload.paid), D(0)), total)
        package_name = payload.package_name.strip() or (course["name"] if course else "")
        invoice_no = "INV" + datetime.datetime.now().strftime("%y%m%d%H%M%S") + secrets.token_hex(1).upper()
        date_value = payload.date or datetime.date.today().isoformat()
        cur = conn.execute(
            """INSERT INTO billing(invoice_no,student_id,amount,discount,tax,total,paid,due,method,date,notes,status,issued_by,custom_bill_no,advance_amount,package_name,idempotency_key)
               VALUES(?,?,?,?,?,?,0,?,?,?,?,'Issued',?,?,?,?,?)""",
            (invoice_no, payload.student_id, float(amount), float(discount), float(additional),
             float(total), float(total), payload.method or "Cash", date_value, payload.notes or "",
             user.get("full_name") or user["username"], custom_bill_no, 0.0, package_name, idem),
        )
        billing_id = cur.lastrowid
        payment = None
        if D(paid) > 0:
            payment_key = _advance_payment_key(
                conn, f"api-billing:{idem or billing_id}", user["id"],
            )

            def post_invoice_payment():
                posted = record_payment_on_connection(
                    conn, payload.student_id, paid, method=payload.method or "Cash",
                    notes=f"Advance / payment for {invoice_no} {payload.notes}".strip(),
                    invoice_no=invoice_no, idempotency_key=payment_key,
                    user=user.get("full_name") or user["username"],
                    custom_bill_no=custom_bill_no,
                )
                return _attach_receipt(posted, conn=conn)

            payment = _payment_step(conn, "billing_payment", post_invoice_payment)
            if "error" not in payment:
                conn.execute(
                    "UPDATE billing SET advance_amount=? WHERE id=?",
                    (float(paid), billing_id),
                )
        try:
            files = render_invoice(billing_id, conn=conn)
        except Exception as exc:
            files = {"error": str(exc)}
        committed = conn.execute(
            "SELECT paid,due FROM billing WHERE id=?", (billing_id,),
        ).fetchone()
        committed_paid = D(committed["paid"] or 0)
        committed_due = D(committed["due"]) if committed["due"] is not None else compute_due(total, committed_paid)
        record_audit_on_connection(conn, user["username"], "Created invoice via API", invoice_no)
        result = {
            "status": "ok",
            "billing_id": billing_id,
            "invoice_no": invoice_no,
            "total": float(total),
            "paid": float(committed_paid),
            "due": float(committed_due),
            "credit": float(compute_credit(total, committed_paid)),
            "package_name": package_name,
            "payment": payment,
            "invoice": files,
            "invoice_png_url": f"/api/billing/{billing_id}/invoice.png",
            "invoice_pdf_url": f"/api/billing/{billing_id}/invoice.pdf",
            "custom_bill_no": custom_bill_no,
            "idempotent_replay": False,
        }
        if idem:
            save_idempotency_response(
                conn, user["id"], scope, idem, request_hash,
                "billing", billing_id, result,
            )
        conn.commit()
        return result
    except IdempotencyConflict:
        conn.rollback()
        raise HTTPException(status_code=409, detail=_IDEMPOTENCY_CONFLICT_DETAIL)
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        conn.close()


@app.get("/api/billing/{billing_id}")
def api_billing_one(billing_id: int, user=Depends(_current_user)):
    if not _has_any_perm(user, "billing", "statement", "reports"):
        raise HTTPException(status_code=403, detail="Permission denied for billing")
    conn = get_db()
    try:
        r = conn.execute(
            """SELECT b.id,b.invoice_no,b.student_id,s.name AS student_name,s.admission_no,
                      b.date,b.amount,b.discount,b.tax,b.total,b.paid,b.due,
                      MAX(0, COALESCE(b.paid,0)-COALESCE(b.total,0)) AS credit,
                      b.method,b.notes,COALESCE(b.status,'Issued') AS status,
                      COALESCE(b.issued_by,'') AS issued_by,
                      COALESCE(b.custom_bill_no,'') AS custom_bill_no,
                      COALESCE(b.advance_amount,0) AS advance_amount,
                      COALESCE(b.package_name,'') AS package_name,
                      b.invoice_png,b.invoice_pdf
               FROM billing b LEFT JOIN students s ON s.id=b.student_id
               WHERE b.id=?""", (billing_id,)).fetchone()
        if not r:
            raise HTTPException(status_code=404, detail="Invoice not found")
        d = dict(r)
        d["status"] = _invoice_status(d.get("status"), d.get("date"), d.get("due"), d.get("paid"))
        return {"billing": d}
    finally:
        conn.close()


@app.patch("/api/billing/{billing_id}")
def api_update_billing(billing_id: int, payload: dict, user=Depends(_current_user)):
    from money import D, compute_total, compute_due
    conn = get_db()
    try:
        row = conn.execute("SELECT * FROM billing WHERE id=?", (billing_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Invoice not found")
        amount = D(payload.get("amount", row["amount"]))
        tax = D(payload.get("additional", row["tax"] or 0))
        discount = D(payload.get("discount", row["discount"] or 0))
        total = compute_total(amount, tax, discount)
        if total <= 0:
            raise HTTPException(status_code=400, detail="Invoice total must be greater than zero")
        paid = D(row["paid"] or 0)
        due = compute_due(total, paid)
        wanted = str(payload.get("status") or "").strip().lower()
        if wanted == "cancelled":
            status = "Cancelled"
        elif wanted == "draft":
            status = "Draft"
        elif str(row["status"] or "").strip().lower() == "cancelled":
            status = "Cancelled"
        elif due <= 0:
            status = "Paid"
        elif paid > 0:
            status = "Partially Paid"
        else:
            status = "Issued"
        existing_custom = ""
        try:
            existing_custom = row["custom_bill_no"] or ""
        except Exception:
            existing_custom = ""
        custom_bill_no = clean_custom_bill_no(payload.get("custom_bill_no", existing_custom))
        conn.execute(
            """UPDATE billing SET amount=?,discount=?,tax=?,total=?,due=?,method=?,date=?,notes=?,status=?,custom_bill_no=?
               WHERE id=?""",
            (float(amount), float(discount), float(tax), float(total), float(due),
             payload.get("method") or row["method"], payload.get("date") or row["date"],
             row["notes"] if payload.get("notes") is None else payload.get("notes"),
             status, custom_bill_no, billing_id),
        )
        conn.commit()
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        conn.close()
    record_audit(user["username"], "Edited invoice via API", str(billing_id))
    try:
        render_invoice(billing_id)
    except Exception:
        pass
    return {"status": "ok", "billing_id": billing_id, "total": float(total), "due": float(due), "status_text": status, "custom_bill_no": custom_bill_no}


@app.delete("/api/billing/{billing_id}")
def api_delete_billing(billing_id: int, delete_payments: bool = Query(True), user=Depends(_current_user)):
    try:
        result = delete_invoice(billing_id, delete_payments=delete_payments, user=user["username"])
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    record_audit(user["username"], "Deleted invoice via API", str(billing_id))
    return {"status": "ok", **result}


@app.get("/api/billing/{billing_id}/invoice-link")
def api_invoice_link(billing_id: int, kind: str = Query("pdf"), user=Depends(_current_user)):
    kind = (kind or "pdf").strip().lower()
    if kind not in ("png", "pdf"):
        raise HTTPException(status_code=400, detail="kind must be png or pdf")
    files = get_invoice_files(billing_id)
    if not files or not files.get(kind) or not os.path.exists(files[kind]):
        raise HTTPException(status_code=404, detail="Invoice file not available")
    return {
        "url": f"/invoices/{_mint_doc_link('invoice-' + kind, billing_id)}",
        "expires_in": _DOC_LINK_TTL,
        "invoice_no": files.get("invoice_no") or "",
        "student_name": files.get("student_name") or "",
    }


@app.get("/invoices/{token}")
def public_invoice_file(token: str, download: bool = Query(False)):
    verified = _verify_doc_link(token)
    if not verified or not verified[0].startswith("invoice-"):
        raise HTTPException(status_code=404, detail="Link expired or invalid")
    kind = verified[0].split("-", 1)[1]
    billing_id = verified[1]
    files = get_invoice_files(billing_id)
    if not files or not files.get(kind) or not os.path.exists(files[kind]):
        raise HTTPException(status_code=404, detail="Invoice file not available")
    media_type = "image/png" if kind == "png" else "application/pdf"
    filename = display_filename("Invoice", files.get("invoice_no"),
                                files.get("student_name"), kind)
    disposition = "attachment" if download else "inline"
    headers = {
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "SAMEORIGIN",
        "Content-Disposition": f'{disposition}; filename="{filename}"',
    }
    return FileResponse(files[kind], media_type=media_type, headers=headers)


@app.get("/api/billing/{billing_id}/invoice.png")
def api_invoice_png(billing_id: int, user=Depends(_current_user)):
    files = get_invoice_files(billing_id)
    if not files or not files.get("png") or not os.path.exists(files["png"]):
        raise HTTPException(status_code=404, detail="Invoice image not available")
    filename = display_filename("Invoice", files.get("invoice_no"),
                                files.get("student_name"), "png")
    return FileResponse(files["png"], media_type="image/png",
                        headers={"Content-Disposition": f'inline; filename="{filename}"',
                                 "X-Content-Type-Options": "nosniff"})


@app.get("/api/billing/{billing_id}/invoice.pdf")
def api_invoice_pdf(billing_id: int, user=Depends(_current_user)):
    files = get_invoice_files(billing_id)
    if not files or not files.get("pdf") or not os.path.exists(files["pdf"]):
        raise HTTPException(status_code=404, detail="Invoice PDF not available")
    filename = display_filename("Invoice", files.get("invoice_no"),
                                files.get("student_name"), "pdf")
    return FileResponse(files["pdf"], media_type="application/pdf",
                        headers={"Content-Disposition": f'inline; filename="{filename}"',
                                 "X-Frame-Options": "SAMEORIGIN",
                                 "X-Content-Type-Options": "nosniff"})


@app.patch("/api/records/{table}/{record_id}")
def api_update_record(table: str, record_id: int, payload: dict, user=Depends(_current_user)):
    if table not in RECORD_TABLES:
        raise HTTPException(status_code=400, detail="Unsupported table")
    _record_guard(table, user, write=True)
    table_name = "daily_attendance" if table == "attendance" else table
    allowed = [c for c in RECORD_TABLES[table] if c != "id"]
    updates = {k: v for k, v in (payload or {}).items() if k in allowed}
    if "issued_by" in allowed:
        updates["issued_by"] = user.get("full_name") or user["username"]
    if not updates:
        raise HTTPException(status_code=400, detail="No editable fields supplied")
    if "name" in updates and isinstance(updates["name"], str) and not updates["name"].strip():
        raise HTTPException(status_code=400, detail="Name cannot be empty")
    assignments = ", ".join(f"{field}=?" for field in updates)
    values = [None if (isinstance(v, str) and v.strip() == "") else v for v in updates.values()]
    conn = get_db()
    try:
        row = conn.execute(f"SELECT id FROM {table_name} WHERE id=?", (record_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Record not found")
        conn.execute(f"UPDATE {table_name} SET {assignments} WHERE id=?", (*values, record_id))
        conn.commit()
        record_audit(user["username"], f"Updated {table} record via API", str(record_id))
        return {"status": "ok", "table": table, "id": record_id}
    except HTTPException:
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        conn.close()


@app.delete("/api/records/{table}/{record_id}")
def api_delete_record(table: str, record_id: int, user=Depends(_current_user)):
    if table not in RECORD_TABLES:
        raise HTTPException(status_code=400, detail="Unsupported table")
    _record_guard(table, user, write=True)
    table_name = "daily_attendance" if table == "attendance" else table
    conn = get_db()
    try:
        cur = conn.execute(f"DELETE FROM {table_name} WHERE id=?", (record_id,))
        if cur.rowcount == 0:
            conn.rollback()
            raise HTTPException(status_code=404, detail="Record not found")
        conn.commit()
        record_audit(user["username"], f"Deleted {table} record via API", str(record_id))
        return {"status": "ok", "table": table, "id": record_id}
    except HTTPException:
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        conn.close()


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
        result = {}
        if _has_perm(user, "payments"):
            result["payments"] = [dict(r) for r in payments]
        if _is_admin(user):
            result["audit"] = [dict(r) for r in audit]
            result["pending_sync"] = pending
        return result
    finally:
        conn.close()


def _stream_signature() -> str:
    """Cheap monotonically changing fingerprint used by the SSE feed."""
    conn = get_db()
    try:
        outbox = conn.execute("SELECT COALESCE(MAX(id), 0) FROM sync_outbox").fetchone()[0]
        audit = conn.execute("SELECT COALESCE(MAX(id), 0) FROM audit_log").fetchone()[0]
        payments = conn.execute("SELECT COALESCE(MAX(id), 0) FROM payments").fetchone()[0]
        return f"{outbox}:{audit}:{payments}"
    finally:
        conn.close()


@app.get("/api/stream")
async def api_stream(request: Request, user=Depends(_current_user)):
    """Server-sent events push feed; HTTP polling remains the fallback."""
    async def events():
        last = _stream_signature()
        yield "event: ready\ndata: " + json.dumps({"ok": True}) + "\n\n"
        idle = 0
        while not await request.is_disconnected():
            try:
                signature = _stream_signature()
            except Exception:
                signature = last
            if signature != last:
                last = signature
                idle = 0
                payload = json.dumps({
                    "signature": signature,
                    "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                }, separators=(",", ":"))
                yield "event: sync\ndata: " + payload + "\n\n"
            else:
                idle += 1
                if idle >= 15:
                    idle = 0
                    yield ": keepalive\n\n"
            await asyncio.sleep(1)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )



@app.get("/receipts/{token}/admission")
def receipt_admission_redirect(token: str):
    receipt = get_receipt_by_token(token)
    if not receipt:
        raise HTTPException(status_code=404, detail="Receipt not found")

    form_token = ""
    student_id = receipt.get("student_id")
    if student_id:
        payment = _payment_for_receipt(receipt.get("payment_id")) or {}
        conn = get_db()
        try:
            form = _ensure_admission_form(conn, student_id, {
                "name": (payment.get("student_name") or ""),
                "admission_no": (payment.get("admission_no") or ""),
            })
            form_token = form["token"]
            conn.commit()
        finally:
            conn.close()

    location = f"/admissions/{form_token}" if form_token else f"/receipts/{token}"
    return RedirectResponse(url=location, status_code=307)


@app.get("/receipts/{token}", response_class=HTMLResponse)
def receipt_page(token: str, lang: str = "en"):
    receipt = get_receipt_by_token(token)
    if not receipt:
        raise HTTPException(status_code=404, detail="Receipt not found")
    payment = _payment_for_receipt(receipt["payment_id"]) or {}
    png_url = f"/receipts/{token}/image.png"
    jpg_url = f"/receipts/{token}/download.jpg"
    pdf_url = f"/receipts/{token}/download.pdf"
    pdf_ne_url = f"/receipts/{token}/download.pdf?lang=ne"
    jpg_ne_url = f"/receipts/{token}/download.jpg?lang=ne"
    qr_url = f"/receipts/{token}/qr.png"
    safe = lambda value: html.escape("" if value is None else str(value))
    student_id = payment.get("student_id")
    total_fee = total_paid = 0.0
    admission_url = ""
    if student_id:
        conn = get_db()
        try:
            total_fee = conn.execute(
                "SELECT COALESCE(SUM(total_fee),0) FROM student_courses WHERE student_id=?",
                (student_id,),
            ).fetchone()[0] or 0
            total_paid = conn.execute(
                "SELECT COALESCE(SUM(amount),0) FROM payments WHERE student_id=? AND status='Posted'",
                (student_id,),
            ).fetchone()[0] or 0
            form = _ensure_admission_form(conn, student_id, {
                "name": (payment.get("student_name") or ""),
                "admission_no": (payment.get("admission_no") or ""),
            })
            admission_url = f"/admissions/{form['token']}"
            conn.commit()
        except Exception:
            admission_url = ""
        finally:
            conn.close()
    amount = float(receipt.get("amount_minor") or 0) / 100
    remaining = float(payment.get("balance_after") or 0)
    rows = [
        ("Bill number", "बिल नम्बर", safe(clean_custom_bill_no(payment.get("custom_bill_no"))), ""),
        ("Receipt number", "रसिद नम्बर", safe(display_number(receipt.get("receipt_no"))), ""),
        ("Date", "मिति", safe(payment.get("date")), ""),
        ("Student", "विद्यार्थी", safe(payment.get("student_name")), ""),
        ("Admission number", "भर्ना नम्बर", safe(payment.get("admission_no")), ""),
        ("Course", "कोर्स", safe(payment.get("course_name") or "General / multiple courses"), ""),
        ("Total course fee", "कुल कोर्स शुल्क", f"Rs. {float(total_fee):,.2f}", ""),
        ("Total paid to date", "हालसम्म कुल भुक्तानी", f"Rs. {float(total_paid):,.2f}", "paid"),
        ("Paid in this receipt", "यो रसिदमा भुक्तानी", f"Rs. {amount:,.2f}", "paid"),
        ("Remaining / pending", "बाँकी / तिर्नुपर्ने", f"Rs. {remaining:,.2f}", "due"),
        ("Payment method", "भुक्तानी माध्यम", safe(payment.get("method")), ""),
    ]
    admission_btn = ""
    if admission_url:
        rows.append((
            "Digital admission form", "डिजिटल भर्ना फारम",
            f'<a href="{safe(admission_url)}" target="_blank" rel="noopener">'
            f'<span data-en="Open admission form" data-ne="भर्ना फारम खोल्नुहोस्">'
            f'Open admission form</span></a>',
            "",
        ))
        admission_btn = (
            f'<a class="btn gold" href="{safe(admission_url)}" target="_blank" rel="noopener">'
            f'<span data-en="Digital admission form" data-ne="डिजिटल भर्ना फारम">'
            f'Digital admission form</span></a>'
        )
    # Issued by always closes the document: it identifies who handed out this receipt.
    issued_by = (payment.get("issued_by") or "").strip() or "Namaste Buddha Driving School"
    issued_row = (
        '<tr class="issued"><th data-en="Issued by" data-ne="जारी गर्ने">Issued by</th>'
        f"<td>{safe(issued_by)}</td></tr>"
    )
    table = "".join(
        f'<tr class="{cls}"><th data-en="{safe(l_en)}" data-ne="{safe(l_ne)}">{safe(l_en)}</th>'
        f"<td>{value}</td></tr>"
        for l_en, l_ne, value, cls in rows
    )
    from receipts import _logo_path
    logo_html = '<img class="logo" src="/logo.png" alt="NBB">' if _logo_path() else ""
    page = """<!DOCTYPE html>
<html lang="{{LANG}}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow">
<title>{{NO}} - Namaste Buddha</title>
<link rel="icon" href="/logo.png">
<style>
*{box-sizing:border-box}
body{margin:0;background:#eef1f7;font-family:'Segoe UI',system-ui,Arial,sans-serif;color:#16213d}
.hero{background:linear-gradient(135deg,#0e1c42 0%,#1b2f66 55%,#253f86 100%);color:#fff;padding:22px 22px 26px;border-bottom:5px solid #d9252a;position:relative;overflow:hidden}
.hero:after{content:'';position:absolute;right:-60px;top:-60px;width:220px;height:220px;border-radius:50%;background:rgba(255,255,255,.06)}
.brand{display:flex;align-items:center;gap:14px;max-width:880px;margin:0 auto}
.logo{width:64px;height:64px;border-radius:16px;object-fit:cover;background:#fff;box-shadow:0 6px 18px rgba(0,0,0,.35)}
.brand h1{margin:0;font-size:21px;letter-spacing:2px}
.brand p{margin:4px 0 0;color:#c7d2ee;font-size:12.5px}
.wrap{max-width:880px;margin:-14px auto 30px;padding:0 14px}
.card{background:#fff;border-radius:18px;box-shadow:0 18px 45px rgba(16,32,74,.16);padding:26px 24px;position:relative}
.langbar{display:flex;gap:8px;justify-content:flex-end;align-items:center;margin-bottom:10px}
.langbar span{font-size:12px;color:#7c879f}
.lang-btn{border:1px solid #d6dcec;background:#f6f8fc;color:#16213d;padding:7px 13px;border-radius:999px;font-size:13px;font-weight:600;cursor:pointer}
.lang-btn.active{background:#12224a;border-color:#12224a;color:#fff}
.stamp{position:absolute;right:22px;top:54px;border:2.5px solid #16a34a;color:#16a34a;font-weight:800;letter-spacing:2px;padding:7px 12px;border-radius:10px;transform:rotate(-8deg);font-size:13px;opacity:.85}
h2{margin:0 0 4px;color:#12224a;font-size:24px}
.muted{color:#6b7690;font-size:13px;margin:0 0 8px}
table{width:100%;border-collapse:collapse;margin:14px 0 6px}
th,td{text-align:left;padding:11px 12px;border-bottom:1px solid #edf0f7;font-size:14px}
th{width:46%;color:#5d6a85;font-weight:600}
tr.due td{color:#d9252a;font-weight:800;font-size:16px}
tr.paid td{color:#0f8a4a;font-weight:700}
tr.issued td{color:#1b2f66;font-weight:700}
.qrbox{display:flex;gap:16px;align-items:center;margin-top:18px;padding:16px;border:1px dashed #cdd6ea;border-radius:14px;background:#f8faff}
.qrbox img{width:132px;height:132px;image-rendering:pixelated;background:#fff;border-radius:8px}
.qrbox div{font-size:13px;color:#5d6a85;line-height:1.65}
.actions{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:16px}
a.btn,button.btn{display:block;text-align:center;padding:12px 14px;border-radius:10px;text-decoration:none;font-weight:700;font-size:14px;border:0;cursor:pointer;font-family:inherit}
.primary{background:#12224a;color:#fff}
.accent{background:#d9252a;color:#fff}
.ghost{background:#eef1f9;color:#16213d}
.gold{background:linear-gradient(135deg,#d4a017,#f2c94c);color:#231a00}
.footer{text-align:center;color:#7c87a1;font-size:12px;margin:18px 0}
@media(max-width:520px){.actions{grid-template-columns:1fr}.stamp{top:auto;bottom:16px;right:16px}}
@media print{body{background:#fff}.hero{background:#12224a !important;-webkit-print-color-adjust:exact;print-color-adjust:exact}.langbar,.actions,.footer,.qrbox{display:none}.card{box-shadow:none;border:1px solid #d8deeb}}
</style></head><body>
<div class="hero"><div class="brand">{{LOGO}}<div><h1 data-en="{{BUSINESS}}" data-ne="नमस्ते बुद्धा ड्राइभिङ प्रशिक्षण केन्द्र">{{BUSINESS}}</h1>
<p data-en="Budhanilkantha-12, Kaphan, Kathmandu" data-ne="बुढानीलकण्ठ-१२, काफल, काठमाडौं">Budhanilkantha-12, Kaphan, Kathmandu</p></div></div></div>
<div class="wrap"><div class="card">
<div class="langbar"><span data-en="Language" data-ne="भाषा">Language</span>
<button class="lang-btn" data-lang="en">English</button><button class="lang-btn" data-lang="ne">नेपाली</button></div>
<div class="stamp" data-en="VERIFIED" data-ne="प्रमाणित">VERIFIED</div>
<h2 data-en="Official payment receipt" data-ne="आधिकारिक भुक्तानी रसिद">Official payment receipt</h2>
<p class="muted" data-en="Verified record from the Namaste Buddha management system." data-ne="नमस्ते बुद्धा व्यवस्थापन प्रणालीबाट प्रमाणित अभिलेख।">Verified record from the Namaste Buddha management system.</p>
<table>{{TABLE}}</table>
<div class="qrbox"><img src="{{QR}}" alt="Receipt QR">
<div><b data-en="Scan to verify this receipt" data-ne="यो रसिद प्रमाणित गर्न स्क्यान गर्नुहोस्">Scan to verify this receipt</b><br>
<span data-en="Point any phone camera at the QR — it opens this verified receipt on the customer's phone, on Wi-Fi or mobile data." data-ne="जुनसुकै फोनको क्यामेराले QR स्क्यान गर्नुहोस् — वाइफाइ वा मोबाइल डाटामा यही प्रमाणित रसिद खुल्छ।">Point any phone camera at the QR — it opens this verified receipt on the customer's phone, on Wi-Fi or mobile data.</span><br>
<small>Token: {{TOKEN}}</small></div></div>
<div class="actions">
<a class="btn primary" href="{{PDF}}"><span data-en="Download PDF · English" data-ne="PDF डाउनलोड · अंग्रेजी">Download PDF · English</span></a>
<a class="btn primary" href="{{PDFNE}}"><span data-en="Download PDF · नेपाली" data-ne="PDF डाउनलोड · नेपाली">Download PDF · नेपाली</span></a>
<a class="btn accent" href="{{JPG}}"><span data-en="Download JPG · English" data-ne="JPG डाउनलोड · अंग्रेजी">Download JPG · English</span></a>
<a class="btn accent" href="{{JPGNE}}"><span data-en="Download JPG · नेपाली" data-ne="JPG डाउनलोड · नेपाली">Download JPG · नेपाली</span></a>
<a class="btn ghost" href="{{PNG}}"><span data-en="Download original PNG" data-ne="मूल PNG डाउनलोड">Download original PNG</span></a>
<a class="btn gold" href="{{QR}}?download=1" download="receipt-qr-{{TOKEN}}.png"><span data-en="Download QR code" data-ne="QR कोड डाउनलोड">Download QR code</span></a>
{{ADMISSION}}
</div>
<table class="issued-table">{{ISSUED}}</table>
</div>
</div>
<script>
(function(){
  var qlang = "{{LANG}}";
  var saved = null;
  try { saved = localStorage.getItem('nb_receipt_lang'); } catch (e) {}
  var initial = qlang === 'ne' ? 'ne' : (saved === 'ne' ? 'ne' : 'en');
  function apply(lang){
    document.documentElement.lang = lang;
    var nodes = document.querySelectorAll('[data-en]');
    for (var i = 0; i < nodes.length; i++) {
      var el = nodes[i];
      el.textContent = (lang === 'ne' && el.getAttribute('data-ne')) || el.getAttribute('data-en');
    }
    var btns = document.querySelectorAll('.lang-btn');
    for (var j = 0; j < btns.length; j++) btns[j].classList.toggle('active', btns[j].getAttribute('data-lang') === lang);
    document.title = (lang === 'ne' ? 'रसिद ' : 'Receipt ') + "{{NO}} - Namaste Buddha";
    try { localStorage.setItem('nb_receipt_lang', lang); } catch (e) {}
  }
  var btns = document.querySelectorAll('.lang-btn');
  for (var k = 0; k < btns.length; k++) btns[k].addEventListener('click', function(){ apply(this.getAttribute('data-lang')); });
  apply(initial);
})();
</script>
</body></html>"""
    page = (page.replace("{{TABLE}}", table)
                .replace("{{ISSUED}}", issued_row)
                .replace("{{TOKEN}}", safe(token))
                .replace("{{PNG}}", safe(png_url))
                .replace("{{JPG}}", safe(jpg_url))
                .replace("{{JPGNE}}", safe(jpg_ne_url))
                .replace("{{PDF}}", safe(pdf_url))
                .replace("{{PDFNE}}", safe(pdf_ne_url))
                .replace("{{QR}}", safe(qr_url))
                .replace("{{ADMISSION}}", admission_btn)
                .replace("{{NO}}", safe(display_number(receipt.get("receipt_no"))))
                .replace("{{LANG}}", "ne" if lang == "ne" else "en")
                .replace("{{BUSINESS}}", safe(BUSINESS_NAME))
                .replace("{{LOGO}}", logo_html))
    return HTMLResponse(content=page, headers=_SECURITY_HEADERS)


@app.get("/receipts/{token}/image.png")
def receipt_image(token: str):
    return _receipt_file_response(token, kind="image")


@app.get("/receipts/{token}/qr.png")
def receipt_qr(token: str, download: int = 0):
    receipt = get_receipt_by_token(token)
    if not receipt:
        raise HTTPException(status_code=404, detail="Receipt not found")
    payload = get_receipt_qr_payload(receipt)
    headers = dict(_SECURITY_HEADERS)
    headers["Cache-Control"] = "public, max-age=300"
    if download:
        qr_label = display_filename("QR", receipt.get("receipt_no") or token,
                                    "", "png").rsplit(".", 1)[0]
        headers["Content-Disposition"] = f'attachment; filename="{qr_label}"'
    return Response(content=_qr_png(payload), media_type="image/png", headers=headers)


@app.get("/receipts/{token}/download.png")
def receipt_image_download(token: str):
    return _receipt_file_response(token, kind="image", attachment=True)


def _browser_executable():
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for path in candidates:
        if os.path.exists(path):
            return path
    return ""


def _translated_receipt_bytes(token, lang, kind, request):
    """Render the public HTML receipt to a real PDF/JPG in the requested language.

    A local Chromium/Edge browser is used only for this user-initiated download.
    The browser output is kept in a temporary directory and removed immediately.
    If no browser is available the caller falls back to the stored English image.
    """
    exe = _browser_executable()
    if not exe:
        return None
    port = int(getattr(getattr(request, "url", None), "port", 0) or 8787)
    url = f"http://127.0.0.1:{port}/receipts/{token}?lang={'ne' if lang == 'ne' else 'en'}"
    tmp = tempfile.mkdtemp(prefix="nb_receipt_", dir=tempfile.gettempdir())
    try:
        ext = "pdf" if kind == "pdf" else "jpg"
        target = os.path.join(tmp, f"receipt.{ext}")
        args = [
            exe, "--headless=new", "--disable-gpu", "--no-sandbox",
            "--disable-dev-shm-usage", "--disable-extensions", "--hide-scrollbars",
            f"--user-data-dir={os.path.join(tmp, 'profile')}",
            "--virtual-time-budget=3000",
        ]
        if kind == "pdf":
            args += ["--no-pdf-header-footer", f"--print-to-pdf={target}"]
        else:
            args += [f"--screenshot={target}", "--window-size=900,1500"]
        args.append(url)
        subprocess.run(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=35, check=False)
        if os.path.exists(target) and os.path.getsize(target) > 1000:
            with open(target, "rb") as handle:
                return handle.read()
    except Exception:
        return None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return None


def _receipt_jpg_bytes(token):
    """Convert the stored receipt PNG to a real JPG without changing the original."""
    receipt = get_receipt_by_token(token)
    if not receipt:
        raise HTTPException(status_code=404, detail="Receipt not found")
    path = ensure_receipt_artifact(receipt, "png")
    if not path:
        raise HTTPException(status_code=404, detail="Receipt file not found")
    buf = io.BytesIO()
    with Image.open(path) as img:
        img.convert("RGB").save(buf, format="JPEG", quality=92, optimize=True)
    return buf.getvalue()


def _receipt_file_response(token: str, kind="image", attachment=False, lang="en", request=None):
    receipt = get_receipt_by_token(token)
    if not receipt:
        raise HTTPException(status_code=404, detail="Receipt not found")
    lang = "ne" if str(lang).lower() == "ne" else "en"
    student_name = ""
    try:
        conn = get_db()
        try:
            row = conn.execute("SELECT name FROM students WHERE id=?", (receipt.get("student_id"),)).fetchone()
            if row:
                student_name = re.sub(r"[^0-9A-Za-z_-]+", "_", str(row["name"] or "")).strip("_")[:40]
        finally:
            conn.close()
    except Exception:
        student_name = ""
    label = display_number(receipt.get("receipt_no") or token)
    ext = "png" if kind == "image" else ("jpg" if kind == "jpg" else "pdf")
    base = display_filename("Receipt", label, student_name, ext).rsplit(".", 1)[0]
    lang_tag = "-ne" if lang == "ne" else ""
    if kind == "image":
        media_type = "image/png"
        filename = base + lang_tag + ".png"
    elif kind == "jpg":
        media_type = "image/jpeg"
        filename = base + lang_tag + ".jpg"
    else:
        media_type = "application/pdf"
        filename = base + lang_tag + ".pdf"
    headers = dict(_SECURITY_HEADERS)
    headers["Content-Disposition"] = f'{"attachment" if attachment else "inline"}; filename="{filename}"'
    if media_type in ("application/pdf", "image/jpeg"):
        headers["X-Frame-Options"] = "SAMEORIGIN"

    # Nepali downloads are rendered from the language-aware public page so the
    # labels are genuinely translated, not just renamed English files.
    if lang == "ne" and request is not None:
        translated = _translated_receipt_bytes(token, "ne", "pdf" if kind == "pdf" else "jpg", request)
        if translated:
            return Response(content=translated, media_type=media_type, headers=headers)
        headers["X-Receipt-Language"] = "en-fallback"

    if kind == "jpg":
        content = _receipt_jpg_bytes(token)
        return Response(content=content, media_type=media_type, headers=headers)
    # A stored absolute path may point at an old install drive, and the file may
    # have been deleted entirely. Resolve it first, then re-render from the
    # stored receipt/payment data with the normal renderer when it is absent.
    artifact_kind = "png" if kind == "image" else "pdf"
    path = ensure_receipt_artifact(receipt, artifact_kind)
    if not path:
        raise HTTPException(status_code=404, detail="Receipt file not found")
    return FileResponse(path, media_type=media_type, headers=headers)


@app.get("/receipts/{token}/view.jpg")
def receipt_jpg_view(request: Request, token: str, lang: str = "en", download: int = 0):
    """Inline JPG for the in-app viewer; ?download=1 still saves the file."""
    return _receipt_file_response(token, kind="jpg", attachment=bool(download), lang=lang, request=request)


@app.get("/receipts/{token}/download.jpg")
def receipt_jpg_download(request: Request, token: str, lang: str = "en"):
    return _receipt_file_response(token, kind="jpg", attachment=True, lang=lang, request=request)


@app.get("/receipts/{token}/view.pdf")
def receipt_pdf_view(request: Request, token: str, lang: str = "en", download: int = 0):
    """Inline PDF for the in-app viewer; ?download=1 still saves the file."""
    return _receipt_file_response(token, kind="pdf", attachment=bool(download), lang=lang, request=request)


@app.get("/receipts/{token}/download.pdf")
def receipt_pdf(request: Request, token: str, lang: str = "en"):
    return _receipt_file_response(token, kind="pdf", attachment=True, lang=lang, request=request)


@app.get("/admissions/{token}/qr.png")
def admission_qr(token: str):
    conn = get_db()
    try:
        row = conn.execute("SELECT id FROM admission_forms WHERE token=?", (token,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Admission form not found")
    finally:
        conn.close()
    url = f"{receipt_base_url().rstrip('/')}/admissions/{token}"
    headers = dict(_SECURITY_HEADERS)
    headers["Cache-Control"] = "public, max-age=300"
    return Response(content=_qr_png(url), media_type="image/png", headers=headers)


_PUBLIC_ADMISSION_FIELDS = (
    "father_name", "mother_name", "phone", "email", "address", "temporary_address",
    "guardian", "emergency_contact", "dob", "blood_group", "citizenship",
    "license_category", "medical_notes",
)
_PUBLIC_ADMISSION_LENGTHS = {
    "father_name": 100, "mother_name": 100, "phone": 10, "email": 160,
    "address": 200, "temporary_address": 200, "guardian": 120,
    "emergency_contact": 10, "dob": 10, "blood_group": 10,
    "citizenship": 40, "license_category": 60, "medical_notes": 300,
}


def _public_admission_row(conn, token: str):
    token = str(token or "").strip()
    if not 16 <= len(token) <= 200:
        return None
    return conn.execute(
        """SELECT a.id AS form_id, a.student_id, a.form_no, a.token, a.data_json,
                  s.name, s.admission_no, s.phone, s.email, s.address, s.temporary_address,
                  s.father_name, s.mother_name, s.guardian, s.emergency_contact, s.dob,
                  s.blood_group, s.citizenship, s.license_category, s.medical_notes,
                  s.package_name, s.admission_date, s.status, s.admission_amount,
                  s.discount_amount, s.final_amount, s.advance_amount,
                  s.custom_bill_no, s.issued_by
           FROM admission_forms a JOIN students s ON s.id=a.student_id
           WHERE a.token=?""",
        (token,),
    ).fetchone()


@app.get("/api/public/admissions/{token}")
def public_admission_data(token: str, response: Response):
    response.headers.update(_SECURITY_HEADERS)
    conn = get_db()
    try:
        row = _public_admission_row(conn, token)
        if not row:
            raise HTTPException(status_code=404, detail="Admission form not found")
        result = dict(row)
        result.pop("data_json", None)
        return result
    finally:
        conn.close()


@app.patch("/api/public/admissions/{token}")
def public_admission_update(token: str, payload: PublicAdmissionUpdateRequest, response: Response):
    response.headers.update(_SECURITY_HEADERS)
    updates = payload.model_dump(exclude_unset=True)
    if not updates:
        raise HTTPException(status_code=400, detail="No fields to update")
    cleaned = {}
    for field, value in updates.items():
        if value is None:
            value = ""
        text = str(value).strip()
        if field in ("phone", "emergency_contact") and text:
            if re.search(r"[^0-9\s()+.-]", text):
                raise HTTPException(status_code=400, detail=f"{field.replace('_', ' ').title()} must contain digits only")
            text = _normalize_phone(text, field.replace("_", " ").title())
        limit = _PUBLIC_ADMISSION_LENGTHS[field]
        if len(text) > limit:
            raise HTTPException(status_code=400, detail=f"{field.replace('_', ' ').title()} is too long")
        cleaned[field] = text
    if cleaned.get("dob"):
        try:
            birth_date = datetime.date.fromisoformat(cleaned["dob"])
        except ValueError:
            raise HTTPException(status_code=400, detail="Date of birth must be YYYY-MM-DD")
        if birth_date > datetime.date.today():
            raise HTTPException(status_code=400, detail="Date of birth cannot be in the future")
        cleaned["dob"] = birth_date.isoformat()
    if cleaned.get("email") and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", cleaned["email"]):
        raise HTTPException(status_code=400, detail="Enter a valid email address")
    now = _iso_now()
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = _public_admission_row(conn, token)
        if not row:
            raise HTTPException(status_code=404, detail="Admission form not found")
        assignments = ", ".join(f"{field}=?" for field in cleaned)
        values = list(cleaned.values())
        conn.execute(
            f"UPDATE students SET {assignments}, updated_at=?, version=COALESCE(version,1)+1 WHERE id=?",
            (*values, now, row["student_id"]),
        )
        try:
            stored = json.loads(row["data_json"] or "{}")
            if not isinstance(stored, dict):
                stored = {}
        except (TypeError, ValueError):
            stored = {}
        stored.update(cleaned)
        stored["public_updated_at"] = now
        conn.execute(
            "UPDATE admission_forms SET data_json=?, updated_at=? WHERE id=?",
            (json.dumps(stored, ensure_ascii=False), now, row["form_id"]),
        )
        conn.commit()
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        conn.close()
    record_audit("Public admission form", "Updated contact details", f"student_id={row['student_id']}")
    return {"status": "ok", "student_id": row["student_id"], "form_no": row["form_no"],
            "updated_at": now, "fields": cleaned}


@app.get("/admissions/{token}/photo")
def admission_photo(token: str):
    """Token-gated student photo for the public digital admission page.

    Only the unguessable form token grants access, and the stored path must
    resolve inside the app data folder, so the endpoint cannot leak files.
    """
    conn = get_db()
    try:
        row = conn.execute(
            """SELECT s.photo_path, a.image_path FROM admission_forms a
               LEFT JOIN students s ON s.id=a.student_id WHERE a.token=?""",
            (token,),
        ).fetchone()
    finally:
        conn.close()
    if not row:
        raise HTTPException(status_code=404, detail="Admission form not found")
    rel = (row["photo_path"] or row["image_path"] or "").strip()
    if not rel:
        raise HTTPException(status_code=404, detail="No photo on this form")
    try:
        from database import DB_PATH as _db_path
        base_dir = os.path.realpath(os.path.dirname(_db_path))
    except Exception:
        base_dir = os.path.realpath(os.path.dirname(os.path.abspath(__file__)))
    candidates = [rel] if os.path.isabs(rel) else [
        os.path.join(base_dir, rel),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), rel),
    ]
    for path in candidates:
        real = os.path.realpath(path)
        if not (real == base_dir or real.startswith(base_dir + os.sep)):
            continue
        if os.path.isfile(real):
            media = "image/png" if real.lower().endswith(".png") else "image/jpeg"
            return FileResponse(
                real,
                media_type=media,
                headers={"Cache-Control": "public, max-age=300", "X-Content-Type-Options": "nosniff"},
            )
    raise HTTPException(status_code=404, detail="No photo on this form")


@app.get("/admissions/{token}", response_class=HTMLResponse)
def admission_page(token: str):
    conn = get_db()
    try:
        row = _public_admission_row(conn, token)
        if not row:
            raise HTTPException(status_code=404, detail="Admission form not found")
        form = dict(row)
        photo = conn.execute(
            "SELECT s.photo_path, a.image_path FROM admission_forms a "
            "LEFT JOIN students s ON s.id=a.student_id WHERE a.token=?", (token,)
        ).fetchone()
        form["photo_path"] = photo["photo_path"] if photo else ""
        form["image_path"] = photo["image_path"] if photo else ""
    finally:
        conn.close()
    safe = lambda value: html.escape("" if value is None else str(value))
    rows = [
        ("Form number", form.get("form_no")),
        ("Student", form.get("name")),
        ("Admission number", form.get("admission_no")),
        ("Package", form.get("package_name")),
        ("Bill number", form.get("custom_bill_no")),
        ("Phone", form.get("phone")),
        ("Admission date", form.get("admission_date")),
        ("Amount", form.get("admission_amount")),
        ("Discount amount", form.get("discount_amount")),
        ("Final amount (automatic)", form.get("final_amount")),
        ("Advance amount", form.get("advance_amount")),
        ("Status", form.get("status")),
    ]
    rows.append(("Issued by", (form.get("issued_by") or "").strip() or "Namaste Buddha Driving School"))
    has_photo = bool((form.get("photo_path") or form.get("image_path") or "").strip())
    photo_html = (
        f'<img class="photo" src="/admissions/{safe(token)}/photo" alt="Student photo">'
        if has_photo else ""
    )
    table = "".join(f"<tr><th>{safe(k)}</th><td>{safe(v)}</td></tr>" for k, v in rows[:-1])
    issued_table = "".join(f"<tr><th>{safe(k)}</th><td>{safe(v)}</td></tr>" for k, v in rows[-1:])
    editable = (
        ("Father name", "father_name", "text", 100),
        ("Mother name", "mother_name", "text", 100),
        ("Phone", "phone", "tel", 10),
        ("Email", "email", "email", 160),
        ("Permanent address", "address", "text", 200),
        ("Temporary address", "temporary_address", "text", 200),
        ("Guardian", "guardian", "text", 120),
        ("Emergency contact", "emergency_contact", "tel", 10),
        ("Date of birth", "dob", "date", 10),
        ("Blood group", "blood_group", "text", 10),
        ("Citizenship", "citizenship", "text", 40),
        ("License category", "license_category", "text", 60),
        ("Medical information", "medical_notes", "text", 300),
    )
    controls = []
    for label, key, kind, limit in editable:
        value = safe(form.get(key))
        input_type = f' type="{kind}"'
        pattern = ' pattern="[0-9]{10}" inputmode="numeric"' if key in ("phone", "emergency_contact") else ""
        controls.append(
            f'<label class="edit-field"><span>{safe(label)}</span>'
            f'<input name="{key}"{input_type} maxlength="{limit}"{pattern} value="{value}"></label>'
        )
    edit_form = "".join(controls)
    endpoint = json.dumps("/api/public/admissions/" + token).replace("<", "\\u003c")
    page = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow"><title>Admission {safe(form.get('form_no'))} - Namaste Buddha</title>
<style>body{{margin:0;background:#f0f2f5;font-family:'Segoe UI',Arial,sans-serif;color:#1a1a2e}}
.header{{background:#12224a;color:#fff;padding:22px 28px;border-bottom:5px solid #d9252a}}
.wrap{{max-width:780px;margin:28px auto;padding:0 16px}}.card{{background:#fff;border-radius:10px;padding:26px;box-shadow:0 6px 24px rgba(18,34,74,.12)}}
table{{width:100%;border-collapse:collapse;margin-top:18px}}th,td{{text-align:left;padding:10px 12px;border-bottom:1px solid #e8ebf2}}th{{color:#667085;width:44%}}
.photo{{display:block;width:132px;height:164px;object-fit:cover;border-radius:12px;border:3px solid #fff;box-shadow:0 8px 22px rgba(18,34,74,.25);margin:4px auto 10px}}
.qrbox{{display:flex;gap:16px;align-items:center;margin-top:18px;padding:14px;border:1px solid #e8ebf2;border-radius:10px}}
.qrbox img{{width:132px;height:132px;image-rendering:pixelated}}
.qrbox div{{font-size:13px;color:#667085;line-height:1.6}}
.edit-card{{margin-top:18px;border-top:1px solid #e8ebf2;padding-top:18px}}.edit-grid{{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-top:14px}}
.edit-field{{display:flex;flex-direction:column;gap:6px;font-size:12px;color:#667085}}.edit-field input{{box-sizing:border-box;width:100%;padding:10px;border:1px solid #d0d5dd;border-radius:8px;font:inherit;color:#1a1a2e;background:#fff}}
.edit-field:last-child{{grid-column:1/-1}}.edit-actions{{display:flex;gap:10px;align-items:center;margin-top:16px}}.edit-actions button{{border:0;border-radius:8px;padding:11px 18px;background:#2d7d46;color:#fff;font-weight:600;cursor:pointer}}.edit-actions button:disabled{{opacity:.6;cursor:wait}}#admission-save-status{{font-size:13px;color:#667085}}
@media(max-width:560px){{.edit-grid{{grid-template-columns:1fr}}.card{{padding:18px}}}}
@media print{{.edit-card,.qrbox{{display:none}}}}
</style></head><body><div class="header"><h1>NAMASTE BUDDHA</h1><p>Motor Driving Center</p></div>
<div class="wrap"><div class="card"><h2>Admission form verified</h2>{photo_html}<table>{table}</table>
<div class="edit-card"><h3 style="margin:0">Update contact details</h3><p class="small muted" style="margin:6px 0 0">Only contact and profile details can be changed here. Package and payment details remain office-controlled.</p>
<form id="public-admission-form"><div class="edit-grid">{edit_form}</div><div class="edit-actions"><button type="submit" id="admission-save">Save changes</button><span id="admission-save-status" role="status" aria-live="polite"></span></div></form></div>
<div class="qrbox">
<img src="/admissions/{safe(token)}/qr.png" alt="Admission QR">
<div><b>Scan to verify this admission</b><br>Point any phone camera at the QR. It opens this verified admission page on the customer's device, on Wi-Fi or mobile data.<br><small>Form token: {safe(token)}</small></div>
</div>
<table>{issued_table}</table>
</div></div>
<script>
(function(){{
  const form=document.getElementById('public-admission-form');
  const button=document.getElementById('admission-save');
  const status=document.getElementById('admission-save-status');
  form.addEventListener('submit',async function(event){{
    event.preventDefault();
    button.disabled=true; status.textContent='Saving…';
    try {{
      const payload=Object.fromEntries(new FormData(form).entries());
      const response=await fetch({endpoint},{{method:'PATCH',headers:{{'Content-Type':'application/json'}},body:JSON.stringify(payload)}});
      const result=await response.json().catch(function(){{return {{}};}});
      if(!response.ok) throw new Error(result.detail||'Could not save changes');
      status.textContent='Saved. Refreshing…';
      window.location.reload();
    }} catch(error) {{
      status.textContent=error.message||'Could not save changes';
      button.disabled=false;
    }}
  }});
}})();
</script></body></html>"""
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
        # log_config=None skips uvicorn's dictConfig call. The frozen build
        # cannot resolve uvicorn's "default" formatter factory reliably, and
        # the desktop UI does not need uvicorn's console logging anyway.
        config = uvicorn.Config(app, host=self.host, port=self.port,
                                log_level="warning", access_log=False,
                                log_config=None)
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self._run, name="receipt-server", daemon=True)
        self.thread.start()
        # uvicorn sets `started` only after the socket is bound. Wait for it so
        # a bind failure is reported instead of being logged as a success.
        deadline = time.monotonic() + 5.0
        while not self.server.started and self.error is None and time.monotonic() < deadline:
            time.sleep(0.05)
        if self.error:
            raise RuntimeError(f"Receipt server failed to start: {self.error}")
        if not self.server.started:
            raise RuntimeError(
                f"Receipt server did not bind {self.host}:{self.port} within 5s")
        return self

    def _run(self):
        try:
            self.server.run()
        except Exception as exc:  # port in use, missing socket permission, etc.
            self.error = str(exc)

    @property
    def url(self):
        return f"http://{self.host}:{self.port}"


_live_sync_started = False
_live_sync_status_lock = threading.Lock()
_live_sync_status = {
    "status": "DISABLED",
    "attempts": 0,
    "last_attempt_at": "",
    "last_success_at": "",
    "last_error": "",
    "retry_in_seconds": 0,
    "remote_confirmation": "",
    "outbox_watermark": 0,
    "last_acknowledged": 0,
    "updated_at": "",
}


def _set_live_sync_status(**updates):
    updates["updated_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    with _live_sync_status_lock:
        _live_sync_status.update(updates)


def get_live_cloud_sync_status():
    """Return credential-free rolling snapshot telemetry."""
    with _live_sync_status_lock:
        return dict(_live_sync_status)


def _public_live_cloud_sync_status():
    status = get_live_cloud_sync_status()
    keys = (
        "status", "attempts", "last_attempt_at", "last_success_at", "last_error",
        "retry_in_seconds", "remote_confirmation", "outbox_watermark",
        "last_acknowledged", "updated_at",
    )
    return {key: status.get(key) for key in keys}


def _sqlite_change_signature(db_path):
    """Detect both checkpointed DB changes and commits still living in the WAL."""
    signature = []
    for suffix in ("", "-wal"):
        try:
            stat = os.stat(db_path + suffix)
        except FileNotFoundError:
            signature.append(None)
        else:
            signature.append((stat.st_mtime_ns, stat.st_size))
    return tuple(signature)


def _file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _snapshot_outbox_watermark(snapshot_path):
    conn = sqlite3.connect(f"file:{snapshot_path}?mode=ro", uri=True, timeout=15)
    try:
        return int(conn.execute("SELECT COALESCE(MAX(id), 0) FROM sync_outbox").fetchone()[0])
    finally:
        conn.close()


def _acknowledge_live_snapshot_outbox(db_path, watermark):
    """Acknowledge only rows proven to be inside the confirmed remote snapshot."""
    conn = sqlite3.connect(db_path, timeout=15)
    try:
        with conn:
            cursor = conn.execute(
                "UPDATE sync_outbox SET synced=1,"
                " acknowledged_at=COALESCE(acknowledged_at, datetime('now'))"
                " WHERE synced=0 AND id<=?",
                (int(watermark),),
            )
        return cursor.rowcount
    finally:
        conn.close()


def _live_cloud_sync_tick(folder, state, db_path=None):
    """Run one testable snapshot/verification cycle and retain pending work on failure."""
    db_path = db_path or DB_PATH
    destination = os.path.join(folder, "namaste_buddha_live.db")
    # Desktop and phone server both run this loop; a shared temp name made
    # them overwrite each other's snapshot mid-write.
    temp = "%s.%d.tmp" % (destination, os.getpid())
    try:
        signature = _sqlite_change_signature(db_path)
        if signature != state.get("last_signature"):
            try:
                backup_database(destination=temp, tag="live")
                ok, message = validate_database(temp)
                if not ok:
                    raise RuntimeError(f"Live cloud copy failed verification: {message}")
                expected_sha256 = _file_sha256(temp)
                watermark = _snapshot_outbox_watermark(temp)
                os.replace(temp, destination)
            finally:
                try:
                    os.remove(temp)
                except OSError:
                    pass
            state["last_signature"] = signature
            state["pending"] = {"sha256": expected_sha256, "outbox_id": watermark}
            state["attempts"] = 0
            state["next_retry_at"] = 0.0
            _set_live_sync_status(
                status="SNAPSHOT_UPDATED", attempts=0, last_error="", retry_in_seconds=0,
                remote_confirmation="", outbox_watermark=watermark,
            )

        pending = state.get("pending")
        if not pending:
            return get_live_cloud_sync_status()
        now = time.monotonic()
        if now < float(state.get("next_retry_at") or 0):
            _set_live_sync_status(retry_in_seconds=round(float(state["next_retry_at"]) - now, 1))
            return get_live_cloud_sync_status()

        attempts = int(state.get("attempts") or 0) + 1
        attempted_at = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
        _set_live_sync_status(
            status="VERIFYING", attempts=attempts, last_attempt_at=attempted_at,
            last_error="", retry_in_seconds=0,
        )
        from cloud_backup import verify_onedrive_snapshot
        remote = verify_onedrive_snapshot(folder, pending["sha256"])
        remote = remote if isinstance(remote, dict) else {}
        if remote.get("sha256") == pending["sha256"]:
            confirmation = "sha256"
        elif remote.get("version"):
            confirmation = "version"
        else:
            # A concurrent rolling-file writer may have replaced our local
            # snapshot. Force a fresh snapshot instead of retrying stale bytes.
            state["last_signature"] = None
            raise RuntimeError("OneDrive did not confirm the rolling snapshot with a content hash or item version.")

        acknowledged = _acknowledge_live_snapshot_outbox(db_path, pending["outbox_id"])
        state["pending"] = None
        state["next_retry_at"] = 0.0
        _set_live_sync_status(
            status="SYNCHRONIZED", attempts=attempts, last_error="", retry_in_seconds=0,
            last_success_at=attempted_at, remote_confirmation=confirmation,
            last_acknowledged=acknowledged,
        )
        return get_live_cloud_sync_status()
    except Exception as exc:
        try:
            from cloud_backup import RemoteSnapshotMismatch, _safe_cloud_error
            if isinstance(exc, RemoteSnapshotMismatch):
                state["last_signature"] = None
            message = _safe_cloud_error(exc)
        except Exception:
            message = type(exc).__name__
        attempts = int(state.get("attempts") or 0) + 1
        state["attempts"] = attempts
        delay = min(300.0, 5.0 * (2 ** min(attempts - 1, 6)))
        state["next_retry_at"] = time.monotonic() + delay
        _set_live_sync_status(
            status="RETRY_SCHEDULED", attempts=attempts,
            last_attempt_at=datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            last_error=message, retry_in_seconds=delay,
        )
        return get_live_cloud_sync_status()


def _start_live_cloud_sync(interval=60):
    """Keep the OneDrive live snapshot current and acknowledge only confirmed rows.

    The frozen desktop build only wrote the snapshot once at startup, so the
    phone server (which runs from source) refreshes it whenever the DB or WAL
    changes. Local replacement remains immediate; outbox acknowledgement waits
    for OneDrive to return the exact snapshot bytes.
    """
    global _live_sync_started
    if _live_sync_started:
        return
    _live_sync_started = True
    try:
        from cloud_backup import _load_config
        folder = (_load_config() or {}).get("folder", "")
    except Exception:
        folder = ""
    if not folder or not os.path.isdir(folder):
        _set_live_sync_status(status="DISABLED", last_error="Cloud backup folder is not configured.")
        return

    state = {"last_signature": None, "pending": None, "attempts": 0, "next_retry_at": 0.0}
    _set_live_sync_status(status="IDLE", attempts=0, last_error="", retry_in_seconds=0)

    def loop():
        while True:
            _live_cloud_sync_tick(folder, state)
            delay = max(1, int(interval))
            next_retry = float(state.get("next_retry_at") or 0)
            if next_retry:
                delay = min(delay, max(1, next_retry - time.monotonic()))
            time.sleep(delay)

    threading.Thread(target=loop, name="live-cloud-sync", daemon=True).start()


def start_receipt_server(host="127.0.0.1", port=8787):
    try:
        from database import init_db
        init_db()
        initialize_relay(is_admin=_is_admin)
        start_relay_runtime(store=get_relay_store(_is_admin))
        _start_live_cloud_sync()
    except Exception:
        # Local receipts and the mobile API must stay available even when
        # cloud relay/sync initialization is unavailable.
        logging.getLogger("namaste.relay").exception(
            "Cloud relay startup failed; starting local service only")
    return ReceiptServer(host=host, port=port).start()


# ----------------------------------------------------------------------------
# Mobile ERP API additions (authenticated, bearer token required)
# ----------------------------------------------------------------------------


def _record_audit_api(username, action, details=""):
    try:
        record_audit(username, action, details)
    except Exception:
        pass


from pydantic import BaseModel as _BM


class ExpenseCreateRequest(_BM):
    category: str
    amount: float
    date: str | None = None
    description: str = ""
    vendor: str = ""
    method: str = "Cash"


class AttendanceCreateRequest(_BM):
    student_id: int
    course_id: int | None = None
    date: str | None = None
    status: str = "Present"
    check_in: str | None = None
    check_out: str | None = None
    notes: str = ""


class SchedulingCreateRequest(_BM):
    student_id: int | None = None
    instructor_id: int | None = None
    vehicle_id: int | None = None
    date: str | None = None
    time: str = ""
    type: str = "Driving"
    status: str = "Scheduled"
    notes: str = ""


class LicenseTestCreateRequest(_BM):
    student_id: int
    test_type: str = ""
    date: str | None = None
    result: str = "Pending"
    score: float | None = None
    notes: str = ""


class CertificateCreateRequest(_BM):
    student_id: int
    type: str = ""
    issue_date: str | None = None
    cert_no: str = ""


class InstructorCreateRequest(_BM):
    name: str
    license_no: str = ""
    phone: str = ""
    salary: float | None = None
    email: str = ""
    status: str = "Active"


class VehicleCreateRequest(_BM):
    reg_no: str
    type: str = ""
    model: str = ""
    insurance_date: str | None = None
    fitness_date: str | None = None
    status: str = "Available"
    notes: str = ""


class EmployeeCreateRequest(_BM):
    name: str
    role: str = ""
    phone: str = ""
    salary: float | None = None
    join_date: str | None = None
    status: str = "Active"


class InventoryCreateRequest(_BM):
    item: str
    category: str = ""
    quantity: int = 0
    unit_price: float | None = None
    supplier: str = ""
    min_stock: int = 0


@app.post("/api/expenses", status_code=201)
def api_create_expense(payload: ExpenseCreateRequest, user=Depends(_current_user)):
    category = (payload.category or "").strip()
    if not category:
        raise HTTPException(status_code=400, detail="Category is required")
    try:
        amount = float(payload.amount)
    except Exception:
        raise HTTPException(status_code=400, detail="Amount must be a number")
    if amount <= 0:
        raise HTTPException(status_code=400, detail="Amount must be greater than zero")
    date_value = payload.date or datetime.date.today().isoformat()
    issued_by = user.get("full_name") or user["username"]
    conn = get_db()
    try:
        cur = conn.execute(
            """INSERT INTO expenses(category, amount, date, description, vendor, method, status, issued_by)
               VALUES(?,?,?,?,?,?, 'Posted', ?)""",
            (category, amount, date_value, payload.description.strip(),
             payload.vendor.strip(), payload.method.strip() or "Cash", issued_by),
        )
        conn.commit()
        record_audit(user["username"], "Recorded expense via API", f"{category} Rs. {amount}")
        return {"id": cur.lastrowid, "category": category, "amount": amount, "date": date_value}
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        conn.close()


class IncomeCreateRequest(_BM):
    category: str
    amount: float
    date: str | None = None
    description: str = ""
    source: str = ""
    method: str = "Cash"


@app.post("/api/incomes", status_code=201)
def api_create_income(payload: IncomeCreateRequest, user=Depends(_current_user)):
    category = (payload.category or "").strip()
    if not category:
        raise HTTPException(status_code=400, detail="Category is required")
    try:
        amount = float(payload.amount)
    except Exception:
        raise HTTPException(status_code=400, detail="Amount must be a number")
    if amount <= 0:
        raise HTTPException(status_code=400, detail="Amount must be greater than zero")
    date_value = payload.date or datetime.date.today().isoformat()
    issued_by = user.get("full_name") or user["username"]
    conn = get_db()
    try:
        cur = conn.execute(
            """INSERT INTO incomes(category, amount, date, description, source, method, status, issued_by)
               VALUES(?,?,?,?,?,?, 'Posted', ?)""",
            (category, amount, date_value, payload.description.strip(),
             payload.source.strip(), payload.method.strip() or "Cash", issued_by),
        )
        conn.commit()
        record_audit(user["username"], "Recorded income via API", f"{category} Rs. {amount}")
        return {"id": cur.lastrowid, "category": category, "amount": amount, "date": date_value}
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        conn.close()


@app.post("/api/attendance", status_code=201)
def api_create_attendance(payload: AttendanceCreateRequest, user=Depends(_current_user)):
    date_value = payload.date or datetime.date.today().isoformat()
    issued_by = user.get("full_name") or user["username"]
    conn = get_db()
    try:
        student = conn.execute("SELECT id FROM students WHERE id=?", (payload.student_id,)).fetchone()
        if not student:
            raise HTTPException(status_code=404, detail="Student not found")
        cur = conn.execute(
            """INSERT INTO daily_attendance(student_id, course_id, date, status, check_in, check_out, notes, issued_by)
               VALUES(?,?,?,?,?,?,?,?)""",
            (payload.student_id, payload.course_id, date_value,
             (payload.status or "Present").strip() or "Present",
             payload.check_in, payload.check_out, payload.notes or "", issued_by),
        )
        conn.commit()
        record_audit(user["username"], "Marked attendance via API", str(payload.student_id))
        return {"id": cur.lastrowid, "student_id": payload.student_id, "date": date_value}
    except HTTPException:
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        conn.close()


@app.post("/api/scheduling", status_code=201)
def api_create_scheduling(payload: SchedulingCreateRequest, user=Depends(_current_user)):
    date_value = payload.date or datetime.date.today().isoformat()
    issued_by = user.get("full_name") or user["username"]
    conn = get_db()
    try:
        cur = conn.execute(
            """INSERT INTO scheduling(student_id, instructor_id, vehicle_id, date, time, type, status, notes, issued_by)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            (payload.student_id, payload.instructor_id, payload.vehicle_id, date_value,
             payload.time.strip(), (payload.type or "Driving").strip() or "Driving",
             (payload.status or "Scheduled").strip() or "Scheduled", payload.notes or "",
             issued_by),
        )
        conn.commit()
        record_audit(user["username"], "Scheduled session via API", date_value)
        return {"id": cur.lastrowid, "date": date_value}
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        conn.close()


@app.post("/api/license_tests", status_code=201)
def api_create_license_test(payload: LicenseTestCreateRequest, user=Depends(_current_user)):
    date_value = payload.date or datetime.date.today().isoformat()
    issued_by = user.get("full_name") or user["username"]
    conn = get_db()
    try:
        student = conn.execute("SELECT id FROM students WHERE id=?", (payload.student_id,)).fetchone()
        if not student:
            raise HTTPException(status_code=404, detail="Student not found")
        cur = conn.execute(
            """INSERT INTO license_tests(student_id, test_type, date, result, score, notes, issued_by)
               VALUES(?,?,?,?,?,?,?)""",
            (payload.student_id, payload.test_type.strip(), date_value,
             (payload.result or "Pending").strip() or "Pending",
             payload.score, payload.notes or "", issued_by),
        )
        conn.commit()
        record_audit(user["username"], "Recorded license test via API", payload.test_type or str(payload.student_id))
        return {"id": cur.lastrowid, "student_id": payload.student_id, "date": date_value}
    except HTTPException:
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        conn.close()


@app.post("/api/certificates", status_code=201)
def api_create_certificate(payload: CertificateCreateRequest, user=Depends(_current_user)):
    issue_date = payload.issue_date or datetime.date.today().isoformat()
    cert_no = (payload.cert_no or "").strip() or ("CERT-" + datetime.datetime.now().strftime("%y%m%d") + "-" + secrets.token_hex(2).upper())
    conn = get_db()
    try:
        student = conn.execute("SELECT id FROM students WHERE id=?", (payload.student_id,)).fetchone()
        if not student:
            raise HTTPException(status_code=404, detail="Student not found")
        cur = conn.execute(
            """INSERT INTO certificates(student_id, type, issue_date, cert_no)
               VALUES(?,?,?,?)""",
            (payload.student_id, payload.type.strip(), issue_date, cert_no),
        )
        conn.commit()
        record_audit(user["username"], "Issued certificate via API", cert_no)
        return {"id": cur.lastrowid, "cert_no": cert_no, "issue_date": issue_date}
    except HTTPException:
        raise
    except Exception as exc:
        conn.rollback()
        if "UNIQUE" in str(exc).upper():
            raise HTTPException(status_code=409, detail="Certificate number already exists")
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        conn.close()


@app.post("/api/instructors", status_code=201)
def api_create_instructor(payload: InstructorCreateRequest, user=Depends(_current_user)):
    name = (payload.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Name is required")
    conn = get_db()
    try:
        cur = conn.execute(
            """INSERT INTO instructors(name, license_no, phone, salary, email, status)
               VALUES(?,?,?,?,?, 'Active')""",
            (name, payload.license_no.strip(), payload.phone.strip(),
             payload.salary, payload.email.strip()),
        )
        conn.commit()
        record_audit(user["username"], "Added instructor via API", name)
        return {"id": cur.lastrowid, "name": name}
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        conn.close()


@app.post("/api/vehicles", status_code=201)
def api_create_vehicle(payload: VehicleCreateRequest, user=Depends(_current_user)):
    reg_no = (payload.reg_no or "").strip().upper()
    if not reg_no:
        raise HTTPException(status_code=400, detail="Registration number is required")
    issued_by = user.get("full_name") or user["username"]
    conn = get_db()
    try:
        cur = conn.execute(
            """INSERT INTO vehicles(reg_no, type, model, insurance_date, fitness_date, status, notes, issued_by)
               VALUES(?,?,?,?,?,?,?,?)""",
            (reg_no, payload.type.strip(), payload.model.strip(),
             payload.insurance_date, payload.fitness_date,
             (payload.status or "Available").strip() or "Available", payload.notes or "",
             issued_by),
        )
        conn.commit()
        record_audit(user["username"], "Added vehicle via API", reg_no)
        return {"id": cur.lastrowid, "reg_no": reg_no}
    except Exception as exc:
        conn.rollback()
        if "UNIQUE" in str(exc).upper():
            raise HTTPException(status_code=409, detail="Vehicle registration number already exists")
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        conn.close()


@app.post("/api/employees", status_code=201)
def api_create_employee(payload: EmployeeCreateRequest, user=Depends(_current_user)):
    name = (payload.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Name is required")
    join_date = payload.join_date or datetime.date.today().isoformat()
    conn = get_db()
    try:
        cur = conn.execute(
            """INSERT INTO employees(name, role, phone, salary, join_date, status)
               VALUES(?,?,?,?,?, 'Active')""",
            (name, payload.role.strip(), payload.phone.strip(), payload.salary, join_date),
        )
        conn.commit()
        record_audit(user["username"], "Added employee via API", name)
        return {"id": cur.lastrowid, "name": name}
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        conn.close()


@app.post("/api/inventory", status_code=201)
def api_create_inventory(payload: InventoryCreateRequest, user=Depends(_current_user)):
    item = (payload.item or "").strip()
    if not item:
        raise HTTPException(status_code=400, detail="Item name is required")
    issued_by = user.get("full_name") or user["username"]
    conn = get_db()
    try:
        cur = conn.execute(
            """INSERT INTO inventory(item, category, quantity, unit_price, supplier, min_stock, issued_by)
               VALUES(?,?,?,?,?,?,?)""",
            (item, payload.category.strip(), int(payload.quantity or 0),
             payload.unit_price, payload.supplier.strip(), int(payload.min_stock or 0),
             issued_by),
        )
        conn.commit()
        record_audit(user["username"], "Added inventory item via API", item)
        return {"id": cur.lastrowid, "item": item}
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        conn.close()


_PWA_MANIFEST = {
    "name": "Namaste Buddha ERP",
    "short_name": "Namaste Buddha",
    "description": BUSINESS_NAME + " - students, accounting, receipts and reports.",
    "start_url": "/mobile",
    "scope": "/",
    "display": "standalone",
    "orientation": "any",
    "background_color": "#0b0b0f",
    "theme_color": "#0b0b0f",
    "lang": "en-NP",
    "icons": [
        {"src": "/logo.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"},
        {"src": "/logo.png", "sizes": "any", "type": "image/png", "purpose": "any"},
    ],
}


@app.get("/pwa/manifest.webmanifest")
def pwa_manifest():
    return Response(content=json.dumps(_PWA_MANIFEST, ensure_ascii=False),
                    media_type="application/manifest+json",
                    headers={"Cache-Control": "public, max-age=3600",
                             "X-Content-Type-Options": "nosniff"})


@app.get("/sw.js")
def pwa_service_worker():
    """Offline app shell for Android WebView/PWA/iOS. API responses are never cached:
    the server stays the source of truth. The /mobile shell is network-first with a
    cached fallback so the app can open offline; writes use the device outbox."""
    script = """
const CACHE = 'namaste-shell-v4';
const STATIC = ['/logo.png', '/pdfjs/pdf.min.js', '/pdfjs/pdf.worker.min.js'];
const SHELL = new Set(['/mobile', '/pwa/manifest.webmanifest', '/']);
self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(STATIC.concat(['/mobile'])))
    .then(() => self.skipWaiting()));
});
self.addEventListener('activate', (e) => {
  e.waitUntil(caches.keys().then((keys) => Promise.all(
    keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))
  )).then(() => self.clients.claim()));
});
self.addEventListener('fetch', (e) => {
  const req = e.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== location.origin) return;
  if (url.pathname.startsWith('/api/') || url.pathname === '/sw.js') return;
  if (STATIC.includes(url.pathname)) {
    e.respondWith(caches.match(req).then((hit) => hit || fetch(req)));
    return;
  }
  if (SHELL.has(url.pathname)) {
    const shellKey = url.origin + url.pathname;
    e.respondWith(fetch(req).then((res) => {
      if (res && res.ok) { const copy = res.clone(); caches.open(CACHE).then((c) => c.put(shellKey, copy)); }
      return res;
    }).catch(() => caches.match(shellKey).then((hit) => hit || Response.error())));
  }
});
"""
    return Response(content=script, media_type="application/javascript",
                    headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/",
                             "X-Content-Type-Options": "nosniff"})


@app.get("/pwa/ios", response_class=HTMLResponse)
def pwa_ios_instructions():
    return HTMLResponse("""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<meta name="apple-mobile-web-app-capable" content="yes"/>
<link rel="manifest" href="/pwa/manifest.webmanifest"/>
<link rel="apple-touch-icon" href="/logo.png"/>
<title>Install Namaste Buddha on iPhone</title>
<style>body{font-family:-apple-system,Segoe UI,Roboto,sans-serif;background:#0b0b0f;color:#f5f5f7;margin:0;padding:24px;line-height:1.6}
main{max-width:640px;margin:auto}h1{color:#fbbf24}li{margin:10px 0}a{color:#38bdf8}.card{background:#15151c;border:1px solid #26262e;border-radius:18px;padding:18px;margin:16px 0}</style>
</head><body><main><h1>Namaste Buddha on iPhone / iPad</h1>
<div class="card"><b>Install from Safari (no App Store build required)</b>
<ol><li>Open this page in <b>Safari</b> on the iPhone.</li>
<li>Tap the <b>Share</b> button (square with an arrow up).</li>
<li>Choose <b>Add to Home Screen</b>.</li>
<li>Confirm the name <b>Namaste Buddha</b> and tap <b>Add</b>.</li>
<li>Open the home-screen icon — it runs full screen like an app.</li></ol></div>
<div class="card"><b>Sign in</b><p>Use the same ERP username and password as the desktop software. The app connects to the same server and database; no separate mobile data is created.</p>
<p><a href="/mobile">Open the mobile ERP →</a></p></div>
<p class="card">A native App Store IPA needs macOS, Xcode, an Apple Developer account and signing certificates. This installed web app is the iOS-ready delivery available from this server today.</p>
</main></body></html>""", headers=_SECURITY_HEADERS)


@app.get("/mobile", response_class=HTMLResponse)
@app.get("/dashboard", response_class=HTMLResponse)
def mobile_app():
    candidates = []
    try:
        from database import DB_PATH as _db_path
        candidates.append(os.path.join(os.path.dirname(_db_path), "mobile.html"))
    except Exception:
        pass
    candidates.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "mobile.html"))
    html = None
    for path in candidates:
        try:
            with open(path, "r", encoding="utf-8") as handle:
                html = handle.read()
            break
        except FileNotFoundError:
            continue
    if html is None:
        raise HTTPException(status_code=404, detail="Mobile application is not installed on this server.")
    headers = dict(_SECURITY_HEADERS)
    headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    return HTMLResponse(content=html, headers=headers)


@app.get("/api/receipts/by-payment/{payment_id}")
def api_receipt_by_payment(payment_id: int, user=Depends(_current_user)):
    conn = get_db()
    try:
        row = conn.execute(
            """SELECT receipt_no, token, file_path, pdf_path, amount_minor, created_at, payment_id, student_id
               FROM receipts WHERE payment_id=? ORDER BY id DESC LIMIT 1""",
            (payment_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="No receipt generated for this payment yet.")
        return {
            "receipt_no": row["receipt_no"],
            "token": row["token"],
            "image_url": f"/receipts/{row['token']}/image.png",
            "pdf_url": f"/receipts/{row['token']}/view.pdf",
            "page_url": f"/receipts/{row['token']}",
            "amount": (row["amount_minor"] or 0) / 100,
            "created_at": row["created_at"],
        }
    finally:
        conn.close()


def _xlsx_col(n):
    letters = ""
    n += 1
    while n:
        n, rem = divmod(n - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


def _xlsx_sheet_name(name, used):
    base = re.sub(r"[\[\]:*?/\\]", "_", str(name or "Sheet")).strip()[:31] or "Sheet"
    candidate, i = base, 2
    while candidate.lower() in used:
        suffix = f"_{i}"
        candidate = base[:31 - len(suffix)] + suffix
        i += 1
    used.add(candidate.lower())
    return candidate


def _xlsx_cell(value, ref):
    from xml.sax.saxutils import escape as xml_escape
    if isinstance(value, bool):
        value = "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f'<c r="{ref}"><v>{value}</v></c>'
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", " ", str(value if value is not None else ""))
    return f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">{xml_escape(text)}</t></is></c>'


def _xlsx_bytes(sheets):
    """Build a real .xlsx workbook with the Python standard library only."""
    import zipfile
    from xml.sax.saxutils import escape as xml_escape

    used = set()
    names = list((sheets or {}).keys()) or ["Sheet"]
    parts = {}

    types = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">',
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
        '<Default Extension="xml" ContentType="application/xml"/>',
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>',
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>',
    ]
    wb_sheets, wb_rels = [], [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">',
    ]
    style_rid = len(names) + 1

    for index, source_name in enumerate(names, 1):
        types.append(f'<Override PartName="/xl/worksheets/sheet{index}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>')
        safe_name = _xlsx_sheet_name(source_name, used)
        wb_sheets.append(f'<sheet name="{xml_escape(safe_name)}" sheetId="{index}" r:id="rId{index}"/>')
        wb_rels.append(f'<Relationship Id="rId{index}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{index}.xml"/>')
        rows = (sheets.get(source_name) or [])
        body = []
        for r_index, row in enumerate(rows, 1):
            cells = []
            for c_index, value in enumerate(row):
                cells.append(_xlsx_cell(value, _xlsx_col(c_index) + str(r_index)))
            body.append(f'<row r="{r_index}">' + "".join(cells) + '</row>')
        parts[f"xl/worksheets/sheet{index}.xml"] = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<sheetData>' + "".join(body) + '</sheetData></worksheet>'
        )

    types.append('</Types>')
    wb_rels.append(f'<Relationship Id="rId{style_rid}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>')
    wb_rels.append('</Relationships>')
    parts["[Content_Types].xml"] = "".join(types)
    parts["_rels/.rels"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        '</Relationships>'
    )
    parts["xl/workbook.xml"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets>' + "".join(wb_sheets) + '</sheets></workbook>'
    )
    parts["xl/_rels/workbook.xml.rels"] = "".join(wb_rels)
    parts["xl/styles.xml"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<fonts count="1"><font><sz val="11"/><name val="Calibri"/></font></fonts>'
        '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>'
        '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/></cellXfs>'
        '</styleSheet>'
    )

    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel, content in parts.items():
            zf.writestr(rel, content)
    return out.getvalue()


def _reports_summary_data():
    conn = get_db()
    try:
        def one(sql, args=()):
            return conn.execute(sql, args).fetchone()[0]
        month_start = datetime.date.today().replace(day=1).isoformat()
        year_start = datetime.date.today().replace(month=1, day=1).isoformat()
        outstanding = conn.execute(
            """SELECT s.id, s.name, s.admission_no, COALESCE(SUM(sc.balance),0) AS balance
               FROM students s JOIN student_courses sc ON sc.student_id=s.id
               WHERE COALESCE(sc.status,'Active')='Active'
               GROUP BY s.id HAVING COALESCE(SUM(sc.balance),0) > 0
               ORDER BY balance DESC LIMIT 10"""
        ).fetchall()
        summary = {
            "today_revenue": one("SELECT COALESCE(SUM(amount),0) FROM payments WHERE date=? AND status='Posted'", (datetime.date.today().isoformat(),)),
            "today_expenses": one("SELECT COALESCE(SUM(amount),0) FROM expenses WHERE date=?", (datetime.date.today().isoformat(),)),
            "month_revenue": one("SELECT COALESCE(SUM(amount),0) FROM payments WHERE date>=? AND status='Posted'", (month_start,)),
            "year_revenue": one("SELECT COALESCE(SUM(amount),0) FROM payments WHERE date>=? AND status='Posted'", (year_start,)),
            "lifetime_revenue": one("SELECT COALESCE(SUM(amount),0) FROM payments WHERE status='Posted'"),
            "lifetime_expenses": one("SELECT COALESCE(SUM(amount),0) FROM expenses"),
            "lifetime_income": one("SELECT COALESCE(SUM(amount),0) FROM incomes"),
            "year_income": one("SELECT COALESCE(SUM(amount),0) FROM incomes WHERE date>=?", (year_start,)),
            "year_expenses": one("SELECT COALESCE(SUM(amount),0) FROM expenses WHERE date>=?", (year_start,)),
            "active_students": one("SELECT COUNT(*) FROM students WHERE status='Active'"),
            "total_courses": one("SELECT COUNT(*) FROM courses WHERE active=1 AND COALESCE(deleted,0)=0"),
            "top_outstanding": [dict(r) for r in outstanding],
        }
        summary["lifetime_profit"] = summary["lifetime_revenue"] + summary["lifetime_income"] - summary["lifetime_expenses"]
        summary["year_profit"] = summary["year_revenue"] + summary["year_income"] - summary["year_expenses"]
        return summary
    finally:
        conn.close()


@app.get("/api/reports/summary")
def api_reports_summary(user=Depends(_current_user)):
    if not _has_perm(user, "reports"):
        raise HTTPException(status_code=403, detail="Permission denied for reports")
    return _reports_summary_data()


def _render_summary_pdf(data):
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas as pdfcanvas

    buf = io.BytesIO()
    c = pdfcanvas.Canvas(buf, pagesize=A4)
    w, h = A4
    c.setTitle("Namaste Buddha ERP - Financial Summary")
    c.setFont("Helvetica-Bold", 18)
    c.drawString(50, h - 62, BUSINESS_NAME)
    c.setFont("Helvetica", 11)
    c.drawString(50, h - 80, "Financial summary generated " + datetime.datetime.now().strftime("%Y-%m-%d %H:%M"))
    rows = [
        ("Lifetime revenue", data["lifetime_revenue"]),
        ("Lifetime other income", data["lifetime_income"]),
        ("Lifetime expenses", data["lifetime_expenses"]),
        ("Lifetime profit", data["lifetime_profit"]),
        ("Year revenue", data["year_revenue"]),
        ("Year other income", data["year_income"]),
        ("Year expenses", data["year_expenses"]),
        ("Year profit", data["year_profit"]),
        ("Month revenue", data["month_revenue"]),
        ("Today revenue", data["today_revenue"]),
        ("Today expenses", data["today_expenses"]),
    ]
    y = h - 118
    for label, value in rows:
        c.setFont("Helvetica", 11)
        c.drawString(50, y, label)
        c.setFont("Helvetica-Bold", 11)
        c.drawRightString(w - 50, y, "NPR " + f"{float(value or 0):,.2f}")
        c.setStrokeColorRGB(0.85, 0.85, 0.85)
        c.line(50, y - 4, w - 50, y - 4)
        y -= 24
    y -= 14
    c.setStrokeColorRGB(0, 0, 0)
    c.setFont("Helvetica-Bold", 12)
    c.drawString(50, y, "Top outstanding balances")
    y -= 20
    outstanding = data.get("top_outstanding") or []
    if outstanding:
        c.setFont("Helvetica", 10)
        for r in outstanding:
            c.drawString(50, y, f"{r.get('name') or ''} ({r.get('admission_no') or '-'})")
            c.drawRightString(w - 50, y, "NPR " + f"{float(r.get('balance') or 0):,.2f}")
            y -= 16
    else:
        c.setFont("Helvetica", 10)
        c.drawString(50, y, "No outstanding balances")
        y -= 16
    y -= 12
    c.setFont("Helvetica", 9)
    c.drawString(50, y, f"Active students: {data['active_students']}    Active courses: {data['total_courses']}")
    c.showPage()
    c.save()
    return buf.getvalue()


@app.get("/api/reports/summary.xlsx")
def api_reports_summary_xlsx(user=Depends(_current_user)):
    if not _has_perm(user, "reports"):
        raise HTTPException(status_code=403, detail="Permission denied for reports")
    data = _reports_summary_data()
    sheets = {
        "Summary": [
            ["Namaste Buddha ERP - Financial summary"],
            ["Generated", _iso_now()],
            [],
            ["Metric", "Value"],
            ["Today revenue", data.get("today_revenue", 0)],
            ["Today expenses", data.get("today_expenses", 0)],
            ["Month revenue", data.get("month_revenue", 0)],
            ["Year revenue", data.get("year_revenue", 0)],
            ["Lifetime revenue", data.get("lifetime_revenue", 0)],
            ["Lifetime other income", data.get("lifetime_income", 0)],
            ["Lifetime expenses", data.get("lifetime_expenses", 0)],
            ["Lifetime profit", data.get("lifetime_profit", 0)],
            ["Year profit", data.get("year_profit", 0)],
            ["Active students", data.get("active_students", 0)],
            ["Courses", data.get("total_courses", 0)],
        ],
        "Top outstanding": [["Student", "Admission", "Balance (NPR)"]] + [
            [r.get("name", ""), r.get("admission_no", ""), r.get("balance", 0)]
            for r in data.get("top_outstanding") or []
        ],
    }
    filename = "financial-summary-" + datetime.date.today().isoformat() + ".xlsx"
    return Response(content=_xlsx_bytes(sheets),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"',
                             "Cache-Control": "no-store"})


@app.get("/api/reports/summary-link")
def api_reports_summary_link(user=Depends(_current_user)):
    if not _has_perm(user, "reports"):
        raise HTTPException(status_code=403, detail="Permission denied for reports")
    return {"url": f"/reports-summary/{_mint_doc_link('report', 0)}.pdf", "expires_in": _DOC_LINK_TTL}


@app.get("/api/reports/summary.pdf")
def api_reports_summary_pdf(user=Depends(_current_user)):
    if not _has_perm(user, "reports"):
        raise HTTPException(status_code=403, detail="Permission denied for reports")
    pdf_bytes = _render_summary_pdf(_reports_summary_data())
    filename = "financial-summary-" + datetime.date.today().isoformat() + ".pdf"
    return Response(content=pdf_bytes, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"',
                             "Cache-Control": "no-store",
                             "X-Frame-Options": "SAMEORIGIN",
                             "X-Content-Type-Options": "nosniff"})


@app.get("/reports-summary/{token}.pdf")
def public_reports_summary_pdf(token: str, download: bool = Query(False)):
    verified = _verify_doc_link(token)
    if not verified or verified[0] != "report":
        raise HTTPException(status_code=404, detail="Link expired or invalid")
    pdf_bytes = _render_summary_pdf(_reports_summary_data())
    filename = "financial-summary-" + datetime.date.today().isoformat() + ".pdf"
    disposition = "attachment" if download else "inline"
    return Response(content=pdf_bytes, media_type="application/pdf",
                    headers={"Content-Disposition": f'{disposition}; filename="{filename}"',
                             "Cache-Control": "no-store",
                             "X-Frame-Options": "SAMEORIGIN",
                             "X-Content-Type-Options": "nosniff"})


# ---------------- Namaste Accounting: statements + smart search ----------------
# Read-only reporting layer. No schema changes: everything is computed from the
# existing payments / incomes / expenses / billing / student_courses tables.

def _stmt_period(date_from, date_to):
    today = datetime.date.today()
    d1 = _parse_iso_date(date_from) or today.replace(day=1)
    d2 = _parse_iso_date(date_to) or today
    if d1 > d2:
        d1, d2 = d2, d1
    return d1, d2


def _statement_data(date_from, date_to, course_id=None, method=None, category=None):
    d1, d2 = _stmt_period(date_from, date_to)
    a, b = d1.isoformat(), d2.isoformat()
    conn = get_db()
    try:
        def one(sql, args=()):
            row = conn.execute(sql, args).fetchone()
            return float((row[0] if row else 0) or 0)

        pay_extra, pay_args = "", ()
        if course_id:
            pay_extra += " AND p.course_id=?"
            pay_args += (course_id,)
        if method:
            pay_extra += " AND p.method=?"
            pay_args += (method,)

        exp_extra, exp_args = "", ()
        if category:
            exp_extra = " AND COALESCE(NULLIF(category,''),'Other')=?"
            exp_args = (category,)

        revenue = one("SELECT COALESCE(SUM(p.amount),0) FROM payments p "
                      "WHERE p.status='Posted' AND p.date>=? AND p.date<=?" + pay_extra,
                      (a, b) + pay_args)
        other_income = one("SELECT COALESCE(SUM(amount),0) FROM incomes WHERE date>=? AND date<=?", (a, b))
        expenses = one("SELECT COALESCE(SUM(amount),0) FROM expenses WHERE date>=? AND date<=?" + exp_extra,
                       (a, b) + exp_args)
        opening = (one("SELECT COALESCE(SUM(amount),0) FROM payments WHERE status='Posted' AND date<?", (a,))
                   + one("SELECT COALESCE(SUM(amount),0) FROM incomes WHERE date<?", (a,))
                   - one("SELECT COALESCE(SUM(amount),0) FROM expenses WHERE date<?" + exp_extra,
                         (a,) + exp_args))
        receipts_count = int(one(
            "SELECT COUNT(*) FROM payments p WHERE p.status='Posted' AND p.date>=? AND p.date<=? "
            "AND COALESCE(p.receipt_no,'')<>''" + pay_extra, (a, b) + pay_args))

        paid_rows = conn.execute(
            "SELECT p.date AS d, COALESCE(SUM(p.amount),0) AS v FROM payments p "
            "WHERE p.status='Posted' AND p.date>=? AND p.date<=?" + pay_extra +
            " GROUP BY p.date", (a, b) + pay_args).fetchall()
        exp_rows = conn.execute(
            "SELECT date AS d, COALESCE(SUM(amount),0) AS v FROM expenses "
            "WHERE date>=? AND date<=?" + exp_extra + " GROUP BY date", (a, b) + exp_args).fetchall()
        paid_by_day = {r["d"]: float(r["v"] or 0) for r in paid_rows}
        exp_by_day = {r["d"]: float(r["v"] or 0) for r in exp_rows}
        daily, cursor = [], d1
        while cursor <= d2 and len(daily) < 400:
            key = cursor.isoformat()
            inc = paid_by_day.get(key, 0.0)
            exp = exp_by_day.get(key, 0.0)
            daily.append({"date": key, "income": inc, "expense": exp, "net": inc - exp})
            cursor += datetime.timedelta(days=1)
        if len(daily) > 92:
            months = {}
            for row in daily:
                key = row["date"][:7]
                slot = months.setdefault(key, {"date": key, "income": 0.0, "expense": 0.0, "net": 0.0})
                slot["income"] += row["income"]
                slot["expense"] += row["expense"]
                slot["net"] += row["net"]
            daily = [months[k] for k in sorted(months)]

        by_course = conn.execute(
            "SELECT COALESCE(c.name,'Unassigned') AS label, COALESCE(SUM(p.amount),0) AS amount, COUNT(*) AS count "
            "FROM payments p LEFT JOIN courses c ON c.id=p.course_id "
            "WHERE p.status='Posted' AND p.date>=? AND p.date<=?" + pay_extra +
            " GROUP BY label ORDER BY amount DESC", (a, b) + pay_args).fetchall()
        by_method = conn.execute(
            "SELECT COALESCE(NULLIF(p.method,''),'Cash') AS label, COALESCE(SUM(p.amount),0) AS amount "
            "FROM payments p WHERE p.status='Posted' AND p.date>=? AND p.date<=?" + pay_extra +
            " GROUP BY label ORDER BY amount DESC", (a, b) + pay_args).fetchall()
        by_expense_category = conn.execute(
            "SELECT COALESCE(NULLIF(category,''),'Other') AS label, COALESCE(SUM(amount),0) AS amount "
            "FROM expenses WHERE date>=? AND date<=?" + exp_extra +
            " GROUP BY label ORDER BY amount DESC", (a, b) + exp_args).fetchall()

        recv = conn.execute(
            "SELECT COUNT(*) AS debtors, COALESCE(SUM(balance),0) AS total FROM ("
            "  SELECT sc.student_id, SUM(sc.balance) AS balance FROM student_courses sc "
            "  WHERE COALESCE(sc.status,'Active')='Active' GROUP BY sc.student_id "
            "  HAVING SUM(sc.balance)>0)").fetchone()
        top_debtors = conn.execute(
            "SELECT s.id, s.name, s.admission_no, s.phone, COALESCE(c.name,'-') AS course_name, "
            "       SUM(sc.balance) AS balance "
            "FROM student_courses sc JOIN students s ON s.id=sc.student_id "
            "LEFT JOIN courses c ON c.id=sc.course_id "
            "WHERE COALESCE(sc.status,'Active')='Active' "
            "GROUP BY s.id HAVING SUM(sc.balance)>0 ORDER BY balance DESC LIMIT 50").fetchall()

        inv = conn.execute(
            "SELECT COUNT(*) AS n, COALESCE(SUM(total),0) AS total, COALESCE(SUM(paid),0) AS paid, "
            "COALESCE(SUM(due),0) AS due FROM billing WHERE date>=? AND date<=?", (a, b)).fetchone()

        income_total = revenue + other_income
        return {
            "from": a, "to": b, "category": category or "",
            "income": {"fees": revenue, "other": other_income, "total": income_total},
            "expenses": expenses,
            "net": income_total - expenses,
            "opening": opening,
            "closing": opening + income_total - expenses,
            "receipts_count": receipts_count,
            "receivables": {"debtors": int(recv["debtors"] or 0), "total": float(recv["total"] or 0)},
            "invoices": {"count": int(inv["n"] or 0), "total": float(inv["total"] or 0),
                          "paid": float(inv["paid"] or 0), "due": float(inv["due"] or 0)},
            "daily": daily,
            "by_course": [dict(r) for r in by_course],
            "by_method": [dict(r) for r in by_method],
            "expense_categories": [dict(r) for r in by_expense_category],
            "top_debtors": [dict(r) for r in top_debtors],
        }
    finally:
        conn.close()


@app.get("/api/statement")
def api_statement(user=Depends(_current_user),
                  date_from: str = Query(None, alias="from"),
                  date_to: str = Query(None, alias="to"),
                  course_id: int = Query(None),
                  method: str = Query(None),
                  category: str = Query(None)):
    if not _has_any_perm(user, "statement", "reports", "payments"):
        raise HTTPException(status_code=403, detail="Permission denied for statement")
    return _statement_data(date_from, date_to, course_id, method, category)


def _statement_xlsx_sheets(data):
    inc = data.get("income") or {}
    rec = data.get("receivables") or {}
    inv = data.get("invoices") or {}
    summary = [
        ["Namaste Buddha ERP - Statement"],
        ["Period", data.get("from", ""), "to", data.get("to", "")],
        ["Category", data.get("category", "") or "All"],
        ["Generated", _iso_now()],
        [],
        ["Section", "Line", "Value"],
        ["Statement", "Opening cash position", data.get("opening", 0)],
        ["Statement", "Fee / receipt income", inc.get("fees", 0)],
        ["Statement", "Other income", inc.get("other", 0)],
        ["Statement", "Total income", inc.get("total", 0)],
        ["Statement", "Expenses", data.get("expenses", 0)],
        ["Statement", "Net cash movement", data.get("net", 0)],
        ["Statement", "Closing position", data.get("closing", 0)],
        ["Statement", "Receipts issued", data.get("receipts_count", 0)],
        ["Receivables", "Open debtors", rec.get("debtors", 0)],
        ["Receivables", "All open balances", rec.get("total", 0)],
        ["Invoices", "Count", inv.get("count", 0)],
        ["Invoices", "Total", inv.get("total", 0)],
        ["Invoices", "Paid", inv.get("paid", 0)],
        ["Invoices", "Due", inv.get("due", 0)],
    ]
    return {
        "Summary": summary,
        "Daily": [["Date", "Income (NPR)", "Expense (NPR)", "Net (NPR)"]] + [
            [r.get("date", ""), r.get("income", 0), r.get("expense", 0), r.get("net", 0)]
            for r in data.get("daily") or []
        ],
        "Income by course": [["Course", "Amount (NPR)", "Receipts"]] + [
            [r.get("label", ""), r.get("amount", 0), r.get("count", 0)]
            for r in data.get("by_course") or []
        ],
        "Payment methods": [["Method", "Amount (NPR)"]] + [
            [r.get("label", ""), r.get("amount", 0)]
            for r in data.get("by_method") or []
        ],
        "Expense categories": [["Category", "Amount (NPR)"]] + [
            [r.get("label", ""), r.get("amount", 0)]
            for r in data.get("expense_categories") or []
        ],
        "Top debtors": [["Student", "Admission", "Phone", "Course", "Balance (NPR)"]] + [
            [r.get("name", ""), r.get("admission_no", ""), r.get("phone", ""),
             r.get("course_name", ""), r.get("balance", 0)]
            for r in data.get("top_debtors") or []
        ],
    }


@app.get("/api/statement.xlsx")
def api_statement_xlsx(user=Depends(_current_user),
                       date_from: str = Query(None, alias="from"),
                       date_to: str = Query(None, alias="to"),
                       course_id: int = Query(None),
                       method: str = Query(None),
                       category: str = Query(None)):
    if not _has_perm(user, "statement") and not _has_perm(user, "reports"):
        raise HTTPException(status_code=403, detail="Permission denied for statement")
    data = _statement_data(date_from, date_to, course_id, method, category)
    record_audit(user["username"], "Exported statement XLSX", f"{data.get('from','')}..{data.get('to','')}")
    slug = re.sub(r"[^0-9A-Za-z_-]+", "_", category or "").strip("_")[:40]
    filename = "statement-" + str(data.get("from", "")) + "_to_" + str(data.get("to", "")) + (("_" + slug) if slug else "") + ".xlsx"
    return Response(content=_xlsx_bytes(_statement_xlsx_sheets(data)),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"',
                             "Cache-Control": "no-store"})


@app.get("/api/audit/export.csv")
def api_audit_export(user=Depends(_current_user),
                     date_from: str = Query(None, alias="from"),
                     date_to: str = Query(None, alias="to"),
                     course_id: int = Query(None),
                     method: str = Query(None)):
    if not _is_admin(user):
        raise HTTPException(status_code=403, detail="Only the administrator can export the audit log")
    """Reconciliation export for auditors, calculated only from real ledger records."""
    data = _statement_data(date_from, date_to, course_id, method)
    buf = io.StringIO()
    w = csv.writer(buf)
    inc = data.get("income") or {}
    rec = data.get("receivables") or {}
    w.writerow(["Namaste Buddha ERP - Auditor export"])
    w.writerow(["Period", data.get("from", ""), "to", data.get("to", "")])
    w.writerow(["Generated", _iso_now()])
    w.writerow([])
    w.writerow(["Section", "Line", "Value"])
    rows = [
        ("Statement", "Opening cash position", data.get("opening", 0)),
        ("Statement", "Fee / receipt income", inc.get("fees", 0)),
        ("Statement", "Other income", inc.get("other", 0)),
        ("Statement", "Total income", inc.get("total", 0)),
        ("Statement", "Expenses", data.get("expenses", 0)),
        ("Statement", "Net cash movement", data.get("net", 0)),
        ("Statement", "Closing position", data.get("closing", 0)),
        ("Statement", "Receipts issued", data.get("receipts_count", 0)),
        ("Receivables", "All open balances", rec.get("total", 0)),
    ]
    for section, line, value in rows:
        w.writerow([section, line, value])
    w.writerow([])
    w.writerow(["Breakdown", "Category", "Amount (NPR)"])
    for row in data.get("by_course") or []:
        w.writerow(["Income by course", row.get("label", ""), row.get("amount", 0)])
    for row in data.get("expense_categories") or []:
        w.writerow(["Expense category", row.get("label", ""), row.get("amount", 0)])
    w.writerow([])
    w.writerow(["Outstanding", "Student", "Balance (NPR)"])
    for row in data.get("top_debtors") or []:
        w.writerow(["Outstanding", f"{row.get('name', '')} ({row.get('admission_no', '')})", row.get("balance", 0)])
    record_audit(user["username"], "Exported auditor CSV", f"{data.get('from','')}..{data.get('to','')}")
    audit_name = "namaste-audit-" + str(data.get("from", "")) + "-to-" + str(data.get("to", "")) + ".csv"
    return Response(content="\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{audit_name}"',
                             **_SECURITY_HEADERS})


@app.get("/api/audit/export.xlsx")
def api_audit_export_xlsx(user=Depends(_current_user),
                          date_from: str = Query(None, alias="from"),
                          date_to: str = Query(None, alias="to"),
                          course_id: int = Query(None),
                          method: str = Query(None)):
    if not _is_admin(user):
        raise HTTPException(status_code=403, detail="Only the administrator can export the audit log")
    data = _statement_data(date_from, date_to, course_id, method)
    sheets = _statement_xlsx_sheets(data)
    sheets["Audit log"] = [["Time", "User", "Action", "Details"]]
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT timestamp, user, action, details FROM audit_log "
            "WHERE substr(timestamp,1,10)>=? AND substr(timestamp,1,10)<=? "
            "ORDER BY id DESC LIMIT 5000", (data.get("from", ""), data.get("to", ""))).fetchall()
        sheets["Audit log"].extend([
            [r["timestamp"], r["user"], r["action"], r["details"]] for r in rows
        ])
    finally:
        conn.close()
    record_audit(user["username"], "Exported auditor XLSX", f"{data.get('from','')}..{data.get('to','')}")
    audit_name = "namaste-audit-" + str(data.get("from", "")) + "-to-" + str(data.get("to", "")) + ".xlsx"
    return Response(content=_xlsx_bytes(sheets),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{audit_name}"',
                             **_SECURITY_HEADERS})


def _stmt_kind(d1, d2, category=""):
    return "stmt" + d1.replace("-", "") + "x" + d2.replace("-", "") + "x" + (category or "")


def _parse_stmt_kind(kind):
    if not kind.startswith("stmt") or "x" not in kind:
        return None
    parts = kind[4:].split("x", 2)
    if len(parts) < 2 or len(parts[0]) != 8 or len(parts[1]) != 8:
        return None
    try:
        d1 = datetime.date(int(parts[0][:4]), int(parts[0][4:6]), int(parts[0][6:8]))
        d2 = datetime.date(int(parts[1][:4]), int(parts[1][4:6]), int(parts[1][6:8]))
    except Exception:
        return None
    return (d1, d2, parts[2] if len(parts) > 2 else "")


def _render_statement_pdf(data, issued_by=""):
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas as pdfcanvas

    buf = io.BytesIO()
    c = pdfcanvas.Canvas(buf, pagesize=A4)
    w, h = A4
    c.setTitle("Namaste Buddha ERP - Statement")
    c.setFont("Helvetica-Bold", 17)
    c.drawString(50, h - 60, BUSINESS_NAME)
    c.setFont("Helvetica", 11)
    title = "Namaste Accounting - Statement " + data["from"] + " to " + data["to"]
    if data.get("category"):
        title += " - " + str(data["category"])
    c.drawString(50, h - 78, title)
    c.setFont("Helvetica", 8)
    c.drawString(50, h - 92, "Generated " + datetime.datetime.now().strftime("%Y-%m-%d %H:%M"))
    rows = [
        ("Opening cash position", data["opening"]),
        ("Fee / receipt income", data["income"]["fees"]),
        ("Other income", data["income"]["other"]),
        ("Total income", data["income"]["total"]),
        ("Expenses", data["expenses"]),
        ("Net movement", data["net"]),
        ("Closing position", data["closing"]),
        ("Receipts issued", data["receipts_count"]),
        ("Receivables (all open balances)", data["receivables"]["total"]),
    ]
    y = h - 118
    for label, value in rows:
        c.setFont("Helvetica", 10)
        c.drawString(50, y, label)
        c.setFont("Helvetica-Bold", 10)
        text = str(value) if "Receipts" in label else "NPR " + f"{float(value or 0):,.2f}"
        c.drawRightString(w - 50, y, text)
        c.setStrokeColorRGB(0.85, 0.85, 0.85)
        c.line(50, y - 4, w - 50, y - 4)
        y -= 18

    y -= 10
    c.setFont("Helvetica-Bold", 11)
    c.drawString(50, y, "Income by course")
    y -= 16
    c.setFont("Helvetica", 9)
    for r in data["by_course"][:12]:
        c.drawString(60, y, str(r["label"])[:48])
        c.drawRightString(w - 50, y, "NPR " + f"{float(r['amount'] or 0):,.2f}")
        y -= 14
    if not data["by_course"]:
        c.drawString(60, y, "No fee income in this period")
        y -= 14

    y -= 8
    c.setFont("Helvetica-Bold", 11)
    c.drawString(50, y, "Expenses by category")
    y -= 16
    c.setFont("Helvetica", 9)
    for r in data["expense_categories"][:12]:
        c.drawString(60, y, str(r["label"])[:48])
        c.drawRightString(w - 50, y, "NPR " + f"{float(r['amount'] or 0):,.2f}")
        y -= 14
    if not data["expense_categories"]:
        c.drawString(60, y, "No expenses in this period")
        y -= 14

    y -= 8
    c.setFont("Helvetica-Bold", 11)
    c.drawString(50, y, "Outstanding balances (top)")
    y -= 16
    c.setFont("Helvetica", 9)
    for r in data["top_debtors"][:12]:
        c.drawString(60, y, f"{r['name']} ({r['admission_no'] or '-'})")
        c.drawRightString(w - 50, y, "NPR " + f"{float(r['balance'] or 0):,.2f}")
        y -= 14
        if y < 60:
            c.showPage()
            y = h - 60
    if not data["top_debtors"]:
        c.drawString(60, y, "No open balances")
        y -= 14

    # Issued by is the final line: identifies the staff member who exported it.
    if issued_by:
        y -= 18
        c.setFont("Helvetica-Bold", 10)
        c.drawString(50, y, "Issued by: " + str(issued_by)[:80])

    c.showPage()
    c.save()
    return buf.getvalue()


@app.get("/api/statement-link")
def api_statement_link(date_from: str = Query(None, alias="from"),
                       date_to: str = Query(None, alias="to"),
                       category: str = Query(None),
                       user=Depends(_current_user)):
    d1, d2 = _stmt_period(date_from, date_to)
    issuer = base64.urlsafe_b64encode(
        str(user.get("full_name") or user["username"]).encode("utf-8")
    ).decode().rstrip("=")
    token = _mint_doc_link(_stmt_kind(d1.isoformat(), d2.isoformat(), category or ""), f"0|{issuer}")
    return {"url": f"/statement-pdf/{token}.pdf", "from": d1.isoformat(), "to": d2.isoformat(),
            "category": category or "", "expires_in": _DOC_LINK_TTL}


@app.get("/statement-pdf/{token}.pdf")
def public_statement_pdf(token: str, download: bool = Query(False)):
    verified = _verify_doc_link(token)
    if not verified:
        raise HTTPException(status_code=404, detail="Link expired or invalid")
    period = _parse_stmt_kind(verified[0])
    if not period:
        raise HTTPException(status_code=404, detail="Link expired or invalid")
    data = _statement_data(period[0].isoformat(), period[1].isoformat(), category=period[2])
    issued_by = ""
    try:
        encoded = str(verified[1]).split("|", 1)[1]
        issued_by = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)).decode("utf-8")
    except Exception:
        issued_by = ""
    pdf_bytes = _render_statement_pdf(data, issued_by=issued_by)
    slug = re.sub(r"[^0-9A-Za-z_-]+", "_", period[2] or "").strip("_")[:40]
    base = f"statement-{period[0]}_to_{period[1]}" + (f"_{slug}" if slug else "")
    filename = base + ".pdf"
    disposition = "attachment" if download else "inline"
    return Response(content=pdf_bytes, media_type="application/pdf",
                    headers={"Content-Disposition": f'{disposition}; filename="{filename}"',
                             "Cache-Control": "no-store",
                             "X-Frame-Options": "SAMEORIGIN",
                             "X-Content-Type-Options": "nosniff"})


def _suggest_items(conn, kind, like, limit):
    """Read-only id/label/meta projection shared by all suggestion callers.

    Only compact display fields are selected; no full records or new sensitive
    columns are introduced. Permission decisions are made by the caller.
    """
    if kind == "student":
        rows = conn.execute(
            "SELECT id, name, admission_no, phone, COALESCE(license_category,'') AS course "
            "FROM students WHERE name LIKE ? OR admission_no LIKE ? OR phone LIKE ? "
            "ORDER BY name COLLATE NOCASE, id", (like, like, like)).fetchall()
        # Duplicate names get stable A/B/C/D labels while the numeric id stays raw.
        totals = {}
        for r in rows:
            key = (r["name"] or "").strip().casefold()
            totals[key] = totals.get(key, 0) + 1
        used = {}
        result = []
        for r in rows:
            base = r["name"] or ""
            key = base.strip().casefold()
            used[key] = used.get(key, 0) + 1
            label = base
            if totals.get(key, 0) > 1:
                n = used[key] - 1
                letters = ""
                while True:
                    letters = chr(ord("A") + n % 26) + letters
                    n = n // 26 - 1
                    if n < 0:
                        break
                label = f"{base} {letters}"
            result.append({
                "id": r["id"],
                "student_id": r["id"],
                "name": base,
                "query": base,
                "label": label,
                "meta": " · ".join(x for x in (r["admission_no"], r["phone"], r["course"]) if x),
            })
            if len(result) >= limit:
                break
        return result
    if kind in ("course", "package"):
        # Historical/custom rows remain in the database, but only canonical
        # active Mero packages may appear in new admission or billing selectors.
        deleted_keys = tombstone_course_keys(conn)
        rows = conn.execute(
            "SELECT id, name, type, fee, duration_days FROM courses "
            "WHERE active=1 AND COALESCE(deleted,0)=0 AND name LIKE ? "
            "ORDER BY name COLLATE NOCASE, id", (like,)).fetchall()
        result = []
        for row in rows:
            if mero_package_key(row["name"]) in deleted_keys or not is_authoritative_mero_course(
                row["name"], row["type"], row["duration_days"],
            ):
                continue
            result.append({
                "id": row["id"], "label": row["name"],
                "meta": f"NPR {float(row['fee'] or 0):,.0f} · {int(row['duration_days'] or 0)} days",
            })
            if len(result) >= limit:
                break
        return result
    if kind == "receipt":
        rows = conn.execute(
            "SELECT p.id, p.receipt_no, s.name AS student_name, p.amount, p.date FROM payments p "
            "LEFT JOIN students s ON s.id=p.student_id WHERE COALESCE(p.receipt_no,'')<>'' "
            "AND (p.receipt_no LIKE ? OR s.name LIKE ? OR s.admission_no LIKE ? OR s.phone LIKE ?) "
            "ORDER BY p.id DESC LIMIT ?", (like, like, like, like, limit)).fetchall()
        return [{"id": r["id"], "label": r["receipt_no"],
                 "meta": f"{r['student_name'] or ''} · NPR {float(r['amount'] or 0):,.0f} · {r['date'] or ''}"}
                for r in rows]
    if kind == "invoice":
        rows = conn.execute(
            "SELECT b.id, b.invoice_no, s.name AS student_name, b.total, b.due, b.date FROM billing b "
            "LEFT JOIN students s ON s.id=b.student_id "
            "WHERE b.invoice_no LIKE ? OR s.name LIKE ? OR s.admission_no LIKE ? OR s.phone LIKE ? "
            "ORDER BY b.id DESC LIMIT ?", (like, like, like, like, limit)).fetchall()
        return [{"id": r["id"], "label": r["invoice_no"],
                 "meta": f"{r['student_name'] or ''} · due NPR {float(r['due'] or 0):,.0f} · {r['date'] or ''}"}
                for r in rows]
    return []  # guarded by the endpoint's kind validation


@app.get("/api/suggest")
def api_suggest(kind: str = Query("student"), q: str = Query(""),
                limit: int = Query(8, ge=1, le=20), user=Depends(_current_user)):
    requested_kind = (kind or "student").strip().lower()
    term = (q or "").strip()
    if not term:
        if requested_kind == "all":
            return {"kind": "all", "results": []}
        return {"kind": kind, "suggestions": []}
    if requested_kind != "all" and requested_kind not in _SUGGEST_PERMISSIONS:
        raise HTTPException(status_code=400, detail="Unsupported suggestion kind")
    like = "%" + term + "%"
    conn = get_db()
    try:
        if requested_kind == "all":
            results = []
            for item_kind in _SUGGEST_ORDER:
                # Reuse the central gate's keys: never emit a group the caller
                # is not permitted to read (admin passes every key).
                if not any(_has_perm(user, key) for key in _SUGGEST_PERMISSIONS[item_kind]):
                    continue
                for item in _suggest_items(conn, item_kind, like, limit):
                    result = dict(item)
                    result["kind"] = item_kind
                    result["route"] = _SUGGEST_ROUTES[item_kind]
                    results.append(result)
            return {"kind": "all", "results": results}
        # Kind-specific callers keep the original {"kind", "suggestions"} shape.
        return {"kind": kind, "suggestions": _suggest_items(conn, requested_kind, like, limit)}
    finally:
        conn.close()


@app.post("/api/backup")
def api_backup(user=Depends(_current_user)):
    """Create a verified manual snapshot of the live database (admin only).

    Wraps database.backup_database(tag="manual"), which uses SQLite's online
    backup API into a new file under backups/. The production DB is never
    overwritten or replaced. Returns only the file name, path and size.
    """
    if not _is_admin(user):
        raise HTTPException(status_code=403, detail="Admin permission required")
    try:
        from database import backup_database
        path = backup_database(tag="manual")
    except Exception as exc:
        # Admin-only route; keep the detail generic (no paths/secrets echoed).
        raise HTTPException(status_code=500,
                            detail=f"Backup failed ({type(exc).__name__})")
    _record_audit_api(user.get("username") or "", "Created verified backup via API",
                      os.path.basename(path))
    try:
        size = os.path.getsize(path)
    except OSError:
        size = None
    return {"status": "ok", "tag": "manual", "name": os.path.basename(path),
            "path": path, "size": size}


class CourseUpdateRequest(_BM):
    name: str | None = None
    type: str | None = None
    duration_days: int | None = Field(default=None, strict=True)
    fee: float | None = None
    description: str | None = None
    active: int | None = None


class CourseCreateRequest(_BM):
    name: str
    type: str | None = ""
    duration_days: int | None = Field(default=None, strict=True)
    fee: float | None = None
    description: str | None = ""
    active: int | None = 1


@app.post("/api/courses", status_code=201)
def api_create_course(payload: CourseCreateRequest, user=Depends(_current_user)):
    _require_perm(user, ["courses"], "Permission denied for driving packages")
    name = (payload.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Course name is required")
    duration = None
    if payload.duration_days is not None:
        try:
            duration = int(payload.duration_days)
        except Exception:
            raise HTTPException(status_code=400, detail="Duration must be a whole number of days")
        if duration < 1 or duration > 3650:
            raise HTTPException(status_code=400, detail="Duration must be between 1 and 3650 days")
    active = 0 if payload.active == 0 else 1
    issued_by = user.get("full_name") or user["username"]
    conn = get_db()
    try:
        existing = find_course_name_match(conn, name)
        if existing:
            detail = ("A deleted package with this name is permanently preserved; choose a different name."
                      if int(existing["deleted"] or 0) else "Course name already exists")
            raise HTTPException(status_code=409, detail=detail)
        spec = find_mero_package(name, (payload.type or "").strip(), duration)
        if spec is None:
            raise HTTPException(
                status_code=400,
                detail="Only authoritative Mero Driving packages may be added; name, type and duration must match the catalogue.",
            )
        name = spec["name"]
        duration = spec["duration_days"]
        try:
            fee = spec["fee"] if payload.fee is None else float(payload.fee)
        except Exception:
            raise HTTPException(status_code=400, detail="Fee must be a number")
        if fee < 0:
            raise HTTPException(status_code=400, detail="Fee cannot be negative")
        description = (payload.description or "").strip() or spec["description"]
        cur = conn.execute(
            "INSERT INTO courses(name,type,duration_days,fee,description,active,issued_by) VALUES(?,?,?,?,?,?,?)",
            (name, spec["type"], duration, fee, description, active, issued_by),
        )
        conn.commit()
        record_audit(user["username"], "Created course via API", name)
        return {"status": "ok", "id": cur.lastrowid, "name": name,
                "duration_days": duration, "fee": fee, "active": active}
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        conn.close()


@app.patch("/api/courses/{course_id}")
def api_update_course(course_id: int, payload: CourseUpdateRequest, user=Depends(_current_user)):
    _require_perm(user, ["courses"], "Permission denied for driving packages")
    updates = {k: v for k, v in payload.model_dump(exclude_unset=True).items() if v is not None}
    if not updates:
        raise HTTPException(status_code=400, detail="No fields to update")
    if "name" in updates and not str(updates["name"]).strip():
        raise HTTPException(status_code=400, detail="Course name cannot be empty")
    if "duration_days" in updates:
        try:
            duration = int(updates["duration_days"])
        except Exception:
            raise HTTPException(status_code=400, detail="Duration must be a whole number of days")
        if duration < 1 or duration > 3650:
            raise HTTPException(status_code=400, detail="Duration must be between 1 and 3650 days")
        updates["duration_days"] = duration
    if "fee" in updates:
        try:
            fee = float(updates["fee"])
        except Exception:
            raise HTTPException(status_code=400, detail="Fee must be a number")
        if fee < 0:
            raise HTTPException(status_code=400, detail="Fee cannot be negative")
        updates["fee"] = fee
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT id,name,type,duration_days,deleted FROM courses WHERE id=?", (course_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Course not found")
        if int(row["deleted"] or 0):
            raise HTTPException(
                status_code=409,
                detail="Deleted packages cannot be modified or restored.",
            )
        proposed_name = str(updates.get("name", row["name"])).strip()
        proposed_type = updates.get("type", row["type"])
        duration = updates.get("duration_days", row["duration_days"])
        spec = find_mero_package_identity(proposed_name, proposed_type)
        if spec is None:
            raise HTTPException(
                status_code=400,
                detail="Only authoritative Mero Driving packages may be modified; name and type must match the catalogue.",
            )
        if not is_valid_mero_duration(duration):
            raise HTTPException(status_code=400, detail="Duration must be between 1 and 3650 days")
        existing = find_course_name_match(conn, spec["name"], exclude_id=course_id)
        if existing:
            detail = ("A deleted package with this name is permanently preserved; choose a different name."
                      if int(existing["deleted"] or 0) else "Course name already exists")
            raise HTTPException(status_code=409, detail=detail)
        # Identity is canonical, but an existing row's duration is freely
        # editable and must never be replaced by the catalogue default.
        updates.update(name=spec["name"], type=spec["type"])
        if "duration_days" in updates:
            updates["duration_days"] = duration
        allowed = {"name", "type", "duration_days", "fee", "description", "active"}
        fields = [k for k in updates if k in allowed]
        fields.append("issued_by")
        updates["issued_by"] = user.get("full_name") or user["username"]
        assignments = ", ".join(f"{f}=?" for f in fields)
        # Build values after canonicalization so alias/case/whitespace updates
        # store the same identity that validation accepted.
        values = [updates[f] for f in fields]
        cur = conn.execute(
            f"UPDATE courses SET {assignments} WHERE id=? AND COALESCE(deleted,0)=0",
            (*values, course_id),
        )
        if cur.rowcount != 1:
            raise HTTPException(
                status_code=409,
                detail="Deleted packages cannot be modified or restored.",
            )
        conn.commit()
        record_audit(user["username"], "Updated course via API", f"course={course_id} fields={fields}")
        return {"status": "ok", "id": course_id}
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        if "UNIQUE" in str(exc).upper():
            raise HTTPException(status_code=409, detail="Course name already exists")
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        conn.close()


@app.delete("/api/courses/{course_id}")
def api_delete_course(course_id: int, user=Depends(_current_user)):
    _require_perm(user, ["courses"], "Permission denied for driving packages")
    conn = get_db()
    try:
        row = conn.execute("SELECT id,name,deleted FROM courses WHERE id=?", (course_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Course not found")
        result = {"status": "ok", "id": course_id, "deleted": "archived",
                  "message": "Package removed from all selectors; historical records are preserved."}
        if int(row["deleted"] or 0):
            # A replay must not rewrite the original deletion attribution.
            return result
        # Never hard-delete a package: a tombstone guarantees it disappears
        # from every selector and cannot be resurrected by a later Mero
        # catalogue sync, while old enrollments/invoices remain readable.
        conn.execute(
            "UPDATE courses SET deleted=1, active=0, issued_by=? WHERE id=? AND COALESCE(deleted,0)=0",
            (user.get("full_name") or user["username"], course_id),
        )
        conn.commit()
        record_audit(user["username"], "Deleted course via API", f"{course_id} ({row['name']})")
        return result
    except HTTPException:
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        conn.close()



# ---------------------------------------------------------------------------
# Mobile APK delivery (public). Solves cloud-drive download problems: the phone
# downloads the signed APK straight from this server over HTTPS.
# ---------------------------------------------------------------------------
def _authoritative_apk_meta():
    """Read the signed release manifest; never infer the shipping APK by filename.

    Legacy WebView builds and stale local copies are rejected by hash/size in
    ``_find_apk`` even when they still exist on disk.
    """
    try:
        from database import DB_PATH as _db_path
        root = os.path.dirname(_db_path)
    except Exception:
        root = os.path.dirname(os.path.abspath(__file__))
    path = os.path.join(root, "ops", "published", "update_manifest.json")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            meta = json.load(fh)
    except Exception:
        return {}
    nested = meta.get("version") if isinstance(meta.get("version"), dict) else {}
    try:
        size = int(meta.get("apk_bytes") or 0)
    except (TypeError, ValueError):
        size = 0
    try:
        code = int(meta.get("version_code") or nested.get("version_code") or 0)
    except (TypeError, ValueError):
        code = 0
    return {
        "sha256": str(meta.get("apk_sha256") or "").strip().upper(),
        "size": size,
        "version_code": code,
        "version_name": str(meta.get("version_name") or nested.get("version_name") or ""),
        "apk_url": str(meta.get("apk_permanent_url") or meta.get("android_apk") or ""),
    }


def _apk_candidates():
    env = (os.environ.get("NAMASTE_APK_PATH") or "").strip()
    candidates = []
    if env:
        candidates.append(env)
    try:
        from database import DB_PATH as _db_path
        root = os.path.dirname(_db_path)
    except Exception:
        root = os.path.dirname(os.path.abspath(__file__))
    candidates.extend([
        # The published native APK is the shipping artifact. Historical WebView
        # copies are deliberately absent and are also rejected by hash/size.
        os.path.join(root, "ops", "published", "NamasteBuddha.apk"),
        os.path.join(root, "android-native", "app", "build", "outputs", "apk", "release", "app-release.apk"),
        os.path.join(root, "INSTALL-ON-PHONE", "NamasteBuddha.apk"),
    ])
    return candidates


def _find_apk():
    expected = _authoritative_apk_meta()
    expected_sha = expected.get("sha256") or ""
    expected_size = expected.get("size") or 0
    if not expected_sha and not expected_size:
        return None
    for path in _apk_candidates():
        if not path or not os.path.isfile(path):
            continue
        try:
            size = os.path.getsize(path)
        except OSError:
            continue
        if size <= 100000 or (expected_size and size != expected_size):
            continue
        digest = hashlib.sha256()
        try:
            with open(path, "rb") as fh:
                for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                    digest.update(chunk)
        except OSError:
            continue
        if expected_sha and digest.hexdigest().upper() != expected_sha:
            continue
        return path
    return None


def _apk_release_info():
    """Single source of truth for public install/update metadata."""
    import hashlib
    import re

    info = {
        "path": None, "version_code": 54, "version_name": "13.41",
        "size": 0, "sha256": "", "public_base": "",
    }
    try:
        root = os.path.dirname(DB_PATH)
        gradle = os.path.join(root, "android-native", "app", "build.gradle")
        text = ""
        if os.path.isfile(gradle):
            with open(gradle, "r", encoding="utf-8") as fh:
                text = fh.read()
        m = re.search(r'versionCode\s+(\d+)', text) if text else None
        if m:
            info["version_code"] = int(m.group(1))
        m = re.search(r'versionName\s+[\'"]([^\'"]+)', text) if text else None
        if m:
            info["version_name"] = m.group(1)
        if not text:
            with open(os.path.join(root, "android", "AndroidManifest.xml"), "r", encoding="utf-8") as fh:
                legacy = fh.read()
            m = re.search(r'android:versionCode="(\d+)"', legacy)
            if m:
                info["version_code"] = int(m.group(1))
            m = re.search(r'android:versionName="([^"]+)"', legacy)
            if m:
                info["version_name"] = m.group(1)
    except Exception:
        pass
    info["path"] = _find_apk()
    if info["path"]:
        try:
            info["size"] = os.path.getsize(info["path"])
            digest = hashlib.sha256()
            with open(info["path"], "rb") as fh:
                for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                    digest.update(chunk)
            info["sha256"] = digest.hexdigest().upper()
        except OSError:
            info["size"] = 0
            info["sha256"] = ""
    expected = _authoritative_apk_meta()
    if info["path"] and expected:
        if expected.get("sha256") and info["sha256"] != expected["sha256"]:
            info["path"] = None
            info["size"] = 0
            info["sha256"] = ""
        elif expected.get("size") and info["size"] != expected["size"]:
            info["path"] = None
            info["size"] = 0
            info["sha256"] = ""
    try:
        info["public_base"] = (receipt_base_url() or "").rstrip("/")
    except Exception:
        info["public_base"] = ""
    return info


def _desktop_release_info():
    """Metadata for the frozen desktop update package, if published."""
    import hashlib
    import json as _json

    info = {
        "path": None, "version_name": "13.41", "version_code": 54,
        "size": 0, "sha256": "",
    }
    try:
        root = os.path.dirname(DB_PATH)
        manifest_path = os.path.join(root, "ops", "published", "update_manifest.json")
        with open(manifest_path, "r", encoding="utf-8") as fh:
            meta = _json.load(fh)
        info["version_name"] = str(meta.get("desktop_version") or info["version_name"])
        info["version_code"] = int(meta.get("desktop_build") or info["version_code"])
    except Exception:
        pass
    expected = os.path.join(
        os.path.dirname(DB_PATH), "ops", "published",
        f"NamasteBuddha-desktop-v{info['version_name']}-build{info['version_code']}.zip",
    )
    if os.path.isfile(expected) and os.path.getsize(expected) > 100000:
        info["path"] = expected
        info["size"] = os.path.getsize(expected)
        digest = hashlib.sha256()
        with open(expected, "rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                digest.update(chunk)
        info["sha256"] = digest.hexdigest().upper()
    return info


def _published_download_urls(base: str, fallback_apk: str) -> tuple[str, str]:
    """Use permanent release assets for clients; the live origin is transport only."""
    apk = fallback_apk
    desktop = f"{base}/download_desktop"
    root = os.path.dirname(os.path.abspath(__file__))
    manifest_path = os.path.join(root, "ops", "published", "update_manifest.json")
    try:
        with open(manifest_path, "r", encoding="utf-8") as fh:
            manifest = json.load(fh)
        apk = str(manifest.get("apk_permanent_url") or manifest.get("android_apk") or apk)
        candidate = str(manifest.get("desktop_permanent_url") or manifest.get("desktop_zip_url") or desktop)
        desktop = candidate if candidate.startswith("http") else base + candidate
    except Exception:
        pass
    return apk, desktop


def _published_release_page(fallback: str) -> str:
    """Permanent release page for QR codes; never a rotating tunnel."""
    root = os.path.dirname(os.path.abspath(__file__))
    path = os.path.join(root, "ops", "published", "update_manifest.json")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            value = str(json.load(fh).get("release_page") or "").strip()
        if value.startswith("https://"):
            return value
    except Exception:
        pass
    return fallback


@app.get("/download/NamasteBuddha.apk")
@app.get("/NamasteBuddha.apk")
def download_apk():
    path = _find_apk()
    if not path:
        raise HTTPException(status_code=404, detail="APK is not available on this server.")
    headers = {
        "Cache-Control": "no-store",
        "Content-Disposition": 'attachment; filename="NamasteBuddha.apk"',
        "X-Content-Type-Options": "nosniff",
    }
    return FileResponse(
        path,
        media_type="application/vnd.android.package-archive",
        filename="NamasteBuddha.apk",
        headers=headers,
    )


@app.get("/update_manifest.json")
def update_manifest(request: Request):
    info = _apk_release_info()
    desktop = _desktop_release_info()
    base = str(request.base_url).rstrip("/")
    legacy = {"apk_url": f"{base}/NamasteBuddha.apk"}
    apk_url, desktop_url = _published_download_urls(base, legacy["apk_url"])
    return {
        "app": "Namaste Buddha ERP",
        "version_name": info["version_name"],
        "version_code": info["version_code"],
        "apk_url": apk_url,
        "apk_sha256": info["sha256"],
        "apk_size": info["size"],
        "source": "server",
        "android_apk": apk_url,
        "universal_update": f"{base}/u",
        "apk_bytes": info["size"],
        "api_base": base,
        "desktop_version": desktop["version_name"],
        "desktop_build": desktop["version_code"],
        "desktop_zip_url": desktop_url,
        "desktop_sha256": desktop["sha256"],
        "desktop_bytes": desktop["size"],
    }


@app.get("/download_desktop")
@app.get("/download/NamasteBuddha-desktop.zip")
def download_desktop():
    info = _desktop_release_info()
    if not info.get("path"):
        raise HTTPException(status_code=404, detail="Desktop update is not available on this server.")
    return FileResponse(
        info["path"],
        media_type="application/zip",
        filename=f"NamasteBuddha-desktop-v{info['version_name']}-build{info['version_code']}.zip",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@app.get("/api/app/version")
def api_app_version(request: Request):
    """Public version probe used by the APK's and desktop's Update check."""
    info = _apk_release_info()
    desktop = _desktop_release_info()
    base = str(request.base_url).rstrip("/")
    legacy = {"apk_url": f"{base}/NamasteBuddha.apk"}
    apk_url, desktop_url = _published_download_urls(base, legacy["apk_url"])
    return {
        "version_code": info["version_code"],
        "version_name": info["version_name"],
        # Permanent GitHub release assets survive tunnel rotations. The live
        # origin remains transport only and is never shown in client UI.
        "apk_url": apk_url,
        "apk_sha256": info["sha256"],
        "install_url": f"{base}/install",
        "push_token": info["sha256"][:16],
        "apk_size": info["size"],
        "available": bool(info["path"]),
        "source": "server",
        "desktop_build": desktop["version_code"],
        "desktop_version": desktop["version_name"],
        "desktop_zip_url": desktop_url,
        "desktop_sha256": desktop["sha256"],
    }


@app.get("/install", response_class=HTMLResponse)
def install_page():
    path = _find_apk()
    if not path:
        raise HTTPException(status_code=404, detail="APK is not available on this server.")
    import base64
    import hashlib
    import io
    import qrcode

    release = _apk_release_info()
    version_name = release["version_name"] or "13.35"
    size = os.path.getsize(path)
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    sha = digest.hexdigest().upper()
    base = ""
    try:
        from receipts import receipt_base_url
        base = receipt_base_url().rstrip("/")
    except Exception:
        base = ""
    if not base:
        base = ""
    # Client installs always use the permanent release asset; the live
    # origin is transport only and can expire without warning.
    apk_url, _ = _published_download_urls(base, f"{base}/NamasteBuddha.apk")

    qr = qrcode.QRCode(version=None, box_size=9, border=2)
    qr.add_data(apk_url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#12224a", back_color="white").convert("RGB")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    qr_b64 = base64.b64encode(buf.getvalue()).decode("ascii")

    safe = html.escape
    page = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=5">
<meta name="theme-color" content="#12224a">
<meta name="robots" content="noindex,nofollow">
<title>Install Namaste Buddha</title>
<style>
:root{{--navy:#12224a;--red:#d9252a;--gold:#f2b632;--bg:#0f1626;--card:#182338;--line:#27374f;--text:#eef2ff;--muted:#9fb0c9}}
*{{box-sizing:border-box}}
body{{margin:0;background:radial-gradient(1200px 600px at 50% -10%,#1c2c4a 0%,var(--bg) 55%);color:var(--text);font-family:'Segoe UI',system-ui,Arial,sans-serif;min-height:100vh}}
.wrap{{max-width:560px;margin:0 auto;padding:26px 18px 44px}}
.brand{{display:flex;align-items:center;gap:14px;margin-bottom:18px}}
.logo{{width:58px;height:58px;border-radius:16px;background:linear-gradient(145deg,#d9252a,#8d0f14);display:flex;align-items:center;justify-content:center;font-weight:800;font-size:24px;color:#ffd76a;box-shadow:0 10px 26px rgba(217,37,42,.35)}}
.brand h1{{margin:0;font-size:21px;letter-spacing:.4px}}
.brand p{{margin:3px 0 0;color:var(--muted);font-size:12.5px}}
.card{{background:linear-gradient(180deg,rgba(255,255,255,.045),rgba(255,255,255,.015)),var(--card);border:1px solid var(--line);border-radius:18px;padding:20px;margin:14px 0;box-shadow:0 16px 44px rgba(0,0,0,.35)}}
.qrbox{{background:#fff;border-radius:16px;padding:14px;width:max-content;margin:6px auto 0;box-shadow:0 10px 30px rgba(0,0,0,.35)}}
.qrbox img{{display:block;width:240px;height:240px;image-rendering:pixelated}}
.center{{text-align:center}}
.btn{{display:block;text-align:center;text-decoration:none;font-weight:700;border-radius:12px;padding:15px 18px;font-size:16px;margin-top:14px}}
.primary{{background:linear-gradient(135deg,#e8323a,#b31219);color:#fff;box-shadow:0 12px 28px rgba(217,37,42,.4)}}
.ghost{{background:transparent;border:1px solid var(--line);color:var(--text);font-size:14px;padding:11px}}
h2{{font-size:16px;margin:0 0 8px}}
ol{{margin:10px 0 0;padding-left:20px;color:#d7e0f2;font-size:14px;line-height:1.65}}
li{{margin:7px 0}}
.meta{{font-size:11.5px;color:var(--muted);word-break:break-all;margin-top:8px;line-height:1.5}}
.pill{{display:inline-block;background:rgba(242,182,50,.14);color:var(--gold);border:1px solid rgba(242,182,50,.35);border-radius:999px;padding:4px 10px;font-size:11px;font-weight:700;letter-spacing:.4px}}
.warn{{border-color:rgba(217,37,42,.45);background:linear-gradient(180deg,rgba(217,37,42,.12),rgba(217,37,42,.04)),var(--card)}}
.small{{font-size:12.5px;color:var(--muted);line-height:1.6}}
.hint{{display:none;margin-top:12px;padding:12px 14px;border-radius:12px;background:rgba(217,37,42,.16);border:1px solid rgba(217,37,42,.55);color:#ffd9da;font-size:13px;font-weight:600;text-align:center}}
.hint.show{{display:block;animation:pulse 1.4s ease-in-out 3}}
@keyframes pulse{{0%,100%{{transform:scale(1)}}50%{{transform:scale(1.03)}}}}
</style></head>
<body><div class="wrap">
  <div class="brand">
    <div class="logo">NB</div>
    <div><h1>Namaste Buddha ERP</h1><p>{safe(BUSINESS_NAME)} — Android installer</p></div>
  </div>

  <div class="card center">
    <span class="pill">ANDROID APP</span>
    <h2 style="margin-top:12px">Scan to install on your phone</h2>
    <div class="qrbox"><img src="data:image/png;base64,{qr_b64}" alt="APK download QR"></div>
    <div class="small" style="margin-top:12px">Point your phone camera at this QR. It downloads the signed APK from the permanent release link — no OneDrive, no waiting.</div>
    <a class="btn primary" href="{safe(apk_url)}" download="NamasteBuddha.apk">Download &amp; install v{safe(version_name)}</a>
    <div id="autodl-hint" class="hint">Download did not start by itself — tap the red button above.</div>
    <a class="btn ghost" href="/mobile">Open the mobile ERP</a>
    <a class="btn ghost" href="/devices">See connected phones &amp; versions</a>
    <div class="meta">Version {version_name or '13.35'} · {size:,} bytes · SHA-256 {safe(sha)}</div>
  </div>

  <div class="card">
    <h2>Install in 4 steps</h2>
    <ol>
      <li>Tap <b>Download &amp; install</b> (or scan the QR).</li>
      <li>When Chrome asks, allow <b>Install unknown apps</b> for Chrome.</li>
      <li>Open the downloaded <b>NamasteBuddha.apk</b> and tap <b>Install</b>.</li>
      <li>Open <b>Namaste Buddha</b> and sign in with your desktop username and password.</li>
    </ol>
  </div>

  <div class="card warn">
    <h2>Do not install “.idsig”</h2>
    <div class="small">The file <b>NamasteBuddha.apk.idsig</b> is only a signature sidecar created by the build tool. It is not an app and Android will always reject it. Only <b>NamasteBuddha.apk</b> is installable. If a file manager shows both, pick the one ending exactly in <b>.apk</b>.</div>
  </div>

  <div class="card warn">
    <h2>“App not installed”?</h2>
    <div class="small">
      <b>1. Download unfinished</b> — tap <b>Download &amp; install</b> again and wait until the phone says the download is complete before opening it.<br>
      <b>2. Unknown apps blocked</b> — Settings → Apps → Special access → Install unknown apps → allow your browser and Files.<br>
      <b>3. Old copy with a different signature</b> — uninstall the old Namaste Buddha first, then install this APK. Your data is on the server, nothing is lost.
    </div>
  </div>

  <div class="card">
    <h2>Works on Wi-Fi and mobile data</h2>
    <div class="small">This installer is served over HTTPS from your own ERP server through a Cloudflare tunnel. Keep the PC turned on and connected; the app then works on any network.</div>
  </div>
</div>
<script>
(function(){{
  try {{
    if (!/Android/i.test(navigator.userAgent)) return;
    var key = 'nb_autodl_ts', last = 0;
    try {{ last = parseInt(sessionStorage.getItem(key) || '0', 10) || 0; }} catch (e) {{}}
    if (Date.now() - last < 10000) return;
    try {{ sessionStorage.setItem(key, String(Date.now())); }} catch (e) {{}}
    setTimeout(function(){{
      var a = document.createElement('a');
      a.href = "{safe(apk_url)}";
      a.setAttribute('download', 'NamasteBuddha.apk');
      document.body.appendChild(a);
      a.click();
    }}, 600);
    setTimeout(function(){{
      var hint = document.getElementById('autodl-hint');
      if (hint) hint.classList.add('show');
    }}, 3500);
  }} catch (e) {{}}
}})();
</script>
</body></html>"""
    headers = dict(_SECURITY_HEADERS)
    headers["Cache-Control"] = "no-store"
    return HTMLResponse(content=page, headers=headers)


@app.get("/update", response_class=HTMLResponse)
@app.get("/u", response_class=HTMLResponse)
def universal_update_page(request: Request):
    """One QR for every device: Android gets the signed APK, iOS gets the PWA."""
    import base64
    import io
    import qrcode

    rel = _apk_release_info()
    safe = html.escape
    base = str(request.base_url).rstrip("/")
    update_url = _published_release_page(base + "/update")
    apk_url, _ = _published_download_urls(base, "/download/NamasteBuddha.apk")
    pwa_url = "/mobile"

    qr = qrcode.QRCode(version=None, box_size=8, border=2)
    qr.add_data(update_url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#12224a", back_color="white").convert("RGB")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    qr_b64 = base64.b64encode(buf.getvalue()).decode("ascii")

    apk_state = (
        f"Android build {rel['version_code']} · {rel['size']:,} bytes"
        if rel["path"] else "APK is not published on this server yet"
    )
    sha_line = (
        f"<div class=\"meta\">SHA-256 {safe(rel['sha256'])}</div>" if rel["sha256"] else ""
    )
    apk_button = (
        f"<a class=\"btn primary\" href=\"{apk_url}\" download=\"NamasteBuddha.apk\">"
        f"Download &amp; install Android APK</a>"
        if rel["path"] else
        "<div class=\"unavailable\">Ask the administrator to publish the Android build.</div>"
    )

    page = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=5">
<meta name="theme-color" content="#12224a">
<meta name="robots" content="noindex,nofollow">
<title>Namaste Buddha — Install / Update</title>
<style>
:root{{--navy:#12224a;--red:#d9252a;--gold:#f2b632;--bg:#0f1626;--card:#182338;--line:#27374f;--text:#eef2ff;--muted:#9fb0c9}}
*{{box-sizing:border-box}}
body{{margin:0;background:radial-gradient(1100px 560px at 50% -10%,#1c2c4a 0%,var(--bg) 58%);color:var(--text);font-family:'Segoe UI',system-ui,Arial,sans-serif;min-height:100vh}}
.wrap{{max-width:620px;margin:0 auto;padding:24px 16px 44px}}
.brand{{display:flex;align-items:center;gap:13px;margin-bottom:16px}}
.logo{{width:54px;height:54px;border-radius:15px;background:linear-gradient(145deg,#d9252a,#8d0f14);display:flex;align-items:center;justify-content:center;font-weight:800;font-size:22px;color:#ffd76a;box-shadow:0 10px 26px rgba(217,37,42,.35)}}
.brand h1{{margin:0;font-size:20px;letter-spacing:.3px}}
.brand p{{margin:3px 0 0;color:var(--muted);font-size:12px}}
.card{{background:linear-gradient(180deg,rgba(255,255,255,.045),rgba(255,255,255,.015)),var(--card);border:1px solid var(--line);border-radius:18px;padding:18px;margin:13px 0;box-shadow:0 16px 44px rgba(0,0,0,.32)}}
.card.device{{border-left:4px solid var(--gold)}}
.card.hidden{{display:none}}
.qrbox{{background:#fff;border-radius:14px;padding:10px;width:max-content;margin:8px auto 0;box-shadow:0 10px 30px rgba(0,0,0,.32)}}
.qrbox img{{display:block;width:196px;height:196px;image-rendering:pixelated}}
.center{{text-align:center}}
.btn{{display:block;text-align:center;text-decoration:none;font-weight:700;border-radius:12px;padding:14px 16px;font-size:15px;margin-top:12px}}
.primary{{background:linear-gradient(135deg,#e8323a,#b31219);color:#fff;box-shadow:0 12px 28px rgba(217,37,42,.38)}}
.ghost{{background:transparent;border:1px solid var(--line);color:var(--text);font-size:13px;padding:11px}}
h2{{font-size:16px;margin:0 0 7px}}
ol{{margin:9px 0 0;padding-left:20px;color:#d7e0f2;font-size:13.5px;line-height:1.62}}
li{{margin:6px 0}}
.meta{{font-size:11.5px;color:var(--muted);word-break:break-all;margin-top:8px;line-height:1.5}}
.pill{{display:inline-block;background:rgba(242,182,50,.14);color:var(--gold);border:1px solid rgba(242,182,50,.35);border-radius:999px;padding:4px 10px;font-size:11px;font-weight:700;letter-spacing:.4px}}
.small{{font-size:12.5px;color:var(--muted);line-height:1.6}}
.unavailable{{margin-top:12px;padding:12px;border-radius:10px;background:rgba(217,37,42,.14);border:1px solid rgba(217,37,42,.45);color:#ffd9da;font-size:13px;font-weight:600;text-align:center}}
</style></head>
<body><div class="wrap">
  <div class="brand">
    <div class="logo">NB</div>
    <div><h1>Namaste Buddha ERP</h1><p>One link. The right app for your device.</p></div>
  </div>

  <div class="card center">
    <span class="pill">UNIVERSAL UPDATE LINK</span>
    <h2 style="margin-top:11px">Scan once — your phone chooses</h2>
    <div class="qrbox"><img src="data:image/png;base64,{qr_b64}" alt="Universal update QR"></div>
    <div class="small" style="margin-top:11px">Android opens the signed APK. iPhone/iPad opens the installed web app. No separate QR is needed.</div>
    <div class="meta">{safe(update_url)}</div>
  </div>

  <section id="android-card" class="card device">
    <span class="pill">ANDROID</span>
    <h2 style="margin-top:10px">Install or update the APK</h2>
    <div class="small">{safe(apk_state)}</div>
    {sha_line}
    {apk_button}
    <ol>
      <li>Tap the red button. Allow <b>Install unknown apps</b> for your browser if asked.</li>
      <li>Open the downloaded <b>NamasteBuddha.apk</b> and tap <b>Install</b>.</li>
      <li>Open the app and sign in with your ERP username and password.</li>
    </ol>
  </section>

  <section id="ios-card" class="card device hidden">
    <span class="pill">IPHONE / IPAD</span>
    <h2 style="margin-top:10px">Use the iOS-ready app</h2>
    <div class="small">A native signed <b>.ipa</b> requires macOS/Xcode and an Apple Developer account. This PWA is the supported iOS path: it installs on the Home Screen and works over Wi-Fi or mobile data when the ERP PC and tunnel are online.</div>
    <a class="btn primary" href="{pwa_url}">Open Namaste Buddha web app</a>
    <ol>
      <li>Tap the blue button to open the ERP.</li>
      <li>Tap <b>Share</b> → <b>Add to Home Screen</b>.</li>
      <li>Open <b>Namaste Buddha</b> from the Home Screen and sign in.</li>
    </ol>
  </section>

  <section id="desktop-card" class="card">
    <h2>Manual links</h2>
    <a class="btn ghost" href="{apk_url}">Download Android APK</a>
    <a class="btn ghost" href="{pwa_url}">Open mobile ERP / PWA</a>
    <a class="btn ghost" href="/install">Detailed Android install help</a>
  </section>

  <div class="card">
    <h2>Works on Wi-Fi and mobile data</h2>
    <div class="small">The app reaches your ERP through this HTTPS link. Keep the ERP computer and tunnel running. No data is copied to the phone; all records stay in your existing database.</div>
  </div>
</div>
<script>
(function(){{
  try {{
    var ua = navigator.userAgent || '';
    var ios = /iPad|iPhone|iPod/.test(ua);
    var android = /Android/i.test(ua);
    var a = document.getElementById('android-card');
    var i = document.getElementById('ios-card');
    if (ios) {{ a.classList.add('hidden'); i.classList.remove('hidden'); }}
    else if (android) {{ a.classList.remove('hidden'); i.classList.add('hidden'); }}
  }} catch (e) {{}}
}})();
</script>
</body></html>"""
    headers = dict(_SECURITY_HEADERS)
    headers["Cache-Control"] = "no-store"
    return HTMLResponse(content=page, headers=headers)


# ---------------------------------------------------------------------------
# Admin reliability status (read-only)
# ---------------------------------------------------------------------------
@app.get("/api/reliability/status")
def api_reliability_status(user=Depends(_current_user)):
    """Expose the generated reliability snapshot to administrators only.

    The endpoint is read-only: it never runs checks on demand and never writes
    to the database. Absent evidence is reported as UNKNOWN, not as healthy.
    """
    if not _is_admin(user):
        raise HTTPException(status_code=403, detail="Only the administrator can perform this action")
    report_path = os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "docs", "reliability",
        "RELIABILITY_REPORT.json",
    )
    try:
        with open(report_path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except Exception:
        return {
            "available": False,
            "status": "UNKNOWN",
            "message": "No verified reliability report yet. Run ops/reliability_check.py.",
        }
    checks = payload.get("health_checks") or []
    attention = [
        {
            "name": check.get("name"),
            "status": check.get("status"),
            "evidence": list(check.get("evidence") or [])[:2],
        }
        for check in checks
        if check.get("status") in ("WARNING", "CRITICAL", "UNKNOWN")
    ]

    def named(name):
        return next((check for check in checks if check.get("name") == name), None)

    outbox = named("sync:outbox") or {}
    backup = named("backup:rollback_snapshot") or {}
    score = payload.get("score") or {}
    return {
        "available": True,
        "generated_at": payload.get("generated_at"),
        "score": score.get("score"),
        "status": score.get("status"),
        "critical_failure": bool(score.get("critical_failure")),
        "attention": attention,
        "sync_outbox": {
            "status": outbox.get("status", "UNKNOWN"),
            "evidence": outbox.get("evidence") or [],
            "diagnosis": payload.get("outbox_diagnosis") or {},
        },
        "last_verified_backup": {
            "status": backup.get("status", "UNKNOWN"),
            "evidence": backup.get("evidence") or [],
        },
        "agents": [
            {
                "agent_id": agent.get("agent_id"),
                "component": agent.get("component"),
                "status": agent.get("status"),
            }
            for agent in (payload.get("agent_reports") or [])
        ],
        "unverified": payload.get("unverified") or [],
        "blocked": payload.get("blocked") or [],
    }
