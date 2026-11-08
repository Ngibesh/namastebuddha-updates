import tkinter as tk
from tkinter import ttk, messagebox, filedialog, simpledialog
import sqlite3, os, json, io, datetime, csv, hashlib, webbrowser, tempfile, threading, shutil, random, string, sys, faulthandler
from database import (
    init_db, get_db, DB_PATH, hash_password, verify_password, needs_rehash,
    validate_password, backup_database, restore_database, validate_database,
    get_setting, set_setting, record_audit, user_count,
)
from translations import Lang
from money import D, compute_total, compute_due, fmt
from ledger import record_payment, student_financials
from receipts import render_receipt, get_receipt_for_payment
from admission_form import AdmissionFormWindow
from cloud_backup import (
    FolderBackup, GoogleDriveClient, choose_account_for_upload, create_drive_job, get_storage_dashboard,
    list_connected_account_labels, list_drive_jobs, list_storage_accounts, process_drive_jobs_once,
    save_account_meta, save_allocation_settings, storage_overview,
    _load_config as cloud_config, _save_config as save_cloud_config, TOKEN_DIR as CLOUD_TOKEN_DIR,
)

HAS_PIL = False
try:
    from PIL import Image, ImageTk, ImageDraw, ImageFont
    HAS_PIL = True
except:
    pass

HAS_WIN32PRINT = False
try:
    import win32print
    import win32ui
    HAS_WIN32PRINT = True
except:
    pass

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

def _try_load_logo(parent, size, bg):
    for fn in ["namaste logo.jpeg", "namaste-logo.jpeg", "logo.png", "logo.jpg", "erp.ico"]:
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

COURSE_TYPES = ["Bike","Scooter","Car","Jeep","Bus","Truck","Custom"]
DURATION_OPTIONS = [7,15,30,45,60,90,120]
PAYMENT_METHODS = ["Cash","Bank Transfer","Digital Payment","Cheque","Other"]
ATTENDANCE_STATUS = ["Present","Absent","Late","Leave"]
BLOOD_GROUPS = ["A+","A-","B+","B-","AB+","AB-","O+","O-"]
LICENSE_CATEGORIES = ["A (Motorcycle)","B (Car/Jeep)","C (Truck)","D (Bus)","E (Scooter)","F (Other)"]

def make_id(prefix="INV", length=8):
    return prefix + ''.join(random.choices(string.digits, k=length))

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
        self.lang = Lang("en")
        self._remove_normal_exit_flag()
        root.protocol("WM_DELETE_WINDOW", self._on_close)
        try: root.state('zoomed')
        except: root.geometry("1400x900+0+0")
        root.minsize(1200,700)
        init_db()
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
        self._start_receipt_server()
        self.show_login()
        threading.Thread(target=self._auto_backup, daemon=True).start()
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
            self.audit("Configured LAN receipt service", f"host={self._get_setting('receipt_host')} base={receipt_base_url()}")
        except Exception as exc:
            try:
                self.audit("LAN receipt defaults failed", str(exc))
            except Exception:
                pass

    def _start_receipt_server(self):
        try:
            from server import start_receipt_server
            port = int(self._get_setting("receipt_port", "8787") or 8787)
            host = self._get_setting("receipt_host", "127.0.0.1") or "127.0.0.1"
            self.receipt_server = start_receipt_server(host=host, port=port)
            self.audit("Started receipt verification service", self.receipt_server.url)
        except Exception as exc:
            self.receipt_server = None
            self.audit("Receipt service unavailable", str(exc))

    def _get_setting(self, key, default=None):
        return get_setting(key, default)

    def _set_setting(self, key, value):
        try:
            set_setting(key, value)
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
                tree.insert("","end",values=r)
        return tree, vsb, hsb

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
            ("\U0001F393  "+S("admission"),"admission"),
            ("\U0001F4DD  Digital Admission Form","admission_form"),
            ("\U0001F393  "+S("students"),"student"),
            ("\U0001F4DA  "+S("courses"),"course"),
            ("\U0001F4D1  Enrollments","enroll"),
            ("\U0001F4B0  "+S("billing"),"billing"),
            ("\U0001F4B5  "+S("payments"),"payment"),
            ("\U0001F4C8  "+S("revenue"),"revenue"),
            ("\U0001F4B5  "+S("expenses"),"expense"),
            ("\U0001F4C9  "+S("profit"),"profit"),
            ("\U0001F9D1  "+S("instructors"),"instructor"),
            ("\U0001F697  "+S("vehicles"),"vehicle"),
            ("\U0001F4C5  "+S("scheduling"),"scheduling"),
            ("\u2705  "+S("attendance"),"attendance"),
            ("\U0001F3C1  "+S("license_tests"),"license"),
            ("\U0001F4DC  "+S("certificates"),"certificate"),
            ("\U0001F4E6  "+S("inventory"),"inventory"),
            ("\U0001F465  "+S("employees"),"employee"),
            ("\U0001F4CA  "+S("accounting"),"accounting"),
            ("\U0001F4CB  "+S("reports"),"reports"),
            ("\U0001F50D  "+S("search"),"search"),
            ("\u2699  "+S("settings"),"settings"),
            ("\U0001F4BE  "+S("backup_restore"),"backup"),
            ("\U0001F5B9  "+S("about"),"about"),
        ]
        bf = tk.Frame(sb, bg=self.THEME["sidebar"])
        bf.pack(fill="x", padx=5, pady=(4, 2))
        self.button(bf, S("backup_now"), self.backup, bg=self.THEME["card"], fg=self.THEME["fg"]).pack(fill="x",pady=1,ipady=2)
        self.button(bf, S("theme", theme=self.theme_name.title()), self.toggle_theme,
                    bg=self.THEME["card"], fg=self.THEME["fg"]).pack(fill="x",pady=1,ipady=2)
        self.button(bf, S("logout"), self.show_login, bg=self.THEME["highlight"]).pack(fill="x",pady=1,ipady=2)
        sf = tk.Frame(sb, bg=self.THEME["sidebar"])
        sf.pack(fill="both", expand=True, padx=5, pady=(4, 2))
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
        return hdr

    def open(self, module):
        if not self.user:
            self.show_login()
            return
        if self.password_change_required:
            self._change_password(force=True, on_success=self.show_dashboard)
            return
        m = {"dashboard":self.show_dashboard,"admission":self.show_admission,"student":self.show_students,"billing":self.show_billing,
             "revenue":self.show_revenue,"expense":self.show_expenses,"profit":self.show_profit,
             "instructor":self.show_instructors,"vehicle":self.show_vehicles,
             "scheduling":self.show_scheduling,"attendance":self.show_attendance,
             "license":self.show_license,"certificate":self.show_certificates,
             "inventory":self.show_inventory,"employee":self.show_employees,
             "accounting":self.show_accounting,"reports":self.show_reports,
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

    def _empty_state(self, parent, message):
        f = tk.Frame(parent, bg=self.THEME["bg"])
        f.pack(fill="both", expand=True)
        self.label(f, message, font=("Segoe UI",14), fg=self.THEME["accent"], bg=self.THEME["bg"]).pack(expand=True)

    # --- LOGIN ---
    def show_login(self):
        self.user = None
        self.current_module = None
        self.password_change_required = False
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
        self.label(lf, "Secure local sign-in", font=("Segoe UI",8), bg=self.THEME["card"],
                   fg=self.THEME["accent"]).grid(row=2,column=0,columnspan=2)

        def do_login():
            u = eu.get().strip()
            p = ep.get().strip()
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
                self.user = {"id": row["id"], "username": row["username"],
                             "full_name": row["full_name"], "role": row["role"]}
                self.password_change_required = force_change
            finally:
                conn.close()
            self.audit("Logged in", f"User {self.user['username']} logged in")
            if force_change:
                self._change_password(force=True, on_success=self.show_dashboard)
            else:
                self.show_dashboard()

        self.button(lf, S("login_btn"), do_login, font=("Segoe UI",11,"bold"),
                    bg=self.THEME["highlight"]).grid(row=3,column=0,columnspan=2,pady=15,ipadx=30,ipady=5)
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
        self.label(f, "First-run administrator setup", font=("Segoe UI",14)).pack(pady=10)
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
                messagebox.showerror("Setup failed", str(exc), parent=f)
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
        current_email = (self._get_setting("primary_admin_email", "ngibeshlamamoktan@gmail.com") or "").strip().lower()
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

    def _storage_manager(self):
        win = tk.Toplevel(self.root)
        win.title("Storage Manager")
        win.geometry("980x620"); win.configure(bg=self.THEME["bg"])
        self.label(win, "Google Drive storage accounts", font=("Segoe UI", 14, "bold"),
                   bg=self.THEME["bg"]).pack(anchor="w", padx=20, pady=(15, 4))
        self.label(win, "Each connected Google account keeps its own verified identity and quota. Google does not pool these quotas.",
                   font=("Segoe UI", 9), fg=self.THEME["accent"], bg=self.THEME["bg"]).pack(anchor="w", padx=20)
        top = tk.Frame(win, bg=self.THEME["bg"]); top.pack(fill="both", expand=True, padx=20, pady=10)
        tree, vsb, hsb = self.tree(top, ("Account", "Email", "Role", "Status", "Priority", "Quota", "Used", "Available", "Auto"), ())
        tree.pack(side="left", fill="both", expand=True); vsb.pack(side="right", fill="y"); hsb.pack(side="bottom", fill="x")
        summary = self.label(win, "", font=("Segoe UI", 10), bg=self.THEME["bg"])
        summary.pack(anchor="w", padx=20, pady=4)
        jobs_label = self.label(win, "Drive jobs: none", font=("Segoe UI", 9), bg=self.THEME["bg"])
        jobs_label.pack(anchor="w", padx=20, pady=4)

        def refresh():
            tree.delete(*tree.get_children())
            dashboard = get_storage_dashboard()
            for account in dashboard["accounts"]:
                tree.insert("", "end", values=(
                    account["label"], account["email"] or "unverified", account["role"], account["status"],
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
            return tree.item(sel[0], "values")[0] if sel else None

        def add_account():
            label = simpledialog.askstring("Add storage account", "Account label:", initialvalue="primary", parent=win)
            if not label:
                return
            label = label.strip()
            save_account_meta(label, role="Secondary Storage", priority=99, enabled=True, auto_upload=True, status="Authorization Required")
            self.audit("Added storage account label", label)
            refresh()

        def set_priority():
            label = selected()
            if not label:
                messagebox.showwarning("Storage", "Select an account first.", parent=win); return
            value = simpledialog.askinteger("Priority", "Lower number means higher priority:", initialvalue=10, parent=win)
            if value is None:
                return
            save_account_meta(label, priority=value)
            self.audit("Changed storage account priority", f"{label}={value}")
            refresh()

        def toggle_auto():
            label = selected()
            if not label:
                messagebox.showwarning("Storage", "Select an account first.", parent=win); return
            accounts = {a["label"]: a for a in list_storage_accounts()}
            save_account_meta(label, auto_upload=not accounts.get(label, {}).get("auto_upload", True))
            refresh()

        def disconnect_account():
            label = selected()
            if not label:
                messagebox.showwarning("Storage", "Select an account first.", parent=win); return
            client = GoogleDriveClient(label)
            client.disconnect()
            save_account_meta(label, status="Not Connected", last_error="Disconnected by administrator")
            self.audit("Disconnected storage account", label)
            refresh()

        def reauthorize():
            label = selected()
            if not label:
                messagebox.showwarning("Storage", "Select an account first.", parent=win); return
            try:
                GoogleDriveClient(label).authorize()
                save_account_meta(label, status="Connected", last_error="")
                self.audit("Connected storage account", label)
                messagebox.showinfo("Storage", f"Account '{label}' connected.", parent=win)
            except Exception as ex:
                messagebox.showerror("Storage", str(ex), parent=win)
            refresh()

        def process_jobs():
            try:
                results = process_drive_jobs_once(limit=20)
                messagebox.showinfo("Drive jobs", f"Processed {len(results)} job(s).", parent=win)
            except Exception as ex:
                messagebox.showerror("Drive jobs", str(ex), parent=win)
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

        bf = tk.Frame(win, bg=self.THEME["bg"]); bf.pack(fill="x", padx=20, pady=10)
        self.button(bf, "Add account", add_account, bg="#27ae60").pack(side="left", padx=4, ipadx=10)
        self.button(bf, "Set priority", set_priority).pack(side="left", padx=4, ipadx=10)
        self.button(bf, "Toggle auto", toggle_auto).pack(side="left", padx=4, ipadx=10)
        self.button(bf, "Disconnect", disconnect_account, bg="#e74c3c").pack(side="left", padx=4, ipadx=10)
        self.button(bf, "Reauthorize", reauthorize, bg="#8e44ad").pack(side="left", padx=4, ipadx=10)
        self.button(bf, "Process jobs", process_jobs, bg="#2980b9").pack(side="left", padx=4, ipadx=10)
        self.button(bf, "Allocation", change_allocation, bg="#e67e22").pack(side="left", padx=4, ipadx=10)
        self.button(bf, "Refresh", refresh).pack(side="right", padx=4, ipadx=10)
        self.button(bf, "Close", win.destroy, bg="#34495e").pack(side="right", padx=4, ipadx=10)
        refresh()

    def _manage_users(self):
        S = self.tr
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
            role_var = tk.StringVar(value="Receptionist")
            self.label(dlg, "Role:", bg=self.THEME["bg"]).grid(row=4, column=0, sticky="w", padx=15, pady=6)
            ttk.Combobox(dlg, textvariable=role_var, state="readonly",
                         values=["Super Administrator", "Administrator", "Accountant", "Instructor", "Receptionist"]).grid(row=4, column=1, sticky="ew", padx=10, pady=6)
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
                        conn.execute("INSERT INTO users(username,password,full_name,role,active,must_change_password,password_algo) VALUES(?,?,?,?,1,1,'bcrypt')",
                                     (username, hash_password(password), full_name, role_var.get()))
                        conn.commit()
                    finally:
                        conn.close()
                    self.audit("Created user account", username)
                    dlg.destroy(); load()
                except sqlite3.IntegrityError:
                    messagebox.showerror("Users", "That username already exists.", parent=dlg)
                except Exception as ex:
                    messagebox.showerror("Users", str(ex), parent=dlg)
            self.button(dlg, "Create user", save_user, bg="#27ae60").grid(row=5, column=0, columnspan=2, pady=15, ipadx=20, ipady=4)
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
        bf = tk.Frame(win, bg=self.THEME["bg"]); bf.pack(fill="x", padx=20, pady=10)
        self.button(bf, "Add user", add_user, bg="#27ae60").pack(side="left", padx=4, ipadx=10)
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
        self.clear()
        self.root.configure(bg=self.THEME["bg"])
        self.sidebar("dashboard")
        m = self.main_area()
        S = self.tr
        self.header(m, S("dashboard") + " \u2014 " + self.user['full_name'])
        today_d = datetime.date.today()
        today_s = today_d.isoformat()
        month_start_s = today_d.replace(day=1).isoformat()
        prev_month = today_d.replace(day=1) - datetime.timedelta(days=1)
        prev_month_start = prev_month.replace(day=1).isoformat()
        prev_month_end = today_d.replace(day=1).isoformat()
        year_start = today_d.replace(month=1, day=1).isoformat()
        prev_year_start = today_d.replace(year=today_d.year-1, month=1, day=1).isoformat()
        prev_year_end = today_d.replace(year=today_d.year-1, month=12, day=31).isoformat()
        conn = get_db(); c = conn.cursor()
        c.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE date=? AND status='Posted'", (today_s,)); today_rev = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(amount),0) FROM expenses WHERE date=?", (today_s,)); today_exp = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE date>=? AND status='Posted'", (month_start_s,)); month_rev = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(amount),0) FROM expenses WHERE date>=?", (month_start_s,)); month_exp = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE date>=? AND date<? AND status='Posted'", (prev_month_start, prev_month_end)); prev_month_rev = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE date>=? AND status='Posted'", (year_start,)); year_rev = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE date>=? AND date<=? AND status='Posted'", (prev_year_start, prev_year_end)); prev_year_rev = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE status='Posted'"); lifetime_rev = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(amount),0) FROM expenses"); lifetime_exp = c.fetchone()[0]
        c.execute("SELECT COUNT(*) FROM students WHERE status='Active'"); active_students = c.fetchone()[0]
        c.execute("SELECT COUNT(*) FROM daily_attendance WHERE date=? AND status='Present'", (today_s,)); today_att = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(balance),0) FROM student_courses WHERE status='Active'"); pending_fees = c.fetchone()[0]
        c.execute("SELECT COUNT(*) FROM scheduling WHERE date>=? AND status='Scheduled'", (today_s,)); upcoming = c.fetchone()[0]
        month_data = []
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
                nd = d.replace(month=d.month+1, day=1) if d.month < 12 else d.replace(year=d.year+1, month=1, day=1)
                me = nd.isoformat()
            c.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE date>=? AND date<? AND status='Posted'", (ms, me))
            month_data.append((d.strftime("%b %Y"), c.fetchone()[0]))
        year_data = []
        for i in range(4, -1, -1):
            y = today_d.year - i
            ys = datetime.date(y, 1, 1).isoformat()
            ye = datetime.date(y, 12, 31).isoformat()
            c.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE date>=? AND date<=? AND status='Posted'", (ys, ye))
            year_data.append((str(y), c.fetchone()[0]))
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
        ]
        for i, (l, v, cl) in enumerate(cards):
            self.card(cf, cl, l, v).grid(row=i//5, column=i%5, padx=4, pady=4, sticky="nsew")
            cf.grid_columnconfigure(i%5, weight=1)
        charts = tk.Frame(m, bg=self.THEME["bg"])
        charts.pack(fill="both", expand=True, padx=20, pady=(6, 8))
        nf = tk.LabelFrame(charts, text=S("13_month_comparison"), font=("Segoe UI", 10, "bold"),
                           fg=self.THEME["fg"], bg=self.THEME["card"], relief=tk.FLAT, bd=1)
        nf.pack(side="left", fill="both", expand=True, padx=(0, 8))
        self._draw_bar_chart(nf, month_data, "#e94560", height=220)
        yf = tk.LabelFrame(charts, text=S("5_year_comparison"), font=("Segoe UI", 10, "bold"),
                           fg=self.THEME["fg"], bg=self.THEME["card"], relief=tk.FLAT, bd=1)
        yf.pack(side="left", fill="both", expand=True, padx=(8, 0))
        self._draw_bar_chart(yf, year_data, "#3498db", height=220)

    # --- COURSE MANAGEMENT ---
    def show_courses(self):
        self.clear(); self.root.configure(bg=self.THEME["bg"]); self.sidebar("course"); m = self.main_area()
        S = self.tr
        h = self.header(m, S("course_management"))
        self.button(h, "+ "+S("add_record", item=S("course")), self._course_form,
                    bg="#27ae60", font=("Segoe UI",10,"bold")).pack(side="right",padx=10,pady=8,ipadx=10)
        conn = get_db(); c = conn.cursor()
        c.execute("SELECT id, name, type, duration_days, fee, description, active FROM courses ORDER BY id DESC")
        rows = c.fetchall(); conn.close()
        ef = tk.Frame(m, bg=self.THEME["bg"]); ef.pack(fill="both",expand=True,padx=20,pady=10)
        display_rows = [(r[0],r[1],r[2],str(r[3]),f"Rs. {r[4]:,.0f}",r[5] or "","Active" if r[6] else "Inactive") for r in rows]
        tree, vsb, hsb = self.tree(ef, ("ID",S("course_name"),S("type"),S("course_duration"),S("course_fee"),S("description"),S("status")), display_rows)
        tree.pack(side="left",fill="both",expand=True); vsb.pack(side="right",fill="y"); hsb.pack(side="bottom",fill="x")
        bf = tk.Frame(m, bg=self.THEME["bg"]); bf.pack(fill="x",padx=20,pady=5)
        def edit():
            sel = tree.selection()
            if sel: self._course_form(int(tree.item(sel[0],"values")[0]))
        def delete():
            sel = tree.selection()
            if not sel: return
            vals = tree.item(sel[0],"values")
            if messagebox.askyesno(S("confirm"), S("confirm_delete", item=S("course"))):
                try:
                    conn = get_db(); c = conn.cursor()
                    c.execute("DELETE FROM courses WHERE id=?", (int(vals[0]),))
                    conn.commit(); conn.close()
                    self.audit("Deleted course", vals[1])
                    self.show_courses()
                except sqlite3.IntegrityError:
                    messagebox.showerror(S("error"), "Cannot delete a course that has enrollments. Mark it inactive instead.", parent=self.root)
                except Exception as ex: messagebox.showerror(S("error"), str(ex))
        self.button(bf, S("edit_record", item=S("course")), edit).pack(side="left",padx=5,ipadx=10)
        self.button(bf, S("delete_record", item=S("course")), delete, bg="#e74c3c").pack(side="left",padx=5,ipadx=10)
        self.button(bf, S("refresh"), self.show_courses).pack(side="right",padx=5,ipadx=10)

    def _course_form(self, course_id=None):
        S = self.tr
        win = tk.Toplevel(self.root)
        win.title(S("edit_record", item=S("course")) if course_id else S("add_record", item=S("course")))
        win.geometry("500x450"); win.configure(bg=self.THEME["bg"])
        data = {}
        if course_id:
            try:
                conn = get_db(); c = conn.cursor()
                c.execute("SELECT * FROM courses WHERE id=?", (course_id,))
                cols = [d[0] for d in c.description]; r = c.fetchone(); conn.close()
                if r: data = dict(zip(cols, r))
            except: pass
        fmain = tk.Frame(win, bg=self.THEME["bg"]); fmain.pack(fill="both",expand=True,padx=20,pady=10)
        entries = {}
        row = 0
        self.label(fmain, S("course_name")+" *", bg=self.THEME["bg"]).grid(row=row,column=0,sticky="w",pady=5)
        e = self.entry(fmain); e.grid(row=row,column=1,sticky="ew",pady=5,padx=5)
        if "name" in data: e.insert(0, data["name"])
        entries["name"] = e; row += 1
        self.label(fmain, S("type")+" *", bg=self.THEME["bg"]).grid(row=row,column=0,sticky="w",pady=5)
        tv = tk.StringVar()
        cb = ttk.Combobox(fmain, textvariable=tv, values=COURSE_TYPES, font=("Segoe UI",10), state="readonly")
        cb.grid(row=row,column=1,sticky="ew",pady=5,padx=5)
        if "type" in data: tv.set(data["type"])
        else: tv.set(COURSE_TYPES[0])
        entries["type"] = tv; row += 1
        self.label(fmain, S("course_duration")+" *", bg=self.THEME["bg"]).grid(row=row,column=0,sticky="w",pady=5)
        dv = tk.StringVar()
        dcb = ttk.Combobox(fmain, textvariable=dv, values=[str(d) for d in DURATION_OPTIONS], font=("Segoe UI",10), state="readonly")
        dcb.grid(row=row,column=1,sticky="ew",pady=5,padx=5)
        if "duration_days" in data: dv.set(str(data["duration_days"]))
        else: dv.set("30")
        entries["duration_days"] = dv; row += 1
        self.label(fmain, S("course_fee")+" *", bg=self.THEME["bg"]).grid(row=row,column=0,sticky="w",pady=5)
        e = self.entry(fmain); e.grid(row=row,column=1,sticky="ew",pady=5,padx=5)
        if "fee" in data: e.insert(0, str(data["fee"]))
        entries["fee"] = e; row += 1
        self.label(fmain, S("description"), bg=self.THEME["bg"]).grid(row=row,column=0,sticky="nw",pady=5)
        te = self.text_area(fmain, height=4)
        te.grid(row=row,column=1,sticky="ew",pady=5,padx=5)
        if "description" in data: te.insert("1.0", data["description"] or "")
        entries["description"] = te; row += 1
        fmain.grid_columnconfigure(1, weight=1)
        def save():
            name = entries["name"].get().strip()
            if not name:
                messagebox.showwarning(S("warning"), S("course_name_required"), parent=win); return
            try:
                typ = entries["type"].get()
                dur = int(entries["duration_days"].get())
                fee = D(entries["fee"].get() or 0)
                desc = entries["description"].get("1.0","end").strip()
            except Exception:
                messagebox.showwarning(S("warning"), "Duration and fee must be valid numbers.", parent=win)
                return
            try:
                conn = get_db(); c = conn.cursor()
                if course_id:
                    c.execute("UPDATE courses SET name=?,type=?,duration_days=?,fee=?,description=? WHERE id=?",
                              (name, typ, dur, float(fee), desc, course_id))
                else:
                    c.execute("INSERT INTO courses(name,type,duration_days,fee,description) VALUES(?,?,?,?,?)",
                              (name, typ, dur, float(fee), desc))
                conn.commit(); conn.close()
                self.audit(f"{'Updated' if course_id else 'Created'} course", name)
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
        S = self.tr
        win = tk.Toplevel(self.root); win.title(S("new_registration")); win.geometry("500x650"); win.configure(bg=self.THEME["bg"])
        fmain = tk.Frame(win, bg=self.THEME["bg"]); fmain.pack(fill="both",expand=True,padx=20,pady=10)
        fields = [
            ("admission_no", S("admission_no"), True),("name", S("name"), True),
            ("father_name", S("father_name"), False),("phone", S("phone"), True),
            ("address", S("address"), False),("temporary_address", S("temporary_address"), False),
            ("license_category", S("license_category"), False),
            ("admission_date", S("admission_date"), False),
        ]
        entries = {}
        for key, lbl, req in fields:
            self.label(fmain, lbl+(" *" if req else ""), bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
            if key == "license_category":
                v = tk.StringVar(); cb = ttk.Combobox(fmain, textvariable=v, values=LICENSE_CATEGORIES, font=("Segoe UI",10), state="readonly"); cb.pack(fill="x", pady=3)
                entries[key] = v
            elif key == "admission_date":
                e = self.entry(fmain); e.insert(0, datetime.date.today().isoformat()); e.pack(fill="x", pady=3)
                entries[key] = e
            else:
                e = self.entry(fmain); e.pack(fill="x", pady=3)
                entries[key] = e
        def save():
            try:
                vals = {}
                for key, lbl, req in fields:
                    v = entries[key].get().strip()
                    if req and not v: messagebox.showwarning(S("warning"), f"{lbl} {S('is_required')}", parent=win); return
                    vals[key] = v
                conn = get_db(); c = conn.cursor()
                c.execute("INSERT INTO students(admission_no,name,father_name,phone,address,temporary_address,license_category,admission_date) VALUES(?,?,?,?,?,?,?,?)",
                    (vals["admission_no"],vals["name"],vals["father_name"],vals["phone"],
                     vals["address"],vals["temporary_address"],vals["license_category"],vals["admission_date"]))
                conn.commit(); conn.close()
                self.audit("Admitted student", vals["name"])
                messagebox.showinfo(S("success"), f"{S('student')} {vals['name']} {S('admitted_successfully')}", parent=win)
                win.destroy(); self.show_admission()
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
        h = self.header(m, S("students"))
        self.button(h, "+ "+S("new_registration"), self._student_form,
                    bg="#27ae60", font=("Segoe UI",10,"bold")).pack(side="right",padx=10,pady=8,ipadx=10)
        sf = tk.Frame(m, bg=self.THEME["bg"]); sf.pack(fill="x",padx=20,pady=5)
        self.label(sf, S("search")+":", bg=self.THEME["bg"]).pack(side="left")
        sv = tk.StringVar()
        se = self.entry(sf, textvariable=sv); se.pack(side="left", fill="x", expand=True, padx=5); se.focus()
        conn = get_db(); c = conn.cursor()
        c.execute("SELECT s.id,s.admission_no,s.name,s.father_name,s.phone,s.license_category,s.status,s.admission_date,COALESCE(s.photo_path,'') FROM students s ORDER BY s.id DESC")
        all_students = c.fetchall(); conn.close()
        ef = tk.Frame(m, bg=self.THEME["bg"]); ef.pack(fill="both",expand=True,padx=20,pady=10)
        tree, vsb, hsb = self.tree(ef, ("ID",S("admission_no"),S("name"),S("guardian"),S("phone"),S("license_category"),S("status"),S("admission_date")),
                                    [(r[0],r[1],r[2],r[3] or "",r[4] or "",r[5] or "",r[6],r[7] or "") for r in all_students])
        tree.pack(side="left",fill="both",expand=True); vsb.pack(side="right",fill="y"); hsb.pack(side="bottom",fill="x")
        def filter_list(*args):
            q = sv.get().strip().lower()
            for item in tree.get_children(): tree.delete(item)
            for r in all_students:
                if not q or q in (r[1]+r[2]+r[4]).lower():
                    tree.insert("","end",values=(r[0],r[1],r[2],r[3] or "",r[4] or "",r[5] or "",r[6],r[7] or ""))
        sv.trace("w", filter_list)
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
                    conn = get_db(); c = conn.cursor()
                    c.execute("DELETE FROM students WHERE id=?", (int(vals[0]),))
                    conn.commit(); conn.close()
                    self.audit("Deleted student", vals[2])
                    self.show_students()
                except sqlite3.IntegrityError:
                    messagebox.showerror(S("error"), "Cannot delete a student with payments, attendance or enrollment history. Archive the student instead.", parent=self.root)
                except Exception as ex: messagebox.showerror(S("error"), str(ex))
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
        fields_data = [
            ("admission_no", S("admission_no"), True),("name", S("name"), True),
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
                v = tk.StringVar(); cb = ttk.Combobox(sf, textvariable=v, values=BLOOD_GROUPS, font=("Segoe UI",10), state="readonly")
                cb.grid(row=i,column=1,sticky="ew",pady=3,padx=5)
                if key in data: v.set(data[key])
                entries[key] = v
            elif key == "license_category":
                v = tk.StringVar(); cb = ttk.Combobox(sf, textvariable=v, values=LICENSE_CATEGORIES, font=("Segoe UI",10), state="readonly")
                cb.grid(row=i,column=1,sticky="ew",pady=3,padx=5)
                if key in data: v.set(data[key])
                entries[key] = v
            elif key == "admission_date":
                e = self.entry(sf); e.grid(row=i,column=1,sticky="ew",pady=3,padx=5)
                if key in data: e.insert(0, data[key])
                else: e.insert(0, datetime.date.today().isoformat())
                entries[key] = e
            else:
                e = self.entry(sf); e.grid(row=i,column=1,sticky="ew",pady=3,padx=5)
                if key in data: e.insert(0, str(data[key] or ""))
                entries[key] = e
        row_off = len(fields_data)
        self.label(sf, S("instructor"), bg=self.THEME["bg"]).grid(row=row_off,column=0,sticky="w",pady=3)
        iv = tk.StringVar(); icb = ttk.Combobox(sf, textvariable=iv, font=("Segoe UI",10), state="readonly")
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
                    vals[key] = v
                instr_val = entries["instructor"].get()
                instructor_id = int(instr_val.split(":")[0]) if instr_val and ":" in instr_val else None
                notes = entries["notes"].get("1.0","end").strip()
                medical = entries["medical_notes"].get("1.0","end").strip()
                photo = entries["photo_path"].get().strip()
                now = datetime.datetime.now().isoformat(timespec="seconds")
                if student_id:
                    c.execute("""UPDATE students SET admission_no=?,name=?,father_name=?,mother_name=?,
                        address=?,temporary_address=?,phone=?,email=?,citizenship=?,dob=?,blood_group=?,
                        license_category=?,package_name=?,admission_date=?,guardian=?,
                        emergency_contact=?,instructor_id=?,notes=?,medical_notes=?,photo_path=?,
                        updated_at=?,version=COALESCE(version,1)+1
                        WHERE id=?""",
                        (vals["admission_no"],vals["name"],vals["father_name"],vals["mother_name"],
                         vals["address"],vals["temporary_address"],vals["phone"],vals["email"],vals["citizenship"],vals["dob"],
                         vals["blood_group"],vals["license_category"],vals["package_name"],
                         vals["admission_date"],vals["guardian"],vals["emergency_contact"],
                         instructor_id,notes,medical,photo,now,student_id))
                else:
                    c.execute("""INSERT INTO students(admission_no,name,father_name,mother_name,
                        address,temporary_address,phone,email,citizenship,dob,blood_group,
                        license_category,package_name,admission_date,guardian,
                        emergency_contact,instructor_id,notes,medical_notes,photo_path,created_at,updated_at)
                        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (vals["admission_no"],vals["name"],vals["father_name"],vals["mother_name"],
                         vals["address"],vals["temporary_address"],vals["phone"],vals["email"],vals["citizenship"],vals["dob"],
                         vals["blood_group"],vals["license_category"],vals["package_name"],
                         vals["admission_date"],vals["guardian"],vals["emergency_contact"],
                         instructor_id,notes,medical,photo,now,now))
                conn.commit(); conn.close()
                self.audit(f"{'Updated' if student_id else 'Registered'} student", vals["name"])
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
            (S("admission_no"), student.get("admission_no","")),(S("name"), student.get("name","")),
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
        c.execute("""SELECT p.id, p.date, c.name, p.amount, p.method, p.balance_before, p.balance_after, p.invoice_no, COALESCE(p.receipt_no,'')
            FROM payments p LEFT JOIN courses c ON p.course_id=c.id WHERE p.student_id=? ORDER BY p.date DESC""", (student_id,))
        pay_rows = c.fetchall(); conn.close()
        if pay_rows:
            pay_tree, vsb, hsb = self.tree(pt, ("ID",S("date"),S("course_name"),S("amount"),S("method"),S("balance_before"),S("balance_after"),S("invoice_no"),"Receipt"), pay_rows)
            pay_tree.pack(side="left",fill="both",expand=True); vsb.pack(side="right",fill="y"); hsb.pack(side="bottom",fill="x")
        else: self._empty_state(pt, S("no_payments_recorded"))
        # Billing tab
        bt = tk.Frame(nb, bg=self.THEME["bg"]); nb.add(bt, text=S("billing"))
        conn = get_db(); c = conn.cursor()
        c.execute("""SELECT b.id, b.invoice_no, b.date, b.total, b.paid, b.due, b.method
            FROM billing b WHERE b.student_id=? ORDER BY b.date DESC""", (student_id,))
        bill_rows = c.fetchall(); conn.close()
        if bill_rows:
            tree, vsb, hsb = self.tree(bt, ("ID",S("invoice_no"),S("date"),S("total"),S("paid"),S("due"),S("method")), bill_rows)
            tree.pack(side="left",fill="both",expand=True); vsb.pack(side="right",fill="y"); hsb.pack(side="bottom",fill="x")
        else: self._empty_state(bt, S("no_billing_records"))
        footer = tk.Frame(win, bg=self.THEME["bg"]); footer.pack(fill="x", padx=20, pady=8)
        self.button(footer, S("edit_record", item=S("student")),
                    lambda: self._student_form(student_id)).pack(side="left", padx=4, ipadx=10)
        self.button(footer, "Enroll in Course", lambda: self._enroll_form(None, student_id),
                    bg="#27ae60").pack(side="left", padx=4, ipadx=10)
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
            courses = conn.execute("SELECT id,name,duration_days,fee FROM courses WHERE active=1 ORDER BY name").fetchall()
        finally:
            conn.close()
        frm = tk.Frame(win, bg=self.THEME["bg"]); frm.pack(fill="both", expand=True, padx=20, pady=10)
        self.label(frm, S("student_name") + " *", bg=self.THEME["bg"]).pack(anchor="w", pady=(6, 0))
        sv = tk.StringVar()
        scb = ttk.Combobox(frm, textvariable=sv, state="readonly",
                           values=[f"{r[0]}:{r[1]} ({r[2]})" for r in students])
        scb.pack(fill="x", pady=3)
        selected_student = data.get("student_id") or preselect_student
        if selected_student:
            for r in students:
                if r[0] == selected_student:
                    sv.set(f"{r[0]}:{r[1]} ({r[2]})")
                    break
        self.label(frm, S("course_name") + " *", bg=self.THEME["bg"]).pack(anchor="w", pady=(6, 0))
        cv = tk.StringVar()
        ccb = ttk.Combobox(frm, textvariable=cv, state="readonly",
                           values=[f"{r[0]}:{r[1]} ({r[2]}d, Rs.{r[3]:,.2f})" for r in courses])
        ccb.pack(fill="x", pady=3)
        if data.get("course_id"):
            for r in courses:
                if r[0] == data["course_id"]:
                    cv.set(f"{r[0]}:{r[1]} ({r[2]}d, Rs.{r[3]:,.2f})")
        self.label(frm, S("start_date"), bg=self.THEME["bg"]).pack(anchor="w", pady=(6, 0))
        dv = tk.StringVar(value=data.get("start_date") or datetime.date.today().isoformat())
        self.entry(frm, textvariable=dv).pack(fill="x", pady=3)
        self.label(frm, S("end_date"), bg=self.THEME["bg"]).pack(anchor="w", pady=(6, 0))
        ev = tk.StringVar(value=data.get("end_date") or "")
        self.entry(frm, textvariable=ev).pack(fill="x", pady=3)
        self.label(frm, "Course fee (Rs.)", bg=self.THEME["bg"]).pack(anchor="w", pady=(6, 0))
        fv = tk.StringVar(value=str(data.get("fee") or ""))
        self.entry(frm, textvariable=fv).pack(fill="x", pady=3)
        self.label(frm, S("discount") + " (Rs.)", bg=self.THEME["bg"]).pack(anchor="w", pady=(6, 0))
        div = tk.StringVar(value=str(data.get("discount") or "0"))
        self.entry(frm, textvariable=div).pack(fill="x", pady=3)
        self.label(frm, S("deposit") + " (Rs.)", bg=self.THEME["bg"]).pack(anchor="w", pady=(6, 0))
        dpv = tk.StringVar(value=str(data.get("deposit") or "0"))
        self.entry(frm, textvariable=dpv).pack(fill="x", pady=3)
        self.label(frm, S("status"), bg=self.THEME["bg"]).pack(anchor="w", pady=(6, 0))
        stv = tk.StringVar(value=data.get("status") or "Active")
        ttk.Combobox(frm, textvariable=stv, values=["Active", "Completed", "Cancelled", "On Hold"],
                     state="readonly").pack(fill="x", pady=3)
        total_lbl = self.label(frm, "", font=("Segoe UI", 9), fg=self.THEME["accent"], bg=self.THEME["bg"])
        total_lbl.pack(anchor="w", pady=4)

        def course_fee():
            value = cv.get()
            if ":" in value:
                cid = int(value.split(":")[0])
                for r in courses:
                    if r[0] == cid:
                        return D(r[3])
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
            if not fv.get().strip():
                fv.set(f"{course_fee():.2f}")
            value = cv.get()
            if ":" in value and not ev.get().strip():
                cid = int(value.split(":")[0])
                for r in courses:
                    if r[0] == cid:
                        try:
                            start = datetime.date.fromisoformat(dv.get())
                            ev.set((start + datetime.timedelta(days=int(r[2] or 0))).isoformat())
                        except Exception:
                            pass
            calc()
        for var in (fv, div, dpv, dv):
            var.trace_add("write", calc)
        cv.trace_add("write", on_course)
        calc()

        def save():
            s_val, c_val = sv.get(), cv.get()
            if not s_val or not c_val:
                messagebox.showwarning(S("warning"), S("select_student_course"), parent=win); return
            try:
                sid = int(s_val.split(":")[0]); cid = int(c_val.split(":")[0])
                fee = D(fv.get() or course_fee())
                discount = D(div.get() or 0)
                deposit = D(dpv.get() or 0)
                total = compute_total(fee, 0, discount)
                balance = compute_due(total, deposit)
                conn = get_db()
                try:
                    if enrollment_id:
                        conn.execute("""UPDATE student_courses SET student_id=?,course_id=?,start_date=?,end_date=?,
                                        status=?,fee=?,discount=?,total_fee=?,deposit=?,balance=? WHERE id=?""",
                                     (sid, cid, dv.get().strip(), ev.get().strip(), stv.get(),
                                      float(fee), float(discount), float(total), float(deposit), float(balance),
                                      enrollment_id))
                    else:
                        conn.execute("""INSERT INTO student_courses(student_id,course_id,start_date,end_date,status,
                                        fee,discount,total_fee,deposit,balance) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                                     (sid, cid, dv.get().strip(), ev.get().strip(), stv.get(),
                                      float(fee), float(discount), float(total), float(deposit), float(balance)))
                    conn.commit()
                finally:
                    conn.close()
            except Exception as ex:
                messagebox.showerror(S("error"), str(ex), parent=win); return
            self.audit(f"{'Updated' if enrollment_id else 'Created'} enrollment", f"Student {sid}, Course {cid}")
            win.destroy(); self.show_student_courses()
        bf = tk.Frame(win, bg=self.THEME["bg"]); bf.pack(fill="x", padx=20, pady=10)
        self.button(bf, S("save"), save, font=("Segoe UI", 11, "bold"), bg="#27ae60").pack(side="right", padx=5, ipadx=20, ipady=5)
        self.button(bf, S("cancel"), win.destroy, bg="#e74c3c").pack(side="right", padx=5, ipadx=20, ipady=5)

    # --- ATTENDANCE ---
    def show_attendance(self):
        self.clear(); self.root.configure(bg=self.THEME["bg"]); self.sidebar("attendance"); m = self.main_area()
        S = self.tr
        h = self.header(m, S("attendance"))
        self.button(h, "+ "+S("mark_attendance"), self._attendance_form, bg="#27ae60", font=("Segoe UI",10,"bold")).pack(side="right",padx=10,pady=8,ipadx=10)
        today = datetime.date.today()
        cal_f = tk.Frame(m, bg=self.THEME["bg"]); cal_f.pack(fill="x", padx=20, pady=5)
        self.label(cal_f, today.strftime('%B %Y'), font=("Segoe UI",12,"bold"), fg=self.THEME["highlight"], bg=self.THEME["bg"]).pack()
        cal_grid = tk.Frame(m, bg=self.THEME["card"], bd=1, relief=tk.RAISED); cal_grid.pack(fill="x", padx=20, pady=5)
        days_of_week = [S("sun"),S("mon"),S("tue"),S("wed"),S("thu"),S("fri"),S("sat")]
        for i, d in enumerate(days_of_week):
            tk.Label(cal_grid, text=d, font=("Segoe UI",9,"bold"), width=14, bg=self.THEME["accent"], fg="white").grid(row=0, column=i, sticky="nsew", padx=1, pady=1)
        import calendar
        cal = calendar.monthcalendar(today.year, today.month)
        conn = get_db(); c = conn.cursor()
        for wi, week in enumerate(cal):
            for di, day in enumerate(week):
                if day == 0:
                    tk.Label(cal_grid, text="", width=14, bg=self.THEME["card"]).grid(row=wi+1, column=di, sticky="nsew", padx=1, pady=1)
                else:
                    ds = datetime.date(today.year, today.month, day).isoformat()
                    c.execute("SELECT COUNT(*), SUM(CASE WHEN status='Present' THEN 1 ELSE 0 END) FROM daily_attendance WHERE date=?", (ds,))
                    total_a, present_a = c.fetchone()
                    bg_c = self.THEME["success"] if total_a and total_a > 0 and total_a == present_a else (self.THEME["warning"] if total_a and total_a > 0 else self.THEME["card"])
                    df = tk.Frame(cal_grid, bg=bg_c, bd=1, relief=tk.RAISED if (total_a and total_a > 0) else tk.FLAT)
                    df.grid(row=wi+1, column=di, sticky="nsew", padx=1, pady=1)
                    tk.Label(df, text=str(day), font=("Segoe UI",9,"bold"), fg="white" if (total_a and total_a > 0) else self.THEME["fg"], bg=bg_c).pack()
                    if total_a and total_a > 0:
                        tk.Label(df, text=f"{S('present')}: {present_a}/{total_a}", font=("Segoe UI",7), fg="white", bg=bg_c).pack()
                        df.bind("<Button-1>", lambda e, ds=ds: self._attendance_day_view(ds))
        conn.close()
        conn = get_db(); c = conn.cursor()
        c.execute("""SELECT a.id, s.name, a.date, a.status, a.check_in, a.check_out
            FROM daily_attendance a LEFT JOIN students s ON a.student_id=s.id ORDER BY a.date DESC LIMIT 50""")
        rows = c.fetchall(); conn.close()
        ef = tk.Frame(m, bg=self.THEME["bg"]); ef.pack(fill="both",expand=True,padx=20,pady=10)
        if rows:
            tree, vsb, hsb = self.tree(ef, ("ID",S("student_name"),S("date"),S("status"),S("check_in"),S("check_out")), rows)
            tree.pack(side="left",fill="both",expand=True); vsb.pack(side="right",fill="y"); hsb.pack(side="bottom",fill="x")
        else: self._empty_state(ef, S("no_attendance_recorded"))

    def _attendance_day_view(self, date_str):
        S = self.tr
        win = tk.Toplevel(self.root); win.title(f"{S('attendance')} - {date_str}"); win.geometry("600x500"); win.configure(bg=self.THEME["bg"])
        self.label(win, f"{S('date')}: {date_str}", font=("Segoe UI",12,"bold"), fg=self.THEME["highlight"], bg=self.THEME["bg"]).pack(pady=10)
        conn = get_db(); c = conn.cursor()
        c.execute("""SELECT s.id, s.name, a.status, a.check_in, a.check_out
            FROM daily_attendance a JOIN students s ON a.student_id=s.id WHERE a.date=? ORDER BY s.name""", (date_str,))
        rows = c.fetchall(); conn.close()
        if rows:
            ef = tk.Frame(win, bg=self.THEME["bg"]); ef.pack(fill="both",expand=True,padx=20,pady=5)
            tree, vsb, hsb = self.tree(ef, (S("name"),S("status"),S("check_in"),S("check_out")), [(r[1],r[2],r[3] or "",r[4] or "") for r in rows])
            tree.pack(side="left",fill="both",expand=True); vsb.pack(side="right",fill="y"); hsb.pack(side="bottom",fill="x")
        else: self._empty_state(win, S("no_attendance_recorded"))
        self.button(win, S("close"), win.destroy, bg="#e74c3c").pack(pady=10)

    def _attendance_form(self, date_str=None):
        S = self.tr
        if not date_str: date_str = datetime.date.today().isoformat()
        win = tk.Toplevel(self.root); win.title(S("mark_attendance")); win.geometry("500x450"); win.configure(bg=self.THEME["bg"])
        fmain = tk.Frame(win, bg=self.THEME["bg"]); fmain.pack(fill="both",expand=True,padx=20,pady=10)
        self.label(fmain, f"{S('date')}: {date_str}", font=("Segoe UI",11,"bold"), fg=self.THEME["highlight"], bg=self.THEME["bg"]).pack(anchor="w")
        self.label(fmain, S("student_name")+" *", bg=self.THEME["bg"]).pack(anchor="w",pady=(10,0))
        sv = tk.StringVar(); scb = ttk.Combobox(fmain, textvariable=sv, font=("Segoe UI",10), state="readonly"); scb.pack(fill="x", pady=3)
        conn = get_db(); c = conn.cursor()
        c.execute("SELECT id, name FROM students WHERE status='Active'")
        students = c.fetchall(); conn.close()
        scb["values"] = [f"{r[0]}:{r[1]}" for r in students]
        self.label(fmain, S("course"), bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        cv = tk.StringVar(); ccb = ttk.Combobox(fmain, textvariable=cv, font=("Segoe UI",10), state="readonly"); ccb.pack(fill="x", pady=3)
        conn = get_db(); c = conn.cursor()
        c.execute("SELECT id, name FROM courses WHERE active=1")
        courses = c.fetchall(); conn.close()
        ccb["values"] = [f"{r[0]}:{r[1]}" for r in courses]
        self.label(fmain, S("status"), bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        stv = tk.StringVar(value="Present")
        stcb = ttk.Combobox(fmain, textvariable=stv, values=ATTENDANCE_STATUS, font=("Segoe UI",10), state="readonly"); stcb.pack(fill="x", pady=3)
        self.label(fmain, S("check_in")+" (HH:MM)", bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        civ = tk.StringVar(value=datetime.datetime.now().strftime("%H:%M")); cie = self.entry(fmain, textvariable=civ); cie.pack(fill="x", pady=3)
        self.label(fmain, S("check_out")+" (HH:MM)", bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        cov = tk.StringVar(); coe = self.entry(fmain, textvariable=cov); coe.pack(fill="x", pady=3)
        def save():
            try:
                s_val = sv.get()
                if not s_val: messagebox.showwarning(S("warning"), S("select_student"), parent=win); return
                sid = int(s_val.split(":")[0])
                c_val = cv.get(); cid = int(c_val.split(":")[0]) if c_val else None
                status = stv.get(); ci = civ.get().strip() or None; co = cov.get().strip() or None
                conn = get_db(); c = conn.cursor()
                c.execute("SELECT id FROM daily_attendance WHERE student_id=? AND date=?", (sid, date_str))
                existing = c.fetchone()
                if existing:
                    c.execute("UPDATE daily_attendance SET course_id=?,status=?,check_in=?,check_out=? WHERE id=?",(cid, status, ci, co, existing[0]))
                else:
                    c.execute("INSERT INTO daily_attendance(student_id,course_id,date,status,check_in,check_out) VALUES(?,?,?,?,?,?)",(sid, cid, date_str, status, ci, co))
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
        h = self.header(m, S("payments"))
        self.button(h, "+ "+S("add_payment"), self._payment_form, bg="#27ae60", font=("Segoe UI",10,"bold")).pack(side="right",padx=10,pady=8,ipadx=10)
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
        c.execute("""SELECT p.id, p.date, s.name, c.name, p.amount, p.method, COALESCE(p.receipt_no,'')
            FROM payments p LEFT JOIN students s ON p.student_id=s.id
            LEFT JOIN courses c ON p.course_id=c.id
            ORDER BY p.date DESC, p.id DESC LIMIT 500""")
        rows = c.fetchall(); conn.close()
        ef = tk.Frame(m, bg=self.THEME["bg"]); ef.pack(fill="both",expand=True,padx=20,pady=10)
        tree = None
        if rows:
            tree, vsb, hsb = self.tree(ef, ("ID",S("date"),S("student_name"),S("course_name"),S("amount"),S("method"),"Receipt No."), rows)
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
                self._show_receipt(receipt)
            except Exception as ex:
                messagebox.showerror(S("error"), str(ex))
        self.button(bf, "View Receipt", view_receipt, bg="#2980b9").pack(side="left",padx=5,ipadx=10)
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

    def _payment_form(self):
        S = self.tr
        win = tk.Toplevel(self.root); win.title(S("add_payment")); win.geometry("520x540"); win.configure(bg=self.THEME["bg"])
        fmain = tk.Frame(win, bg=self.THEME["bg"]); fmain.pack(fill="both",expand=True,padx=20,pady=10)
        self.label(fmain, S("student_name")+" *", bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        sv = tk.StringVar(); scb = ttk.Combobox(fmain, textvariable=sv, font=("Segoe UI",10), state="readonly"); scb.pack(fill="x", pady=3)
        self.button(fmain, "Search student", lambda: self._student_search_dialog(win, lambda r: sv.set(f"{r[0]}:{r[2]} ({r[1]}) — {r[3]}")), bg="#2980b9").pack(anchor="e", pady=2)
        conn = get_db(); c = conn.cursor()
        c.execute("SELECT id, name, admission_no, phone FROM students WHERE status='Active' ORDER BY name, admission_no"); students = c.fetchall(); conn.close()
        scb["values"] = [f"{r[0]}:{r[1]} ({r[2]}) — {r[3]}" for r in students]
        self.label(fmain, S("course")+" / enrollment", bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        cv = tk.StringVar(); ccb = ttk.Combobox(fmain, textvariable=cv, font=("Segoe UI",10), state="readonly"); ccb.pack(fill="x", pady=3)
        self.label(fmain, S("amount")+" * (Rs.)", bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        av = tk.StringVar(); ae = self.entry(fmain, textvariable=av); ae.pack(fill="x", pady=3)
        self.label(fmain, S("method"), bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        mv = tk.StringVar(value="Cash"); mcb = ttk.Combobox(fmain, textvariable=mv, values=PAYMENT_METHODS, font=("Segoe UI",10), state="readonly"); mcb.pack(fill="x", pady=3)
        self.label(fmain, S("notes"), bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        nv = tk.StringVar(); ne = self.entry(fmain, textvariable=nv); ne.pack(fill="x", pady=3)
        balance_lbl = self.label(fmain, "", font=("Segoe UI",9), fg=self.THEME["accent"], bg=self.THEME["bg"])
        balance_lbl.pack(anchor="w", pady=5)
        idempotency_key = make_id("IDEM")
        def update_courses(*args):
            s_val = sv.get()
            if s_val and ":" in s_val:
                sid = int(s_val.split(":")[0])
                conn = get_db(); c = conn.cursor()
                c.execute("""SELECT sc.id, c.name, sc.total_fee, sc.deposit, sc.balance
                             FROM student_courses sc JOIN courses c ON sc.course_id=c.id
                             WHERE sc.student_id=? AND sc.status='Active' ORDER BY sc.id""", (sid,))
                scs = c.fetchall(); conn.close()
                ccb["values"] = [f"{r[0]}:{r[1]} (due Rs. {r[4]:,.2f})" for r in scs]
                if scs:
                    ccb.current(0)
                    balance_lbl.configure(text=f"Total fee Rs. {sum(r[2] for r in scs):,.2f} | Paid Rs. {sum(r[3] for r in scs):,.2f} | Due Rs. {sum(r[4] for r in scs):,.2f}")
                else:
                    balance_lbl.configure(text="No active enrollment. Payment will be posted as credit.")
            else:
                ccb["values"] = []
        sv.trace("w", update_courses)
        def save():
            try:
                s_val = sv.get()
                if not s_val: messagebox.showwarning(S("warning"), S("select_student"), parent=win); return
                sid = int(s_val.split(":")[0])
                c_val = cv.get(); enrollment_id = int(c_val.split(":")[0]) if c_val else None
                amt = D(av.get() or 0)
                if amt <= 0: messagebox.showwarning(S("warning"), S("enter_valid_amount"), parent=win); return
                result = record_payment(
                    sid, amt, method=mv.get(), notes=nv.get().strip(),
                    enrollment_id=enrollment_id, idempotency_key=idempotency_key,
                    user=self.user["username"] if self.user else "system",
                )
                self.audit("Recorded payment", f"Student {sid}, Amount {amt}, Receipt {result.get('receipt_no')}")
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

    def _show_receipt(self, receipt):
        win = tk.Toplevel(self.root)
        win.title(f"Receipt {receipt['receipt_no']}")
        win.geometry("700x900"); win.configure(bg=self.THEME["bg"])
        try:
            img = Image.open(receipt["png"]).convert("RGB")
            img.thumbnail((650, 760))
            photo = ImageTk.PhotoImage(img)
            lbl = tk.Label(win, image=photo, bg=self.THEME["bg"])
            lbl.image = photo
            lbl.pack(pady=10)
        except Exception as exc:
            self.label(win, f"Receipt image unavailable: {exc}", bg=self.THEME["bg"]).pack(pady=20)
        bf = tk.Frame(win, bg=self.THEME["bg"]); bf.pack(fill="x", padx=20, pady=10)
        def open_png():
            try: os.startfile(receipt["png"])
            except Exception as ex: messagebox.showerror("Receipt", str(ex), parent=win)
        def print_png():
            try: os.startfile(receipt["png"], "print")
            except Exception as ex: messagebox.showerror("Print", str(ex), parent=win)
        self.button(bf, "Open Image", open_png, bg="#2980b9").pack(side="left", padx=5, ipadx=10)
        self.button(bf, "Print", print_png, bg="#e67e22").pack(side="left", padx=5, ipadx=10)
        self.button(bf, "Close", win.destroy).pack(side="right", padx=5, ipadx=10)

    # --- BILLING ---
    def show_billing(self):
        self.clear(); self.root.configure(bg=self.THEME["bg"]); self.sidebar("billing"); m = self.main_area()
        S = self.tr
        h = self.header(m, S("billing"))
        self.button(h, "+ "+S("generate_invoice"), self._billing_form, bg="#27ae60", font=("Segoe UI",10,"bold")).pack(side="right",padx=10,pady=8,ipadx=10)
        conn = get_db(); c = conn.cursor()
        c.execute("""SELECT b.id, b.invoice_no, s.name, b.date, b.total, b.paid, b.due, b.method, COALESCE(b.status,'Issued')
            FROM billing b LEFT JOIN students s ON b.student_id=s.id ORDER BY b.date DESC LIMIT 200""")
        rows = c.fetchall(); conn.close()
        ef = tk.Frame(m, bg=self.THEME["bg"]); ef.pack(fill="both",expand=True,padx=20,pady=10)
        tree = None
        if rows:
            tree, vsb, hsb = self.tree(ef, ("ID",S("invoice_no"),S("student_name"),S("date"),S("total"),S("paid"),S("due"),S("method"),S("status")), rows)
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
        self.button(bf, S("print"), print_inv).pack(side="left",padx=5,ipadx=10)
        self.button(bf, "Record Payment", record_invoice_payment, bg="#27ae60").pack(side="left",padx=5,ipadx=10)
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
                    self._show_receipt(receipt)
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
        win = tk.Toplevel(self.root); win.title(f"Payment for {bill['invoice_no']}"); win.geometry("440x320")
        win.configure(bg=self.THEME["bg"])
        frm = tk.Frame(win, bg=self.THEME["bg"]); frm.pack(fill="both", expand=True, padx=20, pady=10)
        self.label(frm, f"Invoice {bill['invoice_no']} | Total Rs. {bill['total']:,.2f} | Due Rs. {bill['due']:,.2f}",
                   bg=self.THEME["bg"]).pack(anchor="w", pady=5)
        self.label(frm, "Amount (Rs.)", bg=self.THEME["bg"]).pack(anchor="w", pady=(10,0))
        av = tk.StringVar(value=f"{bill['due']:.2f}")
        self.entry(frm, textvariable=av).pack(fill="x", pady=3)
        self.label(frm, S("method"), bg=self.THEME["bg"]).pack(anchor="w", pady=(10,0))
        mv = tk.StringVar(value=bill["method"] or "Cash")
        ttk.Combobox(frm, textvariable=mv, values=PAYMENT_METHODS, state="readonly").pack(fill="x", pady=3)
        idem = make_id("IDEM")
        def save():
            try:
                amount = D(av.get() or 0)
                if amount <= 0:
                    messagebox.showwarning(S("warning"), S("enter_valid_amount"), parent=win); return
                result = record_payment(
                    bill["student_id"], amount, method=mv.get(),
                    notes=f"Payment for {bill['invoice_no']}", invoice_no=bill["invoice_no"],
                    idempotency_key=idem, user=self.user["username"] if self.user else "system",
                )
                receipt = None
                try:
                    receipt = render_receipt(result["id"])
                except Exception as ex:
                    messagebox.showwarning("Receipt", str(ex), parent=win)
                self.audit("Invoice payment", f"{bill['invoice_no']} Rs.{amount}")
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
        win = tk.Toplevel(self.root); win.title(S("generate_invoice")); win.geometry("550x560"); win.configure(bg=self.THEME["bg"])
        logo_lbl = _try_load_logo(win, 48, self.THEME["bg"])
        if logo_lbl: logo_lbl.pack(pady=(10,0))
        fmain = tk.Frame(win, bg=self.THEME["bg"]); fmain.pack(fill="both",expand=True,padx=20,pady=10)
        self.label(fmain, S("student_name")+" *", bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        sv = tk.StringVar(); scb = ttk.Combobox(fmain, textvariable=sv, font=("Segoe UI",10), state="readonly"); scb.pack(fill="x", pady=3)
        self.button(fmain, "Search student", lambda: self._student_search_dialog(win, lambda r: sv.set(f"{r[0]}:{r[2]} ({r[1]}) — {r[3]}")), bg="#2980b9").pack(anchor="e", pady=2)
        conn = get_db(); c = conn.cursor()
        c.execute("SELECT id, name, admission_no, phone FROM students WHERE status='Active' ORDER BY name, admission_no"); students = c.fetchall(); conn.close()
        scb["values"] = [f"{r[0]}:{r[1]} ({r[2]}) — {r[3]}" for r in students]
        self.label(fmain, S("amount")+" / course fee * (Rs.)", bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        av = tk.StringVar(); ae = self.entry(fmain, textvariable=av); ae.pack(fill="x", pady=3)
        self.label(fmain, "Additional charges / tax (Rs.)", bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        tv = tk.StringVar(value="0"); te = self.entry(fmain, textvariable=tv); te.pack(fill="x", pady=3)
        self.label(fmain, S("discount")+" (Rs.)", bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        div = tk.StringVar(value="0"); die = self.entry(fmain, textvariable=div); die.pack(fill="x", pady=3)
        self.label(fmain, S("paid")+" now (Rs.)", bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        pv = tk.StringVar(value="0"); pe = self.entry(fmain, textvariable=pv); pe.pack(fill="x", pady=3)
        total_lbl = self.label(fmain, "", font=("Segoe UI",9), fg=self.THEME["accent"], bg=self.THEME["bg"])
        total_lbl.pack(anchor="w", pady=4)
        self.label(fmain, S("method"), bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        mv = tk.StringVar(value="Cash"); mcb = ttk.Combobox(fmain, textvariable=mv, values=PAYMENT_METHODS, font=("Segoe UI",10), state="readonly"); mcb.pack(fill="x", pady=3)
        self.label(fmain, S("notes"), bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        nv = tk.StringVar(); ne = self.entry(fmain, textvariable=nv); ne.pack(fill="x", pady=3)
        def recalc(*args):
            try:
                total = D(av.get() or 0) + D(tv.get() or 0) - D(div.get() or 0)
                due = compute_due(total, D(pv.get() or 0))
                total_lbl.configure(text=f"Total payable Rs. {max(D(0), total):,.2f} | Due Rs. {due:,.2f}")
            except Exception:
                pass
        for var in (av, tv, div, pv):
            var.trace("w", recalc)
        idempotency_key = make_id("IDEM")
        def save():
            try:
                s_val = sv.get()
                if not s_val: messagebox.showwarning(S("warning"), S("select_student"), parent=win); return
                sid = int(s_val.split(":")[0]); inv_no = make_id("INV")
                amt = D(av.get() or 0); additional = D(tv.get() or 0)
                discount = D(div.get() or 0); paid = D(pv.get() or 0)
                total = compute_total(amt, additional, discount)
                if total <= 0: messagebox.showwarning(S("warning"), S("enter_valid_amount"), parent=win); return
                method = mv.get(); notes = nv.get().strip()
                conn = get_db()
                try:
                    conn.execute(
                        """INSERT INTO billing(invoice_no,student_id,amount,discount,tax,total,paid,due,method,date,notes,status)
                           VALUES(?,?,?,?,?,?,0,?,?,?,?,'Issued')""",
                        (inv_no, sid, float(amt), float(discount), float(additional), float(total),
                         float(total), method, datetime.date.today().isoformat(), notes),
                    )
                    conn.commit()
                finally:
                    conn.close()
                receipt = None
                if paid > 0:
                    result = record_payment(
                        sid, paid, method=method, notes=f"Payment for {inv_no} {notes}".strip(),
                        invoice_no=inv_no, idempotency_key=idempotency_key,
                        user=self.user["username"] if self.user else "system",
                    )
                    try:
                        receipt = render_receipt(result["id"])
                    except Exception as receipt_error:
                        messagebox.showwarning("Receipt", f"Invoice saved, but receipt generation failed:\n{receipt_error}", parent=win)
                self.audit("Generated invoice", f"Invoice {inv_no}, total {total}, paid {paid}")
                win.destroy(); self.show_billing()
                if receipt:
                    self._show_receipt(receipt)
                else:
                    messagebox.showinfo(S("success"), f"{S('invoice')} {inv_no} {S('generated')}", parent=self.root)
            except Exception as ex:
                messagebox.showerror(S("error"), str(ex), parent=win)
        bf = tk.Frame(win, bg=self.THEME["bg"]); bf.pack(fill="x",padx=20,pady=10)
        self.button(bf, S("save"), save, font=("Segoe UI",11,"bold"), bg="#27ae60").pack(side="right",padx=5,ipadx=20,ipady=5)
        self.button(bf, S("cancel"), win.destroy, bg="#e74c3c").pack(side="right",padx=5,ipadx=20,ipady=5)

    def _print_invoice(self, invoice_id):
        S = self.tr
        try:
            conn = get_db(); c = conn.cursor()
            c.execute("""SELECT b.*, s.name as sname, s.address as saddr, s.phone as sphone
                FROM billing b LEFT JOIN students s ON b.student_id=s.id WHERE b.id=?""", (invoice_id,))
            cols = [d[0] for d in c.description]; r = c.fetchone(); conn.close()
            if not r: messagebox.showerror(S("error"), S("no_records")); return
            inv = dict(zip(cols, r))
            company = self._get_setting("company_name", "Namaste Buddha Motor Driving Center")
            addr = self._get_setting("company_address", "Kathmandu, Nepal")
            phone = self._get_setting("company_phone", "01-4XXXXX")
            lines = []
            lines.append("=" * 50)
            lines.append(f"{company:^50}")
            lines.append(f"{addr:^50}")
            lines.append(f"Phone: {phone:^41}")
            lines.append("=" * 50)
            lines.append(f"INVOICE: {inv['invoice_no']}")
            lines.append(f"Date: {inv['date']}")
            lines.append("-" * 50)
            lines.append(f"Student: {inv['sname']}")
            lines.append(f"Address: {inv.get('saddr','')}")
            lines.append(f"Phone: {inv.get('sphone','')}")
            lines.append("-" * 50)
            lines.append(f"{'Description':<30} {'Amount':>10}")
            lines.append("-" * 50)
            lines.append(f"{'Course/Training Fee':<30} {inv['amount']:>10.2f}")
            if inv['discount']: lines.append(f"{'Discount':<30} {inv['discount']:>10.2f}")
            if inv['tax']: lines.append(f"{'Tax':<30} {inv['tax']:>10.2f}")
            lines.append("-" * 50)
            lines.append(f"{'Total':<30} {inv['total']:>10.2f}")
            lines.append(f"{'Paid':<30} {inv['paid']:>10.2f}")
            lines.append(f"{'Due':<30} {inv['due']:>10.2f}")
            lines.append("=" * 50)
            footer = self._get_setting("receipt_footer", "Thank you for choosing us")
            lines.append(f"{footer:^50}")
            lines.append("=" * 50)
            text = "\n".join(lines)
            self._send_to_printer(text, f"invoice_{inv['invoice_no']}")
            self.audit("Printed invoice", inv['invoice_no'])
        except Exception as ex: messagebox.showerror(S("error"), str(ex))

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
    def _draw_bar_chart(self, parent, data, color="#27ae60", height=230):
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
            show_values = step >= 36
            for i, (label, value) in enumerate(data):
                value = float(value or 0)
                x = left + step * i + (step - bar_w) / 2
                y = top + ((max_val - value) / span) * plot_h
                fill = color if value >= 0 else "#e74c3c"
                if abs(y - zero_y) >= 1:
                    canvas.create_rectangle(x, min(y, zero_y), x + bar_w, max(y, zero_y),
                                            fill=fill, outline="")
                if show_values:
                    label_y = y - 7 if value >= 0 else y + 12
                    canvas.create_text(x + bar_w / 2, label_y, text=f"{value:,.0f}",
                                       fill=self.THEME["fg"], font=("Segoe UI", 6))
                short = str(label).split()[0] if compact else str(label)
                canvas.create_text(x + bar_w / 2, height - bottom + 11, text=short,
                                   fill=self.THEME["fg"], font=("Segoe UI", 7))

        canvas.bind("<Configure>", render)
        canvas.after(60, render)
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
        cb = ttk.Combobox(fmain, textvariable=cv, values=categories, font=("Segoe UI",10), state="readonly"); cb.pack(fill="x", pady=3)
        self.label(fmain, S("amount")+" * (Rs.)", bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        av = tk.StringVar(value=str(data.get("amount",""))); ae = self.entry(fmain, textvariable=av); ae.pack(fill="x", pady=3)
        self.label(fmain, S("date")+" *", bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        dv = tk.StringVar(value=data.get("date", datetime.date.today().isoformat())); de = self.entry(fmain, textvariable=dv); de.pack(fill="x", pady=3)
        self.label(fmain, "Vendor / Payee", bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        vv = tk.StringVar(value=data.get("vendor","") or ""); ve = self.entry(fmain, textvariable=vv); ve.pack(fill="x", pady=3)
        self.label(fmain, S("method"), bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        mv = tk.StringVar(value=data.get("method","Cash") or "Cash")
        ttk.Combobox(fmain, textvariable=mv, values=PAYMENT_METHODS, font=("Segoe UI",10), state="readonly").pack(fill="x", pady=3)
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
                     font=("Segoe UI", 10), state="readonly", width=30).pack(pady=5)
        self.label(pr, S("receipt_footer"), bg=self.THEME["bg"]).pack(pady=(15, 5))
        rf_v = tk.StringVar(value=self._get_setting("receipt_footer", "Thank you for choosing us"))
        self.entry(pr, textvariable=rf_v, width=60).pack(pady=5)
        self.label(pr, "Receipt QR base URL (use this PC's LAN address for phones)", bg=self.THEME["bg"]).pack(pady=(15, 5))
        rb_v = tk.StringVar(value=self._get_setting("receipt_base_url", "http://127.0.0.1:8787"))
        self.entry(pr, textvariable=rb_v, width=60).pack(pady=5)
        self.label(pr, "Receipt service bind address (127.0.0.1 = this PC only; 0.0.0.0 = local network)", bg=self.THEME["bg"]).pack(pady=(10, 5))
        rh_v = tk.StringVar(value=self._get_setting("receipt_host", "127.0.0.1"))
        ttk.Combobox(pr, textvariable=rh_v, values=["127.0.0.1", "0.0.0.0"], width=30,
                     state="readonly", font=("Segoe UI", 10)).pack(pady=5)
        self.label(pr, "Changing the bind address takes effect after restarting the app.",
                   font=("Segoe UI", 8), fg=self.THEME["accent"], bg=self.THEME["bg"]).pack()
        def save_printer():
            self._set_setting("printer_type", pv.get())
            self._set_setting("receipt_footer", rf_v.get().strip())
            self._set_setting("receipt_base_url", rb_v.get().strip().rstrip("/"))
            self._set_setting("receipt_host", rh_v.get())
            self.audit("Updated printer settings")
            messagebox.showinfo(S("success"), "Printer and receipt settings saved. Restart the app to apply a bind-address change.", parent=self.root)
        self.button(pr, S("save"), save_printer, bg="#27ae60", font=("Segoe UI", 10, "bold")).pack(pady=12, ipadx=20, ipady=5)

        # --- Security tab ---
        sec = tk.Frame(nb, bg=self.THEME["bg"]); nb.add(sec, text="Security")
        self.label(sec, "Account Security", font=("Segoe UI", 13, "bold"), bg=self.THEME["bg"]).pack(pady=(25, 10))
        if self.user:
            self.label(sec, f"Signed in as {self.user['username']} ({self.user['role']})",
                       font=("Segoe UI", 10), bg=self.THEME["bg"]).pack(pady=5)
        self.label(sec, "Passwords use bcrypt. Accounts lock for 15 minutes after 5 failed attempts.",
                   font=("Segoe UI", 9), fg=self.THEME["accent"]).pack(pady=(0, 12))
        primary_email = self._get_setting("primary_admin_email", "ngibeshlamamoktan@gmail.com") or "ngibeshlamamoktan@gmail.com"
        self.label(sec, f"Primary admin email: {primary_email}", font=("Segoe UI", 10),
                   bg=self.THEME["bg"]).pack(pady=3)
        self.button(sec, "Change primary admin email", self._change_primary_admin_email, bg="#2980b9",
                    font=("Segoe UI", 10, "bold")).pack(pady=6, ipadx=20, ipady=5)
        self.button(sec, "Change Password", lambda: self._change_password(), bg="#e67e22",
                    font=("Segoe UI", 10, "bold")).pack(pady=6, ipadx=20, ipady=5)
        self.button(sec, "Manage Users", self._manage_users, bg="#8e44ad",
                    font=("Segoe UI", 10, "bold")).pack(pady=6, ipadx=20, ipady=5)

        # --- Cloud tab ---
        cloud = tk.Frame(nb, bg=self.THEME["bg"]); nb.add(cloud, text="Cloud Backup")
        self.label(cloud, "Cloud backup", font=("Segoe UI", 13, "bold"), bg=self.THEME["bg"]).pack(pady=(20, 4))
        self.label(cloud, "Backups are verified before upload. Choose a folder synced by Google Drive, OneDrive or Dropbox for an immediately usable cloud copy.",
                   font=("Segoe UI", 9), fg=self.THEME["accent"], bg=self.THEME["bg"], wraplength=850).pack(pady=(0, 10))
        folder_backup = FolderBackup()
        folder_status = folder_backup.folder if folder_backup.folder else "No folder selected"
        self.label(cloud, f"Folder backup target: {folder_status}", font=("Segoe UI", 10),
                   bg=self.THEME["bg"], wraplength=850).pack(anchor="w", padx=30, pady=4)
        ff = tk.Frame(cloud, bg=self.THEME["bg"]); ff.pack(anchor="w", padx=30, pady=6)
        def choose_cloud_folder():
            path = filedialog.askdirectory(title="Select cloud-synced backup folder", parent=self.root)
            if path:
                folder_backup.set_folder(path)
                self.audit("Set cloud backup folder", path)
                messagebox.showinfo("Cloud backup", "Backup folder saved.", parent=self.root)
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
        self.button(ff, "Backup now", cloud_backup_now, bg="#27ae60").pack(side="left", padx=4, ipadx=12)
        self.button(ff, "Restore latest", cloud_restore_latest, bg="#e67e22").pack(side="left", padx=4, ipadx=12)

        tk.Frame(cloud, bg=self.THEME["card"], height=1).pack(fill="x", padx=30, pady=16)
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
        self.label(data, DB_PATH, font=("Segoe UI", 9), bg=self.THEME["bg"]).pack()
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
            self.label(data, f"Receipt verification service: {self.receipt_server.url}",
                       font=("Segoe UI", 9), fg="#27ae60", bg=self.THEME["bg"]).pack(pady=(8, 2))
            def open_receipt_service():
                webbrowser.open(self.receipt_server.url + "/health")
            self.button(data, "Test receipt service", open_receipt_service).pack(pady=6, ipadx=12, ipady=3)
        else:
            self.label(data, "Receipt verification service: not running",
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
        ttk.Combobox(frm, textvariable=sv, state="readonly",
                     values=[f"{r[0]}:{r[1]} ({r[2]})" for r in students]).pack(fill="x", pady=3)
        self.label(frm, S("type"), bg=self.THEME["bg"]).pack(anchor="w", pady=(8, 0))
        tv = tk.StringVar(value="Training Completion")
        ttk.Combobox(frm, textvariable=tv, state="readonly",
                     values=["Training Completion", "Payment Receipt", "Admission Form", "Driving Progress", "Character Certificate"]).pack(fill="x", pady=3)
        self.label(frm, S("issue_date"), bg=self.THEME["bg"]).pack(anchor="w", pady=(8, 0))
        dv = tk.StringVar(value=datetime.date.today().isoformat())
        self.entry(frm, textvariable=dv).pack(fill="x", pady=3)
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
            company = self._get_setting("company_name", "Namaste Buddha Motor Driving Center")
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

    def _crud_simple(self, module, table, headers, display_fields, fields, title=None):
        S = self.tr
        title = title or module.title()
        self.clear(); self.root.configure(bg=self.THEME["bg"]); self.sidebar(module); m = self.main_area()
        h = self.header(m, title)
        self.button(h, "+ "+S("add_record", item=title),
                    lambda: self._crud_form_simple(title, table, fields, "id", None, module),
                    bg="#27ae60", font=("Segoe UI",10,"bold")).pack(side="right",padx=10,pady=8,ipadx=10)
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
        entries = {}
        for i, (key, label, required) in enumerate(fields):
            self.label(fmain, label + (" *" if required else ""), bg=self.THEME["bg"]).grid(
                row=i, column=0, sticky="w", pady=4)
            e = self.entry(fmain)
            e.grid(row=i, column=1, sticky="ew", pady=4, padx=5)
            if key in data and data[key] is not None:
                e.insert(0, str(data[key]))
            entries[key] = e
        fmain.grid_columnconfigure(1, weight=1)

        def save():
            values = {}
            numeric_fields = {"salary", "quantity", "unit_price", "min_stock"}
            date_fields = {"join_date", "insurance_date", "fitness_date", "purchase_date"}
            for key, label, required in fields:
                value = entries[key].get().strip()
                if required and not value:
                    messagebox.showwarning(S("warning"), f"{label} is required.", parent=win)
                    return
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
            cb = ttk.Combobox(fmain, textvariable=var, values=values, font=("Segoe UI",10), state="readonly")
            cb.grid(row=row, column=1, sticky="ew", pady=4, padx=5)
            if current:
                var.set(current)
            return var
        student_var = combo_row(0, "Student", ["", *[f"{r[0]}:{r[1]}" for r in stds]],
                                f"{data.get('student_id')}:{next((r[1] for r in stds if r[0]==data.get('student_id')), '')}" if data.get("student_id") else "")
        instructor_var = combo_row(1, "Instructor", ["", *[f"{r[0]}:{r[1]}" for r in instrs]],
                                f"{data.get('instructor_id')}:{next((r[1] for r in instrs if r[0]==data.get('instructor_id')), '')}" if data.get("instructor_id") else "")
        vehicle_var = combo_row(2, "Vehicle", ["", *[f"{r[0]}:{r[1]}" for r in vehs]],
                                f"{data.get('vehicle_id')}:{next((r[1] for r in vehs if r[0]==data.get('vehicle_id')), '')}" if data.get("vehicle_id") else "")
        self.label(fmain, "Date (YYYY-MM-DD)", bg=self.THEME["bg"]).grid(row=3, column=0, sticky="w", pady=4)
        dv = tk.StringVar(value=data.get("date") or datetime.date.today().isoformat())
        self.entry(fmain, textvariable=dv).grid(row=3, column=1, sticky="ew", pady=4, padx=5)
        self.label(fmain, "Time (HH:MM)", bg=self.THEME["bg"]).grid(row=4, column=0, sticky="w", pady=4)
        tv = tk.StringVar(value=data.get("time") or "09:00")
        self.entry(fmain, textvariable=tv).grid(row=4, column=1, sticky="ew", pady=4, padx=5)
        self.label(fmain, "Type", bg=self.THEME["bg"]).grid(row=5, column=0, sticky="w", pady=4)
        type_var = tk.StringVar(value=data.get("type") or "Driving")
        ttk.Combobox(fmain, textvariable=type_var, values=["Driving", "Trial", "Road", "Theory"],
                     state="readonly").grid(row=5, column=1, sticky="ew", pady=4, padx=5)
        self.label(fmain, "Status", bg=self.THEME["bg"]).grid(row=6, column=0, sticky="w", pady=4)
        status_var = tk.StringVar(value=data.get("status") or "Scheduled")
        ttk.Combobox(fmain, textvariable=status_var, values=["Scheduled", "Completed", "Cancelled", "No Show"],
                     state="readonly").grid(row=6, column=1, sticky="ew", pady=4, padx=5)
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
        scb = ttk.Combobox(frm, textvariable=sv, state="readonly",
                           values=[f"{r[0]}:{r[1]} ({r[2]})" for r in students])
        scb.grid(row=0, column=1, sticky="ew", pady=4, padx=5)
        if data.get("student_id"):
            for r in students:
                if r[0] == data["student_id"]:
                    sv.set(f"{r[0]}:{r[1]} ({r[2]})")
        self.label(frm, "Test Type", bg=self.THEME["bg"]).grid(row=1, column=0, sticky="w", pady=4)
        type_var = tk.StringVar(value=data.get("test_type") or "Written")
        ttk.Combobox(frm, textvariable=type_var, values=["Written", "Trial", "Road", "Medical", "Interview"],
                     state="readonly").grid(row=1, column=1, sticky="ew", pady=4, padx=5)
        self.label(frm, "Date", bg=self.THEME["bg"]).grid(row=2, column=0, sticky="w", pady=4)
        dv = tk.StringVar(value=data.get("date") or datetime.date.today().isoformat())
        self.entry(frm, textvariable=dv).grid(row=2, column=1, sticky="ew", pady=4, padx=5)
        self.label(frm, "Result", bg=self.THEME["bg"]).grid(row=3, column=0, sticky="w", pady=4)
        result_var = tk.StringVar(value=data.get("result") or "Pending")
        ttk.Combobox(frm, textvariable=result_var, values=["Pending", "Pass", "Fail", "Absent"],
                     state="readonly").grid(row=3, column=1, sticky="ew", pady=4, padx=5)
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
    def show_accounting(self):
        self.clear(); self.root.configure(bg=self.THEME["bg"]); self.sidebar("accounting"); m = self.main_area()
        S = self.tr
        self.header(m, S("accounting"))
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
                c.execute("SELECT category, amount, date, description FROM expenses WHERE date>=? ORDER BY date", (start,))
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
                c.execute("SELECT date,category,amount,vendor,method,description FROM expenses ORDER BY date DESC LIMIT 500")
                headers = ["Date", "Category", "Amount", "Vendor", "Method", "Description"]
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
                summary = [("Billed", f"Rs. {billed:,.2f}"), ("Collected (billing)", f"Rs. {collected:,.2f}"),
                           ("Payments received", f"Rs. {received:,.2f}"), ("Outstanding", f"Rs. {due:,.2f}"),
                           ("Expenses", f"Rs. {exp:,.2f}"), ("Net profit", f"Rs. {received-exp:,.2f}")]
                c.execute("SELECT category, SUM(amount) FROM expenses GROUP BY category ORDER BY SUM(amount) DESC")
                headers = ["Expense category", "Amount"]
                rows = c.fetchall()
        finally:
            conn.close()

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
                 "<h1>Namaste Buddha Motor Driving Center</h1>",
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
        parts.append("<p class='muted'>Namaste Buddha Motor Driving Center — official report.</p></body></html>")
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
                self.label(rf, "Type at least two characters to search students, invoices, payments, courses and records.",
                           font=("Segoe UI", 10), fg=self.THEME["accent"]).pack(anchor="w", pady=10)
                return
            like = "%" + q + "%"
            conn = get_db(); c = conn.cursor()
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
                c.execute("SELECT id,name,type,fee FROM courses WHERE name LIKE ? OR type LIKE ? LIMIT 10", (like, like))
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
            "enrollments, attendance, billing, payments, receipts, accounting, reports,",
            "instructors, vehicles, scheduling, license tests, certificates and backups.",
            "",
            "Technology: Python, Tkinter, SQLite, Pillow, ReportLab",
            "Platform: Windows Desktop (x64)",
            "",
            "© 2026 Namaste Buddha Motor Driving Center. All rights reserved.",
        ]
        for line in info:
            self.label(cf, line, font=("Segoe UI", 10), fg=self.THEME["fg"]).pack(anchor="center", pady=1)

    # --- BACKUP & RESTORE ---
    def show_backup(self):
        S = self.tr
        self.clear(); self.root.configure(bg=self.THEME["bg"]); self.sidebar("backup"); m = self.main_area()
        self.header(m, S("backup_restore"))
        top = tk.Frame(m, bg=self.THEME["bg"]); top.pack(fill="x", padx=20, pady=15)
        self.label(top, S("backup_title"), font=("Segoe UI", 14, "bold")).pack(anchor="w")
        self.label(top, S("backup_desc"), font=("Segoe UI", 9), fg=self.THEME["accent"]).pack(anchor="w", pady=(2, 8))
        self.label(top, f"Database: {DB_PATH}", font=("Segoe UI", 8)).pack(anchor="w")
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
