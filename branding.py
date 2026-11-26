"""Presentation-only branding for invoice and receipt numbers.

Legacy records legitimately contain ``MERO-INV-...`` / ``MERO-RCPT-...``
numbers. Those stored values are left untouched: they are idempotency keys and
are embedded in receipt tokens and QR links. This module only produces clean,
Namaste Buddha / student-name-aware text for titles and download filenames.
"""
import re


_ALLOWED_CUSTOM_BILL_CHARS = set(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 /-_().#:"
)


def clean_custom_bill_no(value, max_len=40):
    """Sanitize a custom bill number for display/storage only.

    Accepts any value, collapses whitespace/newlines to single spaces, keeps only
    letters, digits, space, slash, hyphen, underscore, period, parentheses, #,
    and colon, strips unwanted characters, trims, and truncates to max_len.
    This must never affect generated invoice_no/receipt_no, tokens, QR URLs,
    filenames, or idempotency keys.
    """
    text = str(value or "")
    text = re.sub(r"\s+", " ", text)
    text = "".join(ch for ch in text if ch in _ALLOWED_CUSTOM_BILL_CHARS)
    text = text.strip()
    if max_len is not None:
        try:
            max_len = int(max_len)
        except Exception:
            max_len = 40
        if max_len >= 0:
            text = text[:max_len]
    return text.strip()


def display_number(value):
    """Return a display copy of a stored number with the legacy prefix removed."""
    text = str(value or "").strip()
    # MERO-INV-... / MERO-RCPT-... / MERO-... (case-insensitive display only).
    for prefix in ("MERO-INV-", "MERO-RCPT-", "MERO-"):
        if text[:len(prefix)].upper() == prefix:
            text = text[len(prefix):]
            break
    return text.strip()


def safe_component(value, max_len=60):
    """Sanitize a value for a user-visible filename component."""
    cleaned = re.sub(r"[^0-9A-Za-z_-]+", "_", str(value or "")).strip("_")
    return cleaned[:max_len]


def display_label(kind, number, student_name=""):
    """Student-aware, brand-aware label, e.g. ``Doma — Invoice INV-123``."""
    name = str(student_name or "").strip()
    clean = display_number(number)
    parts = [name] if name else []
    parts.append(str(kind or "Document").strip())
    if clean:
        parts.append(clean)
    return " — ".join([name, " ".join(parts[1:])]) if name else " ".join(parts)


def display_filename(kind, number, student_name="", ext="pdf", max_len=90):
    """Brand-aware download filename; never used as an on-disk lookup key."""
    parts = ["NamasteBuddha",
             safe_component(student_name, 40),
             safe_component(display_number(number), 60),
             safe_component(kind, 20)]
    base = "_".join(p for p in parts if p)
    return base[:max_len] + "." + str(ext or "pdf").lstrip(".")
