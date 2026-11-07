"""Namaste Buddha - database layer with versioned migrations.

Key guarantees:
- init_db() is idempotent and never resets an existing administrator.
- Passwords are bcrypt (or PBKDF2 fallback); legacy SHA-256 hashes are upgraded on login.
- Course names are unique; historical duplicate rows are merged with reference remapping.
- All connections use WAL, foreign keys and a busy timeout.
- Backups use SQLite's online backup API (WAL-safe) and are verified.
"""
import sqlite3
import os
import hashlib
import hmac
import datetime
import secrets
import shutil
import sys
import tempfile

try:
    import bcrypt
except Exception:  # pragma: no cover - fallback for minimal installs
    bcrypt = None


def _base_dir():
    """Return the single application data folder.

    Development runs use the project folder. The frozen desktop build also
    uses the project folder (the parent of ``dist``), so the database,
    receipts, admission forms, backups, and cloud tokens all stay in one
    place instead of being scattered under the Windows roaming profile.
    """
    override = os.environ.get("NAMASTE_BUDDHA_DATA_DIR")
    if override:
        return os.path.abspath(override)
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        name = os.path.basename(exe_dir).lower()
        parent_name = os.path.basename(os.path.dirname(exe_dir)).lower()
        if name == "dist":
            return os.path.dirname(exe_dir)
        if parent_name == "dist":
            return os.path.dirname(os.path.dirname(exe_dir))
        return exe_dir
    return os.path.dirname(os.path.abspath(__file__))


BASE_DIR = _base_dir()
DB_PATH = os.path.join(BASE_DIR, "erp.db")

SCHEMA_VERSION = 5
PBKDF2_ITERATIONS = 260_000


# ----------------------------------------------------------------------------
# Connections
# ----------------------------------------------------------------------------
def ensure_db_dir():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)


def get_db():
    ensure_db_dir()
    conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=15)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=15000")
    conn.row_factory = sqlite3.Row
    return conn


# ----------------------------------------------------------------------------
# Password hashing
# ----------------------------------------------------------------------------
def hash_password(password: str) -> str:
    if not isinstance(password, str) or not password:
        raise ValueError("Password must be a non-empty string")
    if bcrypt is not None:
        return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=12)).decode("ascii")
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    if not password or not stored:
        return False
    stored = str(stored)
    try:
        if stored.startswith("$2"):
            if bcrypt is None:
                return False
            return bcrypt.checkpw(password.encode("utf-8"), stored.encode("ascii"))
        if stored.startswith("pbkdf2_sha256$"):
            _, iterations, salt, expected = stored.split("$", 3)
            digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), int(iterations))
            return hmac.compare_digest(digest.hex(), expected)
        # Legacy unsalted SHA-256 from the original application.
        return hmac.compare_digest(hashlib.sha256(password.encode()).hexdigest(), stored.lower())
    except Exception:
        return False


def needs_rehash(stored: str) -> bool:
    if not stored:
        return True
    return not (str(stored).startswith("$2") or str(stored).startswith("pbkdf2_sha256$"))


def validate_password(password: str):
    """Return (ok, message). Minimum 10 characters, mixed classes."""
    if not password or len(password) < 10:
        return False, "Password must be at least 10 characters."
    if password.lower() == password or password.upper() == password:
        return False, "Password must include upper and lower case letters."
    if not any(ch.isdigit() for ch in password):
        return False, "Password must include at least one number."
    return True, ""


# ----------------------------------------------------------------------------
# Schema creation
# ----------------------------------------------------------------------------
BASE_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT UNIQUE NOT NULL, password TEXT NOT NULL,
    full_name TEXT NOT NULL, role TEXT DEFAULT 'Receptionist',
    phone TEXT, email TEXT, active INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS students (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    admission_no TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
    father_name TEXT, mother_name TEXT,
    citizenship TEXT, address TEXT, temporary_address TEXT, phone TEXT,
    guardian TEXT, emergency_contact TEXT, email TEXT,
    license_category TEXT, package_name TEXT, admission_date TEXT,
    instructor_id INTEGER, status TEXT DEFAULT 'Active',
    progress INTEGER DEFAULT 0, notes TEXT, photo_path TEXT,
    dob TEXT, blood_group TEXT, medical_notes TEXT,
    created_at TEXT, updated_at TEXT, version INTEGER DEFAULT 1,
    FOREIGN KEY(instructor_id) REFERENCES instructors(id)
);
CREATE TABLE IF NOT EXISTS courses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL, type TEXT NOT NULL,
    duration_days INTEGER DEFAULT 30, fee REAL DEFAULT 0,
    description TEXT, active INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS student_courses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL, course_id INTEGER NOT NULL,
    start_date TEXT, end_date TEXT, status TEXT DEFAULT 'Active',
    fee REAL, discount REAL DEFAULT 0, total_fee REAL,
    deposit REAL DEFAULT 0, balance REAL DEFAULT 0,
    FOREIGN KEY(student_id) REFERENCES students(id),
    FOREIGN KEY(course_id) REFERENCES courses(id)
);
CREATE TABLE IF NOT EXISTS instructors (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
    license_no TEXT, phone TEXT, salary REAL, address TEXT,
    email TEXT, status TEXT DEFAULT 'Active'
);
CREATE TABLE IF NOT EXISTS vehicles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reg_no TEXT UNIQUE NOT NULL, type TEXT, model TEXT,
    insurance_date TEXT, fitness_date TEXT, status TEXT DEFAULT 'Available', notes TEXT
);
CREATE TABLE IF NOT EXISTS billing (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_no TEXT UNIQUE NOT NULL, student_id INTEGER,
    amount REAL, discount REAL DEFAULT 0, tax REAL DEFAULT 0,
    total REAL, paid REAL DEFAULT 0, due REAL DEFAULT 0,
    method TEXT DEFAULT 'Cash', date TEXT, items TEXT, notes TEXT,
    status TEXT DEFAULT 'Issued',
    FOREIGN KEY(student_id) REFERENCES students(id)
);
CREATE TABLE IF NOT EXISTS payments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL, course_id INTEGER,
    amount REAL NOT NULL, date TEXT, method TEXT DEFAULT 'Cash',
    notes TEXT, balance_before REAL DEFAULT 0,
    balance_after REAL DEFAULT 0, invoice_no TEXT,
    receipt_no TEXT, idempotency_key TEXT, credit_after REAL DEFAULT 0,
    status TEXT DEFAULT 'Posted',
    FOREIGN KEY(student_id) REFERENCES students(id),
    FOREIGN KEY(course_id) REFERENCES courses(id)
);
CREATE TABLE IF NOT EXISTS expenses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL, amount REAL NOT NULL, date TEXT,
    description TEXT, receipt TEXT, recurring INTEGER DEFAULT 0,
    vendor TEXT, method TEXT DEFAULT 'Cash', receipt_path TEXT,
    status TEXT DEFAULT 'Posted', category_id INTEGER
);
CREATE TABLE IF NOT EXISTS daily_attendance (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL, course_id INTEGER,
    date TEXT NOT NULL, status TEXT DEFAULT 'Present',
    check_in TEXT, check_out TEXT, notes TEXT,
    FOREIGN KEY(student_id) REFERENCES students(id),
    FOREIGN KEY(course_id) REFERENCES courses(id)
);
CREATE TABLE IF NOT EXISTS scheduling (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER, instructor_id INTEGER, vehicle_id INTEGER,
    date TEXT, time TEXT, type TEXT DEFAULT 'Driving',
    status TEXT DEFAULT 'Scheduled', notes TEXT,
    FOREIGN KEY(student_id) REFERENCES students(id),
    FOREIGN KEY(instructor_id) REFERENCES instructors(id),
    FOREIGN KEY(vehicle_id) REFERENCES vehicles(id)
);
CREATE TABLE IF NOT EXISTS license_tests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER, test_type TEXT, date TEXT,
    result TEXT DEFAULT 'Pending', score REAL, notes TEXT,
    FOREIGN KEY(student_id) REFERENCES students(id)
);
CREATE TABLE IF NOT EXISTS certificates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER, type TEXT, issue_date TEXT,
    cert_no TEXT UNIQUE, file_path TEXT,
    FOREIGN KEY(student_id) REFERENCES students(id)
);
CREATE TABLE IF NOT EXISTS inventory (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item TEXT NOT NULL, category TEXT, quantity INTEGER DEFAULT 0,
    unit_price REAL, supplier TEXT, min_stock INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS employees (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
    role TEXT, phone TEXT, salary REAL, join_date TEXT, status TEXT DEFAULT 'Active'
);
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message TEXT, type TEXT, date TEXT, read INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user TEXT, action TEXT, timestamp TEXT, details TEXT
);
CREATE TABLE IF NOT EXISTS app_meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS expense_categories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT UNIQUE NOT NULL,
    active INTEGER DEFAULT 1,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS admission_forms (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER,
    form_no TEXT UNIQUE,
    token TEXT UNIQUE,
    data_json TEXT,
    image_path TEXT,
    created_at TEXT,
    updated_at TEXT,
    FOREIGN KEY(student_id) REFERENCES students(id)
);
CREATE TABLE IF NOT EXISTS receipts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    receipt_no TEXT UNIQUE NOT NULL,
    payment_id INTEGER,
    student_id INTEGER,
    token TEXT UNIQUE NOT NULL,
    file_path TEXT,
    pdf_path TEXT,
    amount_minor INTEGER,
    created_at TEXT,
    published INTEGER DEFAULT 0,
    remote_url TEXT,
    FOREIGN KEY(payment_id) REFERENCES payments(id),
    FOREIGN KEY(student_id) REFERENCES students(id)
);
CREATE TABLE IF NOT EXISTS sync_outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entity TEXT NOT NULL,
    entity_id TEXT,
    operation TEXT NOT NULL,
    payload TEXT,
    created_at TEXT,
    synced INTEGER DEFAULT 0,
    attempts INTEGER DEFAULT 0,
    last_error TEXT,
    idempotency_key TEXT UNIQUE,
    user TEXT,
    device TEXT,
    server_event_id TEXT,
    acknowledged_at TEXT
);
CREATE TABLE IF NOT EXISTS storage_accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    label TEXT UNIQUE NOT NULL,
    email TEXT,
    role TEXT DEFAULT 'Secondary Storage',
    priority INTEGER DEFAULT 99,
    enabled INTEGER DEFAULT 1,
    auto_upload INTEGER DEFAULT 1,
    allocation_limit_bytes INTEGER,
    categories_json TEXT,
    status TEXT DEFAULT 'Authorization Required',
    last_error TEXT,
    last_upload_at TEXT,
    last_sync_at TEXT,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS drive_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT,
    file_path TEXT,
    file_name TEXT,
    sha256 TEXT,
    status TEXT DEFAULT 'QUEUED',
    account_label TEXT,
    file_id TEXT,
    attempts INTEGER DEFAULT 0,
    last_error TEXT,
    source_entity TEXT,
    source_id TEXT,
    remote_path TEXT,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS api_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    token_hash TEXT UNIQUE NOT NULL,
    user_id INTEGER NOT NULL,
    device_name TEXT,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    last_used_at TEXT,
    FOREIGN KEY(user_id) REFERENCES users(id)
);
"""


def _columns(conn, table):
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def _add_column(conn, table, column, declaration):
    if column not in _columns(conn, table):
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {declaration}")


def _get_meta(conn, key, default=None):
    row = conn.execute("SELECT value FROM app_meta WHERE key=?", (key,)).fetchone()
    return row[0] if row else default


def _set_meta(conn, key, value):
    conn.execute("INSERT OR REPLACE INTO app_meta(key,value) VALUES(?,?)", (key, str(value)))


def _migrate(conn):
    """Apply migrations in order. Safe to run repeatedly."""
    conn.execute("CREATE TABLE IF NOT EXISTS app_meta (key TEXT PRIMARY KEY, value TEXT)")
    current = int(_get_meta(conn, "schema_version", "0") or 0)

    # ---- v1 -> v2: columns and supporting tables ----
    if current < 2:
        for col, decl in [
            ("must_change_password", "INTEGER DEFAULT 0"),
            ("password_algo", "TEXT DEFAULT 'legacy'"),
            ("failed_attempts", "INTEGER DEFAULT 0"),
            ("locked_until", "TEXT"),
            ("last_login", "TEXT"),
            ("created_at", "TEXT"),
        ]:
            _add_column(conn, "users", col, decl)
        for col, decl in [
            ("vendor", "TEXT"),
            ("method", "TEXT DEFAULT 'Cash'"),
            ("receipt_path", "TEXT"),
            ("status", "TEXT DEFAULT 'Posted'"),
            ("category_id", "INTEGER"),
        ]:
            _add_column(conn, "expenses", col, decl)
        for col, decl in [
            ("receipt_no", "TEXT"),
            ("idempotency_key", "TEXT"),
            ("credit_after", "REAL DEFAULT 0"),
            ("status", "TEXT DEFAULT 'Posted'"),
        ]:
            _add_column(conn, "payments", col, decl)
        _add_column(conn, "billing", "status", "TEXT DEFAULT 'Issued'")
        for col, decl in [
            ("created_at", "TEXT"),
            ("updated_at", "TEXT"),
            ("version", "INTEGER DEFAULT 1"),
        ]:
            _add_column(conn, "students", col, decl)

        conn.executescript("""
            CREATE TABLE IF NOT EXISTS expense_categories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL, active INTEGER DEFAULT 1, created_at TEXT
            );
            CREATE TABLE IF NOT EXISTS admission_forms (
                id INTEGER PRIMARY KEY AUTOINCREMENT, student_id INTEGER,
                form_no TEXT UNIQUE, data_json TEXT, image_path TEXT,
                created_at TEXT, updated_at TEXT,
                FOREIGN KEY(student_id) REFERENCES students(id)
            );
            CREATE TABLE IF NOT EXISTS receipts (
                id INTEGER PRIMARY KEY AUTOINCREMENT, receipt_no TEXT UNIQUE NOT NULL,
                payment_id INTEGER, student_id INTEGER, token TEXT UNIQUE NOT NULL,
                file_path TEXT, pdf_path TEXT, amount_minor INTEGER, created_at TEXT,
                published INTEGER DEFAULT 0, remote_url TEXT,
                FOREIGN KEY(payment_id) REFERENCES payments(id),
                FOREIGN KEY(student_id) REFERENCES students(id)
            );
            CREATE TABLE IF NOT EXISTS sync_outbox (
                id INTEGER PRIMARY KEY AUTOINCREMENT, entity TEXT NOT NULL,
                entity_id TEXT, operation TEXT NOT NULL, payload TEXT, created_at TEXT,
                synced INTEGER DEFAULT 0, attempts INTEGER DEFAULT 0, last_error TEXT,
                idempotency_key TEXT UNIQUE
            );
        """)
        conn.commit()

    # ---- v2 -> v3: unique courses + indexes ----
    if current < 3:
        conn.execute("UPDATE courses SET name=TRIM(name) WHERE name IS NOT NULL")
        rows = conn.execute("SELECT id, name FROM courses ORDER BY id").fetchall()
        seen = {}
        for cid, name in rows:
            key = (name or "").strip().lower()
            if not key:
                continue
            if key in seen:
                keep = seen[key]
                for table in ("student_courses", "payments", "daily_attendance"):
                    try:
                        conn.execute(f"UPDATE {table} SET course_id=? WHERE course_id=?", (keep, cid))
                    except sqlite3.Error:
                        pass
                conn.execute("DELETE FROM courses WHERE id=?", (cid,))
            else:
                seen[key] = cid
        try:
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_courses_name_unique ON courses(name COLLATE NOCASE)")
        except sqlite3.Error:
            pass

        indexes = [
            "CREATE INDEX IF NOT EXISTS idx_students_name ON students(name)",
            "CREATE INDEX IF NOT EXISTS idx_students_phone ON students(phone)",
            "CREATE INDEX IF NOT EXISTS idx_students_status ON students(status)",
            "CREATE INDEX IF NOT EXISTS idx_enroll_student ON student_courses(student_id)",
            "CREATE INDEX IF NOT EXISTS idx_enroll_course ON student_courses(course_id)",
            "CREATE INDEX IF NOT EXISTS idx_payments_student_date ON payments(student_id, date)",
            "CREATE INDEX IF NOT EXISTS idx_payments_invoice ON payments(invoice_no)",
            "CREATE INDEX IF NOT EXISTS idx_payments_idem ON payments(idempotency_key)",
            "CREATE INDEX IF NOT EXISTS idx_billing_student_date ON billing(student_id, date)",
            "CREATE INDEX IF NOT EXISTS idx_billing_status ON billing(status)",
            "CREATE INDEX IF NOT EXISTS idx_attendance_date ON daily_attendance(date)",
            "CREATE INDEX IF NOT EXISTS idx_attendance_student_date ON daily_attendance(student_id, date)",
            "CREATE INDEX IF NOT EXISTS idx_expenses_date ON expenses(date)",
            "CREATE INDEX IF NOT EXISTS idx_expenses_category ON expenses(category)",
            "CREATE INDEX IF NOT EXISTS idx_scheduling_date ON scheduling(date)",
            "CREATE INDEX IF NOT EXISTS idx_audit_timestamp ON audit_log(timestamp)",
            "CREATE INDEX IF NOT EXISTS idx_outbox_synced ON sync_outbox(synced)",
            "CREATE INDEX IF NOT EXISTS idx_receipts_token ON receipts(token)",
            "CREATE INDEX IF NOT EXISTS idx_api_sessions_token ON api_sessions(token_hash)",
            "CREATE INDEX IF NOT EXISTS idx_api_sessions_user ON api_sessions(user_id)",
        ]
        for sql in indexes:
            try:
                conn.execute(sql)
            except sqlite3.Error:
                pass
        conn.commit()

    # ---- v3 -> v4: admission-form QR token ----
    if current < 4:
        _add_column(conn, "admission_forms", "token", "TEXT")
        try:
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_admission_forms_token ON admission_forms(token)")
        except sqlite3.Error:
            pass
        conn.commit()

    # ---- v4 -> v5: storage manager, drive jobs, durable sync capture ----
    if current < 5:
        for column, declaration in [
            ("user", "TEXT"), ("device", "TEXT"), ("server_event_id", "TEXT"), ("acknowledged_at", "TEXT"),
        ]:
            _add_column(conn, "sync_outbox", column, declaration)
        sync_tables = [
            ("students", "student"), ("courses", "course"), ("student_courses", "enrollment"),
            ("billing", "billing"), ("expenses", "expense"), ("expense_categories", "expense_category"),
            ("instructors", "instructor"), ("employees", "employee"), ("vehicles", "vehicle"),
            ("scheduling", "scheduling"), ("daily_attendance", "attendance"),
            ("license_tests", "license_test"), ("certificates", "certificate"),
            ("inventory", "inventory_item"), ("notifications", "notification"),
        ]
        existing_tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        for table, entity in sync_tables:
            if table not in existing_tables:
                continue
            for op, ref in (("create", "NEW"), ("update", "NEW"), ("delete", "OLD")):
                event = {"create": "INSERT", "update": "UPDATE", "delete": "DELETE"}[op]
                try:
                    conn.execute(
                        f"""CREATE TRIGGER IF NOT EXISTS trg_sync_{table}_{op[0]}i
                            AFTER {event} ON {table}
                            BEGIN
                              INSERT OR IGNORE INTO sync_outbox(
                                entity, entity_id, operation, payload, created_at, synced, attempts, idempotency_key)
                              VALUES(
                                '{entity}', CAST({ref}.id AS TEXT), '{op}',
                                '{{"entity":"{entity}","operation":"{op}","entity_id":CAST({ref}.id AS TEXT)}}',
                                datetime('now'), 0, 0,
                                '{entity}_' || CAST({ref}.id AS TEXT) || '_{op}_' || hex(randomblob(8))
                              );
                            END"""
                    )
                except sqlite3.Error:
                    pass
        for sql in [
            "CREATE INDEX IF NOT EXISTS idx_drive_jobs_status ON drive_jobs(status)",
            "CREATE INDEX IF NOT EXISTS idx_drive_jobs_category ON drive_jobs(category)",
            "CREATE INDEX IF NOT EXISTS idx_sync_outbox_created ON sync_outbox(created_at)",
            "CREATE INDEX IF NOT EXISTS idx_storage_accounts_priority ON storage_accounts(priority)",
        ]:
            try:
                conn.execute(sql)
            except sqlite3.Error:
                pass
        conn.commit()

    _set_meta(conn, "schema_version", SCHEMA_VERSION)
    conn.commit()


DEFAULT_COURSES = [
    ("Motorcycle (Basic)", "Bike", 30, 5000, "Basic motorcycle training - 1 month"),
    ("Motorcycle (Standard)", "Bike", 45, 8000, "Standard motorcycle - 45 days"),
    ("Scooter (Basic)", "Scooter", 30, 4500, "Basic scooter training - 1 month"),
    ("Scooter (Standard)", "Scooter", 45, 7000, "Standard scooter - 45 days"),
    ("Car (Basic)", "Car", 30, 8000, "Basic car training - 1 month"),
    ("Car (Standard)", "Car", 45, 12000, "Standard car - 45 days"),
    ("Car (Premium)", "Car", 60, 18000, "Premium car - 2 months"),
    ("Jeep Training", "Jeep", 45, 15000, "Jeep training - 45 days"),
    ("Bus Training", "Bus", 60, 25000, "Bus training - 2 months"),
    ("Truck Training", "Truck", 60, 22000, "Truck training - 2 months"),
    ("Rapid Course (7 days)", "Custom", 7, 3000, "Rapid 7-day training"),
    ("Custom Course", "Custom", 30, 10000, "Custom duration and fee"),
]

DEFAULT_EXPENSE_CATEGORIES = [
    "Fuel", "Vehicle Maintenance", "Staff Salary", "Office Rent", "Electricity",
    "Internet", "Advertising", "Vehicle Insurance", "Equipment", "Printing",
    "Government Fees", "Miscellaneous",
]


def _seed(conn):
    defaults = [
        ("company_name", "Namaste Buddha Motor Driving Center"),
        ("company_address", "Budhanilkantha-12, Kaphan, Kathmandu"),
        ("company_phone", "9862217325 / 9801033781"),
        ("company_email", ""),
        ("company_pan", ""),
        ("company_license", ""),
        ("theme", "dark"),
        ("language", "en"),
        ("backup_enabled", "1"),
        ("auto_update", "0"),
        ("printer_type", "A4"),
        ("install_date", datetime.date.today().isoformat()),
        ("currency", "Rs"),
        ("receipt_footer", "Thank you for choosing Namaste Buddha Motor Driving Center"),
        ("receipt_base_url", "http://127.0.0.1:8787"),
        ("receipt_host", "127.0.0.1"),
        ("primary_admin_email", "ngibeshlamamoktan@gmail.com"),
        ("last_backup_at", ""),
    ]
    for key, value in defaults:
        conn.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", (key, value))
    for name, ctype, days, fee, desc in DEFAULT_COURSES:
        conn.execute(
            "INSERT OR IGNORE INTO courses(name,type,duration_days,fee,description) VALUES(?,?,?,?,?)",
            (name, ctype, days, fee, desc),
        )
    now = datetime.datetime.now().isoformat(timespec="seconds")
    for name in DEFAULT_EXPENSE_CATEGORIES:
        conn.execute(
            "INSERT OR IGNORE INTO expense_categories(name,active,created_at) VALUES(?,1,?)",
            (name, now),
        )
    conn.commit()


def init_db():
    ensure_db_dir()
    conn = get_db()
    try:
        conn.executescript(BASE_SCHEMA)
        _migrate(conn)
        _seed(conn)
        conn.execute("PRAGMA optimize")
    finally:
        conn.close()


# ----------------------------------------------------------------------------
# Settings / audit helpers
# ----------------------------------------------------------------------------
def get_setting(key, default=None):
    try:
        conn = get_db()
        row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        conn.close()
        return row[0] if row else default
    except Exception:
        return default


def set_setting(key, value):
    conn = get_db()
    try:
        conn.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (key, str(value)))
        conn.commit()
    finally:
        conn.close()


def record_audit(user, action, details=""):
    try:
        conn = get_db()
        conn.execute(
            "INSERT INTO audit_log(user,action,timestamp,details) VALUES(?,?,?,?)",
            (user or "system", action, datetime.datetime.now().isoformat(timespec="seconds"), details),
        )
        conn.commit()
        conn.close()
    except Exception:
        pass


def user_count():
    conn = get_db()
    try:
        return conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    finally:
        conn.close()


# ----------------------------------------------------------------------------
# Verified backup / restore
# ----------------------------------------------------------------------------
def backup_database(destination=None, tag="manual"):
    ensure_db_dir()
    if destination is None:
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        folder = os.path.join(os.path.dirname(DB_PATH), "backups")
        os.makedirs(folder, exist_ok=True)
        destination = os.path.join(folder, f"erp_{tag}_{stamp}.db")
    os.makedirs(os.path.dirname(os.path.abspath(destination)), exist_ok=True)
    src = get_db()
    dst = sqlite3.connect(destination)
    try:
        with dst:
            src.backup(dst)
    finally:
        src.close()
        dst.close()
    check = sqlite3.connect(destination)
    try:
        integrity = check.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise RuntimeError(f"Backup verification failed: {integrity}")
    finally:
        check.close()
    return destination


def validate_database(path):
    if not os.path.exists(path):
        return False, "File does not exist"
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        conn.close()
    except Exception as exc:
        return False, str(exc)
    if integrity != "ok":
        return False, f"Integrity check: {integrity}"
    required = {"users", "students", "courses", "billing", "payments", "settings"}
    missing = required - tables
    if missing:
        return False, "Missing tables: " + ", ".join(sorted(missing))
    return True, "ok"


def restore_database(source):
    ok, message = validate_database(source)
    if not ok:
        raise RuntimeError(f"Invalid backup: {message}")
    pre = backup_database(tag="pre_restore")
    ensure_db_dir()

    def _overwrite(target_source):
        src = sqlite3.connect(target_source)
        dst = get_db()
        try:
            with dst:
                src.backup(dst)
            dst.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            src.close()
            dst.close()

    try:
        _overwrite(source)
        ok, message = validate_database(DB_PATH)
        if not ok:
            raise RuntimeError(message)
    except Exception as exc:
        # Roll back automatically to the verified pre-restore backup.
        try:
            _overwrite(pre)
        except Exception:
            pass
        raise RuntimeError(f"Restore failed and was rolled back: {exc}")
    return pre
