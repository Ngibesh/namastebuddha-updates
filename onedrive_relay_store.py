"""Durable SQLite foundation for the OneDrive device relay.

The wire format and all signature verification come from :mod:`onedrive_relay`.
This module adds a local, transactional inbox; it performs no OneDrive, Graph,
OAuth, HTTP, or ERP-specific I/O.  The database path is deliberately required so
importing this module cannot open the production ERP database.

``apply_handler`` is trusted integration code with the signature
``(JournalEntry, DeviceEnvelope, sqlite3.Connection) -> str``.  It must use
parameterized SQL on the supplied connection and return a durable result
reference.  Its writes, relay bookkeeping, idempotency reservation, and device
sequence commit atomically.  It must not commit, roll back, attach databases,
or change PRAGMAs; the supplied connection rejects those operations.  There is
no public arbitrary-SQL, generic update, or generic delete API.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import os
import re
import secrets
import sqlite3
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Optional

import onedrive_relay as relay

SCHEMA_VERSION = 1
DEFAULT_BUSY_TIMEOUT_MS = 5_000
MAX_PENDING_JOURNALS = 1_000

RelayApplyHandler = Callable[
    [relay.JournalEntry, relay.DeviceEnvelope, sqlite3.Connection], str
]


class LeaseLost(relay.RelayConflictError):
    """The lease token is unknown, released, expired, or no longer current."""

    code = "lease_lost"


@dataclass(frozen=True)
class DeviceEnrolment:
    device_id: str
    user_id: str
    enrolled_at: int
    disabled_at: Optional[int] = None


@dataclass(frozen=True)
class DeviceKey:
    device_id: str
    key_id: str
    issued_at: int
    expires_at: Optional[int]
    revoked: bool
    revocation_version: int
    revoked_at: Optional[int]
    public_key_pem: Optional[str] = None
    public_key_fingerprint: Optional[str] = None


@dataclass(frozen=True)
class DeviceACKKey:
    device_id: str
    ack_key_id: str
    issued_at: int
    expires_at: int
    revoked: bool
    revocation_version: int
    revoked_at: Optional[int]


@dataclass(frozen=True)
class JournalState:
    device_id: str
    journal_id: str
    sequence: int
    content_id: str
    status: str
    received_at: int
    processed_at: Optional[int] = None
    reason_code: Optional[str] = None


@dataclass(frozen=True)
class RecoveryResult:
    device_id: str
    journal_id: str
    recovered: bool
    reason_code: Optional[str] = None


@dataclass(frozen=True)
class RelayLease:
    lease_name: str
    owner: str
    token: str
    fencing_token: int
    acquired_at: int
    expires_at: int


# The v1 relay authenticates with the canonical HMAC envelope/journal format.
# Public-key material below is optional identity metadata only; it does not
# introduce a second relay signature format.
_PEM_RE = re.compile(
    r"-----BEGIN PUBLIC KEY-----\n([A-Za-z0-9+/=\n]+)-----END PUBLIC KEY-----\n?\Z"
)
_SQL_CONTROL_RE = re.compile(r"\A(?:\s+|--[^\n]*(?:\n|$)|/\*.*?\*/)*([A-Za-z]+)", re.S)
_SQL_CONTROL_WORDS = frozenset({
    "BEGIN", "COMMIT", "END", "ROLLBACK", "SAVEPOINT", "RELEASE",
    "VACUUM", "ATTACH", "DETACH", "PRAGMA",
})


def _reject_handler_sql(sql: str) -> None:
    if not isinstance(sql, str):
        raise relay.RelayValidationError("SQL statement must be text")
    match = _SQL_CONTROL_RE.match(sql)
    if match and match.group(1).upper() in _SQL_CONTROL_WORDS:
        raise relay.RelayIntegrityError(
            "apply handler cannot control transactions or database attachments",
            code="handler_transaction_control",
        )


class _HandlerCursor(sqlite3.Cursor):
    def __init__(self, connection: sqlite3.Connection) -> None:
        super().__init__(connection)
        self.row_factory = connection.row_factory

    def execute(self, sql: str, parameters: Any = (), /) -> sqlite3.Cursor:
        _reject_handler_sql(sql)
        return sqlite3.Cursor.execute(self, sql, parameters)

    def executemany(self, sql: str, seq_of_parameters: Any, /) -> sqlite3.Cursor:
        _reject_handler_sql(sql)
        return sqlite3.Cursor.executemany(self, sql, seq_of_parameters)

    def executescript(self, sql_script: str) -> sqlite3.Cursor:
        raise relay.RelayIntegrityError(
            "apply handler must not execute scripts",
            code="handler_transaction_control",
        )


class _HandlerConnection(sqlite3.Connection):
    """Keep transaction ownership with the store while allowing trusted writes."""

    def cursor(self, factory: Any = None) -> sqlite3.Cursor:
        if factory is not None:
            raise relay.RelayIntegrityError(
                "apply handler cannot replace the guarded cursor factory",
                code="handler_transaction_control",
            )
        return _HandlerCursor(self)

    def commit(self) -> None:
        raise relay.RelayIntegrityError(
            "apply handler must not commit the relay transaction",
            code="handler_transaction_control",
        )

    def rollback(self) -> None:
        raise relay.RelayIntegrityError(
            "apply handler must not roll back the relay transaction",
            code="handler_transaction_control",
        )

    def close(self) -> None:
        raise relay.RelayIntegrityError(
            "apply handler must not close the relay connection",
            code="handler_transaction_control",
        )

    def executescript(self, sql_script: str) -> sqlite3.Cursor:
        raise relay.RelayIntegrityError(
            "apply handler must not execute scripts",
            code="handler_transaction_control",
        )

    def execute(self, sql: str, parameters: Any = (), /) -> sqlite3.Cursor:
        return self.cursor().execute(sql, parameters)

    def executemany(self, sql: str, seq_of_parameters: Any, /) -> sqlite3.Cursor:
        return self.cursor().executemany(sql, seq_of_parameters)


_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS relay_meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS relay_devices (
        device_id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        enrolled_at INTEGER NOT NULL,
        disabled_at INTEGER,
        CHECK (length(device_id) BETWEEN 1 AND 128),
        CHECK (length(user_id) BETWEEN 1 AND 128)
    )""",
    """CREATE TABLE IF NOT EXISTS relay_device_keys (
        device_id TEXT NOT NULL,
        key_id TEXT NOT NULL,
        secret BLOB NOT NULL,
        public_key_pem TEXT,
        public_key_fingerprint TEXT,
        issued_at INTEGER NOT NULL,
        expires_at INTEGER,
        revoked INTEGER NOT NULL DEFAULT 0 CHECK (revoked IN (0, 1)),
        revocation_version INTEGER NOT NULL DEFAULT 0,
        revoked_at INTEGER,
        PRIMARY KEY (device_id, key_id),
        FOREIGN KEY (device_id) REFERENCES relay_devices(device_id) ON DELETE RESTRICT,
        CHECK (length(key_id) BETWEEN 1 AND 128),
        CHECK (length(secret) BETWEEN 32 AND 256),
        CHECK (expires_at IS NULL OR expires_at > issued_at),
        CHECK ((revoked = 0 AND revoked_at IS NULL) OR
               (revoked = 1 AND revoked_at IS NOT NULL))
    )""",
    """CREATE TABLE IF NOT EXISTS relay_device_ack_keys (
        device_id TEXT NOT NULL,
        ack_key_id TEXT NOT NULL,
        secret BLOB NOT NULL,
        issued_at INTEGER NOT NULL,
        expires_at INTEGER NOT NULL,
        revoked INTEGER NOT NULL DEFAULT 0 CHECK (revoked IN (0, 1)),
        revocation_version INTEGER NOT NULL DEFAULT 0,
        revoked_at INTEGER,
        PRIMARY KEY (device_id, ack_key_id),
        FOREIGN KEY (device_id) REFERENCES relay_devices(device_id) ON DELETE RESTRICT,
        CHECK (length(ack_key_id) BETWEEN 1 AND 128),
        CHECK (length(secret) BETWEEN 32 AND 256),
        CHECK (expires_at > issued_at),
        CHECK ((revoked = 0 AND revoked_at IS NULL) OR
               (revoked = 1 AND revoked_at IS NOT NULL))
    )""",
    """CREATE TABLE IF NOT EXISTS relay_device_state (
        device_id TEXT PRIMARY KEY,
        last_sequence INTEGER NOT NULL DEFAULT 0,
        FOREIGN KEY (device_id) REFERENCES relay_devices(device_id) ON DELETE RESTRICT,
        CHECK (last_sequence >= 0)
    )""",
    """CREATE TABLE IF NOT EXISTS relay_envelopes (
        envelope_id TEXT PRIMARY KEY,
        device_id TEXT NOT NULL,
        key_id TEXT NOT NULL,
        envelope_json TEXT NOT NULL,
        received_at INTEGER NOT NULL,
        UNIQUE (device_id, envelope_id),
        FOREIGN KEY (device_id, key_id)
            REFERENCES relay_device_keys(device_id, key_id) ON DELETE RESTRICT
    )""",
    """CREATE TABLE IF NOT EXISTS relay_journals (
        device_id TEXT NOT NULL,
        journal_id TEXT NOT NULL,
        sequence INTEGER NOT NULL,
        content_id TEXT NOT NULL UNIQUE,
        envelope_id TEXT NOT NULL,
        entries_digest TEXT NOT NULL,
        journal_json TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('received', 'processed', 'quarantined')),
        received_at INTEGER NOT NULL,
        processed_at INTEGER,
        reason_code TEXT,
        PRIMARY KEY (device_id, journal_id),
        FOREIGN KEY (device_id) REFERENCES relay_devices(device_id) ON DELETE RESTRICT,
        FOREIGN KEY (device_id, envelope_id)
            REFERENCES relay_envelopes(device_id, envelope_id) ON DELETE RESTRICT,
        CHECK (sequence > 0),
        CHECK ((status = 'received' AND processed_at IS NULL AND reason_code IS NULL) OR
               (status = 'processed' AND processed_at IS NOT NULL AND reason_code IS NULL) OR
               (status = 'quarantined' AND processed_at IS NOT NULL AND reason_code IS NOT NULL))
    )""",
    """CREATE TABLE IF NOT EXISTS relay_journal_entries (
        device_id TEXT NOT NULL,
        journal_id TEXT NOT NULL,
        ordinal INTEGER NOT NULL,
        entry_id TEXT NOT NULL,
        request_id TEXT NOT NULL,
        idempotency_key TEXT NOT NULL,
        entry_json TEXT NOT NULL,
        server_entry_id TEXT,
        result_reference TEXT,
        status TEXT NOT NULL DEFAULT 'staged'
            CHECK (status IN ('staged', 'applied', 'duplicate', 'conflict',
                              'quarantined', 'rejected')),
        PRIMARY KEY (device_id, journal_id, ordinal),
        FOREIGN KEY (device_id, journal_id)
            REFERENCES relay_journals(device_id, journal_id) ON DELETE RESTRICT,
        CHECK (ordinal >= 0),
        CHECK ((status = 'staged' AND server_entry_id IS NULL AND
                result_reference IS NULL) OR
               (status <> 'staged' AND server_entry_id IS NOT NULL AND
                result_reference IS NOT NULL))
    )""",
    """CREATE TABLE IF NOT EXISTS relay_acknowledgements (
        ack_id INTEGER PRIMARY KEY AUTOINCREMENT,
        device_id TEXT NOT NULL,
        journal_id TEXT NOT NULL,
        ordinal INTEGER NOT NULL,
        ack_json TEXT NOT NULL,
        signature TEXT,
        source_ack_id INTEGER,
        created_at INTEGER NOT NULL,
        UNIQUE (device_id, journal_id, ordinal),
        FOREIGN KEY (device_id, journal_id, ordinal)
            REFERENCES relay_journal_entries(device_id, journal_id, ordinal)
            ON DELETE RESTRICT,
        FOREIGN KEY (source_ack_id) REFERENCES relay_acknowledgements(ack_id)
            ON DELETE RESTRICT,
        CHECK (signature IS NULL OR length(signature) = 64)
    )""",
    """CREATE TABLE IF NOT EXISTS relay_idempotency_records (
        idempotency_key TEXT PRIMARY KEY,
        request_id TEXT NOT NULL,
        server_entry_id TEXT NOT NULL,
        result_reference TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('applied', 'rejected')),
        ack_id INTEGER NOT NULL UNIQUE,
        created_at INTEGER NOT NULL,
        FOREIGN KEY (ack_id) REFERENCES relay_acknowledgements(ack_id) ON DELETE RESTRICT
    )""",
    """CREATE TABLE IF NOT EXISTS relay_conflicts (
        conflict_id TEXT PRIMARY KEY,
        conflict_json TEXT NOT NULL,
        original_ack_id INTEGER NOT NULL,
        incoming_ack_id INTEGER NOT NULL UNIQUE,
        detected_at INTEGER NOT NULL,
        FOREIGN KEY (original_ack_id) REFERENCES relay_acknowledgements(ack_id)
            ON DELETE RESTRICT,
        FOREIGN KEY (incoming_ack_id) REFERENCES relay_acknowledgements(ack_id)
            ON DELETE RESTRICT
    )""",
    """CREATE TABLE IF NOT EXISTS relay_quarantine (
        quarantine_id TEXT PRIMARY KEY,
        quarantine_json TEXT NOT NULL,
        ack_id INTEGER NOT NULL UNIQUE,
        created_at INTEGER NOT NULL,
        FOREIGN KEY (ack_id) REFERENCES relay_acknowledgements(ack_id) ON DELETE RESTRICT
    )""",
    """CREATE TABLE IF NOT EXISTS relay_leases (
        lease_name TEXT PRIMARY KEY,
        owner TEXT NOT NULL,
        token_hash TEXT NOT NULL,
        fencing_token INTEGER NOT NULL,
        acquired_at INTEGER NOT NULL,
        expires_at INTEGER NOT NULL,
        released_at INTEGER,
        CHECK (fencing_token > 0),
        CHECK (expires_at > acquired_at),
        CHECK (released_at IS NULL OR released_at >= acquired_at)
    )""",
    """CREATE INDEX IF NOT EXISTS relay_journals_pending_idx
        ON relay_journals(status, received_at, device_id, sequence)""",
    """CREATE INDEX IF NOT EXISTS relay_entries_identity_idx
        ON relay_journal_entries(device_id, entry_id, request_id)""",
    """CREATE INDEX IF NOT EXISTS relay_ack_keys_active_idx
        ON relay_device_ack_keys(device_id, revoked, expires_at, issued_at)""",
    """CREATE INDEX IF NOT EXISTS relay_ack_source_idx
        ON relay_acknowledgements(source_ack_id)""",
)


def _execute(connection: sqlite3.Connection, sql: str,
             parameters: Any = ()) -> sqlite3.Cursor:
    """Internal parameterized execution, independent of handler guards."""
    cursor = sqlite3.Cursor(connection)
    cursor.row_factory = connection.row_factory
    return cursor.execute(sql, parameters)


def _canonical(value: Mapping[str, Any], *, envelope: bool = False) -> str:
    return relay.canonical_json(
        value, max_bytes=relay.MAX_ENVELOPE_BYTES if envelope else relay.MAX_MESSAGE_BYTES,
    )


def _der_item(data: bytes, offset: int = 0) -> tuple[int, int, int]:
    if offset + 2 > len(data):
        raise ValueError("truncated DER")
    tag = data[offset]
    length = data[offset + 1]
    offset += 2
    if length & 0x80:
        count = length & 0x7F
        if count == 0 or count > 4 or offset + count > len(data):
            raise ValueError("invalid DER length")
        length = int.from_bytes(data[offset:offset + count], "big")
        offset += count
    end = offset + length
    if end > len(data):
        raise ValueError("truncated DER value")
    return tag, offset, end


def _normalise_public_key(value: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    if value is None:
        return None, None
    if not isinstance(value, str):
        raise relay.RelayValidationError("public_key_pem must be text")
    if len(value) > 16 * 1024:
        raise relay.RelayValidationError("public_key_pem exceeds its size limit")
    value = value.replace("\r\n", "\n")
    match = _PEM_RE.fullmatch(value)
    if not match:
        raise relay.RelayValidationError("public_key_pem must be a SubjectPublicKeyInfo PEM")
    try:
        der = base64.b64decode("".join(match.group(1).split()), validate=True)
        tag, start, end = _der_item(der)
        if tag != 0x30 or end != len(der):
            raise ValueError("not one DER sequence")
        algorithm_tag, _, algorithm_end = _der_item(der, start)
        bit_tag, bit_start, bit_end = _der_item(der, algorithm_end)
        if algorithm_tag != 0x30 or bit_tag != 0x03 or bit_end != end:
            raise ValueError("not a public-key structure")
        if bit_end - bit_start < 2 or der[bit_start] != 0:
            raise ValueError("invalid public-key bit string")
    except (ValueError, binascii.Error) as exc:
        raise relay.RelayValidationError("public_key_pem is not valid DER") from exc
    body = base64.b64encode(der).decode("ascii")
    lines = "\n".join(body[index:index + 64] for index in range(0, len(body), 64))
    pem = f"-----BEGIN PUBLIC KEY-----\n{lines}\n-----END PUBLIC KEY-----\n"
    return pem, "sha256:" + hashlib.sha256(der).hexdigest()


def _token_hash(token: str) -> str:
    return "sha256:" + hashlib.sha256(token.encode("ascii")).hexdigest()


class SQLiteRelayServer(relay.RelayServer):
    """Durable, thread-safe relay server compatible with ``MemoryTransport``.

    Journal staging is a separate committed transaction from apply.  Apply uses
    ``BEGIN IMMEDIATE`` and persists unsigned ACK payloads atomically with the
    domain mutation, idempotency record, server entry ID, result reference, and
    sequence.  ACK signatures are generated and committed only afterwards.
    """

    def __init__(self, database_path: str | os.PathLike[str],
                 acknowledgement_secret: bytes, apply_handler: RelayApplyHandler, *,
                 clock: Optional[Callable[[], int]] = None,
                 busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS) -> None:
        raw_path = os.fspath(database_path)
        if not isinstance(raw_path, str) or not raw_path or raw_path == ":memory:":
            raise relay.RelayValidationError("a file-backed SQLite path is required")
        if raw_path.startswith("file:"):
            raise relay.RelayValidationError("SQLite URI paths are not accepted")
        if isinstance(busy_timeout_ms, bool) or not isinstance(busy_timeout_ms, int):
            raise relay.RelayValidationError("busy_timeout_ms must be an integer")
        if not 1 <= busy_timeout_ms <= 60_000:
            raise relay.RelayValidationError("busy_timeout_ms must be between 1 and 60000")
        if not callable(apply_handler):
            raise relay.RelayValidationError("apply_handler must be callable")
        path = Path(raw_path).expanduser().absolute()
        if not path.parent.is_dir():
            raise FileNotFoundError(f"SQLite parent directory does not exist: {path.parent}")
        self._database_path = path
        self._ack_secret = relay._secret(
            acknowledgement_secret, "server acknowledgement secret",
        )
        self._apply_handler = apply_handler
        self._clock = clock
        self._busy_timeout_ms = busy_timeout_ms
        self._initialise()

    @property
    def database_path(self) -> Path:
        return self._database_path

    def _connect(self, *, handler: bool = False) -> sqlite3.Connection:
        factory = _HandlerConnection if handler else sqlite3.Connection
        connection = sqlite3.connect(
            str(self._database_path), timeout=self._busy_timeout_ms / 1000,
            isolation_level=None, factory=factory,
        )
        connection.row_factory = sqlite3.Row
        _execute(connection, "PRAGMA foreign_keys = ON")
        _execute(connection, f"PRAGMA busy_timeout = {self._busy_timeout_ms}")
        _execute(connection, "PRAGMA synchronous = FULL")
        return connection

    @contextmanager
    def _write_transaction(self, *, handler: bool = False) -> Iterator[sqlite3.Connection]:
        connection = self._connect(handler=handler)
        try:
            _execute(connection, "BEGIN IMMEDIATE")
            yield connection
            sqlite3.Connection.commit(connection)
        except BaseException:
            if connection.in_transaction:
                sqlite3.Connection.rollback(connection)
            raise
        finally:
            sqlite3.Connection.close(connection)

    @contextmanager
    def _read_transaction(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            _execute(connection, "BEGIN")
            yield connection
            sqlite3.Connection.commit(connection)
        except BaseException:
            if connection.in_transaction:
                sqlite3.Connection.rollback(connection)
            raise
        finally:
            sqlite3.Connection.close(connection)

    def _initialise(self) -> None:
        connection = self._connect()
        try:
            mode = _execute(connection, "PRAGMA journal_mode = WAL").fetchone()[0]
            if str(mode).lower() != "wal":
                raise relay.RelayIntegrityError(
                    "SQLite WAL mode could not be enabled", code="wal_unavailable",
                )
        finally:
            sqlite3.Connection.close(connection)
        with self._write_transaction() as connection:
            _execute(connection, _SCHEMA[0])
            row = _execute(
                connection, "SELECT value FROM relay_meta WHERE key = 'schema_version'",
            ).fetchone()
            if row is not None and row[0] != str(SCHEMA_VERSION):
                raise relay.RelayIntegrityError(
                    "unsupported relay store schema version", code="schema_version_mismatch",
                )
            for statement in _SCHEMA[1:]:
                _execute(connection, statement)
            if row is None:
                _execute(
                    connection, "INSERT INTO relay_meta(key, value) VALUES ('schema_version', ?)",
                    (str(SCHEMA_VERSION),),
                )
        if os.name == "posix":
            for suffix in ("", "-wal", "-shm"):
                try:
                    os.chmod(str(self._database_path) + suffix, 0o600)
                except OSError:
                    pass

    @staticmethod
    def _device_from_row(row: sqlite3.Row) -> DeviceEnrolment:
        return DeviceEnrolment(
            device_id=row["device_id"], user_id=row["user_id"],
            enrolled_at=row["enrolled_at"], disabled_at=row["disabled_at"],
        )

    @staticmethod
    def _key_from_row(row: sqlite3.Row) -> DeviceKey:
        return DeviceKey(
            device_id=row["device_id"], key_id=row["key_id"],
            issued_at=row["issued_at"], expires_at=row["expires_at"],
            revoked=bool(row["revoked"]), revocation_version=row["revocation_version"],
            revoked_at=row["revoked_at"], public_key_pem=row["public_key_pem"],
            public_key_fingerprint=row["public_key_fingerprint"],
        )

    @staticmethod
    def _ack_key_from_row(row: sqlite3.Row) -> DeviceACKKey:
        return DeviceACKKey(
            device_id=row["device_id"], ack_key_id=row["ack_key_id"],
            issued_at=row["issued_at"], expires_at=row["expires_at"],
            revoked=bool(row["revoked"]), revocation_version=row["revocation_version"],
            revoked_at=row["revoked_at"],
        )

    @staticmethod
    def _journal_state_from_row(row: sqlite3.Row) -> JournalState:
        return JournalState(
            device_id=row["device_id"], journal_id=row["journal_id"],
            sequence=row["sequence"], content_id=row["content_id"],
            status=row["status"], received_at=row["received_at"],
            processed_at=row["processed_at"], reason_code=row["reason_code"],
        )

    def register_device(self, device_id: str, user_id: str, *,
                        now: Optional[int] = None) -> DeviceEnrolment:
        device_id = relay._identifier(device_id, "device_id")
        user_id = relay._text(user_id, "user_id", maximum=relay.MAX_ID_LENGTH)
        current_time = relay._now(self._clock) if now is None else relay._unix_seconds(now, "now")
        with self._write_transaction() as connection:
            row = _execute(
                connection, "SELECT * FROM relay_devices WHERE device_id = ?", (device_id,),
            ).fetchone()
            if row is not None:
                if row["user_id"] != user_id:
                    raise relay.RelayConflictError(
                        "device_id is already enrolled to another user",
                        code="device_id_conflict",
                    )
                if row["disabled_at"] is not None:
                    raise relay.RelayAuthorizationError(
                        "device enrolment is disabled", code="device_disabled",
                    )
                return self._device_from_row(row)
            _execute(
                connection,
                "INSERT INTO relay_devices(device_id, user_id, enrolled_at) VALUES (?, ?, ?)",
                (device_id, user_id, current_time),
            )
            _execute(
                connection,
                "INSERT INTO relay_device_state(device_id, last_sequence) VALUES (?, 0)",
                (device_id,),
            )
            row = _execute(
                connection, "SELECT * FROM relay_devices WHERE device_id = ?", (device_id,),
            ).fetchone()
            return self._device_from_row(row)

    def get_device(self, device_id: str) -> Optional[DeviceEnrolment]:
        device_id = relay._identifier(device_id, "device_id")
        with self._read_transaction() as connection:
            row = _execute(
                connection, "SELECT * FROM relay_devices WHERE device_id = ?", (device_id,),
            ).fetchone()
            return None if row is None else self._device_from_row(row)

    def enrolled_devices(self, limit: int = 500) -> tuple[DeviceEnrolment, ...]:
        """List enrolment metadata without exposing device secrets."""
        limit = relay._integer(limit, "limit", minimum=1, maximum=1_000)
        with self._read_transaction() as connection:
            rows = _execute(
                connection,
                """SELECT * FROM relay_devices
                   ORDER BY enrolled_at, device_id LIMIT ?""",
                (limit,),
            ).fetchall()
            return tuple(self._device_from_row(row) for row in rows)

    def enroll_key(self, device_id: str, secret: bytes, *, key_id: Optional[str] = None,
                   public_key_pem: Optional[str] = None, expires_at: Optional[int] = None,
                   now: Optional[int] = None) -> DeviceKey:
        device_id = relay._identifier(device_id, "device_id")
        secret = relay._secret(secret, "device secret")
        current_time = relay._now(self._clock) if now is None else relay._unix_seconds(now, "now")
        if expires_at is not None:
            expires_at = relay._unix_seconds(expires_at, "key expires_at")
            if expires_at <= current_time:
                raise relay.RelayValidationError("key expires_at must be in the future")
        public_key_pem, fingerprint = _normalise_public_key(public_key_pem)
        if key_id is None:
            key_id = "key-" + secrets.token_hex(16)
        else:
            key_id = relay._identifier(key_id, "key_id")
        with self._write_transaction() as connection:
            device = _execute(
                connection, "SELECT * FROM relay_devices WHERE device_id = ?", (device_id,),
            ).fetchone()
            if device is None:
                raise relay.RelayAuthorizationError(
                    "device enrolment is unknown", code="unknown_device",
                )
            if device["disabled_at"] is not None:
                raise relay.RelayAuthorizationError(
                    "device enrolment is disabled", code="device_disabled",
                )
            if _execute(
                connection,
                "SELECT 1 FROM relay_device_keys WHERE device_id = ? AND key_id = ?",
                (device_id, key_id),
            ).fetchone() is not None:
                raise relay.RelayConflictError(
                    "key_id is already enrolled", code="key_id_conflict",
                )
            _execute(
                connection,
                """INSERT INTO relay_device_keys(
                       device_id, key_id, secret, public_key_pem,
                       public_key_fingerprint, issued_at, expires_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (device_id, key_id, secret, public_key_pem, fingerprint,
                 current_time, expires_at),
            )
            row = _execute(
                connection,
                "SELECT * FROM relay_device_keys WHERE device_id = ? AND key_id = ?",
                (device_id, key_id),
            ).fetchone()
            return self._key_from_row(row)

    def get_key(self, device_id: str, key_id: str) -> Optional[DeviceKey]:
        device_id = relay._identifier(device_id, "device_id")
        key_id = relay._identifier(key_id, "key_id")
        with self._read_transaction() as connection:
            row = _execute(
                connection,
                "SELECT * FROM relay_device_keys WHERE device_id = ? AND key_id = ?",
                (device_id, key_id),
            ).fetchone()
            return None if row is None else self._key_from_row(row)

    def enroll_ack_key(self, device_id: str, secret: bytes, *,
                       ack_key_id: Optional[str] = None,
                       expires_at: Optional[int] = None,
                       now: Optional[int] = None) -> DeviceACKKey:
        """Atomically activate a device ACK key and retire older signing keys.

        Historical ACK signatures remain verifiable by their signed key ID.
        Provisioning always rotates when a prior key exists, avoiding a window
        with two simultaneously valid ACK signing keys.
        """
        device_id = relay._identifier(device_id, "device_id")
        secret = relay._secret(secret, "device acknowledgement secret")
        current_time = relay._now(self._clock) if now is None else relay._unix_seconds(now, "now")
        if expires_at is None:
            raise relay.RelayValidationError("ack key expires_at is required")
        expires_at = relay._unix_seconds(expires_at, "ack key expires_at")
        if expires_at <= current_time:
            raise relay.RelayValidationError("ack key expires_at must be in the future")
        if ack_key_id is None:
            ack_key_id = "ack-" + secrets.token_hex(16)
        else:
            ack_key_id = relay._identifier(ack_key_id, "ack_key_id")
        with self._write_transaction() as connection:
            device = _execute(
                connection, "SELECT * FROM relay_devices WHERE device_id = ?", (device_id,),
            ).fetchone()
            if device is None:
                raise relay.RelayAuthorizationError(
                    "device enrolment is unknown", code="unknown_device",
                )
            if device["disabled_at"] is not None:
                raise relay.RelayAuthorizationError(
                    "device enrolment is disabled", code="device_disabled",
                )
            if _execute(
                connection,
                "SELECT 1 FROM relay_device_ack_keys WHERE device_id = ? AND ack_key_id = ?",
                (device_id, ack_key_id),
            ).fetchone() is not None:
                raise relay.RelayConflictError(
                    "ack_key_id is already enrolled", code="key_id_conflict",
                )
            _execute(
                connection,
                """UPDATE relay_device_ack_keys
                   SET revoked = 1, revocation_version = revocation_version + 1,
                       revoked_at = ?
                   WHERE device_id = ? AND revoked = 0""",
                (current_time, device_id),
            )
            _execute(
                connection,
                """INSERT INTO relay_device_ack_keys(
                       device_id, ack_key_id, secret, issued_at, expires_at
                   ) VALUES (?, ?, ?, ?, ?)""",
                (device_id, ack_key_id, secret, current_time, expires_at),
            )
            row = _execute(
                connection,
                "SELECT * FROM relay_device_ack_keys WHERE device_id = ? AND ack_key_id = ?",
                (device_id, ack_key_id),
            ).fetchone()
            return self._ack_key_from_row(row)

    # A descriptive alias for administrators rotating an existing provision.
    rotate_ack_key = enroll_ack_key

    def get_ack_key(self, device_id: str, ack_key_id: str) -> Optional[DeviceACKKey]:
        device_id = relay._identifier(device_id, "device_id")
        ack_key_id = relay._identifier(ack_key_id, "ack_key_id")
        with self._read_transaction() as connection:
            row = _execute(
                connection,
                "SELECT * FROM relay_device_ack_keys WHERE device_id = ? AND ack_key_id = ?",
                (device_id, ack_key_id),
            ).fetchone()
            return None if row is None else self._ack_key_from_row(row)

    def ack_keys(self, device_id: str) -> tuple[DeviceACKKey, ...]:
        device_id = relay._identifier(device_id, "device_id")
        with self._read_transaction() as connection:
            rows = _execute(
                connection,
                "SELECT * FROM relay_device_ack_keys WHERE device_id = ? ORDER BY issued_at, ack_key_id",
                (device_id,),
            ).fetchall()
            return tuple(self._ack_key_from_row(row) for row in rows)

    def active_ack_key(self, device_id: str, *, now: Optional[int] = None) -> Optional[DeviceACKKey]:
        device_id = relay._identifier(device_id, "device_id")
        current_time = relay._now(self._clock) if now is None else relay._unix_seconds(now, "now")
        with self._read_transaction() as connection:
            row = self._active_ack_key_on(connection, device_id, current_time)
            return None if row is None else self._ack_key_from_row(row)

    def active_ack_key_secret(self, device_id: str, ack_key_id: str, *,
                              now: Optional[int] = None) -> Optional[tuple[DeviceACKKey, bytes]]:
        """Return the requested key and secret only if it is the active key.

        The exact key comparison prevents a retired or expired staged batch from
        being signed again merely because another key is currently active.
        Metadata and secret are read in one snapshot for upload-time validation.
        """
        device_id = relay._identifier(device_id, "device_id")
        ack_key_id = relay._identifier(ack_key_id, "ack_key_id")
        current_time = relay._now(self._clock) if now is None else relay._unix_seconds(now, "now")
        with self._read_transaction() as connection:
            row = self._active_ack_key_on(connection, device_id, current_time)
            if row is None or row["ack_key_id"] != ack_key_id:
                return None
            return self._ack_key_from_row(row), bytes(row["secret"])

    def ack_secret(self, device_id: str, ack_key_id: str) -> bytes:
        """Internal-only lookup for signing or verifying device-bound evidence."""
        device_id = relay._identifier(device_id, "device_id")
        ack_key_id = relay._identifier(ack_key_id, "ack_key_id")
        with self._read_transaction() as connection:
            secret = self._ack_secret_on(connection, device_id, ack_key_id)
        if secret is None:
            raise relay.RelayAuthenticationError(
                "device acknowledgement key is unknown", code="unknown_ack_key",
            )
        return secret

    def revoke_key(self, device_id: str, key_id: str, *,
                   now: Optional[int] = None) -> DeviceKey:
        device_id = relay._identifier(device_id, "device_id")
        key_id = relay._identifier(key_id, "key_id")
        current_time = relay._now(self._clock) if now is None else relay._unix_seconds(now, "now")
        with self._write_transaction() as connection:
            row = _execute(
                connection,
                "SELECT * FROM relay_device_keys WHERE device_id = ? AND key_id = ?",
                (device_id, key_id),
            ).fetchone()
            if row is None:
                raise relay.RelayAuthorizationError(
                    "device key is unknown", code="unknown_device",
                )
            if not row["revoked"]:
                _execute(
                    connection,
                    """UPDATE relay_device_keys
                       SET revoked = 1, revocation_version = revocation_version + 1,
                           revoked_at = ?
                       WHERE device_id = ? AND key_id = ?""",
                    (current_time, device_id, key_id),
                )
                row = _execute(
                    connection,
                    "SELECT * FROM relay_device_keys WHERE device_id = ? AND key_id = ?",
                    (device_id, key_id),
                ).fetchone()
            return self._key_from_row(row)

    def revoke_device(self, device_id: str, *, now: Optional[int] = None) -> int:
        device_id = relay._identifier(device_id, "device_id")
        current_time = relay._now(self._clock) if now is None else relay._unix_seconds(now, "now")
        with self._write_transaction() as connection:
            row = _execute(
                connection, "SELECT * FROM relay_devices WHERE device_id = ?", (device_id,),
            ).fetchone()
            if row is None:
                raise relay.RelayAuthorizationError(
                    "device enrolment is unknown", code="unknown_device",
                )
            if row["disabled_at"] is not None:
                return 0
            changed = _execute(
                connection,
                """UPDATE relay_device_keys
                   SET revoked = 1, revocation_version = revocation_version + 1,
                       revoked_at = ?
                   WHERE device_id = ? AND revoked = 0""",
                (current_time, device_id),
            ).rowcount
            changed += _execute(
                connection,
                """UPDATE relay_device_ack_keys
                   SET revoked = 1, revocation_version = revocation_version + 1,
                       revoked_at = ?
                   WHERE device_id = ? AND revoked = 0""",
                (current_time, device_id),
            ).rowcount
            _execute(
                connection,
                "UPDATE relay_devices SET disabled_at = ? WHERE device_id = ?",
                (current_time, device_id),
            )
            return changed

    def _secret_on(self, connection: sqlite3.Connection,
                   device_id: str, key_id: str) -> Optional[bytes]:
        row = _execute(
            connection,
            """SELECT k.secret FROM relay_device_keys k
               JOIN relay_devices d ON d.device_id = k.device_id
               WHERE k.device_id = ? AND k.key_id = ?""",
            (device_id, key_id),
        ).fetchone()
        return None if row is None else bytes(row["secret"])

    def _revocation_on(self, connection: sqlite3.Connection,
                       device_id: str, key_id: str) -> Optional[relay.RevocationState]:
        row = _execute(
            connection,
            """SELECT k.revoked, k.revocation_version, d.disabled_at
               FROM relay_device_keys k
               JOIN relay_devices d ON d.device_id = k.device_id
               WHERE k.device_id = ? AND k.key_id = ?""",
            (device_id, key_id),
        ).fetchone()
        if row is None:
            return None
        return relay.RevocationState(
            bool(row["revoked"]) or row["disabled_at"] is not None,
            row["revocation_version"],
        )

    def _ack_secret_on(self, connection: sqlite3.Connection,
                       device_id: str, ack_key_id: str) -> Optional[bytes]:
        row = _execute(
            connection,
            "SELECT secret FROM relay_device_ack_keys WHERE device_id = ? AND ack_key_id = ?",
            (device_id, ack_key_id),
        ).fetchone()
        return None if row is None else bytes(row["secret"])

    def _active_ack_key_on(self, connection: sqlite3.Connection,
                           device_id: str, now: int) -> Optional[sqlite3.Row]:
        return _execute(
            connection,
            """SELECT k.* FROM relay_device_ack_keys k
               JOIN relay_devices d ON d.device_id = k.device_id
               WHERE k.device_id = ? AND k.revoked = 0 AND k.expires_at > ?
                 AND d.disabled_at IS NULL
               ORDER BY k.issued_at DESC, k.ack_key_id DESC LIMIT 1""",
            (device_id, now),
        ).fetchone()

    def _has_ack_keys_on(self, connection: sqlite3.Connection, device_id: str) -> bool:
        return _execute(
            connection,
            "SELECT 1 FROM relay_device_ack_keys WHERE device_id = ? LIMIT 1",
            (device_id,),
        ).fetchone() is not None

    def _verify_envelope_on(self, connection: sqlite3.Connection,
                            envelope: relay.DeviceEnvelope,
                            now: int) -> relay.DeviceEnvelope:
        key = _execute(
            connection,
            """SELECT k.expires_at, d.user_id
               FROM relay_device_keys k
               JOIN relay_devices d ON d.device_id = k.device_id
               WHERE k.device_id = ? AND k.key_id = ?""",
            (envelope.device_id, envelope.key_id),
        ).fetchone()
        if key is not None and key["expires_at"] is not None and now >= key["expires_at"]:
            raise relay.RelayAuthorizationError(
                "device key has expired", code="device_key_expired",
            )
        verified = relay.verify_envelope(
            envelope,
            lambda device_id, key_id: self._secret_on(connection, device_id, key_id),
            lambda device_id, key_id: self._revocation_on(connection, device_id, key_id),
            now=now,
        )
        if key is None:
            raise relay.RelayAuthenticationError(
                "device key is unknown", code="unknown_device",
            )
        if key["user_id"] != verified.user_id:
            raise relay.RelayAuthorizationError(
                "device identity does not match its enrolled user",
                code="device_identity_mismatch",
            )
        return verified

    def _verify_on(self, connection: sqlite3.Connection, envelope: relay.DeviceEnvelope,
                   journal: relay.Journal, now: int) -> relay.Journal:
        verified = self._verify_envelope_on(connection, envelope, now)
        secret = self._secret_on(connection, envelope.device_id, envelope.key_id)
        if secret is None:
            raise relay.RelayAuthenticationError(
                "device key is unknown", code="unknown_device",
            )
        return relay.verify_journal(journal, verified, secret)

    def verify_envelope(self, envelope: Any, *, now: Optional[int] = None) -> relay.DeviceEnvelope:
        """Authenticate an envelope without staging a journal."""
        if not isinstance(envelope, relay.DeviceEnvelope):
            envelope = relay.DeviceEnvelope.from_mapping(envelope)
        current_time = relay._now(self._clock) if now is None else relay._unix_seconds(now, "now")
        with self._read_transaction() as connection:
            return self._verify_envelope_on(connection, envelope, current_time)

    def receipt_for_envelope(self, envelope: Any, journal_id: str) -> relay.JournalReceipt:
        """Return a receipt only for the device authenticated by the envelope."""
        verified = self.verify_envelope(envelope)
        return self.receipt(verified.device_id, journal_id)

    @staticmethod
    def _parse_wire(envelope: Any, journal: Any) -> tuple[relay.DeviceEnvelope, relay.Journal]:
        if not isinstance(envelope, relay.DeviceEnvelope):
            envelope = relay.DeviceEnvelope.from_mapping(envelope)
        if not isinstance(journal, relay.Journal):
            journal = relay.Journal.from_mapping(journal)
        return envelope, journal

    def _stage(self, envelope: relay.DeviceEnvelope, journal: relay.Journal, now: int) -> str:
        envelope_json = _canonical(envelope.to_dict(), envelope=True)
        journal_json = _canonical(journal.to_dict())
        with self._write_transaction() as connection:
            self._verify_on(connection, envelope, journal, now)
            existing_envelope = _execute(
                connection, "SELECT envelope_json FROM relay_envelopes WHERE envelope_id = ?",
                (envelope.content_id,),
            ).fetchone()
            if existing_envelope is None:
                _execute(
                    connection,
                    """INSERT INTO relay_envelopes(
                           envelope_id, device_id, key_id, envelope_json, received_at
                       ) VALUES (?, ?, ?, ?, ?)""",
                    (envelope.content_id, envelope.device_id, envelope.key_id,
                     envelope_json, now),
                )
            elif existing_envelope["envelope_json"] != envelope_json:
                raise relay.RelayIntegrityError(
                    "stored envelope does not match its content identifier",
                    code="stored_envelope_mismatch",
                )
            existing = _execute(
                connection,
                "SELECT content_id, status FROM relay_journals WHERE device_id = ? AND journal_id = ?",
                (journal.device_id, journal.journal_id),
            ).fetchone()
            if existing is not None:
                if existing["content_id"] != journal.content_id:
                    raise relay.RelayConflictError(
                        "journal_id was reused with different content",
                        code="journal_id_conflict",
                    )
                return existing["status"]
            _execute(
                connection,
                """INSERT INTO relay_journals(
                       device_id, journal_id, sequence, content_id, envelope_id,
                       entries_digest, journal_json, status, received_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, 'received', ?)""",
                (journal.device_id, journal.journal_id, journal.sequence,
                 journal.content_id, journal.envelope_id, journal.entries_digest,
                 journal_json, now),
            )
            for ordinal, entry in enumerate(journal.entries):
                _execute(
                    connection,
                    """INSERT INTO relay_journal_entries(
                           device_id, journal_id, ordinal, entry_id, request_id,
                           idempotency_key, entry_json
                       ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (journal.device_id, journal.journal_id, ordinal, entry.entry_id,
                     entry.request_id, entry.idempotency_key, _canonical(entry.to_dict())),
                )
            return "received"

    @staticmethod
    def _unsigned_ack(row: sqlite3.Row) -> relay.Acknowledgement:
        return relay.Acknowledgement.from_mapping(relay.parse_json(row["ack_json"]))

    def _signed_ack(self, row: sqlite3.Row,
                    connection: Optional[sqlite3.Connection] = None) -> relay.Acknowledgement:
        if connection is None:
            with self._read_transaction() as opened:
                return self._signed_ack(row, opened)
        value = relay.parse_json(row["ack_json"])
        if row["signature"] is not None:
            value["signature"] = row["signature"]
        acknowledgement = relay.Acknowledgement.from_mapping(value)
        if acknowledgement.ack_key_id is None:
            return relay.verify_acknowledgement(acknowledgement, self._ack_secret)
        key = _execute(
            connection,
            """SELECT * FROM relay_device_ack_keys
               WHERE device_id = ? AND ack_key_id = ?""",
            (acknowledgement.device_id, acknowledgement.ack_key_id),
        ).fetchone()
        if key is None:
            raise relay.RelayIntegrityError(
                "acknowledgement signing key is unknown", code="unknown_ack_key",
            )
        secret = bytes(key["secret"])
        return relay.verify_device_acknowledgement(
            acknowledgement, secret, device_id=acknowledgement.device_id,
            ack_key_id=acknowledgement.ack_key_id, expires_at=key["expires_at"],
        )

    def _ack_payload(self, envelope: relay.DeviceEnvelope, journal: relay.Journal,
                     entry: relay.JournalEntry, server_entry_id: str, status: str,
                     timestamp: str, result_reference: str, *,
                     reason_code: Optional[str] = None,
                     reason_detail: Optional[str] = None) -> relay.Acknowledgement:
        return relay.Acknowledgement(
            device_id=envelope.device_id, journal_id=journal.journal_id,
            sequence=journal.sequence, entry_id=entry.entry_id,
            server_entry_id=server_entry_id, status=status, timestamp=timestamp,
            result_reference=result_reference, request_id=entry.request_id,
            reason_code=reason_code, reason_detail=reason_detail,
        )

    def _store_ack(self, connection: sqlite3.Connection, envelope: relay.DeviceEnvelope,
                   journal: relay.Journal, entry: relay.JournalEntry, ordinal: int,
                   acknowledgement: relay.Acknowledgement, now: int, *,
                   source_ack_id: Optional[int] = None) -> int:
        payload = _canonical(acknowledgement.to_dict(), envelope=True)
        cursor = _execute(
            connection,
            """INSERT INTO relay_acknowledgements(
                   device_id, journal_id, ordinal, ack_json, source_ack_id, created_at
               ) VALUES (?, ?, ?, ?, ?, ?)""",
            (envelope.device_id, journal.journal_id, ordinal, payload, source_ack_id, now),
        )
        ack_id = cursor.lastrowid
        changed = _execute(
            connection,
            """UPDATE relay_journal_entries
               SET server_entry_id = ?, result_reference = ?, status = ?
               WHERE device_id = ? AND journal_id = ? AND ordinal = ?""",
            (acknowledgement.server_entry_id, acknowledgement.result_reference,
             acknowledgement.status, envelope.device_id, journal.journal_id, ordinal),
        ).rowcount
        if changed != 1:
            raise relay.RelayIntegrityError(
                "journal entry disappeared during apply", code="entry_missing",
            )
        return ack_id

    def _exact_ack(self, connection: sqlite3.Connection, device_id: str,
                   entry: relay.JournalEntry) -> Optional[sqlite3.Row]:
        return _execute(
            connection,
            """SELECT a.* FROM relay_acknowledgements a
               JOIN relay_journal_entries e
                 ON e.device_id = a.device_id AND e.journal_id = a.journal_id
                    AND e.ordinal = a.ordinal
               WHERE e.device_id = ? AND e.entry_id = ? AND e.request_id = ?
               ORDER BY a.ack_id LIMIT 1""",
            (device_id, entry.entry_id, entry.request_id),
        ).fetchone()

    def _prior_entry_ack(self, connection: sqlite3.Connection, device_id: str,
                         entry_id: str) -> Optional[sqlite3.Row]:
        return _execute(
            connection,
            """SELECT a.* FROM relay_acknowledgements a
               JOIN relay_journal_entries e
                 ON e.device_id = a.device_id AND e.journal_id = a.journal_id
                    AND e.ordinal = a.ordinal
               WHERE e.device_id = ? AND e.entry_id = ?
               ORDER BY a.ack_id LIMIT 1""",
            (device_id, entry_id),
        ).fetchone()

    def _ack_entry(self, connection: sqlite3.Connection,
                   ack_id: int) -> tuple[sqlite3.Row, relay.JournalEntry]:
        row = _execute(
            connection,
            """SELECT e.* FROM relay_journal_entries e
               JOIN relay_acknowledgements a
                 ON a.device_id = e.device_id AND a.journal_id = e.journal_id
                    AND a.ordinal = e.ordinal
               WHERE a.ack_id = ?""",
            (ack_id,),
        ).fetchone()
        if row is None:
            raise relay.RelayIntegrityError(
                "acknowledgement has no journal entry", code="entry_missing",
            )
        return row, relay.JournalEntry.from_mapping(relay.parse_json(row["entry_json"]))

    def _conflict_side(self, connection: sqlite3.Connection,
                       ack_id: int) -> relay.ConflictSide:
        row, entry = self._ack_entry(connection, ack_id)
        acknowledgement = self._unsigned_ack(_execute(
            connection, "SELECT * FROM relay_acknowledgements WHERE ack_id = ?", (ack_id,),
        ).fetchone())
        return relay.ConflictSide(
            device_id=row["device_id"], journal_id=row["journal_id"],
            sequence=acknowledgement.sequence, entry_id=entry.entry_id,
            entity=entry.entity, operation=entry.operation, payload=entry.payload,
            base_revision=entry.base_revision, idempotency_key=entry.idempotency_key,
            request_id=entry.request_id,
            server_entry_id=acknowledgement.server_entry_id,
            result_reference=acknowledgement.result_reference,
        )

    def _incoming_side(self, envelope: relay.DeviceEnvelope, journal: relay.Journal,
                       entry: relay.JournalEntry, server_entry_id: str) -> relay.ConflictSide:
        return relay.ConflictSide(
            device_id=envelope.device_id, journal_id=journal.journal_id,
            sequence=journal.sequence, entry_id=entry.entry_id,
            entity=entry.entity, operation=entry.operation, payload=entry.payload,
            base_revision=entry.base_revision, idempotency_key=entry.idempotency_key,
            request_id=entry.request_id, server_entry_id=server_entry_id,
            result_reference=None,
        )

    def _store_conflict(self, connection: sqlite3.Connection, envelope: relay.DeviceEnvelope,
                        journal: relay.Journal, entry: relay.JournalEntry, ordinal: int,
                        original_ack_id: int, timestamp: str, now: int,
                        reason_code: str) -> int:
        incoming_id = self._server_entry_id(envelope, journal, entry)
        original = self._conflict_side(connection, original_ack_id)
        record = relay.ConflictReviewRecord(
            conflict_id=relay.content_id({
                "original_server_entry_id": original.server_entry_id,
                "incoming_server_entry_id": incoming_id,
                "original_request_id": original.request_id,
                "incoming_request_id": entry.request_id,
                "idempotency_key": entry.idempotency_key,
            }),
            detected_at=timestamp, original=original,
            incoming=self._incoming_side(envelope, journal, entry, incoming_id),
        )
        acknowledgement = self._ack_payload(
            envelope, journal, entry, incoming_id, "conflict", timestamp,
            "conflict:" + record.conflict_id, reason_code=reason_code,
        )
        ack_id = self._store_ack(
            connection, envelope, journal, entry, ordinal, acknowledgement, now,
        )
        _execute(
            connection,
            """INSERT INTO relay_conflicts(
                   conflict_id, conflict_json, original_ack_id, incoming_ack_id, detected_at
               ) VALUES (?, ?, ?, ?, ?)""",
            (record.conflict_id, _canonical(record.to_dict()), original_ack_id, ack_id, now),
        )
        return ack_id

    def _store_quarantine(self, connection: sqlite3.Connection, envelope: relay.DeviceEnvelope,
                          journal: relay.Journal, entry: relay.JournalEntry, ordinal: int,
                          timestamp: str, now: int, reason_code: str) -> int:
        server_entry_id = self._server_entry_id(envelope, journal, entry)
        record = relay.QuarantineRecord(
            quarantine_id=relay.content_id({
                "journal_content_id": journal.content_id,
                "entry_id": entry.entry_id, "request_id": entry.request_id,
            }),
            device_id=envelope.device_id, journal_id=journal.journal_id,
            sequence=journal.sequence, entry_id=entry.entry_id,
            journal_content_id=journal.content_id, reason_code=reason_code,
            created_at=timestamp,
        )
        acknowledgement = self._ack_payload(
            envelope, journal, entry, server_entry_id, "quarantined", timestamp,
            "quarantine:" + record.quarantine_id, reason_code=reason_code,
        )
        ack_id = self._store_ack(
            connection, envelope, journal, entry, ordinal, acknowledgement, now,
        )
        _execute(
            connection,
            """INSERT INTO relay_quarantine(
                   quarantine_id, quarantine_json, ack_id, created_at
               ) VALUES (?, ?, ?, ?)""",
            (record.quarantine_id, _canonical(record.to_dict()), ack_id, now),
        )
        return ack_id

    def _reserve_idempotency(self, connection: sqlite3.Connection, entry: relay.JournalEntry,
                             acknowledgement: relay.Acknowledgement, ack_id: int,
                             now: int) -> None:
        _execute(
            connection,
            """INSERT INTO relay_idempotency_records(
                   idempotency_key, request_id, server_entry_id, result_reference,
                   status, ack_id, created_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (entry.idempotency_key, entry.request_id, acknowledgement.server_entry_id,
             acknowledgement.result_reference, acknowledgement.status, ack_id, now),
        )

    def _process_entry(self, connection: sqlite3.Connection, envelope: relay.DeviceEnvelope,
                       journal: relay.Journal, entry: relay.JournalEntry, ordinal: int,
                       timestamp: str, now: int) -> None:
        exact = self._exact_ack(connection, envelope.device_id, entry)
        if exact is not None:
            original = self._unsigned_ack(exact)
            self._store_ack(
                connection, envelope, journal, entry, ordinal, original, now,
                source_ack_id=exact["ack_id"],
            )
            return

        prior_entry = self._prior_entry_ack(connection, envelope.device_id, entry.entry_id)
        if prior_entry is not None:
            self._store_conflict(
                connection, envelope, journal, entry, ordinal, prior_entry["ack_id"],
                timestamp, now, "entry_id_reused",
            )
            return

        permission = relay.EntityPermission(entry.entity, entry.operation)
        if permission not in envelope.permissions:
            server_entry_id = self._server_entry_id(envelope, journal, entry)
            acknowledgement = self._ack_payload(
                envelope, journal, entry, server_entry_id, "rejected", timestamp,
                "rejected:" + server_entry_id, reason_code="permission_denied",
                reason_detail="device permission does not allow this entity/operation",
            )
            self._store_ack(connection, envelope, journal, entry, ordinal, acknowledgement, now)
            return

        if entry.base_revision not in (None, 0) and entry.operation == "create":
            server_entry_id = self._server_entry_id(envelope, journal, entry)
            acknowledgement = self._ack_payload(
                envelope, journal, entry, server_entry_id, "rejected", timestamp,
                "rejected:" + server_entry_id, reason_code="revision_conflict",
                reason_detail="create entries require a null or zero base_revision",
            )
            ack_id = self._store_ack(
                connection, envelope, journal, entry, ordinal, acknowledgement, now,
            )
            self._reserve_idempotency(connection, entry, acknowledgement, ack_id, now)
            return

        prior_key = _execute(
            connection,
            "SELECT * FROM relay_idempotency_records WHERE idempotency_key = ?",
            (entry.idempotency_key,),
        ).fetchone()
        if prior_key is not None:
            if prior_key["request_id"] != entry.request_id:
                self._store_conflict(
                    connection, envelope, journal, entry, ordinal, prior_key["ack_id"],
                    timestamp, now, "idempotency_key_conflict",
                )
                return
            incoming_id = self._server_entry_id(envelope, journal, entry)
            acknowledgement = self._ack_payload(
                envelope, journal, entry, prior_key["server_entry_id"], "duplicate", timestamp,
                prior_key["result_reference"], reason_code="idempotency_replay",
            )
            self._store_ack(connection, envelope, journal, entry, ordinal, acknowledgement, now)
            return

        server_entry_id = self._server_entry_id(envelope, journal, entry)
        try:
            result_reference = self._apply_handler(entry, envelope, connection)
        except relay.ApplyRejected as exc:
            acknowledgement = self._ack_payload(
                envelope, journal, entry, server_entry_id, "rejected", timestamp,
                "rejected:" + server_entry_id, reason_code=exc.code,
                reason_detail=exc.detail or "apply handler rejected the entry",
            )
            ack_id = self._store_ack(
                connection, envelope, journal, entry, ordinal, acknowledgement, now,
            )
            self._reserve_idempotency(connection, entry, acknowledgement, ack_id, now)
            return
        result_reference = relay._text(result_reference, "apply result_reference")
        acknowledgement = self._ack_payload(
            envelope, journal, entry, server_entry_id, "applied", timestamp, result_reference,
        )
        ack_id = self._store_ack(connection, envelope, journal, entry, ordinal, acknowledgement, now)
        self._reserve_idempotency(connection, entry, acknowledgement, ack_id, now)

    def _process_staged(self, device_id: str, journal_id: str, now: int) -> None:
        with self._write_transaction(handler=True) as connection:
            row = _execute(
                connection,
                "SELECT * FROM relay_journals WHERE device_id = ? AND journal_id = ?",
                (device_id, journal_id),
            ).fetchone()
            if row is None:
                raise relay.RelayConflictError(
                    "journal is not staged", code="journal_not_found",
                )
            if row["status"] != "received":
                return
            envelope = relay.DeviceEnvelope.from_mapping(relay.parse_json(
                _execute(
                    connection,
                    "SELECT envelope_json FROM relay_envelopes WHERE envelope_id = ?",
                    (row["envelope_id"],),
                ).fetchone()["envelope_json"],
            ))
            journal = relay.Journal.from_mapping(relay.parse_json(row["journal_json"]))
            self._verify_on(connection, envelope, journal, now)
            # Once a device has ACK keys, never commit an ERP mutation unless a
            # live key can sign its receipt. Legacy keyless stores retain the
            # global-key compatibility path.
            if (self._has_ack_keys_on(connection, device_id)
                    and self._active_ack_key_on(connection, device_id, now) is None):
                raise relay.RelayAuthorizationError(
                    "device acknowledgement key is expired or inactive", code="ack_key_expired",
                )
            expected = _execute(
                connection,
                "SELECT last_sequence FROM relay_device_state WHERE device_id = ?",
                (device_id,),
            ).fetchone()["last_sequence"] + 1
            timestamp = relay.utc_timestamp(now)
            if journal.sequence != expected:
                reason = "sequence_gap" if journal.sequence > expected else "stale_sequence"
                for ordinal, entry in enumerate(journal.entries):
                    self._store_quarantine(
                        connection, envelope, journal, entry, ordinal,
                        timestamp, now, reason,
                    )
                _execute(
                    connection,
                    """UPDATE relay_journals
                       SET status = 'quarantined', processed_at = ?, reason_code = ?
                       WHERE device_id = ? AND journal_id = ?""",
                    (now, reason, device_id, journal_id),
                )
                return
            for ordinal, entry in enumerate(journal.entries):
                self._process_entry(
                    connection, envelope, journal, entry, ordinal, timestamp, now,
                )
            _execute(
                connection,
                "UPDATE relay_device_state SET last_sequence = ? WHERE device_id = ?",
                (journal.sequence, device_id),
            )
            _execute(
                connection,
                """UPDATE relay_journals SET status = 'processed', processed_at = ?
                   WHERE device_id = ? AND journal_id = ?""",
                (now, device_id, journal_id),
            )

    def _finalize_ack_row(self, connection: sqlite3.Connection, ack_id: int,
                          seen: Optional[set[int]] = None) -> relay.Acknowledgement:
        seen = set() if seen is None else seen
        if ack_id in seen:
            raise relay.RelayIntegrityError(
                "cyclic acknowledgement source", code="ack_source_cycle",
            )
        seen.add(ack_id)
        row = _execute(
            connection, "SELECT * FROM relay_acknowledgements WHERE ack_id = ?", (ack_id,),
        ).fetchone()
        if row is None:
            raise relay.RelayIntegrityError(
                "acknowledgement row is missing", code="ack_missing",
            )
        if row["signature"] is not None:
            return self._signed_ack(row, connection)
        if row["source_ack_id"] is not None:
            source = self._finalize_ack_row(connection, row["source_ack_id"], seen)
            # Stored unsigned payloads contain signature=""; compare signed fields.
            unsigned_source = dict(source.to_dict())
            unsigned_source["signature"] = ""
            if row["ack_json"] != _canonical(unsigned_source, envelope=True):
                raise relay.RelayIntegrityError(
                    "copied acknowledgement does not match its source",
                    code="ack_source_mismatch",
                )
            _execute(
                connection,
                "UPDATE relay_acknowledgements SET signature = ? WHERE ack_id = ?",
                (source.signature, ack_id),
            )
            return source
        unsigned = relay.Acknowledgement.from_mapping(relay.parse_json(row["ack_json"]))
        if unsigned.ack_key_id is None and self._has_ack_keys_on(connection, unsigned.device_id):
            active = self._active_ack_key_on(connection, unsigned.device_id, int(row["created_at"]))
            if active is None:
                raise relay.RelayAuthorizationError(
                    "device acknowledgement key is expired or inactive", code="ack_key_expired",
                )
            unsigned = replace(unsigned, ack_key_id=active["ack_key_id"])
            signing_secret = bytes(active["secret"])
        elif unsigned.ack_key_id is not None:
            signing_secret = self._ack_secret_on(connection, unsigned.device_id, unsigned.ack_key_id)
            if signing_secret is None:
                raise relay.RelayIntegrityError(
                    "acknowledgement signing key is unknown", code="unknown_ack_key",
                )
        else:
            # Compatibility for relay stores created before per-device ACK key
            # provisioning. The HTTP enrollment path always provisions one; the
            # global sidecar is never returned to a device.
            signing_secret = self._ack_secret
        signature = relay._hmac(
            signing_secret, relay._ACK_DOMAIN, unsigned._signed_dict(),
            max_bytes=relay.MAX_ENVELOPE_BYTES,
        )
        signed = replace(unsigned, signature=signature)
        if signed.ack_key_id is None:
            relay.verify_acknowledgement(signed, self._ack_secret)
        else:
            relay.verify_device_acknowledgement(
                signed, signing_secret, device_id=signed.device_id,
                ack_key_id=signed.ack_key_id,
            )
        stored = signed.to_dict()
        stored["signature"] = ""
        _execute(
            connection,
            "UPDATE relay_acknowledgements SET ack_json = ?, signature = ? WHERE ack_id = ?",
            (_canonical(stored, envelope=True), signature, ack_id),
        )
        return signed

    def _finalize_acknowledgements(self, device_id: str, journal_id: str) -> None:
        with self._write_transaction() as connection:
            rows = _execute(
                connection,
                """SELECT ack_id FROM relay_acknowledgements
                   WHERE device_id = ? AND journal_id = ? ORDER BY ordinal""",
                (device_id, journal_id),
            ).fetchall()
            for row in rows:
                self._finalize_ack_row(connection, row["ack_id"])

    def receive(self, envelope: Any, journal: Any, *, now: Optional[int] = None,
                clock: Optional[Callable[[], int]] = None) -> relay.JournalReceipt:
        envelope, journal = self._parse_wire(envelope, journal)
        effective_clock = self._clock if clock is None else clock
        current_time = relay._now(effective_clock) if now is None else relay._unix_seconds(now, "now")
        status = self._stage(envelope, journal, current_time)
        if status == "received":
            self._process_staged(envelope.device_id, journal.journal_id, current_time)
        self._finalize_acknowledgements(envelope.device_id, journal.journal_id)
        return self.receipt(envelope.device_id, journal.journal_id)

    def receipt(self, device_id: str, journal_id: str) -> relay.JournalReceipt:
        device_id = relay._identifier(device_id, "device_id")
        journal_id = relay._identifier(journal_id, "journal_id")
        with self._read_transaction() as connection:
            journal = _execute(
                connection,
                "SELECT * FROM relay_journals WHERE device_id = ? AND journal_id = ?",
                (device_id, journal_id),
            ).fetchone()
            if journal is None:
                raise relay.RelayConflictError(
                    "journal is not known", code="journal_not_found",
                )
            if journal["status"] == "received":
                raise relay.RelayConflictError(
                    "journal has not been applied", code="journal_not_processed",
                )
            rows = _execute(
                connection,
                """SELECT * FROM relay_acknowledgements
                   WHERE device_id = ? AND journal_id = ? ORDER BY ordinal""",
                (device_id, journal_id),
            ).fetchall()
            entry_count = _execute(
                connection,
                """SELECT COUNT(*) FROM relay_journal_entries
                   WHERE device_id = ? AND journal_id = ?""",
                (device_id, journal_id),
            ).fetchone()[0]
            if len(rows) != entry_count or any(row["signature"] is None for row in rows):
                raise relay.RelayIntegrityError(
                    "journal acknowledgement set is incomplete", code="ack_incomplete",
                )
            acknowledgements = tuple(self._signed_ack(row, connection) for row in rows)
            return relay.JournalReceipt(
                device_id=device_id, journal_id=journal_id, sequence=journal["sequence"],
                acknowledgements=acknowledgements,
            )

    def journal_state(self, device_id: str, journal_id: str) -> Optional[JournalState]:
        device_id = relay._identifier(device_id, "device_id")
        journal_id = relay._identifier(journal_id, "journal_id")
        with self._read_transaction() as connection:
            row = _execute(
                connection,
                "SELECT * FROM relay_journals WHERE device_id = ? AND journal_id = ?",
                (device_id, journal_id),
            ).fetchone()
            return None if row is None else self._journal_state_from_row(row)

    def pending_journals(self, limit: int = 100) -> tuple[JournalState, ...]:
        limit = relay._integer(limit, "limit", minimum=1, maximum=MAX_PENDING_JOURNALS)
        with self._read_transaction() as connection:
            rows = _execute(
                connection,
                """SELECT * FROM relay_journals WHERE status = 'received'
                   ORDER BY received_at, device_id, sequence LIMIT ?""",
                (limit,),
            ).fetchall()
            return tuple(self._journal_state_from_row(row) for row in rows)

    def recover_pending(self, limit: int = 100) -> tuple[RecoveryResult, ...]:
        """Retry staged journals without performing any network I/O."""
        current_time = relay._now(self._clock)
        outcomes = []
        for pending in self.pending_journals(limit):
            try:
                self._process_staged(pending.device_id, pending.journal_id, current_time)
                self._finalize_acknowledgements(pending.device_id, pending.journal_id)
                state = self.journal_state(pending.device_id, pending.journal_id)
                recovered = state is not None and state.status != "received"
                outcomes.append(RecoveryResult(
                    pending.device_id, pending.journal_id, recovered,
                    None if recovered else "journal_not_processed",
                ))
            except relay.RelayError as exc:
                outcomes.append(RecoveryResult(
                    pending.device_id, pending.journal_id, False, exc.code,
                ))
        return tuple(outcomes)

    def last_sequence(self, device_id: str) -> int:
        device_id = relay._identifier(device_id, "device_id")
        with self._read_transaction() as connection:
            row = _execute(
                connection,
                "SELECT last_sequence FROM relay_device_state WHERE device_id = ?",
                (device_id,),
            ).fetchone()
            return 0 if row is None else row["last_sequence"]

    @property
    def conflicts(self) -> tuple[relay.ConflictReviewRecord, ...]:
        with self._read_transaction() as connection:
            rows = _execute(
                connection, "SELECT conflict_json FROM relay_conflicts ORDER BY detected_at, conflict_id",
            ).fetchall()
            records = []
            for row in rows:
                value = relay.parse_json(row["conflict_json"])
                original = relay.ConflictSide(**value["original"])
                incoming = relay.ConflictSide(**value["incoming"])
                records.append(relay.ConflictReviewRecord(
                    conflict_id=value["conflict_id"], detected_at=value["detected_at"],
                    original=original, incoming=incoming,
                    review_state=value["review_state"], resolution=value["resolution"],
                    schema_version=value["schema_version"],
                ))
            return tuple(records)

    @property
    def quarantined(self) -> tuple[relay.QuarantineRecord, ...]:
        with self._read_transaction() as connection:
            rows = _execute(
                connection,
                "SELECT quarantine_json FROM relay_quarantine ORDER BY created_at, quarantine_id",
            ).fetchall()
            return tuple(relay.QuarantineRecord(**relay.parse_json(row["quarantine_json"]))
                         for row in rows)

    def acquire_lease(self, lease_name: str, owner: str, ttl_seconds: int, *,
                      now: Optional[int] = None) -> Optional[RelayLease]:
        lease_name = relay._identifier(lease_name, "lease_name")
        owner = relay._text(owner, "owner", maximum=relay.MAX_ID_LENGTH)
        ttl_seconds = relay._integer(ttl_seconds, "ttl_seconds", minimum=1)
        current_time = relay._now(self._clock) if now is None else relay._unix_seconds(now, "now")
        expires_at = relay._unix_seconds(current_time + ttl_seconds, "lease expires_at")
        with self._write_transaction() as connection:
            row = _execute(
                connection, "SELECT * FROM relay_leases WHERE lease_name = ?", (lease_name,),
            ).fetchone()
            if (row is not None and row["released_at"] is None
                    and row["expires_at"] > current_time):
                return None
            fencing_token = 1 if row is None else row["fencing_token"] + 1
            fencing_token = relay._integer(fencing_token, "fencing_token", minimum=1)
            token = secrets.token_hex(32)
            _execute(
                connection,
                """INSERT INTO relay_leases(
                       lease_name, owner, token_hash, fencing_token, acquired_at, expires_at
                   ) VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(lease_name) DO UPDATE SET
                       owner = excluded.owner, token_hash = excluded.token_hash,
                       fencing_token = excluded.fencing_token,
                       acquired_at = excluded.acquired_at, expires_at = excluded.expires_at,
                       released_at = NULL""",
                (lease_name, owner, _token_hash(token), fencing_token,
                 current_time, expires_at),
            )
            return RelayLease(
                lease_name=lease_name, owner=owner, token=token,
                fencing_token=fencing_token, acquired_at=current_time,
                expires_at=expires_at,
            )

    def _lease_row(self, connection: sqlite3.Connection, lease_name: str,
                   token: str, now: int) -> sqlite3.Row:
        lease_name = relay._identifier(lease_name, "lease_name")
        token = relay._identifier(token, "lease token")
        row = _execute(
            connection, "SELECT * FROM relay_leases WHERE lease_name = ?", (lease_name,),
        ).fetchone()
        if (row is None or row["released_at"] is not None or row["expires_at"] <= now
                or not hmac.compare_digest(row["token_hash"], _token_hash(token))):
            raise LeaseLost("lease is no longer held by this token", code="lease_lost")
        return row

    @staticmethod
    def _lease_from_row(row: sqlite3.Row, token: str) -> RelayLease:
        return RelayLease(
            lease_name=row["lease_name"], owner=row["owner"], token=token,
            fencing_token=row["fencing_token"], acquired_at=row["acquired_at"],
            expires_at=row["expires_at"],
        )

    def renew_lease(self, lease_name: str, token: str, ttl_seconds: int, *,
                    now: Optional[int] = None) -> RelayLease:
        ttl_seconds = relay._integer(ttl_seconds, "ttl_seconds", minimum=1)
        current_time = relay._now(self._clock) if now is None else relay._unix_seconds(now, "now")
        expires_at = relay._unix_seconds(current_time + ttl_seconds, "lease expires_at")
        with self._write_transaction() as connection:
            row = self._lease_row(connection, lease_name, token, current_time)
            _execute(
                connection,
                "UPDATE relay_leases SET expires_at = ? WHERE lease_name = ?",
                (expires_at, lease_name),
            )
            row = _execute(
                connection, "SELECT * FROM relay_leases WHERE lease_name = ?", (lease_name,),
            ).fetchone()
            return self._lease_from_row(row, token)

    def release_lease(self, lease_name: str, token: str, *,
                      now: Optional[int] = None) -> None:
        current_time = relay._now(self._clock) if now is None else relay._unix_seconds(now, "now")
        with self._write_transaction() as connection:
            row = self._lease_row(connection, lease_name, token, current_time)
            _execute(
                connection,
                "UPDATE relay_leases SET released_at = ? WHERE lease_name = ?",
                (current_time, lease_name),
            )


__all__ = [
    "DEFAULT_BUSY_TIMEOUT_MS", "SCHEMA_VERSION", "DeviceEnrolment", "DeviceKey",
    "JournalState", "LeaseLost", "RelayApplyHandler", "RelayLease", "SQLiteRelayServer",
]
