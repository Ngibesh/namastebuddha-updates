import tkinter as tk
from tkinter import ttk, messagebox, filedialog, simpledialog
import sqlite3, os, json, datetime, csv, hashlib, webbrowser, tempfile, threading, shutil, random, string, sys
from database import init_db, get_db, DB_PATH
from translations import Lang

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
    for fn in ["logo.png", "erp.ico", "logo.jpg"]:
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
    "dark": {"bg":"#1a1a2e","fg":"#e0e0e0","card":"#16213e","accent":"#0f3460",
             "highlight":"#e94560","sidebar":"#0f0f23","input":"#1a1a3e","success":"#27ae60","danger":"#e74c3c","warning":"#f39c12"},
    "light":{"bg":"#f0f2f5","fg":"#1a1a2e","card":"#ffffff","accent":"#0f3460",
             "highlight":"#e94560","sidebar":"#e8eaf0","input":"#ffffff","success":"#27ae60","danger":"#e74c3c","warning":"#f39c12"}
}

APP_VERSION = "1.0.0"
APP_NAME = "Namaste Buddha Driving ERP"

COURSE_TYPES = ["Bike","Scooter","Car","Jeep","Bus","Truck","Custom"]
DURATION_OPTIONS = [7,15,30,45,60,90,120]
PAYMENT_METHODS = ["Cash","Bank","Digital Wallet"]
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
        tk.Label(cf, text="ERP System v" + APP_VERSION, font=("Segoe UI",11),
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
        ico = _resource_path("erp.ico")
        if os.path.exists(ico):
            try:
                self.root.iconbitmap(bitmap=ico)
            except Exception:
                try:
                    self.root.iconbitmap(default=ico)
                except Exception:
                    pass
        self.user = {"id":1,"username":"krishna kaka","full_name":"Krishna Kaka","role":"Admin"}
        self.theme_name = "dark"
        self.THEME = THEMES[self.theme_name]
        self.current_module = None
        self.lang = Lang("en")
        try: root.state('zoomed')
        except: root.geometry("1400x900+0+0")
        root.minsize(1200,700)
        init_db()
        self.load_settings()
        self.lang = Lang("en")
        lang_val = self._get_setting("language")
        if lang_val:
            self.lang.switch(lang_val)
        root.withdraw()
        SplashScreen(root, self._after_splash)

    def _after_splash(self):
        self.root.deiconify()
        self._setup_shortcuts()
        self.show_login()

    def _get_setting(self, key, default=None):
        try:
            conn = get_db(); c = conn.cursor()
            c.execute("SELECT value FROM settings WHERE key=?", (key,))
            r = c.fetchone(); conn.close()
            return r[0] if r else default
        except:
            return default

    def _set_setting(self, key, value):
        try:
            conn = get_db(); c = conn.cursor()
            c.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, str(value)))
            conn.commit(); conn.close()
        except:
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
        self.lang.switch(lang_code)
        self._set_setting("language", lang_code)
        if self.current_module:
            self.open(self.current_module)
        else:
            self.show_login()

    def load_settings(self):
        try:
            conn = get_db(); c = conn.cursor()
            c.execute("SELECT value FROM settings WHERE key='theme'")
            r = c.fetchone()
            if r:
                self.theme_name = r[0] if r[0] in THEMES else "dark"
                self.THEME = THEMES[self.theme_name]
            conn.close()
        except:
            pass

    def audit(self, action, details=""):
        try:
            conn = get_db(); c = conn.cursor()
            c.execute("INSERT INTO audit_log(user,action,timestamp,details) VALUES(?,?,?,?)",
                      (self.user["username"], action, datetime.datetime.now().isoformat(), details))
            conn.commit(); conn.close()
        except:
            pass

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
        self.label(f, lbl, font=("Segoe UI",10), fg="white", bg=color).pack(padx=15,pady=(10,0))
        self.label(f, val, font=("Segoe UI",18,"bold"), fg="white", bg=color).pack(padx=15,pady=(0,10))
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
        self.label(sb, f"v{APP_VERSION}", font=("Segoe UI",8),
                   fg=self.THEME["accent"], bg=self.THEME["sidebar"]).pack()
        self.label(sb, f"{self.user['username']} ({self.user['role']})",
                   font=("Segoe UI",8), bg=self.THEME["sidebar"]).pack(pady=5)
        S = self.tr
        items = [
            ("\u2302  "+S("dashboard"),"dashboard"),
            ("\U0001F393  "+S("admission"),"admission"),
            ("\U0001F393  "+S("students"),"student"),
            ("\U0001F4DA  "+S("courses"),"course"),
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
        sf = tk.Frame(sb, bg=self.THEME["sidebar"])
        sf.pack(fill="both", expand=True, padx=5, pady=10)
        canvas = tk.Canvas(sf, bg=self.THEME["sidebar"], highlightthickness=0, bd=0)
        scrollbar = tk.Scrollbar(sf, orient="vertical", command=canvas.yview)
        sf_inner = tk.Frame(canvas, bg=self.THEME["sidebar"])
        sf_inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0,0), window=sf_inner, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        for txt, mod in items:
            bg = self.THEME["highlight"] if mod == active else self.THEME["sidebar"]
            fg = "white" if mod == active else self.THEME["fg"]
            btn = tk.Button(sf_inner, text=txt, font=("Segoe UI",10),
                            bg=bg, fg=fg, relief=tk.FLAT, bd=0, anchor="w",
                            cursor="hand2", command=lambda m=mod: self.open(m))
            btn.pack(fill="x", pady=1, ipady=6, padx=3)
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        bf = tk.Frame(sb, bg=self.THEME["sidebar"])
        bf.pack(fill="x", padx=5, pady=5)
        self.button(bf, S("backup_now"), self.backup, bg=self.THEME["card"], fg=self.THEME["fg"]).pack(fill="x",pady=2,ipady=3)
        self.button(bf, S("theme", theme=self.theme_name.title()), self.toggle_theme,
                    bg=self.THEME["card"], fg=self.THEME["fg"]).pack(fill="x",pady=2,ipady=3)
        self.button(bf, S("logout"), self.show_login, bg=self.THEME["highlight"]).pack(fill="x",pady=2,ipady=3)
        tk.Label(sb, text=S("footer_text"), font=("Segoe UI",7),
                 fg=self.THEME["fg"], bg=self.THEME["sidebar"]).pack(side="bottom",pady=5)

    def header(self, parent, title):
        hdr = tk.Frame(parent, bg=self.THEME["card"], height=50)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)
        self.label(hdr, title, font=("Segoe UI",16,"bold"),
                   fg=self.THEME["highlight"], bg=self.THEME["card"]).pack(side="left",padx=20)
        return hdr

    def open(self, module):
        m = {"dashboard":self.show_dashboard,"admission":self.show_admission,"student":self.show_students,"billing":self.show_billing,
             "revenue":self.show_revenue,"expense":self.show_expenses,"profit":self.show_profit,
             "instructor":self.show_instructors,"vehicle":self.show_vehicles,
             "scheduling":self.show_scheduling,"attendance":self.show_attendance,
             "license":self.show_license,"certificate":self.show_certificates,
             "inventory":self.show_inventory,"employee":self.show_employees,
             "accounting":self.show_accounting,"reports":self.show_reports,
             "search":self.show_search,"settings":self.show_settings,
             "backup":self.show_backup,"about":self.show_about,
             "payment":self.show_payments,"course":self.show_courses}
        if module in m:
            m[module]()

    def toggle_theme(self):
        self.theme_name = "light" if self.theme_name == "dark" else "dark"
        self.THEME = THEMES[self.theme_name]
        self._set_setting("theme", self.theme_name)
        if self.current_module:
            self.open(self.current_module)
        else:
            self.show_dashboard()

    def main_area(self):
        m = tk.Frame(self.root, bg=self.THEME["bg"])
        m.place(relx=0.2, rely=0, relwidth=0.8, relheight=1)
        return m

    def _setup_shortcuts(self):
        self.root.bind("<Control-d>", lambda e: self.open("dashboard"))
        self.root.bind("<Control-s>", lambda e: self.open("student"))
        self.root.bind("<Control-b>", lambda e: self.open("billing"))
        self.root.bind("<Control-a>", lambda e: self.open("attendance"))
        self.root.bind("<Control-p>", lambda e: self.open("payment"))
        self.root.bind("<Control-q>", lambda e: self.root.quit())
        self.root.bind("<Control-l>", lambda e: self.show_login())

    def _empty_state(self, parent, message):
        f = tk.Frame(parent, bg=self.THEME["bg"])
        f.pack(fill="both", expand=True)
        self.label(f, message, font=("Segoe UI",14), fg=self.THEME["accent"], bg=self.THEME["bg"]).pack(expand=True)

    # --- LOGIN ---
    def show_login(self):
        self.clear()
        self.root.configure(bg=self.THEME["bg"])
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
        eu.insert(0,"krishna kaka")
        eu.grid(row=0,column=1,pady=5,padx=5)
        self.label(lf, S("password")+":", bg=self.THEME["card"]).grid(row=1,column=0,sticky="w",pady=5)
        ep = self.entry(lf, show="*")
        ep.insert(0,"namaste2026driving")
        ep.grid(row=1,column=1,pady=5,padx=5)
        self.label(lf, f"v{APP_VERSION}", font=("Segoe UI",8), bg=self.THEME["card"],
                   fg=self.THEME["accent"]).grid(row=2,column=0,columnspan=2)
        def do_login():
            u = eu.get().strip()
            p = ep.get().strip()
            if not u or not p:
                messagebox.showwarning(S("warning"), S("error"))
                return
            try:
                conn = get_db(); c = conn.cursor()
                hp = hashlib.sha256(p.encode()).hexdigest()
                c.execute("SELECT id,username,full_name,role FROM users WHERE username=? AND password=? AND active=1",(u,hp))
                r = c.fetchone()
                conn.close()
                if r:
                    self.user = {"id":r[0],"username":r[1],"full_name":r[2],"role":r[3]}
                    self.audit("Logged in", f"User {r[1]} logged in")
                    self.show_dashboard()
                else:
                    messagebox.showerror(S("error"), self.tr("invalid_credentials"))
            except Exception as ex:
                messagebox.showerror(S("error"),str(ex))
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

    # --- DASHBOARD ---
    def show_dashboard(self):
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
        c.execute("SELECT COALESCE(SUM(total),0) FROM billing WHERE date=?", (today_s,)); today_rev = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(amount),0) FROM expenses WHERE date=?", (today_s,)); today_exp = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(total),0) FROM billing WHERE date>=?", (month_start_s,)); month_rev = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(amount),0) FROM expenses WHERE date>=?", (month_start_s,)); month_exp = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(total),0) FROM billing WHERE date>=? AND date<?", (prev_month_start, prev_month_end)); prev_month_rev = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(total),0) FROM billing WHERE date>=?", (year_start,)); year_rev = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(total),0) FROM billing WHERE date>=? AND date<=?", (prev_year_start, prev_year_end)); prev_year_rev = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(total),0) FROM billing"); lifetime_rev = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(amount),0) FROM expenses"); lifetime_exp = c.fetchone()[0]
        c.execute("SELECT COUNT(*) FROM students WHERE status='Active'"); active_students = c.fetchone()[0]
        c.execute("SELECT COUNT(*) FROM daily_attendance WHERE date=? AND status='Present'", (today_s,)); today_att = c.fetchone()[0]
        c.execute("SELECT COUNT(*) FROM billing WHERE paid<total"); pending_fees = c.fetchone()[0]
        c.execute("SELECT COUNT(*) FROM scheduling WHERE date>=?", (today_s,)); upcoming = c.fetchone()[0]
        month_data = []
        for i in range(12, -1, -1):
            d = today_d.replace(day=1)
            if i > 0:
                for _ in range(i):
                    d = d.replace(day=1) - datetime.timedelta(days=1)
                    d = d.replace(day=1)
            ms = d.isoformat()
            if i == 0:
                me = today_s
            else:
                nd = d.replace(month=d.month+1, day=1) if d.month < 12 else d.replace(year=d.year+1, month=1, day=1)
                me = nd.isoformat()
            c.execute("SELECT COALESCE(SUM(total),0) FROM billing WHERE date>=? AND date<?", (ms, me))
            month_data.append((d.strftime("%b %Y"), c.fetchone()[0]))
        year_data = []
        for i in range(4, -1, -1):
            y = today_d.year - i
            ys = datetime.date(y, 1, 1).isoformat()
            ye = datetime.date(y, 12, 31).isoformat()
            c.execute("SELECT COALESCE(SUM(total),0) FROM billing WHERE date>=? AND date<=?", (ys, ye))
            year_data.append((str(y), c.fetchone()[0]))
        conn.close()
        cf = tk.Frame(m, bg=self.THEME["bg"])
        cf.pack(fill="x", padx=20, pady=15)
        cards = [
            (S("revenue")+" (Today)", f"Rs. {today_rev:,.0f}", "#27ae60"),
            (S("profit")+" (Today)", f"Rs. {today_rev-today_exp:,.0f}", "#f39c12"),
            (S("expenses")+" (Today)", f"Rs. {today_exp:,.0f}", "#e74c3c"),
            (S("monthly_revenue"), f"Rs. {month_rev:,.0f}", "#2ecc71"),
            (S("prev_month_revenue"), f"Rs. {prev_month_rev:,.0f}", "#3498db"),
            (S("profit")+" ("+S("this_month")+")", f"Rs. {month_rev-month_exp:,.0f}", "#f1c40f"),
            (S("this_year"), f"Rs. {year_rev:,.0f}", "#9b59b6"),
            (S("prev_year"), f"Rs. {prev_year_rev:,.0f}", "#e67e22"),
            (S("lifetime_revenue"), f"Rs. {lifetime_rev:,.0f}", "#1abc9c"),
            (S("lifetime_profit"), f"Rs. {lifetime_rev-lifetime_exp:,.0f}", "#e94560"),
            (S("active_students"), str(active_students), "#3498db"),
            (S("today_attendance"), str(today_att), "#2ecc71"),
        ]
        has_data = today_rev > 0 or today_exp > 0 or month_rev > 0 or lifetime_rev > 0
        if not has_data:
            self._empty_state(cf, S("no_revenue_recorded"))
        else:
            for i, (l, v, cl) in enumerate(cards):
                self.card(cf, cl, l, v).grid(row=i//4, column=i%4, padx=6, pady=6, sticky="nsew")
                cf.grid_columnconfigure(i%4, weight=1)
        nf = tk.LabelFrame(m, text=S("13_month_comparison"), font=("Segoe UI",10,"bold"),
                           fg=self.THEME["fg"], bg=self.THEME["card"], relief=tk.FLAT, bd=1)
        nf.pack(fill="x", padx=20, pady=(10,0))
        nff = tk.Frame(nf, bg=self.THEME["card"])
        nff.pack(fill="x", padx=10, pady=10)
        max_rev = max([d[1] for d in month_data]) if month_data else 1
        if max_rev == 0: max_rev = 1
        for mi, (ml, mv) in enumerate(month_data):
            bar_w = int((mv / max_rev) * 200) if max_rev > 0 else 0
            row_f = tk.Frame(nff, bg=self.THEME["card"])
            row_f.pack(fill="x", pady=1)
            tk.Label(row_f, text=ml, font=("Segoe UI",8), width=10, anchor="w",
                     fg=self.THEME["fg"], bg=self.THEME["card"]).pack(side="left")
            if mv > 0:
                tk.Frame(row_f, bg=self.THEME["highlight"], width=max(bar_w, 4), height=18).pack(side="left", padx=2)
                tk.Label(row_f, text=f"Rs. {mv:,.0f}", font=("Segoe UI",7),
                         fg=self.THEME["fg"], bg=self.THEME["card"]).pack(side="left", padx=3)
            else:
                tk.Label(row_f, text="-", font=("Segoe UI",8),
                         fg=self.THEME["accent"], bg=self.THEME["card"]).pack(side="left", padx=5)
        yf = tk.LabelFrame(m, text=S("5_year_comparison"), font=("Segoe UI",10,"bold"),
                           fg=self.THEME["fg"], bg=self.THEME["card"], relief=tk.FLAT, bd=1)
        yf.pack(fill="x", padx=20, pady=(10,20))
        yff = tk.Frame(yf, bg=self.THEME["card"])
        yff.pack(fill="x", padx=10, pady=10)
        max_yrev = max([d[1] for d in year_data]) if year_data else 1
        if max_yrev == 0: max_yrev = 1
        for yi, (yl, yv) in enumerate(year_data):
            bar_w = int((yv / max_yrev) * 200) if max_yrev > 0 else 0
            row_f = tk.Frame(yff, bg=self.THEME["card"])
            row_f.pack(fill="x", pady=1)
            tk.Label(row_f, text=yl, font=("Segoe UI",8), width=10, anchor="w",
                     fg=self.THEME["fg"], bg=self.THEME["card"]).pack(side="left")
            if yv > 0:
                tk.Frame(row_f, bg=self.THEME["accent"], width=max(bar_w, 4), height=18).pack(side="left", padx=2)
                tk.Label(row_f, text=f"Rs. {yv:,.0f}", font=("Segoe UI",7),
                         fg=self.THEME["fg"], bg=self.THEME["card"]).pack(side="left", padx=3)
            else:
                tk.Label(row_f, text="-", font=("Segoe UI",8),
                         fg=self.THEME["accent"], bg=self.THEME["card"]).pack(side="left", padx=5)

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
            try:
                name = entries["name"].get().strip()
                if not name: messagebox.showwarning(S("warning"), S("course_name_required"), parent=win); return
                typ = entries["type"].get()
                dur = int(entries["duration_days"].get())
                fee = float(entries["fee"].get() or 0)
                desc = entries["description"].get("1.0","end").strip()
                conn = get_db(); c = conn.cursor()
                if course_id:
                    c.execute("UPDATE courses SET name=?,type=?,duration_days=?,fee=?,description=? WHERE id=?",(name, typ, dur, fee, desc, course_id))
                else:
                    c.execute("INSERT INTO courses(name,type,duration_days,fee,description) VALUES(?,?,?,?,?)",(name, typ, dur, fee, desc))
                conn.commit(); conn.close()
                self.audit(f"{'Updated' if course_id else 'Created'} course", name)
                win.destroy(); self.show_courses()
            except Exception as ex: messagebox.showerror(S("error"), str(ex), parent=win)
        bf = tk.Frame(win, bg=self.THEME["bg"]); bf.pack(fill="x",padx=20,pady=10)
        self.button(bf, S("save"), save, font=("Segoe UI",11,"bold"), bg="#27ae60").pack(side="right",padx=5,ipadx=20,ipady=5)
        self.button(bf, S("cancel"), win.destroy, bg="#e74c3c").pack(side="right",padx=5,ipadx=20,ipady=5)

    def show_admission(self):
        self.clear(); self.root.configure(bg=self.THEME["bg"]); self.sidebar("admission"); m = self.main_area()
        S = self.tr
        h = self.header(m, S("admission"))
        self.button(h, "+ "+S("new_registration"), self._admission_form, bg="#27ae60", font=("Segoe UI",10,"bold")).pack(side="right",padx=10,pady=8,ipadx=10)
        conn = get_db(); c = conn.cursor()
        c.execute("SELECT s.id,s.admission_no,s.name,s.father_name,s.phone,s.license_category,s.status,s.admission_date,COALESCE(s.photo_path,'') FROM students s ORDER BY s.id DESC LIMIT 200")
        rows = c.fetchall(); conn.close()
        ef = tk.Frame(m, bg=self.THEME["bg"]); ef.pack(fill="both",expand=True,padx=20,pady=10)
        if rows:
            tree, vsb, hsb = self.tree(ef, ("ID",S("admission_no"),S("name"),S("guardian"),S("phone"),S("license_category"),S("status"),S("admission_date")), rows)
            tree.pack(side="left",fill="both",expand=True); vsb.pack(side="right",fill="y"); hsb.pack(side="bottom",fill="x")
            bf = tk.Frame(m, bg=self.THEME["bg"]); bf.pack(fill="x",padx=20,pady=5)
            def view():
                sel = tree.selection()
                if sel: self._student_detail(int(tree.item(sel[0],"values")[0]))
            def edit():
                sel = tree.selection()
                if sel: self._student_form(int(tree.item(sel[0],"values")[0]))
            self.button(bf, S("view_detail"), view).pack(side="left",padx=5,ipadx=10)
            self.button(bf, S("edit_record", item=S("student")), edit).pack(side="left",padx=5,ipadx=10)
            self.button(bf, S("refresh"), self.show_admission).pack(side="right",padx=5,ipadx=10)
        else: self._empty_state(ef, S("no_records"))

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
                if student_id:
                    c.execute("""UPDATE students SET admission_no=?,name=?,father_name=?,mother_name=?,
                        address=?,temporary_address=?,phone=?,email=?,citizenship=?,dob=?,blood_group=?,
                        license_category=?,package_name=?,admission_date=?,guardian=?,
                        emergency_contact=?,instructor_id=?,notes=?,medical_notes=?,photo_path=?
                        WHERE id=?""",
                        (vals["admission_no"],vals["name"],vals["father_name"],vals["mother_name"],
                         vals["address"],vals["temporary_address"],vals["phone"],vals["email"],vals["citizenship"],vals["dob"],
                         vals["blood_group"],vals["license_category"],vals["package_name"],
                         vals["admission_date"],vals["guardian"],vals["emergency_contact"],
                         instructor_id,notes,medical,photo,student_id))
                else:
                    c.execute("""INSERT INTO students(admission_no,name,father_name,mother_name,
                        address,temporary_address,phone,email,citizenship,dob,blood_group,
                        license_category,package_name,admission_date,guardian,
                        emergency_contact,instructor_id,notes,medical_notes,photo_path)
                        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (vals["admission_no"],vals["name"],vals["father_name"],vals["mother_name"],
                         vals["address"],vals["temporary_address"],vals["phone"],vals["email"],vals["citizenship"],vals["dob"],
                         vals["blood_group"],vals["license_category"],vals["package_name"],
                         vals["admission_date"],vals["guardian"],vals["emergency_contact"],
                         instructor_id,notes,medical,photo))
                conn.commit(); conn.close()
                self.audit(f"{'Updated' if student_id else 'Registered'} student", vals["name"])
                win.destroy(); self.show_students()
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
        conn = get_db(); c = conn.cursor()
        c.execute("""SELECT p.id, p.date, c.name, p.amount, p.method, p.balance_before, p.balance_after, p.invoice_no
            FROM payments p LEFT JOIN courses c ON p.course_id=c.id WHERE p.student_id=? ORDER BY p.date DESC""", (student_id,))
        pay_rows = c.fetchall(); conn.close()
        if pay_rows:
            tree, vsb, hsb = self.tree(pt, ("ID",S("date"),S("course_name"),S("amount"),S("method"),S("balance_before"),S("balance_after"),S("invoice_no")), pay_rows)
            tree.pack(side="left",fill="both",expand=True); vsb.pack(side="right",fill="y"); hsb.pack(side="bottom",fill="x")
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
        self.button(win, S("close"), win.destroy, bg="#e74c3c").pack(pady=5)

    # --- STUDENT COURSES ENROLLMENT ---
    def show_student_courses(self):
        self.clear(); self.root.configure(bg=self.THEME["bg"]); self.sidebar("course"); m = self.main_area()
        S = self.tr
        h = self.header(m, S("student_courses"))
        self.button(h, "+ "+S("enroll"), self._enroll_form, bg="#27ae60", font=("Segoe UI",10,"bold")).pack(side="right",padx=10,pady=8,ipadx=10)
        conn = get_db(); c = conn.cursor()
        c.execute("""SELECT sc.id, s.name, c.name, sc.start_date, sc.end_date, sc.status, sc.fee, sc.deposit, sc.balance
            FROM student_courses sc JOIN students s ON sc.student_id=s.id JOIN courses c ON sc.course_id=c.id ORDER BY sc.id DESC""")
        rows = c.fetchall(); conn.close()
        ef = tk.Frame(m, bg=self.THEME["bg"]); ef.pack(fill="both",expand=True,padx=20,pady=10)
        tree, vsb, hsb = self.tree(ef, ("ID",S("student_name"),S("course_name"),S("start_date"),S("end_date"),S("status"),S("course_fee"),S("deposit"),S("balance")), rows)
        tree.pack(side="left",fill="both",expand=True); vsb.pack(side="right",fill="y"); hsb.pack(side="bottom",fill="x")
        bf = tk.Frame(m, bg=self.THEME["bg"]); bf.pack(fill="x",padx=20,pady=5)
        def delete():
            sel = tree.selection()
            if not sel: return
            vals = tree.item(sel[0],"values")
            if messagebox.askyesno(S("confirm"), S("confirm_delete", item=S("enrollment"))):
                try:
                    conn = get_db(); c = conn.cursor()
                    c.execute("DELETE FROM student_courses WHERE id=?", (int(vals[0]),))
                    conn.commit(); conn.close()
                    self.audit("Deleted enrollment", vals[1]+" - "+vals[2])
                    self.show_student_courses()
                except Exception as ex: messagebox.showerror(S("error"), str(ex))
        self.button(bf, S("delete_record", item=S("enrollment")), delete, bg="#e74c3c").pack(side="left",padx=5,ipadx=10)
        self.button(bf, S("refresh"), self.show_student_courses).pack(side="right",padx=5,ipadx=10)

    def _enroll_form(self):
        S = self.tr
        win = tk.Toplevel(self.root); win.title(S("enroll")); win.geometry("500x450"); win.configure(bg=self.THEME["bg"])
        fmain = tk.Frame(win, bg=self.THEME["bg"]); fmain.pack(fill="both",expand=True,padx=20,pady=10)
        self.label(fmain, S("student_name")+" *", bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        sv = tk.StringVar(); scb = ttk.Combobox(fmain, textvariable=sv, font=("Segoe UI",10), state="readonly"); scb.pack(fill="x", pady=3)
        conn = get_db(); c = conn.cursor()
        c.execute("SELECT id, name FROM students WHERE status='Active'")
        students = c.fetchall(); conn.close()
        scb["values"] = [f"{r[0]}:{r[1]}" for r in students]
        self.label(fmain, S("course_name")+" *", bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        cv = tk.StringVar(); ccb = ttk.Combobox(fmain, textvariable=cv, font=("Segoe UI",10), state="readonly"); ccb.pack(fill="x", pady=3)
        conn = get_db(); c = conn.cursor()
        c.execute("SELECT id, name, duration_days, fee FROM courses WHERE active=1")
        courses = c.fetchall(); conn.close()
        ccb["values"] = [f"{r[0]}:{r[1]} ({r[2]}d, Rs.{r[3]:,.0f})" for r in courses]
        self.label(fmain, S("start_date"), bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        dv = tk.StringVar(value=datetime.date.today().isoformat())
        de = self.entry(fmain, textvariable=dv); de.pack(fill="x", pady=3)
        self.label(fmain, S("discount")+" (Rs.)", bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        div = tk.StringVar(value="0"); die = self.entry(fmain, textvariable=div); die.pack(fill="x", pady=3)
        self.label(fmain, S("deposit")+" (Rs.)", bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        dpv = tk.StringVar(value="0"); dpe = self.entry(fmain, textvariable=dpv); dpe.pack(fill="x", pady=3)
        ev = tk.StringVar()
        self.label(fmain, S("end_date"), bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        ee = self.entry(fmain, textvariable=ev, state="readonly"); ee.pack(fill="x", pady=3)
        def calc_end():
            c_val = cv.get()
            for r in courses:
                if c_val.startswith(str(r[0])+":"):
                    try:
                        start = datetime.date.fromisoformat(dv.get())
                        return (start + datetime.timedelta(days=r[2])).isoformat()
                    except: return ""
            return ""
        def update_end(*args): ev.set(calc_end())
        cv.trace("w", update_end); dv.trace("w", update_end)
        def save():
            try:
                s_val, c_val = sv.get(), cv.get()
                if not s_val or not c_val: messagebox.showwarning(S("warning"), S("select_student_course"), parent=win); return
                sid = int(s_val.split(":")[0]); cid = int(c_val.split(":")[0])
                start = dv.get(); end = calc_end(); discount = float(div.get() or 0); deposit = float(dpv.get() or 0)
                fee = 0
                for r in courses:
                    if r[0]==cid: fee=r[3]; break
                total = fee - discount; balance = total - deposit
                conn = get_db(); c = conn.cursor()
                c.execute("INSERT INTO student_courses(student_id,course_id,start_date,end_date,status,fee,discount,total_fee,deposit,balance) VALUES(?,?,?,?,'Active',?,?,?,?,?)",
                          (sid, cid, start, end, fee, discount, total, deposit, balance))
                conn.commit(); conn.close()
                self.audit("Enrolled student", f"Student {sid}, Course {cid}"); win.destroy(); self.show_student_courses()
            except Exception as ex: messagebox.showerror(S("error"), str(ex), parent=win)
        bf = tk.Frame(win, bg=self.THEME["bg"]); bf.pack(fill="x",padx=20,pady=10)
        self.button(bf, S("save"), save, font=("Segoe UI",11,"bold"), bg="#27ae60").pack(side="right",padx=5,ipadx=20,ipady=5)
        self.button(bf, S("cancel"), win.destroy, bg="#e74c3c").pack(side="right",padx=5,ipadx=20,ipady=5)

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
        c.execute("""SELECT p.id, p.date, s.name, c.name, p.amount, p.method, p.invoice_no
            FROM payments p LEFT JOIN students s ON p.student_id=s.id LEFT JOIN courses c ON p.course_id=c.id ORDER BY p.date DESC LIMIT 200""")
        rows = c.fetchall(); conn.close()
        ef = tk.Frame(m, bg=self.THEME["bg"]); ef.pack(fill="both",expand=True,padx=20,pady=10)
        if rows:
            tree, vsb, hsb = self.tree(ef, ("ID",S("date"),S("student_name"),S("course_name"),S("amount"),S("method"),S("invoice_no")), rows)
            tree.pack(side="left",fill="both",expand=True); vsb.pack(side="right",fill="y"); hsb.pack(side="bottom",fill="x")
        else: self._empty_state(ef, S("no_payments_recorded"))
        bf = tk.Frame(m, bg=self.THEME["bg"]); bf.pack(fill="x",padx=20,pady=5)
        self.button(bf, S("refresh"), self.show_payments).pack(side="right",padx=5,ipadx=10)

    def _payment_form(self):
        S = self.tr
        win = tk.Toplevel(self.root); win.title(S("add_payment")); win.geometry("500x450"); win.configure(bg=self.THEME["bg"])
        fmain = tk.Frame(win, bg=self.THEME["bg"]); fmain.pack(fill="both",expand=True,padx=20,pady=10)
        self.label(fmain, S("student_name")+" *", bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        sv = tk.StringVar(); scb = ttk.Combobox(fmain, textvariable=sv, font=("Segoe UI",10), state="readonly"); scb.pack(fill="x", pady=3)
        conn = get_db(); c = conn.cursor()
        c.execute("SELECT id, name FROM students WHERE status='Active'"); students = c.fetchall(); conn.close()
        scb["values"] = [f"{r[0]}:{r[1]}" for r in students]
        self.label(fmain, S("course"), bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        cv = tk.StringVar(); ccb = ttk.Combobox(fmain, textvariable=cv, font=("Segoe UI",10), state="readonly"); ccb.pack(fill="x", pady=3)
        self.label(fmain, S("amount")+" * (Rs.)", bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        av = tk.StringVar(); ae = self.entry(fmain, textvariable=av); ae.pack(fill="x", pady=3)
        self.label(fmain, S("method"), bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        mv = tk.StringVar(value="Cash"); mcb = ttk.Combobox(fmain, textvariable=mv, values=PAYMENT_METHODS, font=("Segoe UI",10), state="readonly"); mcb.pack(fill="x", pady=3)
        self.label(fmain, S("notes"), bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        nv = tk.StringVar(); ne = self.entry(fmain, textvariable=nv); ne.pack(fill="x", pady=3)
        def update_courses(*args):
            s_val = sv.get()
            if s_val and ":" in s_val:
                sid = int(s_val.split(":")[0])
                conn = get_db(); c = conn.cursor()
                c.execute("SELECT sc.course_id, c.name FROM student_courses sc JOIN courses c ON sc.course_id=c.id WHERE sc.student_id=? AND sc.status='Active'", (sid,))
                scs = c.fetchall(); conn.close()
                ccb["values"] = [f"{r[0]}:{r[1]}" for r in scs]
            else: ccb["values"] = []
        sv.trace("w", update_courses)
        def save():
            try:
                s_val = sv.get()
                if not s_val: messagebox.showwarning(S("warning"), S("select_student"), parent=win); return
                sid = int(s_val.split(":")[0])
                c_val = cv.get(); cid = int(c_val.split(":")[0]) if c_val else None
                amt = float(av.get() or 0)
                if amt <= 0: messagebox.showwarning(S("warning"), S("enter_valid_amount"), parent=win); return
                method = mv.get(); notes = nv.get().strip(); inv = make_id("PAY")
                conn = get_db(); c = conn.cursor()
                c.execute("SELECT COALESCE(SUM(balance),0) FROM student_courses WHERE student_id=? AND (course_id=? OR ? IS NULL) AND status='Active'", (sid, cid, cid))
                current_balance = c.fetchone()[0]
                balance_after = max(0, current_balance - amt)
                c.execute("INSERT INTO payments(student_id,course_id,amount,date,method,notes,balance_before,balance_after,invoice_no) VALUES(?,?,?,?,?,?,?,?,?)",
                          (sid, cid, amt, datetime.date.today().isoformat(), method, notes, current_balance, balance_after, inv))
                if cid:
                    c.execute("SELECT COALESCE(SUM(deposit),0), COALESCE(SUM(total_fee),0) FROM student_courses WHERE student_id=? AND course_id=? AND status='Active'", (sid, cid))
                    dep, tfee = c.fetchone()
                    new_dep = dep + amt; new_bal = max(0, tfee - new_dep)
                    c.execute("UPDATE student_courses SET deposit=?, balance=? WHERE student_id=? AND course_id=? AND status='Active'", (new_dep, new_bal, sid, cid))
                conn.commit(); conn.close()
                self.audit("Recorded payment", f"Student {sid}, Amount {amt}, Invoice {inv}")
                messagebox.showinfo(S("success"), f"{S('payment_recorded')}\n{S('invoice_no')}: {inv}", parent=win)
                win.destroy(); self.show_payments()
            except Exception as ex: messagebox.showerror(S("error"), str(ex), parent=win)
        bf = tk.Frame(win, bg=self.THEME["bg"]); bf.pack(fill="x",padx=20,pady=10)
        self.button(bf, S("save"), save, font=("Segoe UI",11,"bold"), bg="#27ae60").pack(side="right",padx=5,ipadx=20,ipady=5)
        self.button(bf, S("cancel"), win.destroy, bg="#e74c3c").pack(side="right",padx=5,ipadx=20,ipady=5)

    # --- BILLING ---
    def show_billing(self):
        self.clear(); self.root.configure(bg=self.THEME["bg"]); self.sidebar("billing"); m = self.main_area()
        S = self.tr
        h = self.header(m, S("billing"))
        self.button(h, "+ "+S("generate_invoice"), self._billing_form, bg="#27ae60", font=("Segoe UI",10,"bold")).pack(side="right",padx=10,pady=8,ipadx=10)
        conn = get_db(); c = conn.cursor()
        c.execute("""SELECT b.id, b.invoice_no, s.name, b.date, b.total, b.paid, b.due, b.method
            FROM billing b LEFT JOIN students s ON b.student_id=s.id ORDER BY b.date DESC LIMIT 200""")
        rows = c.fetchall(); conn.close()
        ef = tk.Frame(m, bg=self.THEME["bg"]); ef.pack(fill="both",expand=True,padx=20,pady=10)
        if rows:
            tree, vsb, hsb = self.tree(ef, ("ID",S("invoice_no"),S("student_name"),S("date"),S("total"),S("paid"),S("due"),S("method")), rows)
            tree.pack(side="left",fill="both",expand=True); vsb.pack(side="right",fill="y"); hsb.pack(side="bottom",fill="x")
        else: self._empty_state(ef, S("no_billing_records"))
        bf = tk.Frame(m, bg=self.THEME["bg"]); bf.pack(fill="x",padx=20,pady=5)
        def print_inv():
            sel = tree.selection()
            if sel: self._print_invoice(int(tree.item(sel[0],"values")[0]))
        self.button(bf, S("print"), print_inv).pack(side="left",padx=5,ipadx=10)
        self.button(bf, S("refresh"), self.show_billing).pack(side="right",padx=5,ipadx=10)

    def _billing_form(self):
        S = self.tr
        win = tk.Toplevel(self.root); win.title(S("generate_invoice")); win.geometry("550x500"); win.configure(bg=self.THEME["bg"])
        logo_lbl = _try_load_logo(win, 48, self.THEME["bg"])
        if logo_lbl: logo_lbl.pack(pady=(10,0))
        fmain = tk.Frame(win, bg=self.THEME["bg"]); fmain.pack(fill="both",expand=True,padx=20,pady=10)
        self.label(fmain, S("student_name")+" *", bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        sv = tk.StringVar(); scb = ttk.Combobox(fmain, textvariable=sv, font=("Segoe UI",10), state="readonly"); scb.pack(fill="x", pady=3)
        conn = get_db(); c = conn.cursor()
        c.execute("SELECT id, name FROM students WHERE status='Active'"); students = c.fetchall(); conn.close()
        scb["values"] = [f"{r[0]}:{r[1]}" for r in students]
        self.label(fmain, S("amount")+" * (Rs.)", bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        av = tk.StringVar(); ae = self.entry(fmain, textvariable=av); ae.pack(fill="x", pady=3)
        self.label(fmain, S("discount")+" (Rs.)", bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        div = tk.StringVar(value="0"); die = self.entry(fmain, textvariable=div); die.pack(fill="x", pady=3)
        self.label(fmain, S("tax")+" (Rs.)", bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        tv = tk.StringVar(value="0"); te = self.entry(fmain, textvariable=tv); te.pack(fill="x", pady=3)
        self.label(fmain, S("paid")+" (Rs.)", bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        pv = tk.StringVar(value="0"); pe = self.entry(fmain, textvariable=pv); pe.pack(fill="x", pady=3)
        self.label(fmain, S("method"), bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        mv = tk.StringVar(value="Cash"); mcb = ttk.Combobox(fmain, textvariable=mv, values=PAYMENT_METHODS, font=("Segoe UI",10), state="readonly"); mcb.pack(fill="x", pady=3)
        self.label(fmain, S("notes"), bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        nv = tk.StringVar(); ne = self.entry(fmain, textvariable=nv); ne.pack(fill="x", pady=3)
        def save():
            try:
                s_val = sv.get()
                if not s_val: messagebox.showwarning(S("warning"), S("select_student"), parent=win); return
                sid = int(s_val.split(":")[0]); inv_no = make_id("INV")
                amt = float(av.get() or 0); discount = float(div.get() or 0); tax = float(tv.get() or 0); paid = float(pv.get() or 0)
                total = amt - discount + tax; due = max(0, total - paid); method = mv.get(); notes = nv.get().strip()
                conn = get_db(); c = conn.cursor()
                c.execute("INSERT INTO billing(invoice_no,student_id,amount,discount,tax,total,paid,due,method,date,notes) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                          (inv_no, sid, amt, discount, tax, total, paid, due, method, datetime.date.today().isoformat(), notes))
                if paid > 0:
                    c.execute("INSERT INTO payments(student_id,amount,date,method,notes,invoice_no) VALUES(?,?,?,?,?,?)",
                              (sid, paid, datetime.date.today().isoformat(), method, f"Payment for {inv_no}", inv_no))
                conn.commit(); conn.close()
                self.audit("Generated invoice", f"Invoice {inv_no}")
                messagebox.showinfo(S("success"), f"{S('invoice')} {inv_no} {S('generated')}", parent=win); win.destroy(); self.show_billing()
            except Exception as ex: messagebox.showerror(S("error"), str(ex), parent=win)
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
                p_name = win32print.GetDefaultPrinter()
                hprinter = win32print.OpenPrinter(p_name)
                try:
                    hjob = win32print.StartDocPrinter(hprinter, 1, (doc_name, None, "RAW"))
                    win32print.StartPagePrinter(hprinter)
                    win32print.WritePrinter(hprinter, text.encode("utf-8"))
                    win32print.EndPagePrinter(hprinter)
                    win32print.EndDocPrinter(hprinter)
                finally:
                    win32print.ClosePrinter(hprinter)
                messagebox.showinfo(S("success"), f"{S('printed_to')} {p_name}")
                return
            except: pass
        try:
            txt_path = os.path.join(tempfile.gettempdir(), f"{doc_name}.txt")
            with open(txt_path, "w", encoding="utf-8") as f: f.write(text)
            os.startfile(txt_path, "print")
            messagebox.showinfo(S("success"), S("invoice_sent_to_print"))
        except Exception as ex: messagebox.showerror(S("error"), str(ex))

    # --- FINANCIAL REPORTS ---
    def show_revenue(self):
        self.clear(); self.root.configure(bg=self.THEME["bg"]); self.sidebar("revenue"); m = self.main_area()
        S = self.tr
        self.header(m, S("revenue")+" "+S("analytics"))
        today = datetime.date.today()
        ms = today.replace(day=1).isoformat(); yr = today.replace(month=1, day=1).isoformat()
        prev_ys = today.replace(year=today.year-1, month=1, day=1).isoformat()
        prev_ye = today.replace(year=today.year-1, month=12, day=31).isoformat()
        conn = get_db(); c = conn.cursor()
        c.execute("SELECT COALESCE(SUM(total),0) FROM billing WHERE date=?", (today.isoformat(),)); dr = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(total),0) FROM billing WHERE date>=?", (ms,)); mr = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(total),0) FROM billing WHERE date>=?", (yr,)); yr_r = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(total),0) FROM billing WHERE date>=? AND date<=?", (prev_ys, prev_ye)); pyr = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(total),0) FROM billing"); lr = c.fetchone()[0]
        conn.close()
        cf = tk.Frame(m, bg=self.THEME["bg"]); cf.pack(fill="x", padx=20, pady=15)
        if lr == 0: self._empty_state(cf, S("no_revenue_recorded"))
        else:
            for i, (l, v) in enumerate([(S("today"), f"Rs. {dr:,.0f}"),(S("this_month"), f"Rs. {mr:,.0f}"),
                (S("this_year"), f"Rs. {yr_r:,.0f}"),(S("prev_year"), f"Rs. {pyr:,.0f}"),(S("lifetime_revenue"), f"Rs. {lr:,.0f}")]):
                self.card(cf, "#27ae60", l, v).grid(row=0, column=i, padx=8, pady=5, sticky="nsew")
                cf.grid_columnconfigure(i, weight=1)

    def show_expenses(self):
        self.clear(); self.root.configure(bg=self.THEME["bg"]); self.sidebar("expense"); m = self.main_area()
        S = self.tr
        h = self.header(m, S("expenses"))
        self.button(h, "+ "+S("add_expense"), self._expense_form, bg="#e74c3c", font=("Segoe UI",10,"bold")).pack(side="right",padx=10,pady=8,ipadx=10)
        conn = get_db(); c = conn.cursor()
        today = datetime.date.today().isoformat(); ms = datetime.date.today().replace(day=1).isoformat()
        c.execute("SELECT COALESCE(SUM(amount),0) FROM expenses WHERE date=?", (today,)); de = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(amount),0) FROM expenses WHERE date>=?", (ms,)); me = c.fetchone()[0]
        c.execute("SELECT COALESCE(SUM(amount),0) FROM expenses"); te = c.fetchone()[0]
        cf = tk.Frame(m, bg=self.THEME["bg"]); cf.pack(fill="x", padx=20, pady=15)
        for i, (l, v, cl) in enumerate([(S("today"),f"Rs. {de:,.0f}","#e74c3c"),(S("this_month"),f"Rs. {me:,.0f}","#c0392b"),(S("total"),f"Rs. {te:,.0f}","#a93226")]):
            self.card(cf, cl, l, v).grid(row=0, column=i, padx=10, pady=5, sticky="nsew")
        cf.grid_columnconfigure(i, weight=1)
        c.execute("SELECT id, category, amount, date, description FROM expenses ORDER BY date DESC LIMIT 200")
        rows = c.fetchall(); conn.close()
        ef = tk.Frame(m, bg=self.THEME["bg"]); ef.pack(fill="both",expand=True,padx=20,pady=10)
        if rows:
            tree, vsb, hsb = self.tree(ef, ("ID",S("category"),S("amount"),S("date"),S("description")), rows)
            tree.pack(side="left",fill="both",expand=True); vsb.pack(side="right",fill="y"); hsb.pack(side="bottom",fill="x")
            bf = tk.Frame(m, bg=self.THEME["bg"]); bf.pack(fill="x",padx=20,pady=5)
            def edit_exp():
                sel = tree.selection()
                if sel: self._expense_form(int(tree.item(sel[0],"values")[0]))
            def del_exp():
                sel = tree.selection()
                if not sel: return
                if messagebox.askyesno(S("confirm"), S("confirm_delete", item="expense")):
                    conn = get_db(); c = conn.cursor()
                    c.execute("DELETE FROM expenses WHERE id=?", (int(tree.item(sel[0],"values")[0]),))
                    conn.commit(); conn.close(); self.audit("Deleted expense"); self.show_expenses()
                    self.button(bf, S("edit_record", item="expense"), edit_exp).pack(side="left",padx=5,ipadx=10)
                    self.button(bf, S("delete_record", item="expense"), del_exp, bg="#e74c3c").pack(side="left",padx=5,ipadx=10)
                    self.button(bf, S("refresh"), self.show_expenses).pack(side="right",padx=5,ipadx=10)
        else: self._empty_state(ef, S("no_expenses_recorded"))

    def _expense_form(self, expense_id=None):
        S = self.tr
        EXPENSE_CATEGORIES = ["Fuel","Salary","Maintenance","Utilities","Office","Rent","Tax","Equipment","Advertising","Insurance","Other"]
        win = tk.Toplevel(self.root); win.title(S("add_expense") if expense_id is None else S("edit_record", item="expense"))
        win.geometry("450x400"); win.configure(bg=self.THEME["bg"])
        fmain = tk.Frame(win, bg=self.THEME["bg"]); fmain.pack(fill="both",expand=True,padx=20,pady=10)
        data = {}
        if expense_id:
            conn = get_db(); c = conn.cursor()
            c.execute("SELECT * FROM expenses WHERE id=?", (expense_id,))
            col_d = [d[0] for d in c.description]; r = c.fetchone(); conn.close()
            if r: data = dict(zip(col_d, r))
        self.label(fmain, S("category")+" *", bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        cv = tk.StringVar(value=data.get("category","Fuel"))
        cb = ttk.Combobox(fmain, textvariable=cv, values=EXPENSE_CATEGORIES, font=("Segoe UI",10), state="readonly"); cb.pack(fill="x", pady=3)
        self.label(fmain, S("amount")+" * (Rs.)", bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        av = tk.StringVar(value=str(data.get("amount",""))); ae = self.entry(fmain, textvariable=av); ae.pack(fill="x", pady=3)
        self.label(fmain, S("date")+" *", bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        dv = tk.StringVar(value=data.get("date", datetime.date.today().isoformat())); de = self.entry(fmain, textvariable=dv); de.pack(fill="x", pady=3)
        self.label(fmain, S("description"), bg=self.THEME["bg"]).pack(anchor="w",pady=(5,0))
        nv = tk.StringVar(value=data.get("description","")); ne = self.entry(fmain, textvariable=nv); ne.pack(fill="x", pady=3)
        def save():
            try:
                cat = cv.get(); amt = float(av.get() or 0); dt = dv.get().strip(); desc = nv.get().strip()
                if amt <= 0: messagebox.showwarning(S("warning"), S("enter_valid_amount"), parent=win); return
                conn = get_db(); c = conn.cursor()
                if expense_id:
                    c.execute("UPDATE expenses SET category=?,amount=?,date=?,description=? WHERE id=?", (cat, amt, dt, desc, expense_id))
                else:
                    c.execute("INSERT INTO expenses(category,amount,date,description) VALUES(?,?,?,?)", (cat, amt, dt, desc))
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
            today = datetime.date.today().isoformat(); ms = datetime.date.today().replace(day=1).isoformat()
            yr = datetime.date.today().replace(month=1, day=1).isoformat()
            c.execute("SELECT COALESCE(SUM(total),0) FROM billing WHERE date=?", (today,)); rd = c.fetchone()[0]
            c.execute("SELECT COALESCE(SUM(amount),0) FROM expenses WHERE date=?", (today,)); ed = c.fetchone()[0]
            c.execute("SELECT COALESCE(SUM(total),0) FROM billing WHERE date>=?", (ms,)); rm = c.fetchone()[0]
            c.execute("SELECT COALESCE(SUM(amount),0) FROM expenses WHERE date>=?", (ms,)); em = c.fetchone()[0]
            c.execute("SELECT COALESCE(SUM(total),0) FROM billing WHERE date>=?", (yr,)); yr_r = c.fetchone()[0]
            c.execute("SELECT COALESCE(SUM(amount),0) FROM expenses WHERE date>=?", (yr,)); yr_e = c.fetchone()[0]
            c.execute("SELECT COALESCE(SUM(total),0) FROM billing"); tr = c.fetchone()[0]
            c.execute("SELECT COALESCE(SUM(amount),0) FROM expenses"); te = c.fetchone()[0]
            conn.close()
            cf = tk.Frame(m, bg=self.THEME["bg"]); cf.pack(fill="x", padx=20, pady=15)
            items = [(S("today"), rd, ed), (S("this_month"), rm, em), (S("this_year"), yr_r, yr_e), (S("lifetime"), tr, te)]
            for i, (period, rev, exp) in enumerate(items):
                pf = tk.LabelFrame(cf, text=period, font=("Segoe UI",10,"bold"), fg=self.THEME["fg"], bg=self.THEME["card"], relief=tk.FLAT, bd=1)
                pf.grid(row=i//2, column=i%2, padx=10, pady=10, sticky="nsew")
                self.label(pf, f"{S('revenue')}: Rs. {rev:,.0f}", fg="#27ae60", bg=self.THEME["card"]).pack(anchor="w", padx=10, pady=3)
                self.label(pf, f"{S('expenses')}: Rs. {exp:,.0f}", fg="#e74c3c", bg=self.THEME["card"]).pack(anchor="w", padx=10, pady=3)
                pft = rev - exp; pc = "#27ae60" if pft >= 0 else "#e74c3c"
                self.label(pf, f"{S('profit')}: Rs. {pft:,.0f}", fg=pc, bg=self.THEME["card"], font=("Segoe UI",11,"bold")).pack(anchor="w", padx=10, pady=3)
                cf.grid_columnconfigure(i%2, weight=1)

        # --- SETTINGS ---
    def show_settings(self):
            S = self.tr
            self.clear(); self.root.configure(bg=self.THEME["bg"]); self.sidebar("settings"); m = self.main_area()
            self.header(m, S("settings"))
            nb = ttk.Notebook(m); nb.pack(fill="both", expand=True, padx=20, pady=10)
            ci = tk.Frame(nb, bg=self.THEME["bg"]); nb.add(ci, text=S("company_info"))
            fields = [("company_name", S("company_name")),("company_address", S("company_address")),
            ("company_phone", S("company_phone")),("company_email", S("company_email")),
            ("company_pan", S("company_pan")),("company_license", S("company_license"))]
            entries = {}
            for i, (key, lbl) in enumerate(fields):
                self.label(ci, lbl, bg=self.THEME["bg"]).grid(row=i, column=0, sticky="w", pady=5, padx=10)
                e = self.entry(ci, width=50); e.grid(row=i, column=1, pady=5, padx=10, sticky="w")
                e.insert(0, self._get_setting(key, ""))
                entries[key] = e
                def save_company():
                    try:
                        conn = get_db(); c = conn.cursor()
                        for key, e in entries.items(): c.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, e.get().strip()))
                        conn.commit(); conn.close(); self.audit("Updated company settings"); messagebox.showinfo(S("success"), S("save")+"d")
                    except Exception as ex: messagebox.showerror(S("error"), str(ex))
                    self.button(ci, S("save"), save_company, font=("Segoe UI",10,"bold"), bg="#27ae60").grid(row=len(fields), column=0, columnspan=2, pady=15, ipadx=20, ipady=5)
                    th = tk.Frame(nb, bg=self.THEME["bg"]); nb.add(th, text=S("theme_label"))
                    self.label(th, S("theme_label"), font=("Segoe UI",12,"bold"), bg=self.THEME["bg"]).pack(pady=20)
                    tf = tk.Frame(th, bg=self.THEME["bg"]); tf.pack()
                    for theme_name in ["dark", "light"]:
                        bg = self.THEME["accent"] if self.theme_name == theme_name else self.THEME["card"]
                        self.button(tf, theme_name.title(), lambda t=theme_name: self._set_theme(t), bg=bg, font=("Segoe UI",12)).pack(side="left", padx=10, ipadx=20, ipady=8)
                        lg = tk.Frame(nb, bg=self.THEME["bg"]); nb.add(lg, text=S("language"))
                        self.label(lg, S("current_language")+f": {self.lang.lang.upper()}", font=("Segoe UI",12,"bold"), bg=self.THEME["bg"]).pack(pady=20)
                        lf2 = tk.Frame(lg, bg=self.THEME["bg"]); lf2.pack()
                        for lang_code, lang_name in [("en",S("english")),("np",S("nepali"))]:
                            bg = self.THEME["accent"] if self.lang.lang == lang_code else self.THEME["card"]
                            self.button(lf2, lang_name, lambda l=lang_code: self._switch_lang(l), bg=bg, font=("Segoe UI",12)).pack(side="left", padx=10, ipadx=20, ipady=8)
                            pr = tk.Frame(nb, bg=self.THEME["bg"]); nb.add(pr, text=S("printer_settings"))
                            self.label(pr, S("printer_type"), bg=self.THEME["bg"]).pack(pady=(20,5))
                            pv = tk.StringVar(value=self._get_setting("printer_type", "A4"))
                            ttk.Combobox(pr, textvariable=pv, values=["A4","Thermal 80mm","Thermal 58mm","USB","Network"], font=("Segoe UI",10), state="readonly").pack(pady=5)
                            def save_printer(): self._set_setting("printer_type", pv.get()); self.audit("Updated printer settings"); messagebox.showinfo(S("success"), S("save")+"d")
                            self.button(pr, S("save"), save_printer, bg="#27ae60", font=("Segoe UI",10,"bold")).pack(pady=10, ipadx=20, ipady=5)
                            self.label(pr, S("receipt_footer"), bg=self.THEME["bg"]).pack(pady=(15,5))
                            rf_v = tk.StringVar(value=self._get_setting("receipt_footer", "Thank you for choosing us"))
                            rf_e = self.entry(pr, textvariable=rf_v, width=60); rf_e.pack(pady=5)
                            def save_footer(): self._set_setting("receipt_footer", rf_v.get()); messagebox.showinfo(S("success"), S("save")+"d")
                            self.button(pr, S("save")+" "+S("receipt_footer"), save_footer, bg="#27ae60").pack(pady=5, ipadx=10)

    def _set_theme(self, theme_name):
            self.theme_name = theme_name; self.THEME = THEMES[self.theme_name]
            self._set_setting("theme", theme_name); self.show_settings()

        # --- CERTIFICATES ---
    def show_certificates(self):
            self.clear(); self.root.configure(bg=self.THEME["bg"]); self.sidebar("certificate"); m = self.main_area()
            S = self.tr
            h = self.header(m, S("certificates"))
            self.button(h, "+ "+S("issue_certificate"), self._cert_form, bg="#27ae60", font=("Segoe UI",10,"bold")).pack(side="right",padx=10,pady=8,ipadx=10)
            conn = get_db(); c = conn.cursor()
            c.execute("""SELECT c.id, s.name, c.type, c.issue_date, c.cert_no FROM certificates c LEFT JOIN students s ON c.student_id=s.id ORDER BY c.id DESC""")
            rows = c.fetchall(); conn.close()
            ef = tk.Frame(m, bg=self.THEME["bg"]); ef.pack(fill="both",expand=True,padx=20,pady=10)
            if rows:
                tree, vsb, hsb = self.tree(ef, ("ID",S("student_name"),S("type"),S("issue_date"),S("cert_no")), rows)
                tree.pack(side="left",fill="both",expand=True); vsb.pack(side="right",fill="y"); hsb.pack(side="bottom",fill="x")
            else: self._empty_state(ef, S("no_certificates"))
            bf = tk.Frame(m, bg=self.THEME["bg"]); bf.pack(fill="x",padx=20,pady=5)
            def print_cert():
                sel = tree.selection()
                if sel: self._print_certificate(int(tree.item(sel[0],"values")[0]))
                self.button(bf, S("print"), print_cert).pack(side="left",padx=5,ipadx=10)
                self.button(bf, S("refresh"), self.show_certificates).pack(side="right",padx=5,ipadx=10)

    def _cert_form(self):
            S = self.tr
            win = tk.Toplevel(self.root); win.title(S("issue_certificate")); win.geometry("450x350"); win.configure(bg=self.THEME["bg"])
            self.label(win, S("student_name")+" *", bg=self.THEME["bg"]).pack(pady=(15,5))
            sv = tk.StringVar(); scb = ttk.Combobox(win, textvariable=sv, font=("Segoe UI",10), state="readonly"); scb.pack(pady=5, padx=20, fill="x")
            conn = get_db(); c = conn.cursor()
            c.execute("SELECT id, name FROM students WHERE status='Active'"); stds = c.fetchall(); conn.close()
            scb["values"] = [f"{r[0]}:{r[1]}" for r in stds]
            self.label(win, S("type"), bg=self.THEME["bg"]).pack(pady=(10,5))
            tv = tk.StringVar(value="Training Completion")
            ttc = ttk.Combobox(win, textvariable=tv, values=["Training Completion","Payment Receipt","Admission Form","Driving Progress","Character Certificate"], font=("Segoe UI",10), state="readonly")
            ttc.pack(pady=5, padx=20, fill="x")
            def save():
                try:
                    s_val = sv.get()
                    if not s_val: messagebox.showwarning(S("warning"), S("select_student"), parent=win); return
                    sid = int(s_val.split(":")[0]); cn = f"CERT{datetime.datetime.now().strftime('%y%m%d%H%M%S')}"
                    conn = get_db(); c = conn.cursor()
                    c.execute("INSERT INTO certificates(student_id,type,issue_date,cert_no) VALUES(?,?,?,?)",(sid, tv.get(), datetime.date.today().isoformat(), cn))
                    conn.commit(); conn.close()
                    self.audit("Issued certificate", f"Cert {cn}")
                    messagebox.showinfo(S("success"), f"{S('certificate')} {cn} {S('issued')}", parent=win); win.destroy(); self.show_certificates()
                except Exception as ex: messagebox.showerror(S("error"), str(ex), parent=win)
                bf = tk.Frame(win, bg=self.THEME["bg"]); bf.pack(fill="x", padx=20, pady=15)
                self.button(bf, S("issue_certificate"), save, font=("Segoe UI",11,"bold"), bg="#27ae60").pack(side="right", padx=5, ipadx=20, ipady=5)
                self.button(bf, S("cancel"), win.destroy, bg="#e74c3c").pack(side="right", padx=5, ipadx=20, ipady=5)

    def _print_certificate(self, cert_id):
            S = self.tr
            try:
                conn = get_db(); c = conn.cursor()
                c.execute("""SELECT c.*, s.name as sname, s.admission_no, s.license_category
                FROM certificates c LEFT JOIN students s ON c.student_id=s.id WHERE c.id=?""", (cert_id,))
                cols = [d[0] for d in c.description]; r = c.fetchone(); conn.close()
                if not r: messagebox.showerror(S("error"), S("no_records")); return
                cert = dict(zip(cols, r))
                company = self._get_setting("company_name", "Namaste Buddha Motor Driving Center")
                addr = self._get_setting("company_address", "Kathmandu, Nepal")
                lines = ["=" * 60,"",f"{company:^60}",f"{addr:^60}","=" * 60,"",f"{'CERTIFICATE OF COMPLETION':^60}","","-" * 60,
                f"Certificate No: {cert['cert_no']}",f"Date: {cert['issue_date']}",f"Type: {cert['type']}","",
                "This is to certify that","",f"{cert['sname']:^60}","",
                f"Admission No: {cert['admission_no']}",f"License Category: {cert.get('license_category','N/A')}","",
                "has successfully completed the program","at "+company+".","","-" * 60,"",
                f"{'Authorized Signature':^60}","","=" * 60]
                text = "\n                                                                            ".join(lines)
                self._send_to_printer(text, f"certificate_{cert['cert_no']}")
                self.audit("Printed certificate", cert['cert_no'])
            except Exception as ex: messagebox.showerror(S("error"), str(ex))

        # --- GENERIC CRUD PAGES ---
    def show_instructors(self):
            self._crud_simple("instructor","instructors",("ID",self.tr("name"),self.tr("phone"),self.tr("salary"),self.tr("status")),
            [("name","Full Name",1),("license_no","License #",0),("phone","Phone",1),("salary","Salary",0),("email","Email",0),("address","Address",0)])

    def show_vehicles(self):
            self._crud_simple("vehicle","vehicles",("ID","Reg#","Type","Model","Status","Insurance"),
            [("reg_no","Registration #",1),("type","Type (Bike/Scooter/Car/Jeep/Bus/Truck)",1),("model","Model",0),
            ("insurance_date","Insurance Date",0),("fitness_date","Fitness Date",0),("notes","Notes",0)])

    def show_inventory(self):
            self._crud_simple("inventory","inventory",("ID","Item","Category","Qty","Price","Supplier"),
            [("item","Item Name",1),("category","Category",0),("quantity","Quantity",0),("unit_price","Unit Price",0),("supplier","Supplier",0),("min_stock","Min Stock",0)])

    def show_employees(self):
            self._crud_simple("employees","employees",("ID","Name","Role","Phone","Salary","Status"),
            [("name","Full Name",1),("role","Role",0),("phone","Phone",0),("salary","Salary",0)])

    def _crud_simple(self, module, table, cols, fields):
            S = self.tr
            self.clear(); self.root.configure(bg=self.THEME["bg"]); self.sidebar(module); m = self.main_area()
            title_map = {"instructor":S("instructors"),"vehicle":S("vehicles"),"inventory":S("inventory"),"employee":S("employees"),"employees":S("employees"),"instructors":S("instructors")}
            title = title_map.get(module, module.title())
            h = self.header(m, title)
            pk = "id"
            self.button(h, "+ "+S("add_record", item=module.title()), lambda: self._crud_form_simple(title, table, cols, fields, pk, None, module), bg="#27ae60", font=("Segoe UI",10,"bold")).pack(side="right",padx=10,pady=8,ipadx=10)
            conn = get_db(); c = conn.cursor()
            c.execute(f"SELECT * FROM {table} ORDER BY id DESC")
            raw = c.fetchall(); col_names = [d[0] for d in c.description]; conn.close()
            display_cols = list(cols)
            rows = []
            for r in raw:
                rd = dict(zip(col_names, r))
                rv = [str(rd.get(c_name.lower(), rd.get(c_name, ""))) or "" for c_name in display_cols]
                rows.append(tuple(rv))
                ef = tk.Frame(m, bg=self.THEME["bg"]); ef.pack(fill="both",expand=True,padx=20,pady=10)
                tree, vsb, hsb = self.tree(ef, display_cols, rows)
                tree.pack(side="left",fill="both",expand=True); vsb.pack(side="right",fill="y"); hsb.pack(side="bottom",fill="x")
                bf = tk.Frame(m, bg=self.THEME["bg"]); bf.pack(fill="x",padx=20,pady=5)
                def edit():
                    sel = tree.selection()
                    if sel: self._crud_form_simple(title, table, cols, fields, pk, int(tree.item(sel[0],"values")[0]), module)
                    def delete():
                        sel = tree.selection()
                        if not sel: return
                        vals = tree.item(sel[0],"values")
                        if messagebox.askyesno(S("confirm"), S("confirm_delete", item=module.title())):
                            try:
                                conn = get_db(); c = conn.cursor()
                                c.execute(f"DELETE FROM {table} WHERE {pk}=?", (int(vals[0]),))
                                conn.commit(); conn.close()
                                self.audit(f"Deleted {module}", vals[1] if len(vals)>1 else "")
                                self._crud_simple(module, table, cols, fields)
                            except Exception as ex: messagebox.showerror(S("error"), str(ex))
                            self.button(bf, S("edit_record", item=module.title()), edit).pack(side="left",padx=5,ipadx=10)
                            self.button(bf, S("delete_record", item=module.title()), delete, bg="#e74c3c").pack(side="left",padx=5,ipadx=10)
                            self.button(bf, S("refresh"), lambda: self._crud_simple(module, table, cols, fields)).pack(side="right",padx=5,ipadx=10)

    def _crud_form_simple(self, title, table, cols, fields, id_field, row_id, module):
            S = self.tr
            win = tk.Toplevel(self.root); win.title(S("edit_record", item=module.title()) if row_id else S("add_record", item=module.title()))
            win.geometry("500x500"); win.configure(bg=self.THEME["bg"])
            data = {}
            if row_id:
                try:
                    conn = get_db(); c = conn.cursor()
                    c.execute(f"SELECT * FROM {table} WHERE {id_field}=?", (row_id,))
                    col_d = [d[0] for d in c.description]; r = c.fetchone(); conn.close()
                    if r: data = dict(zip(col_d, r))
                except: pass
                fmain = tk.Frame(win, bg=self.THEME["bg"]); fmain.pack(fill="both",expand=True,padx=20,pady=10)
                canvas = tk.Canvas(fmain, bg=self.THEME["bg"], highlightthickness=0)
                sb = tk.Scrollbar(fmain, orient="vertical", command=canvas.yview)
                sf = tk.Frame(canvas, bg=self.THEME["bg"])
                sf.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
                canvas.create_window((0,0), window=sf, anchor="nw"); canvas.configure(yscrollcommand=sb.set)
                entries = {}
                for i, (key, lbl, req) in enumerate(fields):
                    self.label(sf, lbl+(" *" if req else ""), bg=self.THEME["bg"]).grid(row=i,column=0,sticky="w",pady=4)
                    e = self.entry(sf); e.grid(row=i,column=1,sticky="ew",pady=4,padx=5)
                    if key in data: e.insert(0, str(data[key] or ""))
                    entries[key] = e
                    sf.grid_columnconfigure(1, weight=1)
                    canvas.pack(side="left", fill="both", expand=True); sb.pack(side="right", fill="y")
                    def save():
                        try:
                            conn = get_db(); c = conn.cursor()
                            vals = {k: entries[k].get().strip() for k in entries}
                            if row_id:
                                sets = ",".join([f"{k}=?" for k in vals])
                                c.execute(f"UPDATE {table} SET {sets} WHERE {id_field}=?", tuple(vals.values()) + (row_id,))
                            else:
                                c.execute(f"INSERT INTO {table}({','.join(vals.keys())}) VALUES({','.join(['?']*len(vals))})", list(vals.values()))
                                conn.commit(); conn.close()
                                self.audit(f"{'Updated' if row_id else 'Created'} {module}"); win.destroy(); self._crud_simple(module, table, cols, fields)
                        except Exception as ex: messagebox.showerror(S("error"), str(ex), parent=win)
                        bf = tk.Frame(win, bg=self.THEME["bg"]); bf.pack(fill="x",padx=20,pady=10)
                        self.button(bf, S("save"), save, font=("Segoe UI",11,"bold"), bg="#27ae60").pack(side="right",padx=5,ipadx=20,ipady=5)
                        self.button(bf, S("cancel"), win.destroy, bg="#e74c3c").pack(side="right",padx=5,ipadx=20,ipady=5)

        # --- SCHEDULING ---
    def show_scheduling(self):
            self.clear(); self.root.configure(bg=self.THEME["bg"]); self.sidebar("scheduling"); m = self.main_area()
            S = self.tr
            h = self.header(m, S("scheduling"))
            self.button(h, "+ "+S("add_record", item=S("schedule")), lambda: self._schedule_form(None), bg="#27ae60", font=("Segoe UI",10,"bold")).pack(side="right",padx=10,pady=8,ipadx=10)
            conn = get_db(); c = conn.cursor()
            c.execute("""SELECT s.id, st.name, i.name, v.reg_no, s.date, s.time, s.type, s.status
            FROM scheduling s LEFT JOIN students st ON s.student_id=st.id
            LEFT JOIN instructors i ON s.instructor_id=i.id LEFT JOIN vehicles v ON s.vehicle_id=v.id ORDER BY s.date DESC""")
            rows = c.fetchall(); conn.close()
            ef = tk.Frame(m, bg=self.THEME["bg"]); ef.pack(fill="both",expand=True,padx=20,pady=10)
            if rows:
                tree, vsb, hsb = self.tree(ef, ("ID",S("student_name"),S("instructor"),"Vehicle","Date","Time","Type","Status"), rows)
                tree.pack(side="left",fill="both",expand=True); vsb.pack(side="right",fill="y"); hsb.pack(side="bottom",fill="x")
            else: self._empty_state(ef, S("no_schedules"))

    def _schedule_form(self, sid):
            S = self.tr
            win = tk.Toplevel(self.root); win.title(S("schedule")); win.geometry("500x400"); win.configure(bg=self.THEME["bg"])
            data = {}
            if sid:
                try:
                    conn = get_db(); c = conn.cursor()
                    c.execute("SELECT * FROM scheduling WHERE id=?", (sid,))
                    cols=[d[0] for d in c.description]; r=c.fetchone(); conn.close()
                    if r: data=dict(zip(cols, r))
                except: pass
                fmain = tk.Frame(win, bg=self.THEME["bg"]); fmain.pack(fill="both",expand=True,padx=20)
                conn = get_db(); c = conn.cursor()
                c.execute("SELECT id,name FROM students WHERE status='Active'"); stds=c.fetchall()
                c.execute("SELECT id,name FROM instructors WHERE status='Active'"); instrs=c.fetchall()
                c.execute("SELECT id,reg_no FROM vehicles WHERE status='Available'"); vehs=c.fetchall(); conn.close()
                vars_d = {}
                for i, (lbl, items, key) in enumerate([("Student", stds, "student_id"),("Instructor", instrs, "instructor_id"),("Vehicle", vehs, "vehicle_id")]):
                    self.label(fmain, lbl, bg=self.THEME["bg"]).grid(row=i, column=0, sticky="w", pady=4)
                    v = tk.StringVar(); cb = ttk.Combobox(fmain, textvariable=v, font=("Segoe UI",10), state="readonly")
                    cb.grid(row=i, column=1, sticky="ew", pady=4, padx=5)
                    cb["values"]=[f"{r[0]}:{r[1]}" for r in items]
                    if data.get(key):
                        for r in items:
                            if r[0]==data[key]: v.set(f"{r[0]}:{r[1]}"); break
                            vars_d[key]=v
                            entries={}
                            for i,(key,lbl) in enumerate([("date","Date (YYYY-MM-DD)"),("time","Time (HH:MM)"),("type","Type")]):
                                self.label(fmain,lbl,bg=self.THEME["bg"]).grid(row=3+i,column=0,sticky="w",pady=4)
                                e=self.entry(fmain); e.grid(row=3+i,column=1,sticky="ew",pady=4,padx=5)
                                if key in data: e.insert(0,str(data[key]))
                    elif key=="date": e.insert(0,datetime.date.today().isoformat())
                    entries[key]=e
                    fmain.grid_columnconfigure(1,weight=1)
                    def save():
                        try:
                            conn=get_db();c=conn.cursor()
                            si=int(vars_d["student_id"].get().split(":")[0]) if vars_d["student_id"].get() else None
                            ii=int(vars_d["instructor_id"].get().split(":")[0]) if vars_d["instructor_id"].get() else None
                            vi=int(vars_d["vehicle_id"].get().split(":")[0]) if vars_d["vehicle_id"].get() else None
                            if sid:
                                c.execute("UPDATE scheduling SET student_id=?,instructor_id=?,vehicle_id=?,date=?,time=?,type=? WHERE id=?",(si,ii,vi,entries["date"].get(),entries["time"].get(),entries["type"].get(),sid))
                            else:
                                c.execute("INSERT INTO scheduling(student_id,instructor_id,vehicle_id,date,time,type) VALUES(?,?,?,?,?,?)",(si,ii,vi,entries["date"].get(),entries["time"].get(),entries["type"].get()))
                                conn.commit();conn.close();self.audit(f"{'Updated' if sid else 'Created'} schedule");win.destroy();self.show_scheduling()
                        except Exception as ex:messagebox.showerror(S("error"),str(ex),parent=win)
                        bf=tk.Frame(win,bg=self.THEME["bg"]);bf.pack(fill="x",padx=20,pady=10)
                        self.button(bf,S("save"),save,font=("Segoe UI",11,"bold"),bg="#27ae60").pack(side="right",padx=5,ipadx=20,ipady=5)
                        self.button(bf,S("cancel"),win.destroy,bg="#e74c3c").pack(side="right",padx=5,ipadx=20,ipady=5)

        # --- LICENSE TESTS ---
    def show_license(self):
            self.clear();self.root.configure(bg=self.THEME["bg"]);self.sidebar("license");m=self.main_area()
            S=self.tr
            h=self.header(m,S("license_tests"))
            self.button(h,"+ "+S("add_record", item=S("test")),self._license_form,bg="#27ae60", font=("Segoe UI",10,"bold")).pack(side="right",padx=10,pady=8,ipadx=10)
            conn=get_db();c=conn.cursor()
            c.execute("SELECT t.id,s.name,t.test_type,t.date,t.result,t.score FROM license_tests t LEFT JOIN students s ON t.student_id=s.id ORDER BY t.date DESC")
            rows=c.fetchall();conn.close()
            ef=tk.Frame(m,bg=self.THEME["bg"]);ef.pack(fill="both",expand=True,padx=20,pady=10)
            if rows:
                tree,vsb,hsb=self.tree(ef,("ID",S("student_name"),"Type","Date","Result","Score"),rows)
                tree.pack(side="left",fill="both",expand=True);vsb.pack(side="right",fill="y");hsb.pack(side="bottom",fill="x")
            else: self._empty_state(ef, S("no_tests_recorded"))

    def _license_form(self):
            S=self.tr
            win=tk.Toplevel(self.root);win.title(S("test"));win.geometry("450x350");win.configure(bg=self.THEME["bg"])
            self.label(win,S("student_name")+" *",bg=self.THEME["bg"]).pack(pady=(10,0))
            sv=tk.StringVar();ttk.Combobox(win,textvariable=sv,font=("Segoe UI",10),state="readonly").pack(pady=5,padx=20,fill="x")
            conn=get_db();c=conn.cursor()
            c.execute("SELECT id,name FROM students WHERE status='Active'");stds=c.fetchall();conn.close()
            win.winfo_children()[-1]["values"]=[f"{r[0]}:{r[1]}" for r in stds]
            entries={}
            for lbl,default in [("Test Type","Written"),("Result","Pending"),("Score","")]:
                self.label(win,lbl,bg=self.THEME["bg"]).pack(pady=(5,0))
                e=self.entry(win);e.pack(pady=3,padx=20,fill="x")
                if default: e.insert(0,default)
                entries[lbl]=e
                def save():
                    try:
                        si=int(sv.get().split(":")[0])
                        conn=get_db();c=conn.cursor()
                        c.execute("INSERT INTO license_tests(student_id,test_type,date,result,score) VALUES(?,?,?,?,?)",(si,entries["Test Type"].get(),datetime.date.today().isoformat(),entries["Result"].get(),float(entries["Score"].get() or 0)))
                        conn.commit();conn.close();self.audit("Added test");win.destroy();self.show_license()
                    except Exception as ex:messagebox.showerror(S("error"),str(ex),parent=win)
                    self.button(win,S("save"),save,font=("Segoe UI",11,"bold"),bg="#27ae60").pack(pady=15,ipadx=20,ipady=5)

        # --- ACCOUNTING ---
    def show_accounting(self):
            self.clear();self.root.configure(bg=self.THEME["bg"]);self.sidebar("accounting");m=self.main_area()
            S=self.tr
            self.header(m,S("accounting"))
            conn=get_db();c=conn.cursor()
            c.execute("SELECT COALESCE(SUM(total),0) FROM billing");ti=c.fetchone()[0]
            c.execute("SELECT COALESCE(SUM(amount),0) FROM expenses");te=c.fetchone()[0]
            conn.close()
            cf=tk.Frame(m,bg=self.THEME["bg"]);cf.pack(fill="x",padx=20,pady=10)
            for l,v,cl in [(S("total_income"),f"Rs. {ti:,.0f}","#27ae60"),(S("total_expenses"),f"Rs. {te:,.0f}","#e74c3c"),(S("net_balance"),f"Rs. {ti-te:,.0f}","#3498db")]:
                self.card(cf,cl,l,v).pack(side="left",padx=10,ipadx=20)

        # --- REPORTS ---
    def show_reports(self):
            self.clear();self.root.configure(bg=self.THEME["bg"]);self.sidebar("reports");m=self.main_area()
            S=self.tr
            self.header(m,S("reports"))
            rtypes=[(S("daily_report"),"daily"),(S("weekly_report"),"weekly"),(S("monthly_report"),"monthly"),
            (S("student_report"),"student"),(S("revenue_report"),"revenue"),(S("expense_report"),"expense"),
            (S("instructor_report"),"instructor"),(S("vehicle_report"),"vehicle"),(S("financial_report"),"financial")]
            cf=tk.Frame(m,bg=self.THEME["bg"]);cf.pack(fill="both",expand=True,padx=20,pady=10)
            for lbl,rt in rtypes:
                self.button(cf,lbl,lambda t=rt: self._gen_report(t),font=("Segoe UI",11),bg=self.THEME["card"],fg=self.THEME["fg"],relief=tk.RAISED,bd=1,width=30,height=2).pack(pady=4)

    def _gen_report(self, rtype):
            try:
                conn=get_db();c=conn.cursor()
                today=datetime.date.today().isoformat()
                wk=(datetime.date.today()-datetime.timedelta(days=7)).isoformat()
                ms=datetime.date.today().replace(day=1).isoformat()
                html='<!DOCTYPE html><html><head><meta charset="utf-8"><style>'
                html+='body{font-family:"Segoe UI",Arial;padding:30px;}h1{color:#0f3460;}h2{color:#e94560;}'
                html+='table{width:100%;border-collapse:collapse;margin:10px 0;}th,td{border:1px solid #ccc;padding:8px;text-align:left;}'
                html+='th{background:#0f3460;color:white;}</style></head><body>'
                html+=f'<h1>Namaste Buddha Motor Driving Center</h1><h2>{rtype.replace("_"," ").title()} Report</h2>'
                html+=f'<p>Generated: {datetime.datetime.now().strftime("%Y-%m-%d %H:%M")}</p><hr>'
                if rtype in ("daily","weekly","monthly"):
                    start=today if rtype=="daily" else (wk if rtype=="weekly" else ms)
                    c.execute("SELECT date,SUM(total),SUM(paid),COUNT(*) FROM billing WHERE date>=? GROUP BY date",(start,))
                    html+="<table><tr><th>Date</th><th>Revenue</th><th>Collected</th><th>Transactions</th></tr>"
                    for r in c.fetchall(): html+=f"<tr><td>{r[0]}</td><td>Rs. {r[1]:,.0f}</td><td>Rs. {r[2]:,.0f}</td><td>{r[3]}</td></tr>"
                    html+="</table>"
                    c.execute("SELECT category,SUM(amount) FROM expenses WHERE date>=? GROUP BY category",(start,))
                    html+="<h3>Expenses</h3><table><tr><th>Category</th><th>Amount</th></tr>"
                    for r in c.fetchall(): html+=f"<tr><td>{r[0]}</td><td>Rs. {r[1]:,.0f}</td></tr>"
                    html+="</table>"
                elif rtype=="student":
                    c.execute("SELECT admission_no,name,phone,license_category,status,progress FROM students")
                    html+="<table><tr><th>Admission#</th><th>Name</th><th>Phone</th><th>Category</th><th>Status</th><th>Progress</th></tr>"
                    for r in c.fetchall(): html+=f"<tr><td>{r[0]}</td><td>{r[1]}</td><td>{r[2]}</td><td>{r[3]}</td><td>{r[4]}</td><td>{r[5]}%</td></tr>"
                    html+="</table>"
                elif rtype=="revenue":
                    c.execute("SELECT b.date,b.invoice_no,s.name,b.total,b.method FROM billing b LEFT JOIN students s ON b.student_id=s.id ORDER BY b.date DESC LIMIT 50")
                    html+="<table><tr><th>Date</th><th>Invoice#</th><th>Student</th><th>Amount</th><th>Method</th></tr>"
                    for r in c.fetchall(): html+=f"<tr><td>{r[0]}</td><td>{r[1]}</td><td>{r[2]}</td><td>Rs. {r[3]:,.0f}</td><td>{r[4]}</td></tr>"
                    html+="</table>"
                elif rtype=="expense":
                    c.execute("SELECT category,amount,date,description FROM expenses ORDER BY date DESC LIMIT 50")
                    html+="<table><tr><th>Category</th><th>Amount</th><th>Date</th><th>Description</th></tr>"
                    for r in c.fetchall(): html+=f"<tr><td>{r[0]}</td><td>Rs. {r[1]:,.0f}</td><td>{r[2]}</td><td>{r[3]}</td></tr>"
                    html+="</table>"
                elif rtype=="instructor":
                    c.execute("SELECT name,license_no,phone,salary,status FROM instructors")
                    html+="<table><tr><th>Name</th><th>License#</th><th>Phone</th><th>Salary</th><th>Status</th></tr>"
                    for r in c.fetchall(): html+=f"<tr><td>{r[0]}</td><td>{r[1]}</td><td>{r[2]}</td><td>Rs. {r[3]:,.0f}</td><td>{r[4]}</td></tr>"
                    html+="</table>"
                elif rtype=="vehicle":
                    c.execute("SELECT reg_no,type,model,status,insurance_date,fitness_date FROM vehicles")
                    html+="<table><tr><th>Reg#</th><th>Type</th><th>Model</th><th>Status</th><th>Insurance</th><th>Fitness</th></tr>"
                    for r in c.fetchall(): html+=f"<tr><td>{r[0]}</td><td>{r[1]}</td><td>{r[2]}</td><td>{r[3]}</td><td>{r[4]}</td><td>{r[5]}</td></tr>"
                    html+="</table>"
                elif rtype=="financial":
                    c.execute("SELECT COALESCE(SUM(total),0) FROM billing");ti=c.fetchone()[0]
                    c.execute("SELECT COALESCE(SUM(amount),0) FROM expenses");te=c.fetchone()[0]
                    html+=f"<h3>Income: Rs. {ti:,.0f}</h3><h3>Expenses: Rs. {te:,.0f}</h3><h3>Net Profit: Rs. {ti-te:,.0f}</h3>"
                    html+="</body></html>"
                    conn.close()
                    p=os.path.join(tempfile.gettempdir(),"report.html")
                    with open(p,"w") as f:f.write(html)
                    webbrowser.open("file://"+p)
                    self.audit(f"Generated {rtype} report")
            except Exception as ex:messagebox.showerror("Error",str(ex))

        # --- SEARCH ---
    def show_search(self):
            self.clear();self.root.configure(bg=self.THEME["bg"]);self.sidebar("search");m=self.main_area()
            S=self.tr
            self.header(m,S("search"))
            sf=tk.Frame(m,bg=self.THEME["bg"]);sf.pack(fill="x",padx=20,pady=10)
            sv=tk.StringVar();e=self.entry(font=("Segoe UI",14),textvariable=sv);e.pack(fill="x",ipady=8);e.focus()
            rf=tk.Frame(m,bg=self.THEME["bg"]);rf.pack(fill="both",expand=True,padx=20,pady=5)
            def do_search(*args):
                for w in rf.winfo_children():w.destroy()
                q=sv.get().strip()
                if len(q)<2:return
                conn=get_db();c=conn.cursor()
                try:
                    c.execute("SELECT id,admission_no,name,phone FROM students WHERE name LIKE ? OR admission_no LIKE ? OR phone LIKE ? LIMIT 10",('%'+q+'%','%'+q+'%','%'+q+'%'))
                    for r in c.fetchall():
                        f=tk.Frame(rf,bg=self.THEME["card"],bd=1,relief=tk.RAISED);f.pack(fill="x",pady=2)
                        self.label(f,f"\U0001F393 Student: {r[2]} ({r[1]})",bg=self.THEME["card"]).pack(fill="x",padx=10,pady=2)
                        self.button(f,S("view_detail"),lambda sid=r[0]: self._student_detail(sid),font=("Segoe UI",8)).pack(padx=10,pady=2)
                        c.execute("SELECT id,invoice_no,date,total FROM billing WHERE invoice_no LIKE ? LIMIT 10",('%'+q+'%',))
                        for r in c.fetchall():
                            f=tk.Frame(rf,bg=self.THEME["card"],bd=1,relief=tk.RAISED);f.pack(fill="x",pady=2)
                            self.label(f,f"\U0001F4B0 Invoice: {r[1]} - Rs. {r[3]:,.0f}",bg=self.THEME["card"]).pack(fill="x",padx=10,pady=2)
                            conn.close()
                except: conn.close()
                sv.trace("w",do_search)

        # --- ABOUT ---
    def show_about(self):
            S=self.tr
            self.clear();self.root.configure(bg=self.THEME["bg"]);self.sidebar("about");m=self.main_area()
            self.header(m,S("about"))
            cf=tk.Frame(m,bg=self.THEME["bg"]);cf.pack(fill="both",expand=True,padx=40,pady=40)
            info=[
            (f"{S('app_title')} {S('version', ver=APP_VERSION)}","#e94560"),(S("footer_text"),"#0f3460"),("",""),
            (S("about_desc"),""),("",""),(S("features")+":",""),
            (f"- {S('students')}",""),(f"- {S('billing')}",""),
            (f"- {S('revenue')}, {S('expenses')} & {S('profit')}",""),
            (f"- {S('instructors')} & {S('vehicles')}",""),
            (f"- {S('scheduling')} & {S('attendance')}",""),
            (f"- {S('license_tests')} & {S('certificates')}",""),
            (f"- {S('inventory')} & {S('employees')}",""),
            (f"- {S('accounting')} & {S('reports')}",""),
            (f"- {S('search')}",""),(f"- {S('backup_restore')}",""),
            (f"- {S('theme_label')}",""),("",""),
            ("Technology: Python, Tkinter, SQLite",""),("Platform: Windows Desktop (x64)",""),("",""),
            ("\u00a9 2026 Namaste Buddha Motor Driving Center.",""),
            ]
            for text,color in info:
                fg=color if color else self.THEME["fg"]
                self.label(cf,text,font=("Segoe UI",11 if text else 8),fg=fg).pack(anchor="w",pady=1)

        # --- BACKUP & RESTORE ---
    def show_backup(self):
            S=self.tr
            self.clear();self.root.configure(bg=self.THEME["bg"]);self.sidebar("backup");m=self.main_area()
            self.header(m,S("backup_restore"))
            cf=tk.Frame(m,bg=self.THEME["bg"]);cf.pack(fill="x",padx=20,pady=30)
            self.label(cf,S("backup_title"),font=("Segoe UI",14,"bold")).pack();self.label(cf,S("backup_desc")).pack(pady=5)
            self.button(cf,S("backup_now"),self.backup,font=("Segoe UI",12,"bold"),bg="#27ae60",width=25,height=2).pack(pady=10)
            self.label(cf,S("restore_title"),font=("Segoe UI",14,"bold")).pack(pady=(20,5));self.label(cf,S("restore_desc")).pack(pady=5)
            def restore():
                fp=filedialog.askopenfilename(title=S("restore_title"),filetypes=[("Database","*.db"),("All Files","*.*")])
                if fp:
                    try:
                        shutil.copy2(fp,DB_PATH);messagebox.showinfo(S("success"),"Database restored");self.show_login()
                    except Exception as ex:messagebox.showerror(S("error"),str(ex))
                    self.button(cf,S("restore_title"),restore,font=("Segoe UI",12,"bold"),bg="#e67e22",width=25,height=2).pack(pady=10)

    def backup(self):
            try:
                bk_dir=os.path.join(os.path.dirname(os.path.abspath(__file__)),"backups")
                os.makedirs(bk_dir,exist_ok=True)
                bk_file=os.path.join(bk_dir,f"erp_backup_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.db")
                if os.path.exists(DB_PATH):
                    shutil.copy2(DB_PATH,bk_file);self.audit("Created backup");messagebox.showinfo("Backup",f"Database backed up to:{bk_file}")
                else:messagebox.showwarning("Backup","Database file not found")
            except Exception as ex:messagebox.showerror("Error",str(ex))

if __name__ == "__main__":
        try:
            root = tk.Tk()
            app = App(root)
            root.mainloop()
        except Exception as ex:
            import traceback, datetime
            log_dir = os.path.join(os.environ.get("APPDATA", os.path.dirname(os.path.abspath(__file__))), "NamasteBuddhaERP")
            os.makedirs(log_dir, exist_ok=True)
            log_path = os.path.join(log_dir, "error.log")
            with open(log_path, "w", encoding="utf-8") as f:
                f.write(f"CRASH at {datetime.datetime.now()}\n")
                f.write(traceback.format_exc())
            try:
                import tkinter.messagebox as mb
                mb.showerror("Application Error", f"Failed to start: {ex}\n\nDetails written to:\n{log_path}")
            except Exception:
                pass
