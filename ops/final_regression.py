r"""Reusable final regression proof for the Namaste Buddha ERP upgrade.

Read-only except for two short-lived API sessions created for permission tests;
those sessions are always deleted in the finally block. No passwords or
Cloudflare credentials are used, printed, or stored.

Usage:
  apk\devtools\python\python.exe ops\final_regression.py
"""
from __future__ import annotations

import datetime
import hashlib
import io
import json
import os
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "erp.db"
# The published native APK is the artifact clients install. The legacy
# android/NamasteBuddha.apk is a historical interim WebView build.
APK = ROOT / "ops" / "published" / "NamasteBuddha.apk"
if not APK.is_file() or APK.stat().st_size == 0:
    APK = ROOT / "android" / "NamasteBuddha.apk"
LOCAL_BASES = ["http://127.0.0.1:8787", "http://127.0.0.1:8789"]
PUBLIC_BASE = (ROOT / "public_url.txt").read_text(encoding="ascii").strip().rstrip("/")

results: list[tuple[bool, str, str]] = []


def _console_safe(value) -> str:
    return str(value).encode("ascii", "replace").decode("ascii")


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((bool(ok), name, detail))
    print(("PASS" if ok else "FAIL"), _console_safe(name), _console_safe(detail))


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest().upper()


def hdr(headers: dict, name: str) -> str:
    """HTTP headers are case-insensitive; uvicorn lowercases them locally."""
    wanted = name.lower()
    for key, value in headers.items():
        if key.lower() == wanted:
            return str(value)
    return ""


# ---------------------------------------------------------------------------
# 1. Source-level requirement assertions
# ---------------------------------------------------------------------------
SOURCE_CHECKS = {
    "main.py": [
        "Invoice number (optional)", "_view_statement_pdf", "_stmt_data(self, d1, d2, category",
        "autologin.flag", '"LOGIN"', "reminder_enabled", "जारी गर्ने", "Namaste Accounting", "3650",
    ],
    "server.py": [
        "@app.get(\"/update\"", "_api_permission_gate",
        "/api/reminders/config", "IdempotencyConflict, backup_database, canonical_request_hash, get_db", "reminder_days",
        "category=None", "_stmt_kind(d1, d2, category",
        "BUSINESS_NAME", "s.name AS student_name", "/receipts/{token}/view.pdf",
        'X-Frame-Options"] = "SAMEORIGIN', '"X-Frame-Options": "SAMEORIGIN"',
        '"X-Content-Type-Options": "nosniff"',
        '"apk_url": f"{base}/NamasteBuddha.apk"', "/api/audit/export.csv",
    ],
    "invoices.py": [
        'BUSINESS_NAME = "Namaste Buddha Driving Training Center"', "_logo_path()",
        "custom_bill_no", "Bill No",
    ],
    "receipts.py": [
        'BUSINESS_NAME = "Namaste Buddha Driving Training Center"', "_logo_path()",
        "qrcode.QRCode", "custom_bill_no", "Bill No",
    ],
    "mobile.html": [
        'id="add-receipt-amount"', 'maxlength="10" pattern="[0-9]{10}"',
        "INVOICE NUMBER (OPTIONAL)", 'max="3650"', "openPdfViewer", "openQrScanner",
        "NamasteNative.openExternal", "All Students", "Namaste Accounting", "stmt-category", "जारी गर्ने",
        "PERMANENT_MANIFEST_URL", "normalizeUpdateCandidate", "selectUpdateCandidate", "updateAppVerified", "report-xlsx", "audit-xlsx",
        "module-student-suggest", "SEARCH STUDENT (type a name / phone / admission no.)", "id=\"st-list\" class=\"list\"",
        "class=\"card list\" id=\"rep-period-daily\"", "/api/audit/export.csv?from=",
        "function escAttr(", "have >= latest",
        "window.NamasteNative.updateAppVerified || window.NamasteNative.updateApp",
        "if (backup) backup.style.display", "data-id=\"${escAttr(s.id)}\"",
    ],
    "android/AndroidManifest.xml": [
        "android.permission.CAMERA",
    ],
}
for rel, needles in SOURCE_CHECKS.items():
    text = (ROOT / rel).read_text(encoding="utf-8", errors="ignore")
    for needle in needles:
        check("source:" + rel + ":" + needle[:40], needle in text)

for rel in ("main.py", "server.py", "mobile.html"):
    text = (ROOT / rel).read_text(encoding="utf-8", errors="ignore")
    check("legacy-name absent:" + rel,
          "MeroAccounting" not in text and "Mero Student" not in text)


FEATURE_SOURCE_CHECKS = {
    "main.py": [
        '"Show password"', "nepali_calendar.format_bs", "def show_calendar_dialog",
        "Driving packages", "Enable / Disable",
        "Student section is gallery-only", "issued_by",
        "def _view_pdf(", "pypdfium2", "Pick any date", "Choose any date",
        "Theme and logout stay at the very bottom", "HAS_PDFIUM",
        "def date_entry(", "Sort: Newest first",
        "CASE WHEN LOWER(TRIM(a.status)) LIKE 'present%'", "display_label(",
        "CUSTOM BILL NO (OPTIONAL)", "clean_custom_bill_no",
    ],
    "server.py": [
        "active: int | None = 1",
        "INSERT INTO courses(name,type,duration_days,fee,description,active,issued_by)",
        'values["issued_by"] = user.get("full_name") or user["username"]',
        "INSERT INTO expenses(category, amount, date, description, vendor, method, status, issued_by)",
        "INSERT INTO incomes(category, amount, date, description, source, method, status, issued_by)",
        "INSERT INTO daily_attendance(student_id, course_id, date, status, check_in, check_out, notes, issued_by)",
        "INSERT INTO scheduling(student_id, instructor_id, vehicle_id, date, time, type, status, notes, issued_by)",
        "INSERT INTO license_tests(student_id, test_type, date, result, score, notes, issued_by)",
        "INSERT INTO vehicles(reg_no, type, model, insurance_date, fitness_date, status, notes, issued_by)",
        "INSERT INTO inventory(item, category, quantity, unit_price, supplier, min_stock, issued_by)",
        "WHERE active=1 AND COALESCE(deleted,0)=0 AND name LIKE ?",
        '@app.get("/api/reliability/status")',
        'if path.startswith("/api/reliability")',
        "const CACHE = 'namaste-shell-v4'", "SHELL.has(url.pathname)",
        '@app.get("/pdfjs/{filename}")', "pdfjs/pdf.min.js",
        'sort == "date"', "from branding import",
        "clean_custom_bill_no",
        "custom_bill_no: str = \"\"",
        "COALESCE(b.custom_bill_no,'') AS custom_bill_no",
    ],
    "mobile.html": [
        'data-pw-toggle="st-pass"', "data-perm=", "function applyUserScope",
        "function routeAllowed", 'id="date-lang-ne"', 'id="cal-lang-ne"',
        "const NP_MONTH_DAYS", "बैशाख", "जेठ", "function npNum",
        'list="module-package-list"', "c.active !== 0", "function refreshPackageSuggestions",
        "data-course-active=", "['issued_by','ISSUED BY','static']",
        "['Issued by', full.issued_by]",
        'id="edit-photo" type="file" accept="image/*"', 'capture="environment"',
        "photo_base64: state.studentEditPhoto || undefined",
        'id="dash-reliability-card" data-perm="__admin__"',
        "async function loadReliabilityCard",
        'id="a-custom-bill"', 'id="pay-custom-bill"', 'id="bill-custom-bill"', "cleanCustomBillNo",
        "custom_bill_no: cleanCustomBillNo",
        "const NB_QUEUE_KEY = 'nb_offline_queue'", "function nbQueueAdd",
        "async function nbQueueDrain", "function nbCachePut",
        "'Idempotency-Key': item.key", "window.addEventListener('online'",
        "✓OFFLINE:Saved on this device", "nb-offline-badge",
        "const NB_HEALTH_MS = 5 * 60 * 1000", "async function nbCheckServerHealth",
        'id="nb-server-notice"', "Connection is unavailable right now",
        "window.NBHealth", "setInterval(() => { nbCheckServerHealth(false); }, NB_HEALTH_MS)",
        "जडान अहिले उपलब्ध छैन", "Continue offline",
        'src="/pdfjs/pdf.min.js"', "function _nbPdfRenderPage", "pdfjsLib.getDocument",
        "id=\"pdf-prev\"", "id=\"pdf-next\"", "id=\"pdf-pages\"",
        "id=\"dtp-overlay\"", "function brandNumber", "const isPresent",
        "studentSort: 'date'", "studentsSortBtn",
        "function nbQueueMirror", "nbQueueMirror(item)", "queueId: item.id",
        "const visible = nbLocalApplyOverlay(path, cached);",
        "nbCachePut(path, data);\n    data = nbLocalApplyOverlay(path, data);",
        "if (state.token === NB_LOCAL_TOKEN)", "setInterval(() => { if (!document.hidden) nbSeedRefresh(); }, 60000)",
        "setInterval(() => { if (navigator.onLine) nbQueueDrain(); }, 15000)",
    ],
    "android/src/com/namastebuddha/app/OfflineStore.java": [
        "extends SQLiteOpenHelper", 'DB_NAME = "namaste_offline.db"',
        "PRAGMA journal_mode=WAL", "CREATE TABLE offline_records", "adoptLegacy",
    ],
    "android/src/com/namastebuddha/app/MainActivity.java": [
        'OfflineStore.get(MainActivity.this).putCache(scope, path, json)',
        'OfflineStore.get(MainActivity.this).put(scope, "snapshot", "singleton", json)',
        'OfflineStore.get(MainActivity.this).put(scope, "overlay", "singleton", json)',
        'private List<String> scanLocalSubnet(',
    ],
    "ops/make_apk_seed.py": [
        'PUBLIC_COURSE_KEYS = ("id", "name", "duration_days", "fee", "active", "deleted")',
        'conn.execute("PRAGMA query_only = ON")',
        "os.replace(temporary, path)",
    ],
    "ops/watchdog_v2.ps1": [
        "$GuardianIntervalSec = 300", "function Test-PublicHealth",
        "function Publish-AgentStatus", "SERVER_OK", "guardian_5m.log",
        "make_update_sheet.py",
    ],
    "ops/make_update_sheet.py": [
        'args = sys.argv[1:]', 'main("--live" in args, "--force-permanent" in args)',
        "LIVE_UPDATE_URL.txt", "base + \"/u\"", "def permanent_is_fresh",
    ],
    "sync_worker.py": [
        "class DryRunTransport", "def dry_run", "def load_pending",
        '"side_effects": "none (dry run)"',
    ],
    "ops/sync_dry_run.py": [
        "No database writes, no network", "SYNC_DRY_RUN.json",
    ],
    "database.py": [
        "v9 -> v10: attribution on every notes/description-bearing module",
        '"courses", "daily_attendance", "expenses", "incomes",',
        "SCHEMA_VERSION = 13",
        "custom_bill_no TEXT DEFAULT ''",
        '_add_column(conn, _table, "custom_bill_no"',
        "admission_time TEXT DEFAULT ''",
        '_add_column(conn, "students", "admission_time", "TEXT DEFAULT \'\'")',
    ],
    "nepali_calendar.py": [
        "BS_MONTHS_NP = (", "बैशाख", "जेठ", "NP_DIGIT_MAP",
        "def ad_to_bs", "def bs_to_ad",
    ],
    "branding.py": [
        "def display_number", "def display_label", "def display_filename",
        "def clean_custom_bill_no",
    ],
    "NamasteBuddha.spec": [
        "pypdfium2", "pdfium.dll", "pdfjs/pdf.min.js", "pdfjs/pdf.worker.min.js",
        "branding",
    ],
}
for rel in ("pdfjs/pdf.min.js", "pdfjs/pdf.worker.min.js", "pdfjs/LICENSE"):
    check("file:" + rel, (ROOT / rel).is_file() and (ROOT / rel).stat().st_size > 1000)

visible_version_checks = [
    ('"v" + APP_VERSION' not in (ROOT / "main.py").read_text(encoding="utf-8", errors="ignore")),
    ("v13.24" not in (ROOT / "mobile.html").read_text(encoding="utf-8", errors="ignore")),
]
check("visible-version:desktop/mobile labels removed", all(visible_version_checks))
for rel, needles in FEATURE_SOURCE_CHECKS.items():
    text = (ROOT / rel).read_text(encoding="utf-8", errors="ignore")
    for needle in needles:
        check("feature:" + rel + ":" + needle[:42], needle in text)

main_text = (ROOT / "main.py").read_text(encoding="utf-8", errors="ignore")
admission_camera = main_text.count('self.button(photo_frame, "Camera", capture_admission_photo')
student_camera = main_text.count('self.button(pf, "Camera"')
check("simplified:main.py:no camera buttons in admission or students",
      admission_camera == 0 and student_camera == 0,
      f"admission_camera={admission_camera}, student_camera={student_camera}")


class _InlineScriptParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.scripts = []
        self.current = None

    def handle_starttag(self, tag, attrs):
        if tag.lower() == "script" and not dict(attrs).get("src"):
            self.current = []

    def handle_data(self, data):
        if self.current is not None:
            self.current.append(data)

    def handle_endtag(self, tag):
        if tag.lower() == "script" and self.current is not None:
            self.scripts.append("".join(self.current))
            self.current = None


def _mobile_js_syntax():
    """Parse inline JS. ES2020 punctuation is down-levelled for esprima 4."""
    try:
        import esprima  # bundled with the project's Python runtime
    except Exception as exc:  # noqa: BLE001 - diagnostic detail for regression
        return False, "esprima unavailable: " + str(exc)
    parser = _InlineScriptParser()
    parser.feed((ROOT / "mobile.html").read_text(encoding="utf-8", errors="ignore"))
    if not parser.scripts:
        return False, "no inline scripts found"
    for script in parser.scripts:
        if not script.strip():
            continue
        compatible = re.sub(r"\?\.\[", "[", script)
        compatible = re.sub(r"\?\.(?=[A-Za-z_$])", ".", compatible)
        compatible = re.sub(r"\?\?", "||", compatible)
        try:
            esprima.parseScript(compatible, tolerant=False)
        except Exception as exc:  # noqa: BLE001 - report exact parse failure
            return False, f"{type(exc).__name__}: {str(exc)[:300]}"
    return True, f"scripts={len(parser.scripts)} chars={sum(len(s) for s in parser.scripts)}"


js_ok, js_detail = _mobile_js_syntax()
check("mobile:inline JavaScript parses", js_ok, js_detail)

sys.path.insert(0, str(ROOT))
import nepali_calendar as npc  # noqa: E402 - path prepared above

check("calendar:BS 2000-01-01 anchor",
      npc.bs_to_ad(2000, 1, 1).isoformat() == "1943-04-14")
check("calendar:AD 2024-01-27 to BS",
      npc.ad_to_bs("2024-01-27") == (2080, 10, 13))
check("calendar:Nepali format",
      npc.format_bs("2026-11-22") == "आइतबार, मंसिर ६, २०८३")
check("calendar:Nepali digits and month names",
      npc.np_number(2083) == "२०८३" and npc.BS_MONTHS_NP[0] == "बैशाख"
      and npc.BS_MONTHS_NP[1] == "जेठ")

schema_db = sqlite3.connect("file:" + str(DB) + "?mode=ro", uri=True)
try:
    course_cols = {row[1] for row in schema_db.execute("PRAGMA table_info(courses)")}
    attribution_tables = ("courses", "daily_attendance", "expenses", "incomes",
                          "inquiries", "assets", "services", "inventory",
                          "scheduling", "license_tests", "vehicles", "staff_attendance")
    missing_attribution = []
    for _table in attribution_tables:
        _cols = {row[1] for row in schema_db.execute(f"PRAGMA table_info({_table})")}
        if "issued_by" not in _cols:
            missing_attribution.append(_table)
finally:
    schema_db.close()
check("schema:courses active column", "active" in course_cols)
check("schema:issued_by on attribution tables", not missing_attribution,
      "missing=" + ",".join(missing_attribution))


# ---------------------------------------------------------------------------
# 2. HTTP route checks (desktop, phone, public HTTPS)
# ---------------------------------------------------------------------------
PUBLIC_PATHS = [
    "/health", "/login", "/mobile", "/dashboard", "/tunnel_url.txt",
    "/install", "/update", "/u", "/api/app/version",
]


def fresh_public_base() -> str:
    """Re-read the published origin after an account-less tunnel rotation."""
    try:
        return (ROOT / "public_url.txt").read_text(encoding="ascii").strip().rstrip("/")
    except OSError:
        return ""


def http(base: str, path: str, token: str | None = None, method: str = "GET",
         payload=None, timeout: int = 25):
    global PUBLIC_BASE
    data = None
    headers = {"Accept": "*/*"}
    if token:
        headers["Authorization"] = "Bearer " + token
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    candidates = [base]
    for _ in range(2):
        current = candidates[-1]
        req = urllib.request.Request(current + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as exc:
            refreshed = fresh_public_base()
            if (exc.code >= 500 and current.startswith("https://") and refreshed
                    and refreshed != current and refreshed not in candidates):
                PUBLIC_BASE = refreshed
                candidates.append(refreshed)
                continue
            return exc.code, dict(exc.headers), exc.read()
        except Exception as exc:  # noqa: BLE001 - regression report, not production
            refreshed = fresh_public_base()
            if (current.startswith("https://") and refreshed
                    and refreshed != current and refreshed not in candidates):
                PUBLIC_BASE = refreshed
                candidates.append(refreshed)
                continue
            return 0, {}, str(exc).encode("utf-8", "ignore")
    return 0, {}, b"public origin unreachable after tunnel refresh"


for base in LOCAL_BASES + [PUBLIC_BASE]:
    label = "local" if base.startswith("http://127") else "public"
    for path in PUBLIC_PATHS:
        status, _, body = http(base, path)
        check(f"http:{label}:{path}", status == 200, f"status={status} bytes={len(body)}")

status, _, login_html = http(PUBLIC_BASE, "/login")
check("login:visible LOGIN button", status == 200 and b"LOGIN" in login_html)
status, _, mobile_html = http(PUBLIC_BASE, "/mobile")
check("mobile: All Students / Namaste Accounting", status == 200
      and "All Students".encode() in mobile_html
      and "Namaste Accounting".encode() in mobile_html)

apk_hash = sha256_bytes(APK.read_bytes())
apk_size = APK.stat().st_size

# The APK must contain the declared launcher activity in packaged bytecode.
# Icon/signature/hash checks alone cannot detect an app whose classes were
# omitted from DEX; that produces a silent install-with-no-launch failure.
_native_manifest = (ROOT / "android-native/app/build/intermediates/merged_manifest/release/"
                    "processReleaseMainManifest/AndroidManifest.xml")
if not _native_manifest.is_file():
    _native_manifest = ROOT / "android-native/app/src/main/AndroidManifest.xml"
_launcher = None
if _native_manifest.is_file():
    _manifest_text = _native_manifest.read_text(encoding="utf-8", errors="ignore")
    _lm = re.search(r'android:name="([^"]+MainActivity)"', _manifest_text)
    _pm = re.search(r'\bpackage="([^"]+)"', _manifest_text)
    _package = _pm.group(1) if _pm else "com.namastebuddha.nativeapp"
    if _lm:
        _raw_launcher = _lm.group(1)
        if _raw_launcher.startswith("."):
            _launcher = _package + _raw_launcher
        elif "." not in _raw_launcher:
            _launcher = _package + "." + _raw_launcher
        else:
            _launcher = _raw_launcher
_dex_hits = 0
if _launcher and APK.is_file():
    _descriptor = ("L" + _launcher.replace(".", "/") + ";").encode("ascii")
    with zipfile.ZipFile(APK) as _archive:
        for _entry in _archive.namelist():
            if re.fullmatch(r"classes(?:-\d+)?\.dex", _entry) and _descriptor in _archive.read(_entry):
                _dex_hits += 1
check("apk:launcher_class_in_dex", bool(_launcher) and _dex_hits > 0,
      f"activity={_launcher} dex_hits={_dex_hits}")

status, _, version_body = http(PUBLIC_BASE, "/api/app/version")
try:
    ver = json.loads(version_body.decode("utf-8"))
except Exception:
    ver = {}
_native_gradle = ROOT / "android-native" / "app" / "build.gradle"
if _native_gradle.is_file():
    _version_source = _native_gradle.read_text(encoding="utf-8", errors="ignore")
    _want_code = int(re.search(r'versionCode\s+(\d+)', _version_source).group(1))
    _want_name = re.search(r'versionName\s+[\'"]([^\'"]+)', _version_source).group(1)
else:
    _manifest = (ROOT / "android" / "AndroidManifest.xml").read_text(encoding="utf-8", errors="ignore")
    _want_code = int(re.search(r'android:versionCode="(\d+)"', _manifest).group(1))
    _want_name = re.search(r'android:versionName="([^"]+)"', _manifest).group(1)
check("version:code/name", ver.get("version_code") == _want_code and ver.get("version_name") == _want_name,
      f"code={ver.get('version_code')} name={ver.get('version_name')} expected={_want_code}/{_want_name}")
check("version:apk metadata", ver.get("apk_size") == apk_size
      and str(ver.get("push_token", "")).lower() == apk_hash[:16].lower(),
      f"size={ver.get('apk_size')} bytes")

status, _, update_html = http(PUBLIC_BASE, "/update")
update_text = update_html.decode("utf-8", "ignore")
check("update:device routing page", status == 200
      and "UNIVERSAL UPDATE LINK" in update_text
      and "Add to Home Screen" in update_text
      and apk_hash in update_text)

status, _, delivered_apk = http(PUBLIC_BASE, "/download/NamasteBuddha.apk", timeout=60)
check("apk:public download hash", status == 200 and sha256_bytes(delivered_apk) == apk_hash,
      f"bytes={len(delivered_apk)} sha256={sha256_bytes(delivered_apk)}")


# ---------------------------------------------------------------------------
# 3. Temporary authenticated sessions (no password changes)
# ---------------------------------------------------------------------------
now = datetime.datetime.now().isoformat(timespec="seconds")
later = (datetime.datetime.now() + datetime.timedelta(hours=1)).isoformat(timespec="seconds")
tokens: dict[str, str] = {}
conn = sqlite3.connect(str(DB))
try:
    for label, user_id in (("admin", 1), ("staff", 60)):
        token = "QA_FINAL_" + uuid.uuid4().hex
        tokens[label] = token
        conn.execute(
            "INSERT INTO api_sessions(token_hash,user_id,device_name,created_at,expires_at,last_used_at) "
            "VALUES(?,?,?,?,?,?)",
            (hashlib.sha256(token.encode()).hexdigest(), user_id,
             "final-regression-qa", now, later, now),
        )
    conn.commit()
finally:
    conn.close()


def cleanup_sessions() -> None:
    if not tokens:
        return
    c = sqlite3.connect(str(DB))
    try:
        c.executemany(
            "DELETE FROM api_sessions WHERE token_hash=?",
            [(hashlib.sha256(t.encode()).hexdigest(),) for t in tokens.values()],
        )
        c.commit()
    finally:
        c.close()


PERMISSION_CASES = [
    ("admin", "/api/users", "GET", None, 200),
    ("admin", "/api/audit/export.csv", "GET", None, 200),
    ("admin", "/api/reminders/config", "GET", None, 200),
    ("admin", "/api/dashboard", "GET", None, 200),
    ("admin", "/api/reliability/status", "GET", None, 200),
    ("staff", "/api/students?limit=1", "GET", None, 200),
    ("staff", "/api/payments", "GET", None, 200),
    ("staff", "/api/records?table=billing&limit=1", "GET", None, 200),
    ("staff", "/api/reminders/due", "GET", None, 200),
    ("staff", "/api/users", "GET", None, 403),
    ("staff", "/api/audit/export.csv", "GET", None, 403),
    ("staff", "/api/reminders/config", "GET", None, 403),
    ("staff", "/api/reliability/status", "GET", None, 403),
    ("staff", "/api/courses", "GET", None, 200),
    ("staff", "/api/records?table=audit_log", "GET", None, 403),
    ("staff", "/api/records/users", "POST", {}, 403),
    ("staff", "/api/payments/1", "PATCH", {}, 403),
    ("staff", "/api/billing/7", "PATCH", {}, 403),
    ("staff", "/api/billing/7", "DELETE", None, 403),
    ("staff", "/api/payments/1/reverse", "POST", {}, 403),
    (None, "/api/users", "GET", None, 401),
    (None, "/api/reliability/status", "GET", None, 401),
]

try:
    for base in LOCAL_BASES:
        label = "8787" if "8787" in base else "8789"
        for who, path, method, payload, expected in PERMISSION_CASES:
            status, _, _ = http(base, path, tokens.get(who), method, payload)
            check(f"perm:{label}:{who or 'anon'}:{method}:{path}",
                  status == expected, f"expected={expected} got={status}")

    admin = tokens["admin"]
    ro = sqlite3.connect("file:" + str(DB) + "?mode=ro", uri=True)
    try:
        student_name = ro.execute(
            "SELECT name FROM students WHERE TRIM(COALESCE(name,''))<>'' ORDER BY id LIMIT 1"
        ).fetchone()[0]
        payment_id = ro.execute("SELECT payment_id FROM receipts ORDER BY id DESC LIMIT 1").fetchone()[0]
    finally:
        ro.close()

    functional = [
        "/api/dashboard", "/api/debtors", "/api/students?limit=1",
        "/api/payments", "/api/billing", "/api/reminders/due",
        "/api/suggest?kind=student&q=" + urllib.parse.quote(str(student_name)[:4]),
        "/api/receipts/by-payment/" + str(payment_id),
    ]
    for path in functional:
        status, _, body = http(PUBLIC_BASE, path, admin, timeout=35)
        check("api:functional:" + path.split("?")[0], status == 200 and len(body) > 0,
              f"status={status} bytes={len(body)}")

    status, _, link_body = http(PUBLIC_BASE,
                                "/api/statement-link?from=2026-01-01&to=2026-12-31",
                                admin, timeout=35)
    try:
        link = json.loads(link_body.decode("utf-8"))["url"]
    except Exception:
        link = ""
    status, pdf_headers, pdf = http(PUBLIC_BASE, link, timeout=60)
    inline_headers = (hdr(pdf_headers, "X-Frame-Options") == "SAMEORIGIN"
                      and hdr(pdf_headers, "X-Content-Type-Options") == "nosniff")
    check("api:statement pdf", status == 200 and pdf[:4] == b"%PDF" and inline_headers,
          f"status={status} bytes={len(pdf)} inline_headers={inline_headers}")

    status, _, report_link_body = http(PUBLIC_BASE, "/api/reports/summary-link", admin, timeout=35)
    try:
        report_link = json.loads(report_link_body.decode("utf-8"))["url"]
    except Exception:
        report_link = ""
    status, report_headers, report_pdf = http(PUBLIC_BASE, report_link, timeout=60)
    report_inline = (hdr(report_headers, "X-Frame-Options") == "SAMEORIGIN"
                     and hdr(report_headers, "X-Content-Type-Options") == "nosniff")
    check("api:report pdf", status == 200 and report_pdf[:4] == b"%PDF" and report_inline,
          f"status={status} bytes={len(report_pdf)} inline_headers={report_inline}")

    xlsx_paths = [
        "/api/reports/summary.xlsx",
        "/api/statement.xlsx?from=2026-01-01&to=2026-12-31",
        "/api/audit/export.xlsx?from=2026-01-01&to=2026-12-31",
    ]
    for xlsx_path in xlsx_paths:
        status, _, xlsx = http(PUBLIC_BASE, xlsx_path, admin, timeout=60)
        valid_zip = False
        try:
            with zipfile.ZipFile(io.BytesIO(xlsx)) as zf:
                valid_zip = zf.testzip() is None and "xl/workbook.xml" in zf.namelist()
        except Exception:
            valid_zip = False
        check("api:xlsx:" + xlsx_path.split("?")[0], status == 200 and valid_zip,
              f"status={status} bytes={len(xlsx)} zip={valid_zip}")

    status, _, receipt_body = http(PUBLIC_BASE,
                                   "/api/receipts/by-payment/" + str(payment_id), admin)
    try:
        page_url = json.loads(receipt_body.decode("utf-8"))["page_url"]
    except Exception:
        page_url = ""
    status, _, receipt_page = http(PUBLIC_BASE, page_url, timeout=35)
    check("api:receipt page", status == 200 and len(receipt_page) > 100,
          f"status={status} bytes={len(receipt_page)}")

    receipt_token = page_url.rstrip("/").split("/")[-1] if page_url else ""
    if receipt_token:
        status, view_headers, view_pdf = http(
            PUBLIC_BASE, "/receipts/" + receipt_token + "/view.pdf", timeout=60)
        inline_receipt = (view_pdf[:4] == b"%PDF"
                          and hdr(view_headers, "Content-Disposition").startswith("inline")
                          and hdr(view_headers, "X-Frame-Options") == "SAMEORIGIN"
                          and hdr(view_headers, "X-Content-Type-Options") == "nosniff")
        check("api:receipt inline pdf", status == 200 and inline_receipt,
              f"status={status} bytes={len(view_pdf)} inline={inline_receipt}")

        status, _, qr_png = http(PUBLIC_BASE,
                                 "/receipts/" + receipt_token + "/qr.png", timeout=35)
        decoded_qr = ""
        qr_ok = False
        if status == 200 and qr_png[:4] == b"\x89PNG":
            try:
                import cv2
                import numpy as np
                img = cv2.imdecode(np.frombuffer(qr_png, dtype=np.uint8), cv2.IMREAD_COLOR)
                decoded_qr = cv2.QRCodeDetector().detectAndDecode(img)[0]
            except Exception as exc:
                decoded_qr = f"{type(exc).__name__}: {exc}"
            decoded_path = urllib.parse.urlsplit(decoded_qr).path.rstrip("/")
            qr_ok = decoded_path in (
                "/receipts/" + receipt_token,
                "/receipts/" + receipt_token + "/admission",
            )
        # A receipt with an admission form must encode the customer form route;
        # older receipts without one retain the public receipt fallback.
        check("api:receipt qr decodes to public receipt or admission", qr_ok,
              f"status={status} bytes={len(qr_png)} decoded={decoded_qr[:90]}")

    status, headers, tts = http(PUBLIC_BASE,
                                "/api/tts.mp3?lang=ne&text=" + urllib.parse.quote("जारी गर्ने"),
                                timeout=35)
    check("api:neural voice reachable or clean fallback",
          status == 200 or status in (502, 503),
          f"status={status} type={headers.get('Content-Type', '')} bytes={len(tts)}")
finally:
    cleanup_sessions()

c = sqlite3.connect("file:" + str(DB) + "?mode=ro", uri=True)
try:
    remaining = c.execute(
        "SELECT COUNT(*) FROM api_sessions WHERE device_name='final-regression-qa'"
    ).fetchone()[0]
finally:
    c.close()
check("qa:sessions cleaned", remaining == 0, f"remaining={remaining}")

# Printed QR destinations must match the generated manifest. When the permanent
# mirror is stale, every public sheet intentionally points at the live /u page.
try:
    import cv2  # available in the project's bundled Python
    manifest = json.loads((ROOT / "ops" / "published" / "update_manifest.json").read_text(
        encoding="utf-8"))
    expected_public = str(manifest.get("universal_update") or "").strip()

    def decode_with_refresh(png: Path, url_file: Path):
        """A rotating quick tunnel can rewrite the sheet while QA reads it."""
        decoded = ""
        expected = url_file.read_text(encoding="ascii").strip()
        for attempt in range(3):
            image = cv2.imread(str(png))
            decoded = cv2.QRCodeDetector().detectAndDecode(image)[0] if image is not None else ""
            expected = url_file.read_text(encoding="ascii").strip()
            if decoded == expected:
                return True, decoded, expected
            time.sleep(2)
        return False, decoded, expected

    live_ok, live_qr, expected_live = decode_with_refresh(
        ROOT / "ops" / "published" / "LIVE-UPDATE.png",
        ROOT / "ops" / "published" / "LIVE_UPDATE_URL.txt",
    )
    check("qr:live sheet decodes", live_ok,
          f"decoded={live_qr[:80]} expected={expected_live[:80]}")
    perm_qr = cv2.QRCodeDetector().detectAndDecode(cv2.imread(
        str(ROOT / "ops" / "published" / "UNIVERSAL-UPDATE.png")))[0]
    check("qr:permanent sheet decodes", perm_qr == expected_public,
          f"decoded={perm_qr[:80]} expected={expected_public[:80]}")
    check("qr:manifest apk hash", str(manifest.get("apk_sha256", "")).upper()
          == sha256_bytes(APK.read_bytes()), "manifest must identify the shipped APK")
except Exception as exc:
    check("qr:decode", False, f"{type(exc).__name__}: {str(exc)[:120]}")

failed = [r for r in results if not r[0]]
print("TOTAL", len(results), "FAILURES", len(failed))
if failed:
    for _, name, detail in failed[:20]:
        print("FAILED_DETAIL", name, detail)
raise SystemExit(1 if failed else 0)
