"""Precise money helpers. Financial calculations use Decimal, never binary floats."""
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation

CENT = Decimal("0.01")
ZERO = Decimal("0.00")


def D(value):
    if value is None or value == "":
        return ZERO
    try:
        return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        return ZERO


def to_float(value):
    return float(D(value))


def to_minor(value):
    amount = (D(value) * 100).to_integral_value(rounding=ROUND_HALF_UP)
    return int(amount)


def from_minor(minor):
    return (Decimal(int(minor or 0)) / 100).quantize(CENT)


def compute_total(fee, additional=0, discount=0):
    total = D(fee) + D(additional) - D(discount)
    return max(ZERO, total)


def compute_due(total, paid):
    due = D(total) - D(paid)
    return max(ZERO, due)


def compute_credit(total, paid):
    credit = D(paid) - D(total)
    return max(ZERO, credit)


def fmt(value, prefix="Rs. "):
    return f"{prefix}{D(value):,.2f}"


def fmt_plain(value):
    return f"{D(value):,.2f}"
