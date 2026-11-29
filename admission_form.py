"""Digital admission form for the simplified new-student contract.

Visible fields are limited to admission no., custom bill no., name, phone,
address, the shared package/payment fields, admission date and time. The
shared money fields keep Income, Pay and admission billing behaviour aligned.
"""
import datetime
import json
import os
import re
import secrets
import textwrap
import tkinter as tk
from tkinter import filedialog, messagebox

from PIL import Image, ImageDraw, ImageFont, ImageTk
import qrcode

from branding import clean_custom_bill_no
from database import DB_PATH, get_db, get_setting
from money import D, compute_due, compute_total, fmt
from receipts import receipt_base_url

APP_DIR = os.path.dirname(DB_PATH)
FORM_DIR = os.path.join(APP_DIR, "admission_forms")
os.makedirs(FORM_DIR, exist_ok=True)

IDENTITY_FIELDS = (
    ("admission_no", "Admission No."),
    ("custom_bill_no", "CUSTOM BILL NO (OPTIONAL)"),
    ("name", "Name"),
    ("phone", "Phone"),
    ("address", "Address"),
)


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
        self.title("Digital Admission Form — Namaste Buddha")
        self.configure(bg=app.THEME["bg"])
        self.geometry("760x820")
        self.minsize(680, 720)
        self.issued_by = ""
        self.entries = {}
        self.money = None
        self.date_var = tk.StringVar(value=datetime.date.today().isoformat())
        self.time_var = tk.StringVar(value=datetime.datetime.now().strftime("%H:%M"))
        self.qr_token = ""
        self.form_no = ""
        self.qr_url = ""
        self.qr_path = ""
        self._build()
        if student_id:
            self._load(student_id)

    def _build(self):
        theme = self.app.THEME
        toolbar = tk.Frame(self, bg=theme["card"])
        toolbar.pack(fill="x")
        self.app.label(toolbar, "Digital Admission Form", font=("Segoe UI", 16, "bold"),
                       fg=theme["highlight"], bg=theme["card"]).pack(side="left", padx=16, pady=10)
        self.app.button(toolbar, "Save", self.save, bg="#27ae60",
                        font=("Segoe UI", 10, "bold")).pack(side="right", padx=5, pady=8, ipadx=14)
        self.app.button(toolbar, "Save & Record Payment", self.save_and_record_payment, bg="#16a085",
                        font=("Segoe UI", 10, "bold")).pack(side="right", padx=5, pady=8, ipadx=14)
        self.app.button(toolbar, "Export PNG", self.export_png, bg="#2980b9").pack(
            side="right", padx=5, pady=8, ipadx=10)
        self.app.button(toolbar, "Export PDF", self.export_pdf, bg="#8e44ad").pack(
            side="right", padx=5, pady=8, ipadx=10)
        self.app.button(toolbar, "Print", self.print_form, bg="#e67e22").pack(
            side="right", padx=5, pady=8, ipadx=10)

        body = tk.Frame(self, bg=theme["bg"])
        body.pack(fill="both", expand=True, padx=18, pady=12)

        identity = tk.LabelFrame(body, text="Admission details", font=("Segoe UI", 11, "bold"),
                                 bg=theme["bg"], fg=theme["fg"])
        identity.pack(fill="x", pady=(0, 10))
        for row, (key, label) in enumerate(IDENTITY_FIELDS):
            self.app.label(identity, label + ":", bg=theme["bg"]).grid(
                row=row, column=0, sticky="w", padx=(12, 6), pady=4)
            entry = self.app.entry(identity)
            entry.grid(row=row, column=1, sticky="ew", padx=(0, 12), pady=4)
            self.entries[key] = entry
        self.app.label(identity, "Admission date:", bg=theme["bg"]).grid(
            row=len(IDENTITY_FIELDS), column=0, sticky="w", padx=(12, 6), pady=4)
        self.app.date_entry(identity, textvariable=self.date_var).grid(
            row=len(IDENTITY_FIELDS), column=1, sticky="ew", padx=(0, 12), pady=4)
        self.app.label(identity, "Time:", bg=theme["bg"]).grid(
            row=len(IDENTITY_FIELDS) + 1, column=0, sticky="w", padx=(12, 6), pady=4)
        self.app.time_entry(identity, variable=self.time_var).grid(
            row=len(IDENTITY_FIELDS) + 1, column=1, sticky="ew", padx=(0, 12), pady=4)
        identity.columnconfigure(1, weight=1)

        billing = tk.LabelFrame(body, text="Package & payment", font=("Segoe UI", 11, "bold"),
                                bg=theme["bg"], fg=theme["fg"])
        billing.pack(fill="both", expand=True)
        default_issuer = (self.app.user.get("full_name") if self.app.user else "system")
        self.money = self.app._money_form_fields(
            billing, issued_by_default=default_issuer,
            include_tax=False, include_bill_no=False,
        )

    def _values(self):
        data = {key: entry.get().strip() for key, entry in self.entries.items()}
        data["admission_date"] = self.date_var.get().strip() or datetime.date.today().isoformat()
        data["time"] = self.time_var.get().strip()
        data["custom_bill_no"] = clean_custom_bill_no(data.get("custom_bill_no", ""))
        money = self.money or {}
        amount = money.get("amount")
        discount = money.get("discount")
        advance = money.get("advance")
        issued_by = money.get("issued_by")
        method = money.get("method")
        total = money["total"]() if money else compute_total(D(0), D(0), D(0))
        paid = min(max(D(advance.get() if advance else 0), D(0)), total)
        data.update({
            "package_name": money["package_name"]() if money else "",
            "admission_amount": float(D(amount.get() if amount else 0)),
            "discount_amount": float(D(discount.get() if discount else 0)),
            "final_amount": float(total),
            "advance_amount": float(paid),
            "balance_due": float(compute_due(total, paid)),
            "method": method.get() if method else "Cash",
            "issued_by": (issued_by.get().strip() if issued_by else "") or self.issued_by,
        })
        return data

    def _load(self, student_id):
        conn = get_db()
        try:
            row = conn.execute(
                """SELECT admission_no,custom_bill_no,name,phone,address,package_name,
                          admission_amount,discount_amount,final_amount,advance_amount,
                          admission_date,issued_by
                     FROM students WHERE id=?""",
                (student_id,),
            ).fetchone()
            form = conn.execute(
                "SELECT * FROM admission_forms WHERE student_id=? ORDER BY id DESC LIMIT 1",
                (student_id,),
            ).fetchone()
        finally:
            conn.close()
        if not row:
            messagebox.showerror("Digital Admission Form", "Student not found.", parent=self)
            return
        stored = dict(row)
        saved = json.loads(form["data_json"]) if form and form["data_json"] else {}
        self.issued_by = str(
            (form["issued_by"] if form else "")
            or stored.get("issued_by") or saved.get("issued_by")
            or get_setting("company_name", "Namaste Buddha Driving Training Center")
        )
        for key, _label in IDENTITY_FIELDS:
            value = saved.get(key) if stored.get(key) in (None, "") else stored.get(key)
            if value is not None:
                entry = self.entries.get(key)
                if entry is not None:
                    entry.delete(0, "end")
                    entry.insert(0, str(value))
        date_value = stored.get("admission_date") or saved.get("admission_date")
        if date_value:
            self.date_var.set(str(date_value))
        time_value = saved.get("time", "")
        if time_value:
            self.time_var.set(str(time_value))

        money = self.money or {}
        package_name = str(stored.get("package_name") or saved.get("package_name") or "")
        package_var = money.get("package")
        if package_var is not None:
            labels = money.get("package_values") or []
            label = next((item for item in labels
                          if self.app._package_choice_name(item) == package_name), "")
            package_var.set(label)
        vars_map = (
            ("amount", stored.get("admission_amount"), saved.get("admission_amount")),
            ("discount", stored.get("discount_amount"), saved.get("discount_amount")),
            ("advance", stored.get("advance_amount"), saved.get("advance_amount")),
        )
        for key, student_value, saved_value in vars_map:
            var = money.get(key)
            value = student_value if student_value not in (None, "") else saved_value
            if var is not None and value not in (None, ""):
                var.set(f"{D(value):.2f}")
        issued_var = money.get("issued_by")
        if issued_var is not None:
            issued_var.set(self.issued_by)
        self.qr_token = str((form["token"] if form else "") or saved.get("qr_token") or "")
        self.form_no = str((form["form_no"] if form else "") or saved.get("form_no") or "")
        self.qr_url = str(saved.get("qr_url") or "")
        self.qr_path = str(saved.get("qr_path") or "")

    def _validated(self, data):
        if not data.get("name"):
            messagebox.showwarning("Required", "Name is required.", parent=self)
            return False
        if not data.get("admission_no"):
            messagebox.showwarning("Required", "Admission No. is required.", parent=self)
            return False
        if not data.get("phone") or not re.fullmatch(r"\d{10}", data["phone"]):
            messagebox.showwarning("Required", "Phone must be exactly 10 digits.", parent=self)
            return False
        try:
            datetime.date.fromisoformat(data["admission_date"])
        except ValueError:
            messagebox.showwarning("Admission date", "Admission date must be YYYY-MM-DD.", parent=self)
            return False
        return True

    def save_and_record_payment(self):
        """Save the simplified form, then open the payment form for this student."""
        if self.save(then_payment=True):
            try:
                self.app._payment_form(student_id=self.student_id)
            except Exception as exc:
                messagebox.showerror("Payment", str(exc), parent=self)

    def save(self, then_payment=False):
        data = self._values()
        if not self._validated(data):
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
            values = (
                data["admission_no"], data["custom_bill_no"], data["name"],
                data.get("address", ""), data["phone"], data["package_name"],
                data["admission_amount"], data["discount_amount"],
                data["final_amount"], data["advance_amount"],
                data["admission_date"], self.issued_by,
            )
            if self.student_id:
                conn.execute(
                    """UPDATE students SET admission_no=?,custom_bill_no=?,name=?,address=?,
                       phone=?,package_name=?,admission_amount=?,discount_amount=?,
                       final_amount=?,advance_amount=?,admission_date=?,issued_by=?,
                       updated_at=?,version=COALESCE(version,1)+1 WHERE id=?""",
                    values + (now, self.student_id),
                )
            else:
                cur = conn.execute(
                    """INSERT INTO students(admission_no,custom_bill_no,name,address,phone,
                       package_name,admission_amount,discount_amount,final_amount,
                       advance_amount,admission_date,issued_by,created_at,updated_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    values + (now, now),
                )
                self.student_id = cur.lastrowid

            existing = conn.execute(
                "SELECT id,form_no,token FROM admission_forms WHERE student_id=? ORDER BY id DESC LIMIT 1",
                (self.student_id,),
            ).fetchone()
            self.qr_token = (existing["token"] if existing and existing["token"]
                             else self.qr_token or secrets.token_urlsafe(24))
            self.form_no = (existing["form_no"] if existing and existing["form_no"]
                            else self.form_no or ("FORM-" + datetime.datetime.now().strftime("%Y%m%d")
                                                  + "-" + secrets.token_hex(2).upper()))
            self.qr_url = receipt_base_url().rstrip("/") + f"/admissions/{self.qr_token}"
            self.qr_path = os.path.join(FORM_DIR, f"admission_qr_{self.student_id}_{self.form_no}.png")
            data.update({
                "form_no": self.form_no, "qr_token": self.qr_token,
                "qr_url": self.qr_url, "qr_path": self.qr_path,
            })
            if existing:
                conn.execute(
                    "UPDATE admission_forms SET token=?,data_json=?,image_path=?,issued_by=?,updated_at=? WHERE id=?",
                    (self.qr_token, json.dumps(data, ensure_ascii=False), self.qr_path,
                     self.issued_by, now, existing["id"]),
                )
            else:
                conn.execute(
                    """INSERT INTO admission_forms(student_id,form_no,token,data_json,
                       image_path,issued_by,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)""",
                    (self.student_id, self.form_no, self.qr_token,
                     json.dumps(data, ensure_ascii=False), self.qr_path,
                     self.issued_by, now, now),
                )
            conn.commit()
        except Exception as exc:
            conn.rollback()
            messagebox.showerror("Save failed", str(exc), parent=self)
            return False
        finally:
            conn.close()
        try:
            self._make_admission_qr(self.qr_url, self.qr_path)
            self._show_admission_qr(self.qr_path, self.qr_url, self.form_no)
        except Exception as exc:
            messagebox.showerror("QR failed", str(exc), parent=self)
        messagebox.showinfo("Saved", "Digital admission form saved and QR generated.", parent=self)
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
        self.app.label(win, "Admission Form QR", font=("Segoe UI", 13, "bold"),
                       bg=self.app.THEME["bg"]).pack(pady=(12, 4))
        try:
            img = Image.open(qr_path)
            photo = ImageTk.PhotoImage(img)
            lbl = tk.Label(win, image=photo, bg="white", bd=1, relief="solid")
            lbl.image = photo
            lbl.pack(padx=16, pady=8)
        except Exception:
            self.app.label(win, "QR image is unavailable.", bg=win.cget("bg")).pack(padx=16, pady=8)
        self.app.label(win, qr_url, font=("Segoe UI", 8), bg=self.app.THEME["bg"],
                       wraplength=320).pack(padx=16, pady=4)
        self.app.button(win, "Close", win.destroy, bg="#e74c3c").pack(pady=10, ipadx=16)

    def _render_full(self, path):
        """Render the simplified form as a real, printable PNG document."""
        data = self._values()
        width, height = 1200, 1000
        img = Image.new("RGB", (width, height), "white")
        draw = ImageDraw.Draw(img)
        title_font = _font(30, bold=True)
        section_font = _font(20, bold=True)
        body_font = _font(17)
        small_font = _font(14)
        draw.text((60, 40), "NAMASTE BUDDHA", font=title_font, fill="#1a5276")
        draw.text((60, 82), "Digital Admission Form", font=section_font, fill="#2c3e50")
        y = 140

        def section(title):
            nonlocal y
            draw.text((60, y), title, font=section_font, fill="#2c3e50")
            y += 36

        def line(label, value):
            nonlocal y
            text = f"{label}: {value or '-'}"
            for part in textwrap.wrap(text, width=82) or [text]:
                draw.text((72, y), part, font=body_font, fill="#111111")
                y += 28

        section("Student details")
        for label, key in IDENTITY_FIELDS:
            line(label, data.get(key))
        line("Admission date", data.get("admission_date"))
        line("Time", data.get("time"))
        y += 12

        section("Package & payment")
        final = D(data.get("final_amount"))
        advance = D(data.get("advance_amount"))
        line("Package", data.get("package_name"))
        line("Package invoice amount", fmt(data.get("admission_amount")))
        line("Discount", fmt(data.get("discount_amount")))
        line("Final amount", fmt(final))
        line("Advance pay", fmt(advance))
        line("Balance due", fmt(compute_due(final, advance)))
        line("Method", data.get("method"))
        y += 12

        if self.qr_path and os.path.exists(self.qr_path):
            try:
                qr_img = Image.open(self.qr_path).convert("RGB")
                qr_img.thumbnail((200, 200))
                img.paste(qr_img, (width - 230, height - 230))
            except Exception:
                draw.text((width - 230, height - 230), "QR image unavailable",
                          font=small_font, fill="#7f8c8d")
        draw.text((60, height - 60), "Issued by: " + str(self.issued_by or data.get("issued_by") or "")[:90],
                  font=small_font, fill="#111111")
        img.save(path, "PNG")

    def export_png(self):
        if not self.student_id:
            self.save()
            if not self.student_id:
                return
        path = filedialog.asksaveasfilename(
            title="Export digital admission form", defaultextension=".png",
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
            title="Export digital admission form PDF", defaultextension=".pdf",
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
