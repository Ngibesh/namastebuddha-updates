"""Focused source/artifact checks for the latest UI and update requirements.

This is intentionally a source contract check, not a runtime E2E claim. It
fails closed when a required field, ordering marker, or signed hash is absent.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

ROOT = Path("F:/NamasteBuddhaERP")
checks: list[tuple[str, bool]] = []


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def check(name: str, condition: bool) -> None:
    checks.append((name, bool(condition)))


def in_order(text: str, needles: list[str]) -> bool:
    positions = [text.find(needle) for needle in needles]
    if any(position < 0 for position in positions):
        return False
    return positions == sorted(positions)


def function_block(text: str, signature: str) -> str:
    start = text.find(signature)
    if start < 0:
        return ""
    match = re.search(r"\n    (?:def |(?:private )?func |struct )", text[start + len(signature):])
    end = start + len(signature) + match.start() if match else len(text)
    return text[start:end]


android = read(ROOT / "android-native/app/src/main/java/com/namastebuddha/nativeapp/ui/NativeApp.kt")
desktop = read(ROOT / "main.py")
en = read(ROOT / "lang/en.json")
np = read(ROOT / "lang/np.json")
ios_root = ROOT / "ios-native"
ios_sources = "\n".join(read(p) for p in ios_root.rglob("*.swift"))

android_required = [
    'Screen.Income -> BillingScreen(',
    'Screen.Pay -> BillingScreen(',
    'title = "Income",',
    'title = "Pay",',
    'Text("Package")',
    'Text("Package invoice amount (Rs)")',
    'Text("Advanced / paid now (Rs)")',
    'Text("Discount amount (Rs)")',
    'Text("Additional tax (Rs)")',
    'Text("Method")',
    'Text("Custom bill number")',
    'Text("Issued by")',
    '"Total Rs. %.2f".format(draftTotal(draft))',
    "TimePickerDialog(",
    "DatePickerDialog(",
    'Text("Admission no")',
    'Text("Phone")',
    'label = { Text("Issued by") }',
]
for needle in android_required:
    check(f"android:{needle}", needle in android)
check("android:no_visible_notes", 'Text("Notes")' not in android)
check("android:no_visible_description", 'Text("Description")' not in android)
check("android:no_exposed_dropdown", "ExposedDropdownMenuBox" not in android)

check("desktop:income_label_en", '"billing": "Income"' in en)
check("desktop:income_label_np", '"billing": "आम्दानी"' in np)
for needle in (
    "def _money_form_fields(",
    '"PACKAGE / driving course"',
    '"Package invoice amount (Rs.)"',
    '"ADVANCE PAY / paid now (Rs.)"',
    '"Discount amount (Rs.)"',
    '"Additional tax (Rs.)"',
    '"CUSTOM BILL NO (OPTIONAL)"',
    '"Issued by"',
    "def _open_time_picker(",
    "def time_entry(",
    "No update available",
):
    check(f"desktop:{needle}", needle in desktop)

admission_block = function_block(desktop, "def _admission_form(self):")
payment_block = function_block(desktop, "def _payment_form(self, student_id=None):")
check("desktop:admission_reuses_identity_bill_no", "include_bill_no=False" in admission_block)
check("desktop:payment_invoice_before_money_fields",
      payment_block.find("Invoice number (optional") < payment_block.find("money = self._money_form_fields("))
check("desktop:payment_no_url_warning", "No {name} URL" not in desktop)
check("desktop:payment_no_source_url_label", "Source: {source" not in desktop)
check("desktop:shared_fields_end_with_issued_by",
      in_order(function_block(desktop, "def _money_form_fields("),
               ['"CUSTOM BILL NO (OPTIONAL)"', '"Issued by"']))
check("desktop:optional_invoice_marker", "Invoice number (optional)" in desktop)
check("desktop:no_camera_buttons_in_simplified_forms",
      'self.button(photo_frame, "Camera", capture_admission_photo' not in desktop
      and 'self.button(pf, "Camera"' not in desktop)

mobile = read(ROOT / "mobile.html")
check("mobile:neutral_connection_notice", "Connection is unavailable right now" in mobile)
check("mobile:no_server_wording", "Server is not working right now" not in mobile and "सर्भर" not in mobile)

for needle in (
    '"nav.billing": "Income"',
    '"billing.title": "Income"',
    '"common.issued_by": "Issued by"',
    '"payments.paid_now": "Advanced / paid now (Rs)"',
    '"field.discount_amount": "Discount amount (Rs)"',
    '"billing.additional": "Additional tax (Rs)"',
    '"students.admission_no": "Admission number"',
    '"students.custom_bill_no": "Custom bill number"',
    '"common.phone": "Phone"',
):
    check(f"ios:l10n:{needle}", needle in ios_sources)
for needle in (
    'L10n.string("payments.invoice_amount"',
    'L10n.string("billing.additional"',
    'L10n.string("field.discount_amount"',
    'L10n.string("payments.paid_now"',
    'L10n.string("common.issued_by"',
    'DatePicker(',
    '.hourAndMinute',
    'NativeTextField(title: L10n.string("students.admission_no"',
    'customBillNo: L10n.string("students.custom_bill_no"',
    'NativeTextField(title: labels.customBillNo',
):
    check(f"ios:source:{needle}", needle in ios_sources)

financial = read(ROOT / "ios-native/App/UI/FinancialViews.swift")
field_order = [
    'L10n.string("payments.invoice_amount"',
    'L10n.string("payments.paid_now"',
    'L10n.string("field.discount_amount"',
    'L10n.string("billing.additional"',
    'L10n.string("common.method"',
    'L10n.string("students.custom_bill_no"',
    'L10n.string("common.issued_by"',
]
for view in ("struct PaymentFormView: View", "struct InvoiceFormView: View"):
    block = function_block(financial, view)
    check(f"ios:field_order:{view}", in_order(block, field_order))

manifest_path = ROOT / "ops/published/update_manifest.json"
manifest = json.loads(read(manifest_path))
apk = ROOT / "ops/published/NamasteBuddha.apk"
apk_hash = hashlib.sha256(apk.read_bytes()).hexdigest().upper()
check("manifest:version_name", manifest.get("version_name") == "13.41")
check("manifest:version_code", manifest.get("version_code") == 54)
check("manifest:apk_sha256", manifest.get("apk_sha256") == apk_hash)
check("manifest:apk_bytes", manifest.get("apk_bytes") == apk.stat().st_size)
check("manifest:apk_https", str(manifest.get("android_apk", "")).startswith("https://"))

failures = [name for name, ok in checks if not ok]
print("CHECKS", len(checks), "FAILURES", len(failures), flush=True)
for name in failures:
    print("FAIL", name, flush=True)
raise SystemExit(1 if failures else 0)
