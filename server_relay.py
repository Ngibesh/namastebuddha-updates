"""Authenticated HTTP and ERP integration for the durable OneDrive relay.

This module performs no OneDrive or cloud I/O. The legacy global acknowledgement
sidecar stays in the isolated ERP data directory and is never returned. Device
upload and per-device ACK verification secrets are returned only once by HTTPS
enrollment responses (admin or authenticated self-service) and admin-only
rotation responses.
"""
from __future__ import annotations

import base64
import datetime
import json
import os
import re
import secrets
import sqlite3
import stat
import tempfile
import threading
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, StrictStr
from starlette.concurrency import run_in_threadpool

import database
import ledger
import onedrive_relay as relay
from branding import clean_custom_bill_no
from database import is_authoritative_mero_course, mero_package_key, tombstone_course_keys
from money import D, compute_total, to_float
from onedrive_relay_store import DeviceEnrolment, SQLiteRelayServer
from onedrive_sync import get_client_id

_PERMISSION_KEYS = {
    "student": ("admissions",),
    "enrollment": ("enrollments", "students"),
    "payment": ("payments",),
    "billing": ("billing",),
}
_USER_ID_RE = re.compile(r"[1-9][0-9]{0,9}\Z")
_NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}
DEFAULT_ACK_KEY_SECONDS = 90 * 24 * 60 * 60
DEFAULT_UPLOAD_KEY_SECONDS = 365 * 24 * 60 * 60
_STORE_CACHE: dict[Path, tuple[Callable[[dict[str, Any]], bool], SQLiteRelayServer]] = {}
_ACK_SECRET_CACHE: dict[Path, bytes] = {}
_CACHE_LOCK = threading.RLock()


def _default_is_admin(user: dict[str, Any]) -> bool:
    return str((user or {}).get("role") or "").strip().lower() in (
        "admin", "administrator", "super administrator",
    )


def _database_path() -> Path:
    database.ensure_db_dir()
    raw_path = os.fspath(database.DB_PATH)
    if not isinstance(raw_path, str) or not raw_path or raw_path == ":memory:" or raw_path.startswith("file:"):
        raise relay.RelayValidationError("a file-backed ERP database path is required")
    return Path(raw_path).expanduser().resolve()


def acknowledgement_secret_path(database_path: str | os.PathLike[str]) -> Path:
    """Return the sidecar path without reading or creating it."""
    path = Path(database_path).expanduser().resolve()
    return path.with_name(path.name + ".relay-ack-secret")


def _restrict_secret_file(path: Path) -> None:
    try:
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    except (OSError, NotImplementedError):
        pass


def _read_acknowledgement_secret(path: Path) -> bytes:
    with path.open("rb") as handle:
        value = handle.read(relay.MAX_SECRET_BYTES + 1)
    return relay._secret(value, "server acknowledgement secret")


def _acknowledgement_secret(database_path: Path) -> bytes:
    """Load or atomically create a persistent 32-byte acknowledgement key."""
    with _CACHE_LOCK:
        cached = _ACK_SECRET_CACHE.get(database_path)
        if cached is not None:
            return cached
        secret_path = acknowledgement_secret_path(database_path)
        if not secret_path.exists():
            descriptor, temporary_name = tempfile.mkstemp(
                prefix=secret_path.name + ".", suffix=".tmp", dir=str(secret_path.parent),
            )
            temporary_path = Path(temporary_name)
            try:
                if os.name == "posix":
                    os.fchmod(descriptor, stat.S_IRUSR | stat.S_IWUSR)
                with os.fdopen(descriptor, "wb") as handle:
                    descriptor = -1
                    handle.write(secrets.token_bytes(32))
                    handle.flush()
                    os.fsync(handle.fileno())
                _restrict_secret_file(temporary_path)
                try:
                    # Linking publishes complete bytes without replacing a key
                    # another server process may have created concurrently.
                    os.link(temporary_path, secret_path)
                except FileExistsError:
                    pass
                else:
                    _restrict_secret_file(secret_path)
                    if os.name == "posix":
                        try:
                            directory_fd = os.open(secret_path.parent, os.O_RDONLY)
                            try:
                                os.fsync(directory_fd)
                            finally:
                                os.close(directory_fd)
                        except OSError:
                            pass
            finally:
                if descriptor >= 0:
                    os.close(descriptor)
                try:
                    temporary_path.unlink()
                except FileNotFoundError:
                    pass
        _restrict_secret_file(secret_path)
        secret = _read_acknowledgement_secret(secret_path)
        _ACK_SECRET_CACHE[database_path] = secret
        return secret


def _stable_user_id(value: Any) -> str:
    if not isinstance(value, str) or not _USER_ID_RE.fullmatch(value):
        raise relay.RelayValidationError(
            "user_id must be the canonical string form of a users.id",
            code="invalid_user_id",
        )
    if int(value) > relay.MAX_DATABASE_ID:
        raise relay.RelayValidationError("user_id is outside the supported range", code="invalid_user_id")
    return value


def _live_user(connection: sqlite3.Connection, envelope: relay.DeviceEnvelope) -> dict[str, Any]:
    try:
        user_id = _stable_user_id(envelope.user_id)
    except relay.RelayValidationError as exc:
        raise relay.RelayAuthorizationError(
            "device is not bound to a canonical ERP user", code="device_identity_mismatch",
        ) from exc
    row = connection.execute(
        """SELECT id, username, full_name, role, permissions
           FROM users WHERE id = ? AND active = 1""",
        (int(user_id),),
    ).fetchone()
    if row is None or str(row["id"]) != envelope.user_id:
        raise relay.RelayAuthorizationError("relay user is not active", code="user_inactive")
    device = connection.execute(
        "SELECT user_id, disabled_at FROM relay_devices WHERE device_id = ?",
        (envelope.device_id,),
    ).fetchone()
    if (device is None or device["disabled_at"] is not None
            or device["user_id"] != envelope.user_id):
        raise relay.RelayAuthorizationError(
            "device is not bound to this active user", code="device_identity_mismatch",
        )
    try:
        permissions = json.loads(row["permissions"] or "{}")
    except (TypeError, ValueError):
        permissions = {}
    return {
        "id": row["id"], "username": row["username"], "full_name": row["full_name"],
        "role": row["role"], "permissions": permissions if isinstance(permissions, dict) else {},
    }


def _permission_allowed(user: dict[str, Any], entity: str,
                        is_admin: Callable[[dict[str, Any]], bool]) -> bool:
    return bool(is_admin(user)) or any(
        bool((user.get("permissions") or {}).get(key)) for key in _PERMISSION_KEYS[entity]
    )


def _authorize_journal(connection: sqlite3.Connection, envelope: relay.DeviceEnvelope,
                       journal: relay.Journal,
                       is_admin: Callable[[dict[str, Any]], bool]) -> None:
    user = _live_user(connection, envelope)
    for entry in journal.entries:
        declared = relay.EntityPermission(entry.entity, entry.operation)
        if declared not in envelope.permissions:
            raise relay.RelayAuthorizationError(
                "device permission does not allow this entity/operation", code="permission_denied",
            )
        if not _permission_allowed(user, entry.entity, is_admin):
            raise relay.RelayAuthorizationError(
                "live user permission does not allow this entity/operation",
                code="user_permission_denied",
            )


class ERPSQLiteRelayStore(SQLiteRelayServer):
    """Add live ERP authorization before every replay and recovery shortcut."""

    def __init__(self, *args: Any, is_admin: Callable[[dict[str, Any]], bool], **kwargs: Any) -> None:
        self._is_admin = is_admin
        super().__init__(*args, **kwargs)

    def _verify_envelope_on(self, connection: sqlite3.Connection,
                            envelope: relay.DeviceEnvelope,
                            now: int) -> relay.DeviceEnvelope:
        verified = super()._verify_envelope_on(connection, envelope, now)
        _live_user(connection, verified)
        return verified

    def _verify_on(self, connection: sqlite3.Connection, envelope: relay.DeviceEnvelope,
                   journal: relay.Journal, now: int) -> relay.Journal:
        verified = super()._verify_on(connection, envelope, journal, now)
        _authorize_journal(connection, envelope, verified, self._is_admin)
        return verified

    def device_entity_allowed(self, device_id: str, entity: str) -> bool:
        """Live outbound authorization; never trust a client-declared grant."""
        device_id = relay._identifier(device_id, "device_id")
        if entity not in _PERMISSION_KEYS:
            return False
        with self._read_transaction() as connection:
            row = connection.execute(
                """SELECT d.user_id, d.disabled_at, u.id, u.active, u.role, u.permissions
                   FROM relay_devices d
                   JOIN users u ON u.id = CAST(d.user_id AS INTEGER)
                   WHERE d.device_id = ?""",
                (device_id,),
            ).fetchone()
            if (row is None or row["disabled_at"] is not None or not row["active"]
                    or str(row["id"]) != row["user_id"]):
                return False
            try:
                permissions = json.loads(row["permissions"] or "{}")
            except (TypeError, ValueError):
                permissions = {}
            user = {
                "id": row["id"], "role": row["role"],
                "permissions": permissions if isinstance(permissions, dict) else {},
            }
            return _permission_allowed(user, entity, self._is_admin)


def get_relay_store(is_admin: Optional[Callable[[dict[str, Any]], bool]] = None) -> SQLiteRelayServer:
    """Lazily cache one store per authoritative ERP database path."""
    predicate = is_admin or _default_is_admin
    path = _database_path()
    with _CACHE_LOCK:
        cached = _STORE_CACHE.get(path)
        if cached is not None and cached[0] is predicate:
            return cached[1]
        store = ERPSQLiteRelayStore(
            path, _acknowledgement_secret(path), apply_erp_entry, is_admin=predicate,
        )
        _STORE_CACHE[path] = (predicate, store)
        return store


def clear_relay_store_cache() -> None:
    """Drop cached factories; stores retain no open SQLite connections."""
    with _CACHE_LOCK:
        _STORE_CACHE.clear()


def initialize_relay(*, recover: bool = True,
                     is_admin: Optional[Callable[[dict[str, Any]], bool]] = None):
    store = get_relay_store(is_admin)
    return store.recover_pending() if recover else ()


def _audit(connection: sqlite3.Connection, user: dict[str, Any], action: str, detail: str) -> None:
    connection.execute(
        "INSERT INTO audit_log(user, action, timestamp, details) VALUES (?, ?, ?, ?)",
        (user["username"], action, datetime.datetime.now().isoformat(timespec="seconds"), detail),
    )


def _reject(code: str, detail: str) -> None:
    raise relay.ApplyRejected("relay entry was rejected", code=code, detail=detail)


def _normalized_relay_phone(value: str) -> str:
    digits = re.sub(r"\D", "", value)
    if digits and len(digits) != 10:
        _reject("invalid_phone", "phone must contain exactly ten digits")
    return digits


def _student_matches(row: sqlite3.Row, payload: dict[str, Any]) -> bool:
    return (
        row["admission_no"] == payload["admission_no"]
        and row["name"] == payload["name"]
        and row["admission_date"] == payload["admission_date"]
        and (row["father_name"] or "") == payload.get("father_name", "")
        and (row["phone"] or "") == _normalized_relay_phone(payload.get("phone", ""))
        and (row["email"] or "") == payload.get("email", "")
        and (row["address"] or "") == payload.get("address", "")
        and (row["license_category"] or "") == payload.get("license_category", "")
    )


def _mero_course_allowed(course: sqlite3.Row, connection: sqlite3.Connection) -> bool:
    return bool(
        course is not None and int(course["active"] or 0) == 1
        and int(course["deleted"] or 0) == 0
        and (not is_authoritative_mero_course(
            course["name"], course["type"], course["duration_days"],
        ) or mero_package_key(course["name"]) not in tombstone_course_keys(connection))
    )


def _base_row(entry: relay.JournalEntry, table: str,
              connection: sqlite3.Connection) -> sqlite3.Row:
    """Check optimistic concurrency against the latest transactional capture."""
    if table not in {"students", "student_courses", "payments", "billing"}:
        _reject("operation_not_allowed", "unsupported relay entity")
    entity_id = int(entry.payload["id"])
    latest = connection.execute(
        """SELECT revision FROM relay_change_log
           WHERE entity=? AND entity_id=? ORDER BY revision DESC LIMIT 1""",
        (entry.entity, entity_id),
    ).fetchone()
    if latest is None or int(latest["revision"]) != int(entry.base_revision):
        _reject("revision_conflict", "base_revision does not match the latest entity revision")
    row = connection.execute(f"SELECT * FROM {table} WHERE id=?", (entity_id,)).fetchone()
    if row is None:
        _reject("record_not_found", "relay record does not exist")
    return row


def _apply_student(entry: relay.JournalEntry, user: dict[str, Any],
                   connection: sqlite3.Connection) -> str:
    payload = entry.payload
    phone = _normalized_relay_phone(payload.get("phone", ""))
    existing = connection.execute(
        "SELECT * FROM students WHERE idempotency_key = ?", (entry.idempotency_key,),
    ).fetchone()
    if existing is not None:
        if not _student_matches(existing, payload):
            _reject("idempotency_key_conflict", "idempotency key was used for a different student")
        return f"student:{existing['id']}"
    if connection.execute(
        "SELECT 1 FROM students WHERE admission_no = ?", (payload["admission_no"],),
    ).fetchone() is not None:
        _reject("admission_no_conflict", "admission number already exists")

    now = datetime.datetime.now().isoformat(timespec="seconds")
    cursor = connection.execute(
        """INSERT INTO students(
               admission_no, name, father_name, address, phone, email, license_category,
               admission_date, status, admission_amount, discount_amount, final_amount,
               advance_amount, created_at, updated_at, issued_by, custom_bill_no,
               idempotency_key, version)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'Active', 0, 0, 0, 0, ?, ?, ?, '', ?, 1)""",
        (
            payload["admission_no"], payload["name"], payload.get("father_name", ""),
            payload.get("address", ""), phone, payload.get("email", ""),
            payload.get("license_category", ""), payload["admission_date"], now, now,
            user.get("full_name") or user["username"], entry.idempotency_key,
        ),
    )
    student_id = cursor.lastrowid
    token = secrets.token_urlsafe(24)
    form_data = {
        "name": payload["name"], "admission_no": payload["admission_no"],
        "father_name": payload.get("father_name", ""), "phone": phone,
        "email": payload.get("email", ""), "license_category": payload.get("license_category", ""),
        "admission_date": payload["admission_date"], "amount": 0.0,
        "discount_amount": 0.0, "final_amount": 0.0, "advance_amount": 0.0,
    }
    connection.execute(
        """INSERT INTO admission_forms(
               student_id, form_no, token, data_json, created_at, updated_at, issued_by)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (
            student_id, "ADM-" + token, token,
            json.dumps(form_data, ensure_ascii=False, sort_keys=True), now, now,
            user.get("full_name") or user["username"],
        ),
    )
    _audit(connection, user, "Created student via OneDrive relay", payload["admission_no"])
    return f"student:{student_id}"


def _update_student(entry: relay.JournalEntry, user: dict[str, Any],
                    connection: sqlite3.Connection) -> str:
    row = _base_row(entry, "students", connection)
    student_id = int(row["id"])
    values = dict(entry.payload)
    values.pop("id")
    if "phone" in values:
        values["phone"] = _normalized_relay_phone(values["phone"])
    if "admission_no" in values and connection.execute(
        "SELECT 1 FROM students WHERE admission_no=? AND id<>?",
        (values["admission_no"], student_id),
    ).fetchone() is not None:
        _reject("admission_no_conflict", "admission number already exists")
    now = datetime.datetime.now().isoformat(timespec="seconds")
    assignments = ", ".join(f"{name}=?" for name in sorted(values))
    connection.execute(
        f"UPDATE students SET {assignments}, updated_at=?, "
        "version=COALESCE(version,1)+1 WHERE id=?",
        (*[values[name] for name in sorted(values)], now, student_id),
    )
    form = connection.execute(
        "SELECT data_json FROM admission_forms WHERE student_id=? ORDER BY id LIMIT 1",
        (student_id,),
    ).fetchone()
    if form is not None:
        try:
            data = json.loads(form["data_json"] or "{}")
        except (TypeError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        data.update(values)
        connection.execute(
            "UPDATE admission_forms SET data_json=?,updated_at=? WHERE student_id=?",
            (json.dumps(data, ensure_ascii=False, sort_keys=True), now, student_id),
        )
    _audit(connection, user, "Updated student via OneDrive relay", str(student_id))
    return f"student:{student_id}"


def _delete_student(entry: relay.JournalEntry, user: dict[str, Any],
                    connection: sqlite3.Connection) -> str:
    row = _base_row(entry, "students", connection)
    student_id = int(row["id"])
    dependent = connection.execute(
        """SELECT 1 FROM student_courses WHERE student_id=?
           UNION ALL SELECT 1 FROM payments WHERE student_id=?
           UNION ALL SELECT 1 FROM billing WHERE student_id=?
           UNION ALL SELECT 1 FROM receipts WHERE student_id=? LIMIT 1""",
        (student_id, student_id, student_id, student_id),
    ).fetchone()
    if dependent is not None:
        _reject("student_has_history", "student with enrollment or financial history cannot be deleted")
    connection.execute("DELETE FROM admission_forms WHERE student_id=?", (student_id,))
    connection.execute("DELETE FROM students WHERE id=?", (student_id,))
    _audit(connection, user, "Deleted student via OneDrive relay", str(student_id))
    return f"student:{student_id}"


def _enrollment_matches(row: sqlite3.Row, payload: dict[str, Any], course: sqlite3.Row) -> bool:
    fee = D(payload.get("fee", course["fee"] or 0))
    discount = D(payload.get("discount", "0.00"))
    return (
        row["student_id"] == payload["student_id"] and row["course_id"] == payload["course_id"]
        and row["start_date"] == payload["start_date"] and D(row["fee"] or 0) == fee
        and D(row["discount"] or 0) == discount
        and D(row["total_fee"] or 0) == compute_total(fee, 0, discount)
    )


def _apply_enrollment(entry: relay.JournalEntry, user: dict[str, Any],
                      connection: sqlite3.Connection) -> str:
    payload = entry.payload
    course = connection.execute(
        "SELECT id, fee, duration_days, name, type, active, deleted FROM courses WHERE id = ?",
        (payload["course_id"],),
    ).fetchone()
    if not _mero_course_allowed(course, connection):
        _reject("course_not_found", "course does not exist, is inactive, or is deleted")
    existing = connection.execute(
        "SELECT * FROM student_courses WHERE idempotency_key = ?", (entry.idempotency_key,),
    ).fetchone()
    if existing is not None:
        if course is None or not _enrollment_matches(existing, payload, course):
            _reject("idempotency_key_conflict", "idempotency key was used for a different enrollment")
        return f"enrollment:{existing['id']}"
    if connection.execute("SELECT 1 FROM students WHERE id = ?", (payload["student_id"],)).fetchone() is None:
        _reject("student_not_found", "student does not exist")
    if course is None:
        _reject("course_not_found", "course does not exist or is deleted")
    try:
        duration_days = int(course["duration_days"] or 0)
    except (TypeError, ValueError) as exc:
        raise relay.ApplyRejected("course duration is invalid", code="invalid_course_duration") from exc
    if duration_days < 0:
        _reject("invalid_course_duration", "course duration cannot be negative")
    fee = D(payload.get("fee", course["fee"] or 0))
    discount = D(payload.get("discount", "0.00"))
    total = compute_total(fee, 0, discount)
    start_date = datetime.date.fromisoformat(payload["start_date"])
    try:
        end_date = (start_date + datetime.timedelta(days=duration_days)).isoformat()
    except (OverflowError, ValueError) as exc:
        raise relay.ApplyRejected("course duration is invalid", code="invalid_course_duration") from exc
    cursor = connection.execute(
        """INSERT INTO student_courses(
               student_id, course_id, start_date, end_date, status, fee, discount,
               total_fee, deposit, balance, idempotency_key)
           VALUES (?, ?, ?, ?, 'Active', ?, ?, ?, 0, ?, ?)""",
        (
            payload["student_id"], payload["course_id"], payload["start_date"], end_date,
            to_float(fee), to_float(discount), to_float(total), to_float(total),
            entry.idempotency_key,
        ),
    )
    enrollment_id = cursor.lastrowid
    _audit(connection, user, "Created enrollment via OneDrive relay", str(enrollment_id))
    return f"enrollment:{enrollment_id}"


def _update_enrollment(entry: relay.JournalEntry, user: dict[str, Any],
                       connection: sqlite3.Connection) -> str:
    row = _base_row(entry, "student_courses", connection)
    values = dict(entry.payload)
    values.pop("id")
    course_id = int(values.get("course_id", row["course_id"]))
    if course_id != int(row["course_id"]):
        course = connection.execute(
            "SELECT id,fee,duration_days,name,type,active,deleted FROM courses WHERE id=?",
            (course_id,),
        ).fetchone()
        if not _mero_course_allowed(course, connection):
            _reject("course_not_found", "course does not exist, is inactive, or is deleted")
        if "fee" not in values:
            values["fee"] = f"{float(course['fee'] or 0):.2f}"
        duration = int(course["duration_days"] or 0)
    else:
        duration = int((connection.execute(
            "SELECT duration_days FROM courses WHERE id=?", (course_id,),
        ).fetchone() or {"duration_days": 0})["duration_days"] or 0)
    start_date = values.get("start_date", row["start_date"])
    end_date = (datetime.date.fromisoformat(start_date)
                + datetime.timedelta(days=duration)).isoformat()
    fee = D(values.get("fee", row["fee"] or 0))
    discount = D(values.get("discount", row["discount"] or 0))
    total = compute_total(fee, 0, discount)
    deposit = D(row["deposit"] or 0)
    balance = max(D(0), total - deposit)
    connection.execute(
        """UPDATE student_courses SET course_id=?,start_date=?,end_date=?,fee=?,discount=?,
                  total_fee=?,balance=? WHERE id=?""",
        (course_id, start_date, end_date, to_float(fee), to_float(discount),
         to_float(total), to_float(balance), int(row["id"])),
    )
    _audit(connection, user, "Updated enrollment via OneDrive relay", str(row["id"]))
    return f"enrollment:{row['id']}"


def _delete_enrollment(entry: relay.JournalEntry, user: dict[str, Any],
                       connection: sqlite3.Connection) -> str:
    row = _base_row(entry, "student_courses", connection)
    if D(row["deposit"] or 0) != 0 or connection.execute(
        "SELECT 1 FROM payments WHERE student_id=? AND course_id=? LIMIT 1",
        (row["student_id"], row["course_id"]),
    ).fetchone() is not None:
        _reject("enrollment_has_financial_history",
                "enrollment with a deposit or payment history cannot be deleted")
    connection.execute("DELETE FROM student_courses WHERE id=?", (row["id"],))
    _audit(connection, user, "Deleted enrollment via OneDrive relay", str(row["id"]))
    return f"enrollment:{row['id']}"


def _apply_payment(entry: relay.JournalEntry, user: dict[str, Any],
                   connection: sqlite3.Connection) -> str:
    payload = entry.payload
    if connection.execute("SELECT 1 FROM students WHERE id = ?", (payload["student_id"],)).fetchone() is None:
        _reject("student_not_found", "student does not exist")
    if payload.get("course_id") is not None:
        enrollment = connection.execute(
            """SELECT 1 FROM student_courses
               WHERE student_id = ? AND course_id = ? AND status = 'Active' LIMIT 1""",
            (payload["student_id"], payload["course_id"]),
        ).fetchone()
    else:
        enrollment = connection.execute(
            """SELECT 1 FROM student_courses
               WHERE student_id = ? AND status = 'Active' LIMIT 1""",
            (payload["student_id"],),
        ).fetchone()
    if enrollment is None:
        _reject("enrollment_not_found", "payment requires an active enrollment for this student")
    try:
        # Receipt numbers are always generated by the ledger. The optional wire
        # receipt_no is an offline identifier, not authority to choose a server receipt.
        payment = ledger.record_payment_on_connection(
            connection, payload["student_id"], payload["amount"],
            method=payload.get("method", "Cash"), notes="OneDrive relay payment",
            course_id=payload.get("course_id"), idempotency_key=entry.idempotency_key,
            date=payload["date"], user=user["username"],
        )
    except ValueError as exc:
        raise relay.ApplyRejected(
            "payment references or amount are invalid", code="invalid_payment",
        ) from exc
    _audit(connection, user, "Recorded payment via OneDrive relay", str(payment["receipt_no"]))
    return f"payment:{payment['id']}"


def _mutable_payment(entry: relay.JournalEntry,
                     connection: sqlite3.Connection) -> sqlite3.Row:
    row = _base_row(entry, "payments", connection)
    receipt = connection.execute(
        "SELECT 1 FROM receipts WHERE payment_id=? LIMIT 1", (row["id"],),
    ).fetchone()
    if str(row["status"] or "").strip().lower() == "posted" or receipt is not None:
        _reject("financial_immutable", "posted payments and receipts cannot be edited or deleted")
    return row


def _update_payment(entry: relay.JournalEntry, user: dict[str, Any],
                    connection: sqlite3.Connection) -> str:
    row = _mutable_payment(entry, connection)
    values = dict(entry.payload)
    values.pop("id")
    assignments = ", ".join(f"{name}=?" for name in sorted(values))
    connection.execute(
        f"UPDATE payments SET {assignments} WHERE id=?",
        (*[values[name] for name in sorted(values)], row["id"]),
    )
    _audit(connection, user, "Updated payment via OneDrive relay", str(row["id"]))
    return f"payment:{row['id']}"


def _delete_payment(entry: relay.JournalEntry, user: dict[str, Any],
                    connection: sqlite3.Connection) -> str:
    row = _mutable_payment(entry, connection)
    connection.execute("DELETE FROM payments WHERE id=?", (row["id"],))
    _audit(connection, user, "Deleted payment via OneDrive relay", str(row["id"]))
    return f"payment:{row['id']}"


def _billing_matches(row: sqlite3.Row, payload: dict[str, Any]) -> bool:
    amount = D(payload["amount"])
    discount = D(payload.get("discount", "0.00"))
    tax = D(payload.get("tax", "0.00"))
    return (
        row["invoice_no"] == payload["invoice_no"] and row["student_id"] == payload["student_id"]
        and D(row["amount"] or 0) == amount and D(row["discount"] or 0) == discount
        and D(row["tax"] or 0) == tax and row["date"] == payload["date"]
        and (row["method"] or "Cash") == payload.get("method", "Cash")
        and D(row["total"] or 0) == compute_total(amount, tax, discount)
    )


def _apply_billing(entry: relay.JournalEntry, user: dict[str, Any],
                   connection: sqlite3.Connection) -> str:
    payload = entry.payload
    student = connection.execute(
        "SELECT id, custom_bill_no FROM students WHERE id = ?", (payload["student_id"],),
    ).fetchone()
    if student is None:
        _reject("student_not_found", "student does not exist")
    existing = connection.execute(
        "SELECT * FROM billing WHERE idempotency_key = ?", (entry.idempotency_key,),
    ).fetchone()
    if existing is not None:
        if not _billing_matches(existing, payload):
            _reject("idempotency_key_conflict", "idempotency key was used for a different invoice")
        return f"billing:{existing['id']}"
    if connection.execute(
        "SELECT 1 FROM billing WHERE invoice_no = ?", (payload["invoice_no"],),
    ).fetchone() is not None:
        _reject("invoice_no_conflict", "invoice number already exists")
    amount = D(payload["amount"])
    discount = D(payload.get("discount", "0.00"))
    tax = D(payload.get("tax", "0.00"))
    total = compute_total(amount, tax, discount)
    if total <= 0:
        _reject("invalid_invoice_total", "invoice total must be greater than zero")
    custom_bill_no = clean_custom_bill_no(student["custom_bill_no"] or "")
    # The v1 billing payload has no paid/advance field. It creates an unpaid
    # invoice; payment/create records any advance in the same capped ledger.
    cursor = connection.execute(
        """INSERT INTO billing(
               invoice_no, student_id, amount, discount, tax, total, paid, due,
               method, date, status, issued_by, custom_bill_no, advance_amount,
               package_name, idempotency_key)
           VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?, ?, 'Issued', ?, ?, 0, '', ?)""",
        (
            payload["invoice_no"], payload["student_id"], to_float(amount),
            to_float(discount), to_float(tax), to_float(total), to_float(total),
            payload.get("method", "Cash"), payload["date"],
            user.get("full_name") or user["username"], custom_bill_no,
            entry.idempotency_key,
        ),
    )
    billing_id = cursor.lastrowid
    _audit(connection, user, "Created invoice via OneDrive relay", payload["invoice_no"])
    return f"billing:{billing_id}"


def _mutable_billing(entry: relay.JournalEntry,
                     connection: sqlite3.Connection) -> sqlite3.Row:
    row = _base_row(entry, "billing", connection)
    linked = connection.execute(
        """SELECT 1 FROM payments WHERE invoice_no=?
           UNION ALL SELECT 1 FROM receipts r JOIN payments p ON p.id=r.payment_id
           WHERE p.invoice_no=? LIMIT 1""",
        (row["invoice_no"], row["invoice_no"]),
    ).fetchone()
    if D(row["paid"] or 0) != 0 or D(row["advance_amount"] or 0) != 0 or linked is not None:
        _reject("financial_immutable",
                "paid invoices and invoices with payment or receipt history cannot be edited or deleted")
    return row


def _update_billing(entry: relay.JournalEntry, user: dict[str, Any],
                    connection: sqlite3.Connection) -> str:
    row = _mutable_billing(entry, connection)
    values = dict(entry.payload)
    values.pop("id")
    amount = D(values.get("amount", row["amount"] or 0))
    discount = D(values.get("discount", row["discount"] or 0))
    tax = D(values.get("tax", row["tax"] or 0))
    total = compute_total(amount, tax, discount)
    if total <= 0:
        _reject("invalid_invoice_total", "invoice total must be greater than zero")
    values.update({"amount": to_float(amount), "discount": to_float(discount),
                   "tax": to_float(tax), "total": to_float(total), "due": to_float(total)})
    assignments = ", ".join(f"{name}=?" for name in sorted(values))
    connection.execute(
        f"UPDATE billing SET {assignments} WHERE id=?",
        (*[values[name] for name in sorted(values)], row["id"]),
    )
    _audit(connection, user, "Updated invoice via OneDrive relay", str(row["id"]))
    return f"billing:{row['id']}"


def _delete_billing(entry: relay.JournalEntry, user: dict[str, Any],
                    connection: sqlite3.Connection) -> str:
    row = _mutable_billing(entry, connection)
    connection.execute("DELETE FROM billing WHERE id=?", (row["id"],))
    _audit(connection, user, "Deleted invoice via OneDrive relay", str(row["id"]))
    return f"billing:{row['id']}"


def apply_erp_entry(entry: relay.JournalEntry, envelope: relay.DeviceEnvelope,
                    connection: sqlite3.Connection) -> str:
    """Apply one allowlisted mutation on the store's guarded connection only."""
    if entry.operation == "create" and entry.base_revision not in (None, 0):
        _reject("revision_conflict", "create entries require a null or zero base_revision")
    user = _live_user(connection, envelope)
    declared = relay.EntityPermission(entry.entity, entry.operation)
    if declared not in envelope.permissions:
        raise relay.RelayAuthorizationError(
            "device permission does not allow this entity/operation", code="permission_denied",
        )
    if not _permission_allowed(user, entry.entity, _default_is_admin):
        raise relay.RelayAuthorizationError(
            "live user permission does not allow this entity/operation",
            code="user_permission_denied",
        )
    handlers = {
        ("student", "create"): _apply_student,
        ("student", "update"): _update_student,
        ("student", "delete"): _delete_student,
        ("enrollment", "create"): _apply_enrollment,
        ("enrollment", "update"): _update_enrollment,
        ("enrollment", "delete"): _delete_enrollment,
        ("payment", "create"): _apply_payment,
        ("payment", "update"): _update_payment,
        ("payment", "delete"): _delete_payment,
        ("billing", "create"): _apply_billing,
        ("billing", "update"): _update_billing,
        ("billing", "delete"): _delete_billing,
    }
    return handlers[(entry.entity, entry.operation)](entry, user, connection)


class RelayEnrollmentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    device_id: StrictStr
    user_id: StrictStr


class RelaySelfEnrollmentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    device_id: StrictStr


def _relay_http_error(exc: relay.RelayError) -> HTTPException:
    if isinstance(exc, relay.RelayAuthenticationError):
        status = 401
    elif isinstance(exc, relay.RelayAuthorizationError):
        status = 403
    elif isinstance(exc, relay.RelayConflictError):
        status = 404 if exc.code in ("journal_not_found", "journal_not_processed") else 409
    elif isinstance(exc, relay.RelayIntegrityError):
        status = 409
    elif isinstance(exc, relay.ApplyRejected):
        status = 422
    else:
        status = 400
    return HTTPException(
        status_code=status, detail={"code": exc.code, "message": str(exc)},
        headers=_NO_STORE,
    )


def _store_call(function: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    try:
        return function(*args, **kwargs)
    except relay.RelayError as exc:
        raise _relay_http_error(exc) from exc


async def _read_wire(request: Request) -> Any:
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > relay.MAX_MESSAGE_BYTES:
                raise HTTPException(status_code=413, detail="relay message is too large", headers=_NO_STORE)
        except ValueError as exc:
            raise relay.RelayValidationError("invalid content length", code="invalid_content_length") from exc
    chunks = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > relay.MAX_MESSAGE_BYTES:
            raise HTTPException(status_code=413, detail="relay message is too large", headers=_NO_STORE)
        chunks.append(chunk)
    return relay.parse_json(b"".join(chunks))


def _wire_object(value: Any, required: set[str], optional: Optional[set[str]] = None) -> dict[str, Any]:
    mapping = relay._mapping(value)
    relay._fields(mapping, required, optional)
    return dict(mapping)


def create_relay_router(current_user: Callable[..., dict[str, Any]],
                        is_admin: Callable[[dict[str, Any]], bool]) -> APIRouter:
    router = APIRouter(prefix="/api/relay", tags=["OneDrive relay"])

    def admin_user(user=Depends(current_user)) -> dict[str, Any]:
        if not is_admin(user):
            raise HTTPException(status_code=403, detail="Administrator bearer token required")
        return user

    def enrollment_response(request: Request, device_id: str, user_id: str) -> JSONResponse:
        if request.url.scheme.lower() != "https":
            raise HTTPException(status_code=403, detail="HTTPS is required for device enrollment", headers=_NO_STORE)
        user_id = _store_call(_stable_user_id, user_id)
        connection = database.get_db()
        try:
            target = connection.execute(
                "SELECT id, username FROM users WHERE id = ? AND active = 1", (int(user_id),),
            ).fetchone()
        finally:
            connection.close()
        if target is None:
            raise HTTPException(status_code=404, detail="Active enrollment user not found", headers=_NO_STORE)
        # Bind the server-derived canonical ID, never a username or client alias.
        user_id = str(target["id"])
        secret = secrets.token_bytes(32)
        ack_secret = secrets.token_bytes(32)
        issued_at = int(datetime.datetime.now(datetime.timezone.utc).timestamp())

        def enroll() -> dict[str, Any]:
            store = get_relay_store(is_admin)
            device = store.register_device(device_id, user_id)
            # Provision the ACK key first. If the process stops before the
            # upload key commit, no global-ACK compatibility path is exposed to
            # a partially enrolled production device.
            ack_key = store.enroll_ack_key(
                device_id, ack_secret,
                expires_at=issued_at + DEFAULT_ACK_KEY_SECONDS, now=issued_at,
            )
            key = store.enroll_key(
                device_id, secret, expires_at=issued_at + DEFAULT_UPLOAD_KEY_SECONDS, now=issued_at,
            )
            return {
                "device_id": device.device_id, "user_id": device.user_id,
                "enrolled_at": device.enrolled_at, "key_id": key.key_id,
                "issued_at": key.issued_at, "expires_at": key.expires_at,
                "secret": base64.urlsafe_b64encode(secret).rstrip(b"=").decode("ascii"),
                "secret_encoding": "base64url", "secret_bytes": len(secret),
                "ack_verification": {
                    "ack_key_id": ack_key.ack_key_id,
                    "issued_at": ack_key.issued_at,
                    "expires_at": ack_key.expires_at,
                    "secret": base64.urlsafe_b64encode(ack_secret).rstrip(b"=").decode("ascii"),
                    "secret_encoding": "base64url", "secret_bytes": len(ack_secret),
                },
            }

        result = _store_call(enroll)
        # RelayEnrollment.parse requires byte-identical WireJson canonical JSON.
        # Return pre-encoded bytes so response rendering cannot reorder keys.
        return Response(
            relay.canonical_bytes(result, max_bytes=64 * 1024),
            status_code=201, headers=_NO_STORE, media_type="application/json",
        )

    @router.post("/devices/enroll", status_code=201)
    def enroll_device(payload: RelayEnrollmentRequest, request: Request,
                      admin: dict[str, Any] = Depends(admin_user)):
        del admin  # Authorization is the dependency's only purpose.
        return enrollment_response(request, payload.device_id, payload.user_id)

    @router.get("/mobile-config")
    def mobile_config(user: dict[str, Any] = Depends(current_user)):
        del user
        client_id = get_client_id()
        if not client_id:
            raise HTTPException(status_code=503, detail="OneDrive public client ID is not configured", headers=_NO_STORE)
        return JSONResponse({"onedrive_client_id": client_id}, headers=_NO_STORE)

    @router.post("/devices/self-enroll", status_code=201)
    def self_enroll_device(payload: RelaySelfEnrollmentRequest, request: Request,
                           user: dict[str, Any] = Depends(current_user)):
        # Self-service accepts no client-selected identity. The authenticated
        # session ID is revalidated and resolved against the active users table.
        user_id = _store_call(_stable_user_id, str(user.get("id")))
        return enrollment_response(request, payload.device_id, user_id)

    @router.post("/devices/{device_id}/ack-keys/rotate", status_code=201)
    def rotate_ack_key(
        device_id: str, request: Request,
        expires_in_seconds: int = Query(DEFAULT_ACK_KEY_SECONDS, ge=60, le=365 * 24 * 60 * 60),
        admin: dict[str, Any] = Depends(admin_user),
    ):
        if request.url.scheme.lower() != "https":
            raise HTTPException(status_code=403, detail="HTTPS is required for key rotation", headers=_NO_STORE)
        del admin
        secret = secrets.token_bytes(32)
        now = int(datetime.datetime.now(datetime.timezone.utc).timestamp())

        def rotate() -> dict[str, Any]:
            key = get_relay_store(is_admin).enroll_ack_key(
                device_id, secret, expires_at=now + expires_in_seconds, now=now,
            )
            return {
                "device_id": key.device_id, "ack_key_id": key.ack_key_id,
                "issued_at": key.issued_at, "expires_at": key.expires_at,
                "secret": base64.urlsafe_b64encode(secret).rstrip(b"=").decode("ascii"),
                "secret_encoding": "base64url", "secret_bytes": len(secret),
            }

        return JSONResponse(_store_call(rotate), status_code=201, headers=_NO_STORE)

    @router.get("/devices")
    def list_devices(limit: int = Query(500, ge=1, le=1_000),
                     admin: dict[str, Any] = Depends(admin_user)):
        del admin
        devices = _store_call(lambda: get_relay_store(is_admin).enrolled_devices(limit))
        return JSONResponse({"devices": [asdict(item) for item in devices]}, headers=_NO_STORE)

    @router.post("/devices/{device_id}/revoke")
    def revoke_device(device_id: str, admin: dict[str, Any] = Depends(admin_user)):
        del admin
        try:
            count = get_relay_store(is_admin).revoke_device(device_id)
        except relay.RelayError as exc:
            if exc.code == "unknown_device":
                raise HTTPException(status_code=404, detail="Device not found", headers=_NO_STORE) from exc
            raise _relay_http_error(exc) from exc
        return JSONResponse({"device_id": device_id, "revoked_keys": count}, headers=_NO_STORE)

    @router.get("/pending")
    def pending_journals(limit: int = Query(100, ge=1, le=1_000),
                         admin: dict[str, Any] = Depends(admin_user)):
        del admin
        records = _store_call(lambda: get_relay_store(is_admin).pending_journals(limit))
        return JSONResponse({"pending": [asdict(item) for item in records]}, headers=_NO_STORE)

    @router.post("/recover")
    def recover_pending(limit: int = Query(100, ge=1, le=1_000),
                        admin: dict[str, Any] = Depends(admin_user)):
        del admin
        outcomes = _store_call(lambda: get_relay_store(is_admin).recover_pending(limit))
        return JSONResponse({"recovery": [asdict(item) for item in outcomes]}, headers=_NO_STORE)

    @router.get("/conflicts")
    def conflicts(admin: dict[str, Any] = Depends(admin_user)):
        del admin
        records = _store_call(lambda: get_relay_store(is_admin).conflicts)
        return JSONResponse({"conflicts": [item.to_dict() for item in records]}, headers=_NO_STORE)

    @router.get("/quarantined")
    def quarantined(admin: dict[str, Any] = Depends(admin_user)):
        del admin
        records = _store_call(lambda: get_relay_store(is_admin).quarantined)
        return JSONResponse({"quarantined": [item.to_dict() for item in records]}, headers=_NO_STORE)

    @router.post("/receive")
    async def receive(request: Request):
        try:
            body = _wire_object(await _read_wire(request), {"envelope", "journal"})
            receipt = await run_in_threadpool(
                lambda: get_relay_store(is_admin).receive(body["envelope"], body["journal"]),
            )
        except relay.RelayError as exc:
            raise _relay_http_error(exc) from exc
        return JSONResponse(receipt.to_dict(), headers=_NO_STORE)

    def status(envelope: Any, journal_id: str) -> dict[str, Any]:
        store = get_relay_store(is_admin)
        verified = store.verify_envelope(envelope)
        state = store.journal_state(verified.device_id, journal_id)
        if state is None:
            raise relay.RelayConflictError("journal is not known", code="journal_not_found")
        receipt = None
        if state.status != "received":
            receipt = store.receipt(verified.device_id, journal_id).to_dict()
        return {
            "device_id": verified.device_id, "journal_id": journal_id,
            "status": asdict(state), "receipt": receipt,
            "last_sequence": store.last_sequence(verified.device_id),
        }

    @router.post("/status")
    async def journal_status(request: Request):
        try:
            body = _wire_object(await _read_wire(request), {"envelope", "journal_id"})
            journal_id = relay._identifier(body["journal_id"], "journal_id")
            result = await run_in_threadpool(status, body["envelope"], journal_id)
        except relay.RelayError as exc:
            raise _relay_http_error(exc) from exc
        return JSONResponse(result, headers=_NO_STORE)

    @router.post("/receipt")
    async def journal_receipt(request: Request):
        try:
            body = _wire_object(await _read_wire(request), {"envelope", "journal_id"})
            journal_id = relay._identifier(body["journal_id"], "journal_id")
            receipt = await run_in_threadpool(
                lambda: get_relay_store(is_admin).receipt_for_envelope(body["envelope"], journal_id),
            )
        except relay.RelayError as exc:
            raise _relay_http_error(exc) from exc
        return JSONResponse(receipt.to_dict(), headers=_NO_STORE)

    return router
