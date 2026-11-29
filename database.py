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
import json
import datetime
import secrets
import shutil
import sys
import tempfile
import threading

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
        if parent_name == "dist" or parent_name.startswith("dist_"):
            return os.path.dirname(os.path.dirname(exe_dir))
        return exe_dir
    return os.path.dirname(os.path.abspath(__file__))


BASE_DIR = _base_dir()
DB_PATH = os.path.join(BASE_DIR, "erp.db")

SCHEMA_VERSION = 13
PBKDF2_ITERATIONS = 260_000
# Keep replay storage bounded. The oldest completed entries are evicted inside
# the same write transaction that inserts a new one; active requests never see
# a partially pruned ledger.
IDEMPOTENCY_LEDGER_LIMIT = 10_000


# ----------------------------------------------------------------------------
# Connections
# ----------------------------------------------------------------------------
def ensure_db_dir():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)


class ERPConnection(sqlite3.Connection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._document_lock = threading.RLock()
        self._document_callbacks = []
        self._document_savepoints = []

    @staticmethod
    def _command(sql):
        text = str(sql or "").lstrip()
        while text.startswith("--") or text.startswith("/*"):
            if text.startswith("--"):
                newline = text.find("\n")
                text = "" if newline < 0 else text[newline + 1:].lstrip()
            else:
                end = text.find("*/", 2)
                text = "" if end < 0 else text[end + 2:].lstrip()
        parts = text.split(None, 2)
        if not parts:
            return ""
        command = parts[0].upper()
        if command == "ROLLBACK" and len(parts) > 1 and parts[1].upper() == "TO":
            return "ROLLBACK TO"
        return command

    @staticmethod
    def _savepoint_name(sql):
        parts = str(sql or "").strip().rstrip(";").split()
        return parts[-1].strip('"`[]').casefold() if len(parts) > 1 else ""

    def add_document_callback(self, callback):
        with self._document_lock:
            self._document_callbacks.append(callback)
            active = self.in_transaction
        if not active:
            self._finish_documents(True)

    def _take_documents(self, start=0):
        with self._document_lock:
            callbacks = self._document_callbacks[start:]
            del self._document_callbacks[start:]
            return callbacks

    def _finish_documents(self, committed, start=0):
        callbacks = self._take_documents(start)
        if committed:
            with self._document_lock:
                self._document_savepoints.clear()
        for callback in callbacks:
            try:
                callback(committed)
            except Exception:
                pass

    def commit(self):
        super().commit()
        self._finish_documents(True)

    def rollback(self):
        super().rollback()
        self._finish_documents(False)

    def close(self):
        self._finish_documents(False)
        super().close()

    def execute(self, sql, parameters=()):
        command = self._command(sql)
        cursor = super().execute(sql, parameters)
        if command == "SAVEPOINT":
            with self._document_lock:
                self._document_savepoints.append(
                    (self._savepoint_name(sql), len(self._document_callbacks))
                )
        elif command in ("ROLLBACK TO", "RELEASE"):
            name = self._savepoint_name(sql)
            with self._document_lock:
                index = next((i for i in range(len(self._document_savepoints) - 1, -1, -1)
                              if self._document_savepoints[i][0] == name), None)
                mark = self._document_savepoints[index][1] if index is not None else 0
                if index is not None:
                    if command == "ROLLBACK TO":
                        del self._document_savepoints[index + 1:]
                    else:
                        del self._document_savepoints[index:]
            if command == "ROLLBACK TO":
                self._finish_documents(False, mark)
            elif not self.in_transaction:
                self._finish_documents(True)
        elif command in ("COMMIT", "END"):
            if not self.in_transaction:
                self._finish_documents(True)
        elif command == "ROLLBACK":
            self._finish_documents(False)
        elif command == "BEGIN":
            with self._document_lock:
                self._document_savepoints.clear()
        return cursor

    def executescript(self, sql_script):
        if self.in_transaction:
            self.commit()
        return super().executescript(sql_script)


def get_db():
    ensure_db_dir()
    conn = sqlite3.connect(
        DB_PATH, check_same_thread=False, timeout=15, factory=ERPConnection,
    )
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
    admission_time TEXT DEFAULT '',
    instructor_id INTEGER, status TEXT DEFAULT 'Active',
    progress INTEGER DEFAULT 0, notes TEXT, photo_path TEXT,
    dob TEXT, blood_group TEXT, medical_notes TEXT,
    custom_bill_no TEXT DEFAULT '',
    admission_amount REAL DEFAULT 0, discount_amount REAL DEFAULT 0,
    final_amount REAL DEFAULT 0, advance_amount REAL DEFAULT 0,
    idempotency_key TEXT DEFAULT '',
    created_at TEXT, updated_at TEXT, version INTEGER DEFAULT 1,
    FOREIGN KEY(instructor_id) REFERENCES instructors(id)
);
CREATE TABLE IF NOT EXISTS courses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL, type TEXT NOT NULL,
    duration_days INTEGER DEFAULT 30, fee REAL DEFAULT 0,
    description TEXT, active INTEGER DEFAULT 1,
    deleted INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS student_courses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL, course_id INTEGER NOT NULL,
    start_date TEXT, end_date TEXT, status TEXT DEFAULT 'Active',
    fee REAL, discount REAL DEFAULT 0, total_fee REAL,
    deposit REAL DEFAULT 0, balance REAL DEFAULT 0,
    idempotency_key TEXT DEFAULT '',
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
    custom_bill_no TEXT DEFAULT '',
    advance_amount REAL DEFAULT 0,
    package_name TEXT DEFAULT '',
    idempotency_key TEXT DEFAULT '',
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
    custom_bill_no TEXT DEFAULT '',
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
CREATE TABLE IF NOT EXISTS incomes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL, amount REAL NOT NULL, date TEXT,
    description TEXT, source TEXT, method TEXT DEFAULT 'Cash',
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
CREATE TABLE IF NOT EXISTS income_categories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT UNIQUE NOT NULL,
    active INTEGER DEFAULT 1,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS mero_archive (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entity TEXT NOT NULL,
    source_id TEXT,
    payload TEXT NOT NULL,
    imported_at TEXT,
    UNIQUE(entity, source_id)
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
    custom_bill_no TEXT DEFAULT '',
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
CREATE TABLE IF NOT EXISTS relay_change_log (
    revision INTEGER PRIMARY KEY AUTOINCREMENT,
    entity TEXT NOT NULL CHECK (entity IN ('student','enrollment','payment','billing')),
    entity_id INTEGER NOT NULL,
    operation TEXT NOT NULL CHECK (operation IN ('create','update','delete')),
    row_json TEXT,
    changed_at TEXT NOT NULL,
    CHECK ((operation = 'delete' AND row_json IS NULL) OR
           (operation <> 'delete' AND row_json IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS idx_relay_change_entity
    ON relay_change_log(entity, entity_id, revision);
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
CREATE TABLE IF NOT EXISTS api_idempotency_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    scope TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    resource_type TEXT NOT NULL,
    resource_id INTEGER NOT NULL,
    response_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(user_id, scope, idempotency_key)
);
CREATE INDEX IF NOT EXISTS idx_api_idempotency_created
    ON api_idempotency_ledger(created_at, id);
CREATE TABLE IF NOT EXISTS services (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL, type TEXT,
    duration_days INTEGER DEFAULT 30,
    price_per_day REAL DEFAULT 0,
    total_price REAL DEFAULT 0,
    description TEXT, active INTEGER DEFAULT 1, created_at TEXT
);
CREATE TABLE IF NOT EXISTS inquiries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL, phone TEXT, email TEXT, address TEXT,
    interested_course TEXT, source TEXT,
    status TEXT DEFAULT 'New', follow_up_date TEXT, notes TEXT,
    created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS assets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    asset_no TEXT UNIQUE, name TEXT NOT NULL, category TEXT,
    purchase_date TEXT, cost REAL DEFAULT 0,
    status TEXT DEFAULT 'In Use', notes TEXT, created_at TEXT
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


class IdempotencyConflict(ValueError):
    """An idempotency key was reused for a different canonical request."""


def canonical_request_hash(payload):
    """Hash validated request data without retaining credentials or raw bodies."""
    encoded = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def get_idempotency_record(conn, user_id, scope, idempotency_key, request_hash):
    """Read a replay inside the caller's write transaction.

    The unique ledger key and BEGIN IMMEDIATE serialization make this check and
    the corresponding resource write one concurrency-safe operation.
    """
    row = conn.execute(
        """SELECT user_id,scope,idempotency_key,request_hash,resource_type,
                  resource_id,response_json,created_at
           FROM api_idempotency_ledger
           WHERE user_id=? AND scope=? AND idempotency_key=?""",
        (int(user_id), scope, idempotency_key),
    ).fetchone()
    if row is None:
        return None
    if not hmac.compare_digest(row["request_hash"], request_hash):
        raise IdempotencyConflict("Idempotency-Key was used for a different payload")
    return dict(row)


def save_idempotency_response(conn, user_id, scope, idempotency_key, request_hash,
                              resource_type, resource_id, response):
    """Persist the original response and prune old entries without committing."""
    response_json = json.dumps(
        response, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        allow_nan=False,
    )
    conn.execute(
        """INSERT INTO api_idempotency_ledger(
               user_id,scope,idempotency_key,request_hash,resource_type,
               resource_id,response_json,created_at)
           VALUES(?,?,?,?,?,?,?,?)""",
        (
            int(user_id), scope, idempotency_key, request_hash, resource_type,
            int(resource_id), response_json,
            datetime.datetime.now().isoformat(timespec="seconds"),
        ),
    )
    conn.execute(
        """DELETE FROM api_idempotency_ledger
           WHERE id IN (
               SELECT id FROM api_idempotency_ledger
               ORDER BY id DESC LIMIT -1 OFFSET ?
           )""",
        (IDEMPOTENCY_LEDGER_LIMIT,),
    )


def idempotency_response(record):
    """Return the stored create response with an explicit replay indicator."""
    response = json.loads(record["response_json"])
    if not isinstance(response, dict):
        raise ValueError("Stored idempotency response is invalid")
    response["idempotent_replay"] = True
    return response


_RELAY_CHANGE_SNAPSHOTS = {
    "students": (
        "student",
        ("id", "admission_no", "name", "father_name", "phone", "email",
         "address", "license_category", "package_name", "admission_date",
         "status", "admission_amount", "discount_amount", "final_amount",
         "advance_amount", "version", "custom_bill_no"),
    ),
    "student_courses": (
        "enrollment",
        ("id", "student_id", "course_id", "start_date", "end_date",
         "status", "fee", "discount", "total_fee", "deposit", "balance"),
    ),
    "payments": (
        "payment",
        ("id", "student_id", "course_id", "amount", "date", "method",
         "balance_before", "balance_after", "invoice_no", "receipt_no",
         "credit_after", "status", "custom_bill_no"),
    ),
    "billing": (
        "billing",
        ("id", "invoice_no", "student_id", "amount", "discount", "tax",
         "total", "paid", "due", "method", "date", "status",
         "custom_bill_no", "advance_amount", "package_name"),
    ),
}


def _normalise_trigger_sql(value) -> str:
    return " ".join(str(value or "").split())


def _install_relay_change_capture(conn):
    """Atomically verify and repair all relay triggers on current databases."""
    conn.execute("SAVEPOINT relay_change_capture")
    try:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS relay_change_log (
                revision INTEGER PRIMARY KEY AUTOINCREMENT,
                entity TEXT NOT NULL CHECK (entity IN ('student','enrollment','payment','billing')),
                entity_id INTEGER NOT NULL,
                operation TEXT NOT NULL CHECK (operation IN ('create','update','delete')),
                row_json TEXT,
                changed_at TEXT NOT NULL,
                CHECK ((operation = 'delete' AND row_json IS NULL) OR
                       (operation <> 'delete' AND row_json IS NOT NULL))
            )
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_relay_change_entity
                ON relay_change_log(entity, entity_id, revision)
        """)
        existing = {
            row["name"]: _normalise_trigger_sql(row["sql"])
            for row in conn.execute(
                "SELECT name, sql FROM sqlite_master WHERE type='trigger'"
            ).fetchall()
        }
        expected = []
        for table, (entity, columns) in _RELAY_CHANGE_SNAPSHOTS.items():
            payload = ", ".join(
                "'%s', %s.%s" % (column, "{ref}", column) for column in columns
            )
            for operation, event, ref in (
                ("create", "INSERT", "NEW"),
                ("update", "UPDATE", "NEW"),
                ("delete", "DELETE", "OLD"),
            ):
                name = f"trg_relay_change_{table}_{operation}"
                expected.append(name)
                row_json = "NULL" if operation == "delete" else (
                    "json_object(" + payload.format(ref=ref) + ")"
                )
                expected_sql = f"""
                    CREATE TRIGGER {name}
                    AFTER {event} ON {table}
                    BEGIN
                        INSERT INTO relay_change_log(
                            entity, entity_id, operation, row_json, changed_at
                        ) VALUES (
                            '{entity}', {ref}.id, '{operation}', {row_json},
                            strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
                        );
                    END
                """
                if existing.get(name) != _normalise_trigger_sql(expected_sql):
                    conn.execute(f"DROP TRIGGER IF EXISTS {name}")
                    conn.execute(expected_sql)
        placeholders = ",".join("?" for _ in expected)
        installed = {
            row[0] for row in conn.execute(
                f"SELECT name FROM sqlite_master WHERE type='trigger' AND name IN ({placeholders})",
                expected,
            ).fetchall()
        }
        missing = sorted(set(expected) - installed)
        if missing:
            raise sqlite3.IntegrityError(
                "relay change-capture triggers are incomplete: " + ", ".join(missing)
            )
        conn.execute("RELEASE SAVEPOINT relay_change_capture")
    except BaseException:
        conn.execute("ROLLBACK TO SAVEPOINT relay_change_capture")
        conn.execute("RELEASE SAVEPOINT relay_change_capture")
        raise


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

    # ---- v5 -> v6: invoice document paths ----
    if current < 6:
        _add_column(conn, "billing", "invoice_png", "TEXT")
        _add_column(conn, "billing", "invoice_pdf", "TEXT")
        conn.commit()

    # ---- v6 -> v7: income categories + verbatim migration archive ----
    if current < 7:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS income_categories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL, active INTEGER DEFAULT 1, created_at TEXT
            );
            CREATE TABLE IF NOT EXISTS mero_archive (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                entity TEXT NOT NULL, source_id TEXT, payload TEXT NOT NULL,
                imported_at TEXT, UNIQUE(entity, source_id)
            );
        """)
        conn.commit()

    # ---- v7 -> v8: staff permissions, issued-by attribution, staff attendance ----
    # Additive only: every statement is idempotent and never rewrites existing rows.
    _add_column(conn, "users", "permissions", "TEXT DEFAULT '{}'")
    _add_column(conn, "users", "blur_dashboard", "INTEGER DEFAULT 0")
    _add_column(conn, "payments", "issued_by", "TEXT DEFAULT ''")
    _add_column(conn, "billing", "issued_by", "TEXT DEFAULT ''")
    _add_column(conn, "students", "issued_by", "TEXT DEFAULT ''")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS staff_attendance (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            staff_name TEXT,
            date TEXT,
            status TEXT DEFAULT 'Present',
            check_in TEXT,
            check_out TEXT,
            notes TEXT,
            created_by TEXT,
            created_at TEXT
        )
    """)
    conn.commit()

    # ---- v8 -> v9: attribution backfill + idempotency integrity ----
    # Additive only. Existing rows are never deleted or rewritten except to fill
    # previously blank issued_by columns from the preserved Mero source notes.
    _add_column(conn, "admission_forms", "issued_by", "TEXT DEFAULT ''")
    for table in ("payments", "billing", "students", "admission_forms"):
        _add_column(conn, table, "issued_by", "TEXT DEFAULT ''")
    for table in ("payments", "billing", "students", "admission_forms"):
        conn.execute(
            f"""
            UPDATE {table}
               SET issued_by = NULLIF(TRIM(SUBSTR(notes, INSTR(notes, 'issued_by=') + 10)), '')
             WHERE (issued_by IS NULL OR issued_by = '')
               AND notes LIKE '%issued_by=%'
            """
            if table != "admission_forms"
            else f"UPDATE {table} SET issued_by = '' WHERE issued_by IS NULL"
        )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_payments_issued_by ON payments(issued_by)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_billing_issued_by ON billing(issued_by)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_students_issued_by ON students(issued_by)")
    conn.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS ux_payments_idem
          ON payments(idempotency_key)
         WHERE idempotency_key IS NOT NULL AND idempotency_key <> ''
    """)
    conn.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS ux_payments_receipt_no
          ON payments(receipt_no)
         WHERE receipt_no IS NOT NULL AND receipt_no <> ''
    """)
    conn.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS ux_receipts_payment
          ON receipts(payment_id)
         WHERE payment_id IS NOT NULL
    """)
    conn.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS ux_staff_attendance_user_date
          ON staff_attendance(user_id, date)
         WHERE user_id IS NOT NULL
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_staff_attendance_date ON staff_attendance(date)")
    conn.commit()

    # ---- v9 -> v10: attribution on every notes/description-bearing module ----
    # Additive only. Rows keep their notes and receive an empty issued_by until
    # their next signed-in create/update. This block also repairs databases that
    # were already at v9 before this migration was introduced.
    if current < 10:
        for _issued_table in ("courses", "daily_attendance", "expenses", "incomes",
                              "inquiries", "assets", "services", "inventory",
                              "scheduling", "license_tests", "vehicles", "staff_attendance"):
            _add_column(conn, _issued_table, "issued_by", "TEXT DEFAULT ''")
        conn.commit()

    # ---- additive: admission amount, discount amount, final amount ----
    # Final amount is computed by the server and never trusted from the client.
    # Existing rows receive 0; historical fees and financial totals are untouched.
    for _amount_column in ("admission_amount", "discount_amount", "final_amount"):
        _add_column(conn, "students", _amount_column, "REAL DEFAULT 0")
    conn.commit()

    # ---- additive: custom bill number (display/storage only) ----
    # Never affects generated invoice_no/receipt_no, tokens, QR URLs, filenames,
    # or idempotency keys. Existing rows keep the default empty value.
    for _table in ("students", "billing", "payments", "receipts"):
        _add_column(conn, _table, "custom_bill_no", "TEXT DEFAULT ''")
    conn.commit()

    # ---- additive: advance pay, package tombstones, offline idempotency ----
    # advance_amount is the amount the client paid up-front against the final
    # package amount. final_amount is always derived (amount - discount).
    # courses.deleted keeps a tombstone so a removed package cannot reappear
    # when the Mero catalogue is imported again; historical enrollments keep
    # their course_id and remain readable.
    _add_column(conn, "students", "advance_amount", "REAL DEFAULT 0")
    _add_column(conn, "billing", "advance_amount", "REAL DEFAULT 0")
    _add_column(conn, "billing", "package_name", "TEXT DEFAULT ''")
    _add_column(conn, "courses", "deleted", "INTEGER DEFAULT 0")
    _add_column(conn, "students", "idempotency_key", "TEXT DEFAULT ''")
    _add_column(conn, "billing", "idempotency_key", "TEXT DEFAULT ''")
    _add_column(conn, "student_courses", "idempotency_key", "TEXT DEFAULT ''")
    conn.commit()

    # ---- v10 -> v11: transactional, revisioned device-relay change capture ----
    # This stream is independent of sync_outbox.synced. Explicit column
    # allowlists keep notes, document paths, identity documents, and other
    # free-form/sensitive fields out of device snapshots. Deletes retain only a
    # tombstone; existing rows are deliberately not backfilled (clients receive
    # current authorized rows in their signed baseline).

    # ---- v11 -> v12: durable, user/scope-bound API idempotency ----
    # Additive only: shared desktop/phone databases keep every ERP row and the
    # existing per-resource keys used by the device relay. The new UNIQUE key
    # serializes API retries without rewriting or deduplicating historical data.
    if current < 12:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS api_idempotency_ledger (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                scope TEXT NOT NULL,
                idempotency_key TEXT NOT NULL,
                request_hash TEXT NOT NULL,
                resource_type TEXT NOT NULL,
                resource_id INTEGER NOT NULL,
                response_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(user_id, scope, idempotency_key)
            )
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_api_idempotency_created
            ON api_idempotency_ledger(created_at, id)
        """)
        conn.commit()

    # ---- v12 -> v13: preserve the admission time selected in native clients ----
    if current < 13:
        _add_column(conn, "students", "admission_time", "TEXT DEFAULT ''")
        conn.commit()

    # Install/repair on every startup, not only while migrating an older marker.
    # A database already marked v11/v12 may have lost a trigger independently;
    # verify the complete set before recording the current schema version.
    _install_relay_change_capture(conn)
    conn.commit()

    _set_meta(conn, "schema_version", SCHEMA_VERSION)
    conn.commit()


def _mero_package(category, days, fee):
    days = int(days)
    label = f"{days} days" if category in ("Car", "Bike", "scooter") else (
        "single day" if days == 1 else f"{days} days"
    )
    return (
        f"{category} - {label}", category, days, float(fee),
        f"Mero Driving package. Current catalog price Rs {float(fee):,.2f}. Editable in Driving packages.",
    )


# Authoritative Mero Driving catalogue from _mero_export/centers.json. Keep the
# generated rows in sync with that export; fresh installations must never fall
# back to the retired starter packages below.
MERO_COURSES = [
    *[_mero_package("Car", days, fee) for days, fee in (
        (1, 800), (5, 3500), (7, 5000), (10, 7000),
        (15, 9500), (20, 13000), (30, 19500),
    )]
] + [
    *[_mero_package("Bike", days, fee) for days, fee in (
        (1, 400), (5, 2000), (7, 3000), (10, 4000),
        (15, 5000), (20, 7500), (30, 9500),
    )]
] + [
    *[_mero_package("scooter", days, fee) for days, fee in (
        (1, 400), (3, 1200), (5, 2000), (7, 3000),
        (10, 4000), (15, 5000), (20, 7500), (30, 9500),
    )]
] + [
    _mero_package("EV Rickshaw Parking", 1, 50),
    _mero_package("EV Rickshaw Parking", 2, 1500),
    _mero_package("Car vehicle Parking", 1, 100),
    _mero_package("Car vehicle Parking", 2, 2000),
    _mero_package("Field cash bill pad Car Bike Scooter", 1, 75),
    _mero_package("EV New Car Parking", 1, 100),
    _mero_package("EV New Car Parking", 2, 2500),
]

# Compatibility alias for callers that used the old default-course constant.
DEFAULT_COURSES = MERO_COURSES


def normalize_package_name(value):
    """Normalize catalogue labels without changing their stored spelling."""
    return " ".join(str(value or "").split()).casefold()


# Historical Mero exports used "1 days" for this one-day parking package.
MERO_PACKAGE_ALIASES = {
    normalize_package_name("Field cash bill pad Car Bike Scooter - 1 days"):
        normalize_package_name("Field cash bill pad Car Bike Scooter - single day"),
}


def mero_package_key(name):
    key = normalize_package_name(name)
    return MERO_PACKAGE_ALIASES.get(key, key)


def mero_package_name(category, days):
    category = str(category or "").strip()
    days = int(days)
    if category.casefold() in ("car", "bike", "scooter"):
        label = f"{days} days"
    else:
        label = "single day" if days == 1 else f"{days} days"
    return f"{category} - {label}"


MERO_PACKAGE_BY_KEY = {
    mero_package_key(row[0]): {
        "name": row[0], "type": row[1], "duration_days": int(row[2]),
        "fee": float(row[3]), "description": row[4],
    }
    for row in MERO_COURSES
}


def find_mero_package_identity(name, course_type=None):
    """Return the canonical catalogue identity without comparing duration."""
    spec = MERO_PACKAGE_BY_KEY.get(mero_package_key(name))
    if spec is None:
        return None
    if course_type not in (None, "") and normalize_package_name(course_type) != normalize_package_name(spec["type"]):
        return None
    return dict(spec)


def is_valid_mero_duration(value):
    """Whether a stored duration is an integer in the editable supported range."""
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 3650


def is_authoritative_mero_course(name, course_type=None, duration_days=None):
    """Whether a row has a catalogue identity and a valid editable duration."""
    return (
        find_mero_package_identity(name, course_type) is not None
        and is_valid_mero_duration(duration_days)
    )


def find_mero_package(name, course_type=None, duration_days=None):
    """Return the canonical package only for exact create/import matching."""
    spec = find_mero_package_identity(name, course_type)
    if spec is None:
        return None
    if duration_days not in (None, ""):
        try:
            duration = int(duration_days)
            if isinstance(duration_days, bool) or (
                isinstance(duration_days, float) and duration_days != duration
            ):
                return None
            if duration != spec["duration_days"]:
                return None
        except (TypeError, ValueError, OverflowError):
            return None
    return dict(spec)


def tombstone_course_keys(conn):
    """Return normalized identities that have at least one permanent tombstone."""
    return {
        mero_package_key(row["name"]) for row in conn.execute(
            "SELECT name FROM courses WHERE COALESCE(deleted,0)<>0"
        )
    }


def find_course_name_match(conn, name, exclude_id=None):
    """Find equivalent course names, preferring tombstones over live duplicates."""
    key = mero_package_key(name)
    first_live = None
    for row in conn.execute("SELECT id,name,deleted FROM courses ORDER BY id"):
        if exclude_id is not None and int(row["id"]) == int(exclude_id):
            continue
        if mero_package_key(row["name"]) == key:
            if int(row["deleted"] or 0):
                return row
            if first_live is None:
                first_live = row
    return first_live


def ensure_mero_courses(conn, historical_combos=()):
    """Add only missing Mero packages and map historical combinations to ids.

    Tombstones always win over aliases and casing variants. Existing inactive
    packages stay inactive. An unknown historical combination may reuse an
    existing historical row, but can never create a new custom package.
    """
    rows_by_key = {}
    for row in conn.execute("SELECT id,name,deleted FROM courses ORDER BY id"):
        key = mero_package_key(row["name"])
        current = rows_by_key.get(key)
        if current is None or (not int(current["deleted"] or 0) and int(row["deleted"] or 0)):
            rows_by_key[key] = row

    added = 0
    for spec in MERO_PACKAGE_BY_KEY.values():
        key = mero_package_key(spec["name"])
        if key in rows_by_key:
            continue
        cur = conn.execute(
            "INSERT INTO courses(name,type,duration_days,fee,description,active) VALUES(?,?,?,?,?,1)",
            (spec["name"], spec["type"], spec["duration_days"], spec["fee"], spec["description"]),
        )
        rows_by_key[key] = {"id": cur.lastrowid, "name": spec["name"], "deleted": 0}
        added += 1

    course_map = {}
    for service, raw_days in historical_combos:
        days = max(1, int(raw_days or 0))
        name = mero_package_name(service, days)
        spec = find_mero_package(name, service, days)
        key = mero_package_key(spec["name"] if spec else name)
        row = rows_by_key.get(key)
        if row is None:
            raise ValueError(
                f"No authoritative Mero Driving package or existing historical row for {name!r}"
            )
        course_map[(service, int(raw_days or 0))] = int(row["id"])
    return course_map, added


# One-time cleanup applies only to the retired starter packages, never to the
# authoritative Mero rows. Tombstones are kept permanently and historical
# enrollments are never rewritten or removed.
LEGACY_STARTER_COURSES = [
    "Motorcycle (Basic)", "Motorcycle (Standard)", "Scooter (Basic)",
    "Scooter (Standard)", "Car (Basic)", "Car (Standard)", "Car (Premium)",
    "Jeep Training", "Bus Training", "Truck Training", "Rapid Course (7 days)",
    "Custom Course",
]


def _cleanup_legacy_courses(conn):
    marker = conn.execute(
        "SELECT value FROM settings WHERE key='courses_legacy_cleanup_v1'").fetchone()
    if marker:
        return
    names = ",".join("?" for _ in LEGACY_STARTER_COURSES)
    conn.execute(
        f"""UPDATE courses SET deleted=1, active=0, issued_by='migration'
            WHERE LOWER(name) IN ({names})
              AND COALESCE(deleted,0)=0""",
        [n.lower() for n in LEGACY_STARTER_COURSES],
    )
    conn.execute(
        "INSERT OR REPLACE INTO settings(key,value) VALUES('courses_legacy_cleanup_v1','1')")
    conn.commit()

DEFAULT_EXPENSE_CATEGORIES = [
    "Fuel", "Vehicle Maintenance", "Staff Salary", "Office Rent", "Electricity",
    "Internet", "Advertising", "Vehicle Insurance", "Equipment", "Printing",
    "Government Fees", "Miscellaneous",
]

DEFAULT_INCOME_CATEGORIES = [
    "Student Fees", "Due Payment", "Advance Payment", "Other Income",
]


def _seed(conn):
    defaults = [
        ("company_name", "Namaste Buddha Driving Training Center"),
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
        ("receipt_footer", "Thank you for choosing Namaste Buddha Driving Training Center"),
        ("receipt_base_url", "http://127.0.0.1:8787"),
        ("receipt_host", "127.0.0.1"),
        ("primary_admin_email", "namastebuddha11@gmail.com"),
        ("last_backup_at", ""),
    ]
    for key, value in defaults:
        conn.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", (key, value))
    # Courses are seeded exactly once, and only into a genuinely fresh course
    # table. A removal (tombstone) must stay removed across restarts, and
    # deleting every package must not repopulate the list.
    courses_seeded = conn.execute(
        "SELECT value FROM settings WHERE key='courses_seeded'").fetchone()
    if not courses_seeded:
        if conn.execute("SELECT COUNT(*) FROM courses").fetchone()[0] == 0:
            for name, ctype, days, fee, desc in MERO_COURSES:
                conn.execute(
                    "INSERT INTO courses(name,type,duration_days,fee,description) VALUES(?,?,?,?,?)",
                    (name, ctype, days, fee, desc),
                )
        conn.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('courses_seeded','1')")
    now = datetime.datetime.now().isoformat(timespec="seconds")
    for name in DEFAULT_EXPENSE_CATEGORIES:
        conn.execute(
            "INSERT OR IGNORE INTO expense_categories(name,active,created_at) VALUES(?,1,?)",
            (name, now),
        )
    for name in DEFAULT_INCOME_CATEGORIES:
        conn.execute(
            "INSERT OR IGNORE INTO income_categories(name,active,created_at) VALUES(?,1,?)",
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
        _cleanup_legacy_courses(conn)
        conn.execute("PRAGMA optimize")
    finally:
        conn.close()


# ----------------------------------------------------------------------------
# Settings / audit helpers
# ----------------------------------------------------------------------------
def get_setting_on_connection(conn, key, default=None):
    """Read a setting from the caller's connection and transaction snapshot."""
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row[0] if row else default


def get_setting(key, default=None):
    try:
        conn = get_db()
        try:
            return get_setting_on_connection(conn, key, default)
        finally:
            conn.close()
    except Exception:
        return default


def set_setting(key, value):
    conn = get_db()
    try:
        conn.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (key, str(value)))
        conn.commit()
    finally:
        conn.close()


def record_audit_on_connection(conn, user, action, details=""):
    conn.execute(
        "INSERT INTO audit_log(user,action,timestamp,details) VALUES(?,?,?,?)",
        (user or "system", action, datetime.datetime.now().isoformat(timespec="seconds"), details),
    )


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


def delete_student_cascade(student_id, user="system"):
    """Permanently delete a student and every dependent record.

    A plain ``DELETE FROM students`` fails while payments, enrollments,
    attendance, certificates, admission forms, invoices or receipts reference
    the student. This helper removes those dependants in foreign-key-safe order
    and also deletes the generated receipt/invoice files so no orphaned
    documents remain on disk.
    """
    conn = get_db()
    removed_files = []
    try:
        student = conn.execute("SELECT id, name FROM students WHERE id=?", (student_id,)).fetchone()
        if not student:
            raise ValueError("Student not found.")

        payment_ids = [r[0] for r in conn.execute(
            "SELECT id FROM payments WHERE student_id=?", (student_id,)
        ).fetchall()]

        # Remove generated document files before deleting their database rows.
        receipt_rows = conn.execute(
            "SELECT file_path, pdf_path FROM receipts WHERE student_id=? OR payment_id IN (%s)"
            % (",".join("?" for _ in payment_ids) or "NULL"),
            (student_id, *payment_ids),
        ).fetchall() if payment_ids else conn.execute(
            "SELECT file_path, pdf_path FROM receipts WHERE student_id=?", (student_id,)
        ).fetchall()
        for row in receipt_rows:
            for path in (row["file_path"], row["pdf_path"]):
                if path:
                    try:
                        if os.path.exists(path):
                            os.remove(path)
                            removed_files.append(path)
                    except Exception:
                        pass

        billing_rows = conn.execute(
            "SELECT invoice_no, invoice_png, invoice_pdf FROM billing WHERE student_id=?",
            (student_id,),
        ).fetchall()
        try:
            from invoices import invoice_paths
        except Exception:
            invoice_paths = None
        for row in billing_rows:
            paths = [row["invoice_png"], row["invoice_pdf"]]
            if invoice_paths and row["invoice_no"]:
                paths.extend(invoice_paths(row["invoice_no"]))
            for path in paths:
                if path:
                    try:
                        if os.path.exists(path):
                            os.remove(path)
                            removed_files.append(path)
                    except Exception:
                        pass

        conn.execute("BEGIN IMMEDIATE")
        for table in (
            "receipts", "admission_forms", "certificates", "daily_attendance",
            "scheduling", "license_tests", "payments", "billing", "student_courses",
        ):
            conn.execute(f"DELETE FROM {table} WHERE student_id=?", (student_id,))
        for payment_id in payment_ids:
            conn.execute(
                "DELETE FROM sync_outbox WHERE entity='payment' AND entity_id=?",
                (str(payment_id),),
            )
        conn.execute("DELETE FROM sync_outbox WHERE entity='student' AND entity_id=?", (str(student_id),))
        conn.execute("DELETE FROM students WHERE id=?", (student_id,))
        conn.commit()
        record_audit(user, "Deleted student (cascade)", f"{student_id} {student['name']}")
        return {"deleted": True, "student_id": student_id, "removed_files": removed_files}
    except Exception:
        conn.rollback()
        raise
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
    if destination is not None and os.path.dirname(os.path.abspath(destination)) == \
            os.path.join(os.path.dirname(DB_PATH), "backups"):
        _prune_tagged_snapshots(os.path.dirname(os.path.abspath(destination)), tag)
    return destination


def _prune_tagged_snapshots(folder, tag, keep=40):
    """Cap auto snapshots so the backups folder cannot grow without bound."""
    try:
        names = sorted(
            n for n in os.listdir(folder)
            if n.startswith(f"erp_{tag}_") and n.endswith(".db")
        )
    except OSError:
        return
    for name in names[:-keep] if keep else []:
        try:
            os.remove(os.path.join(folder, name))
        except OSError:
            pass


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
