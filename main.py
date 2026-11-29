import tkinter as tk
from tkinter import ttk, messagebox, filedialog, simpledialog
import sqlite3, os, json, io, datetime, calendar, csv, hashlib, webbrowser, tempfile, threading, shutil, random, string, sys, faulthandler, subprocess, time, re, traceback
from database import (
    init_db, get_db, DB_PATH, hash_password, verify_password, needs_rehash,
    validate_password, backup_database, restore_database, validate_database,
    get_setting, set_setting, record_audit, record_audit_on_connection, user_count, delete_student_cascade,
    MERO_COURSES, find_course_name_match, find_mero_package,
    find_mero_package_identity, is_authoritative_mero_course,
    is_valid_mero_duration, mero_package_key, tombstone_course_keys,
)
from translations import Lang
import nepali_calendar
from money import D, compute_total, compute_due, compute_credit, fmt
from ledger import record_payment, record_payment_on_connection, student_financials, delete_payment, delete_invoice
from receipts import BUSINESS_NAME, render_receipt, get_receipt_for_payment, render_missing_receipts
from invoices import render_invoice, get_invoice_files, INVOICE_DIR, invoice_summary, render_missing_invoices
from branding import display_number, display_label, clean_custom_bill_no
from admission_form import AdmissionFormWindow
import onedrive_sync
from sync_worker import relay_runtime_status
from cloud_backup import (
    FolderBackup, GoogleDriveClient, add_storage_account, authorize_storage_account,
    choose_account_for_upload, create_drive_job, disconnect_storage_account, get_storage_dashboard,
    list_connected_account_labels, list_drive_jobs, list_storage_accounts, process_drive_jobs_once,
    save_account_meta, save_allocation_settings, storage_overview,
    _load_config as cloud_config, _save_config as save_cloud_config, _safe_cloud_error,
    TOKEN_DIR as CLOUD_TOKEN_DIR,
)

HAS_PIL = False
try:
    from PIL import Image, ImageTk, ImageDraw, ImageFont
    HAS_PIL = True
except:
    pass

# Open-source in-app PDF renderer (Apache-2.0 OR BSD-3-Clause).
# If it is unavailable in a build, _view_pdf() falls back to the OS viewer.
HAS_PDFIUM = False
pdfium = None
try:
    import pypdfium2 as pdfium
    HAS_PDFIUM = True
except Exception:
    pdfium = None

HAS_WIN32PRINT = False
try:
    import win32print
    import win32ui
    HAS_WIN32PRINT = True
except:
    pass

def normalize_phone10(value):
    """Keep only digits, at most 10 characters — shared by desktop and API."""
    return re.sub(r"\D", "", str(value or ""))[:10]


def valid_phone10(value):
    s = str(value or "").strip()
    return not s or re.fullmatch(r"\d{10}", s) is not None


def invoice_status_text(stored, date_s, due, paid):
    stored = str(stored or "").strip()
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


def attach_text_limit(entry, master, limit=200, digits_only=False):
    """Real-time validation on a Tk entry: enforced as the user types."""
    def guard(proposed):
        if len(proposed) > limit:
            return False
        return not digits_only or proposed == "" or proposed.isdigit()
    try:
        entry.configure(validate="key", validatecommand=(master.register(guard), "%P"))
    except Exception:
        pass
    return entry


def _resource_path(relative_path):
    for attr in ("_MEIPASS", "_MEIPASS2"):
        try:
            base_path = getattr(sys, attr)
            break
        except AttributeError:
            base_path = None
    if base_path is None:
        base_path = os.path.dirname(os.path.abspath(__file__))
    fp = os.path.join(base_path, relative_path)
    if os.path.exists(fp):
        return fp
    return os.path.join(base_path, relative_path)

def _prepare_cloud_target(candidates):
    for candidate in candidates:
        try:
            if not os.path.isdir(candidate):
                continue
            target = os.path.join(candidate, "NAMASTE BUDDHA")
            os.makedirs(target, exist_ok=True)
            if os.path.isdir(target):
                return target
        except OSError:
            continue
    return ""


def _find_google_drive_folder():
    """Return a backup folder inside a mounted Google Drive, or ''."""
    home = os.environ.get("USERPROFILE", "")
    candidates = []
    if home:
        candidates.extend([
            os.path.join(home, "Google Drive"),
            os.path.join(home, "My Drive"),
            os.path.join(home, "GoogleDrive"),
        ])
    for letter in "GHIJ":
        candidates.append(os.path.join(f"{letter}:\\", "My Drive"))
    return _prepare_cloud_target(candidates)


def _find_cloud_folder():
    """Return a writable backup folder inside Google Drive, then OneDrive."""
    folder = _find_google_drive_folder()
    if folder:
        return folder
    home = os.environ.get("USERPROFILE", "")
    candidates = []
    if home:
        candidates.append(os.path.join(home, "OneDrive"))
    return _prepare_cloud_target(candidates)


def _try_load_logo(parent, size, bg):
    for fn in ["icon/main logo.jpeg", "main logo.jpeg", "logo.png",
               "namaste logo.jpeg", "namaste-logo.jpeg", "logo.jpg", "erp.ico"]:
        fp = _resource_path(fn)
        if os.path.exists(fp):
            try:
                if HAS_PIL:
                    img = ImageTk.PhotoImage(Image.open(fp).resize((size, size)))
                elif fn.endswith(".png"):
                    img = tk.PhotoImage(file=fp)
                else:
                    continue
                lbl = tk.Label(parent, image=img, bg=bg)
                lbl.image = img
                return lbl
            except Exception:
                continue
    return None

THEMES = {
    "dark": {"bg":"#050505","fg":"#f5f5f5","card":"#101010","accent":"#1a1a1a",
             "highlight":"#d9232e","sidebar":"#000000","input":"#161616","success":"#27ae60","danger":"#e74c3c","warning":"#f5b041"},
    "light":{"bg":"#f0f2f5","fg":"#1a1a2e","card":"#ffffff","accent":"#0f3460",
             "highlight":"#e94560","sidebar":"#e8eaf0","input":"#ffffff","success":"#27ae60","danger":"#e74c3c","warning":"#f39c12"}
}

APP_NAME = "Namaste Buddha"
APP_VERSION = "13.40"
APP_BUILD = 52
_SETTING_MISSING = object()

COURSE_TYPES = list(dict.fromkeys(row[1] for row in MERO_COURSES))
PAYMENT_METHODS = ["Cash","Bank Transfer","Digital Payment","Cheque","Other"]
ATTENDANCE_STATUS = ["Present","Absent","Late","Leave"]
BLOOD_GROUPS = ["A+","A-","B+","B-","AB+","AB-","O+","O-"]
LICENSE_CATEGORIES = ["A (Motorcycle)","B (Car/Jeep)","C (Truck)","D (Bus)","E (Scooter)","F (Other)"]

def make_id(prefix="INV", length=8):
    return prefix + ''.join(random.choices(string.digits, k=length))


def _aggregate_metrics(conn, table, value_column, metrics):
    """Evaluate same-table SUM/COUNT metrics in one table scan."""
    expressions = []
    params = []
    for index, (condition, values) in enumerate(metrics):
        expressions.append(
            f"COALESCE(SUM(CASE WHEN {condition} THEN {value_column} ELSE 0 END),0) AS v{index}"
        )
        params.extend(values)
    row = conn.execute(
        f"SELECT {', '.join(expressions)} FROM {table}", tuple(params)
    ).fetchone()
    return tuple(row)


def _dashboard_financials(conn, today_d):
    """Dashboard totals/series with one payments scan and one expenses scan."""
    today_s = today_d.isoformat()
    month_start_s = today_d.replace(day=1).isoformat()
    prev_month = today_d.replace(day=1) - datetime.timedelta(days=1)
    prev_month_start_s = prev_month.replace(day=1).isoformat()
    prev_month_end_s = today_d.replace(day=1).isoformat()
    year_start_s = today_d.replace(month=1, day=1).isoformat()
    prev_year_start_s = today_d.replace(year=today_d.year - 1, month=1, day=1).isoformat()
    prev_year_end_s = today_d.replace(year=today_d.year - 1, month=12, day=31).isoformat()

    month_ranges = []
    for i in range(12, -1, -1):
        d = today_d.replace(day=1)
        if i > 0:
            for _ in range(i):
                d = d.replace(day=1) - datetime.timedelta(days=1)
                d = d.replace(day=1)
        ms = d.isoformat()
        if i == 0:
            me = (today_d + datetime.timedelta(days=1)).isoformat()
        else:
            nd = (d.replace(month=d.month + 1, day=1) if d.month < 12
                  else d.replace(year=d.year + 1, month=1, day=1))
            me = nd.isoformat()
        month_ranges.append((d.strftime("%b %Y"), ms, me))
    year_ranges = []
    for i in range(4, -1, -1):
        year = today_d.year - i
        year_ranges.append((str(year), datetime.date(year, 1, 1).isoformat(),
                            datetime.date(year, 12, 31).isoformat()))

    payment_metrics = [
        ("date=? AND status='Posted'", (today_s,)),
        ("date>=? AND status='Posted'", (month_start_s,)),
        ("date>=? AND date<? AND status='Posted'", (prev_month_start_s, prev_month_end_s)),
        ("date>=? AND status='Posted'", (year_start_s,)),
        ("date>=? AND date<=? AND status='Posted'", (prev_year_start_s, prev_year_end_s)),
        ("status='Posted'", ()),
    ]
    payment_names = ["today_rev", "month_rev", "prev_month_rev", "year_rev",
                     "prev_year_rev", "lifetime_rev"]
    for index, (_, start, end) in enumerate(month_ranges):
        payment_metrics.append(("date>=? AND date<? AND status='Posted'", (start, end)))
        payment_names.append(f"month_{index}")
    for index, (_, start, end) in enumerate(year_ranges):
        payment_metrics.append(("date>=? AND date<=? AND status='Posted'", (start, end)))
        payment_names.append(f"year_{index}")

    expense_metrics = [
        ("date=?", (today_s,)),
        ("date>=?", (month_start_s,)),
        ("1=1", ()),
    ]
    expense_names = ["today_exp", "month_exp", "lifetime_exp"]
    result = dict(zip(payment_names, _aggregate_metrics(conn, "payments", "amount", payment_metrics)))
    result.update(dict(zip(expense_names, _aggregate_metrics(conn, "expenses", "amount", expense_metrics))))
    result["month_data"] = [(label, result[f"month_{index}"])
                            for index, (label, _, _) in enumerate(month_ranges)]
    result["year_data"] = [(label, result[f"year_{index}"])
                           for index, (label, _, _) in enumerate(year_ranges)]
    return result


def _dashboard_enrollments(conn, today_d):
    """Thirty daily counts with one grouped scan instead of thirty queries."""
    start = (today_d - datetime.timedelta(days=29)).isoformat()
    rows = conn.execute(
        """SELECT admission_date, COUNT(*) FROM students
           WHERE admission_date>=? AND admission_date<=?
           GROUP BY admission_date""",
        (start, today_d.isoformat()),
    ).fetchall()
    counts = {row[0]: row[1] for row in rows}
    return [((today_d - datetime.timedelta(days=i)).strftime("%d %b"),
             counts.get((today_d - datetime.timedelta(days=i)).isoformat(), 0))
            for i in range(29, -1, -1)]


# ---- Shared read-only suggestion providers ---------------------------------
# Every provider opens its own short-lived connection and returns plain display
# strings. They never write to the database or change a bound StringVar, so the
# existing save/validation code keeps full control of the final value.
def suggest_students(term="", limit=12, style="detail", active_only=False):
    term = str(term or "").strip()
    if not term:
        return []
    like = "%" + term + "%"
    where = "status='Active' AND " if active_only else ""
    conn = get_db()
    try:
        rows = conn.execute(
            f"""SELECT id, name, admission_no, phone FROM students
                WHERE {where}(name LIKE ? OR admission_no LIKE ? OR phone LIKE ?)
                ORDER BY name COLLATE NOCASE, id LIMIT ?""",
            (like, like, like, max(limit * 4, 48)),
        ).fetchall()
    finally:
        conn.close()
    totals = {}
    for r in rows:
        key = (r[1] or "").strip().casefold()
        totals[key] = totals.get(key, 0) + 1
    used = {}
    out = []
    for r in rows:
        sid, name, admission, phone = r[0], r[1] or "", r[2] or "", r[3] or ""
        key = name.strip().casefold()
        used[key] = used.get(key, 0) + 1
        display = name
        if totals.get(key, 0) > 1:
            n = used[key] - 1
            letters = ""
            while True:
                letters = chr(ord("A") + n % 26) + letters
                n = n // 26 - 1
                if n < 0:
                    break
            display = f"{name} {letters}"
        if style == "name":
            value = display
        elif style == "phone":
            value = phone
        elif style == "attendance":
            value = f"{sid}: {display}"
        elif style == "picker":
            value = f"{sid}:{display} ({admission})"
        else:
            value = f"{sid}:{display} ({admission}) — {phone}"
        if value and len(out) < limit:
            out.append(value)
    return out


def selectable_mero_course_rows(conn, name_like=None):
    """Return live catalogue identities with valid, possibly custom durations."""
    deleted_keys = tombstone_course_keys(conn)
    sql = ("SELECT id,name,type,duration_days,fee FROM courses "
           "WHERE active=1 AND COALESCE(deleted,0)=0")
    params = ()
    if name_like is not None:
        sql += " AND name LIKE ?"
        params = (name_like,)
    rows = conn.execute(sql + " ORDER BY name COLLATE NOCASE, id", params).fetchall()
    return [
        row for row in rows
        if mero_package_key(row[1]) not in deleted_keys
        and is_authoritative_mero_course(row[1], row[2], row[3])
    ]


def resolve_mero_package_fields(name, course_type, duration_days, *, editing=False):
    """Validate desktop input, preserving duration only for an existing row."""
    name = str(name or "").strip()
    if not name:
        raise ValueError("Course name is required")
    try:
        if isinstance(duration_days, bool):
            raise ValueError
        duration = int(duration_days)
        if isinstance(duration_days, float) and duration_days != duration:
            raise ValueError
    except (TypeError, ValueError, OverflowError):
        raise ValueError("Duration must be a whole number of days")
    if not is_valid_mero_duration(duration):
        raise ValueError("Duration must be between 1 and 3650 days")
    spec = (
        find_mero_package_identity(name, course_type)
        if editing else find_mero_package(name, course_type, duration)
    )
    if spec is None:
        raise ValueError(
            "Only authoritative Mero Driving packages may be saved; "
            + ("name and type must match the catalogue." if editing
               else "name, type and duration must match the catalogue.")
        )
    return spec["name"], spec["type"], duration if editing else spec["duration_days"]


def save_driving_package(conn, *, course_id, name, course_type, duration_days,
                         fee, description, active, issued_by):
    """Persist a desktop package create/edit without touching related ledgers."""
    if course_id:
        current = conn.execute("SELECT deleted FROM courses WHERE id=?", (course_id,)).fetchone()
        if not current or int(current[0] or 0):
            raise ValueError("This package was deleted and cannot be changed or restored.")
    existing = find_course_name_match(conn, name, exclude_id=course_id)
    if existing:
        if int(existing["deleted"] or 0):
            raise ValueError("A deleted package with this name is permanently preserved.")
        raise sqlite3.IntegrityError("A course with this name already exists.")
    name, course_type, duration_days = resolve_mero_package_fields(
        name, course_type, duration_days, editing=bool(course_id),
    )
    if course_id:
        cur = conn.execute(
            "UPDATE courses SET name=?,type=?,duration_days=?,fee=?,description=?,active=?,issued_by=? "
            "WHERE id=? AND COALESCE(deleted,0)=0",
            (name, course_type, duration_days, float(fee), description, int(active),
             issued_by, course_id),
        )
        if cur.rowcount != 1:
            raise ValueError("This package was deleted and cannot be changed or restored.")
    else:
        conn.execute(
            "INSERT INTO courses(name,type,duration_days,fee,description,active,issued_by) "
            "VALUES(?,?,?,?,?,?,?)",
            (name, course_type, duration_days, float(fee), description, int(active), issued_by),
        )
    return name


def save_enrollment_record(*, enrollment_id=None, student_id, course_id, start_date, end_date,
                           status, fee, discount, deposit=0, idempotency_key=None,
                           issued_by="system"):
    """Save an enrollment while keeping recorded payments immutable."""
    from server import _sync_latest_enrollment_summary

    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        current = None
        if enrollment_id:
            current = conn.execute(
                "SELECT * FROM student_courses WHERE id=?", (enrollment_id,),
            ).fetchone()
            if not current:
                raise ValueError("Enrollment not found")
            if int(student_id) != int(current["student_id"]):
                raise ValueError("An enrollment cannot be moved to another student.")
        sid = int(current["student_id"] if current else student_id)
        if not conn.execute("SELECT id FROM students WHERE id=?", (sid,)).fetchone():
            raise ValueError("Student not found")
        cid = int(course_id)
        course = conn.execute("SELECT * FROM courses WHERE id=?", (cid,)).fetchone()
        if not course:
            raise ValueError("Enrollment course not found")
        keep_existing_course = current and cid == int(current["course_id"])
        if not keep_existing_course and not any(
            row[0] == cid for row in selectable_mero_course_rows(conn)
        ):
            raise ValueError("Choose an active Mero Driving package with a valid duration.")
        try:
            start = datetime.date.fromisoformat(str(start_date).strip())
        except (TypeError, ValueError):
            raise ValueError("Start date is required in YYYY-MM-DD format")
        end_text = str(end_date or "").strip()
        if end_text:
            try:
                end = datetime.date.fromisoformat(end_text)
            except ValueError:
                raise ValueError("End date must use YYYY-MM-DD format")
        else:
            end = start + datetime.timedelta(days=int(course["duration_days"]))
        if end < start:
            raise ValueError("End date cannot be before start date")
        status = str(status or "Active").strip()
        if status not in {"Active", "Completed", "Cancelled", "On Hold"}:
            raise ValueError("Invalid enrollment status")
        fee_value = max(D(0), D(course["fee"] if fee in (None, "") else fee))
        if current and fee in (None, "") and cid != int(current["course_id"]):
            previous = conn.execute("SELECT fee FROM courses WHERE id=?", (current["course_id"],)).fetchone()
            if previous and D(current["fee"] or 0) == D(previous["fee"] or 0):
                fee_value = D(course["fee"])
        discount_value = max(D(0), D(current["discount"] or 0 if current and discount in (None, "") else discount or 0))
        total = compute_total(fee_value, 0, discount_value)
        payment = None
        if current:
            deposit_value = D(current["deposit"] or 0)
            balance = compute_due(total, deposit_value)
            conn.execute(
                """UPDATE student_courses SET course_id=?,start_date=?,end_date=?,status=?,fee=?,discount=?,
                      total_fee=?,balance=? WHERE id=?""",
                (cid, start.isoformat(), end.isoformat(), status, float(fee_value),
                 float(discount_value), float(total), float(balance), enrollment_id),
            )
            saved_id = int(enrollment_id)
        else:
            deposit_value = max(D(0), D(deposit or 0))
            cur = conn.execute(
                """INSERT INTO student_courses(student_id,course_id,start_date,end_date,status,
                        fee,discount,total_fee,deposit,balance) VALUES(?,?,?,?,?,?,?,?,0,?)""",
                (sid, cid, start.isoformat(), end.isoformat(), status, float(fee_value),
                 float(discount_value), float(total), float(total)),
            )
            saved_id = int(cur.lastrowid)
            if deposit_value > 0:
                payment = record_payment_on_connection(
                    conn, sid, deposit_value, method="Cash",
                    notes="Advance payment at enrollment", enrollment_id=saved_id,
                    idempotency_key=idempotency_key or f"desktop-enrollment-advance:{saved_id}",
                    user=issued_by,
                )
        _sync_latest_enrollment_summary(conn, sid, saved_id)
        record_audit_on_connection(
            conn, issued_by, "Updated enrollment" if current else "Created enrollment",
            f"Student {sid}, Course {cid}",
        )
        saved = conn.execute("SELECT * FROM student_courses WHERE id=?", (saved_id,)).fetchone()
        result = {"enrollment": dict(saved), "payment": payment}
        conn.commit()
        return result
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def set_driving_package_active(conn, course_id, active, issued_by):
    """Validate a desktop activation while keeping tombstones permanent."""
    current = conn.execute(
        "SELECT name,type,duration_days,deleted FROM courses WHERE id=?", (course_id,),
    ).fetchone()
    if not current or int(current[3] or 0):
        raise ValueError("This package was deleted and cannot be restored.")
    if int(active) and (
        not is_authoritative_mero_course(current[0], current[1], current[2])
        or mero_package_key(current[0]) in tombstone_course_keys(conn)
    ):
        raise ValueError("Only authoritative Mero Driving packages can be enabled.")
    cur = conn.execute(
        "UPDATE courses SET active=?,issued_by=? WHERE id=? AND COALESCE(deleted,0)=0",
        (int(active), issued_by, course_id),
    )
    if cur.rowcount != 1:
        raise ValueError("This package was deleted and cannot be restored.")


def suggest_packages(term="", limit=12):
    term = str(term or "").strip()
    if not term:
        return []
    conn = get_db()
    try:
        rows = selectable_mero_course_rows(conn, "%" + term + "%")
    finally:
        conn.close()
    return sorted({row[1] for row in rows if row[1]})[:limit]


def suggest_courses(term="", limit=12, with_fee=False):
    term = str(term or "").strip()
    if not term:
        return []
    conn = get_db()
    try:
        rows = selectable_mero_course_rows(conn, "%" + term + "%")[:limit]
    finally:
        conn.close()
    if with_fee:
        return [f"{r[0]}:{r[1]} ({int(r[3] or 0)}, {float(r[4] or 0):,.0f})" for r in rows]
    return [f"{r[0]}:{r[1]}" for r in rows]


def suggest_invoice_numbers(term="", limit=12):
    term = str(term or "").strip()
    if not term:
        return []
    conn = get_db()
    try:
        rows = conn.execute(
            """SELECT DISTINCT invoice_no FROM billing
               WHERE invoice_no LIKE ? ORDER BY invoice_no DESC LIMIT ?""",
            ("%" + term + "%", limit),
        ).fetchall()
    finally:
        conn.close()
    return [r[0] for r in rows if r[0]]


class SplashScreen:
    def __init__(self, root, callback):
        self.callback = callback
        self.splash = tk.Toplevel(root)
        self.splash.overrideredirect(True)
        sw = root.winfo_screenwidth()
        sh = root.winfo_screenheight()
        w, h = 500, 350
        x = (sw - w) // 2
        y = (sh - h) // 2
        self.splash.geometry(f"{w}x{h}+{x}+{y}")
        self.splash.configure(bg="#1a1a2e")
        cf = tk.Frame(self.splash, bg="#1a1a2e")
        cf.place(relx=0.5, rely=0.5, anchor="center")
        logo_lbl = _try_load_logo(cf, 80, "#1a1a2e")
        if logo_lbl:
            logo_lbl.pack(pady=(0,10))
        tk.Label(cf, text="NAMASTE BUDDHA", font=("Segoe UI",28,"bold"),
                 fg="#e94560", bg="#1a1a2e").pack()
        tk.Label(cf, text="Motor Driving Center", font=("Segoe UI",16),
                 fg="#0f3460", bg="#1a1a2e").pack()
        tk.Label(cf, text="Official Management Software", font=("Segoe UI",11),
                 fg="#e0e0e0", bg="#1a1a2e").pack(pady=(15,0))
        tk.Label(cf, text="Loading...", font=("Segoe UI",9),
                 fg="#888", bg="#1a1a2e").pack(pady=(5,0))
        self.splash.after(2000, self.close)

    def close(self):
        self.splash.destroy()
        self.callback()

class App:
    def __init__(self, root):
        self.root = root
        self.root.title(APP_NAME)
        ico = _resource_path("namaste.ico")
        if not os.path.exists(ico):
            ico = _resource_path("erp.ico")
        if os.path.exists(ico):
            try:
                self.root.iconbitmap(bitmap=ico)
            except Exception:
                try:
                    self.root.iconbitmap(default=ico)
                except Exception:
                    pass
        self.user = None
        self.theme_name = "dark"
        self.THEME = THEMES[self.theme_name]
        self.current_module = None
        self.receipt_server = None
        self.password_change_required = False
        self.exit_requested = False
        self._signature_lock = threading.Lock()
        self._signature_cache = {False: None, True: None}
        self._notify_cache = None
        self._settings_cache = {}
        self._settings_cache_token = None
        self._db_watch_lock = threading.Lock()
        self._db_watch_conn = None
        self._db_watch_closed = False
        self.lang = Lang("en")
        self._remove_normal_exit_flag()
        root.protocol("WM_DELETE_WINDOW", self._on_close)
        try: root.state('zoomed')
        except: root.geometry("1400x900+0+0")
        root.minsize(1200,700)
        init_db()
        # One worker avoids competing cold-disk scans and keeps startup thread
        # count predictable. Both repairs still run independently of the UI.
        threading.Thread(target=self._backfill_documents, name="document-backfill", daemon=True).start()
        self.load_settings()
        self._ensure_network_defaults()
        self.lang = Lang("en")
        lang_val = self._get_setting("language")
        if lang_val:
            try:
                self.lang.switch(lang_val)
            except Exception:
                self.lang = Lang("en")
        root.withdraw()
        SplashScreen(root, self._after_splash)

    def _backfill_documents(self):
        """Repair historical documents sequentially in one background worker."""
        if getattr(self, "exit_requested", False):
            return
        try:
            render_missing_invoices()
        except Exception:
            pass
        if getattr(self, "exit_requested", False):
            return
        try:
            render_missing_receipts()
        except Exception:
            pass

    def _normal_exit_flag(self):
        return os.path.join(os.path.dirname(DB_PATH), "normal_exit.flag")

    def _remove_normal_exit_flag(self):
        try:
            os.remove(self._normal_exit_flag())
        except FileNotFoundError:
            pass
        except Exception:
            pass

    def _write_normal_exit_flag(self):
        try:
            with open(self._normal_exit_flag(), "w", encoding="utf-8") as f:
                f.write("normal")
        except Exception:
            pass

    def _heartbeat(self):
        if getattr(self, "exit_requested", False):
            return
        try:
            set_setting("last_heartbeat", datetime.datetime.now().isoformat(timespec="seconds"))
        except Exception:
            pass
        try:
            self.root.after(30000, self._heartbeat)
        except Exception:
            pass

    def _on_close(self):
        self.exit_requested = True
        self._close_db_watch()
        self._write_normal_exit_flag()
        try:
            if getattr(self, "receipt_server", None) is not None and getattr(self.receipt_server, "server", None) is not None:
                self.receipt_server.server.should_exit = True
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass

    def _after_splash(self):
        self.root.deiconify()
        self._setup_shortcuts()
        self._start_live_refresh()
        # Start the hidden base in a worker: /health probes and tunnel setup can
        # take minutes on a cold laptop and must never block the Tk thread.
        threading.Thread(target=self._ensure_base, name="hidden-base-bootstrap", daemon=True).start()
        # Silent desktop update check: download and stage a newer signed build,
        # then let a detached helper apply it after this process exits.
        threading.Thread(target=self._check_desktop_update, name="desktop-auto-update", daemon=True).start()
        self._start_receipt_server()
        # Fast path: if autologin.flag exists, open the main dashboard directly.
        flag = os.path.join(os.path.dirname(DB_PATH), "autologin.flag")
        opened = False
        if os.path.exists(flag):
            try:
                conn = get_db()
                row = conn.execute("SELECT * FROM users WHERE active=1 ORDER BY id LIMIT 1").fetchone()
                conn.close()
                if row:
                    try:
                        perms = json.loads(row["permissions"] or "{}")
                    except (ValueError, TypeError):
                        perms = {}
                    self.user = {"id": row["id"], "username": row["username"],
                                 "full_name": row["full_name"], "role": row["role"],
                                 "permissions": perms,
                                 "blur_dashboard": bool(row["blur_dashboard"] or 0)}
                    self.audit("Auto login (flag)", f"User {self.user['username']}")
                    self.show_dashboard()
                    opened = True
            except Exception:
                opened = False
        if not opened:
            self.show_login()
        threading.Thread(target=self._auto_backup, daemon=True).start()
        threading.Thread(target=self._auto_cloud_sync, daemon=True).start()
        self.root.after(30000, self._heartbeat)

    def _auto_backup(self):
        try:
            if self._get_setting("backup_enabled", "1") != "1":
                return
            last = self._get_setting("last_backup_at", "") or ""
            if last:
                try:
                    age = datetime.datetime.now() - datetime.datetime.strptime(last, "%Y-%m-%d %H:%M:%S")
                    if age < datetime.timedelta(hours=24):
                        return
                except ValueError:
                    pass
            path = backup_database(tag="auto")
            self._set_setting("last_backup_at", datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
            self.audit("Created automatic verified backup", path)
        except Exception as exc:
            self.audit("Automatic backup failed", str(exc))

    def _auto_cloud_sync(self):
        """Keep a verified database copy in a mounted Google Drive / OneDrive folder.

        A single rolling file `namaste_buddha_live.db` is refreshed within ~60 s of
        any data change, so the synced folder is always current. Timestamped
        snapshots are still taken every 10 minutes for history.
        """
        if self._get_setting("cloud_auto_sync", "1") != "1":
            return
        try:
            import database as _db
            _db._prune_tagged_snapshots(os.path.join(os.path.dirname(_db.DB_PATH), "backups"), "cloud")
        except Exception:
            pass
        last_deep_signature = None
        last_deep_at = 0.0
        last_backup_at = 0.0
        last_stamped = 0.0
        folder = None
        folder_at = 0.0
        while not getattr(self, "exit_requested", False):
            try:
                now = time.monotonic()
                # Deep hashing the whole database costs ~120 ms at 34 MB; probing
                # the cloud folder pings OneDrive. Both are cached for a minute,
                # which still keeps the cloud copy within the 60 s sync promise.
                if now - folder_at >= 60:
                    folder = _find_cloud_folder()
                    folder_at = now
                if folder and (last_deep_at == 0.0 or now - last_deep_at >= 60):
                    backup = FolderBackup()
                    if backup.folder != folder:
                        backup.set_folder(folder)
                        self.audit("Detected cloud backup folder", folder)
                    signature = self._db_signature(deep=True)
                    last_deep_at = now
                    if signature != last_deep_signature and (
                            last_backup_at == 0.0 or now - last_backup_at >= 30):
                        path = backup.backup_live()
                        last_deep_signature = signature
                        last_backup_at = now
                        if now - last_stamped >= 3600:
                            backup.backup()
                            last_stamped = now
                            self.audit("Automatic cloud backup", path)
            except Exception as exc:
                try:
                    self.audit("Automatic cloud backup failed", str(exc))
                except Exception:
                    pass
            for _ in range(5):
                if getattr(self, "exit_requested", False):
                    return
                time.sleep(1)

    def _ensure_network_defaults(self):
        """Make the local receipt service reachable from a phone on this LAN."""
        try:
            from receipts import get_lan_ip, receipt_base_url
            lan = get_lan_ip()
            base = self._get_setting("receipt_base_url", "") or ""
            host = self._get_setting("receipt_host", "") or ""
            base_host = base.split("://", 1)[-1].split(":", 1)[0].split("/", 1)[0] if "://" in base else ""
            if not base or base_host in ("127.0.0.1", "localhost", "0.0.0.0"):
                port = 8787
                if ":" in base:
                    try:
                        port = int(base.rsplit(":", 1)[-1].split("/", 1)[0])
                    except Exception:
                        port = 8787
                self._set_setting("receipt_base_url", f"http://{lan}:{port}")
            if not host or host == "127.0.0.1":
                self._set_setting("receipt_host", "0.0.0.0")
            self.audit("Configured receipt settings", "Receipt settings updated")
        except Exception as exc:
            try:
                self.audit("Receipt defaults failed", str(exc))
            except Exception:
                pass

    @staticmethod
    def _signed_update_manifest_path(root):
        return os.path.join(root, "ops", "published", "update_manifest.json")

    @staticmethod
    def _read_update_manifest(path):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    @staticmethod
    def _manifest_build(manifest):
        try:
            value = (manifest or {}).get("desktop_build")
            if value is None:
                value = ((manifest or {}).get("version") or {}).get("version_code")
            return int(value or 0)
        except Exception:
            return 0

    @staticmethod
    def _manifest_version(manifest):
        return str((manifest or {}).get("desktop_version") or
                   (((manifest or {}).get("version") or {}).get("version_name")) or "")

    @staticmethod
    def _resolve_update_url(manifest, base, key):
        import urllib.parse
        url = str((manifest or {}).get(key) or "").strip()
        if not url:
            return ""
        if url.startswith(("http://", "https://")):
            return url
        if not base:
            return ""
        return urllib.parse.urljoin(str(base).rstrip("/") + "/", url.lstrip("/"))

    def _desktop_update_manifest_urls(self, root):
        """Fresh manifest origins only; never query the stale Pages/WAF origin."""
        urls = ["http://127.0.0.1:8787/update_manifest.json"]
        local = self._read_update_manifest(self._signed_update_manifest_path(root)) or {}
        origins = [str(local.get("api_base") or "").strip()]
        try:
            with open(os.path.join(root, "public_url.txt"), "r", encoding="utf-8") as fh:
                origins.append(fh.read().strip())
        except Exception:
            pass
        for origin in origins:
            if not origin.startswith(("http://", "https://")):
                continue
            # The permanent Pages manifest lags behind the signed build and is
            # behind Cloudflare WAF/Turnstile. No cookie/bypass tricks here.
            if "pages.dev" in origin.lower():
                continue
            urls.append(origin.rstrip("/") + "/update_manifest.json")
        return list(dict.fromkeys(urls))

    def _fresh_update_manifest(self, root, include_remote=True):
        """Return ``(manifest, source, base)`` for the newest build > APP_BUILD."""
        candidates = []
        local = self._read_update_manifest(self._signed_update_manifest_path(root))
        if local:
            candidates.append((local, "signed local manifest",
                               str(local.get("api_base") or "").rstrip("/")))
        if include_remote:
            import urllib.request
            for url in self._desktop_update_manifest_urls(root):
                try:
                    with urllib.request.urlopen(url, timeout=4) as response:
                        candidate = json.loads(response.read().decode("utf-8"))
                    if isinstance(candidate, dict) and candidate.get("desktop_build") is not None:
                        candidates.append((candidate, url, url.rsplit("/", 1)[0]))
                except Exception:
                    continue
        fresh = [item for item in candidates if self._manifest_build(item[0]) > APP_BUILD]
        if not fresh:
            return None, None, None
        return max(fresh, key=lambda item: self._manifest_build(item[0]))

    def _update_status(self, root=None, include_remote=False):
        """Visible status derives only from the manifest and the current build."""
        root = root or os.path.dirname(os.path.abspath(DB_PATH))
        manifest, source, base = self._fresh_update_manifest(root, include_remote=include_remote)
        if not manifest:
            return (f"No update available (current build {APP_BUILD}).",
                    None, None, None)
        status = (f"Update available: v{self._manifest_version(manifest)} "
                  f"(build {self._manifest_build(manifest)}) from {source}.")
        return status, manifest, base, source

    @staticmethod
    def _clear_stale_update_ready(root):
        path = os.path.join(root, "ops", "desktop_update_ready.json")
        try:
            if os.path.isfile(path):
                os.remove(path)
        except OSError:
            pass

    def _check_desktop_update(self):
        """Silently stage a newer signed build; stale/current manifests say no update."""
        if not getattr(sys, "frozen", False) and os.environ.get("NAMASTE_DESKTOP_UPDATE_TEST") != "1":
            return
        root = os.path.dirname(os.path.abspath(DB_PATH))
        try:
            import urllib.request
            import zipfile

            manifest, source, base = self._fresh_update_manifest(root, include_remote=True)
            if not manifest:
                self._clear_stale_update_ready(root)
                self.audit("Desktop update check", f"No update available (build {APP_BUILD})")
                return
            remote_build = self._manifest_build(manifest)
            remote_version = self._manifest_version(manifest)
            expected = str(manifest.get("desktop_sha256") or "").upper()
            zip_url = self._resolve_update_url(manifest, base, "desktop_zip_url")
            if not expected or not zip_url:
                return

            update_dir = os.path.join(root, "ops", "updates", "desktop", f"{remote_version}-build{remote_build}")
            os.makedirs(update_dir, exist_ok=True)
            zip_path = os.path.join(update_dir, "NamasteBuddha-desktop.zip")
            with urllib.request.urlopen(zip_url, timeout=60) as response, open(zip_path, "wb") as fh:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    fh.write(chunk)

            digest = hashlib.sha256()
            with open(zip_path, "rb") as fh:
                while True:
                    chunk = fh.read(1024 * 1024)
                    if not chunk:
                        break
                    digest.update(chunk)
            if digest.hexdigest().upper() != expected:
                try:
                    os.remove(zip_path)
                except OSError:
                    pass
                self.audit("Desktop update rejected", f"build {remote_build} hash mismatch")
                return

            stage = os.path.join(update_dir, "extracted")
            if os.path.isdir(stage):
                shutil.rmtree(stage)
            os.makedirs(stage)
            with zipfile.ZipFile(zip_path, "r") as archive:
                for info in archive.infolist():
                    normalized = os.path.normpath(info.filename)
                    if normalized.startswith("..") or os.path.isabs(normalized):
                        continue
                    archive.extract(info, stage)
            if not os.path.isfile(os.path.join(stage, "NamasteBuddha.exe")):
                raise RuntimeError("Desktop update package has no NamasteBuddha.exe")

            target = os.path.dirname(os.path.abspath(sys.executable))
            ready = {
                "version": remote_version,
                "build": remote_build,
                "sha256": expected,
                "target": target,
                "source": stage,
                "manifest_source": source,
                "staged_at": datetime.datetime.now().isoformat(timespec="seconds"),
                "status": "READY",
            }
            with open(os.path.join(root, "ops", "desktop_update_ready.json"), "w", encoding="utf-8") as fh:
                json.dump(ready, fh, indent=2)

            helper = os.path.join(root, "ops", "apply_desktop_update.py")
            if not os.path.isfile(helper) and getattr(sys, "frozen", False):
                helper = os.path.join(getattr(sys, "_MEIPASS", ""), "ops", "apply_desktop_update.py")
            if os.path.isfile(helper):
                python_exe = os.path.join(root, "apk", "devtools", "python", "python.exe")
                if not os.path.isfile(python_exe):
                    python_exe = sys.executable
                env = os.environ.copy()
                env["NAMASTE_BUDDHA_DATA_DIR"] = root
                env["PYTHONDONTWRITEBYTECODE"] = "1"
                env["PYTHONUNBUFFERED"] = "1"
                flags = 0x00000008 | 0x00000200 | 0x00000080
                kwargs = {
                    "cwd": root,
                    "stdin": subprocess.DEVNULL,
                    "stdout": open(os.path.join(root, "ops", "desktop_update_apply.log"), "ab"),
                    "stderr": subprocess.STDOUT,
                    "close_fds": True,
                    "env": env,
                }
                args = [python_exe, "-B", helper, str(os.getpid()), target, stage, str(remote_build)]
                try:
                    subprocess.Popen(args, creationflags=flags | 0x01000000, **kwargs)
                except OSError:
                    kwargs["stdout"].close()
                    kwargs["stdout"] = open(os.path.join(root, "ops", "desktop_update_apply.log"), "ab")
                    subprocess.Popen(args, creationflags=flags, **kwargs)
            self.audit("Desktop update staged", f"{remote_version}/{remote_build} sha256={expected[:12]}")
        except Exception as exc:
            try:
                self.audit("Desktop update check failed", str(exc))
            except Exception:
                pass

    def _ensure_base(self):
        """Start the detached local services and one tunnel, hidden from the user."""
        try:
            root = os.path.dirname(os.path.abspath(DB_PATH))
            script = os.path.join(root, "ops", "ensure_base.py")
            if not os.path.isfile(script) and getattr(sys, "frozen", False):
                bundled = os.path.join(getattr(sys, "_MEIPASS", ""), "ops", "ensure_base.py")
                if os.path.isfile(bundled):
                    script = bundled
            if not os.path.isfile(script):
                self.audit("Hidden base launcher missing", os.path.relpath(script, root))
                return
            python_exe = os.path.join(root, "apk", "devtools", "python", "python.exe")
            if not os.path.isfile(python_exe):
                if getattr(sys, "frozen", False):
                    self.audit("Hidden base needs bundled Python", "apk/devtools/python/python.exe")
                    return
                python_exe = sys.executable
            env = os.environ.copy()
            env["NAMASTE_BUDDHA_DATA_DIR"] = root
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            env["PYTHONUNBUFFERED"] = "1"
            log_path = os.path.join(root, "ops", "base_bootstrap.log")
            flags = 0x00000008 | 0x00000200 | 0x00000080  # detached, new group, no window
            kwargs = {
                "cwd": root,
                "stdin": subprocess.DEVNULL,
                "stdout": open(log_path, "ab"),
                "stderr": subprocess.STDOUT,
                "close_fds": True,
                "env": env,
            }
            try:
                subprocess.Popen([python_exe, "-B", script], creationflags=flags | 0x01000000, **kwargs)
            except OSError:
                kwargs["stdout"].close()
                kwargs["stdout"] = open(log_path, "ab")
                subprocess.Popen([python_exe, "-B", script], creationflags=flags, **kwargs)
            self.audit("Started hidden base bootstrap", os.path.relpath(script, root))
        except Exception as exc:
            try:
                self.audit("Hidden base bootstrap failed", str(exc))
            except Exception:
                pass

    def _start_receipt_server(self):
        try:
            import urllib.request
            probe = "http://127.0.0.1:8787/health"
            with urllib.request.urlopen(probe, timeout=0.8) as response:
                if 200 <= response.status < 300:
                    self.receipt_server = None
                    self.audit("Receipt verification is active", "Verification check passed")
                    return
        except Exception:
            pass
        try:
            from server import start_receipt_server
            port = int(self._get_setting("receipt_port", "8787") or 8787)
            host = self._get_setting("receipt_host", "127.0.0.1") or "127.0.0.1"
            self.receipt_server = start_receipt_server(host=host, port=port)
            self.audit("Receipt verification is active")
        except Exception as exc:
            self.receipt_server = None
            try:
                with open(os.path.join(os.path.dirname(DB_PATH), "server_start_error.log"), "a", encoding="utf-8") as fh:
                    fh.write(traceback.format_exc() + "\n")
            except Exception:
                pass
            self.audit("Receipt service unavailable", str(exc))

    def _get_setting(self, key, default=None):
        """Read a setting once per committed database version."""
        token = self._db_change_token()
        cache = getattr(self, "_settings_cache", None)
        if cache is None:
            cache = {}
            self._settings_cache = cache
        if (token is not None and getattr(self, "_settings_cache_token", None) == token
                and key in cache):
            value = cache[key]
            return default if value is _SETTING_MISSING else value
        try:
            conn = get_db()
            try:
                row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
                value = row[0] if row else _SETTING_MISSING
            finally:
                conn.close()
        except Exception:
            return default
        if token is not None:
            if getattr(self, "_settings_cache_token", None) != token:
                cache.clear()
            cache[key] = value
            self._settings_cache_token = token
        return default if value is _SETTING_MISSING else value

    def _set_setting(self, key, value):
        try:
            set_setting(key, value)
            self._settings_cache = {}
            self._settings_cache_token = None
        except Exception:
            pass

    def tr(self, key, default=None, **kw):
        val = self.lang.get(key, default)
        if kw and val:
            try:
                val = val.format(**kw)
            except:
                pass
        return val

    def _switch_lang(self, lang_code):
        try:
            self.lang.switch(lang_code)
        except Exception as exc:
            messagebox.showerror("Language", f"Could not load language file:\n{exc}")
            self.lang = Lang("en")
            return
        self._set_setting("language", lang_code)
        if self.user:
            if self.current_module:
                self.open(self.current_module)
            else:
                self.show_dashboard()
        else:
            self.show_login()

    def load_settings(self):
        try:
            theme = get_setting("theme", "dark")
            self.theme_name = theme if theme in THEMES else "dark"
            self.THEME = THEMES[self.theme_name]
        except:
            pass

    def audit(self, action, details=""):
        record_audit(self.user["username"] if self.user else "system", action, details)

    def _nepali(self):
        return str(getattr(self.lang, "lang", "en")).lower() in ("np", "ne", "ne-np")

    def _speak(self, text):
        """Speak with the natural neural voice; never block the UI thread."""
        if not text:
            return
        threading.Thread(target=self._speak_worker, args=(str(text),), daemon=True).start()

    def _speak_worker(self, text):
        """Use the local neural voice service (Hemkala / Aria), then fall back to Windows TTS."""
        try:
            import urllib.parse, urllib.request
            lang = "ne" if self._nepali() else "en"
            cache_dir = os.path.join(os.path.dirname(DB_PATH), "tts_cache")
            os.makedirs(cache_dir, exist_ok=True)
            key = hashlib.sha1((lang + "|" + text).encode("utf-8")).hexdigest()[:20]
            path = os.path.join(cache_dir, key + ".mp3")
            if not (os.path.isfile(path) and os.path.getsize(path) > 0):
                url = "http://127.0.0.1:8789/api/tts.mp3?" + urllib.parse.urlencode({"lang": lang, "text": text})
                with urllib.request.urlopen(url, timeout=8) as resp:
                    data = resp.read()
                if not data:
                    raise RuntimeError("empty neural audio")
                tmp = path + ".tmp"
                with open(tmp, "wb") as fh:
                    fh.write(data)
                os.replace(tmp, path)
            safe = path.replace("'", "''")
            script = (
                "Add-Type -AssemblyName PresentationCore;"
                "$p=New-Object System.Windows.Media.MediaPlayer;"
                "$p.Open([uri]'" + safe + "');$p.Play();"
                "$n=0; while(-not $p.NaturalDuration.HasTimeSpan -and $n -lt 40){Start-Sleep -Milliseconds 250;$n++};"
                "if($p.NaturalDuration.HasTimeSpan){Start-Sleep -Milliseconds ([int]$p.NaturalDuration.TimeSpan.TotalMilliseconds+300)}else{Start-Sleep -Seconds 8};"
                "$p.Close()"
            )
            subprocess.Popen(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", script])
            return
        except Exception:
            pass
        self._speak_sapi(text)

    def _speak_sapi(self, text):
        """Offline fallback: Windows SpeechSynthesizer in the selected language."""
        try:
            lang = "ne-NP" if self._nepali() else "en-US"
            safe = str(text).replace("'", "''")
            script = (
                "Add-Type -AssemblyName System.Speech;"
                "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
                "$v=$s.GetInstalledVoices() | Where-Object {$_.VoiceInfo.Culture.Name -eq '" + lang + "'} | Select-Object -First 1;"
                "if($v){$s.SelectVoice($v.VoiceInfo.Name)};"
                "$s.Speak('" + safe + "')"
            )
            subprocess.Popen(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", script])
        except Exception:
            pass

    def _announce_receipt(self, result):
        who = self.user["username"] if self.user else "system"
        amt = None
        try:
            amt = int(float((result or {}).get("amount"))) if (result or {}).get("amount") is not None else None
        except Exception:
            amt = None
        if self._nepali():
            text = (f"{amt} रुपैयाँको नयाँ भुक्तानी रसिद जारी भयो। जारी गर्ने {who}।" if amt
                    else f"नयाँ भुक्तानी रसिद जारी भयो। जारी गर्ने {who}।")
        else:
            text = (f"New payment receipt of {amt} rupees issued by {who}." if amt
                    else f"New payment receipt issued by {who}.")
        self._speak(text)

    def _capture_photo(self, parent=None):
        """Live webcam preview; returns the saved JPEG path or None."""
        S = self.tr
        try:
            import cv2
        except Exception:
            messagebox.showerror("Camera", "Camera support is not available on this computer.", parent=parent or self.root)
            return None
        cap = cv2.VideoCapture(0, cv2.CAP_DSHOW)
        if not cap.isOpened():
            cap.release()
            cap = cv2.VideoCapture(0)
        if not cap.isOpened():
            messagebox.showerror("Camera", "No camera found, or another app is using it.", parent=parent or self.root)
            return None
        win = tk.Toplevel(parent or self.root)
        win.title("Take student photo"); win.configure(bg=self.THEME["bg"])
        lbl = tk.Label(win, bg="#000", text="Starting camera...", fg="#fff", width=64, height=22)
        lbl.pack(padx=8, pady=8)
        state = {"path": None, "img": None, "job": None, "frame": None}
        def tick():
            ok, frame = cap.read()
            if ok:
                state["frame"] = frame
                try:
                    im = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                    im.thumbnail((620, 460))
                    state["img"] = ImageTk.PhotoImage(im)
                    lbl.configure(image=state["img"], text="")
                except Exception:
                    pass
            state["job"] = win.after(40, tick)
        def close():
            try:
                if state["job"]:
                    win.after_cancel(state["job"])
            except Exception:
                pass
            try:
                cap.release()
            except Exception:
                pass
            win.destroy()
        def snap():
            frame = state["frame"]
            if frame is None:
                return
            folder = os.path.join(os.path.dirname(DB_PATH), "photos")
            os.makedirs(folder, exist_ok=True)
            path = os.path.join(folder, "student_%s.jpg" % datetime.datetime.now().strftime("%Y%m%d_%H%M%S"))
            cv2.imwrite(path, frame)
            state["path"] = path
            close()
        bf = tk.Frame(win, bg=self.THEME["bg"]); bf.pack(pady=8)
        self.button(bf, "Capture photo", snap, bg="#27ae60").pack(side="left", padx=6, ipadx=20)
        self.button(bf, S("cancel"), close, bg="#e74c3c").pack(side="left", padx=6, ipadx=20)
        win.protocol("WM_DELETE_WINDOW", close)
        win.transient(parent or self.root); win.grab_set()
        tick()
        self.root.wait_window(win)
        return state["path"]

    def _announce_admission(self, name):
        who = self.user["username"] if self.user else "system"
        if self._nepali():
            text = f"नयाँ विद्यार्थी भर्ना भयो {name}। जारी गर्ने {who}।"
        else:
            text = f"New student admission {name} issued by {who}."
        self._speak(text)

    def _remind_dues(self):
        if getattr(self, "_dues_announced", False):
            return 0
        count, total = 0, 0.0
        sched = []
        try:
            conn = get_db()
            row = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(balance),0) FROM student_courses "
                "WHERE COALESCE(status,'Active')='Active' AND COALESCE(balance,0) > 0"
            ).fetchone()
            count, total = int(row[0] or 0), float(row[1] or 0)
            sched = conn.execute(
                """SELECT s.time, s.type, s.date, COALESCE(i.name,'') AS instructor,
                          COALESCE(v.reg_no,'') AS vehicle
                   FROM scheduling s
                   LEFT JOIN instructors i ON i.id = s.instructor_id
                   LEFT JOIN vehicles v ON v.id = s.vehicle_id
                   WHERE date(COALESCE(s.date,'1970-01-01')) <= date(?)
                     AND COALESCE(s.status,'') NOT IN ('Completed','Cancelled','No Show')
                   ORDER BY s.date, s.time LIMIT 200""",
                (datetime.date.today().isoformat(),),
            ).fetchall()
            conn.close()
        except Exception:
            return 0
        self._dues_announced = True
        ne = self._nepali()
        if count:
            if ne:
                self._speak(f"{count} विद्यार्थीको {int(total)} रुपैयाँ शुल्क बाँकी छ। कृपया फोन गरेर भुक्तानी लिनुहोस्।")
            else:
                self._speak(f"Fee reminder: {count} students owe {int(total)} rupees. Please call and collect the payment.")
        if sched:
            first = sched[0]
            who = first["instructor"] or ""
            if ne:
                msg = f"आज {len(sched)} कक्षा तालिका छ। पहिलो {first['time']} बजे"
                msg += f" {who} सँग {first['type']}।" if who else f" {first['type']}।"
                if first["vehicle"]:
                    msg += f" गाडी नम्बर {first['vehicle']}।"
            else:
                msg = f"Today {len(sched)} class schedules are due. The first is at {first['time']}"
                msg += f" with {who} for {first['type']}." if who else f" for {first['type']}."
                if first["vehicle"]:
                    msg += f" Vehicle {first['vehicle']}."
            self._speak(msg)
        return count

    def clear(self):
        for w in self.root.winfo_children():
            w.destroy()

    def label(self, parent, text, **kw):
        defaults = {"fg":self.THEME["fg"],"bg":self.THEME["bg"],"font":("Segoe UI",10)}
        defaults.update(kw)
        return tk.Label(parent, text=text, **defaults)

    def entry(self, parent, **kw):
        defaults = {"font":("Segoe UI",10),"bg":self.THEME["input"],
                    "fg":self.THEME["fg"],"relief":tk.FLAT,"bd":6}
        defaults.update(kw)
        return tk.Entry(parent, **defaults)

    def date_entry(self, parent, mode="date", **kw):
        """An entry that opens the shared top-right digital calendar on click.

        Stored text stays ISO (``YYYY-MM-DD``, ``HH:MM`` or both). The existing
        ``textvariable`` traces keep working because the value is set through
        the variable when one is supplied.
        """
        widget = self.entry(parent, **kw)
        variable = kw.get("textvariable")

        def open_picker(_event=None):
            def apply(value):
                text = value.isoformat() if hasattr(value, "isoformat") else str(value)
                if variable is not None:
                    variable.set(text)
                else:
                    widget.delete(0, tk.END)
                    widget.insert(0, text)
                widget.event_generate("<KeyRelease>")

            title = {"date": "Select date", "time": "Select time",
                     "datetime": "Select date & time"}.get(mode, "Select date")
            try:
                self.show_calendar_dialog(on_select=apply, title=title,
                                          mode=mode, anchor=widget)
            except Exception:
                pass

        widget.bind("<Button-1>", open_picker, add="+")
        return widget

    @staticmethod
    def _package_choice_name(value):
        """Return the package name from a ``name — Rs. fee`` dropdown label."""
        return str(value or "").strip().split(" — Rs.", 1)[0].strip()

    def _package_fee_options(self):
        """Live package rows shared by Income, Pay and admission (read-only)."""
        options, fees, rows, seen = [], {}, [], set()
        try:
            conn = get_db()
            try:
                for row in selectable_mero_course_rows(conn):
                    name = str(row[1] or "").strip()
                    if not name or name in seen:
                        continue
                    seen.add(name)
                    fee = float(row[4] or 0)
                    label = f"{name} — Rs. {fee:,.2f}"
                    options.append(label)
                    fees[label] = fee
                    rows.append(row)
            finally:
                conn.close()
        except Exception:
            pass
        return options, fees, rows

    def _money_form_fields(self, parent, issued_by_default=None, include_tax=True,
                           include_bill_no=True):
        """Package-based billing fields used by the Income, Pay and admission flows.

        This is presentation/calculation only: callers keep their existing DB
        writes and API calls. Field order intentionally ends with Issued by.
        """
        options, fees, rows = self._package_fee_options()
        pkg = tk.StringVar()
        amount = tk.StringVar(value="0")
        advance = tk.StringVar(value="0")
        discount = tk.StringVar(value="0")
        tax = tk.StringVar(value="0")
        method = tk.StringVar(value="Cash")
        bill_no = tk.StringVar()
        issued_by = tk.StringVar(value=str(issued_by_default or ""))

        self.label(parent, "PACKAGE / driving course", bg=self.THEME["bg"]).pack(
            anchor="w", pady=(5, 0))
        pkg_box = ttk.Combobox(parent, textvariable=pkg, values=options,
                               font=("Segoe UI", 10), state="readonly")
        pkg_box.pack(fill="x", pady=3)

        self.label(parent, "Package invoice amount (Rs.)", bg=self.THEME["bg"]).pack(
            anchor="w", pady=(5, 0))
        self.entry(parent, textvariable=amount).pack(fill="x", pady=3)

        self.label(parent, "ADVANCE PAY / paid now (Rs.)", bg=self.THEME["bg"]).pack(
            anchor="w", pady=(5, 0))
        self.entry(parent, textvariable=advance).pack(fill="x", pady=3)

        self.label(parent, "Discount amount (Rs.)", bg=self.THEME["bg"]).pack(
            anchor="w", pady=(5, 0))
        self.entry(parent, textvariable=discount).pack(fill="x", pady=3)

        if include_tax:
            self.label(parent, "Additional tax (Rs.)", bg=self.THEME["bg"]).pack(
                anchor="w", pady=(5, 0))
            self.entry(parent, textvariable=tax).pack(fill="x", pady=3)

        total_lbl = self.label(parent, "", font=("Segoe UI", 9),
                               fg=self.THEME["accent"], bg=self.THEME["bg"])
        total_lbl.pack(anchor="w", pady=4)
        final_lbl = self.label(parent, "Final amount: Rs. 0.00",
                               font=("Segoe UI", 9, "bold"),
                               fg=self.THEME["fg"], bg=self.THEME["bg"])
        advance_lbl = self.label(parent, "Advance pay: Rs. 0.00",
                                 font=("Segoe UI", 9),
                                 fg=self.THEME["fg"], bg=self.THEME["bg"])
        balance_lbl = self.label(parent, "Balance due: Rs. 0.00",
                                 font=("Segoe UI", 9, "bold"),
                                 fg=self.THEME["accent"], bg=self.THEME["bg"])
        for detail_lbl in (final_lbl, advance_lbl, balance_lbl):
            detail_lbl.pack(anchor="w", pady=1)

        self.label(parent, self.tr("method"), bg=self.THEME["bg"]).pack(
            anchor="w", pady=(5, 0))
        ttk.Combobox(parent, textvariable=method, values=PAYMENT_METHODS,
                     font=("Segoe UI", 10), state="normal").pack(fill="x", pady=3)

        if include_bill_no:
            self.label(parent, "CUSTOM BILL NO (OPTIONAL)", bg=self.THEME["bg"]).pack(
                anchor="w", pady=(5, 0))
            bill_entry = self.entry(parent, textvariable=bill_no)
            bill_entry.pack(fill="x", pady=3)
            attach_text_limit(bill_entry, parent.winfo_toplevel(), 40)

        self.label(parent, "Issued by", bg=self.THEME["bg"]).pack(
            anchor="w", pady=(5, 0))
        self.entry(parent, textvariable=issued_by).pack(fill="x", pady=3)

        def fill_package_fee(*_args):
            fee = fees.get(pkg.get().strip())
            if fee is not None:
                amount.set(f"{fee:.2f}")

        pkg_box.bind("<<ComboboxSelected>>", fill_package_fee)
        pkg.trace_add("write", fill_package_fee)

        def recalc(*_args):
            try:
                total = compute_total(D(amount.get() or 0), D(tax.get() or 0),
                                      D(discount.get() or 0))
                paid = D(advance.get() or 0)
                applied = min(max(paid, D(0)), total)
                total_lbl.configure(
                    text=(f"Total payable Rs. {total:,.2f} | "
                          f"Advance paid Rs. {paid:,.2f} | "
                          f"Due Rs. {compute_due(total, paid):,.2f} | "
                          f"Credit Rs. {compute_credit(total, paid):,.2f}"))
                final_lbl.configure(text=f"Final amount: Rs. {total:,.2f}")
                advance_lbl.configure(text=f"Advance pay: Rs. {applied:,.2f}")
                balance_lbl.configure(
                    text=f"Balance due: Rs. {max(D(0), total - applied):,.2f}")
            except Exception:
                pass

        for var in (amount, advance, discount, tax):
            var.trace_add("write", recalc)
        recalc()

        return {
            "package": pkg, "package_values": options, "package_rows": rows,
            "amount": amount, "advance": advance, "discount": discount,
            "tax": tax, "method": method, "bill_no": bill_no,
            "issued_by": issued_by, "total_label": total_lbl,
            "final_label": final_lbl, "advance_label": advance_lbl,
            "balance_label": balance_lbl, "recalc": recalc,
            "package_name": lambda: self._package_choice_name(pkg.get()),
            "total": lambda: (
                compute_total(D(amount.get() or 0), D(tax.get() or 0),
                              D(discount.get() or 0))),
        }

    def _open_time_picker(self, variable, parent=None, title="Select time"):
        """Small digital clock dialog: hour/minute spinboxes write to a StringVar."""
        host = parent or self.root
        win = tk.Toplevel(host)
        win.title(title)
        win.configure(bg=self.THEME["bg"])
        win.transient(host)
        win.resizable(False, False)
        try:
            x, y = host.winfo_rootx(), host.winfo_rooty()
            win.geometry(f"+{max(0, x + 180)}+{max(0, y + 180)}")
        except Exception:
            pass
        initial = str(variable.get() or "").strip()
        hour_var, minute_var = tk.StringVar(value="09"), tk.StringVar(value="00")
        try:
            parts = initial.split(":")
            hour_var.set(f"{max(0, min(23, int(parts[0]))):02d}")
            minute_var.set(f"{max(0, min(59, int(parts[1]))):02d}")
        except Exception:
            now = datetime.datetime.now()
            hour_var.set(f"{now.hour:02d}")
            minute_var.set(f"{now.minute:02d}")

        frame = tk.Frame(win, bg=self.THEME["bg"])
        frame.pack(padx=18, pady=14)
        self.label(frame, "Digital time (24-hour HH:MM)", font=("Segoe UI", 10, "bold"),
                   bg=self.THEME["bg"]).grid(row=0, column=0, columnspan=3, pady=(0, 10))
        tk.Spinbox(frame, from_=0, to=23, width=5, format="%02.0f",
                   textvariable=hour_var, font=("Segoe UI", 12)).grid(row=1, column=0, padx=4)
        self.label(frame, ":", font=("Segoe UI", 14, "bold"),
                   bg=self.THEME["bg"]).grid(row=1, column=1)
        tk.Spinbox(frame, from_=0, to=59, width=5, format="%02.0f",
                   textvariable=minute_var, font=("Segoe UI", 12)).grid(row=1, column=2, padx=4)

        def apply():
            try:
                hh = max(0, min(23, int(str(hour_var.get()).strip())))
                mm = max(0, min(59, int(str(minute_var.get()).strip())))
                variable.set(f"{hh:02d}:{mm:02d}")
            except Exception:
                pass
            win.destroy()

        buttons = tk.Frame(frame, bg=self.THEME["bg"])
        buttons.grid(row=2, column=0, columnspan=3, pady=(14, 0))
        self.button(buttons, "Use this time", apply, bg="#27ae60",
                    font=("Segoe UI", 9, "bold")).pack(side="left", padx=4, ipadx=8)
        self.button(buttons, self.tr("cancel"), win.destroy, bg="#e74c3c").pack(
            side="left", padx=4, ipadx=8)
        return win

    def time_entry(self, parent, variable=None, **kw):
        """Readable HH:MM entry; clicking it opens the digital time dialog."""
        var = variable if variable is not None else tk.StringVar()
        defaults = {"textvariable": var}
        defaults.update(kw)
        widget = self.entry(parent, **defaults)
        widget.bind("<Button-1>", lambda _e: self._open_time_picker(var, parent),
                    add="+")
        widget.time_variable = var
        return widget

    def attach_entry_suggestions(self, widget, provider, on_pick=None, limit=8):
        """Attach a live, read-only suggestion list to any Tk entry widget."""
        def hide():
            win = getattr(self, "_suggest_win", None)
            if win is not None:
                try:
                    win.destroy()
                except Exception:
                    pass
            self._suggest_win = None

        def show(_event=None):
            hide()
            try:
                values = list(provider(widget.get().strip()) or [])
            except Exception:
                values = []
            if not values:
                return
            values = values[:limit]
            win = tk.Toplevel(self.root)
            win.overrideredirect(True)
            win.configure(bg=self.THEME["card"])
            height = min(limit, len(values))
            lb = tk.Listbox(win, height=height, width=max(34, min(70, max(len(v) for v in values) + 2)),
                            font=("Segoe UI",9), bg=self.THEME["card"], fg=self.THEME["fg"],
                            selectbackground=self.THEME["accent"], activestyle="dotbox",
                            relief=tk.SOLID, bd=1)
            lb.pack(fill="both", expand=True)
            for value in values:
                lb.insert(tk.END, value)
            x = widget.winfo_rootx()
            y = widget.winfo_rooty() + widget.winfo_height() + 2
            win.geometry(f"+{max(0, x)}+{max(0, y)}")
            win.lift()

            def pick(_event=None):
                selection = lb.curselection()
                if not selection:
                    return
                value = lb.get(selection[0])
                try:
                    if on_pick:
                        on_pick(value)
                    else:
                        widget.delete(0, tk.END)
                        widget.insert(0, value)
                finally:
                    hide()

            lb.bind("<<ListboxSelect>>", pick)
            lb.bind("<Return>", pick)
            lb.bind("<Escape>", lambda _e: hide())
            win.bind("<FocusOut>", lambda _e: self.root.after(150, hide))
            self._suggest_win = win

        widget.bind("<KeyRelease>", show)
        widget.bind("<FocusIn>", show)
        return widget

    def attach_combo_suggestions(self, combo, provider, limit=12):
        """Filter a combobox's values as the user types without changing its value."""
        def update(_event=None):
            try:
                values = list(provider(combo.get().strip()) or [])[:limit]
                if values:
                    combo.configure(values=values)
            except Exception:
                pass
        combo.bind("<KeyRelease>", update)
        return combo

    def text_area(self, parent, **kw):
        defaults = {"font":("Segoe UI",10),"bg":self.THEME["input"],
                    "fg":self.THEME["fg"],"relief":tk.FLAT,"bd":6,"height":4}
        defaults.update(kw)
        return tk.Text(parent, **defaults)

    def button(self, parent, text, cmd=None, **kw):
        defaults = {"font":("Segoe UI",9),"bg":self.THEME["accent"],"fg":"white",
                    "relief":tk.FLAT,"cursor":"hand2"}
        defaults.update(kw)
        return tk.Button(parent, text=text, command=cmd, **defaults)

    def card(self, parent, color, lbl, val):
        f = tk.Frame(parent, bg=color, bd=0, highlightthickness=0)
        self.label(f, lbl, font=("Segoe UI",9), fg="white", bg=color).pack(padx=12,pady=(7,0))
        self.label(f, val, font=("Segoe UI",16,"bold"), fg="white", bg=color).pack(padx=12,pady=(0,7))
        return f

    def tree(self, parent, cols, rows=None):
        tree = ttk.Treeview(parent, columns=cols, show="headings", selectmode="browse")
        vsb = ttk.Scrollbar(parent, orient="vertical", command=tree.yview)
        hsb = ttk.Scrollbar(parent, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        for c in cols:
            tree.heading(c, text=c)
            tree.column(c, width=120, minwidth=60)
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("Treeview", background=self.THEME["card"], foreground=self.THEME["fg"],
                        fieldbackground=self.THEME["card"], rowheight=28)
        style.configure("Treeview.Heading", background=self.THEME["accent"], foreground="white")
        if rows:
            for r in rows:
                tree.insert("","end",values=tuple(r))
        return tree, vsb, hsb

    SIDEBAR_PERMS = {
        "admission": "admissions", "admission_form": "admissions",
        "student": "students", "search": "students",
        "course": "courses", "enroll": "enrollments",
        "billing": "billing", "payment": "payments",
        "revenue": "statement", "profit": "statement", "accounting": "statement",
        "expense": "expenses", "instructor": "instructors",
        "vehicle": "vehicles", "scheduling": "schedule",
        "attendance": "attendance", "staff_attendance": "staff", "license": "tests",
        "certificate": "certificates", "inventory": "inventory",
        "service": "services", "inquiry": "inquiries",
        "asset": "assets", "employee": "employees",
        "debtors": "debtors", "reports": "reports",
    }
    # Dashboard is permission-gated like every other section: if the admin has
    # not allowed it, the staff account must land on an allowed module instead.
    ALWAYS_VISIBLE = {"settings", "backup", "about"}
    ISSUED_BY_TABLES = {
        "vehicles", "billing", "expenses", "incomes", "attendance", "daily_attendance",
        "scheduling", "license_tests", "inventory", "services", "inquiries",
        "assets", "staff_attendance",
    }

    def is_admin(self):
        return bool(self.user) and str(self.user.get("role", "")).lower() in (
            "admin", "administrator", "super administrator")

    def can(self, key):
        if not self.user:
            return False
        if self.is_admin():
            return True
        perms = self.user.get("permissions") or {}
        return bool(perms.get(key, False))

    def sidebar(self, active=None):
        self.current_module = active
        sb = tk.Frame(self.root, bg=self.THEME["sidebar"], width=280)
        sb.place(relx=0, rely=0, relwidth=0.2, relheight=1)
        self.label(sb, APP_NAME, font=("Segoe UI",12,"bold"),
                   fg=self.THEME["highlight"], bg=self.THEME["sidebar"]).pack(pady=(20,0))
        if self.user:
            self.label(sb, f"{self.user['username']} ({self.user['role']})",
                       font=("Segoe UI",8), bg=self.THEME["sidebar"]).pack(pady=5)
        S = self.tr
        items = [
            ("\u2302  "+S("dashboard"),"dashboard"),
            ("\u2500\u2500 NAMASTE STUDENT \u2500\u2500", None),
            ("\U0001F4DD  New Student","admission_form"),
            ("\U0001F393  Namaste Student","student"),
            ("\U0001F4DA  "+S("courses"),"course"),
            ("\U0001F4D1  Enrollments","enroll"),
            ("\u2500\u2500 NAMASTE ACCOUNTING \u2500\u2500", None),
            ("\U0001F4B0  Income","billing"),
            ("\U0001F4B5  "+S("payments"),"payment"),
            ("\U0001F4C8  "+S("revenue"),"revenue"),
            ("\U0001F4B5  "+S("expenses"),"expense"),
            ("\U0001F4C9  "+S("profit"),"profit"),
            ("\U0001F9D1  "+S("instructors"),"instructor"),
            ("\U0001F697  "+S("vehicles"),"vehicle"),
            ("\U0001F4C5  "+S("scheduling"),"scheduling"),
            ("\u2705  "+S("attendance"),"attendance"),
            ("\U0001F465  Staff Attendance","staff_attendance"),
            ("\U0001F3C1  "+S("license_tests"),"license"),
            ("\U0001F4DC  "+S("certificates"),"certificate"),
            ("\U0001F4E6  "+S("inventory"),"inventory"),
            ("\U0001F6E0  Services (duration & price)","service"),
            ("\U0001F4DE  Inquiries","inquiry"),
            ("\U0001F3E2  Assets","asset"),
            ("\U0001F465  "+S("employees"),"employee"),
            ("\U0001F4CA  Namaste Accounting","accounting"),
            ("\U0001F9EE  Student fees & debtors","debtors"),
            ("\U0001F4CB  "+S("reports"),"reports"),
            ("\U0001F50D  "+S("search"),"search"),
            ("\u2699  "+S("settings"),"settings"),
            ("\U0001F4BE  "+S("backup_restore"),"backup"),
            ("\U0001F5B9  "+S("about"),"about"),
        ]
        if self.user and not self.is_admin():
            items = [(t, m) for (t, m) in items if m is None or m in self.ALWAYS_VISIBLE or self.can(self.SIDEBAR_PERMS.get(m, m))]
            pruned = []
            for idx, (t, m) in enumerate(items):
                if m is None:
                    following = [mm for _, mm in items[idx+1:]]
                    if not following or following[0] is None:
                        continue
                pruned.append((t, m))
            items = pruned
        bf = tk.Frame(sb, bg=self.THEME["sidebar"])
        bf.pack(side="top", fill="x", padx=5, pady=(4, 2))
        self.button(bf, S("backup_now"), self.backup, bg=self.THEME["card"], fg=self.THEME["fg"]).pack(fill="x",pady=1,ipady=2)

        # Theme and logout stay at the very bottom of the sidebar.
        tf = tk.Frame(sb, bg=self.THEME["sidebar"])
        tf.pack(side="bottom", fill="x", padx=5, pady=(2, 8))
        self.button(tf, S("theme", theme=self.theme_name.title()), self.toggle_theme,
                    bg=self.THEME["card"], fg=self.THEME["fg"]).pack(fill="x",pady=1,ipady=2)
        self.button(tf, S("logout"), self.show_login, bg=self.THEME["highlight"]).pack(fill="x",pady=1,ipady=2)

        sf = tk.Frame(sb, bg=self.THEME["sidebar"])
        sf.pack(side="top", fill="both", expand=True, padx=5, pady=(4, 2))
        canvas = tk.Canvas(sf, bg=self.THEME["sidebar"], highlightthickness=0, bd=0)
        scrollbar = tk.Scrollbar(sf, orient="vertical", command=canvas.yview)
        sf_inner = tk.Frame(canvas, bg=self.THEME["sidebar"])
        sf_inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=sf_inner, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        def _wheel(event):
            canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
        canvas.bind("<MouseWheel>", _wheel)
        sf_inner.bind("<MouseWheel>", _wheel)
        for txt, mod in items:
            if mod is None:
                tk.Label(sf_inner, text=txt, font=("Segoe UI",8,"bold"),
                         fg=self.THEME["highlight"], bg=self.THEME["sidebar"],
                         anchor="w").pack(fill="x", pady=(7,2), padx=3)
                continue
            bg = self.THEME["highlight"] if mod == active else self.THEME["sidebar"]
            fg = "white" if mod == active else self.THEME["fg"]
            btn = tk.Button(sf_inner, text=txt, font=("Segoe UI", 9),
                            bg=bg, fg=fg, relief=tk.FLAT, bd=0, anchor="w",
                            cursor="hand2", command=lambda m=mod: self.open(m))
            btn.pack(fill="x", pady=0, ipady=5, padx=3)
            btn.bind("<MouseWheel>", _wheel)
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

    def header(self, parent, title):
        hdr = tk.Frame(parent, bg=self.THEME["card"], height=50)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)
        self.label(hdr, title, font=("Segoe UI",16,"bold"),
                   fg=self.THEME["highlight"], bg=self.THEME["card"]).pack(side="left",padx=20)
        clock = self.label(hdr, "", font=("Segoe UI",9,"bold"),
                           fg=self.THEME["fg"], bg=self.THEME["card"])
        clock.pack(side="right", padx=16)
        try:
            clock.configure(cursor="hand2")
            clock.bind("<Button-1>", lambda _e: self.show_calendar_dialog())
        except Exception:
            pass
        def _tick():
            if not clock.winfo_exists():
                return
            now = datetime.datetime.now()
            english = now.strftime("%a %d %b %Y  %H:%M:%S")
            try:
                nepali = nepali_calendar.format_bs(now.date(), script="ne", weekday=True)
                clock.configure(text=f"{nepali}  •  {english}")
            except Exception:
                clock.configure(text=english)
            clock.after(1000, _tick)
        _tick()
        return hdr

    def show_calendar_dialog(self, on_select=None, title=None, mode="date", anchor=None):
        """One reusable digital calendar/time control for the whole software.

        It opens at the top-right corner of the application. ``mode`` is
        ``date`` (returns a date object, preserving existing callers), ``time``
        (returns HH:MM) or ``datetime`` (returns ISO date plus HH:MM). English
        and Nepali views share the same Bikram Sambat tables; stored values are
        always ISO date / 24-hour time strings.
        """
        win = tk.Toplevel(self.root)
        win.title(title or ("Select date & time" if mode != "date" else
                            ("Select date" if on_select else "Digital calendar")))
        win.configure(bg=self.THEME["bg"])
        win.transient(self.root)
        try:
            root_x, root_y = self.root.winfo_rootx(), self.root.winfo_rooty()
            root_w = self.root.winfo_width() or 1280
            anchor_w = anchor.winfo_width() if anchor is not None else 0
            left = max(0, root_x + root_w - 780 - 12 - max(0, anchor_w))
            top = max(0, root_y + 8)
            win.geometry(f"780x560+{left}+{top}")
        except Exception:
            win.geometry("780x560")
        today = datetime.date.today()
        try:
            today_bs = nepali_calendar.ad_to_bs(today)
        except Exception:
            today_bs = (2083, 8, 1)
        view = {
            "lang": "ne", "selected": today, "bs": today_bs,
            "year": today.year, "month": today.month,
            "bs_year": today_bs[0], "bs_month": today_bs[1],
        }
        en_months = list(calendar.month_name)[1:]
        year_var = tk.StringVar(value=str(today_bs[0]))
        month_var = tk.StringVar(value=nepali_calendar.BS_MONTHS_NP[today_bs[1] - 1])
        top = tk.Frame(win, bg=self.THEME["bg"]); top.pack(fill="x", padx=14, pady=10)
        lang_frame = tk.Frame(top, bg=self.THEME["bg"]); lang_frame.pack(side="left")
        title = tk.Label(top, text="", font=("Segoe UI",13,"bold"),
                         bg=self.THEME["bg"], fg=self.THEME["highlight"])
        title.pack(side="left", expand=True)
        nav = tk.Frame(top, bg=self.THEME["bg"]); nav.pack(side="right")
        year_spin = tk.Spinbox(nav, width=7, textvariable=year_var, command=lambda: apply_period())
        month_box = ttk.Combobox(nav, textvariable=month_var, state="readonly", width=12)
        month_box.bind("<<ComboboxSelected>>", lambda _e: apply_period())
        days = tk.Frame(win, bg=self.THEME["card"]); days.pack(fill="both", expand=True, padx=14, pady=4)
        info = tk.Label(win, text="", font=("Segoe UI",10,"bold"),
                        bg=self.THEME["bg"], fg=self.THEME["fg"], justify="left")
        info.pack(fill="x", padx=14, pady=(8, 2))
        clock = tk.Label(win, text="", font=("Segoe UI",9),
                         bg=self.THEME["bg"], fg=self.THEME.get("muted", self.THEME["fg"]))
        clock.pack(fill="x", padx=14, pady=(0, 10))
        now_time = datetime.datetime.now()
        hour_var = tk.StringVar(value=f"{now_time.hour:02d}")
        minute_var = tk.StringVar(value=f"{now_time.minute:02d}")
        if mode in ("time", "datetime"):
            time_row = tk.Frame(win, bg=self.THEME["bg"])
            time_row.pack(fill="x", padx=14, pady=(0, 8))
            self.label(time_row, "Digital time (HH:MM):", bg=self.THEME["bg"]).pack(side="left")
            tk.Spinbox(time_row, from_=0, to=23, width=4, format="%02.0f",
                       textvariable=hour_var).pack(side="left", padx=4)
            self.label(time_row, ":", bg=self.THEME["bg"]).pack(side="left")
            tk.Spinbox(time_row, from_=0, to=59, width=4, format="%02.0f",
                       textvariable=minute_var).pack(side="left", padx=4)
            self.label(time_row, "(Nepal time)", bg=self.THEME["bg"],
                       fg=self.THEME.get("muted", self.THEME["fg"])).pack(side="left", padx=6)

        def set_language(lang):
            view["lang"] = lang
            if lang == "en":
                view["year"], view["month"] = view["selected"].year, view["selected"].month
            else:
                try:
                    view["bs"] = nepali_calendar.ad_to_bs(view["selected"])
                except Exception:
                    view["bs"] = today_bs
                view["bs_year"], view["bs_month"] = view["bs"][0], view["bs"][1]
            render()

        def move(delta):
            if view["lang"] == "en":
                month = view["month"] + delta
                year = view["year"]
                while month < 1: month += 12; year -= 1
                while month > 12: month -= 12; year += 1
                view["year"], view["month"] = year, month
            else:
                month = view["bs_month"] + delta
                year = view["bs_year"]
                while month < 1: month += 12; year -= 1
                while month > 12: month -= 12; year += 1
                if year not in nepali_calendar.BS_MONTH_DAYS:
                    year = view["bs_year"]; month = view["bs_month"]
                view["bs_year"], view["bs_month"] = year, month
            render()

        def select_date(date_value):
            view["selected"] = date_value
            try:
                view["bs"] = nepali_calendar.ad_to_bs(date_value)
                view["bs_year"], view["bs_month"] = view["bs"][0], view["bs"][1]
            except Exception:
                pass
            view["year"], view["month"] = date_value.year, date_value.month
            render()

        def go_today():
            select_date(datetime.date.today())

        def copy_iso():
            try:
                win.clipboard_clear(); win.clipboard_append(view["selected"].isoformat())
            except Exception:
                pass

        def apply_period():
            try:
                target_year = int(str(year_var.get()).strip())
                label = month_var.get().strip()
                if view["lang"] == "en":
                    target_month = en_months.index(label) + 1
                    view["year"], view["month"] = target_year, target_month
                    last = calendar.monthrange(target_year, target_month)[1]
                    view["selected"] = datetime.date(target_year, target_month, min(view["selected"].day, last))
                else:
                    names = list(nepali_calendar.BS_MONTHS_NP)
                    if label not in names:
                        names = list(nepali_calendar.BS_MONTHS_EN)
                    target_month = names.index(label) + 1
                    lengths = nepali_calendar.BS_MONTH_DAYS.get(target_year)
                    if not lengths:
                        raise ValueError("This BS year is outside the supported calendar range.")
                    day = min(view["selected"].day, lengths[target_month - 1])
                    view["bs_year"], view["bs_month"] = target_year, target_month
                    view["selected"] = nepali_calendar.bs_to_ad(target_year, target_month, day)
                    view["bs"] = (target_year, target_month, day)
            except Exception as ex:
                messagebox.showwarning("Date", str(ex), parent=win)
            render()

        def use_selected():
            if on_select:
                if mode == "date":
                    on_select(view["selected"])
                else:
                    try:
                        hh = max(0, min(23, int(str(hour_var.get()).strip())))
                        mm = max(0, min(59, int(str(minute_var.get()).strip())))
                    except Exception:
                        hh, mm = now_time.hour, now_time.minute
                    clock_text = f"{hh:02d}:{mm:02d}"
                    on_select(clock_text if mode == "time" else
                              f"{view['selected'].isoformat()} {clock_text}")
            win.destroy()

        tk.Button(lang_frame, text="English", font=("Segoe UI",9),
                  command=lambda: set_language("en")).pack(side="left", padx=2)
        tk.Button(lang_frame, text="नेपाली", font=("Segoe UI",9),
                  command=lambda: set_language("ne")).pack(side="left", padx=2)
        tk.Button(nav, text="◀", width=3, command=lambda: move(-1)).pack(side="left", padx=2)
        year_spin.pack(side="left", padx=2)
        month_box.pack(side="left", padx=2)
        tk.Button(nav, text="Today", command=go_today).pack(side="left", padx=2)
        tk.Button(nav, text="▶", width=3, command=lambda: move(1)).pack(side="left", padx=2)
        tk.Button(nav, text="Copy ISO", command=copy_iso).pack(side="left", padx=2)
        if on_select:
            use_text = {"date": "Use this date", "time": "Use this time",
                        "datetime": "Use date & time"}.get(mode, "Use this date")
            tk.Button(nav, text=use_text, bg="#27ae60", fg="white",
                      font=("Segoe UI",9,"bold"), command=use_selected).pack(side="left", padx=4)

        def cell(text, command, selected=False):
            return tk.Button(days, text=text, width=5, relief=tk.FLAT,
                             font=("Segoe UI",10,"bold" if selected else "normal"),
                             bg=self.THEME["highlight"] if selected else self.THEME["card"],
                             fg="white" if selected else self.THEME["fg"],
                             activebackground=self.THEME["highlight"], command=command)

        def render():
            for child in list(days.winfo_children()):
                child.destroy()
            ne = view["lang"] == "ne"
            if ne:
                years = sorted(nepali_calendar.BS_MONTH_DAYS)
                year_spin.configure(from_=min(years), to=max(years))
                month_box.configure(values=list(nepali_calendar.BS_MONTHS_NP))
                year_var.set(str(view["bs_year"]))
                month_var.set(nepali_calendar.BS_MONTHS_NP[view["bs_month"] - 1])
            else:
                year_spin.configure(from_=1900, to=2100)
                month_box.configure(values=en_months)
                year_var.set(str(view["year"]))
                month_var.set(en_months[view["month"] - 1])
            weekdays = nepali_calendar.WEEKDAYS_NP if ne else nepali_calendar.WEEKDAYS_EN
            for col, label in enumerate(weekdays):
                tk.Label(days, text=label, font=("Segoe UI",9,"bold"),
                         bg=self.THEME["card"], fg=self.THEME["highlight"]).grid(row=0,column=col,pady=4)
            if ne:
                year, month = view["bs_year"], view["bs_month"]
                lengths = nepali_calendar.BS_MONTH_DAYS.get(year)
                if not lengths:
                    title.configure(text="Date outside supported BS range")
                    return
                total = lengths[month - 1]
                first_ad = nepali_calendar.bs_to_ad(year, month, 1)
                title.configure(text=f"{nepali_calendar.BS_MONTHS_NP[month-1]} {nepali_calendar.np_number(year)}")
                day_text = nepali_calendar.np_number
                def date_for(day): return nepali_calendar.bs_to_ad(year, month, day)
            else:
                year, month = view["year"], view["month"]
                total = calendar.monthrange(year, month)[1]
                first_ad = datetime.date(year, month, 1)
                title.configure(text=first_ad.strftime("%B %Y"))
                day_text = str
                def date_for(day): return datetime.date(year, month, day)
            offset = first_ad.weekday()  # Monday-first grid
            for i in range(offset):
                tk.Label(days, text="", bg=self.THEME["card"]).grid(row=1,column=i)
            for day in range(1, total + 1):
                value = date_for(day)
                idx = offset + day - 1
                cell(day_text(day), lambda d=value: select_date(d),
                     selected=value == view["selected"]).grid(row=1 + idx // 7, column=idx % 7, padx=2, pady=2)

        def tick_info():
            if not win.winfo_exists():
                return
            selected = view["selected"]
            try:
                bs_text = nepali_calendar.format_bs(selected, script="ne" if view["lang"] == "ne" else "en", weekday=False)
            except Exception:
                bs_text = "—"
            info.configure(text=f"ISO / stored date: {selected.isoformat()}    •    Bikram Sambat: {bs_text}")
            clock.configure(text=datetime.datetime.now().strftime("Device time: %a %d %b %Y  %H:%M:%S"))
            win.after(1000, tick_info)

        render(); tick_info()

    def open(self, module):
        if not self.user:
            self.show_login()
            return
        if self.password_change_required:
            self._change_password(force=True, on_success=self.show_dashboard)
            return
        if (not self.is_admin() and module not in self.ALWAYS_VISIBLE
                and not self.can(self.SIDEBAR_PERMS.get(module, module))):
            messagebox.showwarning("Permission denied",
                                   "The administrator has not allowed this section for your account.")
            return
        m = {"dashboard":self.show_dashboard,"admission":self.show_admission,"student":self.show_students,"billing":self.show_billing,
             "revenue":self.show_revenue,"expense":self.show_expenses,"profit":self.show_profit,
             "instructor":self.show_instructors,"vehicle":self.show_vehicles,
             "scheduling":self.show_scheduling,"attendance":self.show_attendance,
             "staff_attendance":self.show_staff_attendance,
             "license":self.show_license,"certificate":self.show_certificates,
             "inventory":self.show_inventory,"employee":self.show_employees,
             "service":self.show_services,"inquiry":self.show_inquiries,"asset":self.show_assets,
             "accounting":self.show_accounting,"debtors":self.show_debtors,"reports":self.show_reports,
             "search":self.show_search,"settings":self.show_settings,
             "backup":self.show_backup,"about":self.show_about,
             "payment":self.show_payments,"course":self.show_courses,
             "enroll":self.show_student_courses,"admission_form":self.show_admission_form}
        if module in m:
            m[module]()

    def show_admission_form(self):
        if not self.user:
            self.show_login()
            return
        AdmissionFormWindow(self)

    def toggle_theme(self):
        if not self.user:
            self.show_login()
            return
        self.theme_name = "light" if self.theme_name == "dark" else "dark"
        self.THEME = THEMES[self.theme_name]
        self._set_setting("theme", self.theme_name)
        if self.current_module:
            self.open(self.current_module)
        else:
            self.show_dashboard()

    def main_area(self):
        """Return a scrollable content area so every section can reach its bottom."""
        canvas = tk.Canvas(self.root, bg=self.THEME["bg"], highlightthickness=0, bd=0)
        canvas.place(relx=0.2, rely=0, relwidth=0.8, relheight=1)
        scrollbar = ttk.Scrollbar(self.root, orient="vertical", command=canvas.yview)
        scrollbar.place(relx=0.99, rely=0, relwidth=0.012, relheight=1)
        inner = tk.Frame(canvas, bg=self.THEME["bg"])
        window_id = canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfig(window_id, width=e.width))
        def _wheel(event):
            canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
        canvas.bind("<MouseWheel>", _wheel)
        inner.bind("<MouseWheel>", _wheel)
        return inner

    def _setup_shortcuts(self):
        self.root.bind("<Control-d>", lambda e: self.open("dashboard"))
        self.root.bind("<Control-s>", lambda e: self.open("student"))
        self.root.bind("<Control-b>", lambda e: self.open("billing"))
        self.root.bind("<Control-a>", lambda e: self.open("attendance"))
        self.root.bind("<Control-p>", lambda e: self.open("payment"))
        self.root.bind("<Control-l>", lambda e: self.show_login())
        # Self-heal the Desktop / Start Menu launcher on every start.
        threading.Thread(target=self._ensure_shortcuts, daemon=True).start()

    def _launch_target(self):
        if getattr(sys, "frozen", False):
            return os.path.abspath(sys.executable)
        exe = os.path.join(os.path.dirname(DB_PATH), "dist", "NamasteBuddha", "NamasteBuddha.exe")
        return exe if os.path.exists(exe) else os.path.abspath(sys.executable)

    def _shortcut_icon(self):
        ico = os.path.join(os.path.dirname(DB_PATH), "namaste.ico")
        if os.path.exists(ico):
            return ico
        return _resource_path("namaste.ico")

    def _shortcut_paths(self):
        paths = []
        locations = (
            ("USERPROFILE", "Desktop"),
            ("PUBLIC", "Desktop"),
            ("APPDATA", os.path.join("Microsoft", "Windows", "Start Menu", "Programs")),
        )
        for env_name, sub in locations:
            base = os.environ.get(env_name, "")
            if not base:
                continue
            folder = os.path.join(base, sub)
            if os.path.isdir(folder):
                paths.append(os.path.join(folder, "Namaste Buddha ERP.lnk"))
        return paths

    def _ensure_shortcuts(self):
        """Create or refresh the Desktop and Start Menu launchers."""
        try:
            target = self._launch_target()
            if not target or not os.path.exists(target):
                return
            icon = self._shortcut_icon()
            icon_value = (icon + ",0") if icon and os.path.exists(icon) else target + ",0"
            workdir = os.path.dirname(target)
            paths = self._shortcut_paths()
            if not paths:
                return
            try:
                import win32com.client
                shell = win32com.client.Dispatch("WScript.Shell")
                for path in paths:
                    lnk = shell.CreateShortcut(path)
                    lnk.TargetPath = target
                    lnk.WorkingDirectory = workdir
                    lnk.IconLocation = icon_value
                    lnk.Description = BUSINESS_NAME + " ERP"
                    lnk.WindowStyle = 1
                    lnk.Save()
                return
            except Exception:
                pass
            # Fallback when pywin32 is not bundled.
            quoted = lambda value: "'" + str(value).replace("'", "''") + "'"
            lines = ["$ws = New-Object -ComObject WScript.Shell"]
            for path in paths:
                lines += [
                    f"$s = $ws.CreateShortcut({quoted(path)})",
                    f"$s.TargetPath = {quoted(target)}",
                    f"$s.WorkingDirectory = {quoted(workdir)}",
                    f"$s.IconLocation = {quoted(icon_value)}",
                    "$s.Description = '" + BUSINESS_NAME + " ERP'",
                    "$s.Save()",
                ]
            fd, ps1 = tempfile.mkstemp(suffix=".ps1")
            os.close(fd)
            try:
                with open(ps1, "w", encoding="utf-8-sig") as handle:
                    handle.write("\n".join(lines))
                subprocess.run(
                    ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps1],
                    creationflags=0x08000000, timeout=30, check=False,
                )
            finally:
                try:
                    os.remove(ps1)
                except OSError:
                    pass
        except Exception:
            pass

    def _get_signature_lock(self):
        lock = getattr(self, "_signature_lock", None)
        if lock is None:
            lock = threading.Lock()
            self._signature_lock = lock
        return lock

    def _db_change_token(self):
        """Cheap committed-change token from one read-only SQLite connection.

        ``PRAGMA data_version`` changes for commits made on every other
        connection, including mobile/server writes. It does not read table
        contents and the connection never holds a read transaction open.
        """
        lock = getattr(self, "_db_watch_lock", None)
        if lock is None:
            lock = threading.Lock()
            self._db_watch_lock = lock
        with lock:
            if (getattr(self, "exit_requested", False)
                    or getattr(self, "_db_watch_closed", False)):
                return None
            conn = getattr(self, "_db_watch_conn", None)
            if conn is None:
                try:
                    conn = sqlite3.connect(
                        f"file:{DB_PATH}?mode=ro", uri=True,
                        check_same_thread=False, timeout=15,
                    )
                    conn.execute("PRAGMA busy_timeout=15000")
                    self._db_watch_conn = conn
                except (OSError, sqlite3.Error):
                    return None
            try:
                return conn.execute("PRAGMA data_version").fetchone()[0]
            except sqlite3.Error:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
                self._db_watch_conn = None
                return None

    def _close_db_watch(self):
        """Release the read-only monitor connection during shutdown."""
        lock = getattr(self, "_db_watch_lock", None)
        if lock is None:
            self._db_watch_closed = True
            with self._get_signature_lock():
                self._signature_cache = {False: None, True: None}
                self._notify_cache = None
                self._settings_cache = {}
                self._settings_cache_token = None
            return
        with lock:
            self._db_watch_closed = True
            conn = getattr(self, "_db_watch_conn", None)
            self._db_watch_conn = None
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
        with self._get_signature_lock():
            self._signature_cache = {False: None, True: None}
            self._notify_cache = None
            self._settings_cache = {}
            self._settings_cache_token = None

    def _db_signature(self, deep=True):
        """Return a cached content signature until SQLite reports a commit."""
        deep = bool(deep)
        with self._get_signature_lock():
            token = self._db_change_token()
            cache = getattr(self, "_signature_cache", None)
            if cache is None:
                cache = {False: None, True: None}
                self._signature_cache = cache
            entry = cache.get(deep)
            if token is not None and entry is not None and entry[0] == token:
                return entry[1]
            signature = self._compute_db_signature(deep)
            if token is not None and signature is not None:
                cache[deep] = (token, signature)
            return signature

    def _compute_db_signature(self, deep=True):
        """Content signature used to detect app/Drive/mobile writes.

        deep=False skips the per-table row hashing (full scans of attendance,
        notifications and expenses every tick were burning CPU on low-end
        laptops); the caller runs a deep pass every few ticks instead.
        """
        try:
            conn = get_db()
            try:
                row = conn.execute(
                    """SELECT
                         (SELECT COUNT(*) FROM students),
                         (SELECT COALESCE(MAX(updated_at),'') FROM students),
                         (SELECT COUNT(*) FROM payments),
                         (SELECT COALESCE(SUM(amount),0) FROM payments),
                         (SELECT COALESCE(MAX(id),0) FROM payments),
                         (SELECT COUNT(*) FROM billing),
                         (SELECT COALESCE(SUM(total),0) FROM billing),
                         (SELECT COALESCE(SUM(paid),0) FROM billing),
                         (SELECT COALESCE(SUM(due),0) FROM billing),
                         (SELECT COUNT(*) FROM student_courses),
                         (SELECT COALESCE(SUM(deposit),0) FROM student_courses),
                         (SELECT COALESCE(SUM(balance),0) FROM student_courses),
                         (SELECT COUNT(*) FROM receipts),
                         (SELECT COUNT(*) FROM admission_forms),
                         (SELECT COALESCE(MAX(updated_at),'') FROM admission_forms)"""
                ).fetchone()
                digest = hashlib.sha1()
                tables = ("courses", "instructors", "employees", "vehicles",
                          "inventory", "scheduling", "daily_attendance",
                          "license_tests", "certificates", "notifications",
                          "expenses", "expense_categories")
                if deep:
                    for table in tables:
                        try:
                            for record in conn.execute(f"SELECT * FROM {table} ORDER BY rowid"):
                                digest.update(repr(tuple(record)).encode("utf-8", "ignore"))
                        except sqlite3.Error:
                            continue
                else:
                    for table in tables:
                        try:
                            row_t = conn.execute(
                                f"SELECT COUNT(*), COALESCE(MAX(rowid),0) FROM {table}"
                            ).fetchone()
                            digest.update(repr(tuple(row_t)).encode("utf-8", "ignore"))
                        except sqlite3.Error:
                            continue
                return tuple(row) + (digest.hexdigest(),)
            finally:
                conn.close()
        except Exception:
            return None

    def _has_open_dialog(self):
        try:
            for widget in self.root.winfo_children():
                if isinstance(widget, tk.Toplevel) and widget.winfo_exists():
                    if widget.state() != "withdrawn":
                        return True
        except Exception:
            pass
        return False

    def _start_live_refresh(self):
        self._sig_tick = 0
        self._live_signature = self._db_signature()
        self._alert_snapshot = self._notify_snapshot()
        try:
            self.root.after(3000, self._live_refresh_tick)
        except Exception:
            pass

    def _live_refresh_tick(self):
        if getattr(self, "exit_requested", False):
            return
        try:
            self._sig_tick = getattr(self, "_sig_tick", 0) + 1
            signature = self._db_signature(deep=self._sig_tick % 20 == 0)
            if self._live_signature is None:
                self._live_signature = signature
            elif signature is not None and signature != self._live_signature:
                self._live_signature = signature
                if self.user and self.current_module and not self._has_open_dialog():
                    self.open(self.current_module)
        except Exception:
            pass
        try:
            self._maybe_run_reminders()
        except Exception:
            pass
        try:
            self._check_live_alerts()
        except Exception:
            pass
        try:
            self.root.after(3000, self._live_refresh_tick)
        except Exception:
            pass

    def _notify_snapshot(self):
        """Cache alert feed counters until SQLite reports a committed write."""
        with self._get_signature_lock():
            token = self._db_change_token()
            entry = getattr(self, "_notify_cache", None)
            if token is not None and entry is not None and entry[0] == token:
                return entry[1]
            snap = self._compute_notify_snapshot()
            if token is not None and snap:
                self._notify_cache = (token, snap)
            return snap

    def _compute_notify_snapshot(self):
        """Latest ids/counts per feed, used to detect anything newly written."""
        snap = {}
        try:
            conn = get_db()
            try:
                queries = {
                    "payments": "SELECT COALESCE(MAX(id),0), COUNT(*), COALESCE(SUM(amount),0) FROM payments",
                    "students": "SELECT COALESCE(MAX(id),0), COUNT(*) FROM students",
                    "admissions": "SELECT COALESCE(MAX(id),0), COUNT(*) FROM admission_forms",
                    "schedules": "SELECT COALESCE(MAX(id),0), COUNT(*) FROM scheduling",
                    "invoices": "SELECT COALESCE(MAX(id),0), COUNT(*) FROM billing",
                    "notifications": "SELECT COALESCE(MAX(id),0), COUNT(*) FROM notifications",
                }
                for key, sql in queries.items():
                    try:
                        row = conn.execute(sql).fetchone()
                        snap[key] = tuple(row) if row else ()
                    except sqlite3.Error:
                        snap[key] = ()
            finally:
                conn.close()
        except Exception:
            pass
        return snap

    def _maybe_run_reminders(self):
        """Generate fee/debtor reminders on admin-configured schedule.

        Reminders are persisted in the notification feed, deduplicated per
        invoice/day, and announced with the selected language voice + bell.
        """
        if not getattr(self, "user", None):
            return
        if (self._get_setting("reminder_enabled", "1") or "1") != "1":
            return
        now_dt = datetime.datetime.now()
        today = now_dt.date().isoformat()
        slot = now_dt.strftime("%H:%M")
        configured = [x.strip() for x in str(self._get_setting("reminder_times", "08:00,18:00") or "").split(",") if x.strip()]
        if configured and slot not in configured:
            return
        slot_key = today + "|" + slot
        if self._get_setting("reminder_last_slot", "") == slot_key:
            return
        try:
            days = max(2, min(3, int(self._get_setting("reminder_days", "3") or 3)))
        except (TypeError, ValueError):
            days = 3
        roles = str(self._get_setting("reminder_roles", "Admin,Staff") or "Admin,Staff")
        cutoff = (now_dt.date() - datetime.timedelta(days=days)).isoformat()
        created = 0
        conn = None
        try:
            conn = get_db()
            rows = conn.execute(
                """SELECT b.id, b.invoice_no, b.total, b.paid, b.due, b.date,
                          b.issued_by, s.name AS student_name, s.admission_no, s.phone
                     FROM billing b LEFT JOIN students s ON s.id=b.student_id
                    WHERE COALESCE(b.due,0) > 0 AND date(COALESCE(b.date,'1970-01-01')) <= date(?)
                    ORDER BY b.date, b.id LIMIT 200""",
                (cutoff,),
            ).fetchall()
            for r in rows:
                marker = f"[REMINDER|billing|{r['id']}|{today}]"
                if conn.execute("SELECT 1 FROM notifications WHERE message LIKE ? LIMIT 1", (marker + "%",)).fetchone():
                    continue
                who = (r["issued_by"] or "system").strip()
                amt = float(r["due"] or 0)
                name = r["student_name"] or r["admission_no"] or "Student"
                en = (f"Fee reminder for {name}: NPR {amt:,.0f} has been due since {r['date']}. "
                      f"Recipients {roles}. Issued by {who}.")
                ne = (f"शुल्क सम्झौता: {name} को रु {amt:,.0f} {r['date']} देखि बाँकी छ। "
                      f"प्राप्तकर्ता {roles}। जारी गर्ने {who}।")
                payload = marker + " " + json.dumps({"en": en, "np": ne}, ensure_ascii=False)
                conn.execute(
                    "INSERT INTO notifications(message,type,date,read) VALUES(?,?,?,0)",
                    (payload, "reminder", now_dt.isoformat(timespec="seconds")),
                )
                created += 1
            if created:
                conn.commit()
                self.audit("Generated fee reminders", f"{created} reminder(s), {days}-day rule")
            self._set_setting("reminder_last_slot", slot_key)
        except Exception:
            try:
                if conn is not None:
                    conn.rollback()
            except Exception:
                pass
        finally:
            try:
                if conn is not None:
                    conn.close()
            except Exception:
                pass

    def _check_live_alerts(self):
        if not getattr(self, "user", None):
            return
        snap = self._notify_snapshot()
        previous = getattr(self, "_alert_snapshot", None)
        self._alert_snapshot = snap
        if previous is None or not snap:
            return
        lang = (self._get_setting("language") or "en").lower()
        nep = lang.startswith("np") or lang.startswith("ne")
        alerts = []
        if snap.get("payments") and previous.get("payments") and snap["payments"][0] > previous["payments"][0]:
            amount = float(snap["payments"][2] or 0) - float(previous["payments"][2] or 0)
            alerts.append(("payment", f"Rs. {amount:,.0f}", "New payment received" if not nep else "नयाँ भुक्तानी प्राप्त भयो"))
        if snap.get("students") and previous.get("students") and snap["students"][0] > previous["students"][0]:
            alerts.append(("student", "", "New student added" if not nep else "नयाँ विद्यार्थी थपियो"))
        if snap.get("admissions") and previous.get("admissions") and snap["admissions"][0] > previous["admissions"][0]:
            alerts.append(("admission", "", "New admission form" if not nep else "नयाँ भर्ना फारम"))
        if snap.get("schedules") and previous.get("schedules") and snap["schedules"][0] > previous["schedules"][0]:
            alerts.append(("scheduling", "", "New class scheduled" if not nep else "नयाँ कक्षा तालिका"))
        if snap.get("invoices") and previous.get("invoices") and snap["invoices"][0] > previous["invoices"][0]:
            alerts.append(("billing", "", "New invoice created" if not nep else "नयाँ बिल बनियो"))

        # New persisted reminders are announced in the selected language.
        reminder_texts = []
        try:
            last_notif = int(previous.get("notifications", (0,))[0] or 0) if previous else 0
            cur_notif = int(snap.get("notifications", (0,))[0] or 0)
            if cur_notif > last_notif and (self._get_setting("ring_alerts", "1") or "1") == "1":
                conn = get_db()
                try:
                    rows = conn.execute(
                        "SELECT message FROM notifications WHERE id>? AND type='reminder' ORDER BY id LIMIT 20",
                        (last_notif,),
                    ).fetchall()
                finally:
                    conn.close()
                for r in rows:
                    raw = str(r[0] or "")
                    if not raw.startswith("[REMINDER|"):
                        continue
                    try:
                        data = json.loads(raw.split(" ", 1)[1])
                        reminder_texts.append(data.get("np") if nep else data.get("en"))
                    except Exception:
                        reminder_texts.append(raw)
        except Exception:
            reminder_texts = []

        if reminder_texts:
            self._ring_alert("शुल्क सम्झौता" if nep else "Fee reminder",
                             f"{len(reminder_texts)} reminder(s)" if not nep else f"{len(reminder_texts)} सम्झौता",
                             "debtors")
            if (self._get_setting("reminder_voice", "1") or "1") == "1":
                self._speak(" ".join(str(x) for x in reminder_texts[:3] if x))
        if not alerts:
            return
        if (self._get_setting("ring_alerts", "1") or "1") != "1":
            return
        titles = {
            "payment": "New payment received" if not nep else "नयाँ भुक्तानी प्राप्त भयो",
            "student": "New student added" if not nep else "नयाँ विद्यार्थी थपियो",
            "admission": "New admission form" if not nep else "नयाँ भर्ना फारम",
            "scheduling": "New class scheduled" if not nep else "नयाँ कक्षा तालिका",
            "billing": "New invoice created" if not nep else "नयाँ बिल बनियो",
        }
        route = alerts[0][0]
        extra = alerts[0][1]
        text = titles[route]
        if len(alerts) > 1:
            text += f" (+{len(alerts) - 1})"
        self._ring_alert(text, extra, route)
        if (self._get_setting("reminder_voice", "1") or "1") == "1":
            # Announce the alert itself in the selected language, not only reminders.
            self._speak(f"{text}. {extra}" if extra else text)

    def _ring_alert(self, title, detail, route=None):
        """Phone-call style ringing notification: audible ring + slide-in banner."""
        try:
            if sys.platform == "win32":
                def _ring_sound():
                    try:
                        import winsound
                        for _ in range(3):
                            winsound.Beep(880, 300)
                            winsound.Beep(660, 300)
                    except Exception:
                        try:
                            winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
                        except Exception:
                            pass
                threading.Thread(target=_ring_sound, daemon=True).start()
        except Exception:
            pass
        try:
            banner = tk.Toplevel(self.root)
            banner.overrideredirect(True)
            banner.attributes("-topmost", True)
            bg = self.THEME.get("card", "#ffffff")
            fg = self.THEME.get("fg", "#111111")
            accent = "#d9252a"
            frame = tk.Frame(banner, bg=bg, highlightbackground=accent, highlightthickness=2)
            frame.pack(fill="both", expand=True)
            tk.Label(frame, text="\U0001F514 " + title, bg=bg, fg=fg,
                     font=("Segoe UI", 11, "bold"), anchor="w").pack(fill="x", padx=14, pady=(10, 2))
            if detail:
                tk.Label(frame, text=detail, bg=bg, fg=accent,
                         font=("Segoe UI", 13, "bold"), anchor="w").pack(fill="x", padx=14)
            def _open():
                banner.destroy()
                if route:
                    self.open(route)
            tk.Button(frame, text="View" if (self._get_setting("language") or "en") != "np" else "हेर्नुहोस्",
                      command=_open, bg=accent, fg="white", relief="flat",
                      font=("Segoe UI", 9, "bold"), cursor="hand2").pack(anchor="w", padx=14, pady=(4, 10))
            self.root.update_idletasks()
            sw = self.root.winfo_screenwidth()
            w, h = 320, 105
            target_x = sw - w - 24
            y = 60
            banner.geometry(f"{w}x{h}+{sw}+{y}")
            steps = 12
            def _slide(i=0):
                if not banner.winfo_exists():
                    return
                x = int(sw - (sw - target_x) * (i / steps))
                banner.geometry(f"{w}x{h}+{x}+{y}")
                if i < steps:
                    banner.after(16, lambda: _slide(i + 1))
            _slide()
            banner.after(12000, lambda: banner.winfo_exists() and banner.destroy())
        except Exception:
            pass

    def _empty_state(self, parent, message):
        f = tk.Frame(parent, bg=self.THEME["bg"])
        f.pack(fill="both", expand=True)
        self.label(f, message, font=("Segoe UI",14), fg=self.THEME["accent"], bg=self.THEME["bg"]).pack(expand=True)

    # --- LOGIN ---
    def show_login(self):
        self.user = None
        self.current_module = None
        self.password_change_required = False
        self._live_signature = None
        self.clear()
        self.root.configure(bg=self.THEME["bg"])
        if user_count() == 0:
            self.show_first_run()
            return
        f = tk.Frame(self.root, bg=self.THEME["bg"])
        f.place(relx=0.5, rely=0.5, anchor="center")
        logo_lbl = _try_load_logo(f, 64, self.THEME["bg"])
        if logo_lbl:
            logo_lbl.pack()
        S = self.tr
        self.label(f, "NAMASTE BUDDHA", font=("Segoe UI",36,"bold"),
                   fg=self.THEME["highlight"]).pack()
        self.label(f, "Motor Driving Center", font=("Segoe UI",20),
                   fg=self.THEME["accent"]).pack()
        self.label(f, S("app_title"), font=("Segoe UI",14)).pack(pady=30)
        lf = tk.LabelFrame(f, text=S("login"), font=("Segoe UI",12),
                           fg=self.THEME["fg"], bg=self.THEME["card"],
                           relief=tk.FLAT, borderwidth=0)
        lf.pack(pady=10, padx=40, ipadx=30, ipady=20)
        self.label(lf, S("username")+":", bg=self.THEME["card"]).grid(row=0,column=0,sticky="w",pady=5)
        eu = self.entry(lf)
        eu.grid(row=0,column=1,pady=5,padx=5)
        eu.focus()
        self.label(lf, S("password")+":", bg=self.THEME["card"]).grid(row=1,column=0,sticky="w",pady=5)
        ep = self.entry(lf, show="*")
        ep.grid(row=1,column=1,pady=5,padx=5)
        pvis = {"*": True, "": False}
        def _pvis():
            cur = ep.cget("show")
            nxt = "" if (cur == "*" or not cur) else "*"
            ep.configure(show=nxt)
            try:
                self._pw_vis_btn.config(text=self.tr("hide", "Hide") if nxt == "*" else self.tr("show", "Show"))
            except Exception:
                pass
        pvis_btn = self.button(lf, self.tr("show", "Show") if pvis["*"] else self.tr("hide", "Hide"), command=_pvis,
                               font=("Segoe UI",8), bg=self.THEME["card"], fg=self.THEME["accent"],
                               relief=tk.FLAT, cursor="hand2")
        pvis_btn.grid(row=1,column=2,pady=5,padx=5,sticky="e")
        ep.bind("<Return>", lambda e: do_login())
        lf.grid_columnconfigure(2, weight=0)
        self.label(lf, "Secure local sign-in", font=("Segoe UI",8), bg=self.THEME["card"],
                   fg=self.THEME["accent"]).grid(row=2,column=0,columnspan=3)

        def do_login():
            u = eu.get().strip()
            p = ep.get()
            if not u or not p:
                messagebox.showwarning(S("warning"), S("error"))
                return
            conn = get_db()
            try:
                row = conn.execute(
                    "SELECT * FROM users WHERE username=? AND active=1", (u,)
                ).fetchone()
                if not row:
                    messagebox.showerror(S("error"), self.tr("invalid_credentials"))
                    return
                locked = row["locked_until"]
                if locked:
                    try:
                        if datetime.datetime.fromisoformat(locked) > datetime.datetime.now():
                            messagebox.showerror("Account locked", "Too many failed attempts. Try again later.")
                            return
                    except ValueError:
                        pass
                if not verify_password(p, row["password"]):
                    failed = int(row["failed_attempts"] or 0) + 1
                    lock_until = None
                    if failed >= 5:
                        lock_until = (datetime.datetime.now() + datetime.timedelta(minutes=15)).isoformat(timespec="seconds")
                        failed = 0
                    conn.execute(
                        "UPDATE users SET failed_attempts=?, locked_until=? WHERE id=?",
                        (failed, lock_until, row["id"]),
                    )
                    conn.commit()
                    messagebox.showerror(S("error"), self.tr("invalid_credentials"))
                    return
                algo = row["password_algo"] or "legacy"
                new_hash = row["password"]
                force_change = bool(row["must_change_password"])
                if needs_rehash(row["password"]):
                    new_hash = hash_password(p)
                    force_change = True
                conn.execute(
                    """UPDATE users SET password=?, password_algo=?, failed_attempts=0,
                       locked_until=NULL, last_login=?, must_change_password=? WHERE id=?""",
                    (new_hash, "bcrypt" if new_hash.startswith("$2") else "pbkdf2",
                     datetime.datetime.now().isoformat(timespec="seconds"),
                     1 if force_change else 0, row["id"]),
                )
                conn.commit()
                try:
                    perms = json.loads(row["permissions"] or "{}")
                except (ValueError, TypeError):
                    perms = {}
                self.user = {"id": row["id"], "username": row["username"],
                             "full_name": row["full_name"], "role": row["role"],
                             "permissions": perms,
                             "blur_dashboard": bool(row["blur_dashboard"] or 0)}
                self.password_change_required = force_change
            finally:
                conn.close()
            self.audit("Logged in", f"User {self.user['username']} logged in")
            if force_change:
                self._change_password(force=True, on_success=self.show_dashboard)
            else:
                self.show_dashboard()

        login_btn = self.button(lf, "LOGIN", do_login, font=("Segoe UI",12,"bold"),
                                bg=self.THEME["highlight"])
        login_btn.grid(row=3,column=0,columnspan=3,pady=15,ipadx=60,ipady=8,sticky="ew")
        lf.grid_columnconfigure(1, weight=1)
        eu.bind("<Return>", lambda e: do_login())
        ep.bind("<Return>", lambda e: do_login())
        lf2 = tk.Frame(f, bg=self.THEME["bg"])
        lf2.pack(pady=10)
        self.label(lf2, S("language")+":", bg=self.THEME["bg"], font=("Segoe UI",9)).pack(side="left",padx=5)
        for lang_code, lang_name in [("en",S("english")),("np",S("nepali"))]:
            bg = self.THEME["accent"] if self.lang.lang == lang_code else self.THEME["card"]
            self.button(lf2, lang_name, lambda l=lang_code: self._switch_lang(l),
                        bg=bg, font=("Segoe UI",9)).pack(side="left",padx=3)

    def show_first_run(self):
        """Secure first-run administrator creation. No hard-coded password."""
        self.clear()
        f = tk.Frame(self.root, bg=self.THEME["bg"])
        f.place(relx=0.5, rely=0.5, anchor="center")
        logo_lbl = _try_load_logo(f, 72, self.THEME["bg"])
        if logo_lbl:
            logo_lbl.pack(pady=(0, 6))
        self.label(f, "NAMASTE BUDDHA", font=("Segoe UI",32, "bold"),
                   fg=self.THEME["highlight"]).pack()
        self.label(f, "Official Management Software", font=("Segoe UI",11),
                   fg=self.THEME["accent"]).pack(pady=(2, 0))
        self.label(f, "First-run administrator account", font=("Segoe UI",14)).pack(pady=10)
        lf = tk.LabelFrame(f, text="Create Administrator", font=("Segoe UI",12),
                           fg=self.THEME["fg"], bg=self.THEME["card"], relief=tk.FLAT, bd=0)
        lf.pack(padx=30, pady=10, ipadx=20, ipady=15)
        entries = {}
        for i, (key, label, show) in enumerate([
            ("username", "Username", None), ("full_name", "Full Name", None),
            ("email", "Email (optional)", None), ("password", "Password", "*"),
            ("confirm", "Confirm Password", "*"),
        ]):
            self.label(lf, label + ":", bg=self.THEME["card"]).grid(row=i, column=0, sticky="w", pady=4)
            e = self.entry(lf, show=show) if show else self.entry(lf)
            e.grid(row=i, column=1, pady=4, padx=5)
            entries[key] = e

        def create():
            username = entries["username"].get().strip()
            full_name = entries["full_name"].get().strip()
            email = entries["email"].get().strip()
            password = entries["password"].get()
            confirm = entries["confirm"].get()
            if not username or not full_name:
                messagebox.showwarning("Required", "Username and full name are required.", parent=f)
                return
            ok, message = validate_password(password)
            if not ok:
                messagebox.showwarning("Password", message, parent=f)
                return
            if password != confirm:
                messagebox.showwarning("Password", "Passwords do not match.", parent=f)
                return
            conn = get_db()
            try:
                conn.execute(
                    """INSERT INTO users(username,password,full_name,role,phone,email,active,
                       must_change_password,password_algo,created_at)
                       VALUES(?,?,?,?,?,?,1,0,?,?)""",
                    (username, hash_password(password), full_name, "Super Administrator",
                     "", email, "bcrypt", datetime.datetime.now().isoformat(timespec="seconds")),
                )
                conn.commit()
            except Exception as exc:
                messagebox.showerror("Could not create the administrator account", str(exc), parent=f)
                return
            finally:
                conn.close()
            record_audit(username, "Created administrator account")
            messagebox.showinfo("Ready", "Administrator created. Please sign in.", parent=f)
            self.show_login()

        self.button(lf, "Create Administrator", create, font=("Segoe UI",11,"bold"),
                    bg="#27ae60").grid(row=5, column=0, columnspan=2, pady=15, ipadx=20, ipady=5)

    def _change_password(self, force=False, on_success=None):
        win = tk.Toplevel(self.root)
        win.title("Change Password")
        win.geometry("430x300")
        win.configure(bg=self.THEME["bg"])
        win.transient(self.root)
        win.grab_set()
        S = self.tr
        self.label(win, "Change Password", font=("Segoe UI",14,"bold"),
                   fg=self.THEME["highlight"]).pack(pady=12)
        frm = tk.Frame(win, bg=self.THEME["bg"]); frm.pack(padx=20, pady=5)
        entries = {}
        for i, (key, label) in enumerate([("current","Current Password"),
                                          ("new","New Password"),
                                          ("confirm","Confirm New Password")]):
            self.label(frm, label+":", bg=self.THEME["bg"]).grid(row=i, column=0, sticky="w", pady=4)
            e = self.entry(frm, show="*"); e.grid(row=i, column=1, pady=4, padx=5)
            entries[key] = e
        def save():
            current = entries["current"].get()
            new = entries["new"].get()
            confirm = entries["confirm"].get()
            conn = get_db()
            try:
                row = conn.execute("SELECT password FROM users WHERE id=?", (self.user["id"],)).fetchone()
                if not row or not verify_password(current, row["password"]):
                    messagebox.showerror("Password", "Current password is incorrect.", parent=win)
                    return
                ok, message = validate_password(new)
                if not ok:
                    messagebox.showwarning("Password", message, parent=win)
                    return
                if new != confirm:
                    messagebox.showwarning("Password", "Passwords do not match.", parent=win)
                    return
                conn.execute(
                    "UPDATE users SET password=?, password_algo=?, must_change_password=0 WHERE id=?",
                    (hash_password(new), "bcrypt", self.user["id"]),
                )
                conn.commit()
            finally:
                conn.close()
            self.audit("Changed password")
            self.password_change_required = False
            messagebox.showinfo("Password", "Password updated.", parent=win)
            win.destroy()
            if on_success:
                on_success()
        self.button(frm, "Update Password", save, bg="#27ae60",
                    font=("Segoe UI",10,"bold")).grid(row=3, column=0, columnspan=2, pady=12, ipadx=15)
        if not force:
            self.button(frm, "Cancel", win.destroy).grid(row=4, column=0, columnspan=2)

    def _change_primary_admin_email(self):
        """Transfer the primary administrator email with ownership verification."""
        if not self.user or self.user.get("role") != "Super Administrator":
            messagebox.showwarning("Primary admin", "Only a Super Administrator can change this identity.", parent=self.root)
            return
        current_email = (self._get_setting("primary_admin_email", "namastebuddha11@gmail.com") or "").strip().lower()
        win = tk.Toplevel(self.root)
        win.title("Change primary admin email")
        win.geometry("520x430"); win.configure(bg=self.THEME["bg"])
        self.label(win, f"Current primary admin email: {current_email}", font=("Segoe UI", 12, "bold"),
                   bg=self.THEME["bg"]).pack(anchor="w", padx=20, pady=(15, 5))
        self.label(win, "Confirm your password and the new verified Google identity. This transfer is audited and API sessions are revoked.",
                   font=("Segoe UI", 9), fg=self.THEME["accent"], bg=self.THEME["bg"], wraplength=470).pack(anchor="w", padx=20)
        frm = tk.Frame(win, bg=self.THEME["bg"]); frm.pack(fill="both", expand=True, padx=20, pady=10)
        password = self.entry(frm, show="*")
        self.label(frm, "Current password:", bg=self.THEME["bg"]).pack(anchor="w", pady=(8, 0)); password.pack(fill="x", pady=3)
        new_email = self.entry(frm)
        self.label(frm, "New primary admin email:", bg=self.THEME["bg"]).pack(anchor="w", pady=(8, 0)); new_email.pack(fill="x", pady=3)
        confirm_email = self.entry(frm)
        self.label(frm, "Confirm new email:", bg=self.THEME["bg"]).pack(anchor="w", pady=(8, 0)); confirm_email.pack(fill="x", pady=3)
        def save():
            entered = new_email.get().strip().lower()
            confirmed = confirm_email.get().strip().lower()
            if entered != confirmed:
                messagebox.showwarning("Primary admin", "New email addresses do not match.", parent=win); return
            if not entered or "@" not in entered or entered == current_email:
                messagebox.showwarning("Primary admin", "Enter a different valid email address.", parent=win); return
            conn = get_db()
            try:
                row = conn.execute("SELECT password FROM users WHERE id=?", (self.user["id"],)).fetchone()
                if not row or not verify_password(password.get(), row["password"]):
                    messagebox.showerror("Primary admin", "Current password is incorrect.", parent=win); return
            finally:
                conn.close()
            if not messagebox.askyesno(
                "Confirm transfer",
                f"Change primary admin email from {current_email} to {entered}?\n\n"
                "This will be written to the audit log and all API sessions will be revoked.",
                parent=win,
            ):
                return
            self._set_setting("primary_admin_email", entered)
            conn = get_db()
            try:
                conn.execute("DELETE FROM api_sessions")
                conn.commit()
            finally:
                conn.close()
            for label in list_connected_account_labels():
                client = GoogleDriveClient(label)
                token = client._load_token() if os.path.exists(client.token_path) else None
                if token and (token.get("email") or "").strip().lower() == current_email:
                    client.disconnect()
            self.audit("Changed primary admin email", f"{current_email} -> {entered}")
            messagebox.showinfo("Primary admin", "Primary admin email updated and audited. Sign in again to create a new API session.", parent=win)
            win.destroy(); self.show_settings()
        self.button(frm, "Confirm transfer", save, bg="#27ae60", font=("Segoe UI", 10, "bold")).pack(pady=15, ipadx=18, ipady=5)

    def _onedrive_settings_panel(self, parent, compact=False, on_complete=None):
        """Reusable public-client OneDrive controls with non-blocking device code."""
        panel = tk.LabelFrame(parent, text="Microsoft OneDrive (public client / device code)",
                              font=("Segoe UI", 11, "bold"), fg=self.THEME["fg"],
                              bg=self.THEME["card"], relief=tk.GROOVE, bd=1)
        panel.pack(fill="x", padx=20, pady=(8, 10))
        help_text = ("Paste the public Application (client) ID from Microsoft Entra. No client secret is used or stored. "
                     "Connect opens a device-code flow; tokens are stored only with Windows DPAPI and authorization fails closed without it.")
        if compact:
            help_text = "Public client ID only; no client secret. Device-code tokens remain DPAPI-encrypted on this Windows user account."
        self.label(panel, help_text, font=("Segoe UI", 9), fg=self.THEME["accent"],
                   bg=self.THEME["card"], wraplength=1000, justify="left").pack(anchor="w", padx=12, pady=(8, 4))
        fields = tk.Frame(panel, bg=self.THEME["card"]); fields.pack(fill="x", padx=12)
        label_var = tk.StringVar(value="primary")
        client_id_var = tk.StringVar(value=onedrive_sync.get_client_id())
        self.label(fields, "Account label:", bg=self.THEME["card"]).grid(row=0, column=0, sticky="w", pady=4)
        self.entry(fields, textvariable=label_var, width=22).grid(row=0, column=1, sticky="w", padx=8, pady=4)
        self.label(fields, "Public client ID:", bg=self.THEME["card"]).grid(row=1, column=0, sticky="w", pady=4)
        self.entry(fields, textvariable=client_id_var, width=52).grid(row=1, column=1, sticky="w", padx=8, pady=4)
        identity_var = tk.StringVar(value="Verified account identity: not verified on this PC")
        status_var = tk.StringVar(value="OneDrive is not connected.")
        self.label(panel, "", textvariable=identity_var, font=("Segoe UI", 10, "bold"),
                   bg=self.THEME["card"], wraplength=1000, justify="left").pack(anchor="w", padx=12, pady=(8, 2))
        self.label(panel, "", textvariable=status_var, font=("Segoe UI", 9),
                   fg=self.THEME["accent"], bg=self.THEME["card"], wraplength=1000, justify="left").pack(anchor="w", padx=12)
        code_label = self.label(panel, "Device code: waiting for authorization", font=("Segoe UI", 10, "bold"),
                                fg=self.THEME["warning"], bg=self.THEME["card"])
        code_label.pack(anchor="w", padx=12, pady=(6, 2))
        uri_label = self.label(panel, "Verification page: not requested", font=("Segoe UI", 9),
                               fg=self.THEME["accent"], bg=self.THEME["card"], wraplength=1000)
        uri_label.pack(anchor="w", padx=12)
        buttons_frame = tk.Frame(panel, bg=self.THEME["card"]); buttons_frame.pack(fill="x", padx=12, pady=10)
        challenge = {"uri": "", "code": ""}
        busy = [False]
        action_buttons = []

        def schedule(callback, *args):
            def invoke():
                if panel.winfo_exists():
                    callback(*args)
            try:
                panel.after(0, invoke)
            except tk.TclError:
                pass

        def set_busy(value):
            busy[0] = value
            for button in action_buttons:
                button.configure(state=tk.DISABLED if value else tk.NORMAL)

        def show_identity(identity):
            email = (identity or {}).get("email") or ""
            if email:
                name = (identity or {}).get("display_name") or ""
                identity_var.set(f"Verified account identity: {email}" + (f" ({name})" if name else ""))
            else:
                identity_var.set("Verified account identity: not verified on this PC")

        def refresh_status():
            account = label_var.get().strip() or "primary"
            try:
                client = onedrive_sync.OneDriveClient(account)
                if not client.configured():
                    status_var.set("A valid public Microsoft Application (client) ID is required.")
                    identity_var.set("Verified account identity: not verified on this PC")
                elif client.connected():
                    identity = client.cached_identity()
                    show_identity(identity)
                    status_var.set("OneDrive token present on this PC." if identity else
                                   "OneDrive token present; use Verify identity to confirm the Graph account.")
                else:
                    status_var.set("OneDrive is not connected.")
                    identity_var.set("Verified account identity: not verified on this PC")
            except Exception as exc:
                status_var.set(_safe_cloud_error(exc))

        def save_client_id():
            try:
                client_id = onedrive_sync.save_client_id(client_id_var.get())
                client_id_var.set(client_id)
                status_var.set("Public client ID saved. No client secret is required.")
                self.audit("Configured OneDrive public client ID")
            except Exception as exc:
                messagebox.showerror("OneDrive", _safe_cloud_error(exc), parent=panel)

        def finish_authorization(account, result):
            show_identity(result.get("identity"))
            status_var.set(f"OneDrive account '{account}' connected and identity verified.")
            code_label.configure(text="Device code authorization complete.")
            uri_label.configure(text="Verification page: authorization complete")
            challenge.update(uri="", code="")
            set_busy(False)
            self.audit("Connected OneDrive account", account)
            if on_complete:
                on_complete()

        def fail_authorization(account, exc):
            status_var.set(f"OneDrive authorization failed for '{account}': {_safe_cloud_error(exc)}")
            set_busy(False)
            messagebox.showerror("OneDrive", _safe_cloud_error(exc), parent=panel)

        def start_authorization(account=None, reauthorize=False):
            account = str(account or label_var.get()).strip()
            if not account:
                messagebox.showwarning("OneDrive", "Enter an account label.", parent=panel)
                return
            try:
                client_id = onedrive_sync.save_client_id(client_id_var.get() or onedrive_sync.get_client_id())
                client_id_var.set(client_id)
                label_var.set(account)
                save_account_meta(account, provider="onedrive", status="Authorization Required", last_error="")
            except Exception as exc:
                messagebox.showerror("OneDrive", _safe_cloud_error(exc), parent=panel)
                return
            code_label.configure(text="Requesting a Microsoft device code...")
            uri_label.configure(text="Verification page: waiting for Microsoft")
            status_var.set("Waiting for device-code authorization.")
            challenge.update(uri="", code="")
            set_busy(True)

            def on_code(uri, code):
                def display_challenge():
                    challenge.update(uri=str(uri or ""), code=str(code or ""))
                    code_label.configure(text=f"Device code: {challenge['code']}")
                    uri_label.configure(text=f"Verification page: {challenge['uri']}")
                    status_var.set("Open the verification page, enter the code, then return here. Authorization continues in the background.")
                schedule(display_challenge)

            def worker():
                try:
                    result = authorize_storage_account(account, on_code_callback=on_code)
                    schedule(finish_authorization, account, result)
                except Exception as exc:
                    schedule(fail_authorization, account, exc)

            threading.Thread(target=worker, name=f"onedrive-authorize-{account}", daemon=True).start()

        def verify_identity():
            account = label_var.get().strip() or "primary"
            set_busy(True)
            status_var.set("Verifying the OneDrive account with Microsoft Graph...")

            def worker():
                try:
                    client = onedrive_sync.OneDriveClient(account)
                    if not client.configured() or not client.connected():
                        raise RuntimeError("Configure a public client ID and connect OneDrive first.")
                    identity = client.verified_identity()
                    schedule(show_identity, identity)
                    schedule(status_var.set, f"OneDrive account '{account}' identity verified.")
                    schedule(set_busy, False)
                    self.audit("Verified OneDrive account identity", account)
                except Exception as exc:
                    schedule(fail_authorization, account, exc)

            threading.Thread(target=worker, name=f"onedrive-verify-{account}", daemon=True).start()

        def disconnect():
            account = label_var.get().strip() or "primary"
            if not messagebox.askyesno("Disconnect OneDrive",
                                       f"Remove the locally stored OneDrive token for '{account}'? Cloud files are not deleted.",
                                       parent=panel):
                return
            try:
                disconnect_storage_account(account)
                challenge.update(uri="", code="")
                code_label.configure(text="Device code: disconnected")
                uri_label.configure(text="Verification page: disconnected")
                identity_var.set("Verified account identity: not verified on this PC")
                status_var.set("OneDrive disconnected on this PC. Cloud files were not deleted.")
                self.audit("Disconnected OneDrive account", account)
                if on_complete:
                    on_complete()
            except Exception as exc:
                messagebox.showerror("OneDrive", _safe_cloud_error(exc), parent=panel)

        def open_verification():
            if challenge["uri"]:
                webbrowser.open(challenge["uri"])

        def copy_code():
            if challenge["code"]:
                panel.clipboard_clear()
                panel.clipboard.append(challenge["code"])

        action_buttons.extend([
            self.button(buttons_frame, "Save client ID", save_client_id, bg="#34495e"),
            self.button(buttons_frame, "Connect / Authorize", lambda: start_authorization(), bg="#0f766e"),
            self.button(buttons_frame, "Verify identity", verify_identity, bg="#2980b9"),
            self.button(buttons_frame, "Reauthorize", lambda: start_authorization(reauthorize=True), bg="#8e44ad"),
            self.button(buttons_frame, "Disconnect", disconnect, bg="#e74c3c"),
            self.button(buttons_frame, "Open verification page", open_verification, bg="#34495e"),
            self.button(buttons_frame, "Copy code", copy_code, bg="#34495e"),
        ])
        for button in action_buttons:
            button.pack(side="left", padx=3, ipadx=7)
        refresh_status()
        return {"start": start_authorization, "refresh": refresh_status,
                "select": lambda account: (label_var.set(account), refresh_status())}

    def _storage_manager(self):
        win = tk.Toplevel(self.root)
        win.title("Storage Manager")
        win.geometry("1160x860"); win.configure(bg=self.THEME["bg"])
        self.label(win, "Cloud storage accounts (Google Drive and Microsoft OneDrive)", font=("Segoe UI", 14, "bold"),
                   bg=self.THEME["bg"]).pack(anchor="w", padx=20, pady=(15, 4))
        self.label(win, "Each account keeps its own provider, verified identity and quota. Provider quotas are not pooled by Google or Microsoft.",
                   font=("Segoe UI", 9), fg=self.THEME["accent"], bg=self.THEME["bg"]).pack(anchor="w", padx=20)
        top = tk.Frame(win, bg=self.THEME["bg"]); top.pack(fill="both", expand=True, padx=20, pady=10)
        columns = ("Account", "Provider", "Email", "Role", "Status", "Priority", "Quota", "Used", "Available", "Auto")
        tree, vsb, hsb = self.tree(top, columns, ())
        tree.pack(side="left", fill="both", expand=True); vsb.pack(side="right", fill="y"); hsb.pack(side="bottom", fill="x")
        summary = self.label(win, "", font=("Segoe UI", 10), bg=self.THEME["bg"])
        summary.pack(anchor="w", padx=20, pady=4)
        jobs_label = self.label(win, "Drive jobs: none", font=("Segoe UI", 9), bg=self.THEME["bg"])
        jobs_label.pack(anchor="w", padx=20, pady=4)

        def refresh():
            tree.delete(*tree.get_children())
            dashboard = get_storage_dashboard()
            for account in dashboard["accounts"]:
                provider = account.get("provider") or "google"
                tree.insert("", "end", values=(
                    account["label"], "OneDrive" if provider == "onedrive" else "Google Drive",
                    account["email"] or "unverified", account["role"], account["status"],
                    account["priority"], f"{account['limit_bytes']:,}", f"{account['used_bytes']:,}",
                    f"{account['remaining_bytes']:,}", "Yes" if account["auto_upload"] else "No",
                ))
            summary.configure(
                text=(f"Combined verified quota: {dashboard['combined_limit_bytes']:,} | "
                      f"Used: {dashboard['combined_used_bytes']:,} | "
                      f"Available: {dashboard['combined_remaining_bytes']:,} | "
                      f"Pending sync events: {dashboard['pending_sync']}")
            )
            counts = dashboard["job_counts"]
            jobs_label.configure(text="Drive jobs: " + (", ".join(f"{k}={v}" for k, v in counts.items()) or "none"))

        def selected():
            sel = tree.selection()
            if not sel:
                return None
            values = tree.item(sel[0], "values")
            return values[0], values[1]

        def add_account():
            result = {}
            dlg = tk.Toplevel(win)
            dlg.title("Add storage account"); dlg.geometry("480x230"); dlg.configure(bg=self.THEME["bg"])
            dlg.transient(win)
            self.label(dlg, "Account label:", bg=self.THEME["bg"]).grid(row=0, column=0, sticky="w", padx=18, pady=16)
            label_var = tk.StringVar(value="primary")
            self.entry(dlg, textvariable=label_var, width=28).grid(row=0, column=1, padx=10, pady=16)
            self.label(dlg, "Provider:", bg=self.THEME["bg"]).grid(row=1, column=0, sticky="w", padx=18, pady=10)
            provider_var = tk.StringVar(value="Google Drive")
            ttk.Combobox(dlg, textvariable=provider_var, values=("Google Drive", "Microsoft OneDrive"),
                         state="readonly", width=25).grid(row=1, column=1, padx=10, pady=10)

            def confirm():
                label = label_var.get().strip()
                if not label:
                    messagebox.showwarning("Storage", "Enter an account label.", parent=dlg); return
                provider = "onedrive" if provider_var.get() == "Microsoft OneDrive" else "google"
                try:
                    add_storage_account(label, provider=provider)
                except Exception as exc:
                    messagebox.showerror("Storage", _safe_cloud_error(exc), parent=dlg); return
                result.update(label=label, provider=provider)
                dlg.destroy()

            self.button(dlg, "Add account", confirm, bg="#27ae60").grid(row=2, column=0, columnspan=2, pady=18, ipadx=18)
            self.button(dlg, "Cancel", dlg.destroy).grid(row=3, column=0, columnspan=2)
            dlg.grab_set(); win.wait_window(dlg)
            if result:
                self.audit("Added storage account label", f"{result['label']} provider={result['provider']}")
                refresh()

        def set_priority():
            item = selected()
            if not item:
                messagebox.showwarning("Storage", "Select an account first.", parent=win); return
            label = item[0]
            value = simpledialog.askinteger("Priority", "Lower number means higher priority:", initialvalue=10, parent=win)
            if value is None:
                return
            save_account_meta(label, priority=value)
            self.audit("Changed storage account priority", f"{label}={value}")
            refresh()

        def toggle_auto():
            item = selected()
            if not item:
                messagebox.showwarning("Storage", "Select an account first.", parent=win); return
            label = item[0]
            accounts = {a["label"]: a for a in list_storage_accounts(include_quota=False)}
            save_account_meta(label, auto_upload=not accounts.get(label, {}).get("auto_upload", True))
            refresh()

        def disconnect_account():
            item = selected()
            if not item:
                messagebox.showwarning("Storage", "Select an account first.", parent=win); return
            label = item[0]
            if not messagebox.askyesno("Disconnect storage", f"Disconnect '{label}' on this PC? Cloud files are not deleted.", parent=win):
                return
            try:
                disconnect_storage_account(label)
                self.audit("Disconnected storage account", label)
                refresh()
                onedrive_controls["refresh"]()
            except Exception as exc:
                messagebox.showerror("Storage", _safe_cloud_error(exc), parent=win)

        def reauthorize():
            item = selected()
            if not item:
                messagebox.showwarning("Storage", "Select an account first.", parent=win); return
            label, provider_name = item
            if provider_name == "OneDrive":
                onedrive_controls["start"](label=label, reauthorize=True)
                return
            try:
                authorize_storage_account(label)
                self.audit("Connected storage account", label)
                messagebox.showinfo("Storage", f"Account '{label}' connected.", parent=win)
            except Exception as exc:
                messagebox.showerror("Storage", _safe_cloud_error(exc), parent=win)
            refresh()

        def process_jobs():
            try:
                results = process_drive_jobs_once(limit=20)
                messagebox.showinfo("Drive jobs", f"Processed {len(results)} job(s).", parent=win)
            except Exception as exc:
                messagebox.showerror("Drive jobs", _safe_cloud_error(exc), parent=win)
            refresh()

        def change_allocation():
            current = save_allocation_settings()
            strategy = simpledialog.askstring(
                "Allocation strategy", "Strategy (least-used-first, priority-based, capacity-aware, primary-first):",
                initialvalue=current.get("strategy", "least-used-first"), parent=win)
            if not strategy:
                return
            thresholds = current.get("thresholds", {})
            warning = simpledialog.askfloat("Warning threshold", "Warning at percent:", initialvalue=thresholds.get("warning", 75), parent=win)
            critical = simpledialog.askfloat("Critical threshold", "Critical at percent:", initialvalue=thresholds.get("critical", 90), parent=win)
            stop = simpledialog.askfloat("Stop threshold", "Stop at percent:", initialvalue=thresholds.get("stop", 95), parent=win)
            if warning is None or critical is None or stop is None:
                return
            save_allocation_settings(strategy=strategy, thresholds={"warning": warning, "critical": critical, "stop": stop})
            self.audit("Changed storage allocation", f"strategy={strategy}")
            refresh()

        bf = tk.Frame(win, bg=self.THEME["bg"]); bf.pack(fill="x", padx=20, pady=6)
        self.button(bf, "Add account", add_account, bg="#27ae60").pack(side="left", padx=3, ipadx=8)
        self.button(bf, "Set priority", set_priority).pack(side="left", padx=3, ipadx=8)
        self.button(bf, "Toggle auto", toggle_auto).pack(side="left", padx=3, ipadx=8)
        self.button(bf, "Disconnect", disconnect_account, bg="#e74c3c").pack(side="left", padx=3, ipadx=8)
        self.button(bf, "Reauthorize", reauthorize, bg="#8e44ad").pack(side="left", padx=3, ipadx=8)
        self.button(bf, "Process jobs", process_jobs, bg="#2980b9").pack(side="left", padx=3, ipadx=8)
        self.button(bf, "Allocation", change_allocation, bg="#e67e22").pack(side="left", padx=3, ipadx=8)
        self.button(bf, "Refresh", refresh).pack(side="right", padx=3, ipadx=8)
        self.button(bf, "Close", win.destroy, bg="#34495e").pack(side="right", padx=3, ipadx=8)
        onedrive_controls = self._onedrive_settings_panel(win, on_complete=refresh)
        tree.bind("<<TreeviewSelect>>", lambda _event: onedrive_controls["select"](selected()[0])
                  if selected() and selected()[1] == "OneDrive" else None)
        refresh()

    def _manage_users(self):
        S = self.tr
        PERM_KEYS = ["dashboard", "students", "admissions", "statement", "debtors", "payments", "billing",
                     "enrollments", "courses", "services", "expenses", "incomes", "attendance", "staff",
                     "schedule", "tests", "certificates", "instructors", "vehicles", "employees", "inventory",
                     "assets", "inquiries", "reports", "notifications"]
        win = tk.Toplevel(self.root)
        win.title("User Management")
        win.geometry("780x500"); win.configure(bg=self.THEME["bg"])
        self.label(win, "User accounts", font=("Segoe UI", 14, "bold"),
                   bg=self.THEME["bg"]).pack(anchor="w", padx=20, pady=(15, 4))
        self.label(win, "Disable accounts instead of deleting them so the audit trail stays intact.",
                   font=("Segoe UI", 9), fg=self.THEME["accent"], bg=self.THEME["bg"]).pack(anchor="w", padx=20)
        ef = tk.Frame(win, bg=self.THEME["bg"]); ef.pack(fill="both", expand=True, padx=20, pady=10)
        tree, vsb, hsb = self.tree(ef, ("ID", "Username", "Full name", "Role", "Active", "Last login"), ())
        tree.pack(side="left", fill="both", expand=True); vsb.pack(side="right", fill="y"); hsb.pack(side="bottom", fill="x")

        def load():
            tree.delete(*tree.get_children())
            conn = get_db()
            try:
                rows = conn.execute("SELECT id,username,full_name,role,active,last_login FROM users ORDER BY id").fetchall()
            finally:
                conn.close()
            for row in rows:
                tree.insert("", "end", values=(row["id"], row["username"], row["full_name"],
                                               row["role"], "Yes" if row["active"] else "No",
                                               row["last_login"] or ""))
        def selected():
            sel = tree.selection()
            if not sel:
                messagebox.showwarning("Users", "Select a user first.", parent=win); return None
            return int(tree.item(sel[0], "values")[0])
        def add_user():
            dlg = tk.Toplevel(win); dlg.title("Add user"); dlg.geometry("480x400"); dlg.configure(bg=self.THEME["bg"])
            entries = {}
            fields = [("username", "Username", None), ("full_name", "Full name", None),
                      ("password", "Password", "*"), ("confirm", "Confirm password", "*")]
            for i, (key, label, show) in enumerate(fields):
                self.label(dlg, label + ":", bg=self.THEME["bg"]).grid(row=i, column=0, sticky="w", padx=15, pady=6)
                e = self.entry(dlg, show=show) if show else self.entry(dlg)
                e.grid(row=i, column=1, sticky="ew", padx=10, pady=6)
                entries[key] = e
            show_var = tk.BooleanVar(value=False)
            def _toggle_created_password():
                mask = "" if show_var.get() else "*"
                entries["password"].configure(show=mask)
                entries["confirm"].configure(show=mask)
            tk.Checkbutton(dlg, text="Show password", variable=show_var,
                           command=_toggle_created_password, bg=self.THEME["bg"],
                           fg=self.THEME["fg"], selectcolor=self.THEME["card"],
                           activebackground=self.THEME["bg"], activeforeground=self.THEME["fg"]
                           ).grid(row=4, column=1, sticky="w", padx=10, pady=(0, 6))
            role_var = tk.StringVar(value="Receptionist")
            self.label(dlg, "Role:", bg=self.THEME["bg"]).grid(row=5, column=0, sticky="w", padx=15, pady=6)
            ttk.Combobox(dlg, textvariable=role_var, state="readonly",
                         values=["Super Administrator", "Administrator", "Accountant", "Instructor", "Receptionist"]).grid(row=5, column=1, sticky="ew", padx=10, pady=6)
            dlg.grid_columnconfigure(1, weight=1)
            def save_user():
                username = entries["username"].get().strip()
                full_name = entries["full_name"].get().strip()
                password = entries["password"].get()
                if not username or not full_name:
                    messagebox.showwarning("Users", "Username and full name are required.", parent=dlg); return
                ok, message = validate_password(password)
                if not ok:
                    messagebox.showwarning("Password", message, parent=dlg); return
                if password != entries["confirm"].get():
                    messagebox.showwarning("Password", "Passwords do not match.", parent=dlg); return
                try:
                    conn = get_db()
                    try:
                        conn.execute("INSERT INTO users(username,password,full_name,role,active,must_change_password,password_algo,permissions,blur_dashboard) VALUES(?,?,?,?,1,1,'bcrypt',?,0)",
                                     (username, hash_password(password), full_name, role_var.get(),
                                      json.dumps({k: True for k in PERM_KEYS})))
                        conn.commit()
                    finally:
                        conn.close()
                    self.audit("Created user account", username)
                    dlg.destroy(); load()
                except sqlite3.IntegrityError:
                    messagebox.showerror("Users", "That username already exists.", parent=dlg)
                except Exception as ex:
                    messagebox.showerror("Users", str(ex), parent=dlg)
            self.button(dlg, "Create user", save_user, bg="#27ae60").grid(row=6, column=0, columnspan=2, pady=15, ipadx=20, ipady=4)
        def reset_password():
            uid = selected()
            if uid is None: return
            dlg = tk.Toplevel(win); dlg.title("Reset password"); dlg.geometry("420x230"); dlg.configure(bg=self.THEME["bg"])
            self.label(dlg, "New password:", bg=self.THEME["bg"]).grid(row=0, column=0, padx=15, pady=10, sticky="w")
            p1 = self.entry(dlg, show="*"); p1.grid(row=0, column=1, padx=10, pady=10)
            self.label(dlg, "Confirm password:", bg=self.THEME["bg"]).grid(row=1, column=0, padx=15, pady=10, sticky="w")
            p2 = self.entry(dlg, show="*"); p2.grid(row=1, column=1, padx=10, pady=10)
            def save_reset():
                ok, message = validate_password(p1.get())
                if not ok:
                    messagebox.showwarning("Password", message, parent=dlg); return
                if p1.get() != p2.get():
                    messagebox.showwarning("Password", "Passwords do not match.", parent=dlg); return
                conn = get_db()
                try:
                    conn.execute("UPDATE users SET password=?,password_algo='bcrypt',must_change_password=1,failed_attempts=0,locked_until=NULL WHERE id=?",
                                 (hash_password(p1.get()), uid))
                    conn.commit()
                finally:
                    conn.close()
                self.audit("Reset user password", str(uid))
                dlg.destroy(); messagebox.showinfo("Users", "Password reset. The user must change it at next sign-in.", parent=win)
            self.button(dlg, "Reset password", save_reset, bg="#e67e22").grid(row=2, column=0, columnspan=2, pady=12, ipadx=15)
        def toggle_active():
            uid = selected()
            if uid is None: return
            if self.user and uid == self.user.get("id"):
                messagebox.showwarning("Users", "You cannot disable your own account.", parent=win); return
            conn = get_db()
            try:
                row = conn.execute("SELECT active,role FROM users WHERE id=?", (uid,)).fetchone()
                if not row: return
                if row["active"] and row["role"] == "Super Administrator":
                    admins = conn.execute("SELECT COUNT(*) FROM users WHERE active=1 AND role='Super Administrator'").fetchone()[0]
                    if admins <= 1:
                        messagebox.showwarning("Users", "At least one active Super Administrator is required.", parent=win); return
                conn.execute("UPDATE users SET active=? WHERE id=?", (0 if row["active"] else 1, uid))
                conn.commit()
            finally:
                conn.close()
            load()
        def edit_permissions():
            uid = selected()
            if uid is None: return
            conn = get_db()
            try:
                row = conn.execute("SELECT username,role,permissions,blur_dashboard FROM users WHERE id=?", (uid,)).fetchone()
            finally:
                conn.close()
            if not row: return
            try:
                current = json.loads(row["permissions"] or "{}")
            except Exception:
                current = {}
            dlg = tk.Toplevel(win); dlg.title(f"Permissions - {row['username']}")
            dlg.geometry("660x580"); dlg.configure(bg=self.THEME["bg"])
            self.label(dlg, f"Allow sections for {row['username']} ({row['role']})",
                       font=("Segoe UI", 12, "bold"), bg=self.THEME["bg"]).pack(anchor="w", padx=15, pady=(12, 2))
            self.label(dlg, "Administrators always have full access. Unticked sections are hidden and blocked.",
                       font=("Segoe UI", 9), fg=self.THEME["accent"], bg=self.THEME["bg"],
                       wraplength=620).pack(anchor="w", padx=15)
            body = tk.Frame(dlg, bg=self.THEME["bg"]); body.pack(fill="both", expand=True, padx=15, pady=8)
            vars_ = {}
            for i, key in enumerate(PERM_KEYS):
                v = tk.BooleanVar(value=bool(current.get(key, True)))
                vars_[key] = v
                tk.Checkbutton(body, text=key.replace("_", " ").title(), variable=v, bg=self.THEME["bg"],
                               fg=self.THEME["fg"], selectcolor=self.THEME["card"],
                               activebackground=self.THEME["bg"], anchor="w").grid(
                    row=i // 3, column=i % 3, sticky="w", padx=6, pady=3)
            blur_var = tk.BooleanVar(value=bool(row["blur_dashboard"]))
            tk.Checkbutton(dlg, text="Blur dashboard totals for this staff account", variable=blur_var,
                           bg=self.THEME["bg"], fg=self.THEME["fg"], selectcolor=self.THEME["card"],
                           activebackground=self.THEME["bg"]).pack(anchor="w", padx=15, pady=6)
            def save_perms():
                conn = get_db()
                try:
                    conn.execute("UPDATE users SET permissions=?, blur_dashboard=? WHERE id=?",
                                 (json.dumps({k: bool(v.get()) for k, v in vars_.items()}),
                                  1 if blur_var.get() else 0, uid))
                    conn.commit()
                finally:
                    conn.close()
                self.audit("Updated user permissions", row["username"])
                dlg.destroy()
            self.button(dlg, "Save permissions", save_perms, bg="#27ae60").pack(pady=10, ipadx=20, ipady=4)
        bf = tk.Frame(win, bg=self.THEME["bg"]); bf.pack(fill="x", padx=20, pady=10)
        self.button(bf, "Add user", add_user, bg="#27ae60").pack(side="left", padx=4, ipadx=10)
        self.button(bf, "Permissions / blur", edit_permissions, bg="#2980b9").pack(side="left", padx=4, ipadx=10)
        self.button(bf, "Reset password", reset_password, bg="#e67e22").pack(side="left", padx=4, ipadx=10)
        self.button(bf, "Enable / disable", toggle_active).pack(side="left", padx=4, ipadx=10)
        self.button(bf, S("close"), win.destroy, bg="#e74c3c").pack(side="right", padx=4, ipadx=10)
        load()

    # --- DASHBOARD ---
    def show_dashboard(self):
        if not self.user:
            self.show_login()
            return
        if self.password_change_required:
            self._change_password(force=True, on_success=self.show_dashboard)
            return
        if not self.is_admin() and not self.can("dashboard"):
            for module in ("student", "admission", "payment", "billing", "debtors", "attendance", "reports"):
                if self.can(self.SIDEBAR_PERMS.get(module, module)):
                    self.open(module)
                    return
            self.show_settings()
            return
        self.clear()
        self.root.configure(bg=self.THEME["bg"])
        self.sidebar("dashboard")
        m = self.main_area()
        S = self.tr
        self.header(m, S("dashboard") + " \u2014 " + self.user['full_name'])
        self.root.after(1200, self._remind_dues)
        today_d = datetime.date.today()
        today_s = today_d.isoformat()
        conn = get_db(); c = conn.cursor()
        financials = _dashboard_financials(conn, today_d)
        today_rev = financials["today_rev"]
        today_exp = financials["today_exp"]
        month_rev = financials["month_rev"]
        month_exp = financials["month_exp"]
        prev_month_rev = financials["prev_month_rev"]
        year_rev = financials["year_rev"]
        prev_year_rev = financials["prev_year_rev"]
        lifetime_rev = financials["lifetime_rev"]
        lifetime_exp = financials["lifetime_exp"]
        month_data = financials["month_data"]
        year_data = financials["year_data"]
        c.execute("SELECT COUNT(*) FROM students WHERE status='Active'"); active_students = c.fetchone()[0]
        c.execute("SELECT COUNT(*) FROM daily_attendance WHERE date=? AND status='Present'", (today_s,)); today_att = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(balance),0) FROM student_courses WHERE status='Active'"); pending_fees = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(total_fee),0) FROM student_courses WHERE status='Active'"); active_fee_total = c.fetchone()[0]
        c.execute("SELECT COUNT(*) FROM scheduling WHERE date>=? AND status='Scheduled'", (today_s,)); upcoming = c.fetchone()[0]
        c.execute("SELECT COUNT(*) FROM vehicles"); vehicles_total = c.fetchone()[0]
        c.execute("SELECT COUNT(*) FROM vehicles WHERE LOWER(COALESCE(status,'available')) IN ('available','active','ready','free')"); vehicles_avail = c.fetchone()[0]
        c.execute("SELECT COUNT(*) FROM billing WHERE date=?", (today_s,)); invoices_today = c.fetchone()[0]
        c.execute("SELECT COUNT(*) FROM billing"); invoices_total = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(due),0) FROM billing WHERE due>0"); invoices_due = c.fetchone()[0]
        c.execute("SELECT COUNT(*) FROM courses WHERE COALESCE(active,1)=1 AND COALESCE(deleted,0)=0"); courses_total = c.fetchone()[0]
        conn.close()
        cf = tk.Frame(m, bg=self.THEME["bg"])
        cf.pack(fill="x", padx=20, pady=8)
        cards = [
            (S("revenue")+" (Today)", f"Rs. {today_rev:,.2f}", "#27ae60"),
            (S("profit")+" (Today)", f"Rs. {today_rev-today_exp:,.2f}", "#f39c12"),
            (S("expenses")+" (Today)", f"Rs. {today_exp:,.2f}", "#e74c3c"),
            (S("monthly_revenue"), f"Rs. {month_rev:,.2f}", "#2ecc71"),
            (S("prev_month_revenue"), f"Rs. {prev_month_rev:,.2f}", "#3498db"),
            (S("profit")+" ("+S("this_month")+")", f"Rs. {month_rev-month_exp:,.2f}", "#f1c40f"),
            (S("this_year"), f"Rs. {year_rev:,.2f}", "#9b59b6"),
            (S("prev_year"), f"Rs. {prev_year_rev:,.2f}", "#e67e22"),
            (S("lifetime_revenue"), f"Rs. {lifetime_rev:,.2f}", "#1abc9c"),
            (S("lifetime_profit"), f"Rs. {lifetime_rev-lifetime_exp:,.2f}", "#e94560"),
            (S("active_students"), str(active_students), "#3498db"),
            (S("today_attendance"), str(today_att), "#2ecc71"),
            ("Outstanding fees", f"Rs. {pending_fees:,.2f}", "#e67e22"),
            ("Upcoming classes", str(upcoming), "#8e44ad"),
            ("Vehicles (available/total)", f"{vehicles_avail}/{vehicles_total}", "#3498db"),
            ("Invoices today", str(invoices_today), "#27ae60"),
            ("Invoices total", str(invoices_total), "#16a085"),
            ("Invoice dues", f"Rs. {invoices_due:,.2f}", "#c0392b"),
            ("Active courses", str(courses_total), "#8e44ad"),
        ]
        masked = (not self.is_admin()) and bool(self.user.get("blur_dashboard"))
        for i, (l, v, cl) in enumerate(cards):
            if masked:
                v = "\u2022\u2022\u2022\u2022\u2022\u2022"
            self.card(cf, cl, l, v).grid(row=i//5, column=i%5, padx=4, pady=4, sticky="nsew")
            cf.grid_columnconfigure(i%5, weight=1)
        if masked:
            tk.Label(m, text="Dashboard figures are hidden by the administrator. Diagram shapes only are shown.",
                     bg=self.THEME["bg"], fg=self.THEME["fg"],
                     font=("Segoe UI", 9, "italic")).pack(anchor="w", padx=20)
        charts = tk.Frame(m, bg=self.THEME["bg"])
        charts.pack(fill="both", expand=True, padx=20, pady=(6, 8))
        nf = tk.LabelFrame(charts, text=S("13_month_comparison"), font=("Segoe UI", 10, "bold"),
                           fg=self.THEME["fg"], bg=self.THEME["card"], relief=tk.FLAT, bd=1)
        nf.pack(side="left", fill="both", expand=True, padx=(0, 8))
        self._draw_bar_chart(nf, month_data, "#e94560", height=220, show_values=not masked)
        yf = tk.LabelFrame(charts, text=S("5_year_comparison"), font=("Segoe UI", 10, "bold"),
                           fg=self.THEME["fg"], bg=self.THEME["card"], relief=tk.FLAT, bd=1)
        yf.pack(side="left", fill="both", expand=True, padx=(8, 0))
        self._draw_bar_chart(yf, year_data, "#3498db", height=220, show_values=not masked)
        total_billable = max(0.0, float(active_fee_total or 0)) + float(invoices_due or 0)
        outstanding = max(0.0, float(pending_fees or 0)) + float(invoices_due or 0)
        collected = max(0.0, total_billable - outstanding)
        fc = tk.LabelFrame(m, text="Fee collection", font=("Segoe UI", 10, "bold"),
                           fg=self.THEME["fg"], bg=self.THEME["card"], relief=tk.FLAT, bd=1)
        fc.pack(fill="x", padx=20, pady=(0, 12))
        body = tk.Frame(fc, bg=self.THEME["card"])
        body.pack(fill="x")
        self._draw_donut_chart(body, collected, outstanding, masked=masked)
        stats = tk.Frame(body, bg=self.THEME["card"])
        stats.pack(side="left", fill="both", expand=True, padx=18, pady=14)
        rows = [
            ("Collected", collected, "#27ae60"),
            ("Pending / due", outstanding, "#d9252a"),
            ("Total billable", total_billable, self.THEME["fg"]),
            ("Invoice dues", float(invoices_due or 0), "#e67e22"),
        ]
        for i, (label, amount, color) in enumerate(rows):
            tk.Label(stats, text=label, bg=self.THEME["card"], fg=self.THEME["fg"],
                     font=("Segoe UI", 10), anchor="w").grid(row=i, column=0, sticky="w", pady=2)
            shown = "Rs. \u2022\u2022\u2022\u2022\u2022" if masked else f"Rs. {amount:,.0f}"
            tk.Label(stats, text=shown, bg=self.THEME["card"], fg=color,
                     font=("Segoe UI", 14, "bold"), anchor="w").grid(row=i, column=1, sticky="w", padx=20, pady=2)

        # --- Reference parity: students by course, enrollment, attendance, activities ---
        conn = get_db(); c = conn.cursor()
        c.execute("""SELECT COALESCE(NULLIF(TRIM(package_name),''),'Unassigned') AS k, COUNT(*)
                     FROM students WHERE COALESCE(status,'Active')<>'Archived'
                     GROUP BY k ORDER BY COUNT(*) DESC LIMIT 8""")
        course_counts = [(str(r[0]), int(r[1])) for r in c.fetchall()]
        enroll_data = _dashboard_enrollments(conn, today_d)
        c.execute("SELECT COUNT(*) FROM daily_attendance WHERE date=?", (today_s,)); att_marked = c.fetchone()[0]
        c.execute("SELECT COUNT(*) FROM students WHERE COALESCE(status,'Active')<>'Archived'"); students_all = c.fetchone()[0]
        c.execute("""SELECT s.name, p.amount, p.date, p.method FROM payments p
                     LEFT JOIN students s ON s.id=p.student_id
                     WHERE p.status='Posted' ORDER BY p.id DESC LIMIT 3""")
        act_pay = c.fetchall()
        c.execute("SELECT name, admission_no, admission_date FROM students ORDER BY id DESC LIMIT 2")
        act_stu = c.fetchall()
        c.execute("SELECT form_no, created_at FROM admission_forms ORDER BY id DESC LIMIT 2")
        act_adm = c.fetchall()
        conn.close()

        prow = tk.Frame(m, bg=self.THEME["bg"])
        prow.pack(fill="both", expand=True, padx=20, pady=(0, 10))
        ccf = tk.LabelFrame(prow, text="Students by course", font=("Segoe UI", 10, "bold"),
                            fg=self.THEME["fg"], bg=self.THEME["card"], relief=tk.FLAT, bd=1)
        ccf.pack(side="left", fill="both", expand=True, padx=(0, 8))
        self._draw_bar_chart(ccf, course_counts, "#38bdf8", height=190, show_values=not masked)
        enf = tk.LabelFrame(prow, text="Enrollment \u00b7 last 30 days", font=("Segoe UI", 10, "bold"),
                            fg=self.THEME["fg"], bg=self.THEME["card"], relief=tk.FLAT, bd=1)
        enf.pack(side="left", fill="both", expand=True, padx=(8, 0))
        self._draw_bar_chart(enf, enroll_data, "#f59e0b", height=190, show_values=not masked)

        pct = round(today_att * 100.0 / att_marked, 1) if att_marked else 0.0
        af = tk.LabelFrame(m, text="Attendance & completion", font=("Segoe UI", 10, "bold"),
                           fg=self.THEME["fg"], bg=self.THEME["card"], relief=tk.FLAT, bd=1)
        af.pack(fill="x", padx=20, pady=(0, 10))
        att_line = tk.Frame(af, bg=self.THEME["card"]); att_line.pack(fill="x", padx=12, pady=8)
        for label, value, color in (
            ("Present today", str(today_att), "#27ae60"),
            ("Marked today", str(att_marked), "#3498db"),
            ("Attendance %", f"{pct}%", "#f39c12"),
            ("Enrolled students", str(students_all), "#8e44ad"),
        ):
            tk.Label(att_line, text=label, bg=self.THEME["card"], fg=self.THEME["fg"],
                     font=("Segoe UI", 9)).pack(side="left", padx=(0, 4))
            tk.Label(att_line, text="•••" if masked else value, bg=self.THEME["card"], fg=color,
                     font=("Segoe UI", 14, "bold")).pack(side="left", padx=(0, 22))

        lf = tk.LabelFrame(m, text="Latest activities", font=("Segoe UI", 10, "bold"),
                           fg=self.THEME["fg"], bg=self.THEME["card"], relief=tk.FLAT, bd=1)
        lf.pack(fill="x", padx=20, pady=(0, 12))
        acts = []
        for row in act_pay:
            acts.append((f"Payment \u2014 {row[0] or 'Student'} \u00b7 Rs. ••• \u00b7 {row[3] or 'Cash'} \u00b7 {row[2]}" if masked
                         else f"Payment \u2014 {row[0] or 'Student'} \u00b7 Rs. {row[1]:,.0f} \u00b7 {row[3] or 'Cash'} \u00b7 {row[2]}", "#27ae60"))
        for row in act_stu:
            acts.append((f"New student \u2014 {row[0]} \u00b7 {row[1] or ''} \u00b7 {row[2] or ''}", "#3498db"))
        for row in act_adm:
            acts.append((f"Admission form \u2014 {row[0]} \u00b7 {row[1] or ''}", "#f39c12"))
        if not acts:
            acts.append(("No activity yet", self.THEME["fg"]))
        ab = tk.Frame(lf, bg=self.THEME["card"]); ab.pack(fill="x", padx=12, pady=6)
        for i, (text, color) in enumerate(acts):
            tk.Label(ab, text="\u2022", bg=self.THEME["card"], fg=color,
                     font=("Segoe UI", 11, "bold")).grid(row=i, column=0, sticky="nw", padx=(0, 6))
            tk.Label(ab, text=text, bg=self.THEME["card"], fg=self.THEME["fg"],
                     font=("Segoe UI", 10), anchor="w").grid(row=i, column=1, sticky="w")

    # --- COURSE MANAGEMENT ---
    def show_courses(self):
        self.clear(); self.root.configure(bg=self.THEME["bg"]); self.sidebar("course"); m = self.main_area()
        S = self.tr
        h = self.header(m, "Driving packages")
        self.button(h, "+ Driving package", self._course_form,
                    bg="#27ae60", font=("Segoe UI",10,"bold")).pack(side="right",padx=10,pady=8,ipadx=10)
        conn = get_db(); c = conn.cursor()
        c.execute("SELECT c.id, c.name, c.type, c.duration_days, c.fee, c.description, c.active, "
                  "COALESCE(c.issued_by,''), "
                  "(SELECT COUNT(*) FROM student_courses sc WHERE sc.course_id=c.id), "
                  "(SELECT COALESCE(SUM(COALESCE(total_fee,0)-COALESCE(balance,0)),0) "
                  "   FROM student_courses sc WHERE sc.course_id=c.id), "
                  "(SELECT COALESCE(SUM(COALESCE(balance,0)),0) "
                  "   FROM student_courses sc WHERE sc.course_id=c.id) "
                  "FROM courses c WHERE COALESCE(c.deleted,0)=0 "
                  "ORDER BY c.active DESC, c.id DESC")
        rows = c.fetchall(); conn.close()
        ef = tk.Frame(m, bg=self.THEME["bg"]); ef.pack(fill="both",expand=True,padx=20,pady=10)
        display_rows = [(r[0],r[1],r[2],str(r[3]),f"Rs. {r[4]:,.0f}",r[5] or "",
                         "Active" if r[6] else "Inactive", r[7] or "—",
                         str(r[8]), f"Rs. {r[9]:,.0f}", f"Rs. {r[10]:,.0f}") for r in rows]
        tree, vsb, hsb = self.tree(ef, ("ID",S("course_name"),S("type"),S("course_duration"),
                                        S("course_fee"),S("description"),S("status"),"Issued by",
                                        "Students","Paid","Due"), display_rows)
        tree.pack(side="left",fill="both",expand=True); vsb.pack(side="right",fill="y"); hsb.pack(side="bottom",fill="x")
        bf = tk.Frame(m, bg=self.THEME["bg"]); bf.pack(fill="x",padx=20,pady=5)
        issued_by = (self.user.get("full_name") if self.user else "") or \
                    (self.user.get("username") if self.user else "") or "system"
        def edit():
            sel = tree.selection()
            if sel: self._course_form(int(tree.item(sel[0],"values")[0]))
        def toggle_active():
            sel = tree.selection()
            if not sel: return
            vals = tree.item(sel[0],"values")
            next_active = 0 if vals[6] == "Active" else 1
            try:
                conn = get_db(); c = conn.cursor()
                try:
                    set_driving_package_active(c, int(vals[0]), next_active, issued_by)
                    conn.commit()
                finally:
                    conn.close()
                self.audit("Enabled driving package" if next_active else "Disabled driving package", vals[1])
                self.show_courses()
            except Exception as ex:
                messagebox.showerror(S("error"), str(ex), parent=self.root)
        def delete():
            sel = tree.selection()
            if not sel: return
            vals = tree.item(sel[0],"values")
            if messagebox.askyesno(S("confirm"), S("confirm_delete", item=S("course"))):
                try:
                    conn = get_db(); c = conn.cursor()
                    try:
                        cur = c.execute(
                            "UPDATE courses SET deleted=1, active=0, issued_by=? "
                            "WHERE id=? AND COALESCE(deleted,0)=0",
                            (issued_by, int(vals[0])),
                        )
                        if cur.rowcount != 1:
                            raise ValueError("This package is already deleted.")
                        conn.commit()
                    finally:
                        conn.close()
                    self.audit("Deleted course (hidden permanently)", vals[1])
                    self.show_courses()
                except Exception as ex: messagebox.showerror(S("error"), str(ex))
        self.button(bf, S("edit_record", item=S("course")), edit).pack(side="left",padx=5,ipadx=10)
        self.button(bf, "Enable / Disable", toggle_active).pack(side="left",padx=5,ipadx=10)
        self.button(bf, S("delete_record", item=S("course")), delete, bg="#e74c3c").pack(side="left",padx=5,ipadx=10)
        self.button(bf, S("refresh"), self.show_courses).pack(side="right",padx=5,ipadx=10)

    def _course_form(self, course_id=None):
        S = self.tr
        win = tk.Toplevel(self.root)
        win.title("Edit driving package" if course_id else "Add driving package")
        win.geometry("500x480"); win.configure(bg=self.THEME["bg"])
        data = {}
        if course_id:
            try:
                conn = get_db(); c = conn.cursor()
                try:
                    c.execute(
                        "SELECT * FROM courses WHERE id=? AND COALESCE(deleted,0)=0",
                        (course_id,),
                    )
                    cols = [d[0] for d in c.description]
                    r = c.fetchone()
                finally:
                    conn.close()
                if r:
                    data = dict(zip(cols, r))
            except Exception as ex:
                messagebox.showerror(S("error"), str(ex), parent=win)
                win.destroy()
                return
            if not data:
                messagebox.showerror(
                    S("error"), "This package was deleted and cannot be edited or restored.", parent=win,
                )
                win.destroy()
                return
        fmain = tk.Frame(win, bg=self.THEME["bg"]); fmain.pack(fill="both",expand=True,padx=20,pady=10)
        entries = {}
        row = 0
        self.label(fmain, S("course_name")+" *", bg=self.THEME["bg"]).grid(row=row,column=0,sticky="w",pady=5)
        e = self.entry(fmain); e.grid(row=row,column=1,sticky="ew",pady=5,padx=5)
        if "name" in data: e.insert(0, data["name"])
        self.attach_entry_suggestions(e, suggest_packages)
        entries["name"] = e; row += 1
        self.label(fmain, S("type")+" *", bg=self.THEME["bg"]).grid(row=row,column=0,sticky="w",pady=5)
        tv = tk.StringVar()
        cb = ttk.Combobox(fmain, textvariable=tv, values=COURSE_TYPES, font=("Segoe UI",10), state="normal")
        cb.grid(row=row,column=1,sticky="ew",pady=5,padx=5)
        if "type" in data: tv.set(data["type"])
        else: tv.set(COURSE_TYPES[0])
        entries["type"] = tv; row += 1
        self.label(fmain, S("course_duration")+" *", bg=self.THEME["bg"]).grid(row=row,column=0,sticky="w",pady=5)
        # Existing catalogue identities keep an editable custom duration;
        # new packages still have to match the exact catalogue combination.
        e = self.entry(fmain); e.grid(row=row,column=1,sticky="ew",pady=5,padx=5)
        if "duration_days" in data: e.insert(0, str(data["duration_days"]))
        else: e.insert(0, "30")
        entries["duration_days"] = e; row += 1
        self.label(fmain, S("course_fee")+" *", bg=self.THEME["bg"]).grid(row=row,column=0,sticky="w",pady=5)
        e = self.entry(fmain); e.grid(row=row,column=1,sticky="ew",pady=5,padx=5)
        if "fee" in data: e.insert(0, str(data["fee"]))
        entries["fee"] = e; row += 1
        self.label(fmain, S("description"), bg=self.THEME["bg"]).grid(row=row,column=0,sticky="nw",pady=5)
        te = self.text_area(fmain, height=4)
        te.grid(row=row,column=1,sticky="ew",pady=5,padx=5)
        if "description" in data: te.insert("1.0", data["description"] or "")
        entries["description"] = te; row += 1
        active_var = tk.IntVar(value=int(data.get("active", 1)) if course_id else 1)
        tk.Checkbutton(fmain, text="Active package (available in admission and all suggestions)",
                       variable=active_var, bg=self.THEME["bg"], fg=self.THEME["fg"],
                       selectcolor=self.THEME["card"], font=("Segoe UI",9),
                       activebackground=self.THEME["bg"]).grid(row=row,column=0,columnspan=2,sticky="w",pady=5)
        row += 1
        existing_by = str((data.get("issued_by") or "") if course_id else "").strip() or "—"
        self.label(fmain, "Issued by", bg=self.THEME["bg"]).grid(row=row,column=0,sticky="w",pady=5)
        self.label(fmain, existing_by, bg=self.THEME["bg"], fg=self.THEME["muted"] if "muted" in self.THEME else self.THEME["fg"]).grid(row=row,column=1,sticky="w",pady=5,padx=5)
        entries["issued_by"] = existing_by; row += 1
        fmain.grid_columnconfigure(1, weight=1)
        def save():
            name = entries["name"].get().strip()
            if not name:
                messagebox.showwarning(S("warning"), S("course_name_required"), parent=win); return
            try:
                typ = entries["type"].get()
                dur = int(entries["duration_days"].get())
                if dur < 1 or dur > 3650:
                    raise ValueError("duration out of range")
                fee = D(entries["fee"].get() or 0)
                desc = entries["description"].get("1.0","end").strip()
            except Exception:
                messagebox.showwarning(S("warning"), "Duration must be a whole number between 1 and 3650 days, and fee must be a valid number.", parent=win)
                return
            try:
                issued_by = (self.user.get("full_name") if self.user else "") or \
                            (self.user.get("username") if self.user else "") or "system"
                conn = get_db(); c = conn.cursor()
                try:
                    name = save_driving_package(
                        c, course_id=course_id, name=name, course_type=typ,
                        duration_days=dur, fee=fee, description=desc,
                        active=int(active_var.get()), issued_by=issued_by,
                    )
                    conn.commit()
                finally:
                    conn.close()
                self.audit(f"{'Updated' if course_id else 'Created'} driving package", name)
                win.destroy(); self.show_courses()
            except sqlite3.IntegrityError:
                messagebox.showerror(S("error"), "A course with this name already exists.", parent=win)
            except Exception as ex:
                messagebox.showerror(S("error"), str(ex), parent=win)
        bf = tk.Frame(win, bg=self.THEME["bg"]); bf.pack(fill="x",padx=20,pady=10)
        self.button(bf, S("save"), save, font=("Segoe UI",11,"bold"), bg="#27ae60").pack(side="right",padx=5,ipadx=20,ipady=5)
        self.button(bf, S("cancel"), win.destroy, bg="#e74c3c").pack(side="right",padx=5,ipadx=20,ipady=5)

    def show_admission(self):
        self.clear(); self.root.configure(bg=self.THEME["bg"]); self.sidebar("admission"); m = self.main_area()
        S = self.tr
        h = self.header(m, S("admission"))
        self.button(h, "+ " + S("new_registration"), self._admission_form,
                    bg="#27ae60", font=("Segoe UI", 10, "bold")).pack(side="right", padx=10, pady=8, ipadx=10)
        self.button(h, "Digital Form", lambda: AdmissionFormWindow(self),
                    bg="#8e44ad", font=("Segoe UI", 10, "bold")).pack(side="right", padx=5, pady=8, ipadx=10)
        conn = get_db(); c = conn.cursor()
        c.execute("""SELECT s.id, s.admission_no, s.name, s.father_name, s.phone,
                     s.license_category, s.status, s.admission_date
                     FROM students s ORDER BY s.id DESC LIMIT 500""")
        rows = c.fetchall(); conn.close()
        ef = tk.Frame(m, bg=self.THEME["bg"]); ef.pack(fill="both", expand=True, padx=20, pady=10)
        tree = None
        if rows:
            tree, vsb, hsb = self.tree(ef, ("ID", S("admission_no"), S("name"), S("father_name"),
                                            S("phone"), S("license_category"), S("status"), S("admission_date")), rows)
            tree.pack(side="left", fill="both", expand=True); vsb.pack(side="right", fill="y"); hsb.pack(side="bottom", fill="x")
        else:
            self._empty_state(ef, S("no_records"))
        bf = tk.Frame(m, bg=self.THEME["bg"]); bf.pack(fill="x", padx=20, pady=5)
        def selected_id():
            if tree is None:
                return None
            sel = tree.selection()
            return int(tree.item(sel[0], "values")[0]) if sel else None
        def view():
            sid = selected_id()
            if sid is not None:
                self._student_detail(sid)
        def edit():
            sid = selected_id()
            if sid is not None:
                self._student_form(sid)
        def digital():
            sid = selected_id()
            AdmissionFormWindow(self, sid)
        self.button(bf, S("view_detail"), view).pack(side="left", padx=5, ipadx=10)
        self.button(bf, S("edit_record", item=S("student")), edit).pack(side="left", padx=5, ipadx=10)
        self.button(bf, "Open Digital Form", digital, bg="#8e44ad").pack(side="left", padx=5, ipadx=10)
        self.button(bf, S("refresh"), self.show_admission).pack(side="right", padx=5, ipadx=10)
        if tree is not None:
            tree.bind("<Double-1>", lambda e: view())

    def _admission_form(self):
        """Smart admission: identity, address, date/time and shared package billing."""
        S = self.tr
        default_issuer = (self.user.get("full_name") if self.user else "system")
        win = tk.Toplevel(self.root)
        win.title(S("new_registration")); win.geometry("520x720")
        win.configure(bg=self.THEME["bg"])
        fmain = tk.Frame(win, bg=self.THEME["bg"])
        fmain.pack(fill="both", expand=True, padx=20, pady=10)
        fields = [
            ("admission_no", S("admission_no"), True),
            ("custom_bill_no", "CUSTOM BILL NO (OPTIONAL) / अनुकूल बिल नम्बर", False),
            ("name", S("name"), True),
            ("phone", S("phone"), True),
            ("address", S("address"), False),
        ]
        entries = {}
        for key, lbl, req in fields:
            self.label(fmain, lbl + (" *" if req else ""), bg=self.THEME["bg"]).pack(
                anchor="w", pady=(5, 0))
            e = self.entry(fmain); e.pack(fill="x", pady=3)
            if key == "phone":
                attach_text_limit(e, win, 10, True)
                self.attach_entry_suggestions(e, lambda q: suggest_students(q, style="phone"))
            elif key == "name":
                attach_text_limit(e, win, 100)
                self.attach_entry_suggestions(e, lambda q: suggest_students(q, style="name"))
            elif key == "custom_bill_no":
                attach_text_limit(e, win, 40)
            else:
                attach_text_limit(e, win, 200)
            entries[key] = e

        self.label(fmain, S("admission_date"), bg=self.THEME["bg"]).pack(anchor="w", pady=(5, 0))
        admission_date_var = tk.StringVar(value=datetime.date.today().isoformat())
        self.date_entry(fmain, textvariable=admission_date_var).pack(fill="x", pady=3)
        self.label(fmain, "Time", bg=self.THEME["bg"]).pack(anchor="w", pady=(5, 0))
        admission_time_var = tk.StringVar(value=datetime.datetime.now().strftime("%H:%M"))
        self.time_entry(fmain, variable=admission_time_var).pack(fill="x", pady=3)

        money = self._money_form_fields(fmain, issued_by_default=default_issuer,
                                        include_tax=False, include_bill_no=False)
        total_lbl = money["total_label"]
        total_lbl.configure(font=("Segoe UI", 9, "bold"))

        def show_total(*_args):
            try:
                total = money["total"]()
                advance = min(max(D(money["advance"].get() or 0), D(0)), total)
                total_lbl.configure(
                    text=(f"Final amount Rs. {total:,.2f} | "
                          f"Advance pay Rs. {advance:,.2f} | "
                          f"Balance due Rs. {max(D(0), total - advance):,.2f}"))
            except Exception:
                total_lbl.configure(
                    text="Final amount Rs. 0.00 | Advance pay Rs. 0.00 | Balance due Rs. 0.00")
        for var in (money["amount"], money["discount"], money["advance"]):
            var.trace_add("write", show_total)
        show_total()

        def save():
            try:
                vals = {}
                for key, lbl, req in fields:
                    v = entries[key].get().strip()
                    if req and not v:
                        messagebox.showwarning(S("warning"), f"{lbl} {S('is_required')}", parent=win)
                        return
                    if key == "phone" and not valid_phone10(v):
                        messagebox.showwarning(S("warning"), "Phone number must be exactly 10 digits.", parent=win)
                        return
                    vals[key] = normalize_phone10(v) if key == "phone" else v
                custom_bill_no = clean_custom_bill_no(vals["custom_bill_no"])
                amount = D(money["amount"].get() or 0)
                discount = D(money["discount"].get() or 0)
                final_amount = money["total"]()
                advance = min(max(D(money["advance"].get() or 0), D(0)), final_amount)
                package_name = money["package_name"]()
                issued_by = money["issued_by"].get().strip() or default_issuer
                admission_date = admission_date_var.get().strip() or datetime.date.today().isoformat()
                try:
                    start_dt = datetime.date.fromisoformat(admission_date)
                except ValueError:
                    messagebox.showwarning(S("warning"), "Admission date must be YYYY-MM-DD.", parent=win)
                    return
                admission_time = admission_time_var.get().strip()
                conn = get_db(); c = conn.cursor()
                c.execute("""INSERT INTO students(admission_no,custom_bill_no,name,address,phone,
                             package_name,admission_amount,discount_amount,final_amount,
                             advance_amount,admission_date,issued_by)
                             VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (vals["admission_no"], custom_bill_no, vals["name"], vals["address"],
                     vals["phone"], package_name, float(amount), float(discount),
                     float(final_amount), float(advance), start_dt.isoformat(), issued_by))
                student_id = c.lastrowid
                enrollment_id = None
                course = next((row for row in money["package_rows"]
                               if row[1] == package_name), None)
                if course:
                    end_dt = start_dt + datetime.timedelta(days=int(course[3]))
                    enr = c.execute(
                        """INSERT INTO student_courses(student_id,course_id,start_date,end_date,status,
                           fee,discount,total_fee,deposit,balance)
                           VALUES(?,?,?,?,?,?,?,?,0,?)""",
                        (student_id, course["id"], start_dt.isoformat(), end_dt.isoformat(), "Active",
                         float(amount), float(discount), float(final_amount), float(final_amount)))
                    enrollment_id = enr.lastrowid
                conn.commit(); conn.close()
                receipt = None
                if advance > 0:
                    try:
                        result = record_payment(
                            student_id, float(advance), method=money["method"].get() or "Cash",
                            notes=f"Advance payment at admission {admission_time}".strip(),
                            enrollment_id=enrollment_id,
                            idempotency_key=f"admission-advance:{student_id}",
                            user=issued_by, custom_bill_no=custom_bill_no)
                        self._announce_receipt(result)
                        receipt = render_receipt(result["id"])
                    except Exception as pay_err:
                        messagebox.showwarning("Advance payment",
                                               f"Student saved, but the advance receipt could not be generated:\n{pay_err}",
                                               parent=win)
                self.audit("Admitted student", f"{vals['name']} at {admission_time}")
                self._announce_admission(vals["name"])
                messagebox.showinfo(S("success"), f"{S('student')} {vals['name']} {S('admitted_successfully')}", parent=win)
                win.destroy(); self.show_admission()
                if receipt:
                    self._show_receipt(receipt)
            except sqlite3.IntegrityError:
                messagebox.showerror(S("error"), "That admission number already exists. Use a unique admission number.", parent=win)
            except Exception as ex: messagebox.showerror(S("error"), str(ex), parent=win)
        bf = tk.Frame(win, bg=self.THEME["bg"]); bf.pack(fill="x",padx=20,pady=10)
        self.button(bf, S("save"), save, font=("Segoe UI",11,"bold"), bg="#27ae60").pack(side="right",padx=5,ipadx=20,ipady=5)
        self.button(bf, S("cancel"), win.destroy, bg="#e74c3c").pack(side="right",padx=5,ipadx=20,ipady=5)


    # --- STUDENTS ---
    def show_students(self):
        self.clear(); self.root.configure(bg=self.THEME["bg"]); self.sidebar("student"); m = self.main_area()
        S = self.tr
        h = self.header(m, "Namaste Student — " + S("students"))
        self.button(h, "+ "+S("new_registration"), self._student_form,
                    bg="#27ae60", font=("Segoe UI",10,"bold")).pack(side="right",padx=10,pady=8,ipadx=10)
        self.button(h, "Statement", lambda: self._section_statement("students"), bg="#2980b9", font=("Segoe UI",9,"bold")).pack(side="right",padx=5,pady=8,ipadx=10)
        sf = tk.Frame(m, bg=self.THEME["bg"]); sf.pack(fill="x",padx=20,pady=5)
        self.label(sf, S("search")+":", bg=self.THEME["bg"]).pack(side="left")
        sv = tk.StringVar()
        se = self.entry(sf, textvariable=sv); se.pack(side="left", fill="x", expand=True, padx=5); se.focus()
        course_sel = {"v": "All"}
        sort_mode = {"v": "date"}
        cf = tk.Frame(sf, bg=self.THEME["bg"]); cf.pack(side="left", padx=(8, 0))
        course_btns = {}
        conn = get_db(); c = conn.cursor()
        c.execute("SELECT s.id,s.admission_no,s.name,s.father_name,s.phone,s.license_category,s.status,s.admission_date,COALESCE(s.photo_path,''),"
                  "(SELECT c.name FROM student_courses sc JOIN courses c ON c.id=sc.course_id WHERE sc.student_id=s.id ORDER BY sc.id DESC LIMIT 1),"
                  "(SELECT c.type FROM student_courses sc JOIN courses c ON c.id=sc.course_id WHERE sc.student_id=s.id ORDER BY sc.id DESC LIMIT 1) "
                  "FROM students s ORDER BY s.name COLLATE NOCASE ASC, s.id ASC")
        all_students = c.fetchall(); conn.close()

        def sort_students():
            # Newest admission date first by default; A-Z remains available.
            all_students.sort(key=lambda r: str(r[2] or "").casefold())
            all_students.sort(key=lambda r: str(r[7] or ""), reverse=True)

        sort_students()
        ef = tk.Frame(m, bg=self.THEME["bg"]); ef.pack(fill="both",expand=True,padx=20,pady=10)
        tree, vsb, hsb = self.tree(ef, ("ID",S("admission_no"),S("name"),S("guardian"),S("phone"),S("license_category"),S("status"),S("admission_date")),
                                    [(r[0],r[1],r[2],r[3] or "",r[4] or "",r[5] or "",r[6],r[7] or "") for r in all_students])
        tree.pack(side="left",fill="both",expand=True); vsb.pack(side="right",fill="y"); hsb.pack(side="bottom",fill="x")
        def _group(r):
            text = " ".join(str(x or "") for x in (r[9], r[10])).strip().lower()
            if "car" in text: return "Car"
            if "scoot" in text: return "Scooter"
            if "bike" in text or "motor" in text: return "Bike"
            return "Other"
        def filter_list(*args):
            q = sv.get().strip().lower()
            cs = course_sel["v"]
            for item in tree.get_children(): tree.delete(item)
            for r in all_students:
                if cs != "All" and _group(r) != cs:
                    continue
                if not q or q in (r[1]+r[2]+r[4]).lower():
                    tree.insert("","end",values=(r[0],r[1],r[2],r[3] or "",r[4] or "",r[5] or "",r[6],r[7] or ""))
        def pick_course(c):
            course_sel["v"] = c
            for name, btn in course_btns.items():
                btn.configure(bg="#2980b9" if name == c else "#2c3e50")
            filter_list()
        for _c in ("All", "Car", "Bike", "Scooter"):
            course_btns[_c] = self.button(cf, _c, lambda c=_c: pick_course(c), bg="#2c3e50",
                                          font=("Segoe UI", 8, "bold"))
            course_btns[_c].pack(side="left", padx=2, ipadx=4)
        course_btns["All"].configure(bg="#2980b9")
        sv.trace("w", filter_list)

        def toggle_sort():
            sort_mode["v"] = "az" if sort_mode["v"] == "date" else "date"
            if sort_mode["v"] == "date":
                all_students.sort(key=lambda r: str(r[2] or "").casefold())
                all_students.sort(key=lambda r: str(r[7] or ""), reverse=True)
                sort_btn.configure(text="Sort: Newest first", bg="#8e44ad")
            else:
                all_students.sort(key=lambda r: (str(r[2] or "").casefold(), r[0]))
                sort_btn.configure(text="Sort: A–Z", bg="#2980b9")
            filter_list()

        sort_btn = self.button(sf, "Sort: Newest first", toggle_sort,
                               bg="#8e44ad", font=("Segoe UI",8,"bold"))
        sort_btn.pack(side="left", padx=(8, 0))
        bf = tk.Frame(m, bg=self.THEME["bg"]); bf.pack(fill="x",padx=20,pady=5)
        def view_detail():
            sel = tree.selection()
            if sel: self._student_detail(int(tree.item(sel[0],"values")[0]))
        def edit():
            sel = tree.selection()
            if sel: self._student_form(int(tree.item(sel[0],"values")[0]))
        def archive():
            sel = tree.selection()
            if not sel: return
            vals = tree.item(sel[0],"values")
            if messagebox.askyesno(S("confirm"), S("confirm_archive")):
                try:
                    conn = get_db(); c = conn.cursor()
                    new_status = "Archived" if vals[6] == "Active" else "Active"
                    c.execute("UPDATE students SET status=? WHERE id=?", (new_status, int(vals[0])))
                    conn.commit(); conn.close()
                    self.audit(f"Changed student status to {new_status}", vals[2])
                    self.show_students()
                except Exception as ex: messagebox.showerror(S("error"), str(ex))
        def delete():
            sel = tree.selection()
            if not sel: return
            vals = tree.item(sel[0],"values")
            if messagebox.askyesno(S("confirm"), S("confirm_delete", item=S("student"))+"\n"+S("delete_warning")):
                try:
                    result = delete_student_cascade(
                        int(vals[0]),
                        user=self.user["username"] if self.user else "system",
                    )
                    removed = len(result.get("removed_files", []) or [])
                    self.audit("Deleted student", f"{vals[2]} ({removed} document files removed)")
                    self.show_students()
                except Exception as ex:
                    messagebox.showerror(S("error"), str(ex), parent=self.root)
        self.button(bf, S("view_detail"), view_detail, bg=self.THEME["accent"]).pack(side="left",padx=5,ipadx=10)
        self.button(bf, S("edit_record", item=S("student")), edit).pack(side="left",padx=5,ipadx=10)
        self.button(bf, S("archive"), archive, bg=self.THEME["warning"]).pack(side="left",padx=5,ipadx=10)
        self.button(bf, S("delete_record", item=S("student")), delete, bg="#e74c3c").pack(side="left",padx=5,ipadx=10)
        self.button(bf, S("refresh"), self.show_students).pack(side="right",padx=5,ipadx=10)
        tree.bind("<Double-1>", lambda e: view_detail())

    def _student_form(self, student_id=None):
        S = self.tr
        win = tk.Toplevel(self.root)
        win.title(S("edit_record", item=S("student")) if student_id else S("new_registration"))
        win.geometry("700x700"); win.configure(bg=self.THEME["bg"])
        data = {}
        if student_id:
            try:
                conn = get_db(); c = conn.cursor()
                c.execute("SELECT * FROM students WHERE id=?", (student_id,))
                cols = [d[0] for d in c.description]; r = c.fetchone(); conn.close()
                if r: data = dict(zip(cols, r))
            except: pass
        fmain = tk.Frame(win, bg=self.THEME["bg"]); fmain.pack(fill="both",expand=True,padx=20,pady=10)
        canvas = tk.Canvas(fmain, bg=self.THEME["bg"], highlightthickness=0)
        sb = tk.Scrollbar(fmain, orient="vertical", command=canvas.yview)
        sf = tk.Frame(canvas, bg=self.THEME["bg"])
        sf.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0,0), window=sf, anchor="nw")
        canvas.configure(yscrollcommand=sb.set)
        entries = {}
        pkg_opts = []
        try:
            conn = get_db(); c = conn.cursor()
            # Only administrator-maintained active driving packages are offered.
            # Old free-text values remain in existing student rows untouched.
            c.execute("SELECT name FROM courses WHERE active=1 AND COALESCE(deleted,0)=0 ORDER BY name")
            pkg_opts.extend(r[0] for r in c.fetchall() if r[0])
            conn.close()
        except Exception:
            pass
        pkg_opts = sorted(set(pkg_opts))
        fields_data = [
            ("admission_no", S("admission_no"), True),
            ("custom_bill_no", "CUSTOM BILL NO (OPTIONAL)", False),
            ("name", S("name"), True),
            ("father_name", S("father_name"), False),("mother_name", S("mother_name"), False),
            ("address", S("address"), False),("temporary_address", S("temporary_address"), False),("phone", S("phone"), True),
            ("email", S("email"), False),("citizenship", S("citizenship"), False),
            ("dob", S("dob"), False),("blood_group", S("blood_group"), False),
            ("license_category", S("license_category"), False),("package_name", S("package"), False),
            ("admission_date", S("admission_date"), False),("guardian", S("guardian"), False),
            ("emergency_contact", S("emergency_contact"), False),
        ]
        for i, (key, lbl, req) in enumerate(fields_data):
            self.label(sf, lbl+(" *" if req else ""), bg=self.THEME["bg"]).grid(row=i,column=0,sticky="w",pady=3)
            if key == "blood_group":
                v = tk.StringVar(); cb = ttk.Combobox(sf, textvariable=v, values=BLOOD_GROUPS, font=("Segoe UI",10), state="normal")
                cb.grid(row=i,column=1,sticky="ew",pady=3,padx=5)
                if key in data: v.set(data[key])
                entries[key] = v
            elif key == "license_category":
                v = tk.StringVar(); cb = ttk.Combobox(sf, textvariable=v, values=LICENSE_CATEGORIES, font=("Segoe UI",10), state="normal")
                cb.grid(row=i,column=1,sticky="ew",pady=3,padx=5)
                if key in data: v.set(data[key])
                entries[key] = v
            elif key == "package_name":
                v = tk.StringVar(); cb = ttk.Combobox(sf, textvariable=v, values=pkg_opts, font=("Segoe UI",10), state="normal")
                cb.grid(row=i,column=1,sticky="ew",pady=3,padx=5)
                self.attach_combo_suggestions(cb, suggest_packages)
                if key in data: v.set(data[key] or "")
                entries[key] = v
            elif key == "admission_date":
                e = self.date_entry(sf); e.grid(row=i,column=1,sticky="ew",pady=3,padx=5)
                if key in data: e.insert(0, data[key])
                else: e.insert(0, datetime.date.today().isoformat())
                entries[key] = e
            elif key == "dob":
                e = self.date_entry(sf); e.grid(row=i,column=1,sticky="ew",pady=3,padx=5)
                if key in data: e.insert(0, str(data[key] or ""))
                entries[key] = e
            else:
                e = self.entry(sf); e.grid(row=i,column=1,sticky="ew",pady=3,padx=5)
                if key in data: e.insert(0, str(data[key] or ""))
                if key in ("phone", "emergency_contact"):
                    attach_text_limit(e, win, 10, True)
                    self.attach_entry_suggestions(e, lambda q: suggest_students(q, style="phone"))
                elif key in ("name", "father_name", "mother_name", "guardian"):
                    attach_text_limit(e, win, 100)
                    if key == "name":
                        self.attach_entry_suggestions(e, lambda q: suggest_students(q, style="name"))
                elif key == "custom_bill_no":
                    attach_text_limit(e, win, 40)
                else:
                    attach_text_limit(e, win, 200)
                entries[key] = e
        row_off = len(fields_data)
        self.label(sf, S("instructor"), bg=self.THEME["bg"]).grid(row=row_off,column=0,sticky="w",pady=3)
        iv = tk.StringVar(); icb = ttk.Combobox(sf, textvariable=iv, font=("Segoe UI",10), state="normal")
        icb.grid(row=row_off,column=1,sticky="ew",pady=3,padx=5)
        conn = get_db(); c = conn.cursor()
        c.execute("SELECT id, name FROM instructors WHERE status='Active'")
        instrs = c.fetchall(); conn.close()
        icb["values"] = [f"{r[0]}:{r[1]}" for r in instrs]
        if "instructor_id" in data and data["instructor_id"]:
            for r in instrs:
                if r[0]==data["instructor_id"]: iv.set(f"{r[0]}:{r[1]}"); break
        entries["instructor"] = iv; row_off += 1
        self.label(sf, S("notes"), bg=self.THEME["bg"]).grid(row=row_off,column=0,sticky="nw",pady=3)
        te = self.text_area(sf, height=3); te.grid(row=row_off,column=1,sticky="ew",pady=3,padx=5)
        if "notes" in data: te.insert("1.0", data["notes"] or "")
        entries["notes"] = te; row_off += 1
        self.label(sf, S("medical_notes"), bg=self.THEME["bg"]).grid(row=row_off,column=0,sticky="nw",pady=3)
        me = self.text_area(sf, height=3); me.grid(row=row_off,column=1,sticky="ew",pady=3,padx=5)
        if "medical_notes" in data: me.insert("1.0", data["medical_notes"] or "")
        entries["medical_notes"] = me; row_off += 1
        photo_path_var = tk.StringVar()
        self.label(sf, S("photo"), bg=self.THEME["bg"]).grid(row=row_off,column=0,sticky="w",pady=3)
        pf = tk.Frame(sf, bg=self.THEME["bg"]); pf.grid(row=row_off,column=1,sticky="ew",pady=3,padx=5)
        pe = self.entry(pf, textvariable=photo_path_var, state="readonly"); pe.pack(side="left", fill="x", expand=True)
        if "photo_path" in data and data["photo_path"]: photo_path_var.set(data["photo_path"])
        def browse_photo():
            fp = filedialog.askopenfilename(title=S("select_photo"), filetypes=[("Images","*.png *.jpg *.jpeg *.gif *.bmp")])
            if fp: photo_path_var.set(fp)
        self.button(pf, S("browse"), browse_photo, font=("Segoe UI",8)).pack(side="right", padx=2)
        # Student section is gallery-only. Camera capture belongs to admission only.
        entries["photo_path"] = photo_path_var
        sf.grid_columnconfigure(1, weight=1)
        canvas.pack(side="left", fill="both", expand=True); sb.pack(side="right", fill="y")
        def save():
            try:
                conn = get_db(); c = conn.cursor()
                vals = {}
                for key, lbl, req in fields_data:
                    v = entries[key].get().strip()
                    if req and not v: messagebox.showwarning(S("warning"), f"{lbl} {S('is_required')}", parent=win); return
                    if key in ("phone", "emergency_contact") and not valid_phone10(v):
                        messagebox.showwarning(S("warning"), "Phone numbers must be exactly 10 digits.", parent=win); return
                    vals[key] = normalize_phone10(v) if key in ("phone", "emergency_contact") else v
                vals["custom_bill_no"] = clean_custom_bill_no(vals.get("custom_bill_no", ""))
                instr_val = entries["instructor"].get()
                instructor_id = int(instr_val.split(":")[0]) if instr_val and ":" in instr_val else None
                notes = entries["notes"].get("1.0","end").strip()
                medical = entries["medical_notes"].get("1.0","end").strip()
                photo = entries["photo_path"].get().strip()
                now = datetime.datetime.now().isoformat(timespec="seconds")
                if student_id:
                    c.execute("""UPDATE students SET admission_no=?,custom_bill_no=?,name=?,father_name=?,mother_name=?,
                        address=?,temporary_address=?,phone=?,email=?,citizenship=?,dob=?,blood_group=?,
                        license_category=?,package_name=?,admission_date=?,guardian=?,
                        emergency_contact=?,instructor_id=?,notes=?,medical_notes=?,photo_path=?,
                        updated_at=?,version=COALESCE(version,1)+1
                        WHERE id=?""",
                        (vals["admission_no"],vals["custom_bill_no"],vals["name"],vals["father_name"],vals["mother_name"],
                         vals["address"],vals["temporary_address"],vals["phone"],vals["email"],vals["citizenship"],vals["dob"],
                         vals["blood_group"],vals["license_category"],vals["package_name"],
                         vals["admission_date"],vals["guardian"],vals["emergency_contact"],
                         instructor_id,notes,medical,photo,now,student_id))
                else:
                    c.execute("""INSERT INTO students(admission_no,custom_bill_no,name,father_name,mother_name,
                        address,temporary_address,phone,email,citizenship,dob,blood_group,
                        license_category,package_name,admission_date,guardian,
                        emergency_contact,instructor_id,notes,medical_notes,photo_path,created_at,updated_at,issued_by)
                        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (vals["admission_no"],vals["custom_bill_no"],vals["name"],vals["father_name"],vals["mother_name"],
                         vals["address"],vals["temporary_address"],vals["phone"],vals["email"],vals["citizenship"],vals["dob"],
                         vals["blood_group"],vals["license_category"],vals["package_name"],
                         vals["admission_date"],vals["guardian"],vals["emergency_contact"],
                         instructor_id,notes,medical,photo,now,now,
                         self.user["username"] if self.user else "system"))
                conn.commit(); conn.close()
                self.audit(f"{'Updated' if student_id else 'Registered'} student", vals["name"])
                if not student_id:
                    self._announce_admission(vals["name"])
                win.destroy(); self.show_students()
            except sqlite3.IntegrityError:
                messagebox.showerror(S("error"), "That admission number is already used by another student.", parent=win)
            except Exception as ex: messagebox.showerror(S("error"), str(ex), parent=win)
        bf = tk.Frame(win, bg=self.THEME["bg"]); bf.pack(fill="x",padx=20,pady=10)
        self.button(bf, S("save"), save, font=("Segoe UI",11,"bold"), bg="#27ae60").pack(side="right",padx=5,ipadx=20,ipady=5)
        self.button(bf, S("cancel"), win.destroy, bg="#e74c3c").pack(side="right",padx=5,ipadx=20,ipady=5)

    # --- STUDENT DETAIL ---
    def _student_detail(self, student_id):
        S = self.tr
        win = tk.Toplevel(self.root)
        win.title(S("student_detail")); win.geometry("900x750"); win.configure(bg=self.THEME["bg"])
        conn = get_db(); c = conn.cursor()
        c.execute("SELECT * FROM students WHERE id=?", (student_id,))
        cols = [d[0] for d in c.description]; r = c.fetchone()
        if not r: messagebox.showerror(S("error"), S("no_records"), parent=win); win.destroy(); return
        student = dict(zip(cols, r)); conn.close()
        nf = tk.Frame(win, bg=self.THEME["card"], bd=1, relief=tk.RAISED)
        nf.pack(fill="x", padx=20, pady=10)
        topf = tk.Frame(nf, bg=self.THEME["card"]); topf.pack(fill="x", padx=10, pady=10)
        photo_path = student.get("photo_path", "")
        if HAS_PIL and photo_path and os.path.exists(photo_path):
            try:
                img = Image.open(photo_path).resize((120, 140))
                photo = ImageTk.PhotoImage(img)
                pl = tk.Label(topf, image=photo, bg=self.THEME["card"], bd=1, relief=tk.SUNKEN)
                pl.image = photo; pl.pack(side="left", padx=(0,15))
            except: pass
        df = tk.Frame(topf, bg=self.THEME["card"]); df.pack(side="left", fill="x", expand=True)
        details = [
            (S("admission_no"), student.get("admission_no","")),("Custom bill no", str(student.get("custom_bill_no", "") or "")),
            (S("name"), student.get("name","")),
            (S("father_name"), student.get("father_name","")),(S("mother_name"), student.get("mother_name","")),
            (S("address"), student.get("address","")),(S("phone"), student.get("phone","")),
            (S("email"), student.get("email","")),(S("citizenship"), student.get("citizenship","")),
            (S("dob"), student.get("dob","")),(S("blood_group"), student.get("blood_group","")),
            (S("license_category"), student.get("license_category","")),(S("package"), student.get("package_name","")),
            (S("admission_date"), student.get("admission_date","")),(S("status"), student.get("status","")),
            (S("guardian"), student.get("guardian","")),(S("emergency_contact"), student.get("emergency_contact","")),
        ]
        for i, (k, v) in enumerate(details):
            self.label(df, f"{k}: {v}", font=("Segoe UI",9), bg=self.THEME["card"]).grid(row=i//2, column=i%2, sticky="w", padx=5)
        if student.get("notes"):
            self.label(nf, S("notes")+": "+student["notes"], font=("Segoe UI",9), bg=self.THEME["card"], wraplength=700).pack(anchor="w", padx=10, pady=(0,5))
        if student.get("medical_notes"):
            self.label(nf, S("medical_notes")+": "+student["medical_notes"], font=("Segoe UI",9), bg=self.THEME["card"], wraplength=700).pack(anchor="w", padx=10, pady=(0,5))
        nb = ttk.Notebook(win); nb.pack(fill="both", expand=True, padx=20, pady=10)
        style = ttk.Style(); style.configure("TNotebook", background=self.THEME["bg"])
        style.configure("TNotebook.Tab", background=self.THEME["card"], foreground=self.THEME["fg"])
        # Courses tab
        ct = tk.Frame(nb, bg=self.THEME["bg"]); nb.add(ct, text=S("courses"))
        conn = get_db(); c = conn.cursor()
        c.execute("""SELECT sc.id, c.name, c.type, sc.start_date, sc.end_date, sc.status, sc.fee, sc.discount, sc.deposit, sc.balance
            FROM student_courses sc JOIN courses c ON sc.course_id=c.id WHERE sc.student_id=?""", (student_id,))
        sc_rows = c.fetchall(); conn.close()
        if sc_rows:
            tree, vsb, hsb = self.tree(ct, ("ID",S("course_name"),S("type"),S("start_date"),S("end_date"),S("status"),S("course_fee"),S("discount"),S("deposit"),S("balance")), sc_rows)
            tree.pack(side="left",fill="both",expand=True); vsb.pack(side="right",fill="y"); hsb.pack(side="bottom",fill="x")
        else: self._empty_state(ct, S("no_courses_enrolled"))
        # Attendance tab
        at = tk.Frame(nb, bg=self.THEME["bg"]); nb.add(at, text=S("attendance"))
        conn = get_db(); c = conn.cursor()
        c.execute("""SELECT da.date, c.name, da.status, da.check_in, da.check_out FROM daily_attendance da
            LEFT JOIN courses c ON da.course_id=c.id WHERE da.student_id=? ORDER BY da.date DESC LIMIT 100""", (student_id,))
        att_rows = c.fetchall(); conn.close()
        if att_rows:
            tree, vsb, hsb = self.tree(at, (S("date"),S("course_name"),S("status"),S("check_in"),S("check_out")), att_rows)
            tree.pack(side="left",fill="both",expand=True); vsb.pack(side="right",fill="y"); hsb.pack(side="bottom",fill="x")
        else: self._empty_state(at, S("no_attendance_recorded"))
        # Payments tab
        pt = tk.Frame(nb, bg=self.THEME["bg"]); nb.add(pt, text=S("payments"))
        pay_tree = None
        conn = get_db(); c = conn.cursor()
        try:
            c.execute("""SELECT p.id, p.date, c.name, p.amount, p.method, p.balance_before, p.balance_after,
                                COALESCE(p.invoice_no,''), COALESCE(p.receipt_no,''), COALESCE(p.credit_after,0),
                                COALESCE(p.status,'Posted'), COALESCE(p.custom_bill_no,'')
                FROM payments p LEFT JOIN courses c ON p.course_id=c.id WHERE p.student_id=? ORDER BY p.date DESC""", (student_id,))
        except Exception:
            c.execute("""SELECT p.id, p.date, c.name, p.amount, p.method, p.balance_before, p.balance_after,
                                COALESCE(p.invoice_no,''), COALESCE(p.receipt_no,''), COALESCE(p.credit_after,0),
                                COALESCE(p.status,'Posted')
                FROM payments p LEFT JOIN courses c ON p.course_id=c.id WHERE p.student_id=? ORDER BY p.date DESC""", (student_id,))
        pay_rows = c.fetchall(); conn.close()
        if pay_rows:
            pay_rows = [tuple(r) + (("",) if len(r) == 11 else ()) for r in pay_rows]
            pay_tree, vsb, hsb = self.tree(pt, ("ID",S("date"),S("course_name"),S("amount"),S("method"),S("balance_before"),S("balance_after"),S("invoice_no"),"Receipt","Credit","Status","Custom bill no"), pay_rows)
            pay_tree.pack(side="left",fill="both",expand=True); vsb.pack(side="right",fill="y"); hsb.pack(side="bottom",fill="x")
        else: self._empty_state(pt, S("no_payments_recorded"))
        # Billing tab
        bt = tk.Frame(nb, bg=self.THEME["bg"]); nb.add(bt, text=S("billing"))
        bill_tree = None
        conn = get_db(); c = conn.cursor()
        try:
            c.execute("""SELECT b.id, b.invoice_no, b.date, b.total, b.paid, b.due,
                                MAX(0, COALESCE(b.paid,0)-COALESCE(b.total,0)) AS credit, b.method,
                                COALESCE(b.status,'Issued'), COALESCE(b.custom_bill_no,'')
                FROM billing b WHERE b.student_id=? ORDER BY b.date DESC""", (student_id,))
        except Exception:
            c.execute("""SELECT b.id, b.invoice_no, b.date, b.total, b.paid, b.due,
                                MAX(0, COALESCE(b.paid,0)-COALESCE(b.total,0)) AS credit, b.method,
                                COALESCE(b.status,'Issued')
                FROM billing b WHERE b.student_id=? ORDER BY b.date DESC""", (student_id,))
        bill_rows = c.fetchall(); conn.close()
        if bill_rows:
            bill_rows = [tuple(r) + (("",) if len(r) == 9 else ()) for r in bill_rows]
            bill_tree, vsb, hsb = self.tree(bt, ("ID",S("invoice_no"),S("date"),S("total"),S("paid"),S("due"),"Credit",S("method"),S("status"),"Custom bill no"), bill_rows)
            bill_tree.pack(side="left",fill="both",expand=True); vsb.pack(side="right",fill="y"); hsb.pack(side="bottom",fill="x")
        else: self._empty_state(bt, S("no_billing_records"))
        footer = tk.Frame(win, bg=self.THEME["bg"]); footer.pack(fill="x", padx=20, pady=8)
        self.button(footer, S("edit_record", item=S("student")),
                    lambda: self._student_form(student_id)).pack(side="left", padx=4, ipadx=10)
        self.button(footer, "Enroll in Course", lambda: self._enroll_form(None, student_id),
                    bg="#27ae60").pack(side="left", padx=4, ipadx=10)
        self.button(footer, "+ "+S("add_payment"), lambda: self._payment_form(student_id),
                    bg="#f2b632").pack(side="left", padx=4, ipadx=10)
        def view_receipt():
            if pay_tree is None or not pay_tree.selection():
                messagebox.showinfo(S("payments"), "Select a payment first.", parent=win)
                return
            payment_id = int(pay_tree.item(pay_tree.selection()[0], "values")[0])
            try:
                self._show_receipt(render_receipt(payment_id))
            except Exception as ex:
                messagebox.showerror(S("error"), str(ex), parent=win)
        self.button(footer, "View Receipt", view_receipt, bg="#2980b9").pack(side="left", padx=4, ipadx=10)
        def delete_payment_here():
            if pay_tree is None or not pay_tree.selection():
                messagebox.showinfo(S("payments"), "Select a payment first.", parent=win)
                return
            pid = int(pay_tree.item(pay_tree.selection()[0], "values")[0])
            if not messagebox.askyesno(
                S("confirm"),
                f"Delete payment #{pid}? The amount will be removed from the balance and any linked invoice updated. This cannot be undone.",
                parent=win,
            ):
                return
            try:
                delete_payment(pid, user=self.user["username"] if self.user else "system")
                self.audit("Deleted payment", f"#{pid}")
                win.destroy(); self._student_detail(student_id)
            except Exception as ex:
                messagebox.showerror(S("error"), str(ex), parent=win)
        self.button(footer, "Delete Payment", delete_payment_here, bg="#e74c3c").pack(side="left", padx=4, ipadx=10)
        def open_invoice_here():
            if bill_tree is None or not bill_tree.selection():
                messagebox.showinfo(S("billing"), "Select an invoice first.", parent=win)
                return
            bid = int(bill_tree.item(bill_tree.selection()[0], "values")[0])
            try:
                files = get_invoice_files(bid)
                pdf_path = (files or {}).get("pdf")
                png_path = (files or {}).get("png")
                if pdf_path and os.path.exists(pdf_path):
                    self._view_pdf(pdf_path, f"Invoice {bid}")
                elif png_path and os.path.exists(png_path):
                    os.startfile(png_path)
                else:
                    messagebox.showinfo("Invoice", "Invoice file is still being prepared.", parent=win)
            except Exception as ex:
                messagebox.showerror(S("error"), str(ex), parent=win)
        self.button(footer, "Open Invoice", open_invoice_here, bg="#16a085").pack(side="left", padx=4, ipadx=10)
        def delete_invoice_here():
            if bill_tree is None or not bill_tree.selection():
                messagebox.showinfo(S("billing"), "Select an invoice first.", parent=win)
                return
            vals = bill_tree.item(bill_tree.selection()[0], "values")
            bid = int(vals[0])
            if not messagebox.askyesno(
                S("confirm"),
                f"Delete invoice {vals[1]}?\n\nLinked payments will be deleted and balances restored. This cannot be undone.",
                parent=win,
            ):
                return
            try:
                delete_invoice(bid, delete_payments=True, user=self.user["username"] if self.user else "system")
                self.audit("Deleted invoice", str(vals[1]))
                win.destroy(); self._student_detail(student_id)
            except Exception as ex:
                messagebox.showerror(S("error"), str(ex), parent=win)
        self.button(footer, "Delete Invoice", delete_invoice_here, bg="#c0392b").pack(side="left", padx=4, ipadx=10)
        self.button(footer, "Digital Admission Form", lambda: AdmissionFormWindow(self, student_id),
                    bg="#8e44ad").pack(side="left", padx=4, ipadx=10)
        self.button(footer, S("close"), win.destroy, bg="#e74c3c").pack(side="right", padx=4, ipadx=10)

    # --- STUDENT COURSES ENROLLMENT ---
    def show_student_courses(self):
        self.clear(); self.root.configure(bg=self.THEME["bg"]); self.sidebar("enroll"); m = self.main_area()
        S = self.tr
        h = self.header(m, S("student_courses"))
        self.button(h, "+ " + S("enroll"), lambda: self._enroll_form(None),
                    bg="#27ae60", font=("Segoe UI", 10, "bold")).pack(side="right", padx=10, pady=8, ipadx=10)
        conn = get_db(); c = conn.cursor()
        c.execute("SELECT COUNT(*), COALESCE(SUM(total_fee),0), COALESCE(SUM(deposit),0), COALESCE(SUM(balance),0) FROM student_courses")
        count, total_fee, paid, due = c.fetchone()
        cf = tk.Frame(m, bg=self.THEME["bg"]); cf.pack(fill="x", padx=20, pady=10)
        for i, (lbl, val, color) in enumerate([
            ("Enrollments", str(count), "#2980b9"),
            ("Total fees", f"Rs. {total_fee:,.2f}", "#27ae60"),
            ("Collected", f"Rs. {paid:,.2f}", "#8e44ad"),
            ("Outstanding", f"Rs. {due:,.2f}", "#e67e22"),
        ]):
            self.card(cf, color, lbl, val).grid(row=0, column=i, padx=6, pady=5, sticky="nsew")
            cf.grid_columnconfigure(i, weight=1)
        c.execute("""SELECT sc.id, s.name, c.name, sc.start_date, sc.end_date, sc.status,
                     sc.total_fee, sc.deposit, sc.balance
                     FROM student_courses sc JOIN students s ON sc.student_id=s.id
                     JOIN courses c ON sc.course_id=c.id ORDER BY sc.id DESC""")
        rows = c.fetchall(); conn.close()
        ef = tk.Frame(m, bg=self.THEME["bg"]); ef.pack(fill="both", expand=True, padx=20, pady=10)
        tree = None
        if rows:
            tree, vsb, hsb = self.tree(ef, ("ID", S("student_name"), S("course_name"), S("start_date"),
                                            S("end_date"), S("status"), S("course_fee"), S("deposit"), S("balance")), rows)
            tree.pack(side="left", fill="both", expand=True); vsb.pack(side="right", fill="y"); hsb.pack(side="bottom", fill="x")
        else:
            self._empty_state(ef, "No enrollments yet. Use Enroll to add one.")
        bf = tk.Frame(m, bg=self.THEME["bg"]); bf.pack(fill="x", padx=20, pady=5)
        def selected_id():
            if tree is None:
                return None
            sel = tree.selection()
            return int(tree.item(sel[0], "values")[0]) if sel else None
        def edit():
            rid = selected_id()
            if rid is not None:
                self._enroll_form(rid)
        def delete():
            rid = selected_id()
            if rid is None:
                return
            if messagebox.askyesno(S("confirm"), S("confirm_delete", item=S("enrollment"))):
                try:
                    conn = get_db()
                    try:
                        conn.execute("DELETE FROM student_courses WHERE id=?", (rid,))
                        conn.commit()
                    finally:
                        conn.close()
                    self.audit("Deleted enrollment", str(rid))
                    self.show_student_courses()
                except Exception as ex:
                    messagebox.showerror(S("error"), str(ex))
        self.button(bf, S("edit_record", item=S("enrollment")), edit).pack(side="left", padx=5, ipadx=10)
        self.button(bf, S("delete_record", item=S("enrollment")), delete, bg="#e74c3c").pack(side="left", padx=5, ipadx=10)
        self.button(bf, S("refresh"), self.show_student_courses).pack(side="right", padx=5, ipadx=10)
        if tree is not None:
            tree.bind("<Double-1>", lambda e: edit())

    def _enroll_form(self, enrollment_id=None, preselect_student=None):
        S = self.tr
        win = tk.Toplevel(self.root)
        win.title(S("enroll") if not enrollment_id else S("edit_record", item=S("enrollment")))
        win.geometry("540x600"); win.configure(bg=self.THEME["bg"])
        data = {}
        if enrollment_id:
            conn = get_db()
            try:
                row = conn.execute("SELECT * FROM student_courses WHERE id=?", (enrollment_id,)).fetchone()
                if row:
                    data = dict(row)
            finally:
                conn.close()
        conn = get_db()
        try:
            students = conn.execute("SELECT id,name,admission_no FROM students ORDER BY name").fetchall()
            courses = selectable_mero_course_rows(conn)
            if data.get("course_id") and not any(r[0] == data["course_id"] for r in courses):
                current_course = conn.execute(
                    "SELECT id,name,type,duration_days,fee FROM courses WHERE id=?",
                    (data["course_id"],),
                ).fetchone()
                if current_course:
                    courses.append(current_course)
        finally:
            conn.close()
        frm = tk.Frame(win, bg=self.THEME["bg"]); frm.pack(fill="both", expand=True, padx=20, pady=10)
        self.label(frm, S("student_name") + " *", bg=self.THEME["bg"]).pack(anchor="w", pady=(6, 0))
        sv = tk.StringVar()
        scb = ttk.Combobox(frm, textvariable=sv, state="disabled" if enrollment_id else "normal",
                           values=[f"{r[0]}:{r[1]} ({r[2]})" for r in students])
        self.attach_combo_suggestions(scb, lambda q: suggest_students(q, style="picker"))
        scb.pack(fill="x", pady=3)
        selected_student = data.get("student_id") or preselect_student
        if selected_student:
            for r in students:
                if r[0] == selected_student:
                    sv.set(f"{r[0]}:{r[1]} ({r[2]})")
                    break
        self.label(frm, S("course_name") + " *", bg=self.THEME["bg"]).pack(anchor="w", pady=(6, 0))
        cv = tk.StringVar()
        ccb = ttk.Combobox(frm, textvariable=cv, state="normal",
                           values=[f"{r[0]}:{r[1]} ({r[3]}d, Rs.{r[4]:,.2f})" for r in courses])
        self.attach_combo_suggestions(ccb, lambda q: suggest_courses(q, with_fee=True))
        ccb.pack(fill="x", pady=3)
        if data.get("course_id"):
            for r in courses:
                if r[0] == data["course_id"]:
                    cv.set(f"{r[0]}:{r[1]} ({r[3]}d, Rs.{r[4]:,.2f})")
        self.label(frm, S("start_date"), bg=self.THEME["bg"]).pack(anchor="w", pady=(6, 0))
        dv = tk.StringVar(value=data.get("start_date") or datetime.date.today().isoformat())
        self.date_entry(frm, textvariable=dv).pack(fill="x", pady=3)
        self.label(frm, S("end_date"), bg=self.THEME["bg"]).pack(anchor="w", pady=(6, 0))
        ev = tk.StringVar(value=data.get("end_date") or "")
        self.date_entry(frm, textvariable=ev).pack(fill="x", pady=3)
        self.label(frm, "Course fee (Rs.)", bg=self.THEME["bg"]).pack(anchor="w", pady=(6, 0))
        fv = tk.StringVar(value=str(data.get("fee") or ""))
        self.entry(frm, textvariable=fv).pack(fill="x", pady=3)
        self.label(frm, S("discount") + " (Rs.)", bg=self.THEME["bg"]).pack(anchor="w", pady=(6, 0))
        div = tk.StringVar(value=str(data.get("discount") or "0"))
        self.entry(frm, textvariable=div).pack(fill="x", pady=3)
        deposit_label = S("deposit") + (" recorded (Rs.)" if enrollment_id else " / advance pay (Rs.)")
        self.label(frm, deposit_label, bg=self.THEME["bg"]).pack(anchor="w", pady=(6, 0))
        dpv = tk.StringVar(value=str(data.get("deposit") or "0"))
        self.entry(frm, textvariable=dpv, state="readonly" if enrollment_id else "normal").pack(fill="x", pady=3)
        self.label(frm, S("status"), bg=self.THEME["bg"]).pack(anchor="w", pady=(6, 0))
        stv = tk.StringVar(value=data.get("status") or "Active")
        ttk.Combobox(frm, textvariable=stv, values=["Active", "Completed", "Cancelled", "On Hold"],
                     state="normal").pack(fill="x", pady=3)
        total_lbl = self.label(frm, "", font=("Segoe UI", 9), fg=self.THEME["accent"], bg=self.THEME["bg"])
        total_lbl.pack(anchor="w", pady=4)

        course_state = {"id": data.get("course_id")}

        def course_row(cid):
            return next((r for r in courses if r[0] == cid), None)

        def course_fee():
            value = cv.get()
            if ":" in value:
                row = course_row(int(value.split(":")[0]))
                if row:
                    return D(row[4])
            return D(0)

        def calc(*args):
            try:
                fee = D(fv.get() or course_fee())
                total = compute_total(fee, 0, D(div.get() or 0))
                due = compute_due(total, D(dpv.get() or 0))
                total_lbl.configure(text=f"Total fee Rs. {total:,.2f} | Balance due Rs. {due:,.2f}")
            except Exception:
                pass

        def on_course(*args):
            value = cv.get()
            if ":" not in value:
                return
            try:
                cid = int(value.split(":")[0])
            except (TypeError, ValueError):
                return
            row = course_row(cid)
            previous = course_row(course_state.get("id"))
            current_fee = fv.get().strip()
            try:
                matches_previous = bool(previous and D(current_fee) == D(previous[4]))
            except Exception:
                matches_previous = False
            if row and (not current_fee or matches_previous):
                fv.set(f"{D(row[4]):.2f}")
            course_state["id"] = cid
            if row and not ev.get().strip():
                try:
                    start = datetime.date.fromisoformat(dv.get())
                    ev.set((start + datetime.timedelta(days=int(row[3]))).isoformat())
                except Exception:
                    pass
            calc()
        for var in (fv, div, dpv, dv):
            var.trace_add("write", calc)
        cv.trace_add("write", on_course)
        calc()

        payment_key = make_id("ENRPAY")

        def save():
            s_val, c_val = sv.get(), cv.get()
            if not s_val or not c_val:
                messagebox.showwarning(S("warning"), S("select_student_course"), parent=win); return
            try:
                sid = int(s_val.split(":")[0]); cid = int(c_val.split(":")[0])
                result = save_enrollment_record(
                    enrollment_id=enrollment_id, student_id=sid, course_id=cid,
                    start_date=dv.get().strip(), end_date=ev.get().strip(), status=stv.get(),
                    fee=fv.get().strip(), discount=div.get().strip(), deposit=dpv.get().strip(),
                    idempotency_key=payment_key,
                    issued_by=self.user["username"] if self.user else "system",
                )
            except Exception as ex:
                messagebox.showerror(S("error"), str(ex), parent=win); return
            payment = result.get("payment")
            if payment:
                self._announce_receipt(payment)
                try:
                    receipt = render_receipt(payment["id"])
                except Exception as receipt_error:
                    messagebox.showwarning("Receipt", f"Enrollment saved, but the receipt could not be generated:\n{receipt_error}", parent=win)
                    receipt = None
            else:
                receipt = None
            win.destroy(); self.show_student_courses()
            if receipt:
                self._show_receipt(receipt)
        bf = tk.Frame(win, bg=self.THEME["bg"]); bf.pack(fill="x", padx=20, pady=10)
        self.button(bf, S("save"), save, font=("Segoe UI", 11, "bold"), bg="#27ae60").pack(side="right", padx=5, ipadx=20, ipady=5)
        self.button(bf, S("cancel"), win.destroy, bg="#e74c3c").pack(side="right", padx=5, ipadx=20, ipady=5)

    # --- ATTENDANCE ---
    def show_attendance(self):
        self.clear(); self.root.configure(bg=self.THEME["bg"]); self.sidebar("attendance"); m = self.main_area()
        S = self.tr
        h = self.header(m, S("attendance"))
        self.button(h, "+ "+S("mark_attendance"), self._attendance_form, bg="#27ae60", font=("Segoe UI",10,"bold")).pack(side="right",padx=10,pady=8,ipadx=10)
        self.button(h, "Statement", lambda: self._section_statement("attendance"), bg="#2980b9", font=("Segoe UI",9,"bold")).pack(side="right",padx=5,pady=8,ipadx=10)
        today = datetime.date.today()
        month_names = list(calendar.month_name)[1:]
        cal_state = {"year": today.year, "month": today.month}

        cal_nav = tk.Frame(m, bg=self.THEME["bg"]); cal_nav.pack(fill="x", padx=20, pady=(8, 2))
        self.label(cal_nav, "Attendance calendar", font=("Segoe UI",11,"bold"),
                   fg=self.THEME["highlight"], bg=self.THEME["bg"]).pack(side="left")
        year_var = tk.StringVar(value=str(today.year))
        month_var = tk.StringVar(value=month_names[today.month - 1])
        tk.Button(cal_nav, text="◀", width=3, command=lambda: shift(-1)).pack(side="left", padx=(12, 2))
        year_spin = tk.Spinbox(cal_nav, from_=1990, to=2200, width=6,
                               textvariable=year_var, command=lambda: apply_jump())
        month_box = ttk.Combobox(cal_nav, textvariable=month_var, values=month_names,
                                 state="readonly", width=12)
        month_box.bind("<<ComboboxSelected>>", lambda _e: apply_jump())
        year_spin.pack(side="left", padx=2)
        month_box.pack(side="left", padx=2)
        tk.Button(cal_nav, text="▶", width=3, command=lambda: shift(1)).pack(side="left", padx=2)
        tk.Button(cal_nav, text="Today", command=lambda: go_today()).pack(side="left", padx=2)
        self.button(cal_nav, "Pick any date",
                    lambda: self.show_calendar_dialog(
                        title="Select attendance date",
                        on_select=lambda d: self._attendance_day_view(d.isoformat())),
                    bg="#8e44ad", font=("Segoe UI",9,"bold")).pack(side="right", padx=4)

        title_lbl = self.label(m, "", font=("Segoe UI",12,"bold"),
                               fg=self.THEME["highlight"], bg=self.THEME["bg"])
        title_lbl.pack()
        cal_grid = tk.Frame(m, bg=self.THEME["card"], bd=1, relief=tk.RAISED)
        cal_grid.pack(fill="x", padx=20, pady=5)

        def sync_nav():
            year_var.set(str(cal_state["year"]))
            month_var.set(month_names[cal_state["month"] - 1])

        def shift(delta):
            year, month = cal_state["year"], cal_state["month"] + delta
            while month < 1: month += 12; year -= 1
            while month > 12: month -= 12; year += 1
            cal_state["year"], cal_state["month"] = year, month
            sync_nav(); render_cal()

        def go_today():
            cal_state["year"], cal_state["month"] = today.year, today.month
            sync_nav(); render_cal()

        def apply_jump():
            try:
                year = int(str(year_var.get()).strip())
                month = month_names.index(month_var.get()) + 1
                cal_state["year"], cal_state["month"] = year, month
            except Exception:
                pass
            render_cal()

        def render_cal():
            for child in list(cal_grid.winfo_children()):
                child.destroy()
            year, month = cal_state["year"], cal_state["month"]
            title_lbl.configure(text=datetime.date(year, month, 1).strftime("%B %Y"))
            days_of_week = [S("sun"),S("mon"),S("tue"),S("wed"),S("thu"),S("fri"),S("sat")]
            for i, d in enumerate(days_of_week):
                tk.Label(cal_grid, text=d, font=("Segoe UI",9,"bold"), width=14,
                         bg=self.THEME["accent"], fg="white").grid(row=0, column=i, sticky="nsew", padx=1, pady=1)
            start = datetime.date(year, month, 1).isoformat()
            ny, nm = (year + 1, 1) if month == 12 else (year, month + 1)
            end = datetime.date(ny, nm, 1).isoformat()
            conn = get_db(); c = conn.cursor()
            c.execute("""SELECT date, COUNT(*), SUM(CASE WHEN status='Present' THEN 1 ELSE 0 END)
                           FROM daily_attendance WHERE date>=? AND date<? GROUP BY date""", (start, end))
            counts = {r[0]: (r[1] or 0, r[2] or 0) for r in c.fetchall()}
            conn.close()
            weeks = calendar.Calendar(firstweekday=6).monthdayscalendar(year, month)
            for wi, week in enumerate(weeks):
                for di, day in enumerate(week):
                    if day == 0:
                        tk.Label(cal_grid, text="", width=14, bg=self.THEME["card"]).grid(
                            row=wi+1, column=di, sticky="nsew", padx=1, pady=1)
                        continue
                    ds = datetime.date(year, month, day).isoformat()
                    total_a, present_a = counts.get(ds, (0, 0))
                    bg_c = (self.THEME["success"] if total_a and total_a == present_a else
                            self.THEME["warning"] if total_a else self.THEME["card"])
                    df = tk.Frame(cal_grid, bg=bg_c, bd=1,
                                  relief=tk.RAISED if (total_a or ds == today.isoformat()) else tk.FLAT,
                                  cursor="hand2")
                    df.grid(row=wi+1, column=di, sticky="nsew", padx=1, pady=1)

                    def bind_day(widget, d=ds):
                        widget.bind("<Button-1>", lambda _e, dd=d: self._attendance_day_view(dd))

                    bind_day(df)
                    day_lbl = tk.Label(df, text=str(day), font=("Segoe UI",9,"bold"),
                                       fg="white" if total_a else self.THEME["fg"],
                                       bg=bg_c, cursor="hand2")
                    day_lbl.pack(); bind_day(day_lbl)
                    if total_a:
                        sum_lbl = tk.Label(df, text=f"{S('present')}: {present_a}/{total_a}",
                                           font=("Segoe UI",7), fg="white", bg=bg_c, cursor="hand2")
                        sum_lbl.pack(); bind_day(sum_lbl)

        render_cal()
        # Search attendance by student name, admission number, phone or date.
        sf = tk.Frame(m, bg=self.THEME["bg"]); sf.pack(fill="x", padx=20, pady=(8, 0))
        self.label(sf, S("search")+":", bg=self.THEME["bg"]).pack(side="left")
        sv = tk.StringVar()
        se = self.entry(sf, textvariable=sv); se.pack(side="left", fill="x", expand=True, padx=5); se.focus()
        self.label(sf, f'{S("student_name")} / {S("admission_no")} / {S("phone")} / {S("date")}',
                   font=("Segoe UI",8), fg=self.THEME["accent"], bg=self.THEME["bg"]).pack(side="left", padx=5)
        match_lbl = self.label(sf, "", font=("Segoe UI",8), fg=self.THEME["accent"], bg=self.THEME["bg"])
        match_lbl.pack(side="right")

        ef = tk.Frame(m, bg=self.THEME["bg"]); ef.pack(fill="both",expand=True,padx=20,pady=10)
        conn = get_db(); c = conn.cursor()
        c.execute("SELECT 1 FROM daily_attendance LIMIT 1")
        has_rows = c.fetchone() is not None
        conn.close()
        if not has_rows:
            self._empty_state(ef, S("no_attendance_recorded"))
        else:
            cols = ("ID",S("student_name"),S("date"),S("status"),S("check_in"),S("check_out"))
            tree, vsb, hsb = self.tree(ef, cols)
            tree.pack(side="left",fill="both",expand=True); vsb.pack(side="right",fill="y"); hsb.pack(side="bottom",fill="x")

            def refresh_rows(*_args):
                q = sv.get().strip()
                like = "%" + q + "%"
                sql = """SELECT a.id, s.name, a.date, a.status, a.check_in, a.check_out
                    FROM daily_attendance a LEFT JOIN students s ON a.student_id=s.id"""
                params = ()
                if q:
                    sql += """ WHERE s.name LIKE ? OR COALESCE(s.admission_no,'') LIKE ?
                        OR COALESCE(s.phone,'') LIKE ? OR a.date LIKE ?"""
                    params = (like, like, like, like)
                sql += """ ORDER BY CASE WHEN LOWER(TRIM(a.status)) LIKE 'present%' THEN 0 ELSE 1 END,
                        a.date DESC, a.id DESC"""
                if not q:
                    sql += " LIMIT 50"
                conn = get_db(); c = conn.cursor()
                c.execute(sql, params)
                found = c.fetchall(); conn.close()
                for item in tree.get_children(): tree.delete(item)
                for r in found:
                    tree.insert("", "end", values=(r[0], r[1], r[2], r[3], r[4] or "", r[5] or ""))
                match_lbl.configure(text=S("no_attendance_match") if q and not found else "")

            sv.trace_add("write", refresh_rows)
            refresh_rows()

    def _attendance_day_view(self, date_str):
        S = self.tr
        win = tk.Toplevel(self.root); win.title(f"{S('attendance')} - {date_str}"); win.geometry("600x500"); win.configure(bg=self.THEME["bg"])
        self.label(win, f"{S('date')}: {date_str}", font=("Segoe UI",12,"bold"), fg=self.THEME["highlight"], bg=self.THEME["bg"]).pack(pady=10)
        conn = get_db(); c = conn.cursor()
        c.execute("""SELECT s.id, s.name, a.status, a.check_in, a.check_out
            FROM daily_attendance a JOIN students s ON a.student_id=s.id WHERE a.date=?
            ORDER BY CASE WHEN LOWER(TRIM(a.status)) LIKE 'present%' THEN 0 ELSE 1 END,
                     s.name COLLATE NOCASE""", (date_str,))
        rows = c.fetchall(); conn.close()
        if rows:
            ef = tk.Frame(win, bg=self.THEME["bg"]); ef.pack(fill="both",expand=True,padx=20,pady=5)
            tree, vsb, hsb = self.tree(ef, (S("name"),S("status"),S("check_in"),S("check_out")), [(r[1],r[2],r[3] or "",r[4] or "") for r in rows])
            tree.pack(side="left",fill="both",expand=True); vsb.pack(side="right",fill="y"); hsb.pack(side="bottom",fill="x")
        else: self._empty_state(win, S("no_attendance_recorded"))
        bf = tk.Frame(win, bg=self.THEME["bg"]); bf.pack(fill="x", pady=10)
        self.button(bf, "+ "+S("mark_attendance"),
                    lambda: (win.destroy(), self._attendance_form(date_str)),
                    bg="#27ae60", font=("Segoe UI",10,"bold")).pack(side="left", padx=(100, 5), ipadx=10)
        self.button(bf, S("close"), win.destroy, bg="#e74c3c").pack(side="left", padx=5, ipadx=10)

    def _attendance_form(self, date_str=None):
        S = self.tr
        if not date_str: date_str = datetime.date.today().isoformat()
        win = tk.Toplevel(self.root); win.title(S("mark_attendance")); win.geometry("520x590"); win.configure(bg=self.THEME["bg"])
        fmain = tk.Frame(win, bg=self.THEME["bg"]); fmain.pack(fill="both",expand=True,padx=20,pady=10)
        date_var = tk.StringVar(value=date_str)
        date_lbl = self.label(fmain, f"{S('date')}: {date_str}", font=("Segoe UI",11,"bold"),
                              fg=self.THEME["highlight"], bg=self.THEME["bg"])
        date_lbl.pack(anchor="w")

        def set_date(value):
            iso = value.isoformat() if hasattr(value, "isoformat") else str(value)
            date_var.set(iso)
            date_lbl.configure(text=f"{S('date')}: {iso}")

        self.button(fmain, "Choose any date",
                    lambda: self.show_calendar_dialog(title="Select attendance date", on_select=set_date),
                    bg="#8e44ad", font=("Segoe UI",9,"bold")).pack(anchor="w", pady=(3, 0))
        self.label(fmain, S("student_name")+" *", bg=self.THEME["bg"]).pack(anchor="w",pady=(10,0))
        sv = tk.StringVar(); sentry = self.entry(fmain, textvariable=sv); sentry.pack(fill="x", pady=3)
        sres = tk.Listbox(fmain, height=4, font=("Segoe UI",10), activestyle="none",
                          bg=self.THEME["input"], fg=self.THEME["fg"], borderwidth=0,
                          highlightthickness=1, highlightbackground=self.THEME["accent"],
                          selectbackground=self.THEME["highlight"], selectforeground="white")
        sres.pack(fill="x", pady=(0,3))
        sres.insert("end", "Type a student name above to search...")
        conn = get_db(); c = conn.cursor()
        c.execute("SELECT id, name FROM students WHERE status='Active' ORDER BY name COLLATE NOCASE")
        students = c.fetchall(); conn.close()
        name_counts = {}
        for _sid, _name in students:
            _key = (_name or "").strip().casefold()
            name_counts[_key] = name_counts.get(_key, 0) + 1
        selected = {"id": None}
        def refresh_suggestions(*_):
            term = sv.get().strip().lower()
            selected["id"] = None
            sres.delete(0, "end")
            if not term:
                sres.insert("end", "Type a student name above to search...")
                return
            matches = [r for r in students
                       if term in (r[1] or "").lower()
                       or (term.isdigit() and str(r[0]) == term)]
            if not matches:
                sres.insert("end", "— no student found —")
            seen = {}
            for sid, name in matches[:8]:
                key = (name or "").strip().casefold()
                seen[key] = seen.get(key, 0) + 1
                label = name
                if name_counts.get(key, 0) > 1:
                    label = f"{name} {chr(ord('A') + seen[key] - 1)}"
                sres.insert("end", f"{sid}: {label}")
        sv.trace_add("write", refresh_suggestions)
        def choose(_evt=None):
            sel = sres.curselection()
            if not sel: return
            text = sres.get(sel[0])
            if ":" not in text or text.startswith("—"): return
            sid_txt, name = text.split(":", 1)
            try: selected["id"] = int(sid_txt)
            except ValueError: return
            sv.set(name.strip()); sres.delete(0, "end")
        sres.bind("<<ListboxSelect>>", choose)
        sentry.bind("<Return>", choose)
        sentry.focus_set()
        self.label(fmain, S("course"), bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        cv = tk.StringVar(); ccb = ttk.Combobox(fmain, textvariable=cv, font=("Segoe UI",10), state="normal"); ccb.pack(fill="x", pady=3)
        conn = get_db(); c = conn.cursor()
        c.execute("SELECT id, name FROM courses WHERE active=1 AND COALESCE(deleted,0)=0")
        courses = c.fetchall(); conn.close()
        ccb["values"] = [f"{r[0]}:{r[1]}" for r in courses]
        self.attach_combo_suggestions(ccb, suggest_courses)
        self.label(fmain, S("status"), bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        stv = tk.StringVar(value="Present")
        stcb = ttk.Combobox(fmain, textvariable=stv, values=ATTENDANCE_STATUS, font=("Segoe UI",10), state="normal"); stcb.pack(fill="x", pady=3)
        self.label(fmain, S("check_in")+" (HH:MM — click to pick)", bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        civ = tk.StringVar(value=datetime.datetime.now().strftime("%H:%M"))
        cie = self.time_entry(fmain, variable=civ); cie.pack(fill="x", pady=3)
        self.label(fmain, S("check_out")+" (HH:MM — click to pick)", bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        cov = tk.StringVar()
        coe = self.time_entry(fmain, variable=cov); coe.pack(fill="x", pady=3)
        def save():
            try:
                sid = selected["id"]
                if sid is None:
                    typed = sv.get().strip()
                    if not typed:
                        messagebox.showwarning(S("warning"), S("select_student"), parent=win); return
                    exact = [r for r in students if (r[1] or "").strip().lower() == typed.lower()]
                    if typed.isdigit():
                        exact = exact or [r for r in students if r[0] == int(typed)]
                    if not exact:
                        messagebox.showwarning(S("warning"), S("select_student"), parent=win); return
                    sid = exact[0][0]
                sid = int(sid)
                c_val = cv.get(); cid = int(c_val.split(":")[0]) if c_val else None
                status = stv.get(); ci = civ.get().strip() or None; co = cov.get().strip() or None
                conn = get_db(); c = conn.cursor()
                chosen_date = date_var.get()
                c.execute("SELECT id FROM daily_attendance WHERE student_id=? AND date=?", (sid, chosen_date))
                existing = c.fetchone()
                if existing:
                    c.execute("UPDATE daily_attendance SET course_id=?,status=?,check_in=?,check_out=? WHERE id=?",(cid, status, ci, co, existing[0]))
                else:
                    c.execute("INSERT INTO daily_attendance(student_id,course_id,date,status,check_in,check_out) VALUES(?,?,?,?,?,?)",(sid, cid, chosen_date, status, ci, co))
                conn.commit(); conn.close()
                self.audit("Marked attendance", f"Student {sid} - {status}"); win.destroy(); self.show_attendance()
            except Exception as ex: messagebox.showerror(S("error"), str(ex), parent=win)
        bf = tk.Frame(win, bg=self.THEME["bg"]); bf.pack(fill="x",padx=20,pady=10)
        self.button(bf, S("save"), save, font=("Segoe UI",11,"bold"), bg="#27ae60").pack(side="right",padx=5,ipadx=20,ipady=5)
        self.button(bf, S("cancel"), win.destroy, bg="#e74c3c").pack(side="right",padx=5,ipadx=20,ipady=5)

    # --- PAYMENTS ---
    def show_payments(self):
        self.clear(); self.root.configure(bg=self.THEME["bg"]); self.sidebar("payment"); m = self.main_area()
        S = self.tr
        h = self.header(m, "Namaste Accounting — " + S("payments"))
        self.button(h, "+ "+S("add_payment"), self._payment_form, bg="#27ae60", font=("Segoe UI",10,"bold")).pack(side="right",padx=10,pady=8,ipadx=10)
        self.button(h, "Statement", lambda: self._section_statement("payments"), bg="#2980b9", font=("Segoe UI",9,"bold")).pack(side="right",padx=5,pady=8,ipadx=10)
        conn = get_db(); c = conn.cursor()
        today = datetime.date.today().isoformat()
        c.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE date=? AND status='Posted'", (today,)); today_total = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE status='Posted'"); total_paid = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(balance),0) FROM student_courses WHERE status='Active'"); outstanding = c.fetchone()[0]
        cf = tk.Frame(m, bg=self.THEME["bg"]); cf.pack(fill="x", padx=20, pady=10)
        for i, (lbl, val, color) in enumerate([
            ("Today's payments", f"Rs. {today_total:,.2f}", "#27ae60"),
            ("Total received", f"Rs. {total_paid:,.2f}", "#2980b9"),
            ("Outstanding fees", f"Rs. {outstanding:,.2f}", "#e67e22"),
        ]):
            self.card(cf, color, lbl, val).grid(row=0, column=i, padx=8, pady=5, sticky="nsew")
            cf.grid_columnconfigure(i, weight=1)
        try:
            c.execute("""SELECT p.id, p.date, s.name, c.name, p.amount, p.method, COALESCE(p.receipt_no,''),
                         COALESCE(p.invoice_no,''), COALESCE(p.credit_after,0), COALESCE(p.status,'Posted'),
                         COALESCE(p.custom_bill_no,'')
                FROM payments p LEFT JOIN students s ON p.student_id=s.id
                LEFT JOIN courses c ON p.course_id=c.id
                ORDER BY p.date DESC, p.id DESC LIMIT 500""")
        except Exception:
            c.execute("""SELECT p.id, p.date, s.name, c.name, p.amount, p.method, COALESCE(p.receipt_no,''),
                         COALESCE(p.invoice_no,''), COALESCE(p.credit_after,0), COALESCE(p.status,'Posted')
                FROM payments p LEFT JOIN students s ON p.student_id=s.id
                LEFT JOIN courses c ON p.course_id=c.id
                ORDER BY p.date DESC, p.id DESC LIMIT 500""")
        rows = c.fetchall(); conn.close()
        # Display-only cleanup of legacy numbers; stored keys/links stay intact.
        rows = [(r[0], r[1], r[2], r[3], r[4], r[5],
                 display_number(r[6]), display_number(r[7]), r[8], r[9], (r[10] if len(r) > 10 else ""))
                for r in rows]
        ef = tk.Frame(m, bg=self.THEME["bg"]); ef.pack(fill="both",expand=True,padx=20,pady=10)
        tree = None
        if rows:
            tree, vsb, hsb = self.tree(ef, ("ID",S("date"),S("student_name"),S("course_name"),S("amount"),S("method"),"Receipt No.","Invoice No.","Credit","Status","Custom bill no"), rows)
            tree.pack(side="left",fill="both",expand=True); vsb.pack(side="right",fill="y"); hsb.pack(side="bottom",fill="x")
        else:
            self._empty_state(ef, S("no_payments_recorded"))
        bf = tk.Frame(m, bg=self.THEME["bg"]); bf.pack(fill="x",padx=20,pady=5)
        def view_receipt():
            if tree is None:
                return
            sel = tree.selection()
            if not sel:
                return
            pid = int(tree.item(sel[0], "values")[0])
            try:
                receipt = get_receipt_for_payment(pid)
                if not receipt:
                    receipt = render_receipt(pid)
                self._show_receipt(receipt, payment_id=pid)
            except Exception as ex:
                messagebox.showerror(S("error"), str(ex))
        def delete_payment_ui():
            if tree is None:
                return
            sel = tree.selection()
            if not sel:
                messagebox.showinfo(S("payments"), "Select a payment first.", parent=self.root)
                return
            vals = tree.item(sel[0], "values")
            pid = int(vals[0])
            label = f"payment #{pid} of Rs. {vals[4]}"
            if not messagebox.askyesno(
                S("confirm"),
                f"Delete {label}?\n\nThe amount will be removed from the student balance and any linked invoice will be updated. This cannot be undone.",
                parent=self.root,
            ):
                return
            try:
                result = delete_payment(pid, user=self.user["username"] if self.user else "system")
                self.audit("Deleted payment", f"#{pid} Rs.{result.get('amount')}")
                self.show_payments()
            except Exception as ex:
                messagebox.showerror(S("error"), str(ex), parent=self.root)
        self.button(bf, "View Receipt", view_receipt, bg="#2980b9").pack(side="left",padx=5,ipadx=10)
        self.button(bf, "Delete Payment", delete_payment_ui, bg="#e74c3c").pack(side="left",padx=5,ipadx=10)
        self.button(bf, S("refresh"), self.show_payments).pack(side="right",padx=5,ipadx=10)
        if tree is not None:
            tree.bind("<Double-1>", lambda e: view_receipt())

    def _student_search_dialog(self, parent, on_select):
        S = self.tr
        win = tk.Toplevel(parent)
        win.title("Search Student")
        win.geometry("840x520"); win.configure(bg=self.THEME["bg"])
        top = tk.Frame(win, bg=self.THEME["bg"]); top.pack(fill="x", padx=16, pady=10)
        qv = tk.StringVar()
        self.entry(top, textvariable=qv, font=("Segoe UI", 12)).pack(fill="x", ipady=6)
        top.children["!entry"].focus() if False else None
        ef = tk.Frame(win, bg=self.THEME["bg"]); ef.pack(fill="both", expand=True, padx=16, pady=6)
        tree, vsb, hsb = self.tree(ef, ("Admission", S("name"), S("phone"), S("father_name"), S("status")), ())
        tree.pack(side="left", fill="both", expand=True); vsb.pack(side="right", fill="y"); hsb.pack(side="bottom", fill="x")
        matched = []
        def load(query=""):
            tree.delete(*tree.get_children())
            matched.clear()
            conn = get_db(); c = conn.cursor()
            if query.strip():
                like = f"%{query.strip()}%"
                c.execute("""SELECT id, admission_no, name, phone, father_name, status
                             FROM students
                             WHERE name LIKE ? OR admission_no LIKE ? OR phone LIKE ? OR father_name LIKE ?
                             ORDER BY name, admission_no LIMIT 1000""", (like, like, like, like))
            else:
                c.execute("""SELECT id, admission_no, name, phone, father_name, status
                             FROM students ORDER BY name, admission_no LIMIT 1000""")
            for row in c.fetchall():
                matched.append(row)
                tree.insert("", "end", values=(row[1], row[2], row[3] or "", row[4] or "", row[5] or ""))
            conn.close()
        def pick(*args):
            sel = tree.selection()
            if not sel:
                return
            values = tree.item(sel[0], "values")
            for row in matched:
                if row[1] == values[0] and row[2] == values[1]:
                    on_select(row)
                    break
            win.destroy()
        tree.bind("<Double-1>", pick)
        def qvar(*args):
            load(qv.get())
        qv.trace("w", qvar)
        load()
        self.button(win, "Select", pick, bg="#27ae60").pack(pady=8, ipadx=16)
        return win

    def _payment_form(self, student_id=None):
        S = self.tr
        win = tk.Toplevel(self.root); win.title(S("add_payment")); win.geometry("520x540"); win.configure(bg=self.THEME["bg"])
        fmain = tk.Frame(win, bg=self.THEME["bg"]); fmain.pack(fill="both",expand=True,padx=20,pady=10)
        self.label(fmain, S("student_name")+" *", bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        sv = tk.StringVar(); scb = ttk.Combobox(fmain, textvariable=sv, font=("Segoe UI",10), state="normal"); scb.pack(fill="x", pady=3)
        self.button(fmain, "Search student", lambda: self._student_search_dialog(win, lambda r: sv.set(f"{r[0]}:{r[2]} ({r[1]}) — {r[3]}")), bg="#2980b9").pack(anchor="e", pady=2)
        conn = get_db(); c = conn.cursor()
        c.execute("SELECT id, name, admission_no, phone FROM students WHERE status='Active' ORDER BY name, admission_no"); students = c.fetchall(); conn.close()
        scb["values"] = [f"{r[0]}:{r[1]} ({r[2]}) — {r[3]}" for r in students]
        self.attach_combo_suggestions(scb, lambda q: suggest_students(q, active_only=True))
        self.label(fmain, S("course")+" / enrollment", bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        cv = tk.StringVar(); ccb = ttk.Combobox(fmain, textvariable=cv, font=("Segoe UI",10), state="normal"); ccb.pack(fill="x", pady=3)
        self.label(fmain, "Invoice number (optional) - link to an existing invoice", bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        inv = tk.StringVar()
        inv_entry = self.entry(fmain, textvariable=inv)
        inv_entry.pack(fill="x", pady=3)
        self.attach_entry_suggestions(inv_entry, suggest_invoice_numbers)
        default_issuer = (self.user.get("full_name") if self.user else "system")
        money = self._money_form_fields(fmain, issued_by_default=default_issuer)
        av = money["amount"]
        advance = money["advance"]
        tv, div, mv = money["tax"], money["discount"], money["method"]
        bill_no_var = money["bill_no"]
        issuer = money["issued_by"]
        balance_lbl = self.label(fmain, "", font=("Segoe UI",9), fg=self.THEME["accent"], bg=self.THEME["bg"])
        balance_lbl.pack(anchor="w", pady=5)
        credit_lbl = self.label(fmain, "Credit balance: Rs. 0.00", font=("Segoe UI",9), fg="#8e44ad", bg=self.THEME["bg"])
        credit_lbl.pack(anchor="w", pady=(0,5))
        state = {"due": 0.0}
        idempotency_key = make_id("IDEM")
        def update_credit(*args):
            try:
                amount = D(av.get() or 0)
                credit = max(D(0), amount - D(state.get("due", 0)))
                credit_lbl.configure(text=f"Credit balance if overpaid: Rs. {credit:,.2f}")
            except Exception:
                pass
        def update_courses(*args):
            s_val = sv.get()
            if s_val and ":" in s_val:
                sid = int(s_val.split(":")[0])
                conn = get_db(); c = conn.cursor()
                c.execute("""SELECT sc.id, c.name, sc.total_fee, sc.deposit, sc.balance, sc.fee, sc.discount
                             FROM student_courses sc JOIN courses c ON sc.course_id=c.id
                             WHERE sc.student_id=? AND sc.status='Active' ORDER BY sc.id""", (sid,))
                scs = c.fetchall(); conn.close()
                ccb["values"] = [f"{r[0]}:{r[1]} (due Rs. {r[4]:,.2f})" for r in scs]
                if scs:
                    ccb.current(0)
                    state["due"] = float(sum(r[4] for r in scs))
                    balance_lbl.configure(text=(
                        f"Package fee Rs. {sum(r[5] for r in scs):,.2f} | "
                        f"Discount Rs. {sum(r[6] for r in scs):,.2f} | "
                        f"Final Rs. {sum(r[2] for r in scs):,.2f} | "
                        f"Advance paid Rs. {sum(r[3] for r in scs):,.2f} | "
                        f"Balance Rs. {sum(r[4] for r in scs):,.2f}"))
                    if not av.get():
                        av.set(f"{state['due']:.2f}")
                else:
                    state["due"] = 0.0
                    balance_lbl.configure(text="No active enrollment. Payment will be posted as credit.")
                update_credit()
            else:
                ccb["values"] = []
                state["due"] = 0.0
                update_credit()
        av.trace("w", update_credit)
        sv.trace("w", update_courses)
        if student_id is not None:
            for row in students:
                if int(row[0]) == int(student_id):
                    sv.set(f"{row[0]}:{row[1]} ({row[2]}) — {row[3]}")
                    break
        def save():
            try:
                s_val = sv.get()
                if not s_val: messagebox.showwarning(S("warning"), S("select_student"), parent=win); return
                sid = int(s_val.split(":")[0])
                c_val = cv.get(); enrollment_id = int(c_val.split(":")[0]) if c_val else None
                total = compute_total(D(av.get() or 0), D(tv.get() or 0),
                                      D(div.get() or 0))
                if total <= 0:
                    messagebox.showwarning(S("warning"), S("enter_valid_amount"), parent=win)
                    return
                amt = min(max(D(advance.get() or 0), D(0)), total)
                if amt <= 0:
                    messagebox.showwarning(S("warning"), S("enter_valid_amount"), parent=win)
                    return
                issued_by = issuer.get().strip() or default_issuer
                invoice_no = inv.get().strip() or make_id("INV")
                custom_bill_no = clean_custom_bill_no(bill_no_var.get())
                package_name = money["package_name"]()
                conn = get_db()
                billing_id = None
                try:
                    existing = conn.execute(
                        "SELECT id FROM billing WHERE invoice_no=?", (invoice_no,)
                    ).fetchone()
                    if not existing:
                        cur = conn.execute(
                            """INSERT INTO billing(invoice_no,student_id,amount,discount,tax,total,paid,due,method,date,notes,status,issued_by,custom_bill_no,advance_amount,package_name)
                               VALUES(?,?,?,?,?,?,0,?,?,?,?,'Issued',?,?,?,?)""",
                            (invoice_no, sid, float(D(av.get() or 0)), float(D(div.get() or 0)),
                             float(D(tv.get() or 0)), float(total), float(total), mv.get(),
                             datetime.date.today().isoformat(), "", issued_by, custom_bill_no,
                             float(amt), package_name))
                        billing_id = cur.lastrowid
                    conn.commit()
                finally:
                    conn.close()
                result = record_payment(
                    sid, amt, method=mv.get(),
                    notes=f"Payment for {invoice_no}", invoice_no=invoice_no,
                    custom_bill_no=custom_bill_no,
                    enrollment_id=enrollment_id, idempotency_key=idempotency_key,
                    user=issued_by,
                )
                if billing_id:
                    try:
                        render_invoice(billing_id)
                    except Exception:
                        pass
                self.audit("Recorded payment", f"Student {sid}, Amount {amt}, Receipt {display_number(result.get('receipt_no'))}")
                self._announce_receipt(result)
                receipt = None
                try:
                    receipt = render_receipt(result["id"])
                except Exception as receipt_error:
                    messagebox.showwarning("Receipt", f"Payment saved, but the receipt could not be generated:\n{receipt_error}", parent=win)
                win.destroy(); self.show_payments()
                if receipt:
                    self._show_receipt(receipt)
            except Exception as ex:
                messagebox.showerror(S("error"), str(ex), parent=win)
        bf = tk.Frame(win, bg=self.THEME["bg"]); bf.pack(fill="x",padx=20,pady=10)
        self.button(bf, S("save"), save, font=("Segoe UI",11,"bold"), bg="#27ae60").pack(side="right",padx=5,ipadx=20,ipady=5)
        self.button(bf, S("cancel"), win.destroy, bg="#e74c3c").pack(side="right",padx=5,ipadx=20,ipady=5)

    def _show_receipt(self, receipt, payment_id=None):
        """Show a receipt from either a rendered dict or a receipts table row.

        ``render_receipt`` returns ``png``/``pdf`` keys, while
        ``get_receipt_for_payment`` returns the stored ``file_path``/``pdf_path``
        columns. Accept both shapes and regenerate the files when they are
        missing so double-clicking a payment never fails.
        """
        if not isinstance(receipt, dict):
            messagebox.showerror("Receipt", "Receipt information is unavailable.", parent=self.root)
            return
        receipt = dict(receipt)
        png_path = receipt.get("png") or receipt.get("file_path") or ""
        pdf_path = receipt.get("pdf") or receipt.get("pdf_path") or ""
        pid = payment_id or receipt.get("payment_id")
        if (not png_path or not os.path.exists(png_path)) and pid:
            try:
                fresh = render_receipt(pid)
                receipt.update(fresh)
                png_path = receipt.get("png") or png_path
                pdf_path = receipt.get("pdf") or pdf_path
            except Exception:
                pass
        receipt_no = receipt.get("receipt_no") or (f"#{pid}" if pid else "")
        receipt_label = display_label("Receipt", receipt_no, receipt.get("student_name"))
        win = tk.Toplevel(self.root)
        win.title(receipt_label)
        win.geometry("700x900"); win.configure(bg=self.THEME["bg"])
        shown = False
        if HAS_PIL and png_path and os.path.exists(png_path):
            try:
                img = Image.open(png_path).convert("RGB")
                img.thumbnail((650, 760))
                photo = ImageTk.PhotoImage(img)
                lbl = tk.Label(win, image=photo, bg=self.THEME["bg"])
                lbl.image = photo
                lbl.pack(pady=10)
                shown = True
            except Exception as exc:
                self.label(win, f"Receipt image unavailable: {exc}", bg=self.THEME["bg"]).pack(pady=20)
        if not shown:
            self.label(win, "Receipt image is not available yet. Record the payment again or use Open Image after it is generated.",
                       bg=self.THEME["bg"], wraplength=620).pack(pady=20)
        bf = tk.Frame(win, bg=self.THEME["bg"]); bf.pack(fill="x", padx=20, pady=10)
        def open_png():
            if not png_path or not os.path.exists(png_path):
                messagebox.showinfo("Receipt", "Receipt image is not available.", parent=win); return
            try: os.startfile(png_path)
            except Exception as ex: messagebox.showerror("Receipt", str(ex), parent=win)
        def open_pdf():
            if not pdf_path or not os.path.exists(pdf_path):
                messagebox.showinfo("Receipt", "Receipt PDF is not available.", parent=win); return
            self._view_pdf(pdf_path, receipt_label)
        def print_receipt():
            path = pdf_path if pdf_path and os.path.exists(pdf_path) else png_path
            if not path or not os.path.exists(path):
                messagebox.showinfo("Receipt", "Receipt file is not available.", parent=win); return
            try: os.startfile(path, "print")
            except Exception as ex: messagebox.showerror("Print", str(ex), parent=win)
        self.button(bf, "Open Image", open_png, bg="#2980b9").pack(side="left", padx=5, ipadx=10)
        if pdf_path and os.path.exists(pdf_path):
            self.button(bf, "Open PDF", open_pdf, bg="#8e44ad").pack(side="left", padx=5, ipadx=10)
        self.button(bf, "Print", print_receipt, bg="#e67e22").pack(side="left", padx=5, ipadx=10)
        self.button(bf, "Close", win.destroy).pack(side="right", padx=5, ipadx=10)

    # --- BILLING ---
    def show_billing(self):
        self.clear(); self.root.configure(bg=self.THEME["bg"]); self.sidebar("billing"); m = self.main_area()
        S = self.tr
        h = self.header(m, S("billing"))
        self.button(h, "+ "+S("generate_invoice"), self._billing_form, bg="#27ae60", font=("Segoe UI",10,"bold")).pack(side="right",padx=10,pady=8,ipadx=10)
        self.button(h, "Statement", lambda: self._section_statement("billing"), bg="#2980b9", font=("Segoe UI",9,"bold")).pack(side="right",padx=5,pady=8,ipadx=10)
        conn = get_db(); c = conn.cursor()
        try:
            c.execute("""SELECT b.id, b.invoice_no, s.name, b.date, b.total, b.paid, b.due, b.method,
                         COALESCE(b.status,'Issued'), MAX(0, COALESCE(b.paid,0)-COALESCE(b.total,0)) AS credit,
                         COALESCE(b.custom_bill_no,'')
                FROM billing b LEFT JOIN students s ON b.student_id=s.id ORDER BY b.date DESC LIMIT 200""")
        except Exception:
            c.execute("""SELECT b.id, b.invoice_no, s.name, b.date, b.total, b.paid, b.due, b.method,
                         COALESCE(b.status,'Issued'), MAX(0, COALESCE(b.paid,0)-COALESCE(b.total,0)) AS credit
                FROM billing b LEFT JOIN students s ON b.student_id=s.id ORDER BY b.date DESC LIMIT 200""")
        rows = c.fetchall(); conn.close()
        rows = [(r[0], display_number(r[1]), r[2], r[3], r[4], r[5], r[6], r[7],
                 invoice_status_text(r[8], r[3], r[6], r[5]), r[9], (r[10] if len(r) > 10 else ""))
                for r in rows]
        ef = tk.Frame(m, bg=self.THEME["bg"]); ef.pack(fill="both",expand=True,padx=20,pady=10)
        tree = None
        if rows:
            tree, vsb, hsb = self.tree(ef, ("ID",S("invoice_no"),S("student_name"),S("date"),S("total"),S("paid"),S("due"),"Credit",S("method"),S("status"),"Custom bill no"), rows)
            tree.pack(side="left",fill="both",expand=True); vsb.pack(side="right",fill="y"); hsb.pack(side="bottom",fill="x")
        else: self._empty_state(ef, S("no_billing_records"))
        bf = tk.Frame(m, bg=self.THEME["bg"]); bf.pack(fill="x",padx=20,pady=5)
        def print_inv():
            if tree is None:
                return
            sel = tree.selection()
            if sel: self._print_invoice(int(tree.item(sel[0],"values")[0]))
        def record_invoice_payment():
            if tree is None:
                return
            sel = tree.selection()
            if sel:
                self._invoice_payment(int(tree.item(sel[0],"values")[0]))
        def selected_invoice_id():
            if tree is None or not tree.selection():
                return None
            return int(tree.item(tree.selection()[0], "values")[0])
        def open_invoice_file():
            bid = selected_invoice_id()
            if bid is None:
                messagebox.showinfo(S("billing"), "Select an invoice first.", parent=self.root)
                return
            try:
                files = get_invoice_files(bid)
                pdf_path = (files or {}).get("pdf")
                png_path = (files or {}).get("png")
                if pdf_path and os.path.exists(pdf_path):
                    self._view_pdf(pdf_path, f"Invoice {bid}")
                elif png_path and os.path.exists(png_path):
                    os.startfile(png_path)
                else:
                    messagebox.showinfo("Invoice", "Invoice file is still being prepared.", parent=self.root)
            except Exception as ex:
                messagebox.showerror(S("error"), str(ex), parent=self.root)
        def open_invoice_folder():
            try:
                os.makedirs(INVOICE_DIR, exist_ok=True)
                os.startfile(INVOICE_DIR)
            except Exception as ex:
                messagebox.showerror(S("error"), str(ex), parent=self.root)
        def delete_invoice_ui():
            bid = selected_invoice_id()
            if bid is None:
                messagebox.showinfo(S("billing"), "Select an invoice first.", parent=self.root)
                return
            vals = tree.item(tree.selection()[0], "values")
            if not messagebox.askyesno(
                S("confirm"),
                f"Delete invoice {vals[1]} for {vals[2]}?\n\nLinked payments for this invoice will also be deleted and student balances restored. This cannot be undone.",
                parent=self.root,
            ):
                return
            try:
                result = delete_invoice(bid, delete_payments=True, user=self.user["username"] if self.user else "system")
                self.audit("Deleted invoice", f"{result.get('invoice_no')} ({result.get('payments_deleted')} payments)")
                self.show_billing()
            except Exception as ex:
                messagebox.showerror(S("error"), str(ex), parent=self.root)
        self.button(bf, S("print"), print_inv).pack(side="left",padx=5,ipadx=10)
        self.button(bf, "Open Invoice", open_invoice_file, bg="#2980b9").pack(side="left",padx=5,ipadx=10)
        self.button(bf, "Record Payment", record_invoice_payment, bg="#27ae60").pack(side="left",padx=5,ipadx=10)
        self.button(bf, "Delete Invoice", delete_invoice_ui, bg="#e74c3c").pack(side="left",padx=5,ipadx=10)
        self.button(bf, "Invoice Folder", open_invoice_folder, bg="#8e44ad").pack(side="left",padx=5,ipadx=10)
        self.button(bf, S("refresh"), self.show_billing).pack(side="right",padx=5,ipadx=10)
        def show_invoice_receipt():
            if tree is None or not tree.selection():
                return
            invoice_id = int(tree.item(tree.selection()[0], "values")[0])
            conn = get_db()
            try:
                bill = conn.execute("SELECT invoice_no FROM billing WHERE id=?", (invoice_id,)).fetchone()
                pay = conn.execute("SELECT id FROM payments WHERE invoice_no=? AND status='Posted' ORDER BY id DESC LIMIT 1", (bill["invoice_no"],)).fetchone() if bill else None
            finally:
                conn.close()
            if pay:
                try:
                    receipt = get_receipt_for_payment(pay["id"]) or render_receipt(pay["id"])
                    self._show_receipt(receipt, payment_id=pay["id"])
                except Exception as ex:
                    messagebox.showerror(S("error"), str(ex))
            else:
                self._print_invoice(invoice_id)
        if tree is not None:
            tree.bind("<Double-1>", lambda e: show_invoice_receipt())

    def _invoice_payment(self, billing_id):
        S = self.tr
        conn = get_db()
        try:
            bill = conn.execute("SELECT * FROM billing WHERE id=?", (billing_id,)).fetchone()
        finally:
            conn.close()
        if not bill:
            messagebox.showerror(S("error"), S("no_records")); return
        win = tk.Toplevel(self.root); win.title(f"Payment for {display_number(bill['invoice_no'])}"); win.geometry("440x380")
        win.configure(bg=self.THEME["bg"])
        frm = tk.Frame(win, bg=self.THEME["bg"]); frm.pack(fill="both", expand=True, padx=20, pady=10)
        self.label(frm, f"Invoice {display_number(bill['invoice_no'])} | Total Rs. {bill['total']:,.2f} | Paid Rs. {bill['paid']:,.2f} | Due Rs. {bill['due']:,.2f}",
                   bg=self.THEME["bg"]).pack(anchor="w", pady=5)
        self.label(frm, "Amount (Rs.)", bg=self.THEME["bg"]).pack(anchor="w", pady=(10,0))
        av = tk.StringVar(value=f"{bill['due']:.2f}")
        self.entry(frm, textvariable=av).pack(fill="x", pady=3)
        credit_lbl = self.label(frm, "", font=("Segoe UI",9), fg="#8e44ad", bg=self.THEME["bg"])
        credit_lbl.pack(anchor="w", pady=3)
        def update_credit(*args):
            try:
                paid_now = D(av.get() or 0)
                new_paid = D(bill["paid"] or 0) + paid_now
                new_due = compute_due(bill["total"], new_paid)
                credit = compute_credit(bill["total"], new_paid)
                credit_lbl.configure(
                    text=f"After payment: Paid Rs. {new_paid:,.2f} | Due Rs. {new_due:,.2f} | Credit Rs. {credit:,.2f}"
                )
            except Exception:
                pass
        av.trace("w", update_credit)
        update_credit()
        self.label(frm, "CUSTOM BILL NO (OPTIONAL)", bg=self.THEME["bg"]).pack(anchor="w", pady=(10,0))
        bill_no_var = tk.StringVar(value=str(bill["custom_bill_no"] if "custom_bill_no" in bill.keys() else "") or "")
        bill_no_entry = self.entry(frm, textvariable=bill_no_var)
        bill_no_entry.pack(fill="x", pady=3)
        attach_text_limit(bill_no_entry, win, 40)
        self.label(frm, S("method"), bg=self.THEME["bg"]).pack(anchor="w", pady=(10,0))
        mv = tk.StringVar(value=bill["method"] or "Cash")
        ttk.Combobox(frm, textvariable=mv, values=PAYMENT_METHODS, state="normal").pack(fill="x", pady=3)
        idem = make_id("IDEM")
        def save():
            try:
                amount = D(av.get() or 0)
                if amount <= 0:
                    messagebox.showwarning(S("warning"), S("enter_valid_amount"), parent=win); return
                result = record_payment(
                    bill["student_id"], amount, method=mv.get(),
                    notes=f"Payment for {bill['invoice_no']}", invoice_no=bill["invoice_no"],
                    custom_bill_no=clean_custom_bill_no(bill_no_var.get()),
                    idempotency_key=idem, user=self.user["username"] if self.user else "system",
                )
                receipt = None
                try:
                    receipt = render_receipt(result["id"])
                except Exception as ex:
                    messagebox.showwarning("Receipt", str(ex), parent=win)
                try:
                    render_invoice(billing_id)
                except Exception:
                    pass
                self.audit("Invoice payment", f"{display_number(bill['invoice_no'])} Rs.{amount}")
                win.destroy(); self.show_billing()
                if receipt:
                    self._show_receipt(receipt)
            except Exception as ex:
                messagebox.showerror(S("error"), str(ex), parent=win)
        bf = tk.Frame(win, bg=self.THEME["bg"]); bf.pack(fill="x", padx=20, pady=10)
        self.button(bf, S("save"), save, bg="#27ae60", font=("Segoe UI",11,"bold")).pack(side="right", padx=5, ipadx=20, ipady=5)
        self.button(bf, S("cancel"), win.destroy, bg="#e74c3c").pack(side="right", padx=5, ipadx=20, ipady=5)

    def _billing_form(self):
        S = self.tr
        win = tk.Toplevel(self.root); win.title(S("generate_invoice")); win.geometry("560x740"); win.configure(bg=self.THEME["bg"])
        logo_lbl = _try_load_logo(win, 48, self.THEME["bg"])
        if logo_lbl: logo_lbl.pack(pady=(10,0))
        fmain = tk.Frame(win, bg=self.THEME["bg"]); fmain.pack(fill="both",expand=True,padx=20,pady=10)
        self.label(fmain, S("student_name")+" *", bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        sv = tk.StringVar(); scb = ttk.Combobox(fmain, textvariable=sv, font=("Segoe UI",10), state="normal"); scb.pack(fill="x", pady=3)
        self.button(fmain, "Search student", lambda: self._student_search_dialog(win, lambda r: sv.set(f"{r[0]}:{r[2]} ({r[1]}) — {r[3]}")), bg="#2980b9").pack(anchor="e", pady=2)
        conn = get_db(); c = conn.cursor()
        c.execute("SELECT id, name, admission_no, phone FROM students WHERE status='Active' ORDER BY name, admission_no"); students = c.fetchall(); conn.close()
        scb["values"] = [f"{r[0]}:{r[1]} ({r[2]}) — {r[3]}" for r in students]
        self.attach_combo_suggestions(scb, lambda q: suggest_students(q, active_only=True))
        default_issuer = (self.user.get("full_name") if self.user else "system")
        money = self._money_form_fields(fmain, issued_by_default=default_issuer)
        av, tv, div, pv = (money["amount"], money["tax"],
                           money["discount"], money["advance"])
        mv = money["method"]
        bill_no_var = money["bill_no"]
        issuer = money["issued_by"]
        total_lbl = money["total_label"]
        idempotency_key = make_id("IDEM")
        def save():
            try:
                s_val = sv.get()
                if not s_val: messagebox.showwarning(S("warning"), S("select_student"), parent=win); return
                sid = int(s_val.split(":")[0]); inv_no = make_id("INV")
                amt = D(av.get() or 0); additional = D(tv.get() or 0)
                discount = D(div.get() or 0)
                total = compute_total(amt, additional, discount)
                paid = min(max(D(pv.get() or 0), D(0)), total)
                if total <= 0: messagebox.showwarning(S("warning"), S("enter_valid_amount"), parent=win); return
                method = mv.get()
                package_name = money["package_name"]()
                issued_by = issuer.get().strip() or default_issuer
                custom_bill_no = clean_custom_bill_no(bill_no_var.get())
                conn = get_db()
                billing_id = None
                try:
                    if not custom_bill_no:
                        try:
                            srow = conn.execute("SELECT custom_bill_no FROM students WHERE id=?", (sid,)).fetchone()
                            if srow and "custom_bill_no" in srow.keys():
                                custom_bill_no = clean_custom_bill_no(srow["custom_bill_no"] or "")
                        except Exception:
                            pass
                    cur = conn.execute(
                        """INSERT INTO billing(invoice_no,student_id,amount,discount,tax,total,paid,due,method,date,notes,status,issued_by,custom_bill_no,advance_amount,package_name)
                           VALUES(?,?,?,?,?,?,0,?,?,?,?,'Issued',?,?,?,?)""",
                        (inv_no, sid, float(amt), float(discount), float(additional), float(total),
                         float(total), method, datetime.date.today().isoformat(), "",
                         issued_by, custom_bill_no,
                         float(paid), package_name),
                    )
                    billing_id = cur.lastrowid
                    conn.commit()
                finally:
                    conn.close()
                receipt = None
                if paid > 0:
                    result = record_payment(
                        sid, paid, method=method, notes=f"Advance / payment for {inv_no}",
                        invoice_no=inv_no, custom_bill_no=custom_bill_no,
                        idempotency_key=idempotency_key, user=issued_by,
                    )
                    try:
                        receipt = render_receipt(result["id"])
                    except Exception as receipt_error:
                        messagebox.showwarning("Receipt", f"Invoice saved, but receipt generation failed:\n{receipt_error}", parent=win)
                    self._announce_receipt(result)
                invoice_files = None
                if billing_id:
                    try:
                        invoice_files = render_invoice(billing_id)
                    except Exception as invoice_error:
                        messagebox.showwarning(
                            "Invoice",
                            f"Invoice saved, but the invoice document could not be generated:\n{invoice_error}",
                            parent=win,
                        )
                self.audit("Generated invoice", f"Invoice {inv_no}, total {total}, paid {paid}")
                win.destroy(); self.show_billing()
                if receipt:
                    self._show_receipt(receipt)
                else:
                    folder = (invoice_files or {}).get("folder", INVOICE_DIR)
                    messagebox.showinfo(
                        S("success"),
                        f"{S('invoice')} {inv_no} {S('generated')}\n\nSaved to:\n{folder}",
                        parent=self.root,
                    )
            except Exception as ex:
                messagebox.showerror(S("error"), str(ex), parent=win)
        bf = tk.Frame(win, bg=self.THEME["bg"]); bf.pack(fill="x",padx=20,pady=10)
        self.button(bf, S("save"), save, font=("Segoe UI",11,"bold"), bg="#27ae60").pack(side="right",padx=5,ipadx=20,ipady=5)
        self.button(bf, S("cancel"), win.destroy, bg="#e74c3c").pack(side="right",padx=5,ipadx=20,ipady=5)

    def _view_pdf(self, path, title=None):
        """Open a real PDF inside the software using the open-source PDFium engine.

        Invoices, receipts and statements stay readable without depending on an
        external PDF application. If the renderer is unavailable, the user gets
        a clear choice to open the original file instead of a silent failure.
        """
        if not path or not os.path.exists(path):
            messagebox.showinfo("PDF", "PDF file is not available yet.", parent=self.root)
            return
        if not (HAS_PDFIUM and HAS_PIL):
            if not messagebox.askyesno(
                    "PDF viewer",
                    "The embedded PDF renderer is not available in this build.\nOpen the PDF in the system viewer instead?",
                    parent=self.root):
                return
            try:
                os.startfile(path)
            except Exception as ex:
                messagebox.showerror("PDF", str(ex), parent=self.root)
            return
        try:
            doc = pdfium.PdfDocument(path)
            page_count = len(doc)
            if page_count < 1:
                raise ValueError("The PDF has no pages.")
        except Exception as ex:
            messagebox.showerror("PDF", f"Could not open this PDF:\n{ex}", parent=self.root)
            return

        win = tk.Toplevel(self.root)
        win.title(title or os.path.basename(path))
        win.geometry("920x820")
        win.configure(bg=self.THEME["bg"])
        state = {"page": 0, "zoom": 1.35, "doc": doc, "photo": None}

        def close_viewer():
            try:
                doc.close()
            except Exception:
                pass
            win.destroy()

        bar = tk.Frame(win, bg=self.THEME["bg"])
        bar.pack(fill="x", padx=10, pady=8)
        page_lbl = self.label(bar, "", font=("Segoe UI",10,"bold"), bg=self.THEME["bg"])
        page_lbl.pack(side="left", padx=(4, 10))
        prev_btn = self.button(bar, "◀ Prev", lambda: goto(-1), bg=self.THEME["card"], fg=self.THEME["fg"])
        prev_btn.pack(side="left", padx=2)
        next_btn = self.button(bar, "Next ▶", lambda: goto(1), bg=self.THEME["card"], fg=self.THEME["fg"])
        next_btn.pack(side="left", padx=2)
        self.button(bar, "−", lambda: zoom(-0.2), bg=self.THEME["card"], fg=self.THEME["fg"], width=3).pack(side="left", padx=2)
        self.button(bar, "+", lambda: zoom(0.2), bg=self.THEME["card"], fg=self.THEME["fg"], width=3).pack(side="left", padx=2)
        self.label(bar, "Zoom", bg=self.THEME["bg"]).pack(side="left", padx=(8, 2))
        self.button(bar, "Open externally", lambda: open_external(), bg="#2980b9").pack(side="right", padx=3)
        self.button(bar, "Print", lambda: print_pdf(), bg="#e67e22").pack(side="right", padx=3)
        self.button(bar, "Close", close_viewer, bg="#e74c3c").pack(side="right", padx=3)

        canvas = tk.Canvas(win, bg="#666666", highlightthickness=0)
        hsb = tk.Scrollbar(win, orient="horizontal", command=canvas.xview)
        vsb = tk.Scrollbar(win, orient="vertical", command=canvas.yview)
        canvas.configure(xscrollcommand=hsb.set, yscrollcommand=vsb.set)
        hsb.pack(side="bottom", fill="x")
        vsb.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)

        def render():
            try:
                page = doc[state["page"]]
                bitmap = page.render(scale=state["zoom"])
                image = bitmap.to_pil()
                page.close()
                photo = ImageTk.PhotoImage(image)
                canvas.delete("all")
                canvas.create_image(0, 0, anchor="nw", image=photo)
                canvas.image = photo
                state["photo"] = photo
                canvas.configure(scrollregion=(0, 0, image.width, image.height))
                canvas.xview_moveto(0)
                canvas.yview_moveto(0)
                page_lbl.configure(text=f"Page {state['page'] + 1} / {page_count}")
                prev_btn.configure(state="normal" if state["page"] > 0 else "disabled")
                next_btn.configure(state="normal" if state["page"] < page_count - 1 else "disabled")
            except Exception as ex:
                messagebox.showerror("PDF", f"Could not render this page:\n{ex}", parent=win)

        def goto(delta):
            target = state["page"] + delta
            if 0 <= target < page_count:
                state["page"] = target
                render()

        def zoom(delta):
            state["zoom"] = min(2.4, max(0.6, round(state["zoom"] + delta, 2)))
            render()

        def open_external():
            try:
                os.startfile(path)
            except Exception as ex:
                messagebox.showerror("PDF", str(ex), parent=win)

        def print_pdf():
            try:
                if os.name == "nt":
                    os.startfile(path, "print")
                else:
                    open_external()
            except Exception as ex:
                messagebox.showerror("Print", str(ex), parent=win)

        canvas.bind("<MouseWheel>", lambda e: canvas.yview_scroll(int(-1 * (e.delta / 120)), "units"))
        canvas.bind("<Control-MouseWheel>", lambda e: zoom(0.2 if e.delta > 0 else -0.2))
        win.bind("<Left>", lambda _e: goto(-1))
        win.bind("<Right>", lambda _e: goto(1))
        win.protocol("WM_DELETE_WINDOW", close_viewer)
        render()

    def _print_invoice(self, invoice_id):
        S = self.tr
        try:
            files = render_invoice(invoice_id)
            path = files.get("pdf") or files.get("png")
            self.audit("Printed invoice", display_number(files.get("invoice_no")))
            if not path or not os.path.exists(path):
                messagebox.showerror(S("error"), "Invoice file could not be created.", parent=self.root)
                return
            try:
                os.startfile(path, "print")
                messagebox.showinfo(S("success"), S("invoice_sent_to_print"), parent=self.root)
            except Exception:
                os.startfile(path)
        except Exception as ex:
            messagebox.showerror(S("error"), str(ex), parent=self.root)

    def _send_to_printer(self, text, doc_name):
        S = self.tr
        if HAS_WIN32PRINT:
            try:
                dc = win32ui.CreateDC()
                dc.CreatePrinterDC()
                dc.StartDoc(doc_name)
                dc.StartPage()
                font = win32ui.CreateFont({"name": "Consolas", "height": -16, "weight": 400})
                dc.SelectObject(font)
                y = 100
                for line in text.splitlines():
                    dc.TextOut(100, y, line)
                    y += 22
                dc.EndPage()
                dc.EndDoc()
                dc.DeleteDC()
                messagebox.showinfo(S("success"), S("invoice_sent_to_print"))
                return
            except Exception:
                pass
        try:
            txt_path = os.path.join(tempfile.gettempdir(), f"{doc_name}.txt")
            with open(txt_path, "w", encoding="utf-8") as f:
                f.write(text)
            os.startfile(txt_path, "print")
            messagebox.showinfo(S("success"), S("invoice_sent_to_print"))
        except Exception as ex:
            messagebox.showerror(S("error"), str(ex))

    # --- FINANCIAL REPORTS ---
    def _draw_bar_chart(self, parent, data, color="#27ae60", height=230, show_values=True):
        """Draw a responsive dependency-free bar chart, including negative values."""
        canvas = tk.Canvas(parent, bg=self.THEME["card"], highlightthickness=0, height=height)
        canvas.pack(fill="x", padx=10, pady=8)

        def render(event=None):
            canvas.delete("all")
            width = event.width if event is not None else canvas.winfo_width()
            if width < 120:
                width = 600
            if not data:
                canvas.create_text(width // 2, height // 2, text="No data available",
                                   fill=self.THEME["fg"], font=("Segoe UI", 11))
                return
            values = [float(v or 0) for _, v in data]
            max_val = max([0.0] + values)
            min_val = min([0.0] + values)
            span = max_val - min_val
            if span <= 0:
                span = 1.0
            left, right, top, bottom = 48, 14, 22, 42
            plot_w = max(40, width - left - right)
            plot_h = max(30, height - top - bottom)
            step = plot_w / max(1, len(values))
            bar_w = max(6, min(40, step * 0.62))
            zero_y = top + (max_val / span) * plot_h
            canvas.create_line(left, top, left, height - bottom, fill="#888888")
            canvas.create_line(left, zero_y, width - right, zero_y, fill="#888888")
            compact = len(values) > 8
            draw_values = step >= 36 and show_values
            for i, (label, value) in enumerate(data):
                value = float(value or 0)
                x = left + step * i + (step - bar_w) / 2
                y = top + ((max_val - value) / span) * plot_h
                fill = color if value >= 0 else "#e74c3c"
                if abs(y - zero_y) >= 1:
                    canvas.create_rectangle(x, min(y, zero_y), x + bar_w, max(y, zero_y),
                                            fill=fill, outline="")
                if draw_values:
                    label_y = y - 7 if value >= 0 else y + 12
                    canvas.create_text(x + bar_w / 2, label_y, text=f"{value:,.0f}",
                                       fill=self.THEME["fg"], font=("Segoe UI", 6))
                short = str(label).split()[0] if compact else str(label)
                canvas.create_text(x + bar_w / 2, height - bottom + 11, text=short,
                                   fill=self.THEME["fg"], font=("Segoe UI", 7))

        canvas.bind("<Configure>", render)
        canvas.after(60, render)
        return canvas

    def _draw_donut_chart(self, parent, collected, outstanding, masked=False):
        """Animated collection donut with legend (premium dashboard widget)."""
        accent = "#d9252a"
        good = "#27ae60"
        card = self.THEME["card"]
        fg = self.THEME["fg"]
        canvas = tk.Canvas(parent, bg=card, highlightthickness=0, width=190, height=170)
        canvas.pack(side="left", padx=(14, 0), pady=(8, 8))
        total = float(collected) + float(outstanding)
        pct = (float(collected) / total * 100) if total > 0 else 0.0

        size = 150
        pad = 20
        start = 90

        def draw(extent):
            canvas.delete("all")
            cx = cy = size / 2 + pad / 2
            r = size / 2 - 6
            box = (cx - r, cy - r, cx + r, cy + r)
            canvas.create_oval(box, outline=accent, width=18)
            if extent > 0.5:
                canvas.create_arc(box, start=start, extent=-extent, style="arc",
                                  outline=good, width=18)
            canvas.create_text(cx, cy - 6, text="•••" if masked else f"{pct:.0f}%", fill=fg,
                               font=("Segoe UI", 17, "bold"))
            canvas.create_text(cx, cy + 14, text="collected" if not masked else "hidden", fill=fg, font=("Segoe UI", 8))

        frames = 24
        step = (pct / 100 * 360) / frames

        def animate(i=0):
            try:
                if not canvas.winfo_exists():
                    return
                draw(i * step)
                if i < frames:
                    canvas.after(18, lambda: animate(i + 1))
            except Exception:
                pass

        animate()
        return canvas

    def show_revenue(self):
        self.clear(); self.root.configure(bg=self.THEME["bg"]); self.sidebar("revenue"); m = self.main_area()
        S = self.tr
        self.header(m, S("revenue") + " " + S("analytics"))
        today = datetime.date.today()
        ms = today.replace(day=1).isoformat()
        yr = today.replace(month=1, day=1).isoformat()
        prev_ys = today.replace(year=today.year - 1, month=1, day=1).isoformat()
        prev_ye = today.replace(year=today.year - 1, month=12, day=31).isoformat()
        conn = get_db(); c = conn.cursor()
        c.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE date=? AND status='Posted'", (today.isoformat(),)); dr = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE date>=? AND status='Posted'", (ms,)); mr = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE date>=? AND status='Posted'", (yr,)); yr_r = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE date>=? AND date<=? AND status='Posted'", (prev_ys, prev_ye)); pyr = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE status='Posted'"); lr = c.fetchone()[0]
        # Last 13 months of posted payments
        month_data = []
        cursor_date = today.replace(day=1)
        for _ in range(13):
            m_end = (cursor_date.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)
            c.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE date>=? AND date<? AND status='Posted'",
                      (cursor_date.isoformat(), m_end.isoformat()))
            month_data.append((cursor_date.strftime("%b %y"), c.fetchone()[0]))
            cursor_date = (cursor_date - datetime.timedelta(days=1)).replace(day=1)
        month_data.reverse()
        # Last 5 years
        year_data = []
        for i in range(4, -1, -1):
            y = today.year - i
            c.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE date>=? AND date<=? AND status='Posted'",
                      (datetime.date(y, 1, 1).isoformat(), datetime.date(y, 12, 31).isoformat()))
            year_data.append((str(y), c.fetchone()[0]))
        c.execute("""SELECT p.date, s.name, p.amount, p.method, COALESCE(p.receipt_no,'')
                     FROM payments p LEFT JOIN students s ON p.student_id=s.id
                     WHERE p.status='Posted' ORDER BY p.date DESC, p.id DESC LIMIT 50""")
        recent = c.fetchall()
        conn.close()
        cf = tk.Frame(m, bg=self.THEME["bg"]); cf.pack(fill="x", padx=20, pady=10)
        for i, (l, v) in enumerate([(S("today"), f"Rs. {dr:,.2f}"), (S("this_month"), f"Rs. {mr:,.2f}"),
                                    (S("this_year"), f"Rs. {yr_r:,.2f}"), (S("prev_year"), f"Rs. {pyr:,.2f}"),
                                    (S("lifetime_revenue"), f"Rs. {lr:,.2f}")]):
            self.card(cf, "#27ae60", l, v).grid(row=0, column=i, padx=6, pady=5, sticky="nsew")
            cf.grid_columnconfigure(i, weight=1)
        if lr == 0:
            self._empty_state(m, S("no_revenue_recorded"))
            return
        charts = tk.Frame(m, bg=self.THEME["bg"]); charts.pack(fill="both", expand=True, padx=20, pady=5)
        left = tk.LabelFrame(charts, text="Last 13 months", font=("Segoe UI", 10, "bold"),
                             fg=self.THEME["fg"], bg=self.THEME["card"], bd=0)
        left.pack(side="left", fill="both", expand=True, padx=(0, 8))
        self._draw_bar_chart(left, month_data, "#27ae60", height=230)
        right = tk.LabelFrame(charts, text="Last 5 years", font=("Segoe UI", 10, "bold"),
                              fg=self.THEME["fg"], bg=self.THEME["card"], bd=0)
        right.pack(side="left", fill="both", expand=True, padx=(8, 0))
        self._draw_bar_chart(right, year_data, "#2980b9", height=230)
        self.label(m, "Recent payments", font=("Segoe UI", 11, "bold")).pack(anchor="w", padx=20, pady=(8, 2))
        ef = tk.Frame(m, bg=self.THEME["bg"]); ef.pack(fill="both", expand=True, padx=20, pady=5)
        if recent:
            tree, vsb, hsb = self.tree(ef, ("Date", "Student", "Amount", "Method", "Receipt"), recent)
            tree.pack(side="left", fill="both", expand=True); vsb.pack(side="right", fill="y"); hsb.pack(side="bottom", fill="x")
        else:
            self._empty_state(ef, S("no_payments_recorded"))

    def show_expenses(self):
        self.clear(); self.root.configure(bg=self.THEME["bg"]); self.sidebar("expense"); m = self.main_area()
        S = self.tr
        h = self.header(m, S("expenses"))
        self.button(h, "+ "+S("add_expense"), self._expense_form, bg="#e74c3c", font=("Segoe UI",10,"bold")).pack(side="right",padx=10,pady=8,ipadx=10)
        self.button(h, "Statement", lambda: self._section_statement("expenses"), bg="#2980b9", font=("Segoe UI",9,"bold")).pack(side="right",padx=5,pady=8,ipadx=10)
        self.button(h, "Income statement", lambda: self._section_statement("incomes"), bg="#16a085", font=("Segoe UI",9,"bold")).pack(side="right",padx=5,pady=8,ipadx=10)
        self.button(h, "Categories", self._manage_categories, bg="#8e44ad", font=("Segoe UI",10,"bold")).pack(side="right",padx=5,pady=8,ipadx=10)
        conn = get_db(); c = conn.cursor()
        today = datetime.date.today().isoformat(); ms = datetime.date.today().replace(day=1).isoformat()
        c.execute("SELECT COALESCE(SUM(amount),0) FROM expenses WHERE date=?", (today,)); de = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(amount),0) FROM expenses WHERE date>=?", (ms,)); me = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(amount),0) FROM expenses"); te = c.fetchone()[0]
        cf = tk.Frame(m, bg=self.THEME["bg"]); cf.pack(fill="x", padx=20, pady=15)
        for i, (l, v, cl) in enumerate([(S("today"),f"Rs. {de:,.2f}","#e74c3c"),(S("this_month"),f"Rs. {me:,.2f}","#c0392b"),(S("total"),f"Rs. {te:,.2f}","#a93226")]):
            self.card(cf, cl, l, v).grid(row=0, column=i, padx=10, pady=5, sticky="nsew")
            cf.grid_columnconfigure(i, weight=1)
        c.execute("""SELECT id, category, amount, date, COALESCE(vendor,''), COALESCE(method,'Cash'),
                     COALESCE(description,'') FROM expenses ORDER BY date DESC, id DESC LIMIT 500""")
        rows = c.fetchall(); conn.close()
        ef = tk.Frame(m, bg=self.THEME["bg"]); ef.pack(fill="both",expand=True,padx=20,pady=10)
        if rows:
            tree, vsb, hsb = self.tree(ef, ("ID",S("category"),S("amount"),S("date"),"Vendor","Method",S("description")), rows)
            tree.pack(side="left",fill="both",expand=True); vsb.pack(side="right",fill="y"); hsb.pack(side="bottom",fill="x")
        else:
            tree = None
            self._empty_state(ef, S("no_expenses_recorded"))
        bf = tk.Frame(m, bg=self.THEME["bg"]); bf.pack(fill="x",padx=20,pady=5)
        def edit_exp():
            if tree is None: return
            sel = tree.selection()
            if sel: self._expense_form(int(tree.item(sel[0],"values")[0]))
        def del_exp():
            if tree is None: return
            sel = tree.selection()
            if not sel: return
            if messagebox.askyesno(S("confirm"), S("confirm_delete", item="expense")):
                try:
                    conn = get_db(); c = conn.cursor()
                    c.execute("DELETE FROM expenses WHERE id=?", (int(tree.item(sel[0],"values")[0]),))
                    conn.commit(); conn.close(); self.audit("Deleted expense"); self.show_expenses()
                except Exception as ex: messagebox.showerror(S("error"), str(ex))
        self.button(bf, S("edit_record", item="expense"), edit_exp).pack(side="left",padx=5,ipadx=10)
        self.button(bf, S("delete_record", item="expense"), del_exp, bg="#e74c3c").pack(side="left",padx=5,ipadx=10)
        self.button(bf, S("refresh"), self.show_expenses).pack(side="right",padx=5,ipadx=10)
        if tree is not None:
            tree.bind("<Double-1>", lambda e: edit_exp())

    def _manage_categories(self):
        S = self.tr
        win = tk.Toplevel(self.root); win.title("Expense Categories"); win.geometry("460x480")
        win.configure(bg=self.THEME["bg"])
        self.label(win, "Expense Categories", font=("Segoe UI",14,"bold"),
                   fg=self.THEME["highlight"]).pack(pady=10)
        lb = tk.Listbox(win, font=("Segoe UI",10), bg=self.THEME["card"], fg=self.THEME["fg"],
                        selectbackground=self.THEME["highlight"], height=16)
        lb.pack(fill="both", expand=True, padx=20, pady=5)
        def refresh():
            lb.delete(0, "end")
            conn = get_db()
            try:
                for row in conn.execute("SELECT id,name,active FROM expense_categories ORDER BY active DESC, name"):
                    lb.insert("end", f"{row['name']}" + ("" if row['active'] else "  [archived]"))
                    lb.itemconfig("end", foreground=self.THEME["fg"] if row['active'] else "#888888")
            finally:
                conn.close()
        def selected():
            sel = lb.curselection()
            if not sel: return None
            name = lb.get(sel[0]).replace("  [archived]", "")
            conn = get_db()
            try:
                return conn.execute("SELECT * FROM expense_categories WHERE name=?", (name,)).fetchone()
            finally:
                conn.close()
        def add():
            name = simpledialog.askstring("New Category", "Category name:", parent=win)
            if not name: return
            conn = get_db()
            try:
                conn.execute("INSERT OR IGNORE INTO expense_categories(name,active,created_at) VALUES(?,1,?)",
                             (name.strip(), datetime.datetime.now().isoformat(timespec="seconds")))
                conn.commit()
            except Exception as ex: messagebox.showerror("Category", str(ex), parent=win)
            finally: conn.close()
            refresh()
        def rename():
            row = selected()
            if not row: return
            name = simpledialog.askstring("Rename Category", "New name:", initialvalue=row["name"], parent=win)
            if not name: return
            conn = get_db()
            try:
                conn.execute("UPDATE expense_categories SET name=? WHERE id=?", (name.strip(), row["id"]))
                conn.execute("UPDATE expenses SET category=? WHERE category=?", (name.strip(), row["name"]))
                conn.commit()
            except Exception as ex: messagebox.showerror("Category", str(ex), parent=win)
            finally: conn.close()
            refresh()
        def archive():
            row = selected()
            if not row: return
            conn = get_db()
            try:
                conn.execute("UPDATE expense_categories SET active=? WHERE id=?", (0 if row["active"] else 1, row["id"]))
                conn.commit()
            finally: conn.close()
            refresh()
        bf = tk.Frame(win, bg=self.THEME["bg"]); bf.pack(fill="x", padx=20, pady=10)
        self.button(bf, "Add", add, bg="#27ae60").pack(side="left", padx=4, ipadx=10)
        self.button(bf, "Rename", rename, bg="#2980b9").pack(side="left", padx=4, ipadx=10)
        self.button(bf, "Archive / Restore", archive, bg="#e67e22").pack(side="left", padx=4, ipadx=10)
        self.button(bf, "Close", win.destroy).pack(side="right", padx=4, ipadx=10)
        refresh()

    def _expense_form(self, expense_id=None):
        S = self.tr
        conn = get_db()
        try:
            categories = [r["name"] for r in conn.execute(
                "SELECT name FROM expense_categories WHERE active=1 ORDER BY name")]
        finally:
            conn.close()
        win = tk.Toplevel(self.root); win.title(S("add_expense") if expense_id is None else S("edit_record", item="expense"))
        win.geometry("520x560"); win.configure(bg=self.THEME["bg"])
        fmain = tk.Frame(win, bg=self.THEME["bg"]); fmain.pack(fill="both",expand=True,padx=20,pady=10)
        data = {}
        if expense_id:
            conn = get_db(); c = conn.cursor()
            c.execute("SELECT * FROM expenses WHERE id=?", (expense_id,))
            col_d = [d[0] for d in c.description]; r = c.fetchone(); conn.close()
            if r: data = dict(zip(col_d, r))
        self.label(fmain, S("category")+" *", bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        cv = tk.StringVar(value=data.get("category", categories[0] if categories else "Miscellaneous"))
        cb = ttk.Combobox(fmain, textvariable=cv, values=categories, font=("Segoe UI",10), state="normal"); cb.pack(fill="x", pady=3)
        self.label(fmain, S("amount")+" * (Rs.)", bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        av = tk.StringVar(value=str(data.get("amount",""))); ae = self.entry(fmain, textvariable=av); ae.pack(fill="x", pady=3)
        self.label(fmain, S("date")+" *", bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        dv = tk.StringVar(value=data.get("date", datetime.date.today().isoformat())); de = self.date_entry(fmain, textvariable=dv); de.pack(fill="x", pady=3)
        self.label(fmain, "Vendor / Payee", bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        vv = tk.StringVar(value=data.get("vendor","") or ""); ve = self.entry(fmain, textvariable=vv); ve.pack(fill="x", pady=3)
        self.label(fmain, S("method"), bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        mv = tk.StringVar(value=data.get("method","Cash") or "Cash")
        ttk.Combobox(fmain, textvariable=mv, values=PAYMENT_METHODS, font=("Segoe UI",10), state="normal").pack(fill="x", pady=3)
        self.label(fmain, S("description"), bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        nv = tk.StringVar(value=data.get("description","") or ""); ne = self.entry(fmain, textvariable=nv); ne.pack(fill="x", pady=3)
        self.label(fmain, "Receipt image", bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        rv = tk.StringVar(value=data.get("receipt_path","") or "")
        rf = tk.Frame(fmain, bg=self.THEME["bg"]); rf.pack(fill="x", pady=3)
        self.entry(rf, textvariable=rv, state="readonly").pack(side="left", fill="x", expand=True)
        def browse():
            path = filedialog.askopenfilename(title="Attach receipt",
                filetypes=[("Images", "*.png *.jpg *.jpeg *.pdf *.bmp"), ("All files", "*.*")])
            if path: rv.set(path)
        self.button(rf, "Browse", browse, font=("Segoe UI",8)).pack(side="right", padx=2)
        def save():
            try:
                cat = cv.get().strip(); amt = D(av.get() or 0); dt = dv.get().strip()
                desc = nv.get().strip(); vendor = vv.get().strip(); method = mv.get()
                if not cat: messagebox.showwarning(S("warning"), "Category is required.", parent=win); return
                if amt <= 0: messagebox.showwarning(S("warning"), S("enter_valid_amount"), parent=win); return
                conn = get_db(); c = conn.cursor()
                if expense_id:
                    c.execute("""UPDATE expenses SET category=?,amount=?,date=?,description=?,vendor=?,method=?,receipt_path=?
                                 WHERE id=?""", (cat, float(amt), dt, desc, vendor, method, rv.get(), expense_id))
                else:
                    c.execute("""INSERT INTO expenses(category,amount,date,description,vendor,method,receipt_path,status)
                                 VALUES(?,?,?,?,?,?,?,'Posted')""", (cat, float(amt), dt, desc, vendor, method, rv.get()))
                conn.commit(); conn.close()
                self.audit(f"{'Updated' if expense_id else 'Added'} expense", f"{cat} Rs.{amt}")
                win.destroy(); self.show_expenses()
            except Exception as ex:
                messagebox.showerror(S("error"), str(ex), parent=win)
        bf = tk.Frame(win, bg=self.THEME["bg"]); bf.pack(fill="x",padx=20,pady=10)
        self.button(bf, S("save"), save, font=("Segoe UI",11,"bold"), bg="#27ae60").pack(side="right",padx=5,ipadx=20,ipady=5)
        self.button(bf, S("cancel"), win.destroy, bg="#e74c3c").pack(side="right",padx=5,ipadx=20,ipady=5)

    def show_profit(self):
        self.clear(); self.root.configure(bg=self.THEME["bg"]); self.sidebar("profit"); m = self.main_area()
        S = self.tr
        self.header(m, S("profit_analysis"))
        conn = get_db(); c = conn.cursor()
        today = datetime.date.today().isoformat()
        ms = datetime.date.today().replace(day=1).isoformat()
        yr = datetime.date.today().replace(month=1, day=1).isoformat()
        c.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE date=? AND status='Posted'", (today,)); rd = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(amount),0) FROM expenses WHERE date=?", (today,)); ed = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE date>=? AND status='Posted'", (ms,)); rm = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(amount),0) FROM expenses WHERE date>=?", (ms,)); em = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE date>=? AND status='Posted'", (yr,)); yr_r = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(amount),0) FROM expenses WHERE date>=?", (yr,)); yr_e = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE status='Posted'"); tr = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(amount),0) FROM expenses"); te = c.fetchone()[0]
        chart_data = []
        cursor_date = datetime.date.today().replace(day=1)
        for _ in range(13):
            m_end = (cursor_date.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)
            c.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE date>=? AND date<? AND status='Posted'",
                      (cursor_date.isoformat(), m_end.isoformat()))
            revenue = c.fetchone()[0]
            c.execute("SELECT COALESCE(SUM(amount),0) FROM expenses WHERE date>=? AND date<?",
                      (cursor_date.isoformat(), m_end.isoformat()))
            expense = c.fetchone()[0]
            chart_data.append((cursor_date.strftime("%b %y"), revenue - expense))
            cursor_date = (cursor_date - datetime.timedelta(days=1)).replace(day=1)
        chart_data.reverse()
        conn.close()
        cf = tk.Frame(m, bg=self.THEME["bg"]); cf.pack(fill="x", padx=20, pady=15)
        items = [(S("today"), rd, ed), (S("this_month"), rm, em), (S("this_year"), yr_r, yr_e), (S("lifetime"), tr, te)]
        for i, (period, rev, exp) in enumerate(items):
            pf = tk.LabelFrame(cf, text=period, font=("Segoe UI", 10, "bold"), fg=self.THEME["fg"],
                               bg=self.THEME["card"], relief=tk.FLAT, bd=1)
            pf.grid(row=i // 2, column=i % 2, padx=10, pady=10, sticky="nsew")
            self.label(pf, f"{S('revenue')}: Rs. {rev:,.2f}", fg="#27ae60", bg=self.THEME["card"]).pack(anchor="w", padx=10, pady=3)
            self.label(pf, f"{S('expenses')}: Rs. {exp:,.2f}", fg="#e74c3c", bg=self.THEME["card"]).pack(anchor="w", padx=10, pady=3)
            pft = rev - exp
            pc = "#27ae60" if pft >= 0 else "#e74c3c"
            self.label(pf, f"{S('profit')}: Rs. {pft:,.2f}", fg=pc, bg=self.THEME["card"],
                       font=("Segoe UI", 11, "bold")).pack(anchor="w", padx=10, pady=3)
            cf.grid_columnconfigure(i % 2, weight=1)
        chart_frame = tk.LabelFrame(m, text="Monthly net profit (last 13 months)", font=("Segoe UI", 10, "bold"),
                                    fg=self.THEME["fg"], bg=self.THEME["card"], bd=0)
        chart_frame.pack(fill="both", expand=True, padx=20, pady=10)
        self._draw_bar_chart(chart_frame, chart_data, "#8e44ad", height=250)

        # --- SETTINGS ---
    def show_settings(self):
        S = self.tr
        self.clear(); self.root.configure(bg=self.THEME["bg"]); self.sidebar("settings"); m = self.main_area()
        self.header(m, S("settings"))
        nb = ttk.Notebook(m)
        nb.pack(fill="both", expand=True, padx=20, pady=10)

        # --- Company tab ---
        ci = tk.Frame(nb, bg=self.THEME["bg"]); nb.add(ci, text=S("company_info"))
        fields = [
            ("company_name", S("company_name")),
            ("company_address", S("company_address")),
            ("company_phone", S("company_phone")),
            ("company_email", S("company_email")),
            ("company_pan", S("company_pan")),
            ("company_license", S("company_license")),
        ]
        entries = {}
        for i, (key, lbl) in enumerate(fields):
            self.label(ci, lbl, bg=self.THEME["bg"]).grid(row=i, column=0, sticky="w", pady=5, padx=10)
            e = self.entry(ci, width=55)
            e.grid(row=i, column=1, pady=5, padx=10, sticky="w")
            e.insert(0, self._get_setting(key, ""))
            entries[key] = e
        def save_company():
            try:
                for key, entry in entries.items():
                    self._set_setting(key, entry.get().strip())
                self.audit("Updated company settings")
                messagebox.showinfo(S("success"), "Company settings saved.", parent=self.root)
            except Exception as ex:
                messagebox.showerror(S("error"), str(ex), parent=self.root)
        self.button(ci, S("save"), save_company, font=("Segoe UI", 10, "bold"),
                    bg="#27ae60").grid(row=len(fields), column=0, columnspan=2, pady=18, ipadx=20, ipady=5)

        # --- Appearance tab ---
        th = tk.Frame(nb, bg=self.THEME["bg"]); nb.add(th, text=S("theme_label"))
        self.label(th, S("theme_label"), font=("Segoe UI", 13, "bold"), bg=self.THEME["bg"]).pack(pady=(25, 5))
        self.label(th, "The theme applies immediately and is saved for the next launch.",
                   font=("Segoe UI", 9), fg=self.THEME["accent"]).pack(pady=(0, 15))
        tf = tk.Frame(th, bg=self.THEME["bg"]); tf.pack()
        for theme_name in ["dark", "light"]:
            bg = self.THEME["accent"] if self.theme_name == theme_name else self.THEME["card"]
            self.button(tf, theme_name.title(), lambda t=theme_name: self._set_theme(t), bg=bg,
                        font=("Segoe UI", 12)).pack(side="left", padx=10, ipadx=24, ipady=8)
        self.label(th, "Current theme: " + self.theme_name.title(), font=("Segoe UI", 10),
                   bg=self.THEME["bg"]).pack(pady=15)

        # --- Language tab ---
        lg = tk.Frame(nb, bg=self.THEME["bg"]); nb.add(lg, text=S("language"))
        self.label(lg, S("current_language") + f": {self.lang.lang.upper()}", font=("Segoe UI", 13, "bold"),
                   bg=self.THEME["bg"]).pack(pady=(25, 5))
        self.label(lg, "Missing translations fall back to English automatically.",
                   font=("Segoe UI", 9), fg=self.THEME["accent"]).pack(pady=(0, 15))
        lf2 = tk.Frame(lg, bg=self.THEME["bg"]); lf2.pack()
        for lang_code, lang_name in [("en", S("english")), ("np", S("nepali"))]:
            bg = self.THEME["accent"] if self.lang.lang == lang_code else self.THEME["card"]
            self.button(lf2, lang_name, lambda l=lang_code: self._switch_lang(l), bg=bg,
                        font=("Segoe UI", 12)).pack(side="left", padx=10, ipadx=24, ipady=8)

        # --- Printer & receipt tab ---
        pr = tk.Frame(nb, bg=self.THEME["bg"]); nb.add(pr, text=S("printer_settings"))
        self.label(pr, S("printer_type"), bg=self.THEME["bg"]).pack(pady=(20, 5))
        pv = tk.StringVar(value=self._get_setting("printer_type", "A4"))
        ttk.Combobox(pr, textvariable=pv, values=["A4", "Thermal 80mm", "Thermal 58mm", "USB", "Network"],
                     font=("Segoe UI", 10), state="normal", width=30).pack(pady=5)
        self.label(pr, S("receipt_footer"), bg=self.THEME["bg"]).pack(pady=(15, 5))
        rf_v = tk.StringVar(value=self._get_setting("receipt_footer", "Thank you for choosing us"))
        self.entry(pr, textvariable=rf_v, width=60).pack(pady=5)
        rb_v = tk.StringVar(value=self._get_setting("receipt_base_url", "http://127.0.0.1:8787"))
        rh_v = tk.StringVar(value=self._get_setting("receipt_host", "127.0.0.1"))
        def save_printer():
            self._set_setting("printer_type", pv.get())
            self._set_setting("receipt_footer", rf_v.get().strip())
            self._set_setting("receipt_base_url", rb_v.get().strip().rstrip("/"))
            self._set_setting("receipt_host", rh_v.get())
            self.audit("Updated printer settings")
            messagebox.showinfo(S("success"), "Printer and receipt settings saved. Restart the app to apply changes.", parent=self.root)
        self.button(pr, S("save"), save_printer, bg="#27ae60", font=("Segoe UI", 10, "bold")).pack(pady=12, ipadx=20, ipady=5)

        # --- Security tab ---
        sec = tk.Frame(nb, bg=self.THEME["bg"]); nb.add(sec, text="Security")
        self.label(sec, "Account Security", font=("Segoe UI", 13, "bold"), bg=self.THEME["bg"]).pack(pady=(25, 10))
        if self.user:
            self.label(sec, f"Signed in as {self.user['username']} ({self.user['role']})",
                       font=("Segoe UI", 10), bg=self.THEME["bg"]).pack(pady=5)
        self.label(sec, "Passwords use bcrypt. Accounts lock for 15 minutes after 5 failed attempts.",
                   font=("Segoe UI", 9), fg=self.THEME["accent"]).pack(pady=(0, 12))
        primary_email = self._get_setting("primary_admin_email", "namastebuddha11@gmail.com") or "namastebuddha11@gmail.com"
        self.label(sec, f"Primary admin email: {primary_email}", font=("Segoe UI", 10),
                   bg=self.THEME["bg"]).pack(pady=3)
        self.button(sec, "Change primary admin email", self._change_primary_admin_email, bg="#2980b9",
                    font=("Segoe UI", 10, "bold")).pack(pady=6, ipadx=20, ipady=5)
        self.button(sec, "Change Password", lambda: self._change_password(), bg="#e67e22",
                    font=("Segoe UI", 10, "bold")).pack(pady=6, ipadx=20, ipady=5)
        self.button(sec, "Manage Users", self._manage_users, bg="#8e44ad",
                    font=("Segoe UI", 10, "bold")).pack(pady=6, ipadx=20, ipady=5)

        # --- Reminders tab ---
        rem = tk.Frame(nb, bg=self.THEME["bg"]); nb.add(rem, text="Reminders")
        self.label(rem, "Fee & debtor reminders", font=("Segoe UI", 13, "bold"),
                   bg=self.THEME["bg"]).pack(pady=(20, 6))
        self.label(rem, "Reminders are generated after the selected number of days, shown to admin and staff, "
                        "and spoken in the language selected in Settings → Language.",
                   font=("Segoe UI", 9), fg=self.THEME["accent"], bg=self.THEME["bg"],
                   wraplength=850, justify="left").pack(pady=(0, 12))

        rem_enabled = tk.IntVar(value=1 if (self._get_setting("reminder_enabled", "1") or "1") == "1" else 0)
        rem_voice = tk.IntVar(value=1 if (self._get_setting("reminder_voice", "1") or "1") == "1" else 0)
        ttk.Checkbutton(rem, text="Enable automatic reminders", variable=rem_enabled).pack(anchor="w", padx=30, pady=3)
        ttk.Checkbutton(rem, text="Speak reminder after bell", variable=rem_voice).pack(anchor="w", padx=30, pady=3)

        rem_days = tk.StringVar(value=str(self._get_setting("reminder_days", "3") or "3"))
        self.label(rem, "Remind after days (2 or 3):", bg=self.THEME["bg"]).pack(anchor="w", padx=30, pady=(8, 2))
        ttk.Spinbox(rem, from_=2, to=3, width=8, textvariable=rem_days).pack(anchor="w", padx=30)

        rem_times = tk.StringVar(value=str(self._get_setting("reminder_times", "08:00,18:00") or "08:00,18:00"))
        self.label(rem, "Daily reminder times (24-hour, comma separated):", bg=self.THEME["bg"]).pack(anchor="w", padx=30, pady=(8, 2))
        self.entry(rem, textvariable=rem_times, width=45).pack(anchor="w", padx=30)

        rem_roles = tk.StringVar(value=str(self._get_setting("reminder_roles", "Admin,Staff") or "Admin,Staff"))
        self.label(rem, "Recipients:", bg=self.THEME["bg"]).pack(anchor="w", padx=30, pady=(8, 2))
        self.entry(rem, textvariable=rem_roles, width=45).pack(anchor="w", padx=30)

        def save_reminder_settings():
            try:
                days_val = int(rem_days.get())
                if days_val not in (2, 3):
                    raise ValueError("Days must be 2 or 3")
                self._set_setting("reminder_enabled", "1" if rem_enabled.get() else "0")
                self._set_setting("reminder_voice", "1" if rem_voice.get() else "0")
                self._set_setting("reminder_days", str(days_val))
                self._set_setting("reminder_times", rem_times.get().strip())
                self._set_setting("reminder_roles", rem_roles.get().strip() or "Admin,Staff")
                self._set_setting("reminder_last_slot", "")
                self.audit("Updated reminder settings")
                messagebox.showinfo(S("success"), "Reminder settings saved.", parent=self.root)
            except Exception as ex:
                messagebox.showerror(S("error"), str(ex), parent=self.root)

        self.button(rem, S("save"), save_reminder_settings, bg="#27ae60",
                    font=("Segoe UI", 10, "bold")).pack(pady=16, ipadx=20, ipady=5)

        # --- Cloud tab ---
        cloud = tk.Frame(nb, bg=self.THEME["bg"]); nb.add(cloud, text="Cloud Backup")
        self.label(cloud, "Cloud backup", font=("Segoe UI", 13, "bold"), bg=self.THEME["bg"]).pack(pady=(20, 4))
        self.label(cloud, "Backups are verified before upload. Choose a folder synced by Google Drive, OneDrive or Dropbox for an immediately usable cloud copy.",
                   font=("Segoe UI", 9), fg=self.THEME["accent"], bg=self.THEME["bg"], wraplength=850).pack(pady=(0, 10))
        folder_backup = FolderBackup()
        detected_folder = _find_cloud_folder()
        if detected_folder and not folder_backup.folder:
            try:
                folder_backup.set_folder(detected_folder)
            except Exception:
                pass
        folder_status = folder_backup.folder if folder_backup.folder else "No folder selected"
        self.label(cloud, f"Folder backup target: {folder_status}", font=("Segoe UI", 10),
                   bg=self.THEME["bg"], wraplength=850).pack(anchor="w", padx=30, pady=4)
        drive_status = f"detected: {_find_google_drive_folder()}" if _find_google_drive_folder() else "not signed in / not mounted"
        self.label(cloud, f"Google Drive desktop folder: {drive_status}",
                   font=("Segoe UI", 9), fg=self.THEME["accent"], bg=self.THEME["bg"],
                   wraplength=850).pack(anchor="w", padx=30, pady=(0, 4))
        if detected_folder and "google" not in detected_folder.lower() and "my drive" not in detected_folder.lower():
            self.label(cloud, f"Current fallback cloud folder: {detected_folder}",
                       font=("Segoe UI", 9), fg=self.THEME["accent"], bg=self.THEME["bg"],
                       wraplength=850).pack(anchor="w", padx=30, pady=(0, 4))
        self.label(cloud, "Sign in to Google Drive desktop with namastebuddha11@gmail.com. Automatic verified backups then run every 60 seconds after a data change.",
                   font=("Segoe UI", 9), fg=self.THEME["accent"], bg=self.THEME["bg"],
                   wraplength=850).pack(anchor="w", padx=30, pady=(0, 4))
        ff = tk.Frame(cloud, bg=self.THEME["bg"]); ff.pack(anchor="w", padx=30, pady=6)
        def choose_cloud_folder():
            path = filedialog.askdirectory(title="Select cloud-synced backup folder", parent=self.root)
            if path:
                folder_backup.set_folder(path)
                self.audit("Set cloud backup folder", path)
                messagebox.showinfo("Cloud backup", "Backup folder saved.", parent=self.root)
                self.show_settings()
        def detect_cloud_folder():
            path = _find_cloud_folder()
            if not path:
                messagebox.showinfo(
                    "Cloud backup",
                    "No Google Drive/OneDrive folder found. Open Google Drive desktop and sign in with namastebuddha11@gmail.com first.",
                    parent=self.root,
                )
                return
            folder_backup.set_folder(path)
            self.audit("Detected cloud backup folder", path)
            messagebox.showinfo("Cloud backup", f"Using:\n{path}", parent=self.root)
            self.show_settings()
        def cloud_backup_now():
            try:
                path = folder_backup.backup()
                self.audit("Created cloud folder backup", path)
                messagebox.showinfo("Cloud backup", f"Verified cloud backup created:\n{path}", parent=self.root)
                self.show_settings()
            except Exception as ex:
                messagebox.showerror("Cloud backup", str(ex), parent=self.root)
        def cloud_restore_latest():
            try:
                items = folder_backup.list_backups()
                if not items:
                    messagebox.showinfo("Cloud backup", "No cloud backups found.", parent=self.root); return
                if not messagebox.askyesno("Restore from cloud", f"Restore newest backup?\n{items[0][0]}", parent=self.root):
                    return
                pre = folder_backup.restore_latest()
                self.audit("Restored from cloud folder", items[0][0])
                messagebox.showinfo("Restore complete", f"Restored. Pre-restore backup:\n{pre}", parent=self.root)
                self.show_login()
            except Exception as ex:
                messagebox.showerror("Cloud restore", str(ex), parent=self.root)
        self.button(ff, "Choose folder", choose_cloud_folder).pack(side="left", padx=4, ipadx=12)
        self.button(ff, "Detect Drive folder", detect_cloud_folder, bg="#8e44ad").pack(side="left", padx=4, ipadx=12)
        self.button(ff, "Backup now", cloud_backup_now, bg="#27ae60").pack(side="left", padx=4, ipadx=12)
        self.button(ff, "Restore latest", cloud_restore_latest, bg="#e67e22").pack(side="left", padx=4, ipadx=12)

        tk.Frame(cloud, bg=self.THEME["card"], height=1).pack(fill="x", padx=30, pady=16)
        self.label(cloud, "OneDrive real-time device relay", font=("Segoe UI", 13, "bold"), bg=self.THEME["bg"]).pack(pady=(4, 4))
        try:
            relay_state = relay_runtime_status()
        except Exception:
            relay_state = {"mode": "unavailable"}
        relay_mode = str(relay_state.get("mode") or "unknown")
        relay_reason = str(relay_state.get("reason") or "")
        relay_errors = relay_state.get("errors") or []
        relay_detail = f"Status: {relay_mode}"
        if relay_reason:
            relay_detail += f" ({relay_reason})"
        if relay_errors:
            relay_detail += f" | Errors: {', '.join(map(str, relay_errors))}"
        self.label(cloud, relay_detail, font=("Segoe UI", 10, "bold"), bg=self.THEME["bg"],
                   wraplength=850).pack(anchor="w", padx=30, pady=4)
        self.label(cloud, "When OneDrive is connected, signed device changes and permission-filtered updates are polled automatically every second. No credentials are shown here.",
                   font=("Segoe UI", 9), fg=self.THEME["accent"], bg=self.THEME["bg"],
                   wraplength=850).pack(anchor="w", padx=30, pady=(0, 8))
        self.label(cloud, "Google Drive (OAuth)", font=("Segoe UI", 13, "bold"), bg=self.THEME["bg"]).pack(pady=(4, 4))
        gd = GoogleDriveClient("default")
        accounts = []
        if os.path.isdir(CLOUD_TOKEN_DIR):
            for name in os.listdir(CLOUD_TOKEN_DIR):
                if name.startswith("token_") and name.endswith(".json"):
                    accounts.append(name[6:-5])
        client_status = "configured" if gd.configured() else "not configured"
        self.label(cloud, f"OAuth client: {client_status} | Connected accounts: {', '.join(accounts) if accounts else 'none'}",
                   font=("Segoe UI", 9), bg=self.THEME["bg"]).pack(anchor="w", padx=30, pady=4)
        self.label(cloud, "Google Drive requires your own OAuth Desktop client JSON from Google Cloud Console. Without it, Drive upload is unavailable; folder backup above still works.",
                   font=("Segoe UI", 9), fg=self.THEME["accent"], bg=self.THEME["bg"], wraplength=850).pack(anchor="w", padx=30, pady=(0, 8))
        gf = tk.Frame(cloud, bg=self.THEME["bg"]); gf.pack(anchor="w", padx=30, pady=4)
        def choose_google_client():
            path = filedialog.askopenfilename(title="Select Google OAuth client JSON",
                                              filetypes=[("JSON", "*.json"), ("All files", "*.*")], parent=self.root)
            if path:
                config = cloud_config(); config["google_client"] = path; save_cloud_config(config)
                self.audit("Configured Google OAuth client", path)
                messagebox.showinfo("Google Drive", "OAuth client JSON saved. Use Connect account to authorize.", parent=self.root)
                self.show_settings()
        def connect_google():
            try:
                label = simpledialog.askstring("Google account", "Account label:", initialvalue="default", parent=self.root)
                if not label:
                    return
                client = GoogleDriveClient(label)
                client.authorize()
                self.audit("Connected Google Drive account", label)
                messagebox.showinfo("Google Drive", f"Account '{label}' connected.", parent=self.root)
                self.show_settings()
            except Exception as ex:
                messagebox.showerror("Google Drive", str(ex), parent=self.root)
        def google_backup():
            try:
                label = simpledialog.askstring("Google Drive", "Account label:", initialvalue="default", parent=self.root)
                if not label:
                    return
                client = GoogleDriveClient(label)
                local = backup_database(tag="gdrive")
                result = client.upload(local)
                self.audit("Uploaded Google Drive backup", result.get("name", local))
                messagebox.showinfo("Google Drive", f"Uploaded verified backup:\n{result.get('name', local)}", parent=self.root)
            except Exception as ex:
                messagebox.showerror("Google Drive", str(ex), parent=self.root)
        def google_restore():
            try:
                label = simpledialog.askstring("Google Drive", "Account label:", initialvalue="default", parent=self.root)
                if not label:
                    return
                client = GoogleDriveClient(label)
                files = client.list_backups()
                if not files:
                    messagebox.showinfo("Google Drive", "No Drive backups found.", parent=self.root); return
                newest = files[0]
                if not messagebox.askyesno("Google Drive", f"Download and restore newest Drive backup?\n{newest.get('name')}", parent=self.root):
                    return
                dest = os.path.join(tempfile.gettempdir(), newest.get("name") or "gdrive_backup.db")
                client.download(newest["id"], dest)
                pre = restore_database(dest)
                self.audit("Restored Google Drive backup", newest.get("name", ""))
                messagebox.showinfo("Restore complete", f"Restored. Pre-restore backup:\n{pre}", parent=self.root)
                self.show_login()
            except Exception as ex:
                messagebox.showerror("Google Drive", str(ex), parent=self.root)
        self.button(gf, "Select OAuth client JSON", choose_google_client).pack(side="left", padx=4, ipadx=12)
        self.button(gf, "Connect account", connect_google, bg="#8e44ad").pack(side="left", padx=4, ipadx=12)
        self.button(gf, "Backup to Drive", google_backup, bg="#27ae60").pack(side="left", padx=4, ipadx=12)
        self.button(gf, "Restore from Drive", google_restore, bg="#e67e22").pack(side="left", padx=4, ipadx=12)
        def refresh_storage():
            try:
                overview = storage_overview()
                lines = []
                for item in overview["accounts"]:
                    lines.append(
                        f"{item['account']} ({item['email'] or 'identity unverified'}): "
                        f"used {item['used_bytes']:,} / limit {item['limit_bytes']:,}"
                    )
                if not lines:
                    lines.append("No Google accounts connected.")
                lines.append(f"Combined verified limit: {overview['combined_verified_limit_bytes']:,}")
                lines.append("Google quotas are per-account; they are not pooled by Google.")
                messagebox.showinfo("Google Drive storage", "\n".join(lines), parent=self.root)
            except Exception as ex:
                messagebox.showerror("Google Drive", str(ex), parent=self.root)
        self.button(gf, "Refresh storage", refresh_storage, bg="#34495e").pack(side="left", padx=4, ipadx=12)
        self.button(gf, "Storage Manager", self._storage_manager, bg="#0f766e", font=("Segoe UI", 10, "bold")).pack(side="left", padx=4, ipadx=12)
        self._onedrive_settings_panel(cloud, compact=True)

        # --- Data tab ---
        data = tk.Frame(nb, bg=self.THEME["bg"]); nb.add(data, text="Data")
        conn = get_db(); c = conn.cursor()
        counts = {}
        for table in ("students", "courses", "student_courses", "payments", "billing", "expenses", "receipts", "audit_log"):
            try:
                counts[table] = c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            except Exception:
                counts[table] = 0
        conn.close()
        db_size = os.path.getsize(DB_PATH) / 1024 / 1024 if os.path.exists(DB_PATH) else 0
        self.label(data, "Database", font=("Segoe UI", 13, "bold"), bg=self.THEME["bg"]).pack(pady=(25, 10))
        self.label(data, "Local data vault", font=("Segoe UI", 9), bg=self.THEME["bg"]).pack()
        self.label(data, f"Size: {db_size:.2f} MB", font=("Segoe UI", 10), bg=self.THEME["bg"]).pack(pady=4)
        for table, count in counts.items():
            self.label(data, f"{table.replace('_',' ').title()}: {count}", font=("Segoe UI", 9),
                       bg=self.THEME["bg"]).pack(anchor="w", padx=60)
        def open_data():
            try:
                os.startfile(os.path.dirname(DB_PATH))
            except Exception as ex:
                messagebox.showerror("Data", str(ex), parent=self.root)
        self.button(data, "Open data folder", open_data).pack(pady=15, ipadx=15, ipady=4)
        if self.receipt_server is not None:
            self.label(data, "Receipt verification is active",
                       font=("Segoe UI", 9), fg="#27ae60", bg=self.THEME["bg"]).pack(pady=(8, 2))
            def open_receipt_service():
                webbrowser.open(self.receipt_server.url + "/health")
            self.button(data, "Test receipt service", open_receipt_service).pack(pady=6, ipadx=12, ipady=3)
        else:
            self.label(data, "Receipt verification is standby",
                       font=("Segoe UI", 9), fg="#e74c3c", bg=self.THEME["bg"]).pack(pady=(8, 2))

    def _set_theme(self, theme_name):
        if theme_name not in THEMES:
            return
        self.theme_name = theme_name
        self.THEME = THEMES[theme_name]
        self._set_setting("theme", theme_name)
        self.audit("Changed theme", theme_name)
        self.show_settings()

    # --- CERTIFICATES ---
    def show_certificates(self):
        self.clear(); self.root.configure(bg=self.THEME["bg"]); self.sidebar("certificate"); m = self.main_area()
        S = self.tr
        h = self.header(m, S("certificates"))
        self.button(h, "+ " + S("issue_certificate"), lambda: self._cert_form(None),
                    bg="#27ae60", font=("Segoe UI", 10, "bold")).pack(side="right", padx=10, pady=8, ipadx=10)
        self.button(h, "Statement", lambda: self._section_statement("certificates"),
                    bg="#2980b9", font=("Segoe UI", 9, "bold")).pack(side="right", padx=4, pady=8, ipadx=10)
        conn = get_db(); c = conn.cursor()
        c.execute("""SELECT c.id, COALESCE(s.name,''), c.type, c.issue_date, c.cert_no
                     FROM certificates c LEFT JOIN students s ON c.student_id=s.id
                     ORDER BY c.id DESC""")
        rows = c.fetchall(); conn.close()
        ef = tk.Frame(m, bg=self.THEME["bg"]); ef.pack(fill="both", expand=True, padx=20, pady=10)
        tree = None
        if rows:
            tree, vsb, hsb = self.tree(ef, ("ID", S("student_name"), S("type"), S("issue_date"), S("cert_no")), rows)
            tree.pack(side="left", fill="both", expand=True); vsb.pack(side="right", fill="y"); hsb.pack(side="bottom", fill="x")
        else:
            self._empty_state(ef, S("no_certificates"))
        bf = tk.Frame(m, bg=self.THEME["bg"]); bf.pack(fill="x", padx=20, pady=5)
        def selected_id():
            if tree is None:
                return None
            sel = tree.selection()
            return int(tree.item(sel[0], "values")[0]) if sel else None
        def print_cert():
            cid = selected_id()
            if cid is not None:
                self._print_certificate(cid)
        def delete_cert():
            cid = selected_id()
            if cid is None:
                return
            if messagebox.askyesno(S("confirm"), S("confirm_delete", item=S("certificate"))):
                conn = get_db()
                try:
                    conn.execute("DELETE FROM certificates WHERE id=?", (cid,))
                    conn.commit()
                finally:
                    conn.close()
                self.audit("Deleted certificate")
                self.show_certificates()
        self.button(bf, S("print"), print_cert).pack(side="left", padx=5, ipadx=10)
        self.button(bf, S("delete_record", item=S("certificate")), delete_cert, bg="#e74c3c").pack(side="left", padx=5, ipadx=10)
        self.button(bf, S("refresh"), self.show_certificates).pack(side="right", padx=5, ipadx=10)
        if tree is not None:
            tree.bind("<Double-1>", lambda e: print_cert())

    def _cert_form(self, cert_id=None):
        S = self.tr
        win = tk.Toplevel(self.root); win.title(S("issue_certificate")); win.geometry("500x430")
        win.configure(bg=self.THEME["bg"])
        conn = get_db()
        try:
            students = conn.execute("SELECT id,name,admission_no FROM students WHERE status='Active' ORDER BY name").fetchall()
        finally:
            conn.close()
        frm = tk.Frame(win, bg=self.THEME["bg"]); frm.pack(fill="both", expand=True, padx=20, pady=10)
        self.label(frm, S("student_name") + " *", bg=self.THEME["bg"]).pack(anchor="w", pady=(8, 0))
        sv = tk.StringVar()
        scb = ttk.Combobox(frm, textvariable=sv, state="normal",
                           values=[f"{r[0]}:{r[1]} ({r[2]})" for r in students])
        self.attach_combo_suggestions(scb, lambda q: suggest_students(q, style="picker"))
        scb.pack(fill="x", pady=3)
        self.label(frm, S("type"), bg=self.THEME["bg"]).pack(anchor="w", pady=(8, 0))
        tv = tk.StringVar(value="Training Completion")
        ttk.Combobox(frm, textvariable=tv, state="normal",
                     values=["Training Completion", "Payment Receipt", "Admission Form", "Driving Progress", "Character Certificate"]).pack(fill="x", pady=3)
        self.label(frm, S("issue_date"), bg=self.THEME["bg"]).pack(anchor="w", pady=(8, 0))
        dv = tk.StringVar(value=datetime.date.today().isoformat())
        self.date_entry(frm, textvariable=dv).pack(fill="x", pady=3)
        self.label(frm, S("cert_no"), bg=self.THEME["bg"]).pack(anchor="w", pady=(8, 0))
        cnv = tk.StringVar(value=f"CERT{datetime.datetime.now().strftime('%y%m%d%H%M%S')}")
        self.entry(frm, textvariable=cnv).pack(fill="x", pady=3)
        def save():
            s_val = sv.get()
            if not s_val:
                messagebox.showwarning(S("warning"), S("select_student"), parent=win); return
            sid = int(s_val.split(":")[0])
            cert_no = cnv.get().strip()
            if not cert_no:
                messagebox.showwarning(S("warning"), S("cert_no") + " required", parent=win); return
            conn = get_db()
            try:
                conn.execute("INSERT INTO certificates(student_id,type,issue_date,cert_no) VALUES(?,?,?,?)",
                             (sid, tv.get(), dv.get().strip(), cert_no))
                conn.commit()
            except Exception as ex:
                conn.rollback(); messagebox.showerror(S("error"), str(ex), parent=win); return
            finally:
                conn.close()
            self.audit("Issued certificate", cert_no)
            win.destroy(); self.show_certificates()
        bf = tk.Frame(win, bg=self.THEME["bg"]); bf.pack(fill="x", padx=20, pady=12)
        self.button(bf, S("issue_certificate"), save, font=("Segoe UI", 11, "bold"), bg="#27ae60").pack(side="right", padx=5, ipadx=20, ipady=5)
        self.button(bf, S("cancel"), win.destroy, bg="#e74c3c").pack(side="right", padx=5, ipadx=20, ipady=5)

    def _print_certificate(self, cert_id):
        S = self.tr
        try:
            conn = get_db(); c = conn.cursor()
            c.execute("""SELECT c.*, s.name as sname, s.admission_no, s.license_category
                         FROM certificates c LEFT JOIN students s ON c.student_id=s.id WHERE c.id=?""", (cert_id,))
            row = c.fetchone(); conn.close()
            if not row:
                messagebox.showerror(S("error"), S("no_records")); return
            cert = dict(row)
            company = self._get_setting("company_name", BUSINESS_NAME)
            addr = self._get_setting("company_address", "Kathmandu, Nepal")
            title = (cert.get("type") or "Certificate").upper()
            lines = [
                "=" * 64, "", f"{company:^64}", f"{addr:^64}", "=" * 64, "",
                f"{title:^64}", "", "-" * 64,
                f"Certificate No: {cert['cert_no']}",
                f"Date: {cert['issue_date']}",
                f"Type: {cert['type']}", "",
                "This is to certify that", "", f"{cert['sname']:^64}", "",
                f"Admission No: {cert['admission_no']}",
                f"License Category: {cert.get('license_category') or 'N/A'}", "",
                "has successfully completed the program", f"at {company}.", "", "-" * 64, "",
                f"{'Authorized Signature':^64}", "", "=" * 64,
            ]
            text = "\n".join(lines)
            self._send_to_printer(text, f"certificate_{cert['cert_no']}")
            self.audit("Printed certificate", cert["cert_no"])
        except Exception as ex:
            messagebox.showerror(S("error"), str(ex))

    # --- GENERIC CRUD PAGES ---
    def show_instructors(self):
        self._crud_simple(
            "instructor", "instructors",
            ("ID", self.tr("name"), "License #", self.tr("phone"), self.tr("salary"), self.tr("status")),
            ["id", "name", "license_no", "phone", "salary", "status"],
            [("name", "Full Name", 1), ("license_no", "License #", 0),
             ("phone", "Phone", 1), ("salary", "Salary", 0),
             ("email", "Email", 0), ("address", "Address", 0),
             ("status", "Status", 0)],
            self.tr("instructors"),
        )

    def show_vehicles(self):
        self._crud_simple(
            "vehicle", "vehicles",
            ("ID", "Reg#", "Type", "Model", "Status", "Insurance"),
            ["id", "reg_no", "type", "model", "status", "insurance_date"],
            [("reg_no", "Registration #", 1), ("type", "Type (Bike/Scooter/Car/Jeep/Bus/Truck)", 1),
             ("model", "Model", 0), ("insurance_date", "Insurance Date", 0),
             ("fitness_date", "Fitness Date", 0), ("status", "Status", 0),
             ("notes", "Notes", 0)],
            self.tr("vehicles"),
        )

    def show_inventory(self):
        self._crud_simple(
            "inventory", "inventory",
            ("ID", "Item", "Category", "Qty", "Price", "Supplier"),
            ["id", "item", "category", "quantity", "unit_price", "supplier"],
            [("item", "Item Name", 1), ("category", "Category", 0),
             ("quantity", "Quantity", 0), ("unit_price", "Unit Price", 0),
             ("supplier", "Supplier", 0), ("min_stock", "Min Stock", 0)],
            self.tr("inventory"),
        )

    def show_employees(self):
        self._crud_simple(
            "employee", "employees",
            ("ID", "Name", "Role", "Phone", "Salary", "Status"),
            ["id", "name", "role", "phone", "salary", "status"],
            [("name", "Full Name", 1), ("role", "Role", 0), ("phone", "Phone", 0),
             ("salary", "Salary", 0), ("join_date", "Join Date", 0), ("status", "Status", 0)],
            self.tr("employees"),
        )

    def show_services(self):
        self._crud_simple(
            "service", "services",
            ("ID", "Service", "Type", "Days", "Price/Day", "Total"),
            ["id", "name", "type", "duration_days", "price_per_day", "total_price"],
            [("name", "Service Name", 1), ("type", "Type", 0),
             ("duration_days", "Duration (Days - custom)", 1),
             ("price_per_day", "Price per Day", 0),
             ("total_price", "Total Price (auto if 0)", 0),
             ("description", "Description", 0)],
            "Services (duration & price)",
        )

    def show_inquiries(self):
        self._crud_simple(
            "inquiry", "inquiries",
            ("ID", "Name", "Phone", "Course", "Status", "Follow-up"),
            ["id", "name", "phone", "interested_course", "status", "follow_up_date"],
            [("name", "Full Name", 1), ("phone", "Phone", 0), ("email", "Email", 0),
             ("address", "Address", 0), ("interested_course", "Interested Course", 0),
             ("source", "Source", 0), ("status", "Status", 0),
             ("follow_up_date", "Follow-up Date", 0), ("notes", "Notes", 0)],
            "Inquiries", stmt_kind="inquiries",
        )

    def show_assets(self):
        self._crud_simple(
            "asset", "assets",
            ("ID", "Asset #", "Name", "Category", "Cost", "Status"),
            ["id", "asset_no", "name", "category", "cost", "status"],
            [("asset_no", "Asset #", 0), ("name", "Asset Name", 1),
             ("category", "Category", 0), ("purchase_date", "Purchase Date", 0),
             ("cost", "Cost", 0), ("status", "Status", 0), ("notes", "Notes", 0)],
            "Assets", stmt_kind="assets",
        )

    def _crud_simple(self, module, table, headers, display_fields, fields, title=None, stmt_kind=None):
        S = self.tr
        title = title or module.title()
        self.clear(); self.root.configure(bg=self.THEME["bg"]); self.sidebar(module); m = self.main_area()
        h = self.header(m, title)
        self.button(h, "+ "+S("add_record", item=title),
                    lambda: self._crud_form_simple(title, table, fields, "id", None, module),
                    bg="#27ae60", font=("Segoe UI",10,"bold")).pack(side="right",padx=10,pady=8,ipadx=10)
        if stmt_kind:
            self.button(h, "Statement", lambda: self._section_statement(stmt_kind),
                        bg="#2980b9", font=("Segoe UI",9,"bold")).pack(side="right", padx=4, pady=8, ipadx=10)
        conn = get_db()
        try:
            rows = conn.execute(
                f"SELECT {','.join(display_fields)} FROM {table} ORDER BY id DESC"
            ).fetchall()
        finally:
            conn.close()
        display_rows = [tuple("" if v is None else v for v in row) for row in rows]
        ef = tk.Frame(m, bg=self.THEME["bg"]); ef.pack(fill="both",expand=True,padx=20,pady=10)
        tree = None
        if display_rows:
            tree, vsb, hsb = self.tree(ef, headers, display_rows)
            tree.pack(side="left",fill="both",expand=True); vsb.pack(side="right",fill="y"); hsb.pack(side="bottom",fill="x")
        else:
            self._empty_state(ef, S("no_records"))
        bf = tk.Frame(m, bg=self.THEME["bg"]); bf.pack(fill="x",padx=20,pady=5)
        def selected_id():
            if tree is None:
                return None
            sel = tree.selection()
            if not sel:
                return None
            return int(tree.item(sel[0], "values")[0])
        def edit():
            rid = selected_id()
            if rid is not None:
                self._crud_form_simple(title, table, fields, "id", rid, module)
        def delete():
            rid = selected_id()
            if rid is None:
                return
            if messagebox.askyesno(S("confirm"), S("confirm_delete", item=title)):
                try:
                    conn = get_db()
                    try:
                        conn.execute(f"DELETE FROM {table} WHERE id=?", (rid,))
                        conn.commit()
                    finally:
                        conn.close()
                    self.audit(f"Deleted {module}", str(rid))
                    self._crud_simple(module, table, headers, display_fields, fields, title)
                except Exception as ex:
                    messagebox.showerror(S("error"), str(ex))
        self.button(bf, S("edit_record", item=title), edit).pack(side="left",padx=5,ipadx=10)
        self.button(bf, S("delete_record", item=title), delete, bg="#e74c3c").pack(side="left",padx=5,ipadx=10)
        self.button(bf, S("refresh"),
                    lambda: self._crud_simple(module, table, headers, display_fields, fields, title)).pack(side="right",padx=5,ipadx=10)
        if tree is not None:
            tree.bind("<Double-1>", lambda e: edit())

    def _crud_form_simple(self, title, table, fields, id_field, row_id, module):
        S = self.tr
        win = tk.Toplevel(self.root)
        win.title(S("edit_record", item=title) if row_id else S("add_record", item=title))
        win.geometry("520x560"); win.configure(bg=self.THEME["bg"])
        data = {}
        if row_id:
            conn = get_db()
            try:
                row = conn.execute(f"SELECT * FROM {table} WHERE {id_field}=?", (row_id,)).fetchone()
                if row:
                    data = dict(row)
            finally:
                conn.close()
        fmain = tk.Frame(win, bg=self.THEME["bg"]); fmain.pack(fill="both",expand=True,padx=20,pady=10)
        date_fields = {"join_date", "insurance_date", "fitness_date", "purchase_date",
                       "follow_up_date"}
        entries = {}
        for i, (key, label, required) in enumerate(fields):
            self.label(fmain, label + (" *" if required else ""), bg=self.THEME["bg"]).grid(
                row=i, column=0, sticky="w", pady=4)
            e = self.date_entry(fmain) if key in date_fields else self.entry(fmain)
            e.grid(row=i, column=1, sticky="ew", pady=4, padx=5)
            if key in data and data[key] is not None:
                e.insert(0, str(data[key]))
            if key in ("phone", "emergency_contact"):
                attach_text_limit(e, win, 10, True)
                if key == "phone":
                    self.attach_entry_suggestions(e, lambda q: suggest_students(q, style="phone"))
            else:
                attach_text_limit(e, win, 200)
                if key in ("interested_course", "course_name", "package_name"):
                    self.attach_entry_suggestions(e, suggest_packages)
            entries[key] = e
        fmain.grid_columnconfigure(1, weight=1)

        def save():
            values = {}
            numeric_fields = {"salary", "quantity", "unit_price", "min_stock",
                              "duration_days", "price_per_day", "total_price", "cost"}
            for key, label, required in fields:
                value = entries[key].get().strip()
                if required and not value:
                    messagebox.showwarning(S("warning"), f"{label} is required.", parent=win)
                    return
                if key in ("phone", "emergency_contact"):
                    if not valid_phone10(value):
                        messagebox.showwarning(S("warning"), "Phone numbers must be exactly 10 digits.", parent=win)
                        return
                    value = normalize_phone10(value)
                if key in numeric_fields:
                    try:
                        values[key] = float(value) if value else 0
                    except ValueError:
                        messagebox.showwarning(S("warning"), f"{label} must be a number.", parent=win)
                        return
                elif key in date_fields:
                    values[key] = value or None
                elif key == "status":
                    values[key] = value or "Active"
                else:
                    values[key] = value
            if table == "services" and not values.get("total_price"):
                days = values.get("duration_days") or 0
                rate = values.get("price_per_day") or 0
                if days and rate:
                    values["total_price"] = round(days * rate, 2)
            if table in self.ISSUED_BY_TABLES:
                values["issued_by"] = self.user.get("full_name") or self.user["username"]
            conn = get_db()
            try:
                if row_id:
                    sets = ",".join(f"{key}=?" for key in values)
                    conn.execute(
                        f"UPDATE {table} SET {sets} WHERE {id_field}=?",
                        tuple(values.values()) + (row_id,),
                    )
                else:
                    conn.execute(
                        f"INSERT INTO {table}({','.join(values.keys())}) VALUES({','.join(['?']*len(values))})",
                        tuple(values.values()),
                    )
                conn.commit()
            except Exception as ex:
                conn.rollback()
                messagebox.showerror(S("error"), str(ex), parent=win)
                return
            finally:
                conn.close()
            self.audit(f"{'Updated' if row_id else 'Created'} {module}")
            win.destroy()
            self.open(module)

        bf = tk.Frame(win, bg=self.THEME["bg"]); bf.pack(fill="x",padx=20,pady=10)
        self.button(bf, S("save"), save, font=("Segoe UI",11,"bold"), bg="#27ae60").pack(side="right",padx=5,ipadx=20,ipady=5)
        self.button(bf, S("cancel"), win.destroy, bg="#e74c3c").pack(side="right",padx=5,ipadx=20,ipady=5)

        # --- SCHEDULING ---
    def show_staff_attendance(self):
        self.clear(); self.root.configure(bg=self.THEME["bg"]); self.sidebar("staff_attendance"); m = self.main_area()
        h = self.header(m, "Staff Attendance")
        self.button(h, "+ Mark staff attendance", lambda: self._staff_attendance_form(None),
                    bg="#27ae60", font=("Segoe UI",10,"bold")).pack(side="right",padx=10,pady=8,ipadx=10)
        self.button(h, "Refresh", self.show_staff_attendance).pack(side="right",padx=5,pady=8,ipadx=10)
        ef = tk.Frame(m, bg=self.THEME["bg"]); ef.pack(fill="both",expand=True,padx=20,pady=10)
        rows = []
        try:
            conn = get_db()
            rows = conn.execute(
                """SELECT id, staff_name, date, status, COALESCE(check_in,''), COALESCE(check_out,''),
                          COALESCE(notes,''), COALESCE(created_by,'')
                   FROM staff_attendance ORDER BY date DESC, staff_name COLLATE NOCASE LIMIT 500"""
            ).fetchall()
            conn.close()
        except Exception:
            rows = []
        if rows:
            tree, vsb, hsb = self.tree(ef, ("ID","Staff","Date","Status","In","Out","Notes","Recorded by"),
                                       [tuple(r) for r in rows])
            tree.pack(side="left",fill="both",expand=True); vsb.pack(side="right",fill="y"); hsb.pack(side="bottom",fill="x")
            def sel_id():
                sel = tree.selection()
                return int(tree.item(sel[0], "values")[0]) if sel else None
            def edit():
                rid = sel_id()
                if rid: self._staff_attendance_form(rid)
            def delete():
                rid = sel_id()
                if not rid: return
                if messagebox.askyesno("Confirm", "Delete this staff attendance record?"):
                    try:
                        conn = get_db(); conn.execute("DELETE FROM staff_attendance WHERE id=?", (rid,))
                        conn.commit(); conn.close()
                        self.audit("Deleted staff attendance"); self.show_staff_attendance()
                    except Exception as exc:
                        messagebox.showerror("Error", str(exc))
            tree.bind("<Double-1>", lambda e: edit())
            bf = tk.Frame(m, bg=self.THEME["bg"]); bf.pack(fill="x",padx=20,pady=8)
            self.button(bf, "Edit", edit).pack(side="left",padx=5,ipadx=10)
            self.button(bf, "Delete", delete, bg="#e74c3c").pack(side="left",padx=5,ipadx=10)
        else:
            self._empty_state(ef, "No staff attendance recorded yet.")

    def _staff_attendance_form(self, rid=None):
        win = tk.Toplevel(self.root); win.title("Staff Attendance"); win.geometry("470x430")
        win.configure(bg=self.THEME["bg"])
        data = {}
        if rid:
            try:
                conn = get_db()
                row = conn.execute("SELECT * FROM staff_attendance WHERE id=?", (rid,)).fetchone()
                conn.close()
                if row: data = dict(row)
            except Exception:
                data = {}
        names = []
        try:
            conn = get_db()
            names = [r[0] for r in conn.execute(
                "SELECT full_name FROM users WHERE active=1 AND COALESCE(full_name,'')<>'' ORDER BY full_name").fetchall()]
            conn.close()
        except Exception:
            names = []
        f = tk.Frame(win, bg=self.THEME["bg"]); f.pack(fill="both",expand=True,padx=20,pady=10)
        self.label(f, "Staff name *", bg=self.THEME["bg"]).grid(row=0,column=0,sticky="w",pady=4)
        nv = tk.StringVar(value=data.get("staff_name") or "")
        ttk.Combobox(f, textvariable=nv, values=names, font=("Segoe UI",10), state="normal").grid(row=0,column=1,sticky="ew",pady=4,padx=5)
        self.label(f, "Date (YYYY-MM-DD) *", bg=self.THEME["bg"]).grid(row=1,column=0,sticky="w",pady=4)
        dv = tk.StringVar(value=data.get("date") or datetime.date.today().isoformat())
        self.date_entry(f, textvariable=dv).grid(row=1,column=1,sticky="ew",pady=4,padx=5)
        self.label(f, "Status", bg=self.THEME["bg"]).grid(row=2,column=0,sticky="w",pady=4)
        sv = tk.StringVar(value=data.get("status") or "Present")
        ttk.Combobox(f, textvariable=sv, values=["Present","Absent","Leave","Half Day"],
                     font=("Segoe UI",10), state="normal").grid(row=2,column=1,sticky="ew",pady=4,padx=5)
        self.label(f, "Check in (HH:MM)", bg=self.THEME["bg"]).grid(row=3,column=0,sticky="w",pady=4)
        civ = tk.StringVar(value=data.get("check_in") or "")
        self.date_entry(f, mode="time", textvariable=civ).grid(row=3,column=1,sticky="ew",pady=4,padx=5)
        self.label(f, "Check out (HH:MM)", bg=self.THEME["bg"]).grid(row=4,column=0,sticky="w",pady=4)
        cov = tk.StringVar(value=data.get("check_out") or "")
        self.date_entry(f, mode="time", textvariable=cov).grid(row=4,column=1,sticky="ew",pady=4,padx=5)
        self.label(f, "Notes", bg=self.THEME["bg"]).grid(row=5,column=0,sticky="w",pady=4)
        notev = tk.StringVar(value=data.get("notes") or "")
        self.entry(f, textvariable=notev).grid(row=5,column=1,sticky="ew",pady=4,padx=5)
        f.grid_columnconfigure(1, weight=1)
        def save():
            name = nv.get().strip(); day = dv.get().strip()
            if not name or not day:
                messagebox.showwarning("Warning", "Staff name and date are required.", parent=win); return
            vals = (name, day, sv.get().strip() or "Present", civ.get().strip(),
                    cov.get().strip(), notev.get().strip())
            who = self.user["username"] if self.user else "system"
            try:
                conn = get_db()
                if rid:
                    conn.execute("""UPDATE staff_attendance SET staff_name=?,date=?,status=?,
                                    check_in=?,check_out=?,notes=?,created_by=? WHERE id=?""",
                                 vals + (who, rid))
                else:
                    conn.execute("""INSERT INTO staff_attendance(staff_name,date,status,check_in,
                                    check_out,notes,created_by,created_at) VALUES(?,?,?,?,?,?,?,?)""",
                                 vals + (who, datetime.datetime.now().isoformat(timespec="seconds")))
                conn.commit(); conn.close()
                self.audit("Saved staff attendance"); win.destroy(); self.show_staff_attendance()
            except Exception as exc:
                messagebox.showerror("Error", str(exc), parent=win)
        self.button(win, "Save", save, font=("Segoe UI",10,"bold")).pack(pady=12, ipadx=20)

    def show_scheduling(self):
        self.clear(); self.root.configure(bg=self.THEME["bg"]); self.sidebar("scheduling"); m = self.main_area()
        S = self.tr
        h = self.header(m, S("scheduling"))
        self.button(h, "+ "+S("add_record", item=S("schedule")), lambda: self._schedule_form(None),
                    bg="#27ae60", font=("Segoe UI",10,"bold")).pack(side="right",padx=10,pady=8,ipadx=10)
        conn = get_db(); c = conn.cursor()
        c.execute("""SELECT s.id, COALESCE(st.name,''), COALESCE(i.name,''), COALESCE(v.reg_no,''),
                     COALESCE(s.date,''), COALESCE(s.time,''), COALESCE(s.type,''), COALESCE(s.status,'')
                     FROM scheduling s LEFT JOIN students st ON s.student_id=st.id
                     LEFT JOIN instructors i ON s.instructor_id=i.id LEFT JOIN vehicles v ON s.vehicle_id=v.id
                     ORDER BY s.date DESC, s.id DESC""")
        rows = c.fetchall(); conn.close()
        ef = tk.Frame(m, bg=self.THEME["bg"]); ef.pack(fill="both",expand=True,padx=20,pady=10)
        tree = None
        if rows:
            tree, vsb, hsb = self.tree(ef, ("ID",S("student_name"),S("instructor"),"Vehicle","Date","Time","Type","Status"), rows)
            tree.pack(side="left",fill="both",expand=True); vsb.pack(side="right",fill="y"); hsb.pack(side="bottom",fill="x")
        else:
            self._empty_state(ef, S("no_schedules"))
        bf = tk.Frame(m, bg=self.THEME["bg"]); bf.pack(fill="x",padx=20,pady=5)
        def edit():
            if tree is None: return
            sel = tree.selection()
            if sel: self._schedule_form(int(tree.item(sel[0],"values")[0]))
        def delete():
            if tree is None: return
            sel = tree.selection()
            if not sel: return
            if messagebox.askyesno(S("confirm"), S("confirm_delete", item=S("schedule"))):
                try:
                    conn = get_db()
                    try:
                        conn.execute("DELETE FROM scheduling WHERE id=?", (int(tree.item(sel[0],"values")[0]),))
                        conn.commit()
                    finally:
                        conn.close()
                    self.audit("Deleted schedule"); self.show_scheduling()
                except Exception as ex: messagebox.showerror(S("error"), str(ex))
        self.button(bf, S("edit_record", item=S("schedule")), edit).pack(side="left",padx=5,ipadx=10)
        self.button(bf, S("delete_record", item=S("schedule")), delete, bg="#e74c3c").pack(side="left",padx=5,ipadx=10)
        self.button(bf, S("refresh"), self.show_scheduling).pack(side="right",padx=5,ipadx=10)
        if tree is not None:
            tree.bind("<Double-1>", lambda e: edit())

    def _schedule_form(self, sid):
        S = self.tr
        win = tk.Toplevel(self.root); win.title(S("schedule")); win.geometry("520x560"); win.configure(bg=self.THEME["bg"])
        data = {}
        if sid:
            conn = get_db()
            try:
                row = conn.execute("SELECT * FROM scheduling WHERE id=?", (sid,)).fetchone()
                if row: data = dict(row)
            finally:
                conn.close()
        conn = get_db()
        try:
            stds = conn.execute("SELECT id,name FROM students WHERE status='Active' ORDER BY name").fetchall()
            instrs = conn.execute("SELECT id,name FROM instructors WHERE status='Active' ORDER BY name").fetchall()
            vehs = conn.execute("SELECT id,reg_no FROM vehicles ORDER BY reg_no").fetchall()
        finally:
            conn.close()
        fmain = tk.Frame(win, bg=self.THEME["bg"]); fmain.pack(fill="both",expand=True,padx=20,pady=10)
        def combo_row(row, label, values, current):
            self.label(fmain, label, bg=self.THEME["bg"]).grid(row=row, column=0, sticky="w", pady=4)
            var = tk.StringVar()
            cb = ttk.Combobox(fmain, textvariable=var, values=values, font=("Segoe UI",10), state="normal")
            cb.grid(row=row, column=1, sticky="ew", pady=4, padx=5)
            if current:
                var.set(current)
            return var, cb
        student_var, student_cb = combo_row(0, "Student", ["", *[f"{r[0]}:{r[1]}" for r in stds]],
                                f"{data.get('student_id')}:{next((r[1] for r in stds if r[0]==data.get('student_id')), '')}" if data.get("student_id") else "")
        self.attach_combo_suggestions(student_cb, lambda q: suggest_students(q, style="attendance", active_only=True))
        instructor_var, _instructor_cb = combo_row(1, "Instructor", ["", *[f"{r[0]}:{r[1]}" for r in instrs]],
                                f"{data.get('instructor_id')}:{next((r[1] for r in instrs if r[0]==data.get('instructor_id')), '')}" if data.get("instructor_id") else "")
        vehicle_var, _vehicle_cb = combo_row(2, "Vehicle", ["", *[f"{r[0]}:{r[1]}" for r in vehs]],
                                f"{data.get('vehicle_id')}:{next((r[1] for r in vehs if r[0]==data.get('vehicle_id')), '')}" if data.get("vehicle_id") else "")
        self.label(fmain, "Date (YYYY-MM-DD)", bg=self.THEME["bg"]).grid(row=3, column=0, sticky="w", pady=4)
        dv = tk.StringVar(value=data.get("date") or datetime.date.today().isoformat())
        self.date_entry(fmain, textvariable=dv).grid(row=3, column=1, sticky="ew", pady=4, padx=5)
        self.label(fmain, "Time (HH:MM)", bg=self.THEME["bg"]).grid(row=4, column=0, sticky="w", pady=4)
        tv = tk.StringVar(value=data.get("time") or "09:00")
        self.date_entry(fmain, mode="time", textvariable=tv).grid(row=4, column=1, sticky="ew", pady=4, padx=5)
        self.label(fmain, "Type", bg=self.THEME["bg"]).grid(row=5, column=0, sticky="w", pady=4)
        type_var = tk.StringVar(value=data.get("type") or "Driving")
        ttk.Combobox(fmain, textvariable=type_var, values=["Driving", "Trial", "Road", "Theory"],
                     state="normal").grid(row=5, column=1, sticky="ew", pady=4, padx=5)
        self.label(fmain, "Status", bg=self.THEME["bg"]).grid(row=6, column=0, sticky="w", pady=4)
        status_var = tk.StringVar(value=data.get("status") or "Scheduled")
        ttk.Combobox(fmain, textvariable=status_var, values=["Scheduled", "Completed", "Cancelled", "No Show"],
                     state="normal").grid(row=6, column=1, sticky="ew", pady=4, padx=5)
        self.label(fmain, "Notes", bg=self.THEME["bg"]).grid(row=7, column=0, sticky="w", pady=4)
        nv = tk.StringVar(value=data.get("notes") or "")
        self.entry(fmain, textvariable=nv).grid(row=7, column=1, sticky="ew", pady=4, padx=5)
        fmain.grid_columnconfigure(1, weight=1)

        def parse_id(value):
            return int(value.split(":")[0]) if value and ":" in value else None
        def save():
            try:
                conn = get_db()
                try:
                    values = (parse_id(student_var.get()), parse_id(instructor_var.get()), parse_id(vehicle_var.get()),
                              dv.get().strip(), tv.get().strip(), type_var.get(), status_var.get(), nv.get().strip())
                    if sid:
                        conn.execute("""UPDATE scheduling SET student_id=?,instructor_id=?,vehicle_id=?,date=?,time=?,
                                        type=?,status=?,notes=? WHERE id=?""", values + (sid,))
                    else:
                        conn.execute("""INSERT INTO scheduling(student_id,instructor_id,vehicle_id,date,time,type,status,notes)
                                        VALUES(?,?,?,?,?,?,?,?)""", values)
                    conn.commit()
                finally:
                    conn.close()
                self.audit(f"{'Updated' if sid else 'Created'} schedule")
                win.destroy(); self.show_scheduling()
            except Exception as ex:
                messagebox.showerror(S("error"), str(ex), parent=win)
        bf = tk.Frame(win, bg=self.THEME["bg"]); bf.pack(fill="x",padx=20,pady=10)
        self.button(bf, S("save"), save, font=("Segoe UI",11,"bold"), bg="#27ae60").pack(side="right",padx=5,ipadx=20,ipady=5)
        self.button(bf, S("cancel"), win.destroy, bg="#e74c3c").pack(side="right",padx=5,ipadx=20,ipady=5)

    # --- LICENSE TESTS ---
    def show_license(self):
        self.clear(); self.root.configure(bg=self.THEME["bg"]); self.sidebar("license"); m = self.main_area()
        S = self.tr
        h = self.header(m, S("license_tests"))
        self.button(h, "+ " + S("add_record", item=S("test")), lambda: self._license_form(None),
                    bg="#27ae60", font=("Segoe UI", 10, "bold")).pack(side="right", padx=10, pady=8, ipadx=10)
        self.button(h, "Statement", lambda: self._section_statement("tests"), bg="#2980b9",
                    font=("Segoe UI", 9, "bold")).pack(side="right", padx=5, pady=8, ipadx=10)
        conn = get_db(); c = conn.cursor()
        c.execute("""SELECT t.id, COALESCE(s.name,''), t.test_type, t.date, t.result,
                     COALESCE(t.score,''), COALESCE(t.notes,'')
                     FROM license_tests t LEFT JOIN students s ON t.student_id=s.id
                     ORDER BY t.date DESC, t.id DESC""")
        rows = c.fetchall(); conn.close()
        ef = tk.Frame(m, bg=self.THEME["bg"]); ef.pack(fill="both", expand=True, padx=20, pady=10)
        tree = None
        if rows:
            tree, vsb, hsb = self.tree(ef, ("ID", S("student_name"), "Type", "Date", "Result", "Score", "Notes"), rows)
            tree.pack(side="left", fill="both", expand=True); vsb.pack(side="right", fill="y"); hsb.pack(side="bottom", fill="x")
        else:
            self._empty_state(ef, S("no_tests_recorded"))
        bf = tk.Frame(m, bg=self.THEME["bg"]); bf.pack(fill="x", padx=20, pady=5)
        def selected_id():
            if tree is None:
                return None
            sel = tree.selection()
            return int(tree.item(sel[0], "values")[0]) if sel else None
        def edit():
            rid = selected_id()
            if rid is not None:
                self._license_form(rid)
        def delete():
            rid = selected_id()
            if rid is None:
                return
            if messagebox.askyesno(S("confirm"), S("confirm_delete", item=S("test"))):
                conn = get_db()
                try:
                    conn.execute("DELETE FROM license_tests WHERE id=?", (rid,))
                    conn.commit()
                finally:
                    conn.close()
                self.audit("Deleted license test")
                self.show_license()
        self.button(bf, S("edit_record", item=S("test")), edit).pack(side="left", padx=5, ipadx=10)
        self.button(bf, S("delete_record", item=S("test")), delete, bg="#e74c3c").pack(side="left", padx=5, ipadx=10)
        self.button(bf, S("refresh"), self.show_license).pack(side="right", padx=5, ipadx=10)
        if tree is not None:
            tree.bind("<Double-1>", lambda e: edit())

    def _license_form(self, test_id=None):
        S = self.tr
        win = tk.Toplevel(self.root)
        win.title(S("test")); win.geometry("520x520"); win.configure(bg=self.THEME["bg"])
        data = {}
        if test_id:
            conn = get_db()
            try:
                row = conn.execute("SELECT * FROM license_tests WHERE id=?", (test_id,)).fetchone()
                if row:
                    data = dict(row)
            finally:
                conn.close()
        conn = get_db()
        try:
            students = conn.execute("SELECT id,name,admission_no FROM students WHERE status='Active' ORDER BY name").fetchall()
        finally:
            conn.close()
        frm = tk.Frame(win, bg=self.THEME["bg"]); frm.pack(fill="both", expand=True, padx=20, pady=10)
        self.label(frm, S("student_name") + " *", bg=self.THEME["bg"]).grid(row=0, column=0, sticky="w", pady=4)
        sv = tk.StringVar()
        scb = ttk.Combobox(frm, textvariable=sv, state="normal",
                           values=[f"{r[0]}:{r[1]} ({r[2]})" for r in students])
        self.attach_combo_suggestions(scb, lambda q: suggest_students(q, style="picker"))
        scb.grid(row=0, column=1, sticky="ew", pady=4, padx=5)
        if data.get("student_id"):
            for r in students:
                if r[0] == data["student_id"]:
                    sv.set(f"{r[0]}:{r[1]} ({r[2]})")
        self.label(frm, "Test Type", bg=self.THEME["bg"]).grid(row=1, column=0, sticky="w", pady=4)
        type_var = tk.StringVar(value=data.get("test_type") or "Written")
        ttk.Combobox(frm, textvariable=type_var, values=["Written", "Trial", "Road", "Medical", "Interview"],
                     state="normal").grid(row=1, column=1, sticky="ew", pady=4, padx=5)
        self.label(frm, "Date", bg=self.THEME["bg"]).grid(row=2, column=0, sticky="w", pady=4)
        dv = tk.StringVar(value=data.get("date") or datetime.date.today().isoformat())
        self.date_entry(frm, textvariable=dv).grid(row=2, column=1, sticky="ew", pady=4, padx=5)
        self.label(frm, "Result", bg=self.THEME["bg"]).grid(row=3, column=0, sticky="w", pady=4)
        result_var = tk.StringVar(value=data.get("result") or "Pending")
        ttk.Combobox(frm, textvariable=result_var, values=["Pending", "Pass", "Fail", "Absent"],
                     state="normal").grid(row=3, column=1, sticky="ew", pady=4, padx=5)
        self.label(frm, "Score", bg=self.THEME["bg"]).grid(row=4, column=0, sticky="w", pady=4)
        score_var = tk.StringVar(value=str(data.get("score") or ""))
        self.entry(frm, textvariable=score_var).grid(row=4, column=1, sticky="ew", pady=4, padx=5)
        self.label(frm, "Notes", bg=self.THEME["bg"]).grid(row=5, column=0, sticky="w", pady=4)
        notes_var = tk.StringVar(value=data.get("notes") or "")
        self.entry(frm, textvariable=notes_var).grid(row=5, column=1, sticky="ew", pady=4, padx=5)
        frm.grid_columnconfigure(1, weight=1)
        def save():
            s_val = sv.get()
            if not s_val:
                messagebox.showwarning(S("warning"), S("select_student"), parent=win); return
            sid = int(s_val.split(":")[0])
            score = score_var.get().strip()
            try:
                score_val = float(score) if score else None
            except ValueError:
                messagebox.showwarning(S("warning"), "Score must be a number.", parent=win); return
            conn = get_db()
            try:
                if test_id:
                    conn.execute("""UPDATE license_tests SET student_id=?,test_type=?,date=?,result=?,score=?,notes=?
                                    WHERE id=?""",
                                 (sid, type_var.get(), dv.get().strip(), result_var.get(), score_val,
                                  notes_var.get().strip(), test_id))
                else:
                    conn.execute("""INSERT INTO license_tests(student_id,test_type,date,result,score,notes)
                                    VALUES(?,?,?,?,?,?)""",
                                 (sid, type_var.get(), dv.get().strip(), result_var.get(), score_val,
                                  notes_var.get().strip()))
                conn.commit()
            except Exception as ex:
                conn.rollback(); messagebox.showerror(S("error"), str(ex), parent=win); return
            finally:
                conn.close()
            self.audit(f"{'Updated' if test_id else 'Added'} license test")
            win.destroy(); self.show_license()
        bf = tk.Frame(win, bg=self.THEME["bg"]); bf.pack(fill="x", padx=20, pady=10)
        self.button(bf, S("save"), save, font=("Segoe UI", 11, "bold"), bg="#27ae60").pack(side="right", padx=5, ipadx=20, ipady=5)
        self.button(bf, S("cancel"), win.destroy, bg="#e74c3c").pack(side="right", padx=5, ipadx=20, ipady=5)

    # --- ACCOUNTING ---
    def _stmt_bounds(self, preset):
        today = datetime.date.today()
        if preset == "today":
            return today, today
        if preset == "week":
            return today - datetime.timedelta(days=today.weekday()), today
        if preset == "month":
            return today.replace(day=1), today
        if preset == "prev":
            last = today.replace(day=1) - datetime.timedelta(days=1)
            return last.replace(day=1), last
        if preset == "year":
            return today.replace(month=1, day=1), today
        return None

    def _stmt_data(self, d1, d2, category=None):
        conn = get_db()
        try:
            def total(sql, args=()):
                return float(conn.execute(sql, args).fetchone()[0] or 0)
            exp_where = " AND COALESCE(NULLIF(category,''),'Other')=?" if category else ""
            exp_args = (category,) if category else ()
            fees = total("SELECT COALESCE(SUM(amount),0) FROM payments WHERE status='Posted' AND date BETWEEN ? AND ?", (d1, d2))
            exp = total("SELECT COALESCE(SUM(amount),0) FROM expenses WHERE date BETWEEN ? AND ?" + exp_where,
                        (d1, d2) + exp_args)
            opening = (total("SELECT COALESCE(SUM(amount),0) FROM payments WHERE status='Posted' AND date < ?", (d1,))
                       - total("SELECT COALESCE(SUM(amount),0) FROM expenses WHERE date < ?" + exp_where,
                               (d1,) + exp_args))
            receipts = int(total("SELECT COUNT(*) FROM payments WHERE status='Posted' AND date BETWEEN ? AND ?", (d1, d2)))
            due = total("SELECT COALESCE(SUM(due),0) FROM billing WHERE due > 0")
            daily = conn.execute(
                """SELECT d, SUM(inc), SUM(ex) FROM (
                     SELECT date AS d, amount AS inc, 0 AS ex FROM payments
                       WHERE status='Posted' AND date BETWEEN ? AND ?
                     UNION ALL
                     SELECT date AS d, 0 AS inc, amount AS ex FROM expenses
                       WHERE date BETWEEN ? AND ?""" + exp_where +
                """ ) GROUP BY d ORDER BY d""", (d1, d2, d1, d2) + exp_args).fetchall()
        finally:
            conn.close()
        return {"opening": opening, "fees": fees, "expenses": exp, "net": fees - exp,
                "closing": opening + fees - exp, "receipts": receipts, "due": due,
                "category": category or "",
                "daily": [(r[0], float(r[1] or 0), float(r[2] or 0)) for r in daily]}

    def _export_statement(self):
        try:
            from reportlab.lib.pagesizes import A4
            from reportlab.pdfgen import canvas as pdfcanvas
            d1 = datetime.date.today().replace(day=1).isoformat()
            data = self._stmt_data(d1, datetime.date.today().isoformat())
            path = filedialog.asksaveasfilename(defaultextension=".pdf", filetypes=[("PDF", "*.pdf")],
                                                initialfile=f"statement-{d1}.pdf")
            if not path:
                return
            c = pdfcanvas.Canvas(path, pagesize=A4)
            w, h = A4
            c.setFont("Helvetica-Bold", 16)
            c.drawString(50, h - 60, BUSINESS_NAME)
            c.setFont("Helvetica", 11)
            c.drawString(50, h - 80, f"Namaste Accounting - Statement {d1} to {datetime.date.today().isoformat()}")
            rows = [("Opening", data["opening"]), ("Income", data["fees"]), ("Expenses", data["expenses"]),
                    ("Net", data["net"]), ("Closing", data["closing"]), ("Receivables", data["due"])]
            y = h - 120
            for lbl, val in rows:
                c.drawString(50, y, lbl)
                c.drawRightString(w - 50, y, f"NPR {val:,.2f}")
                y -= 20
            issued_by = str((self.user or {}).get("full_name") or (self.user or {}).get("username") or "")
            if issued_by:
                y -= 20
                c.drawString(50, y, "Issued by: " + issued_by[:80])
            c.showPage(); c.save()
            messagebox.showinfo("Statement", "Saved:\n" + path)
        except Exception as ex:
            messagebox.showerror("Statement", str(ex))

    def _view_statement_pdf(self, from_v=None, to_v=None, category_v=None):
        """Render the selected statement period to a temporary PDF and open it."""
        try:
            import os, tempfile
            from reportlab.lib.pagesizes import A4
            from reportlab.pdfgen import canvas as pdfcanvas
            today = datetime.date.today()
            d1 = from_v.get().strip() if from_v else today.replace(day=1).isoformat()
            d2 = to_v.get().strip() if to_v else today.isoformat()
            category = (category_v.get().strip() if category_v else "") or None
            if category == "All categories":
                category = None
            try:
                a = datetime.date.fromisoformat(d1); b = datetime.date.fromisoformat(d2)
            except Exception:
                messagebox.showwarning("Statement", "Use dates as YYYY-MM-DD.")
                return
            if b < a:
                a, b = b, a
            d1, d2 = a.isoformat(), b.isoformat()
            data = self._stmt_data(d1, d2, category)
            suffix = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in (category or "all"))[:40]
            path = os.path.join(tempfile.gettempdir(), f"namaste-statement-{d1}_{d2}_{suffix}.pdf")
            c = pdfcanvas.Canvas(path, pagesize=A4)
            w, h = A4
            c.setFont("Helvetica-Bold", 16)
            c.drawString(50, h - 60, BUSINESS_NAME)
            c.setFont("Helvetica", 11)
            title = f"Namaste Accounting - Statement {d1} to {d2}"
            if category:
                title += " - " + category
            c.drawString(50, h - 80, title)
            y = h - 115
            for lbl, val in (("Opening", data["opening"]), ("Income", data["fees"]),
                             ("Expenses", data["expenses"]), ("Net", data["net"]),
                             ("Closing", data["closing"]), ("Receivables", data["due"])):
                c.drawString(50, y, lbl)
                c.drawRightString(w - 50, y, f"NPR {val:,.2f}")
                y -= 20
            issued_by = str((self.user or {}).get("full_name") or (self.user or {}).get("username") or "")
            if issued_by:
                y -= 20
                c.drawString(50, y, "Issued by: " + issued_by[:80])
            c.showPage(); c.save()
            self._view_pdf(path, f"Namaste Accounting — Statement {d1} to {d2}")
        except Exception as ex:
            messagebox.showerror("Statement", str(ex))

    _STMT_KINDS = {
        "payments": {
            "title": "Namaste Accounting - Payments Statement",
            "cols": ("Date", "Student", "Course", "Amount", "Method", "Receipt", "Status"),
            "sql": """SELECT p.date, COALESCE(s.name,''), COALESCE(c.name,''), p.amount,
                             COALESCE(p.method,''), COALESCE(p.receipt_no,''), COALESCE(p.status,'Posted')
                        FROM payments p LEFT JOIN students s ON s.id=p.student_id
                        LEFT JOIN courses c ON c.id=p.course_id
                       WHERE p.date BETWEEN ? AND ? ORDER BY p.date, p.id""",
            "dates": "SELECT DISTINCT date FROM payments WHERE date LIKE ?",
            "series": """SELECT date, SUM(amount) FROM payments WHERE status='Posted'
                           AND date BETWEEN ? AND ? GROUP BY date ORDER BY date""",
            "kpi": ("Period received", "Receipts", "Average receipt", "Outstanding fees"),
        },
        "billing": {
            "title": "Namaste Accounting - Income Statement",
            "cols": ("Date", "Invoice", "Student", "Total", "Paid", "Due", "Status"),
            "sql": """SELECT b.date, COALESCE(b.invoice_no,''), COALESCE(s.name,''),
                             COALESCE(b.total,0), COALESCE(b.paid,0), COALESCE(b.due,0), COALESCE(b.status,'Issued')
                        FROM billing b LEFT JOIN students s ON s.id=b.student_id
                       WHERE b.date BETWEEN ? AND ? ORDER BY b.date, b.id""",
            "dates": "SELECT DISTINCT date FROM billing WHERE date LIKE ?",
            "series": """SELECT date, SUM(COALESCE(total,0)) FROM billing
                           WHERE date BETWEEN ? AND ? GROUP BY date ORDER BY date""",
            "kpi": ("Billed", "Paid", "Due", "Invoices"),
        },
        "expenses": {
            "title": "Namaste Accounting - Expenses Statement",
            "cols": ("Date", "Category", "Vendor", "Amount", "Method"),
            "sql": """SELECT e.date, COALESCE(e.category,''),
                             COALESCE(e.vendor,''), e.amount, COALESCE(e.method,'Cash')
                        FROM expenses e WHERE e.date BETWEEN ? AND ?
                       ORDER BY e.date, e.id""",
            "dates": "SELECT DISTINCT date FROM expenses WHERE date LIKE ?",
            "series": """SELECT date, SUM(amount) FROM expenses
                           WHERE date BETWEEN ? AND ? GROUP BY date ORDER BY date""",
            "kpi": ("Period spent", "Entries", "Average expense", "Top category"),
        },
        "students": {
            "title": "Namaste Student - Enrollment Statement",
            "cols": ("Start", "Student", "Course", "Total fee", "Paid", "Balance", "Status"),
            "sql": """SELECT sc.start_date, COALESCE(s.name,''), COALESCE(c.name,''),
                             COALESCE(sc.total_fee, sc.fee, 0), COALESCE(sc.deposit, 0),
                             COALESCE(sc.balance, 0), COALESCE(sc.status,'')
                        FROM student_courses sc LEFT JOIN students s ON s.id=sc.student_id
                        LEFT JOIN courses c ON c.id=sc.course_id
                       WHERE sc.start_date BETWEEN ? AND ? ORDER BY sc.start_date""",
            "dates": "SELECT DISTINCT start_date FROM student_courses WHERE start_date LIKE ?",
            "series": """SELECT start_date, COUNT(*) FROM student_courses
                           WHERE start_date BETWEEN ? AND ? GROUP BY start_date ORDER BY start_date""",
            "kpi": ("Enrollments", "Active now", "Course fee", "Balance due"),
        },
        "attendance": {
            "title": "Namaste Student - Attendance Statement",
            "cols": ("Date", "Student", "Status", "Check-in", "Check-out"),
            "sql": """SELECT a.date, COALESCE(s.name,''), COALESCE(a.status,''),
                             COALESCE(a.check_in,''), COALESCE(a.check_out,'')
                        FROM daily_attendance a LEFT JOIN students s ON s.id=a.student_id
                       WHERE a.date BETWEEN ? AND ? ORDER BY a.date, a.id""",
            "dates": "SELECT DISTINCT date FROM daily_attendance WHERE date LIKE ?",
            "series": """SELECT date, COUNT(*) FROM daily_attendance
                           WHERE status='Present' AND date BETWEEN ? AND ?
                           GROUP BY date ORDER BY date""",
            "kpi": ("Present", "Absent", "Attendance %", "Days marked"),
        },
        "tests": {
            "title": "Namaste Student - License Test Statement",
            "cols": ("Date", "Student", "Type", "Result", "Score", "Notes"),
            "sql": """SELECT t.date, COALESCE(s.name,''), COALESCE(t.test_type,''),
                             COALESCE(t.result,''), COALESCE(t.score,''), COALESCE(t.notes,'')
                        FROM license_tests t LEFT JOIN students s ON s.id=t.student_id
                       WHERE t.date BETWEEN ? AND ? ORDER BY t.date, t.id""",
            "dates": "SELECT DISTINCT date FROM license_tests WHERE date LIKE ?",
            "series": """SELECT date, COUNT(*) FROM license_tests
                           WHERE date BETWEEN ? AND ? GROUP BY date ORDER BY date""",
            "kpi": ("Tests", "Passed", "Failed", "Pass rate"),
        },
        "incomes": {
            "title": "Namaste Accounting - Income Statement",
            "cols": ("Date", "Category", "Source", "Amount", "Method"),
            "sql": """SELECT i.date, COALESCE(i.category,''), COALESCE(i.source,''),
                             i.amount, COALESCE(i.method,'')
                        FROM incomes i WHERE i.date BETWEEN ? AND ?
                       ORDER BY i.date, i.id""",
            "dates": "SELECT DISTINCT date FROM incomes WHERE date LIKE ?",
            "series": """SELECT date, SUM(amount) FROM incomes
                           WHERE date BETWEEN ? AND ? GROUP BY date ORDER BY date""",
            "kpi": ("Period income", "Entries", "Average income", "Top category"),
        },
        "inquiries": {
            "title": "Namaste Student - Inquiry Statement",
            "cols": ("Follow-up", "Name", "Phone", "Course", "Source", "Status"),
            "sql": """SELECT COALESCE(i.follow_up_date,''), COALESCE(i.name,''), COALESCE(i.phone,''),
                             COALESCE(i.interested_course,''), COALESCE(i.source,''), COALESCE(i.status,'')
                        FROM inquiries i WHERE COALESCE(i.follow_up_date,'') BETWEEN ? AND ?
                       ORDER BY i.follow_up_date, i.id""",
            "dates": "SELECT DISTINCT follow_up_date FROM inquiries WHERE follow_up_date LIKE ?",
            "series": """SELECT follow_up_date, COUNT(*) FROM inquiries
                           WHERE follow_up_date BETWEEN ? AND ?
                           GROUP BY follow_up_date ORDER BY follow_up_date""",
            "kpi": ("Inquiries", "Joined", "Following up", "Lost"),
        },
        "assets": {
            "title": "Namaste Accounting - Assets Statement",
            "cols": ("Purchased", "Asset #", "Name", "Category", "Cost", "Status"),
            "sql": """SELECT COALESCE(a.purchase_date,''), COALESCE(a.asset_no,''), COALESCE(a.name,''),
                             COALESCE(a.category,''), COALESCE(a.cost,0), COALESCE(a.status,'')
                        FROM assets a WHERE COALESCE(a.purchase_date,'') BETWEEN ? AND ?
                       ORDER BY a.purchase_date, a.id""",
            "dates": "SELECT DISTINCT purchase_date FROM assets WHERE purchase_date LIKE ?",
            "series": """SELECT purchase_date, SUM(COALESCE(cost,0)) FROM assets
                           WHERE purchase_date BETWEEN ? AND ?
                           GROUP BY purchase_date ORDER BY purchase_date""",
            "kpi": ("Assets", "Purchase value", "Active", "Average cost"),
        },
        "certificates": {
            "title": "Namaste Student - Certificate Statement",
            "cols": ("Issued", "Student", "Type", "Cert #"),
            "sql": """SELECT COALESCE(c.issue_date,''), COALESCE(s.name,''),
                             COALESCE(c.type,''), COALESCE(c.cert_no,'')
                        FROM certificates c LEFT JOIN students s ON s.id=c.student_id
                       WHERE COALESCE(c.issue_date,'') BETWEEN ? AND ?
                       ORDER BY c.issue_date, c.id""",
            "dates": "SELECT DISTINCT issue_date FROM certificates WHERE issue_date LIKE ?",
            "series": """SELECT issue_date, COUNT(*) FROM certificates
                           WHERE issue_date BETWEEN ? AND ?
                           GROUP BY issue_date ORDER BY issue_date""",
            "kpi": ("Issued", "Types", "Students", "Latest"),
        },
    }

    @staticmethod
    def _write_statement_csv(path, columns, rows, issued_by):
        with open(path, "w", newline="", encoding="utf-8-sig") as fh:
            writer = csv.writer(fh)
            writer.writerow(columns)
            writer.writerows(rows)
            if issued_by:
                writer.writerow([])
                writer.writerow(("Issued by", issued_by))

    def _section_statement(self, kind, from_date=None, to_date=None):
        spec = self._STMT_KINDS[kind]
        MONTHS = ("January", "February", "March", "April", "May", "June", "July",
                  "August", "September", "October", "November", "December")
        win = tk.Toplevel(self.root)
        win.title(spec["title"])
        win.geometry("1080x720")
        win.configure(bg=self.THEME["bg"])
        win.transient(self.root)
        top = tk.Frame(win, bg=self.THEME["bg"]); top.pack(fill="x", padx=14, pady=(10, 4))
        self.label(top, spec["title"], font=("Segoe UI", 14, "bold")).pack(side="left")
        d1v = tk.StringVar(value=from_date or datetime.date.today().replace(day=1).isoformat())
        d2v = tk.StringVar(value=to_date or datetime.date.today().isoformat())
        bar = tk.Frame(win, bg=self.THEME["bg"]); bar.pack(fill="x", padx=14)
        self.label(bar, "From").pack(side="left")
        self.date_entry(bar, textvariable=d1v, width=12).pack(side="left", padx=(4, 10))
        self.label(bar, "To").pack(side="left")
        self.date_entry(bar, textvariable=d2v, width=12).pack(side="left", padx=(4, 10))
        kpi = tk.Frame(win, bg=self.THEME["bg"]); kpi.pack(fill="x", padx=14, pady=6)
        kpi_vals = []
        for i, (cl, lbl) in enumerate(zip(("#27ae60", "#2980b9", "#e67e22", "#8e44ad"), spec["kpi"])):
            f = tk.Frame(kpi, bg=cl); f.grid(row=0, column=i, padx=5, sticky="nsew")
            kpi.grid_columnconfigure(i, weight=1)
            self.label(f, lbl, font=("Segoe UI", 9), fg="white", bg=cl).pack(anchor="w", padx=10, pady=(5, 0))
            v = self.label(f, "-", font=("Segoe UI", 13, "bold"), fg="white", bg=cl)
            v.pack(anchor="w", padx=10, pady=(0, 5))
            kpi_vals.append(v)
        body = tk.Frame(win, bg=self.THEME["bg"]); body.pack(fill="both", expand=True, padx=14, pady=(2, 12))
        tbl = tk.Frame(body, bg=self.THEME["bg"]); tbl.pack(side="left", fill="both", expand=True)
        chartf = tk.Frame(tbl, bg=self.THEME["bg"]); chartf.pack(fill="x")
        rowsf = tk.Frame(tbl, bg=self.THEME["bg"]); rowsf.pack(fill="both", expand=True)
        right = tk.Frame(body, bg=self.THEME["card"]); right.pack(side="right", fill="y", padx=(10, 0))
        cal_state = {"y": datetime.date.today().year, "m": datetime.date.today().month}

        def kpis(conn, d1, d2):
            if kind == "payments":
                r = conn.execute("""SELECT COUNT(*), COALESCE(SUM(amount),0), COALESCE(AVG(amount),0)
                                      FROM payments WHERE status='Posted' AND date BETWEEN ? AND ?""",
                                 (d1, d2)).fetchone()
                due = conn.execute("SELECT COALESCE(SUM(balance),0) FROM student_courses WHERE status='Active'").fetchone()[0] or 0
                return [f"Rs. {float(r[1]):,.2f}", str(int(r[0])), f"Rs. {float(r[2]):,.2f}", f"Rs. {float(due):,.2f}"]
            if kind == "billing":
                r = conn.execute("""SELECT COALESCE(SUM(total),0), COALESCE(SUM(paid),0), COALESCE(SUM(due),0), COUNT(*)
                                      FROM billing WHERE date BETWEEN ? AND ?""", (d1, d2)).fetchone()
                return [f"Rs. {float(r[0]):,.2f}", f"Rs. {float(r[1]):,.2f}", f"Rs. {float(r[2]):,.2f}", str(int(r[3]))]
            if kind == "expenses":
                r = conn.execute("""SELECT COALESCE(SUM(amount),0), COUNT(*), COALESCE(AVG(amount),0)
                                      FROM expenses WHERE date BETWEEN ? AND ?""", (d1, d2)).fetchone()
                t = conn.execute("""SELECT COALESCE(category,'Uncategorised') FROM expenses
                                     WHERE date BETWEEN ? AND ? GROUP BY category
                                     ORDER BY SUM(amount) DESC LIMIT 1""", (d1, d2)).fetchone()
                return [f"Rs. {float(r[0]):,.2f}", str(int(r[1])), f"Rs. {float(r[2]):,.2f}", t[0] if t else "-"]
            if kind == "attendance":
                r = conn.execute("""SELECT SUM(CASE WHEN status='Present' THEN 1 ELSE 0 END),
                                           SUM(CASE WHEN status!='Present' THEN 1 ELSE 0 END),
                                           COUNT(*), COUNT(DISTINCT date)
                                      FROM daily_attendance WHERE date BETWEEN ? AND ?""", (d1, d2)).fetchone()
                pres, absn, tot = int(r[0] or 0), int(r[1] or 0), int(r[2] or 0)
                pct = f"{(pres * 100.0 / tot):.1f}%" if tot else "-"
                return [str(pres), str(absn), pct, str(int(r[3] or 0))]
            if kind == "tests":
                r = conn.execute("""SELECT COUNT(*),
                                           SUM(CASE WHEN LOWER(result) LIKE 'pass%' THEN 1 ELSE 0 END),
                                           SUM(CASE WHEN LOWER(result) LIKE 'fail%' THEN 1 ELSE 0 END)
                                      FROM license_tests WHERE date BETWEEN ? AND ?""", (d1, d2)).fetchone()
                tot, ps, fl = int(r[0] or 0), int(r[1] or 0), int(r[2] or 0)
                pr = f"{(ps * 100.0 / tot):.1f}%" if tot else "-"
                return [str(tot), str(ps), str(fl), pr]
            if kind == "incomes":
                r = conn.execute("""SELECT COALESCE(SUM(amount),0), COUNT(*), COALESCE(AVG(amount),0)
                                      FROM incomes WHERE date BETWEEN ? AND ?""", (d1, d2)).fetchone()
                t = conn.execute("""SELECT COALESCE(category,'Uncategorised') FROM incomes
                                     WHERE date BETWEEN ? AND ? GROUP BY category
                                     ORDER BY SUM(amount) DESC LIMIT 1""", (d1, d2)).fetchone()
                return [f"Rs. {float(r[0]):,.2f}", str(int(r[1])), f"Rs. {float(r[2]):,.2f}", t[0] if t else "-"]
            if kind == "inquiries":
                r = conn.execute("""SELECT COUNT(*),
                                           SUM(CASE WHEN LOWER(COALESCE(status,'')) LIKE 'joined%' THEN 1 ELSE 0 END),
                                           SUM(CASE WHEN LOWER(COALESCE(status,'')) LIKE 'follow%' THEN 1 ELSE 0 END),
                                           SUM(CASE WHEN LOWER(COALESCE(status,'')) LIKE 'lost%' THEN 1 ELSE 0 END)
                                      FROM inquiries WHERE COALESCE(follow_up_date,'') BETWEEN ? AND ?""", (d1, d2)).fetchone()
                return [str(int(r[0] or 0)), str(int(r[1] or 0)), str(int(r[2] or 0)), str(int(r[3] or 0))]
            if kind == "assets":
                r = conn.execute("""SELECT COUNT(*), COALESCE(SUM(COALESCE(cost,0)),0),
                                           SUM(CASE WHEN LOWER(COALESCE(status,'')) IN ('active','in use','in-use') THEN 1 ELSE 0 END),
                                           COALESCE(AVG(COALESCE(cost,0)),0)
                                      FROM assets WHERE COALESCE(purchase_date,'') BETWEEN ? AND ?""", (d1, d2)).fetchone()
                return [str(int(r[0] or 0)), f"Rs. {float(r[1] or 0):,.2f}", str(int(r[2] or 0)), f"Rs. {float(r[3] or 0):,.2f}"]
            if kind == "certificates":
                r = conn.execute("""SELECT COUNT(*), COUNT(DISTINCT type), COUNT(DISTINCT student_id), MAX(issue_date)
                                      FROM certificates WHERE COALESCE(issue_date,'') BETWEEN ? AND ?""", (d1, d2)).fetchone()
                return [str(int(r[0] or 0)), str(int(r[1] or 0)), str(int(r[2] or 0)), r[3] or "-"]
            r = conn.execute("""SELECT COUNT(*), COALESCE(SUM(COALESCE(total_fee, fee, 0)),0), COALESCE(SUM(balance),0)
                                  FROM student_courses WHERE start_date BETWEEN ? AND ?""", (d1, d2)).fetchone()
            active = conn.execute("SELECT COUNT(*) FROM student_courses WHERE status='Active'").fetchone()[0] or 0
            return [str(int(r[0])), str(int(active)), f"Rs. {float(r[1]):,.2f}", f"Rs. {float(r[2]):,.2f}"]

        def refresh():
            d1, d2 = d1v.get().strip(), d2v.get().strip()
            try:
                datetime.date.fromisoformat(d1); datetime.date.fromisoformat(d2)
            except ValueError:
                messagebox.showwarning("Statement", "Dates must be YYYY-MM-DD.", parent=win)
                return
            conn = get_db()
            try:
                rows = conn.execute(spec["sql"], (d1, d2)).fetchall()
                vals = kpis(conn, d1, d2)
                series = conn.execute(spec["series"], (d1, d2)).fetchall()
            except Exception as ex:
                messagebox.showerror("Statement", str(ex), parent=win)
                return
            finally:
                conn.close()
            for v, val in zip(kpi_vals, vals):
                v.config(text=val)
            for w in chartf.winfo_children():
                w.destroy()
            self._draw_bar_chart(chartf, series, "#e74c3c" if kind == "expenses" else "#2980b9", height=140)
            for w in rowsf.winfo_children():
                w.destroy()
            if rows:
                tree, vsb, hsb = self.tree(rowsf, spec["cols"], rows)
                tree.pack(side="left", fill="both", expand=True)
                vsb.pack(side="right", fill="y"); hsb.pack(side="bottom", fill="x")
            else:
                self._empty_state(rowsf, "No records in this period.")

        def set_preset(key):
            b = self._stmt_bounds(key)
            if b:
                d1v.set(b[0].isoformat()); d2v.set(b[1].isoformat()); refresh()

        for text, key in (("Today", "today"), ("This week", "week"), ("This month", "month"),
                          ("Prev month", "prev"), ("This year", "year")):
            self.button(bar, text, lambda k=key: set_preset(k), bg=self.THEME["accent"],
                        font=("Segoe UI", 8)).pack(side="left", padx=2)
        self.button(bar, "Apply", refresh, bg="#27ae60", font=("Segoe UI", 9, "bold")).pack(side="left", padx=(8, 0), ipadx=8)

        def busy_dates():
            conn = get_db()
            try:
                like = f"{cal_state['y']:04d}-{cal_state['m']:02d}-%"
                return {r[0] for r in conn.execute(spec["dates"], (like,)).fetchall()}
            except Exception:
                return set()
            finally:
                conn.close()

        def draw_cal():
            for w in right.winfo_children():
                w.destroy()
            hdr = tk.Frame(right, bg=self.THEME["card"]); hdr.pack(fill="x", padx=6, pady=(6, 2))
            def shift(delta):
                m, y = cal_state["m"] + delta, cal_state["y"]
                if m < 1: m, y = 12, y - 1
                elif m > 12: m, y = 1, y + 1
                cal_state["m"], cal_state["y"] = m, y
                draw_cal()
            self.button(hdr, "<", lambda: shift(-1), font=("Segoe UI", 8)).pack(side="left")
            self.label(hdr, f"{MONTHS[cal_state['m'] - 1]} {cal_state['y']}",
                       font=("Segoe UI", 10, "bold"), bg=self.THEME["card"]).pack(side="left", expand=True)
            self.button(hdr, ">", lambda: shift(1), font=("Segoe UI", 8)).pack(side="right")
            grid = tk.Frame(right, bg=self.THEME["card"]); grid.pack(padx=6, pady=(0, 6))
            for i, wd in enumerate(("Mo", "Tu", "We", "Th", "Fr", "Sa", "Su")):
                self.label(grid, wd, font=("Segoe UI", 8, "bold")).grid(row=0, column=i, padx=1)
            first = datetime.date(cal_state["y"], cal_state["m"], 1)
            ny, nm = (cal_state["y"] + 1, 1) if cal_state["m"] == 12 else (cal_state["y"], cal_state["m"] + 1)
            days = (datetime.date(ny, nm, 1) - datetime.timedelta(days=1)).day
            busy = busy_dates()
            row, col = 1, first.weekday()
            for day in range(1, days + 1):
                ds = datetime.date(cal_state["y"], cal_state["m"], day).isoformat()
                hit = ds in busy
                tk.Button(grid, text=str(day), width=3, relief=tk.FLAT, cursor="hand2",
                          bg=self.THEME["accent"] if hit else self.THEME["input"],
                          fg="white" if hit else self.THEME["fg"],
                          font=("Segoe UI", 9, "bold" if hit else "normal"),
                          command=lambda d=day: (d1v.set(datetime.date(cal_state["y"], cal_state["m"], d).isoformat()),
                                                 d2v.set(d1v.get()), refresh())
                          ).grid(row=row, column=col, padx=1, pady=1)
                col += 1
                if col > 6:
                    col = 0; row += 1

        def export_csv():
            path = filedialog.asksaveasfilename(
                defaultextension=".csv", filetypes=[("CSV", "*.csv")],
                initialfile=f"{kind}-statement-{d1v.get()}-to-{d2v.get()}.csv", parent=win)
            if not path:
                return
            try:
                conn = get_db()
                try:
                    rows = conn.execute(spec["sql"], (d1v.get().strip(), d2v.get().strip())).fetchall()
                finally:
                    conn.close()
                issued_by = str((self.user or {}).get("full_name") or (self.user or {}).get("username") or "")
                self._write_statement_csv(path, spec["cols"], rows, issued_by)
                messagebox.showinfo("Statement", "Saved:\n" + path, parent=win)
            except Exception as ex:
                messagebox.showerror("Statement", str(ex), parent=win)

        self.button(win, "Export CSV", export_csv, font=("Segoe UI", 9, "bold")).place(relx=1.0, rely=1.0, anchor="se", x=-14, y=-10)
        draw_cal()
        refresh()

    def show_accounting(self):
        self.clear(); self.root.configure(bg=self.THEME["bg"]); self.sidebar("accounting"); m = self.main_area()
        S = self.tr
        self.header(m, "Namaste Accounting")
        bar = tk.Frame(m, bg=self.THEME["bg"]); bar.pack(fill="x", padx=20, pady=(6, 2))
        self.label(bar, "Statement period:", font=("Segoe UI",9,"bold")).pack(side="left", padx=(0, 8))
        today = datetime.date.today()
        from_v = tk.StringVar(value=today.replace(day=1).isoformat())
        to_v = tk.StringVar(value=today.isoformat())
        conn = get_db(); c = conn.cursor()
        c.execute("SELECT DISTINCT COALESCE(NULLIF(category,''),'Other') FROM expenses ORDER BY 1")
        expense_categories = [str(r[0]) for r in c.fetchall()]
        conn.close()
        cat_v = tk.StringVar(value="All categories")
        stub = tk.Frame(m, bg=self.THEME["bg"]); stub.pack(fill="both", expand=True, padx=20, pady=(0, 6))
        chart = tk.Canvas(stub, bg=self.THEME["card"], height=110, highlightthickness=0)

        def draw_stmt():
            for w in stub.winfo_children():
                if w is not chart:
                    w.destroy()
            try:
                d1 = datetime.date.fromisoformat(from_v.get().strip())
                d2 = datetime.date.fromisoformat(to_v.get().strip())
            except Exception:
                messagebox.showwarning(S("warning"), "Use dates as YYYY-MM-DD.")
                return
            if d2 < d1:
                d1, d2 = d2, d1
            category = cat_v.get().strip()
            if category == "All categories":
                category = ""
            data = self._stmt_data(d1.isoformat(), d2.isoformat(), category or None)
            kf = tk.Frame(stub, bg=self.THEME["bg"]); kf.pack(fill="x")
            kpis = [("Opening", data["opening"], "#5d6d7e"), ("Income", data["fees"], "#27ae60"),
                    ("Expenses", data["expenses"], "#e74c3c"), ("Net", data["net"], "#8e44ad"),
                    ("Closing", data["closing"], "#2980b9"), ("Receivables", data["due"], "#e67e22"),
                    ("Receipts", data["receipts"], "#16a085")]
            for i, (lbl, val, color) in enumerate(kpis):
                text = f"{val:,.0f}" if lbl == "Receipts" else f"Rs. {val:,.2f}"
                self.card(kf, color, lbl, text).grid(row=0, column=i, padx=3, sticky="nsew")
                kf.grid_columnconfigure(i, weight=1)
            cat_note = " - " + category if category else ""
            self.label(stub, f"Daily movement  {d1.isoformat()} to {d2.isoformat()}{cat_note}",
                       font=("Segoe UI",9,"bold")).pack(anchor="w", pady=(6, 2))
            chart.pack(fill="x"); chart.delete("all"); chart.update_idletasks()
            width = max(chart.winfo_width(), 700); height = 110
            rows = data["daily"] or [(d1.isoformat(), 0.0, 0.0)]
            peak = max([max(r[1], r[2]) for r in rows] + [1.0])
            slot = width / max(len(rows), 1)
            for i, (day, inc, ex) in enumerate(rows):
                x = i * slot + slot * 0.15
                bw = max(slot * 0.32, 2)
                ih = (height - 26) * (inc / peak); eh = (height - 26) * (ex / peak)
                chart.create_rectangle(x, height - 18 - ih, x + bw, height - 18, fill="#27ae60", outline="")
                chart.create_rectangle(x + bw + 2, height - 18 - eh, x + bw * 2 + 2, height - 18, fill="#e74c3c", outline="")
                if len(rows) <= 16:
                    chart.create_text(x + bw, height - 8, text=str(day)[5:], fill=self.THEME["fg"], font=("Segoe UI",6))
            th = tk.Frame(stub, bg=self.THEME["bg"]); th.pack(fill="x", pady=(4, 0))
            t, vsb, hsb = self.tree(th, ("Date", "Income", "Expenses", "Net"))
            t.configure(height=5)
            for day, inc, ex in data["daily"]:
                t.insert("", "end", values=(day, f"{inc:,.2f}", f"{ex:,.2f}", f"{inc-ex:,.2f}"))
            if not data["daily"]:
                t.insert("", "end", values=("No movement in this period", "", "", ""))
            t.pack(side="left", fill="both", expand=True); vsb.pack(side="right", fill="y"); hsb.pack(side="bottom", fill="x")

        def preset(key):
            def apply():
                bounds = self._stmt_bounds(key)
                if bounds:
                    from_v.set(bounds[0].isoformat()); to_v.set(bounds[1].isoformat()); draw_stmt()
            return apply

        for key, text in (("today", "Today"), ("week", "This week"), ("month", "This month"),
                          ("prev", "Previous month"), ("year", "This year")):
            self.button(bar, text, preset(key), font=("Segoe UI",8)).pack(side="left", padx=2)
        self.date_entry(bar, textvariable=from_v, width=11).pack(side="left", padx=(10, 2))
        self.label(bar, "to").pack(side="left")
        self.date_entry(bar, textvariable=to_v, width=11).pack(side="left", padx=2)
        self.label(bar, "Category:", font=("Segoe UI",9,"bold")).pack(side="left", padx=(10, 4))
        cat_cb = ttk.Combobox(bar, textvariable=cat_v, values=["All categories"] + expense_categories,
                              width=18, state="readonly", font=("Segoe UI",8))
        cat_cb.pack(side="left", padx=2)
        cat_cb.bind("<<ComboboxSelected>>", lambda _e: draw_stmt())
        self.button(bar, "Apply", draw_stmt, font=("Segoe UI",8), bg="#2980b9").pack(side="left", padx=4)
        self.button(bar, "View PDF", lambda: self._view_statement_pdf(from_v, to_v, cat_v), font=("Segoe UI",8), bg="#2980b9").pack(side="left", padx=2)
        self.button(bar, "Export PDF", self._export_statement, font=("Segoe UI",8), bg="#8e44ad").pack(side="left", padx=2)
        draw_stmt()
        conn = get_db(); c = conn.cursor()
        c.execute("SELECT COALESCE(SUM(total),0), COALESCE(SUM(paid),0), COALESCE(SUM(due),0) FROM billing")
        billed, collected, due = c.fetchone()
        c.execute("SELECT COALESCE(SUM(amount),0) FROM expenses")
        expenses = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE status='Posted'")
        received = c.fetchone()[0]
        cf = tk.Frame(m, bg=self.THEME["bg"]); cf.pack(fill="x", padx=20, pady=10)
        cards = [("Total billed", f"Rs. {billed:,.2f}", "#2980b9"),
                 ("Payments received", f"Rs. {received:,.2f}", "#27ae60"),
                 ("Outstanding", f"Rs. {due:,.2f}", "#e67e22"),
                 ("Expenses", f"Rs. {expenses:,.2f}", "#e74c3c"),
                 ("Net balance", f"Rs. {received-expenses:,.2f}", "#8e44ad")]
        for i, (lbl, val, color) in enumerate(cards):
            self.card(cf, color, lbl, val).grid(row=0, column=i, padx=5, pady=5, sticky="nsew")
            cf.grid_columnconfigure(i, weight=1)
        c.execute("""SELECT category, COUNT(*), COALESCE(SUM(amount),0) FROM expenses
                     GROUP BY category ORDER BY SUM(amount) DESC""")
        exp_rows = c.fetchall()
        c.execute("""SELECT p.date, s.name, p.amount, p.method, COALESCE(p.receipt_no,'')
                     FROM payments p LEFT JOIN students s ON p.student_id=s.id
                     WHERE p.status='Posted' ORDER BY p.date DESC, p.id DESC LIMIT 25""")
        pay_rows = c.fetchall()
        conn.close()
        lower = tk.Frame(m, bg=self.THEME["bg"]); lower.pack(fill="both", expand=True, padx=20, pady=10)
        left = tk.LabelFrame(lower, text="Expenses by category", font=("Segoe UI", 10, "bold"),
                             fg=self.THEME["fg"], bg=self.THEME["card"], bd=0)
        left.pack(side="left", fill="both", expand=True, padx=(0, 8))
        if exp_rows:
            tree, vsb, hsb = self.tree(left, ("Category", "Count", "Amount"), exp_rows)
            tree.pack(side="left", fill="both", expand=True); vsb.pack(side="right", fill="y"); hsb.pack(side="bottom", fill="x")
        else:
            self._empty_state(left, S("no_expenses_recorded"))
        right = tk.LabelFrame(lower, text="Recent payments", font=("Segoe UI", 10, "bold"),
                              fg=self.THEME["fg"], bg=self.THEME["card"], bd=0)
        right.pack(side="left", fill="both", expand=True, padx=(8, 0))
        if pay_rows:
            tree2, vsb2, hsb2 = self.tree(right, ("Date", "Student", "Amount", "Method", "Receipt"), pay_rows)
            tree2.pack(side="left", fill="both", expand=True); vsb2.pack(side="right", fill="y"); hsb2.pack(side="bottom", fill="x")
        else:
            self._empty_state(right, S("no_payments_recorded"))

    # --- STUDENT FEES / DEBTORS ---
    def show_debtors(self):
        self.clear(); self.root.configure(bg=self.THEME["bg"]); self.sidebar("debtors"); m = self.main_area()
        self.header(m, "Student fees & debtors")
        bar = tk.Frame(m, bg=self.THEME["bg"]); bar.pack(fill="x", padx=20, pady=(6, 2))
        self.label(bar, "Course:", font=("Segoe UI", 9, "bold")).pack(side="left", padx=(0, 6))
        group_v = tk.StringVar(value="All")
        query_v = tk.StringVar(value="")
        body = tk.Frame(m, bg=self.THEME["bg"]); body.pack(fill="both", expand=True, padx=20, pady=(0, 8))

        def draw():
            for w in body.winfo_children():
                w.destroy()
            conn = get_db()
            try:
                rows = conn.execute(
                    """SELECT s.id, s.name, s.admission_no, s.phone,
                              COALESCE(c.name,'-') AS course_name, COALESCE(c.type,'') AS course_type,
                              SUM(COALESCE(sc.total_fee,0)), SUM(COALESCE(sc.deposit,0)),
                              SUM(COALESCE(sc.balance,0))
                         FROM student_courses sc JOIN students s ON s.id=sc.student_id
                         LEFT JOIN courses c ON c.id=sc.course_id
                        WHERE COALESCE(sc.status,'Active')='Active'
                        GROUP BY s.id HAVING SUM(COALESCE(sc.balance,0))>0""").fetchall()
                paid = {int(r[0]): float(r[1] or 0) for r in conn.execute(
                    "SELECT student_id, SUM(amount) FROM payments "
                    "WHERE COALESCE(status,'Posted')='Posted' GROUP BY student_id")}
                last = {int(r[0]): (r[1] or "") for r in conn.execute(
                    "SELECT student_id, MAX(date) FROM payments "
                    "WHERE COALESCE(status,'Posted')='Posted' GROUP BY student_id")}
            finally:
                conn.close()

            def group(name, ctype):
                text = f"{name or ''} {ctype or ''}".lower()
                if "car" in text:
                    return "Car"
                if "scoot" in text:
                    return "Scooter"
                if "bike" in text or "motor" in text:
                    return "Bike"
                return "Other"

            debtors = []
            for r in rows:
                debtors.append({
                    "id": r[0], "name": r[1] or "", "admission_no": r[2] or "", "phone": r[3] or "",
                    "course_name": r[4], "group": group(r[4], r[5]),
                    "total_fee": float(r[6] or 0), "deposit": float(r[7] or 0),
                    "balance": float(r[8] or 0), "paid": paid.get(int(r[0]), 0.0),
                    "last": last.get(int(r[0]), ""),
                })
            debtors.sort(key=lambda d: d["name"].casefold())
            by_course = {"Car": 0.0, "Bike": 0.0, "Scooter": 0.0, "Other": 0.0}
            for d in debtors:
                by_course[d["group"]] = by_course.get(d["group"], 0.0) + d["balance"]
            wanted = group_v.get().strip()
            text = query_v.get().strip().lower()
            shown = [d for d in debtors
                     if (wanted in ("", "All") or d["group"] == wanted)
                     and (not text or text in d["name"].lower() or text in d["admission_no"].lower()
                          or text in d["phone"].lower())]

            kf = tk.Frame(body, bg=self.THEME["bg"]); kf.pack(fill="x", pady=(4, 8))
            cards = [("Debtors", f"{len(shown):,}", "#34495e"),
                     ("Total receivable", f"Rs. {sum(d['balance'] for d in shown):,.2f}", "#c0392b"),
                     ("Car outstanding", f"Rs. {by_course['Car']:,.2f}", "#2980b9"),
                     ("Bike outstanding", f"Rs. {by_course['Bike']:,.2f}", "#8e44ad"),
                     ("Scooter outstanding", f"Rs. {by_course['Scooter']:,.2f}", "#27ae60")]
            for i, (lbl, val, color) in enumerate(cards):
                self.card(kf, color, lbl, val).grid(row=0, column=i, padx=4, sticky="nsew")
                kf.grid_columnconfigure(i, weight=1)

            self.label(body, "Debtors (A–Z) — package total minus valid payments",
                       font=("Segoe UI", 9, "bold")).pack(anchor="w", pady=(4, 4))
            if shown:
                tree, vsb, hsb = self.tree(body, ("Student", "Admission No.", "Course", "Package total",
                                                  "Paid", "Balance", "Last payment"))
                for col, width in (("Student", 200), ("Admission No.", 110), ("Course", 200),
                                   ("Package total", 120), ("Paid", 110), ("Balance", 110),
                                   ("Last payment", 110)):
                    tree.column(col, width=width)
                for d in shown:
                    tree.insert("", "end", values=(d["name"], d["admission_no"], d["course_name"],
                                                   f"{d['total_fee']:,.2f}", f"{d['paid']:,.2f}",
                                                   f"{d['balance']:,.2f}", d["last"] or "—"))
                tree.pack(side="left", fill="both", expand=True)
                vsb.pack(side="right", fill="y"); hsb.pack(side="bottom", fill="x")
            else:
                self._empty_state(body, "No outstanding balances" if not debtors
                                  else "No debtors match this filter")

        for label, value in (("All", "All"), ("Car", "Car"), ("Bike", "Bike"), ("Scooter", "Scooter")):
            def pick(v=value):
                group_v.set(v); draw()
            self.button(bar, label, pick, font=("Segoe UI", 8)).pack(side="left", padx=2)
        self.entry(bar, textvariable=query_v, width=28).pack(side="left", padx=(14, 4))
        self.button(bar, "Search", draw, font=("Segoe UI", 8), bg="#2980b9").pack(side="left")
        self.button(bar, "Clear", lambda: (query_v.set(""), group_v.set("All"), draw()),
                    font=("Segoe UI", 8), bg="#7f8c8d").pack(side="left", padx=4)
        draw()

    # --- REPORTS ---
    def show_reports(self):
        self.clear(); self.root.configure(bg=self.THEME["bg"]); self.sidebar("reports"); m = self.main_area()
        S = self.tr
        self.header(m, S("reports"))
        rtypes = [
            (S("daily_report"), "daily"), (S("weekly_report"), "weekly"), (S("monthly_report"), "monthly"),
            (S("student_report"), "student"), (S("revenue_report"), "revenue"), (S("expense_report"), "expense"),
            (S("instructor_report"), "instructor"), (S("vehicle_report"), "vehicle"),
            ("Course report", "course"), ("Enrollment report", "enrollment"),
            ("Outstanding fees", "outstanding"), ("License test report", "license"),
            ("Attendance report", "attendance"), ("Certificate report", "certificate"),
            (S("financial_report"), "financial"),
        ]
        cf = tk.Frame(m, bg=self.THEME["bg"]); cf.pack(fill="both", expand=True, padx=20, pady=10)
        for i, (lbl, rt) in enumerate(rtypes):
            self.button(cf, lbl, lambda t=rt: self._gen_report(t), font=("Segoe UI", 10),
                        bg=self.THEME["card"], fg=self.THEME["fg"], relief=tk.RAISED, bd=1,
                        width=26, height=2).grid(row=i // 4, column=i % 4, padx=6, pady=6, sticky="nsew")
            cf.grid_columnconfigure(i % 4, weight=1)
        self.label(m, "Reports are generated as HTML and CSV files in the application reports folder.",
                   font=("Segoe UI", 9), fg=self.THEME["accent"]).pack(pady=5)

    def _gen_report(self, rtype):
        import html as html_mod
        S = self.tr
        conn = get_db(); c = conn.cursor()
        today = datetime.date.today().isoformat()
        week = (datetime.date.today() - datetime.timedelta(days=7)).isoformat()
        month = datetime.date.today().replace(day=1).isoformat()
        title = rtype.replace("_", " ").title() + " Report"
        headers = []
        rows = []
        summary = []
        try:
            if rtype in ("daily", "weekly", "monthly"):
                start = today if rtype == "daily" else (week if rtype == "weekly" else month)
                c.execute("SELECT date, invoice_no, COALESCE((SELECT name FROM students WHERE id=billing.student_id),''), total, paid, due FROM billing WHERE date>=? ORDER BY date", (start,))
                headers = ["Date", "Invoice", "Student", "Total", "Paid", "Due"]
                rows = c.fetchall()
                c.execute("SELECT category, amount, date FROM expenses WHERE date>=? ORDER BY date", (start,))
                exp_rows = c.fetchall()
                total_billed = sum(float(r[3] or 0) for r in rows)
                total_paid = sum(float(r[4] or 0) for r in rows)
                total_exp = sum(float(r[1] or 0) for r in exp_rows)
                summary = [("Billed", f"Rs. {total_billed:,.2f}"), ("Collected", f"Rs. {total_paid:,.2f}"),
                           ("Expenses", f"Rs. {total_exp:,.2f}"), ("Net", f"Rs. {total_paid-total_exp:,.2f}")]
                if exp_rows:
                    rows = list(rows) + [("", "", "", "", "", "")]
                    headers = headers
            elif rtype == "student":
                c.execute("SELECT admission_no,name,phone,license_category,status,progress FROM students ORDER BY id DESC")
                headers = ["Admission#", "Name", "Phone", "Category", "Status", "Progress"]
                rows = c.fetchall()
            elif rtype == "revenue":
                c.execute("""SELECT p.date, p.receipt_no, s.name, p.amount, p.method
                             FROM payments p LEFT JOIN students s ON p.student_id=s.id
                             WHERE p.status='Posted' ORDER BY p.date DESC LIMIT 500""")
                headers = ["Date", "Receipt", "Student", "Amount", "Method"]
                rows = c.fetchall()
                summary = [("Total received", f"Rs. {sum(float(r[3] or 0) for r in rows):,.2f}")]
            elif rtype == "expense":
                c.execute("SELECT date,category,amount,vendor,method FROM expenses ORDER BY date DESC LIMIT 500")
                headers = ["Date", "Category", "Amount", "Vendor", "Method"]
                rows = c.fetchall()
                summary = [("Total expenses", f"Rs. {sum(float(r[2] or 0) for r in rows):,.2f}")]
            elif rtype == "instructor":
                c.execute("SELECT name,license_no,phone,salary,status FROM instructors ORDER BY name")
                headers = ["Name", "License#", "Phone", "Salary", "Status"]
                rows = c.fetchall()
            elif rtype == "vehicle":
                c.execute("SELECT reg_no,type,model,status,insurance_date,fitness_date FROM vehicles ORDER BY reg_no")
                headers = ["Reg#", "Type", "Model", "Status", "Insurance", "Fitness"]
                rows = c.fetchall()
            elif rtype == "course":
                c.execute("""SELECT c.name, c.type, c.duration_days, c.fee, COUNT(sc.id)
                             FROM courses c LEFT JOIN student_courses sc ON sc.course_id=c.id
                             GROUP BY c.id ORDER BY c.name""")
                headers = ["Course", "Type", "Days", "Fee", "Enrollments"]
                rows = c.fetchall()
            elif rtype == "enrollment":
                c.execute("""SELECT sc.id, s.name, c.name, sc.start_date, sc.status, sc.total_fee, sc.deposit, sc.balance
                             FROM student_courses sc LEFT JOIN students s ON sc.student_id=s.id
                             LEFT JOIN courses c ON sc.course_id=c.id ORDER BY sc.id DESC""")
                headers = ["ID", "Student", "Course", "Start", "Status", "Total", "Paid", "Balance"]
                rows = c.fetchall()
            elif rtype == "outstanding":
                c.execute("""SELECT s.admission_no, s.name, c.name, sc.total_fee, sc.deposit, sc.balance
                             FROM student_courses sc LEFT JOIN students s ON sc.student_id=s.id
                             LEFT JOIN courses c ON sc.course_id=c.id
                             WHERE sc.balance > 0 AND sc.status='Active' ORDER BY sc.balance DESC""")
                headers = ["Admission#", "Student", "Course", "Total", "Paid", "Balance"]
                rows = c.fetchall()
                summary = [("Total outstanding", f"Rs. {sum(float(r[5] or 0) for r in rows):,.2f}")]
            elif rtype == "license":
                c.execute("""SELECT t.date, s.name, t.test_type, t.result, t.score
                             FROM license_tests t LEFT JOIN students s ON t.student_id=s.id ORDER BY t.date DESC""")
                headers = ["Date", "Student", "Type", "Result", "Score"]
                rows = c.fetchall()
            elif rtype == "attendance":
                c.execute("""SELECT a.date, s.name, a.status, a.check_in, a.check_out
                             FROM daily_attendance a LEFT JOIN students s ON a.student_id=s.id ORDER BY a.date DESC LIMIT 500""")
                headers = ["Date", "Student", "Status", "Check In", "Check Out"]
                rows = c.fetchall()
            elif rtype == "certificate":
                c.execute("""SELECT c.issue_date, s.name, c.type, c.cert_no
                             FROM certificates c LEFT JOIN students s ON c.student_id=s.id ORDER BY c.issue_date DESC""")
                headers = ["Issue Date", "Student", "Type", "Certificate#"]
                rows = c.fetchall()
            elif rtype == "financial":
                c.execute("SELECT COALESCE(SUM(total),0), COALESCE(SUM(paid),0), COALESCE(SUM(due),0) FROM billing")
                billed, collected, due = c.fetchone()
                c.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE status='Posted'")
                received = c.fetchone()[0]
                c.execute("SELECT COALESCE(SUM(amount),0) FROM expenses")
                exp = c.fetchone()[0]
                summary = [("Billed", f"Rs. {billed:,.2f}"), ("Collected (income)", f"Rs. {collected:,.2f}"),
                           ("Payments received", f"Rs. {received:,.2f}"), ("Outstanding", f"Rs. {due:,.2f}"),
                           ("Expenses", f"Rs. {exp:,.2f}"), ("Net profit", f"Rs. {received-exp:,.2f}")]
                c.execute("SELECT category, SUM(amount) FROM expenses GROUP BY category ORDER BY SUM(amount) DESC")
                headers = ["Expense category", "Amount"]
                rows = c.fetchall()
        finally:
            conn.close()

        issued_by = str((self.user or {}).get("full_name") or (self.user or {}).get("username") or "")
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        report_dir = os.path.join(os.path.dirname(DB_PATH), "reports")
        os.makedirs(report_dir, exist_ok=True)
        html_path = os.path.join(report_dir, f"{rtype}_{stamp}.html")
        csv_path = os.path.join(report_dir, f"{rtype}_{stamp}.csv")

        def esc(value):
            return html_mod.escape("" if value is None else str(value))

        parts = ["<!DOCTYPE html><html><head><meta charset='utf-8'><title>" + esc(title) + "</title>",
                 "<style>body{font-family:'Segoe UI',Arial;padding:30px;color:#222}h1{color:#12224a;margin:0}",
                 "h2{color:#d9252a;margin:4px 0 18px}table{width:100%;border-collapse:collapse;margin:12px 0}",
                 "th,td{border:1px solid #ccc;padding:8px;text-align:left}th{background:#12224a;color:#fff}",
                 ".summary{display:flex;gap:10px;flex-wrap:wrap;margin:10px 0}.card{border:1px solid #ddd;padding:10px 16px;border-radius:6px}",
                 ".muted{color:#777;font-size:12px}</style></head><body>",
                 "<h1>" + BUSINESS_NAME + "</h1>",
                 "<h2>" + esc(title) + "</h2>",
                 "<p class='muted'>Generated " + esc(datetime.datetime.now().strftime('%Y-%m-%d %H:%M')) + "</p>"]
        if summary:
            parts.append("<div class='summary'>")
            for label, value in summary:
                parts.append(f"<div class='card'><b>{esc(label)}</b><br>{esc(value)}</div>")
            parts.append("</div>")
        if headers:
            parts.append("<table><tr>" + "".join(f"<th>{esc(h)}</th>" for h in headers) + "</tr>")
            for row in rows:
                parts.append("<tr>" + "".join(f"<td>{esc(v)}</td>" for v in row) + "</tr>")
            parts.append("</table>")
        parts.append("<p class='muted'>" + BUSINESS_NAME + " — official report.</p>")
        if issued_by:
            parts.append("<p class='muted'>Issued by: " + esc(issued_by) + "</p>")
        parts.append("</body></html>")
        with io.open(html_path, "w", encoding="utf-8") as f:
            f.write("\n".join(parts))
        with io.open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            if summary:
                writer.writerow(["Summary"])
                for label, value in summary:
                    writer.writerow([label, value])
                writer.writerow([])
            if headers:
                writer.writerow(headers)
                writer.writerows(rows)
            if issued_by:
                writer.writerow([])
                writer.writerow(("Issued by", issued_by))
        self.audit(f"Generated {rtype} report", html_path)
        webbrowser.open("file://" + html_path.replace("\\", "/"))
        messagebox.showinfo(S("reports"), f"Report saved:\n{html_path}\nCSV:\n{csv_path}", parent=self.root)

    # --- SEARCH ---
    def show_search(self):
        self.clear(); self.root.configure(bg=self.THEME["bg"]); self.sidebar("search"); m = self.main_area()
        S = self.tr
        self.header(m, S("search"))
        sf = tk.Frame(m, bg=self.THEME["bg"]); sf.pack(fill="x", padx=20, pady=10)
        sv = tk.StringVar()
        e = self.entry(sf, font=("Segoe UI", 14), textvariable=sv)
        e.pack(side="left", fill="x", expand=True, ipady=8); e.focus()
        self.button(sf, S("search"), lambda: do_search(), font=("Segoe UI", 10, "bold")).pack(side="left", padx=8, ipadx=14, ipady=5)
        rf = tk.Frame(m, bg=self.THEME["bg"]); rf.pack(fill="both", expand=True, padx=20, pady=5)

        def result_row(text, action=None, button_text=None):
            frame = tk.Frame(rf, bg=self.THEME["card"], bd=1, relief=tk.RAISED)
            frame.pack(fill="x", pady=2)
            self.label(frame, text, bg=self.THEME["card"]).pack(side="left", fill="x", expand=True, padx=10, pady=5)
            if action and button_text:
                self.button(frame, button_text, action, font=("Segoe UI", 8)).pack(side="right", padx=10, pady=4)

        def do_search(*args):
            for widget in rf.winfo_children():
                widget.destroy()
            q = sv.get().strip()
            if len(q) < 2:
                self.label(rf, "Type at least two characters to search students, attendance, enrollments, invoices, payments, income, expenses, courses and records.",
                           font=("Segoe UI", 10), fg=self.THEME["accent"]).pack(anchor="w", pady=10)
                return
            like = "%" + q + "%"
            conn = get_db(); c = conn.cursor()

            def add_section(sql, params, formatter, action=None, button_text="Open",
                            row_action=None):
                """Add one search section; a missing/older table cannot break others."""
                try:
                    c.execute(sql, params)
                    found = c.fetchall()
                except sqlite3.Error:
                    return
                for row in found:
                    try:
                        text = formatter(row)
                    except Exception:
                        continue
                    specific = row_action(row) if row_action else None
                    result_row(text, specific or action,
                               button_text if (specific or action) else None)

            try:
                c.execute("SELECT id,admission_no,name,phone FROM students WHERE name LIKE ? OR admission_no LIKE ? OR phone LIKE ? OR citizenship LIKE ? ORDER BY name LIMIT 15", (like, like, like, like))
                for r in c.fetchall():
                    result_row(f"Student: {r[2]} ({r[1]})  {r[3] or ''}",
                               lambda sid=r[0]: self._student_detail(sid), S("view_detail"))
                c.execute("SELECT b.id,b.invoice_no,b.date,b.total,s.name FROM billing b LEFT JOIN students s ON b.student_id=s.id WHERE b.invoice_no LIKE ? OR s.name LIKE ? ORDER BY b.date DESC LIMIT 15", (like, like))
                for r in c.fetchall():
                    result_row(f"Invoice: {r[1]}  {r[4] or ''}  Rs. {r[3]:,.2f}  {r[2]}",
                               lambda bid=r[0]: self._print_invoice(bid), S("print"))
                c.execute("""SELECT p.id,p.receipt_no,p.date,p.amount,s.name FROM payments p
                             LEFT JOIN students s ON p.student_id=s.id
                             WHERE p.receipt_no LIKE ? OR s.name LIKE ? OR p.notes LIKE ?
                             ORDER BY p.date DESC LIMIT 15""", (like, like, like))
                for r in c.fetchall():
                    def view_receipt(pid=r[0]):
                        try:
                            receipt = get_receipt_for_payment(pid) or render_receipt(pid)
                            self._show_receipt(receipt)
                        except Exception as ex:
                            messagebox.showerror(S("error"), str(ex))
                    result_row(f"Payment: {r[1] or '-'}  {r[4] or ''}  Rs. {r[3]:,.2f}  {r[2]}",
                               view_receipt, "Receipt")
                c.execute("SELECT id,name,type,fee FROM courses WHERE COALESCE(deleted,0)=0 "
                          "AND (name LIKE ? OR type LIKE ?) LIMIT 10", (like, like))
                for r in c.fetchall():
                    result_row(f"Course: {r[1]} ({r[2]})  Rs. {r[3]:,.2f}",
                               self.show_courses, "Open")
                c.execute("SELECT id,name,phone FROM instructors WHERE name LIKE ? OR phone LIKE ? LIMIT 10", (like, like))
                for r in c.fetchall():
                    result_row(f"Instructor: {r[1]}  {r[2] or ''}", self.show_instructors, "Open")
                c.execute("SELECT id,reg_no,type,model FROM vehicles WHERE reg_no LIKE ? OR model LIKE ? LIMIT 10", (like, like))
                for r in c.fetchall():
                    result_row(f"Vehicle: {r[1]} ({r[2]}) {r[3] or ''}", self.show_vehicles, "Open")
                c.execute("SELECT id,cert_no,type,issue_date FROM certificates WHERE cert_no LIKE ? LIMIT 10", (like,))
                for r in c.fetchall():
                    result_row(f"Certificate: {r[1]} ({r[2]}) {r[3]}", self.show_certificates, "Open")

                add_section(
                    """SELECT a.id,s.id,s.name,s.admission_no,s.phone,a.date,a.check_in,a.check_out
                         FROM daily_attendance a JOIN students s ON s.id=a.student_id
                        WHERE s.name LIKE ? OR s.admission_no LIKE ? OR s.phone LIKE ?
                          OR a.date LIKE ? OR a.check_in LIKE ? OR a.check_out LIKE ?
                        ORDER BY a.date DESC,a.id DESC LIMIT 15""",
                    (like, like, like, like, like, like),
                    lambda r: (f"Attendance: {r[2]} ({r[3]}) {r[5]} "
                               f"{r[6] or '-'}-{r[7] or '-'}"),
                    button_text=S("view_detail"),
                    row_action=lambda r: (lambda sid=r[1]: self._student_detail(sid)),
                )
                add_section(
                    """SELECT sc.id,s.id,s.name,s.admission_no,s.phone,c.name,sc.start_date,
                              sc.end_date,sc.status
                         FROM student_courses sc JOIN students s ON s.id=sc.student_id
                         LEFT JOIN courses c ON c.id=sc.course_id
                        WHERE s.name LIKE ? OR s.admission_no LIKE ? OR s.phone LIKE ?
                          OR c.name LIKE ? OR sc.start_date LIKE ? OR sc.end_date LIKE ?
                          OR sc.status LIKE ?
                        ORDER BY sc.id DESC LIMIT 15""",
                    (like, like, like, like, like, like, like),
                    lambda r: (f"Enrollment: {r[2]} ({r[3]}) {r[5] or '-'} "
                               f"{r[6] or '-'} to {r[7] or '-'} {r[8] or ''}"),
                    button_text=S("view_detail"),
                    row_action=lambda r: (lambda sid=r[1]: self._student_detail(sid)),
                )
                add_section(
                    """SELECT id,category,amount,date,description,COALESCE(vendor,'')
                         FROM expenses
                        WHERE category LIKE ? OR date LIKE ? OR description LIKE ?
                          OR COALESCE(vendor,'') LIKE ? OR COALESCE(method,'') LIKE ?
                        ORDER BY date DESC,id DESC LIMIT 15""",
                    (like, like, like, like, like),
                    lambda r: (f"Expense: {r[1]} Rs. {r[2]:,.2f} {r[3] or ''} "
                               f"{r[5] or ''} {r[4] or ''}"),
                    action=self.show_expenses,
                )
                add_section(
                    """SELECT id,category,amount,date,description,COALESCE(source,'')
                         FROM incomes
                        WHERE category LIKE ? OR date LIKE ? OR description LIKE ?
                          OR COALESCE(source,'') LIKE ? OR COALESCE(method,'') LIKE ?
                        ORDER BY date DESC,id DESC LIMIT 15""",
                    (like, like, like, like, like),
                    lambda r: (f"Income: {r[1]} Rs. {r[2]:,.2f} {r[3] or ''} "
                               f"{r[5] or ''} {r[4] or ''}"),
                    action=self.show_revenue,
                )
                add_section(
                    """SELECT s.id,s.name,s.admission_no,s.phone,SUM(COALESCE(sc.balance,0))
                         FROM student_courses sc JOIN students s ON s.id=sc.student_id
                         LEFT JOIN courses c ON c.id=sc.course_id
                        WHERE COALESCE(sc.status,'Active')='Active'
                          AND (s.name LIKE ? OR s.admission_no LIKE ? OR s.phone LIKE ?
                               OR c.name LIKE ?)
                        GROUP BY s.id HAVING SUM(COALESCE(sc.balance,0))>0
                        ORDER BY SUM(COALESCE(sc.balance,0)) DESC,s.name LIMIT 15""",
                    (like, like, like, like),
                    lambda r: (f"Debtor: {r[1]} ({r[2]}) {r[3] or ''} "
                               f"balance Rs. {r[4]:,.2f}"),
                    action=self.show_debtors,
                )
                add_section(
                    """SELECT sa.id,COALESCE(sa.staff_name,u.full_name,''),sa.date,
                              sa.status,sa.check_in,sa.check_out
                         FROM staff_attendance sa LEFT JOIN users u ON u.id=sa.user_id
                        WHERE COALESCE(sa.staff_name,'') LIKE ?
                          OR COALESCE(u.full_name,'') LIKE ? OR sa.date LIKE ?
                          OR COALESCE(sa.status,'') LIKE ? OR COALESCE(sa.check_in,'') LIKE ?
                          OR COALESCE(sa.check_out,'') LIKE ?
                        ORDER BY sa.date DESC,sa.id DESC LIMIT 15""",
                    (like, like, like, like, like, like),
                    lambda r: (f"Staff attendance: {r[1] or '-'} {r[2] or ''} "
                               f"{r[3] or ''} {r[4] or '-'}-{r[5] or '-'}"),
                    action=self.show_staff_attendance,
                )
                add_section(
                    """SELECT sc.id,COALESCE(s.name,''),COALESCE(s.admission_no,''),
                              sc.date,sc.time,COALESCE(sc.type,''),COALESCE(sc.status,'')
                         FROM scheduling sc LEFT JOIN students s ON s.id=sc.student_id
                        WHERE COALESCE(s.name,'') LIKE ? OR COALESCE(s.admission_no,'') LIKE ?
                          OR COALESCE(sc.date,'') LIKE ? OR COALESCE(sc.time,'') LIKE ?
                          OR COALESCE(sc.type,'') LIKE ? OR COALESCE(sc.status,'') LIKE ?
                        ORDER BY sc.date DESC,sc.id DESC LIMIT 15""",
                    (like, like, like, like, like, like),
                    lambda r: (f"Schedule: {r[1] or '-'} ({r[2]}) {r[3] or ''} "
                               f"{r[4] or ''} {r[5]} {r[6] or ''}"),
                    action=self.show_scheduling,
                )
            finally:
                conn.close()
            if not rf.winfo_children():
                self.label(rf, "No matching records.", font=("Segoe UI", 10), fg=self.THEME["accent"]).pack(anchor="w", pady=10)

        sv.trace_add("write", do_search)
        do_search()

    # --- ABOUT ---
    def show_about(self):
        S = self.tr
        self.clear(); self.root.configure(bg=self.THEME["bg"]); self.sidebar("about"); m = self.main_area()
        self.header(m, S("about"))
        cf = tk.Frame(m, bg=self.THEME["bg"]); cf.pack(fill="both", expand=True, padx=40, pady=30)
        logo = _try_load_logo(cf, 96, self.THEME["bg"])
        if logo:
            logo.pack(pady=(0, 10))
        self.label(cf, "NAMASTE BUDDHA", font=("Segoe UI", 30, "bold"), fg=self.THEME["highlight"]).pack()
        self.label(cf, "Motor Driving Center", font=("Segoe UI", 16), fg=self.THEME["accent"]).pack()
        self.label(cf, "Official Management Software", font=("Segoe UI", 12)).pack(pady=(6, 18))
        info = [
            "Budhanilkantha-12, Kaphan, Kathmandu",
            "Phone: 9862217325 / 9801033781",
            "",
            "A complete driving-center management system: admissions, students, courses,",
            "enrollments, attendance, income, payments, receipts, accounting, reports,",
            "instructors, vehicles, scheduling, license tests, certificates and backups.",
            "",
            "Technology: Python, Tkinter, SQLite, Pillow, ReportLab",
            "Platform: Windows Desktop (x64)",
            "",
            "© 2026 " + BUSINESS_NAME + ". All rights reserved.",
        ]
        for line in info:
            self.label(cf, line, font=("Segoe UI", 10), fg=self.THEME["fg"]).pack(anchor="center", pady=1)

        tk_root = self.root
        app_root = os.path.dirname(os.path.abspath(DB_PATH))
        update_box = tk.Frame(cf, bg=self.THEME["bg"])
        update_box.pack(pady=(16, 0))
        self.label(update_box, f"Installed version: v{APP_VERSION} (build {APP_BUILD})",
                   font=("Segoe UI", 9), fg=self.THEME["accent"]).pack()
        status_label = self.label(update_box, "Checking for updates...",
                                  font=("Segoe UI", 10, "bold"))
        status_label.pack(pady=(3, 6))
        controls = tk.Frame(update_box, bg=self.THEME["bg"])
        controls.pack()
        check_frame = tk.Frame(controls, bg=self.THEME["bg"])
        check_frame.pack(side="left", padx=4)
        downloads = tk.Frame(controls, bg=self.THEME["bg"])
        downloads.pack(side="left", padx=4)
        checking = [False]

        def open_update_link(url, name):
            if not url:
                messagebox.showwarning(S("warning"), f"No update link is available for {name}.", parent=tk_root)
                return
            try:
                webbrowser.open(url)
                self.audit("Opened update link", f"{name}: {url}")
            except Exception as ex:
                messagebox.showerror(S("error"), str(ex), parent=tk_root)

        def render_update(status, manifest=None, base=None, source=None):
            status_label.configure(text=status, fg="#2ecc71" if manifest else self.THEME["accent"])
            for child in list(downloads.winfo_children()):
                child.destroy()
            if not manifest:
                return
            apk_url = self._resolve_update_url(manifest, base, "android_apk")
            desktop_url = self._resolve_update_url(manifest, base, "desktop_zip_url")
            if apk_url:
                self.button(downloads, "Update phone (APK)",
                            lambda u=apk_url: open_update_link(u, "phone APK"),
                            bg="#27ae60").pack(side="left", padx=4)
            if desktop_url:
                self.button(downloads, "Update desktop (ZIP)",
                            lambda u=desktop_url: open_update_link(u, "desktop ZIP"),
                            bg="#2980b9").pack(side="left", padx=4)
            self.label(downloads, "Update check: secure",
                       font=("Segoe UI", 8), fg=self.THEME["accent"]).pack(side="left", padx=8)

        def check_updates():
            if checking[0]:
                return
            checking[0] = True
            status_label.configure(text="Checking for updates...", fg=self.THEME["accent"])
            for child in list(downloads.winfo_children()):
                child.destroy()

            def worker():
                try:
                    result = self._update_status(root=app_root, include_remote=True)
                except Exception:
                    result = (f"No update available (current build {APP_BUILD}).", None, None, None)

                def finish():
                    checking[0] = False
                    try:
                        if not status_label.winfo_exists():
                            return
                    except Exception:
                        return
                    if result[1] is None:
                        self._clear_stale_update_ready(app_root)
                    render_update(*result)
                    self.audit("Update status", result[0])

                try:
                    tk_root.after(0, finish)
                except Exception:
                    pass

            threading.Thread(target=worker, name="about-update-check", daemon=True).start()

        self.button(check_frame, "Check for updates", check_updates).pack(side="left")
        initial_status, initial_manifest, initial_base, initial_source = self._update_status(
            root=app_root, include_remote=False)
        render_update(initial_status, initial_manifest, initial_base, initial_source)

    # --- BACKUP & RESTORE ---
    def show_backup(self):
        S = self.tr
        self.clear(); self.root.configure(bg=self.THEME["bg"]); self.sidebar("backup"); m = self.main_area()
        self.header(m, S("backup_restore"))
        top = tk.Frame(m, bg=self.THEME["bg"]); top.pack(fill="x", padx=20, pady=15)
        self.label(top, S("backup_title"), font=("Segoe UI", 14, "bold")).pack(anchor="w")
        self.label(top, S("backup_desc"), font=("Segoe UI", 9), fg=self.THEME["accent"]).pack(anchor="w", pady=(2, 8))
        self.label(top, "Local data vault", font=("Segoe UI", 8)).pack(anchor="w")
        last = self._get_setting("last_backup_at", "") or "Never"
        self.label(top, f"Last verified backup: {last}", font=("Segoe UI", 9)).pack(anchor="w", pady=(4, 8))
        buttons = tk.Frame(top, bg=self.THEME["bg"]); buttons.pack(anchor="w")
        self.button(buttons, S("backup_now"), self.backup, font=("Segoe UI", 11, "bold"),
                    bg="#27ae60").pack(side="left", padx=(0, 8), ipadx=16, ipady=5)
        self.button(buttons, "Restore from file", self._restore_from_file, font=("Segoe UI", 10),
                    bg="#e67e22").pack(side="left", padx=8, ipadx=12, ipady=5)
        self.button(buttons, "Open backup folder", self._open_backup_folder, font=("Segoe UI", 10)).pack(side="left", padx=8, ipadx=12, ipady=5)

        self.label(m, "Verified local backups", font=("Segoe UI", 12, "bold")).pack(anchor="w", padx=20, pady=(10, 4))
        folder = os.path.join(os.path.dirname(DB_PATH), "backups")
        rows = []
        if os.path.isdir(folder):
            for name in sorted(os.listdir(folder), reverse=True):
                if name.endswith(".db"):
                    fp = os.path.join(folder, name)
                    try:
                        size = f"{os.path.getsize(fp)/1024/1024:.2f} MB"
                        modified = datetime.datetime.fromtimestamp(os.path.getmtime(fp)).strftime("%Y-%m-%d %H:%M")
                    except OSError:
                        continue
                    rows.append((name, modified, size))
        ef = tk.Frame(m, bg=self.THEME["bg"]); ef.pack(fill="both", expand=True, padx=20, pady=5)
        tree = None
        if rows:
            tree, vsb, hsb = self.tree(ef, ("Backup file", "Modified", "Size"), rows)
            tree.pack(side="left", fill="both", expand=True); vsb.pack(side="right", fill="y"); hsb.pack(side="bottom", fill="x")
        else:
            self._empty_state(ef, "No backups yet. Create one now.")
        bf = tk.Frame(m, bg=self.THEME["bg"]); bf.pack(fill="x", padx=20, pady=8)
        def restore_selected():
            if tree is None:
                return
            sel = tree.selection()
            if not sel:
                messagebox.showwarning(S("warning"), "Select a backup first.", parent=self.root); return
            self._restore_database_file(os.path.join(folder, tree.item(sel[0], "values")[0]))
        self.button(bf, "Restore selected", restore_selected, bg="#e67e22").pack(side="left", padx=5, ipadx=12)
        self.button(bf, S("refresh"), self.show_backup).pack(side="right", padx=5, ipadx=12)
        if tree is not None:
            tree.bind("<Double-1>", lambda e: restore_selected())

    def backup(self):
        S = self.tr
        try:
            path = backup_database(tag="manual")
            self._set_setting("last_backup_at", datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
            self.audit("Created verified backup", path)
            messagebox.showinfo("Backup", f"Verified backup created:\n{path}", parent=self.root)
            self.show_backup()
        except Exception as ex:
            messagebox.showerror("Backup failed", str(ex), parent=self.root)

    def _open_backup_folder(self):
        folder = os.path.join(os.path.dirname(DB_PATH), "backups")
        os.makedirs(folder, exist_ok=True)
        try:
            os.startfile(folder)
        except Exception as ex:
            messagebox.showerror("Backup", str(ex), parent=self.root)

    def _restore_from_file(self):
        path = filedialog.askopenfilename(
            title="Select verified SQLite backup",
            filetypes=[("SQLite database", "*.db"), ("All files", "*.*")],
        )
        if path:
            self._restore_database_file(path)

    def _restore_database_file(self, path):
        S = self.tr
        ok, message = validate_database(path)
        if not ok:
            messagebox.showerror("Restore", f"Invalid backup:\n{message}", parent=self.root)
            return
        if not messagebox.askyesno(
            "Restore database",
            "This replaces the live database after creating a pre-restore backup.\n\n"
            "The application will return to the login screen. Continue?",
            parent=self.root,
        ):
            return
        try:
            pre = restore_database(path)
            self.audit("Restored database", f"{path} (pre-restore backup: {pre})")
            messagebox.showinfo("Restore complete",
                                f"Database restored and validated.\nPre-restore backup:\n{pre}",
                                parent=self.root)
            self.user = None
            self.show_login()
        except Exception as ex:
            messagebox.showerror("Restore failed", str(ex), parent=self.root)

if __name__ == "__main__":
        if "--smoke-test" in sys.argv:
            init_db()
            print("SMOKE OK", DB_PATH)
            sys.exit(0)
        try:
            os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
            with open(os.path.join(os.path.dirname(DB_PATH), "faulthandler.log"), "a", encoding="utf-8") as fh:
                fh.write(f"\nSTART {datetime.datetime.now()}\n")
                faulthandler.enable(file=fh, exit=True)
        except Exception:
            pass
        restart_count = 0
        while True:
            try:
                root = tk.Tk()
                app = App(root)
                root.mainloop()
                if getattr(app, "exit_requested", False):
                    break
                restart_count += 1
                if restart_count > 10:
                    break
                try:
                    import traceback, datetime
                    log_dir = os.path.dirname(DB_PATH)
                    os.makedirs(log_dir, exist_ok=True)
                    with open(os.path.join(log_dir, "error.log"), "a", encoding="utf-8") as f:
                        f.write(f"UNEXPECTED EXIT at {datetime.datetime.now()} restart={restart_count}\n")
                except Exception:
                    pass
                import time as _time
                _time.sleep(1)
            except Exception as ex:
                import traceback, datetime
                log_dir = os.path.dirname(DB_PATH)
                os.makedirs(log_dir, exist_ok=True)
                log_path = os.path.join(log_dir, "error.log")
                with open(log_path, "w", encoding="utf-8") as f:
                    f.write(f"CRASH at {datetime.datetime.now()}\n")
                    f.write(traceback.format_exc())
                try:
                    import tkinter.messagebox as mb
                    mb.showerror("Application Error", f"Failed to start: {ex}\n\nDetails written to:\n{log_path}")
                except Exception:
                    break
