import sqlite3, os, hashlib, datetime

DB_PATH = os.path.join(os.environ.get("APPDATA", os.path.dirname(os.path.abspath(__file__))), "NamasteBuddhaERP", "erp.db")

def ensure_db_dir():
    d = os.path.dirname(DB_PATH)
    if not os.path.exists(d):
        os.makedirs(d, exist_ok=True)

def get_db():
    ensure_db_dir()
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db(); c = conn.cursor()
    c.executescript("""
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
            FOREIGN KEY(student_id) REFERENCES students(id)
        );
        CREATE TABLE IF NOT EXISTS payments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL, course_id INTEGER,
            amount REAL NOT NULL, date TEXT, method TEXT DEFAULT 'Cash',
            notes TEXT, balance_before REAL DEFAULT 0,
            balance_after REAL DEFAULT 0, invoice_no TEXT,
            FOREIGN KEY(student_id) REFERENCES students(id),
            FOREIGN KEY(course_id) REFERENCES courses(id)
        );
        CREATE TABLE IF NOT EXISTS expenses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category TEXT NOT NULL, amount REAL NOT NULL, date TEXT,
            description TEXT, receipt TEXT, recurring INTEGER DEFAULT 0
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
    """)
    pw = hashlib.sha256("namaste2026driving".encode()).hexdigest()
    c.execute("INSERT OR REPLACE INTO users VALUES (1,'krishna kaka',?,'Krishna Kaka','Admin','','',1)", (pw,))
    install_date = datetime.date.today().isoformat()
    for k,v in [('company_name','Namaste Buddha Motor Driving Center'),('theme','dark'),
                ('language','en'),('backup_enabled','1'),('auto_update','1'),
                ('printer_type','A4'),('install_date',install_date),
                ('currency','Rs'),('receipt_footer','Thank you for choosing us')]:
        c.execute("INSERT OR IGNORE INTO settings VALUES (?,?)", (k,v))
    default_courses = [
        ('Motorcycle (Basic)','Bike',30,5000,'Basic motorcycle training - 1 month'),
        ('Motorcycle (Standard)','Bike',45,8000,'Standard motorcycle - 45 days'),
        ('Scooter (Basic)','Scooter',30,4500,'Basic scooter training - 1 month'),
        ('Scooter (Standard)','Scooter',45,7000,'Standard scooter - 45 days'),
        ('Car (Basic)','Car',30,8000,'Basic car training - 1 month'),
        ('Car (Standard)','Car',45,12000,'Standard car - 45 days'),
        ('Car (Premium)','Car',60,18000,'Premium car - 2 months'),
        ('Jeep Training','Jeep',45,15000,'Jeep training - 45 days'),
        ('Bus Training','Bus',60,25000,'Bus training - 2 months'),
        ('Truck Training','Truck',60,22000,'Truck training - 2 months'),
        ('Rapid Course (7 days)','Custom',7,3000,'Rapid 7-day training'),
        ('Custom Course','Custom',30,10000,'Custom duration and fee'),
    ]
    for cn,ct,cd,cf,cdesc in default_courses:
        c.execute("INSERT OR IGNORE INTO courses(name,type,duration_days,fee,description) VALUES(?,?,?,?,?)",
                  (cn,ct,cd,cf,cdesc))
    conn.commit(); conn.close()

def seed_sample_data():
    pass
