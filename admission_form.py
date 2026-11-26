"""Digitized admission form using the original scanned form as the template.

The overlay coordinates are in the original image's pixel space (1276 x 1754)
and are scaled for display. Export renders text back onto the original image at
full resolution, so the printed result keeps the official layout.
"""
import datetime
import json
import os
import sys
import secrets
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

from PIL import Image, ImageTk, ImageDraw, ImageFont
import qrcode

from database import DB_PATH, get_db, get_setting
from receipts import receipt_base_url
from money import fmt
from branding import clean_custom_bill_no

APP_DIR = os.path.dirname(DB_PATH)
FORM_DIR = os.path.join(APP_DIR, "admission_forms")
os.makedirs(FORM_DIR, exist_ok=True)

ORIGINAL_W, ORIGINAL_H = 1276, 1754
SCALE = 1.0

# key: (x, y, w, h) in original pixels
FIELD_BOXES = {
    "name": (384, 397, 568, 27),
    "father_name": (406, 460, 545, 28),
    "address": (583, 526, 368, 27),
    "temporary_address": (583, 591, 368, 28),
    "citizenship": (384, 657, 567, 27),
    "dob_y": (496, 714, 171, 27),
    "dob_m": (686, 714, 88, 27),
    "dob_d": (820, 714, 131, 27),
    "email": (406, 760, 545, 27),
    "contact1": (384, 824, 265, 27),
    "contact2": (683, 824, 268, 27),
    "education": (583, 868, 368, 27),
    "blood_group": (583, 933, 368, 27),
    "day": (592, 1255, 153, 25),
    "time1": (945, 1255, 156, 25),
    "time2": (945, 1297, 156, 25),
    "time3": (945, 1337, 156, 25),
    "admission_date": (588, 1440, 326, 30),
    "learner_signature": (70, 1655, 250, 25),
    "trainer_signature": (970, 1655, 240, 25),
}

CHECK_BOXES = {
    "exp_yes": (947, 985, 25, 25),
    "exp_no": (1046, 985, 25, 25),
    "gender_male": (524, 1042, 26, 26),
    "gender_female": (794, 1042, 26, 26),
    "gender_other": (1016, 1042, 26, 26),
    "vehicle_car": (302, 1171, 26, 26),
    "vehicle_motorcycle": (486, 1171, 26, 26),
    "vehicle_scotty": (864, 1171, 26, 26),
    "road_trail": (735, 1297, 25, 25),
    "trail_lessons": (735, 1337, 25, 25),
    "road_lessons": (735, 1378, 25, 25),
}

PHOTO_BOX = (1015, 281, 126, 146)

TEXT_FIELDS = [
    ("name", "Full Name *"),
    ("father_name", "Father Name *"),
    ("address", "Permanent Address"),
    ("temporary_address", "Temporary Address"),
    ("citizenship", "Citizen No."),
    ("email", "Email"),
    ("contact1", "Contact *"),
    ("contact2", "Alternate Contact"),
    ("education", "Education Qualification"),
    ("blood_group", "Blood Group"),
    ("day", "Learning Duration (days)"),
    ("time1", "Learning Time 1"),
    ("time2", "Learning Time 2"),
    ("time3", "Learning Time 3"),
    ("learner_signature", "Learner Signature"),
    ("trainer_signature", "Trainer Signature"),
]

# Office-controlled values are displayed and retained in the form snapshot, but
# are not editable on the scanned learner form. Notes/description are
# deliberately excluded from both storage here and rendered output.
OFFICE_DATA_FIELDS = (
    "package_name", "admission_amount", "discount_amount", "final_amount",
    "advance_amount",
)


def resource_path(name):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    path = os.path.join(base, name)
    if os.path.exists(path):
        return path
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), name)


def _font(size, bold=False):
    candidates = [
        r"C:\Windows\Fonts\seguisb.ttf" if bold else r"C:\Windows\Fonts\segoeui.ttf",
        r"C:\Windows\Fonts\arialbd.ttf" if bold else r"C:\Windows\Fonts\arial.ttf",
    ]
    for candidate in candidates:
        try:
            return ImageFont.truetype(candidate, size)
        except Exception:
            continue
    return ImageFont.load_default()


class AdmissionFormWindow(tk.Toplevel):
    def __init__(self, app, student_id=None):
        super().__init__(app.root)
        self.app = app
        self.student_id = student_id
        self.title("Admission Form — Namaste Buddha")
        self.configure(bg=app.THEME["bg"])
        self.geometry("1400x1050")
        self.minsize(1000, 800)
        try:
            self.state("zoomed")
        except Exception:
            pass
        self.photo_path = ""
        self.issued_by = ""
        self.document_data = {}
        self.entries = {}
        self.check_vars = {}

        self._build()
        if student_id:
            self._load(student_id)

    def _build(self):
        theme = self.app.THEME
        toolbar = tk.Frame(self, bg=theme["card"])
        toolbar.pack(fill="x")
        self.app.label(toolbar, "Admission Form", font=("Segoe UI", 16, "bold"),
                       fg=theme["highlight"], bg=theme["card"]).pack(side="left", padx=16, pady=10)
        self.app.button(toolbar, "Save", self.save, bg="#27ae60",
                        font=("Segoe UI", 10, "bold")).pack(side="right", padx=5, pady=8, ipadx=14)
        self.app.button(toolbar, "Save & Record Payment", self.save_and_record_payment, bg="#16a085",
                        font=("Segoe UI", 10, "bold")).pack(side="right", padx=5, pady=8, ipadx=14)
        self.app.button(toolbar, "Export PNG", self.export_png, bg="#2980b9").pack(side="right", padx=5, pady=8, ipadx=10)
        self.app.button(toolbar, "Export PDF", self.export_pdf, bg="#8e44ad").pack(side="right", padx=5, pady=8, ipadx=10)
        self.app.button(toolbar, "Print", self.print_form, bg="#e67e22").pack(side="right", padx=5, pady=8, ipadx=10)

        zoom_bar = tk.Frame(self, bg=theme["card"])
        zoom_bar.pack(fill="x")
        self.app.label(zoom_bar, "Zoom", font=("Segoe UI", 9, "bold"), bg=theme["card"]).pack(side="left", padx=(16, 4), pady=5)
        for label, value in (("Fit width", "fit"), ("50%", 0.5), ("75%", 0.75), ("100%", 1.0), ("125%", 1.25), ("150%", 1.5)):
            self.app.button(zoom_bar, label, lambda v=value: self.set_zoom(v), font=("Segoe UI", 8)).pack(side="left", padx=3, pady=4, ipadx=8)
        self.zoom_label = self.app.label(zoom_bar, "Fit width", font=("Segoe UI", 9), bg=theme["card"])
        self.zoom_label.pack(side="left", padx=10)

        bill_bar = tk.Frame(self, bg=theme["card"])
        bill_bar.pack(fill="x")
        self.app.label(bill_bar, "CUSTOM BILL NO (OPTIONAL)", font=("Segoe UI", 9, "bold"), bg=theme["card"]).pack(side="left", padx=(16, 6), pady=4)
        self.custom_bill_entry = tk.Entry(bill_bar, font=("Segoe UI", 10), width=28)
        self.custom_bill_entry.pack(side="left", padx=4, pady=4)

        body = tk.Frame(self, bg=theme["bg"])
        body.pack(fill="both", expand=True)
        canvas = tk.Canvas(body, bg=theme["bg"], highlightthickness=0)
        vsb = tk.Scrollbar(body, orient="vertical", command=canvas.yview)
        hsb = tk.Scrollbar(body, orient="horizontal", command=canvas.xview)
        canvas.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        vsb.pack(side="right", fill="y")
        hsb.pack(side="bottom", fill="x")
        canvas.pack(side="left", fill="both", expand=True)
        self.outer_canvas = canvas
        self.vsb = vsb
        self.hsb = hsb

        self.image = Image.open(resource_path("admission form.jpeg")).convert("RGB")
        self.zoom_scale = self._fit_scale(canvas)
        self.photo = None
        self.canvas = tk.Canvas(canvas, bg="white", highlightthickness=0)
        self.window_id = canvas.create_window((0, 0), window=self.canvas, anchor="nw")
        self.image_item = self.canvas.create_image(0, 0, anchor="nw")
        self.check_widgets = {}

        # Text fields
        for key, label in TEXT_FIELDS:
            entry = tk.Entry(self.canvas, font=("Segoe UI", 9), bg="white", fg="#111111",
                             relief="flat", bd=0, highlightthickness=1,
                             highlightbackground="#c8c8c8", highlightcolor="#2980b9")
            self.entries[key] = entry

        # Date of birth Y / M / D
        for key in ("dob_y", "dob_m", "dob_d"):
            entry = tk.Entry(self.canvas, font=("Segoe UI", 9), bg="white", fg="#111111",
                             relief="flat", bd=0, highlightthickness=1,
                             highlightbackground="#c8c8c8", highlightcolor="#2980b9")
            self.entries[key] = entry

        # Admission date default
        if "admission_date" not in self.entries:
            entry = tk.Entry(self.canvas, font=("Segoe UI", 9), bg="white", fg="#111111",
                             relief="flat", bd=0, highlightthickness=1,
                             highlightbackground="#c8c8c8", highlightcolor="#2980b9")
            entry.insert(0, datetime.date.today().isoformat())
            self.entries["admission_date"] = entry

        # Checkboxes
        for key in CHECK_BOXES:
            var = tk.IntVar()
            cb = tk.Checkbutton(self.canvas, variable=var, bg="white", activebackground="white",
                                highlightthickness=0, bd=0, relief="flat")
            self.check_vars[key] = var
            self.check_widgets[key] = cb

        # Photo box
        self.photo_btn = tk.Button(self.canvas, text="Photo\n(browse)", font=("Segoe UI", 8),
                                   bg="#f4f4f4", relief="ridge", command=self.browse_photo)
        self.photo_preview = None

        for widget in (canvas, self.canvas, *list(self.entries.values()), *list(self.check_widgets.values()), self.photo_btn):
            widget.bind("<MouseWheel>", self._wheel, add="+")
            widget.bind("<Button-4>", self._wheel_up)
            widget.bind("<Button-5>", self._wheel_down)
        self.render(self.zoom_scale)

    def _fit_scale(self, canvas):
        try:
            canvas.update_idletasks()
            width = canvas.winfo_width()
        except Exception:
            width = 0
        if not width or width < 200:
            width = 1200
        return max(0.35, min(1.0, (width - 32) / ORIGINAL_W))

    def _wheel(self, event):
        if getattr(event, "state", 0) & 0x0001:
            self.outer_canvas.xview_scroll(int(-1 * (event.delta / 120)), "units")
        else:
            self.outer_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
        return "break"

    def _wheel_up(self, event):
        self.outer_canvas.yview_scroll(-3, "units")
        return "break"

    def _wheel_down(self, event):
        self.outer_canvas.yview_scroll(3, "units")
        return "break"

    def set_zoom(self, value):
        if value == "fit":
            self.zoom_scale = self._fit_scale(self.outer_canvas)
            self.zoom_label.configure(text="Fit width")
        else:
            self.zoom_scale = float(value)
            self.zoom_label.configure(text=f"{int(self.zoom_scale * 100)}% full size")
        self.render(self.zoom_scale)

    def render(self, scale):
        self.zoom_scale = scale
        width = max(120, int(ORIGINAL_W * scale))
        height = max(120, int(ORIGINAL_H * scale))
        self.display = self.image.resize((width, height), Image.LANCZOS)
        self.photo = ImageTk.PhotoImage(self.display)
        self.canvas.itemconfig(self.image_item, image=self.photo)
        self.canvas.configure(width=width, height=height, scrollregion=(0, 0, width, height))
        for key, entry in self.entries.items():
            x, y, w, h = FIELD_BOXES[key]
            entry.place(x=int(x * scale), y=int(y * scale), width=int(w * scale), height=max(14, int(h * scale)))
        for key, cb in self.check_widgets.items():
            x, y, w, h = CHECK_BOXES[key]
            cb.place(x=int(x * scale), y=int(y * scale), width=int(w * scale), height=int(h * scale))
        x, y, w, h = PHOTO_BOX
        self.photo_btn.place(x=int(x * scale), y=int(y * scale), width=int(w * scale), height=int(h * scale))
        self.outer_canvas.update_idletasks()
        self.outer_canvas.configure(scrollregion=self.outer_canvas.bbox(self.window_id) or (0, 0, width, height))

    def browse_photo(self):
        path = filedialog.askopenfilename(
            title="Select student photo",
            filetypes=[("Images", "*.png *.jpg *.jpeg *.bmp *.gif")],
        )
        if not path:
            return
        self.photo_path = path
        try:
            img = Image.open(path).convert("RGB")
            img.thumbnail((int(PHOTO_BOX[2] * SCALE), int(PHOTO_BOX[3] * SCALE)))
            self.photo_preview = ImageTk.PhotoImage(img)
            self.photo_btn.configure(image=self.photo_preview, text="", compound="center")
        except Exception as exc:
            messagebox.showerror("Photo", str(exc), parent=self)

    def _values(self):
        data = {key: entry.get().strip() for key, entry in self.entries.items()}
        for key, var in self.check_vars.items():
            data[key] = bool(var.get())
        data["photo_path"] = self.photo_path
        dob = "-".join(part for part in (data.get("dob_y"), data.get("dob_m"), data.get("dob_d")) if part)
        data["dob"] = dob
        data["contact"] = data.get("contact1", "")
        data["admission_date"] = data.get("admission_date") or datetime.date.today().isoformat()
        document_data = getattr(self, "document_data", {}) or {}
        for key in OFFICE_DATA_FIELDS:
            if key not in data and key in document_data:
                data[key] = document_data[key]
        if hasattr(self, "custom_bill_entry"):
            custom_bill_no = self.custom_bill_entry.get()
        else:
            custom_bill_no = document_data.get("custom_bill_no", "")
        data["custom_bill_no"] = clean_custom_bill_no(custom_bill_no)
        return data

    def _load(self, student_id):
        conn = get_db()
        try:
            row = conn.execute("SELECT * FROM students WHERE id=?", (student_id,)).fetchone()
            form = conn.execute(
                "SELECT * FROM admission_forms WHERE student_id=? ORDER BY id DESC LIMIT 1",
                (student_id,),
            ).fetchone()
        finally:
            conn.close()
        if not row:
            messagebox.showerror("Admission Form", "Student not found.", parent=self)
            return
        student = dict(row)
        data = json.loads(form["data_json"]) if form and form["data_json"] else {}
        self.issued_by = str(
            (form["issued_by"] if form else "")
            or student.get("issued_by")
            or data.get("issued_by")
            or get_setting("company_name", "Namaste Buddha Driving Training Center")
        )
        mapping = {
            "name": student.get("name"), "father_name": student.get("father_name"),
            "address": student.get("address"), "temporary_address": student.get("temporary_address"),
            "citizenship": student.get("citizenship"), "email": student.get("email"),
            "contact1": student.get("phone"), "education": data.get("education"),
            "blood_group": student.get("blood_group"), "admission_date": student.get("admission_date"),
        }
        for key, value in mapping.items():
            if key in self.entries and value:
                self.entries[key].delete(0, "end")
                self.entries[key].insert(0, str(value))
        for key in ("day", "time1", "time2", "time3", "contact2", "learner_signature", "trainer_signature"):
            if key in self.entries and data.get(key):
                self.entries[key].delete(0, "end")
                self.entries[key].insert(0, str(data[key]))
        dob = student.get("dob") or ""
        parts = dob.replace("/", "-").split("-")
        if len(parts) == 3:
            for key, value in zip(("dob_y", "dob_m", "dob_d"), parts):
                self.entries[key].delete(0, "end")
                self.entries[key].insert(0, value)
        for key, var in self.check_vars.items():
            var.set(1 if data.get(key) else 0)
        self.document_data = {}
        for key in OFFICE_DATA_FIELDS:
            value = student.get(key)
            if value is None or value == "":
                value = data.get(key)
            if value is not None:
                self.document_data[key] = value
        custom_bill_no = student.get("custom_bill_no")
        if custom_bill_no is None or custom_bill_no == "":
            custom_bill_no = data.get("custom_bill_no")
        self.document_data["custom_bill_no"] = clean_custom_bill_no(custom_bill_no)
        if hasattr(self, "custom_bill_entry"):
            self.custom_bill_entry.delete(0, "end")
            if self.document_data["custom_bill_no"]:
                self.custom_bill_entry.insert(0, self.document_data["custom_bill_no"])
        self.photo_path = student.get("photo_path") or data.get("photo_path") or ""
        if self.photo_path and os.path.exists(self.photo_path):
            try:
                img = Image.open(self.photo_path).convert("RGB")
                img.thumbnail((int(PHOTO_BOX[2] * SCALE), int(PHOTO_BOX[3] * SCALE)))
                self.photo_preview = ImageTk.PhotoImage(img)
                self.photo_btn.configure(image=self.photo_preview, text="", compound="center")
            except Exception:
                pass

    def save_and_record_payment(self):
        """Save the admission form, then open the payment form for this student."""
        if self.save(then_payment=True):
            try:
                self.app._payment_form(student_id=self.student_id)
            except Exception as exc:
                messagebox.showerror("Payment", str(exc), parent=self)

    def save(self, then_payment=False):
        data = self._values()
        if not data.get("name"):
            messagebox.showwarning("Required", "Full name is required.", parent=self)
            return False
        if not data.get("father_name"):
            messagebox.showwarning("Required", "Father name is required.", parent=self)
            return False
        if not data.get("contact1"):
            messagebox.showwarning("Required", "Contact number is required.", parent=self)
            return False
        now = datetime.datetime.now().isoformat(timespec="seconds")
        user = self.app.user or {}
        self.issued_by = str(
            user.get("full_name") or user.get("username")
            or get_setting("company_name", "Namaste Buddha Driving Training Center")
        )
        data["issued_by"] = self.issued_by
        conn = get_db()
        try:
            if self.student_id:
                conn.execute(
                    """UPDATE students SET name=?, father_name=?, address=?, temporary_address=?,
                       citizenship=?, phone=?, email=?, blood_group=?, dob=?, admission_date=?,
                       custom_bill_no=?, photo_path=?, updated_at=?, version=COALESCE(version,1)+1 WHERE id=?""",
                    (
                        data["name"], data["father_name"], data["address"], data["temporary_address"],
                        data["citizenship"], data["contact1"], data["email"], data["blood_group"],
                        data["dob"], data["admission_date"], data.get("custom_bill_no", ""),
                        self.photo_path, now, self.student_id,
                    ),
                )
            else:
                admission_no = "ADM-" + datetime.datetime.now().strftime("%Y%m%d") + "-" + secrets.token_hex(2).upper()
                cur = conn.execute(
                    """INSERT INTO students(admission_no,custom_bill_no,name,father_name,mother_name,address,
                       temporary_address,phone,email,citizenship,dob,blood_group,license_category,
                       package_name,admission_date,guardian,emergency_contact,instructor_id,notes,
                       medical_notes,photo_path,status,created_at,updated_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        admission_no, data.get("custom_bill_no", ""), data["name"], data["father_name"], "", data["address"],
                        data["temporary_address"], data["contact1"], data["email"],
                        data["citizenship"], data["dob"], data["blood_group"], "",
                        "", data["admission_date"], "", "", None, "",
                        "", self.photo_path, "Active", now, now,
                    ),
                )
                self.student_id = cur.lastrowid
            existing = conn.execute(
                "SELECT id,form_no,token FROM admission_forms WHERE student_id=? ORDER BY id DESC LIMIT 1",
                (self.student_id,),
            ).fetchone()
            qr_token = existing["token"] if existing and existing["token"] else secrets.token_urlsafe(24)
            form_no = existing["form_no"] if existing and existing["form_no"] else "FORM-" + datetime.datetime.now().strftime("%Y%m%d") + "-" + secrets.token_hex(2).upper()
            qr_url = receipt_base_url().rstrip("/") + f"/admissions/{qr_token}"
            qr_path = os.path.join(FORM_DIR, f"admission_qr_{self.student_id}_{form_no}.png")
            data["qr_token"] = qr_token
            data["qr_url"] = qr_url
            data["qr_path"] = qr_path
            if existing:
                conn.execute(
                    "UPDATE admission_forms SET token=?, data_json=?, image_path=?, issued_by=?, updated_at=? WHERE id=?",
                    (qr_token, json.dumps(data, ensure_ascii=False), qr_path, self.issued_by, now, existing["id"]),
                )
            else:
                conn.execute(
                    "INSERT INTO admission_forms(student_id,form_no,token,data_json,image_path,issued_by,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                    (self.student_id, form_no, qr_token, json.dumps(data, ensure_ascii=False), qr_path, self.issued_by, now, now),
                )
            conn.commit()
        except Exception as exc:
            conn.rollback()
            messagebox.showerror("Save failed", str(exc), parent=self)
            return False
        finally:
            conn.close()
        try:
            self._make_admission_qr(qr_url, qr_path)
            self._show_admission_qr(qr_path, qr_url, form_no)
        except Exception as exc:
            messagebox.showerror("QR failed", str(exc), parent=self)
        messagebox.showinfo("Saved", "Admission form saved and QR generated.", parent=self)
        return True

    def _make_admission_qr(self, qr_url, qr_path):
        qr = qrcode.QRCode(version=None, box_size=8, border=2)
        qr.add_data(qr_url)
        qr.make(fit=True)
        img = qr.make_image(fill_color="#111111", back_color="white").convert("RGB")
        img.save(qr_path, "PNG")
        return qr_path

    def _show_admission_qr(self, qr_path, qr_url, form_no):
        win = tk.Toplevel(self)
        win.title(f"Admission QR — {form_no}")
        win.geometry("360x430")
        self.app.label(win, "Admission Form QR", font=("Segoe UI", 13, "bold"), bg=self.app.THEME["bg"]).pack(pady=(12, 4))
        try:
            img = Image.open(qr_path)
            photo = ImageTk.PhotoImage(img)
            lbl = tk.Label(win, image=photo, bg="white", bd=1, relief="solid")
            lbl.image = photo
            lbl.pack(padx=16, pady=8)
        except Exception:
            pass
        self.app.label(win, qr_url, font=("Segoe UI", 8), bg=self.app.THEME["bg"], wraplength=320).pack(padx=16, pady=4)
        self.app.button(win, "Close", win.destroy, bg="#e74c3c").pack(pady=10, ipadx=16)

    def _render_full(self, path):
        img = self.image.copy()
        draw = ImageDraw.Draw(img)
        data = self._values()
        font = _font(18)
        small = _font(15)
        for key, _label in TEXT_FIELDS:
            if key in ("learner_signature", "trainer_signature"):
                continue
            value = data.get(key, "")
            if not value:
                continue
            x, y, w, h = FIELD_BOXES[key]
            draw.text((x + 6, y + 4), value, font=font, fill="#111111")
        for key, prefix in (("dob_y", ""), ("dob_m", ""), ("dob_d", "")):
            if data.get(key):
                x, y, w, h = FIELD_BOXES[key]
                draw.text((x + 6, y + 4), data[key], font=font, fill="#111111")
        if data.get("admission_date"):
            x, y, w, h = FIELD_BOXES["admission_date"]
            draw.text((x + 6, y + 4), data["admission_date"], font=small, fill="#111111")
        for key, var in self.check_vars.items():
            if data.get(key):
                x, y, w, h = CHECK_BOXES[key]
                draw.line([(x + 5, y + h // 2), (x + w // 2 - 2, y + h - 6), (x + w - 4, y + 4)],
                          fill="#111111", width=4)
        if self.photo_path and os.path.exists(self.photo_path):
            try:
                photo = Image.open(self.photo_path).convert("RGB")
                x, y, w, h = PHOTO_BOX
                photo.thumbnail((w - 6, h - 6))
                img.paste(photo, (x + 3, y + 3))
            except Exception:
                pass
        # The scanned template has no boxes for the office billing values.
        # Render a compact summary in the otherwise unused notes area, without
        # copying any stored notes or description onto the document.
        summary_lines = []
        package_name = str(data.get("package_name") or "").strip()
        if package_name:
            summary_lines.append(f"Package: {package_name}")
        custom_bill_no = clean_custom_bill_no(data.get("custom_bill_no"))
        if custom_bill_no:
            summary_lines.append(f"Custom bill no: {custom_bill_no}")
        amount_parts = []
        for key, label in (
            ("admission_amount", "Amount"),
            ("discount_amount", "Discount"),
            ("final_amount", "Final amount"),
            ("advance_amount", "Advance"),
        ):
            value = data.get(key)
            if value is not None and str(value).strip() != "":
                amount_parts.append(f"{label}: {fmt(value)}")
        if amount_parts:
            summary_lines.append("    ".join(amount_parts))
        if summary_lines:
            top = 1482
            line_height = 26
            bottom = top + 14 + line_height * len(summary_lines)
            draw.rectangle((55, top, 1050, bottom), fill="white", outline="#d9d9d9", width=1)
            y = top + 7
            for line in summary_lines:
                draw.text((70, y), line, font=_font(14), fill="#111111")
                y += line_height

        qr_path = data.get("qr_path")
        if qr_path and os.path.exists(qr_path):
            try:
                qr_img = Image.open(qr_path).convert("RGB")
                qr_img.thumbnail((180, 180))
                img.paste(qr_img, (ORIGINAL_W - 205, ORIGINAL_H - 205))
            except Exception:
                pass
        issued_by = self.issued_by or str(data.get("issued_by") or "").strip()
        if not issued_by:
            issued_by = str(get_setting("company_name", "Namaste Buddha Driving Training Center"))
        draw.text((70, 1702), "Issued by: " + issued_by[:90],
                  font=_font(14, bold=True), fill="#111111")
        img.save(path, "PNG")

    def export_png(self):
        if not self.student_id:
            self.save()
            if not self.student_id:
                return
        path = filedialog.asksaveasfilename(
            title="Export admission form", defaultextension=".png",
            filetypes=[("PNG image", "*.png")],
            initialfile=f"admission_{self.student_id}.png",
        )
        if not path:
            return
        try:
            self._render_full(path)
            messagebox.showinfo("Exported", f"Saved to:\n{path}", parent=self)
        except Exception as exc:
            messagebox.showerror("Export failed", str(exc), parent=self)

    def export_pdf(self):
        if not self.student_id:
            self.save()
            if not self.student_id:
                return
        path = filedialog.asksaveasfilename(
            title="Export admission form PDF", defaultextension=".pdf",
            filetypes=[("PDF", "*.pdf")],
            initialfile=f"admission_{self.student_id}.pdf",
        )
        if not path:
            return
        png = os.path.join(FORM_DIR, f"admission_{self.student_id}.png")
        try:
            self._render_full(png)
            from reportlab.lib.pagesizes import A4
            from reportlab.pdfgen import canvas as pdfcanvas
            c = pdfcanvas.Canvas(path, pagesize=A4)
            page_w, page_h = A4
            c.drawImage(png, 0, 0, width=page_w, height=page_h, preserveAspectRatio=True, anchor="c")
            c.showPage()
            c.save()
            messagebox.showinfo("Exported", f"Saved to:\n{path}", parent=self)
        except Exception as exc:
            messagebox.showerror("Export failed", str(exc), parent=self)

    def print_form(self):
        if not self.student_id:
            self.save()
            if not self.student_id:
                return
        png = os.path.join(FORM_DIR, f"admission_{self.student_id}.png")
        try:
            self._render_full(png)
            os.startfile(png, "print")
        except Exception as exc:
            messagebox.showerror("Print failed", str(exc), parent=self)
