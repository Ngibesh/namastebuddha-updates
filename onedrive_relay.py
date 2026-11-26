"""Independent, standard-library OneDrive device-relay protocol core.

This module deliberately performs no network, OAuth, ERP, or database I/O.
Callers provide device-secret/revocation lookups, an acknowledgement secret,
and an atomic apply handler. The in-memory transport is for tests and local
protocol exercises, not durable production queuing.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import re
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from decimal import Decimal
from types import MappingProxyType
from typing import Any, Optional

SCHEMA_VERSION = 1
DELTA_ENTITIES = frozenset({"student", "enrollment", "payment", "billing"})
# Protocol v2 is an additive delta-page extension. Envelopes, journals, ACKs,
# receipts and their v1 signing domains remain byte-compatible. Only delta pages
# use schema 2, and only when immutable generation/page identity is present.
DELTA_SCHEMA_VERSION = 2
DELTA_LEGACY_SCHEMA_VERSION = 1
ALLOWLIST = frozenset({
    (entity, operation)
    for entity in DELTA_ENTITIES
    for operation in ("create", "update", "delete")
})
ACK_STATUSES = frozenset({
    "applied", "duplicate", "conflict", "quarantined", "rejected",
})

MAX_MESSAGE_BYTES = 512 * 1024
MAX_ENVELOPE_BYTES = 16 * 1024
MAX_PAYLOAD_BYTES = 16 * 1024
MAX_JOURNAL_ENTRIES = 100
MAX_JSON_DEPTH = 8
MAX_ID_LENGTH = 128
MAX_TEXT_LENGTH = 256
MAX_DATABASE_ID = 2_147_483_647
MIN_SECRET_BYTES = 32
MAX_SECRET_BYTES = 256

_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")
_HASH_RE = re.compile(r"sha256:[0-9a-f]{64}\Z")
_SIGNATURE_RE = re.compile(r"[0-9a-f]{64}\Z")
_TIMESTAMP_RE = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z\Z"
)
_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\Z")
_MONEY_RE = re.compile(r"(?:0|[1-9][0-9]{0,11})\.[0-9]{2}\Z")

_ENVELOPE_DOMAIN = b"onedrive-relay/envelope/v1\0"
_JOURNAL_DOMAIN = b"onedrive-relay/journal/v1\0"
_ACK_DOMAIN = b"onedrive-relay/acknowledgement/v1\0"
_DELTA_DOMAIN = b"onedrive-relay/delta/v1\0"
DELTA_ENTITIES = frozenset({"student", "enrollment", "payment", "billing"})
MAX_DELTA_CHANGES = 100
MAX_DELTA_PAGE_COUNT = 500


class RelayError(Exception):
    """Base error carrying a stable, non-sensitive machine-readable code."""

    code = "relay_error"

    def __init__(self, message: str, *, code: Optional[str] = None) -> None:
        super().__init__(message)
        if code is not None:
            self.code = code


class RelayValidationError(RelayError, ValueError):
    code = "validation_error"


class RelayIntegrityError(RelayError):
    code = "integrity_error"


class RelayAuthenticationError(RelayError):
    code = "authentication_error"


class RelayAuthorizationError(RelayError):
    code = "authorization_error"


class RelayConflictError(RelayError):
    code = "conflict"


class ApplyRejected(RelayError):
    """A definitive apply-handler rejection with no applied side effect."""

    code = "apply_rejected"

    def __init__(self, message: str, *, code: str = "apply_rejected",
                 detail: Optional[str] = None) -> None:
        super().__init__(message, code=code)
        _identifier(code, "rejection code")
        self.detail = None if detail is None else _text(detail, "rejection detail", maximum=512)


def _fail(message: str, error_type: type[RelayError] = RelayValidationError,
          code: Optional[str] = None) -> None:
    raise error_type(message, code=code)


def _json_value(value: Any, depth: int = 0) -> Any:
    if depth > MAX_JSON_DEPTH:
        _fail("JSON nesting is too deep")
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            _fail("non-finite JSON numbers are not allowed")
        return value
    if isinstance(value, Mapping):
        result = {}
        for key, item in value.items():
            if not isinstance(key, str):
                _fail("JSON object keys must be strings")
            result[key] = _json_value(item, depth + 1)
        return result
    if isinstance(value, (list, tuple)):
        return [_json_value(item, depth + 1) for item in value]
    _fail("unsupported JSON value type")


def canonical_json(value: Any, *, max_bytes: int = MAX_MESSAGE_BYTES) -> str:
    """Return sorted, compact UTF-8 JSON; reject non-finite or oversized data."""
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes < 1:
        _fail("max_bytes must be a positive integer")
    try:
        text = json.dumps(
            _json_value(value), sort_keys=True, separators=(",", ":"),
            ensure_ascii=False, allow_nan=False,
        )
        encoded = text.encode("utf-8")
    except RelayError:
        raise
    except (TypeError, ValueError, UnicodeError, RecursionError) as exc:
        raise RelayValidationError("value is not canonical JSON") from exc
    if len(encoded) > max_bytes:
        _fail("canonical JSON exceeds the size limit")
    return text


def canonical_bytes(value: Any, *, max_bytes: int = MAX_MESSAGE_BYTES) -> bytes:
    return canonical_json(value, max_bytes=max_bytes).encode("utf-8")


def content_id(value: Any, *, max_bytes: int = MAX_MESSAGE_BYTES) -> str:
    """Return a SHA-256 identifier over the canonical JSON representation."""
    return "sha256:" + hashlib.sha256(
        canonical_bytes(value, max_bytes=max_bytes)
    ).hexdigest()


def parse_json(value: Any, *, max_bytes: int = MAX_MESSAGE_BYTES) -> Any:
    """Strictly decode wire JSON, including duplicate-key and NaN rejection."""
    if isinstance(value, (bytes, bytearray)):
        try:
            if len(value) > max_bytes:
                _fail("JSON message exceeds the size limit")
            value = bytes(value).decode("utf-8")
        except UnicodeDecodeError as exc:
            raise RelayValidationError("JSON must be UTF-8") from exc
    if not isinstance(value, str):
        _fail("JSON input must be text or UTF-8 bytes")
    try:
        if len(value.encode("utf-8")) > max_bytes:
            _fail("JSON message exceeds the size limit")

        def object_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
            result = {}
            for key, item in pairs:
                if key in result:
                    _fail("duplicate JSON object key")
                result[key] = item
            return result

        def invalid_constant(_value: str) -> None:
            _fail("non-finite JSON numbers are not allowed")

        decoded = json.loads(
            value, object_pairs_hook=object_pairs, parse_constant=invalid_constant,
        )
        _json_value(decoded)
        return decoded
    except RelayError:
        raise
    except (json.JSONDecodeError, UnicodeError, ValueError, RecursionError) as exc:
        raise RelayValidationError("invalid JSON message") from exc


def _freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(item) for item in value)
    return value


def _thaw(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: _thaw(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_thaw(item) for item in value]
    return value


def _mapping(value: Any, *, max_bytes: int = MAX_MESSAGE_BYTES) -> Mapping[str, Any]:
    if isinstance(value, (str, bytes, bytearray)):
        value = parse_json(value, max_bytes=max_bytes)
    if not isinstance(value, Mapping):
        _fail("wire object must be a JSON object")
    canonical_json(value, max_bytes=max_bytes)
    return value


def _fields(value: Mapping[str, Any], required: set[str],
            optional: Optional[set[str]] = None) -> None:
    allowed = required | (optional or set())
    if any(not isinstance(key, str) for key in value):
        _fail("field names must be strings")
    missing = required - set(value)
    unknown = set(value) - allowed
    if missing:
        _fail("missing required field")
    if unknown:
        _fail("unknown field")


def _text(value: Any, name: str, *, maximum: int = MAX_TEXT_LENGTH) -> str:
    if not isinstance(value, str) or not value or value != value.strip():
        _fail(f"{name} must be a non-empty trimmed string")
    if len(value) > maximum:
        _fail(f"{name} exceeds its length limit")
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        _fail(f"{name} contains control characters")
    return value


def _identifier(value: Any, name: str) -> str:
    if not isinstance(value, str) or not _ID_RE.fullmatch(value):
        _fail(f"{name} has an invalid identifier format")
    return value


def _integer(value: Any, name: str, *, minimum: int = 1,
             maximum: int = MAX_DATABASE_ID) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        _fail(f"{name} must be an integer")
    if not minimum <= value <= maximum:
        _fail(f"{name} is outside its allowed range")
    return value


def _boolean(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        _fail(f"{name} must be a boolean")
    return value


def _hash(value: Any, name: str) -> str:
    if not isinstance(value, str) or not _HASH_RE.fullmatch(value):
        _fail(f"{name} must be a SHA-256 content identifier")
    return value


def _signature(value: Any, name: str = "signature") -> str:
    if not isinstance(value, str) or not _SIGNATURE_RE.fullmatch(value):
        _fail(f"{name} must be a lowercase HMAC-SHA256 hex digest")
    return value


def _timestamp(value: Any, name: str) -> str:
    if not isinstance(value, str) or not _TIMESTAMP_RE.fullmatch(value):
        _fail(f"{name} must be a UTC timestamp")
    try:
        datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise RelayValidationError(f"{name} is not a valid timestamp") from exc
    return value


def _date(value: Any, name: str) -> str:
    if not isinstance(value, str) or not _DATE_RE.fullmatch(value):
        _fail(f"{name} must be an ISO date")
    try:
        datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError as exc:
        raise RelayValidationError(f"{name} is not a valid date") from exc
    return value


def _unix_seconds(value: Any, name: str) -> int:
    return _integer(value, name, minimum=0, maximum=253_402_300_799)


def utc_timestamp(seconds: int) -> str:
    seconds = _unix_seconds(seconds, "timestamp")
    try:
        return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (OverflowError, OSError, ValueError) as exc:
        raise RelayValidationError("timestamp is outside the supported range") from exc


def _now(clock: Optional[Callable[[], int]]) -> int:
    value = int(time.time()) if clock is None else clock()
    return _unix_seconds(value, "clock value")


def _secret(value: Any, name: str = "secret") -> bytes:
    if not isinstance(value, bytes) or not MIN_SECRET_BYTES <= len(value) <= MAX_SECRET_BYTES:
        _fail(f"{name} must be {MIN_SECRET_BYTES} to {MAX_SECRET_BYTES} bytes",
              RelayAuthenticationError, "invalid_secret")
    return value


def _hmac(secret: bytes, domain: bytes, value: Any,
          *, max_bytes: int = MAX_MESSAGE_BYTES) -> str:
    return hmac.new(secret, domain + canonical_bytes(value, max_bytes=max_bytes),
                    hashlib.sha256).hexdigest()


def _constant_equal(left: str, right: str) -> bool:
    return hmac.compare_digest(left, right)


@dataclass(frozen=True)
class PayloadField:
    kind: str
    required: bool = False
    maximum: int = MAX_TEXT_LENGTH


PAYLOAD_SCHEMAS = MappingProxyType({
    "student": MappingProxyType({
        "admission_no": PayloadField("identifier", True, 64),
        "name": PayloadField("text", True, 200),
        "admission_date": PayloadField("date", True),
        "father_name": PayloadField("text", maximum=200),
        "phone": PayloadField("text", maximum=32),
        "email": PayloadField("text", maximum=254),
        "address": PayloadField("text", maximum=500),
        "license_category": PayloadField("text", maximum=64),
    }),
    "enrollment": MappingProxyType({
        "student_id": PayloadField("id", True),
        "course_id": PayloadField("id", True),
        "start_date": PayloadField("date", True),
        "fee": PayloadField("money"),
        "discount": PayloadField("money"),
    }),
    "payment": MappingProxyType({
        "student_id": PayloadField("id", True),
        "amount": PayloadField("positive_money", True),
        "date": PayloadField("date", True),
        "course_id": PayloadField("id"),
        "method": PayloadField("text", maximum=32),
        "receipt_no": PayloadField("identifier", maximum=64),
    }),
    "billing": MappingProxyType({
        "invoice_no": PayloadField("identifier", True, 64),
        "student_id": PayloadField("id", True),
        "amount": PayloadField("positive_money", True),
        "date": PayloadField("date", True),
        "discount": PayloadField("money"),
        "tax": PayloadField("money"),
        "method": PayloadField("text", maximum=32),
    }),
})


def _entity_operation(entity: Any, operation: Any) -> tuple[str, str]:
    if not isinstance(entity, str) or not isinstance(operation, str):
        _fail("entity and operation must be strings")
    if (entity, operation) not in ALLOWLIST:
        _fail("entity/operation is not allowlisted",
              RelayAuthorizationError, "operation_not_allowed")
    return entity, operation


def _money(value: Any, name: str, *, positive: bool = False) -> str:
    if not isinstance(value, str) or not _MONEY_RE.fullmatch(value):
        _fail(f"{name} must be a bounded decimal string with exactly two decimal places")
    if positive and Decimal(value) <= 0:
        _fail(f"{name} must be greater than zero")
    return value


MUTABLE_PAYLOAD_FIELDS = MappingProxyType({
    "student": frozenset({
        "admission_no", "name", "father_name", "phone", "email", "address",
        "license_category", "admission_date",
    }),
    "enrollment": frozenset({"course_id", "start_date", "fee", "discount"}),
    # Posted relay payments are immutable business events. The wire accepts a
    # narrowly validated metadata update so apply can return an explicit,
    # idempotent financial_immutable rejection without weakening the ledger.
    "payment": frozenset({"date", "method"}),
    "billing": frozenset({"amount", "discount", "tax", "date", "method"}),
})


def validate_payload(entity: str, payload: Any, operation: str = "create") -> dict[str, Any]:
    """Validate and copy a payload against its operation-specific entity schema."""
    entity, operation = _entity_operation(entity, operation)
    payload = _mapping(payload, max_bytes=MAX_PAYLOAD_BYTES)
    schema = PAYLOAD_SCHEMAS[entity]
    if operation == "create":
        required = {name for name, rule in schema.items() if rule.required}
        optional = set(schema) - required
    else:
        required = {"id"}
        optional = set(MUTABLE_PAYLOAD_FIELDS[entity]) if operation == "update" else set()
        _fields(payload, required, optional)
        if operation == "update" and set(payload) == {"id"}:
            _fail("update must contain at least one mutable field")
    _fields(payload, required, optional)
    result = {}
    for name in sorted(payload):
        value = payload[name]
        rule = PayloadField("id") if name == "id" else schema[name]
        if rule.kind == "identifier":
            value = _identifier(value, name)
            if len(value) > rule.maximum:
                _fail(f"{name} exceeds its length limit")
        elif rule.kind == "text":
            value = _text(value, name, maximum=rule.maximum)
        elif rule.kind == "date":
            value = _date(value, name)
        elif rule.kind == "id":
            value = _integer(value, name, minimum=1)
        elif rule.kind == "money":
            value = _money(value, name)
        elif rule.kind == "positive_money":
            value = _money(value, name, positive=True)
        else:
            _fail("unsupported payload field rule")
        result[name] = value
    canonical_json(result, max_bytes=MAX_PAYLOAD_BYTES)
    return result


@dataclass(frozen=True)
class EntityPermission:
    entity: str
    operation: str

    def __post_init__(self) -> None:
        _entity_operation(self.entity, self.operation)

    def to_dict(self) -> dict[str, str]:
        return {"entity": self.entity, "operation": self.operation}


@dataclass(frozen=True)
class RevocationState:
    revoked: bool
    revocation_version: int

    def __post_init__(self) -> None:
        _boolean(self.revoked, "revoked")
        _integer(self.revocation_version, "revocation_version", minimum=0)

    @classmethod
    def from_mapping(cls, value: Any) -> "RevocationState":
        value = _mapping(value, max_bytes=MAX_ENVELOPE_BYTES)
        _fields(value, {"revoked", "revocation_version"})
        return cls(value["revoked"], value["revocation_version"])

    def to_dict(self) -> dict[str, Any]:
        return {"revoked": self.revoked, "revocation_version": self.revocation_version}


@dataclass(frozen=True)
class DeviceEnvelope:
    device_id: str
    user_id: str
    issued_at: int
    expires_at: int
    key_id: str
    permissions: tuple[EntityPermission, ...]
    revoked: bool
    revocation_version: int
    signature: str = ""
    schema_version: int = SCHEMA_VERSION

    def __post_init__(self) -> None:
        _integer(self.schema_version, "schema_version", minimum=SCHEMA_VERSION,
                 maximum=SCHEMA_VERSION)
        _identifier(self.device_id, "device_id")
        if isinstance(self.user_id, int) and not isinstance(self.user_id, bool):
            _integer(self.user_id, "user_id")
            object.__setattr__(self, "user_id", str(self.user_id))
        else:
            _text(self.user_id, "user_id", maximum=MAX_ID_LENGTH)
        _unix_seconds(self.issued_at, "issued_at")
        _unix_seconds(self.expires_at, "expires_at")
        if self.expires_at <= self.issued_at:
            _fail("expires_at must be later than issued_at")
        _identifier(self.key_id, "key_id")
        if not isinstance(self.permissions, (list, tuple)) or not self.permissions:
            _fail("permissions must be a non-empty sequence")
        if any(not isinstance(item, EntityPermission) for item in self.permissions):
            _fail("permissions must contain EntityPermission values")
        permissions = tuple(sorted(set(self.permissions),
                                   key=lambda item: (item.entity, item.operation)))
        object.__setattr__(self, "permissions", permissions)
        _boolean(self.revoked, "revoked")
        _integer(self.revocation_version, "revocation_version", minimum=0)
        if self.signature:
            _signature(self.signature)

    def _signed_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "device_id": self.device_id,
            "user_id": self.user_id,
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
            "key_id": self.key_id,
            "permissions": [item.to_dict() for item in self.permissions],
            "revoked": self.revoked,
            "revocation_version": self.revocation_version,
        }

    @property
    def content_id(self) -> str:
        return content_id(self._signed_dict(), max_bytes=MAX_ENVELOPE_BYTES)

    @classmethod
    def from_mapping(cls, value: Any) -> "DeviceEnvelope":
        value = _mapping(value, max_bytes=MAX_ENVELOPE_BYTES)
        required = {
            "schema_version", "device_id", "user_id", "issued_at", "expires_at",
            "key_id", "permissions", "revoked", "revocation_version",
        }
        _fields(value, required, {"signature"})
        raw_permissions = value["permissions"]
        if not isinstance(raw_permissions, (list, tuple)) or not raw_permissions:
            _fail("permissions must be a non-empty JSON array")
        permissions = []
        for raw in raw_permissions:
            raw = _mapping(raw, max_bytes=MAX_ENVELOPE_BYTES)
            _fields(raw, {"entity", "operation"})
            permissions.append(EntityPermission(raw["entity"], raw["operation"]))
        if len(set(permissions)) != len(permissions):
            _fail("duplicate permission")
        return cls(
            device_id=value["device_id"], user_id=value["user_id"],
            issued_at=value["issued_at"], expires_at=value["expires_at"],
            key_id=value["key_id"], permissions=tuple(permissions),
            revoked=value["revoked"], revocation_version=value["revocation_version"],
            signature=value.get("signature", ""), schema_version=value["schema_version"],
        )

    def to_dict(self) -> dict[str, Any]:
        result = self._signed_dict()
        result["signature"] = self.signature
        return result


def sign_envelope(envelope: DeviceEnvelope, secret: bytes) -> DeviceEnvelope:
    secret = _secret(secret, "device secret")
    signature = _hmac(secret, _ENVELOPE_DOMAIN, envelope._signed_dict(),
                      max_bytes=MAX_ENVELOPE_BYTES)
    return replace(envelope, signature=signature)


SecretLookup = Callable[[str, str], Optional[bytes]]
RevocationLookup = Callable[[str, str], Optional[RevocationState]]


def _lookup_secret(lookup: SecretLookup, device_id: str, key_id: str) -> bytes:
    try:
        value = lookup(device_id, key_id)
    except Exception as exc:
        raise RelayAuthenticationError("device-secret lookup failed",
                                       code="secret_lookup_failed") from exc
    if value is None:
        raise RelayAuthenticationError("device key is unknown", code="unknown_device")
    return _secret(value, "looked-up device secret")


def _lookup_revocation(lookup: RevocationLookup, device_id: str,
                       key_id: str) -> RevocationState:
    try:
        value = lookup(device_id, key_id)
    except Exception as exc:
        raise RelayAuthorizationError("revocation lookup failed",
                                      code="revocation_lookup_failed") from exc
    if value is None:
        raise RelayAuthorizationError("device revocation state is unknown",
                                      code="unknown_device")
    try:
        return value if isinstance(value, RevocationState) else RevocationState.from_mapping(value)
    except RelayError as exc:
        raise RelayAuthorizationError("revocation state is invalid",
                                      code="revocation_lookup_failed") from exc


def _verify_envelope(envelope: DeviceEnvelope, secret: bytes,
                     revocation_lookup: RevocationLookup, now: int) -> DeviceEnvelope:
    if not envelope.signature:
        raise RelayAuthenticationError("device envelope is unsigned", code="invalid_signature")
    expected = _hmac(secret, _ENVELOPE_DOMAIN, envelope._signed_dict(),
                     max_bytes=MAX_ENVELOPE_BYTES)
    if not _constant_equal(envelope.signature, expected):
        raise RelayAuthenticationError("device envelope signature is invalid",
                                       code="invalid_signature")
    revocation = _lookup_revocation(revocation_lookup, envelope.device_id, envelope.key_id)
    if revocation.revocation_version != envelope.revocation_version:
        raise RelayAuthorizationError("device revocation version is stale",
                                      code="stale_revocation_state")
    if envelope.revoked or revocation.revoked:
        raise RelayAuthorizationError("device is revoked", code="device_revoked")
    if now >= envelope.expires_at:
        raise RelayAuthorizationError("device envelope has expired", code="envelope_expired")
    if now < envelope.issued_at:
        raise RelayAuthorizationError("device envelope is not yet valid", code="envelope_not_yet_valid")
    return envelope


def verify_envelope(envelope: Any, secret_lookup: SecretLookup,
                    revocation_lookup: RevocationLookup, *,
                    now: Optional[int] = None,
                    clock: Optional[Callable[[], int]] = None) -> DeviceEnvelope:
    if not isinstance(envelope, DeviceEnvelope):
        envelope = DeviceEnvelope.from_mapping(envelope)
    current_time = _now(clock) if now is None else _unix_seconds(now, "now")
    secret = _lookup_secret(secret_lookup, envelope.device_id, envelope.key_id)
    return _verify_envelope(envelope, secret, revocation_lookup, current_time)


@dataclass(frozen=True)
class JournalEntry:
    entry_id: str
    entity: str
    operation: str
    payload: Mapping[str, Any]
    idempotency_key: str
    base_revision: Optional[int] = None

    def __post_init__(self) -> None:
        _identifier(self.entry_id, "entry_id")
        _entity_operation(self.entity, self.operation)
        _identifier(self.idempotency_key, "idempotency_key")
        if self.base_revision is not None:
            _integer(self.base_revision, "base_revision", minimum=0)
        if self.operation != "create" and (self.base_revision is None or self.base_revision <= 0):
            _fail("update/delete require a positive base_revision", code="revision_conflict")
        payload = validate_payload(self.entity, self.payload, self.operation)
        object.__setattr__(self, "payload", _freeze(payload))

    @classmethod
    def from_mapping(cls, value: Any) -> "JournalEntry":
        value = _mapping(value, max_bytes=MAX_PAYLOAD_BYTES + 2048)
        required = {"entry_id", "entity", "operation", "payload", "idempotency_key"}
        _fields(value, required, {"base_revision"})
        return cls(
            entry_id=value["entry_id"], entity=value["entity"],
            operation=value["operation"], payload=value["payload"],
            idempotency_key=value["idempotency_key"],
            base_revision=value.get("base_revision"),
        )

    def to_dict(self) -> dict[str, Any]:
        result = {
            "entry_id": self.entry_id,
            "entity": self.entity,
            "operation": self.operation,
            "payload": _thaw(self.payload),
            "idempotency_key": self.idempotency_key,
        }
        if self.base_revision is not None:
            result["base_revision"] = self.base_revision
        return result

    @property
    def payload_id(self) -> str:
        return content_id(_thaw(self.payload), max_bytes=MAX_PAYLOAD_BYTES)

    @property
    def request_id(self) -> str:
        value = {
            "schema_version": SCHEMA_VERSION,
            "entity": self.entity,
            "operation": self.operation,
            "payload": _thaw(self.payload),
            "idempotency_key": self.idempotency_key,
        }
        if self.base_revision is not None:
            value["base_revision"] = self.base_revision
        return content_id(value, max_bytes=MAX_PAYLOAD_BYTES + 2048)


@dataclass(frozen=True)
class Journal:
    device_id: str
    journal_id: str
    sequence: int
    created_at: str
    envelope_id: str
    entries: tuple[JournalEntry, ...]
    entries_digest: str
    signature: str = ""
    schema_version: int = SCHEMA_VERSION

    def __post_init__(self) -> None:
        _integer(self.schema_version, "schema_version", minimum=SCHEMA_VERSION,
                 maximum=SCHEMA_VERSION)
        _identifier(self.device_id, "device_id")
        _identifier(self.journal_id, "journal_id")
        _integer(self.sequence, "sequence", maximum=9_223_372_036_854_775_807)
        _timestamp(self.created_at, "created_at")
        _hash(self.envelope_id, "envelope_id")
        if not isinstance(self.entries, (list, tuple)) or not self.entries:
            _fail("entries must be a non-empty sequence")
        if len(self.entries) > MAX_JOURNAL_ENTRIES:
            _fail("journal has too many entries")
        if any(not isinstance(entry, JournalEntry) for entry in self.entries):
            _fail("entries must contain JournalEntry values")
        entries = tuple(self.entries)
        object.__setattr__(self, "entries", entries)
        _hash(self.entries_digest, "entries_digest")
        expected = content_id([entry.to_dict() for entry in entries])
        if not _constant_equal(self.entries_digest, expected):
            raise RelayIntegrityError("journal entries digest does not match", code="entries_digest_mismatch")
        if self.signature:
            _signature(self.signature)

    def _signed_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "device_id": self.device_id,
            "journal_id": self.journal_id,
            "sequence": self.sequence,
            "created_at": self.created_at,
            "envelope_id": self.envelope_id,
            "entries_digest": self.entries_digest,
        }

    @property
    def content_id(self) -> str:
        return content_id(self._signed_dict())

    @classmethod
    def from_mapping(cls, value: Any) -> "Journal":
        value = _mapping(value)
        required = {
            "schema_version", "device_id", "journal_id", "sequence", "created_at",
            "envelope_id", "entries", "entries_digest",
        }
        _fields(value, required, {"signature"})
        raw_entries = value["entries"]
        if not isinstance(raw_entries, (list, tuple)) or not raw_entries:
            _fail("entries must be a non-empty JSON array")
        if len(raw_entries) > MAX_JOURNAL_ENTRIES:
            _fail("journal has too many entries")
        entries = tuple(JournalEntry.from_mapping(item) for item in raw_entries)
        return cls(
            device_id=value["device_id"], journal_id=value["journal_id"],
            sequence=value["sequence"], created_at=value["created_at"],
            envelope_id=value["envelope_id"], entries=entries,
            entries_digest=value["entries_digest"], signature=value.get("signature", ""),
            schema_version=value["schema_version"],
        )

    def to_dict(self) -> dict[str, Any]:
        result = self._signed_dict()
        result["entries"] = [entry.to_dict() for entry in self.entries]
        result["signature"] = self.signature
        return result


def build_journal(envelope: DeviceEnvelope, journal_id: str, sequence: int,
                  created_at: str, entries: Sequence[JournalEntry]) -> Journal:
    entries = tuple(entries)
    return Journal(
        device_id=envelope.device_id, journal_id=journal_id, sequence=sequence,
        created_at=created_at, envelope_id=envelope.content_id, entries=entries,
        entries_digest=content_id([entry.to_dict() for entry in entries]),
    )


def sign_journal(journal: Journal, secret: bytes) -> Journal:
    secret = _secret(secret, "device secret")
    signature = _hmac(secret, _JOURNAL_DOMAIN, journal._signed_dict())
    return replace(journal, signature=signature)


def verify_journal(journal: Any, envelope: DeviceEnvelope, secret: bytes) -> Journal:
    if not isinstance(journal, Journal):
        journal = Journal.from_mapping(journal)
    secret = _secret(secret, "device secret")
    if journal.device_id != envelope.device_id or journal.envelope_id != envelope.content_id:
        raise RelayIntegrityError("journal is not bound to this device envelope",
                                  code="journal_binding_mismatch")
    expected = _hmac(secret, _JOURNAL_DOMAIN, journal._signed_dict())
    if not journal.signature or not _constant_equal(journal.signature, expected):
        raise RelayAuthenticationError("journal signature is invalid", code="invalid_signature")
    return journal


@dataclass(frozen=True)
class Acknowledgement:
    device_id: str
    journal_id: str
    sequence: int
    entry_id: str
    server_entry_id: str
    status: str
    timestamp: str
    result_reference: str
    request_id: str
    reason_code: Optional[str] = None
    reason_detail: Optional[str] = None
    signature: str = ""
    schema_version: int = SCHEMA_VERSION
    # Absent on legacy global-key ACKs. New production ACKs bind the device's
    # verification key ID into the signature so rotation does not invalidate
    # already-delivered evidence.
    ack_key_id: Optional[str] = None

    def __post_init__(self) -> None:
        _integer(self.schema_version, "schema_version", minimum=SCHEMA_VERSION,
                 maximum=SCHEMA_VERSION)
        _identifier(self.device_id, "device_id")
        _identifier(self.journal_id, "journal_id")
        _integer(self.sequence, "sequence", maximum=9_223_372_036_854_775_807)
        _identifier(self.entry_id, "entry_id")
        if self.ack_key_id is not None:
            _identifier(self.ack_key_id, "ack_key_id")
        _hash(self.server_entry_id, "server_entry_id")
        if not isinstance(self.status, str) or self.status not in ACK_STATUSES:
            _fail("unknown acknowledgement status")
        _timestamp(self.timestamp, "timestamp")
        _text(self.result_reference, "result_reference")
        _hash(self.request_id, "request_id")
        if self.reason_code is not None:
            _identifier(self.reason_code, "reason_code")
        if self.reason_detail is not None:
            _text(self.reason_detail, "reason_detail", maximum=512)
        if self.signature:
            _signature(self.signature)

    def _signed_dict(self) -> dict[str, Any]:
        result = {
            "schema_version": self.schema_version,
            "device_id": self.device_id,
            "journal_id": self.journal_id,
            "sequence": self.sequence,
            "entry_id": self.entry_id,
            "server_entry_id": self.server_entry_id,
            "status": self.status,
            "timestamp": self.timestamp,
            "result_reference": self.result_reference,
            "request_id": self.request_id,
            "reason_code": self.reason_code,
            "reason_detail": self.reason_detail,
        }
        # Do not add a null field to legacy signed objects: their byte-for-byte
        # canonical signature input must remain unchanged.
        if self.ack_key_id is not None:
            result["ack_key_id"] = self.ack_key_id
        return result

    @classmethod
    def from_mapping(cls, value: Any) -> "Acknowledgement":
        value = _mapping(value, max_bytes=MAX_ENVELOPE_BYTES)
        required = {
            "schema_version", "device_id", "journal_id", "sequence", "entry_id",
            "server_entry_id", "status", "timestamp", "result_reference", "request_id",
        }
        _fields(value, required, {"reason_code", "reason_detail", "signature", "ack_key_id"})
        return cls(
            device_id=value["device_id"], journal_id=value["journal_id"],
            sequence=value["sequence"], entry_id=value["entry_id"],
            server_entry_id=value["server_entry_id"], status=value["status"],
            timestamp=value["timestamp"], result_reference=value["result_reference"],
            request_id=value["request_id"], reason_code=value.get("reason_code"),
            reason_detail=value.get("reason_detail"), signature=value.get("signature", ""),
            schema_version=value["schema_version"], ack_key_id=value.get("ack_key_id"),
        )

    def to_dict(self) -> dict[str, Any]:
        result = self._signed_dict()
        result["signature"] = self.signature
        return result


def verify_acknowledgement(acknowledgement: Any, server_secret: bytes) -> Acknowledgement:
    """Verify a legacy global-key or per-device ACK with caller-held key bytes.

    The bytes-only API is intentionally unchanged for backward compatibility.
    Production callers select the secret by ``ack_key_id`` and use
    :func:`verify_device_acknowledgement` to enforce device/key binding.
    """
    if not isinstance(acknowledgement, Acknowledgement):
        acknowledgement = Acknowledgement.from_mapping(acknowledgement)
    server_secret = _secret(server_secret, "server acknowledgement secret")
    if not acknowledgement.signature:
        raise RelayAuthenticationError("acknowledgement is unsigned", code="invalid_signature")
    expected = _hmac(server_secret, _ACK_DOMAIN, acknowledgement._signed_dict(),
                     max_bytes=MAX_ENVELOPE_BYTES)
    if not _constant_equal(acknowledgement.signature, expected):
        raise RelayAuthenticationError("acknowledgement signature is invalid",
                                       code="invalid_signature")
    return acknowledgement


def verify_device_acknowledgement(
    acknowledgement: Any, secret: bytes, *, device_id: Optional[str] = None,
    ack_key_id: Optional[str] = None, expires_at: Optional[int] = None,
) -> Acknowledgement:
    """Verify an ACK and bind it to the expected device and provisioned key.

    Expiry controls issuance of new ACKs. Historical ACKs remain verifiable
    after rotation/expiry, but their signed timestamp must precede key expiry.
    """
    acknowledgement = verify_acknowledgement(acknowledgement, secret)
    if device_id is not None:
        device_id = _identifier(device_id, "device_id")
        if acknowledgement.device_id != device_id:
            raise RelayIntegrityError("acknowledgement is bound to another device",
                                      code="ack_device_binding_mismatch")
    if acknowledgement.ack_key_id is None:
        raise RelayAuthenticationError("acknowledgement has no device key ID",
                                       code="ack_key_missing")
    if ack_key_id is not None:
        ack_key_id = _identifier(ack_key_id, "ack_key_id")
        if acknowledgement.ack_key_id != ack_key_id:
            raise RelayIntegrityError("acknowledgement uses another key",
                                      code="ack_key_binding_mismatch")
    if expires_at is not None:
        expires_at = _unix_seconds(expires_at, "ack key expires_at")
        signed_at = int(datetime.strptime(
            acknowledgement.timestamp, "%Y-%m-%dT%H:%M:%SZ",
        ).replace(tzinfo=timezone.utc).timestamp())
        if signed_at >= expires_at:
            raise RelayAuthorizationError("acknowledgement was signed after key expiry",
                                          code="ack_key_expired")
    return acknowledgement


@dataclass(frozen=True)
class RelayDeltaChange:
    revision: Optional[int]
    entity: str
    entity_id: int
    operation: str
    row: Optional[Mapping[str, Any]] = None

    def __post_init__(self) -> None:
        if not isinstance(self.entity, str) or self.entity not in DELTA_ENTITIES:
            _fail("unknown delta entity", RelayAuthorizationError, "entity_not_allowed")
        _integer(self.entity_id, "entity_id")
        if self.revision is not None:
            _integer(self.revision, "revision", minimum=0)
        if self.operation not in ("create", "update", "delete", "snapshot"):
            _fail("unknown delta operation")
        if self.operation == "delete":
            if self.row is not None:
                _fail("delete delta must contain only a tombstone")
        elif self.operation == "snapshot":
            if self.revision is not None:
                _fail("baseline snapshot must not claim a log revision")
            if self.row is None:
                _fail("baseline snapshot row is missing")
        else:
            if self.revision is None or self.row is None:
                _fail("revisioned delta requires a revision and row snapshot")
        if self.row is not None:
            row = _mapping(self.row, max_bytes=64 * 1024)
            if row.get("id") != self.entity_id:
                _fail("delta row ID does not match its identity")
            object.__setattr__(self, "row", _freeze(row))

    @classmethod
    def from_mapping(cls, value: Any) -> "RelayDeltaChange":
        value = _mapping(value, max_bytes=64 * 1024)
        required = {"revision", "entity", "entity_id", "operation"}
        _fields(value, required, {"row"})
        return cls(
            revision=value["revision"], entity=value["entity"],
            entity_id=value["entity_id"], operation=value["operation"],
            row=value.get("row"),
        )

    def to_dict(self) -> dict[str, Any]:
        result = {
            "revision": self.revision, "entity": self.entity,
            "entity_id": self.entity_id, "operation": self.operation,
        }
        if self.row is not None:
            result["row"] = _thaw(self.row)
        return result


@dataclass(frozen=True)
class DeviceDeltaBatch:
    device_id: str
    user_id: str
    ack_key_id: str
    issued_at: int
    expires_at: int
    baseline: bool
    baseline_complete: bool
    from_revision: int
    to_revision: int
    changes: tuple[RelayDeltaChange, ...]
    timestamp: str
    signature: str = ""
    schema_version: int = SCHEMA_VERSION
    generation_id: Optional[str] = None
    page_index: Optional[int] = None
    page_count: Optional[int] = None

    def __post_init__(self) -> None:
        _integer(self.schema_version, "schema_version", minimum=DELTA_LEGACY_SCHEMA_VERSION,
                 maximum=DELTA_SCHEMA_VERSION)
        if self.schema_version == DELTA_SCHEMA_VERSION:
            _identifier(self.generation_id, "generation_id")
            page_count = _integer(self.page_count, "page_count", minimum=1,
                                  maximum=MAX_DELTA_PAGE_COUNT)
            page_index = _integer(self.page_index, "page_index", minimum=0,
                                  maximum=page_count - 1)
            if not self.baseline and page_count != 1:
                _fail("ordered delta must be a single page")
            if self.baseline and self.baseline_complete != (page_index == page_count - 1):
                _fail("only the final baseline page may be complete")
        elif any(value is not None for value in (self.generation_id, self.page_index, self.page_count)):
            _fail("legacy delta pages must not carry generation metadata")
        _identifier(self.device_id, "device_id")
        if isinstance(self.user_id, int) and not isinstance(self.user_id, bool):
            _integer(self.user_id, "user_id")
            object.__setattr__(self, "user_id", str(self.user_id))
        else:
            _text(self.user_id, "user_id", maximum=MAX_ID_LENGTH)
        _identifier(self.ack_key_id, "ack_key_id")
        _unix_seconds(self.issued_at, "issued_at")
        _unix_seconds(self.expires_at, "expires_at")
        if self.expires_at <= self.issued_at:
            _fail("expires_at must be later than issued_at")
        _boolean(self.baseline, "baseline")
        _boolean(self.baseline_complete, "baseline_complete")
        _integer(self.from_revision, "from_revision", minimum=0)
        _integer(self.to_revision, "to_revision", minimum=0)
        if self.to_revision < self.from_revision:
            _fail("to_revision precedes from_revision")
        if self.baseline and self.from_revision != 0:
            _fail("baseline must start at revision zero")
        if not self.baseline and self.to_revision <= self.from_revision:
            _fail("ordered delta must advance the revision")
        if not isinstance(self.changes, (list, tuple)) or len(self.changes) > MAX_DELTA_CHANGES:
            _fail("delta change count is outside the supported range")
        if any(not isinstance(item, RelayDeltaChange) for item in self.changes):
            _fail("delta changes must be RelayDeltaChange values")
        changes = tuple(self.changes)
        if self.baseline and any(item.operation != "snapshot" for item in changes):
            _fail("baseline may contain only current-row snapshots")
        if not self.baseline and any(item.operation == "snapshot" for item in changes):
            _fail("ordered delta cannot contain baseline snapshots")
        revisions = [item.revision for item in changes if item.revision is not None]
        if revisions != sorted(set(revisions)):
            _fail("delta revisions must be strictly increasing")
        if revisions and (revisions[0] <= self.from_revision or revisions[-1] > self.to_revision):
            _fail("delta revisions fall outside the declared cursor range")
        object.__setattr__(self, "changes", changes)
        _timestamp(self.timestamp, "timestamp")
        if self.signature:
            _signature(self.signature)

    def _signed_dict(self) -> dict[str, Any]:
        result = {
            "schema_version": self.schema_version,
            "device_id": self.device_id, "user_id": self.user_id,
            "ack_key_id": self.ack_key_id,
            "issued_at": self.issued_at, "expires_at": self.expires_at,
            "baseline": self.baseline, "baseline_complete": self.baseline_complete,
            "from_revision": self.from_revision, "to_revision": self.to_revision,
            "changes": [item.to_dict() for item in self.changes],
            "timestamp": self.timestamp,
        }
        if self.schema_version == DELTA_SCHEMA_VERSION:
            result.update({
                "generation_id": self.generation_id,
                "page_index": self.page_index,
                "page_count": self.page_count,
            })
        return result

    @property
    def content_id(self) -> str:
        return content_id(self._signed_dict())

    @classmethod
    def from_mapping(cls, value: Any) -> "DeviceDeltaBatch":
        value = _mapping(value)
        required = {
            "schema_version", "device_id", "user_id", "ack_key_id", "issued_at",
            "expires_at", "baseline", "baseline_complete", "from_revision",
            "to_revision", "changes", "timestamp",
        }
        schema_version = _integer(value.get("schema_version"), "schema_version",
                                  minimum=DELTA_LEGACY_SCHEMA_VERSION,
                                  maximum=DELTA_SCHEMA_VERSION)
        optional = {"signature"}
        if schema_version == DELTA_SCHEMA_VERSION:
            required |= {"generation_id", "page_index", "page_count"}
        _fields(value, required, optional)
        raw_changes = value["changes"]
        if not isinstance(raw_changes, (list, tuple)):
            _fail("delta changes must be a JSON array")
        return cls(
            device_id=value["device_id"], user_id=value["user_id"],
            ack_key_id=value["ack_key_id"], issued_at=value["issued_at"],
            expires_at=value["expires_at"], baseline=value["baseline"],
            baseline_complete=value["baseline_complete"],
            from_revision=value["from_revision"], to_revision=value["to_revision"],
            changes=tuple(RelayDeltaChange.from_mapping(item) for item in raw_changes),
            timestamp=value["timestamp"], signature=value.get("signature", ""),
            schema_version=schema_version,
            generation_id=value.get("generation_id"),
            page_index=value.get("page_index"), page_count=value.get("page_count"),
        )

    def to_dict(self) -> dict[str, Any]:
        result = self._signed_dict()
        result["signature"] = self.signature
        return result


def sign_delta_batch(batch: DeviceDeltaBatch, secret: bytes) -> DeviceDeltaBatch:
    secret = _secret(secret, "device delta secret")
    signature = _hmac(secret, _DELTA_DOMAIN, batch._signed_dict())
    return replace(batch, signature=signature)


def validate_delta_generation(pages: Sequence[DeviceDeltaBatch]) -> tuple[DeviceDeltaBatch, ...]:
    """Return one complete v2 generation in page order, rejecting any ambiguity.

    Signatures must be checked separately by the transport caller. Reordering is
    harmless only because page_index is signed; missing, duplicate, mixed, or
    conflicting generations never produce a guessed snapshot.
    """
    if not isinstance(pages, (list, tuple)) or not pages:
        _fail("delta generation is empty", RelayIntegrityError, "incomplete_generation")
    if any(not isinstance(page, DeviceDeltaBatch) for page in pages):
        _fail("delta generation must contain DeviceDeltaBatch values")
    if any(page.schema_version != DELTA_SCHEMA_VERSION for page in pages):
        _fail("v1 pages cannot be assembled as a v2 generation",
              RelayIntegrityError, "generation_schema_mismatch")
    first = pages[0]
    binding = (first.device_id, first.user_id, first.ack_key_id, first.issued_at,
               first.expires_at, first.baseline, first.from_revision, first.to_revision,
               first.generation_id, first.page_count)
    for page in pages:
        if (page.device_id, page.user_id, page.ack_key_id, page.issued_at,
                page.expires_at, page.baseline, page.from_revision, page.to_revision,
                page.generation_id, page.page_count) != binding:
            _fail("delta generation identity is inconsistent",
                  RelayIntegrityError, "generation_mismatch")
    ordered = tuple(sorted(pages, key=lambda page: page.page_index))
    if tuple(page.page_index for page in ordered) != tuple(range(first.page_count)):
        _fail("delta generation has duplicate or missing pages",
              RelayIntegrityError, "incomplete_generation")
    if not first.baseline or not ordered[-1].baseline_complete:
        _fail("delta generation is not a complete baseline",
              RelayIntegrityError, "incomplete_generation")
    return ordered


def verify_delta_batch(batch: Any, secret: bytes, *, device_id: Optional[str] = None,
                       user_id: Optional[str] = None, ack_key_id: Optional[str] = None,
                       expires_at: Optional[int] = None) -> DeviceDeltaBatch:
    if not isinstance(batch, DeviceDeltaBatch):
        batch = DeviceDeltaBatch.from_mapping(batch)
    secret = _secret(secret, "device delta secret")
    expected = _hmac(secret, _DELTA_DOMAIN, batch._signed_dict())
    if not batch.signature or not _constant_equal(batch.signature, expected):
        raise RelayAuthenticationError("delta signature is invalid", code="invalid_signature")
    if device_id is not None and batch.device_id != _identifier(device_id, "device_id"):
        raise RelayIntegrityError("delta is bound to another device", code="delta_device_binding_mismatch")
    if user_id is not None and batch.user_id != str(user_id):
        raise RelayIntegrityError("delta is bound to another user", code="delta_user_binding_mismatch")
    if ack_key_id is not None and batch.ack_key_id != _identifier(ack_key_id, "ack_key_id"):
        raise RelayIntegrityError("delta uses another key", code="delta_key_binding_mismatch")
    signed_at = int(datetime.strptime(
        batch.timestamp, "%Y-%m-%dT%H:%M:%SZ",
    ).replace(tzinfo=timezone.utc).timestamp())
    effective_expiry = batch.expires_at if expires_at is None else _unix_seconds(expires_at, "expires_at")
    if signed_at >= effective_expiry:
        raise RelayAuthorizationError("delta was signed after key expiry", code="delta_key_expired")
    return batch


@dataclass(frozen=True)
class JournalReceipt:
    device_id: str
    journal_id: str
    sequence: int
    acknowledgements: tuple[Acknowledgement, ...]
    schema_version: int = SCHEMA_VERSION

    def __post_init__(self) -> None:
        _integer(self.schema_version, "schema_version", minimum=SCHEMA_VERSION,
                 maximum=SCHEMA_VERSION)
        _identifier(self.device_id, "device_id")
        _identifier(self.journal_id, "journal_id")
        _integer(self.sequence, "sequence", maximum=9_223_372_036_854_775_807)
        if not isinstance(self.acknowledgements, (list, tuple)):
            _fail("acknowledgements must be a sequence")
        acknowledgements = tuple(self.acknowledgements)
        if any(not isinstance(item, Acknowledgement) for item in acknowledgements):
            _fail("acknowledgements must contain Acknowledgement values")
        object.__setattr__(self, "acknowledgements", acknowledgements)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "device_id": self.device_id,
            "journal_id": self.journal_id,
            "sequence": self.sequence,
            "acknowledgements": [item.to_dict() for item in self.acknowledgements],
        }


@dataclass(frozen=True)
class ConflictSide:
    device_id: str
    journal_id: str
    sequence: int
    entry_id: str
    entity: str
    operation: str
    payload: Mapping[str, Any]
    base_revision: Optional[int]
    idempotency_key: str
    request_id: str
    server_entry_id: str
    result_reference: Optional[str]

    def __post_init__(self) -> None:
        _identifier(self.device_id, "device_id")
        _identifier(self.journal_id, "journal_id")
        _integer(self.sequence, "sequence", maximum=9_223_372_036_854_775_807)
        _identifier(self.entry_id, "entry_id")
        _entity_operation(self.entity, self.operation)
        payload = validate_payload(self.entity, self.payload, self.operation)
        object.__setattr__(self, "payload", _freeze(payload))
        if self.base_revision is not None:
            _integer(self.base_revision, "base_revision")
        _identifier(self.idempotency_key, "idempotency_key")
        _hash(self.request_id, "request_id")
        _hash(self.server_entry_id, "server_entry_id")
        if self.result_reference is not None:
            _text(self.result_reference, "result_reference")

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "journal_id": self.journal_id,
            "sequence": self.sequence,
            "entry_id": self.entry_id,
            "entity": self.entity,
            "operation": self.operation,
            "payload": _thaw(self.payload),
            "base_revision": self.base_revision,
            "idempotency_key": self.idempotency_key,
            "request_id": self.request_id,
            "server_entry_id": self.server_entry_id,
            "result_reference": self.result_reference,
        }


@dataclass(frozen=True)
class ConflictReviewRecord:
    conflict_id: str
    detected_at: str
    original: ConflictSide
    incoming: ConflictSide
    review_state: str = "open"
    resolution: Optional[str] = None
    schema_version: int = SCHEMA_VERSION

    def __post_init__(self) -> None:
        _integer(self.schema_version, "schema_version", minimum=SCHEMA_VERSION,
                 maximum=SCHEMA_VERSION)
        _hash(self.conflict_id, "conflict_id")
        _timestamp(self.detected_at, "detected_at")
        if not isinstance(self.original, ConflictSide) or not isinstance(self.incoming, ConflictSide):
            _fail("conflict sides must be ConflictSide values")
        if self.review_state != "open" or self.resolution is not None:
            _fail("new conflicts must be open and unresolved")
        if (self.original.request_id == self.incoming.request_id
                and self.original.server_entry_id == self.incoming.server_entry_id):
            _fail("conflict sides must identify different requests")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "conflict_id": self.conflict_id,
            "detected_at": self.detected_at,
            "original": self.original.to_dict(),
            "incoming": self.incoming.to_dict(),
            "review_state": self.review_state,
            "resolution": self.resolution,
        }


@dataclass(frozen=True)
class QuarantineRecord:
    quarantine_id: str
    device_id: str
    journal_id: str
    sequence: int
    entry_id: str
    journal_content_id: str
    reason_code: str
    created_at: str
    schema_version: int = SCHEMA_VERSION

    def __post_init__(self) -> None:
        _integer(self.schema_version, "schema_version", minimum=SCHEMA_VERSION,
                 maximum=SCHEMA_VERSION)
        _hash(self.quarantine_id, "quarantine_id")
        _identifier(self.device_id, "device_id")
        _identifier(self.journal_id, "journal_id")
        _integer(self.sequence, "sequence", maximum=9_223_372_036_854_775_807)
        _identifier(self.entry_id, "entry_id")
        _hash(self.journal_content_id, "journal_content_id")
        _identifier(self.reason_code, "reason_code")
        _timestamp(self.created_at, "created_at")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "quarantine_id": self.quarantine_id,
            "device_id": self.device_id,
            "journal_id": self.journal_id,
            "sequence": self.sequence,
            "entry_id": self.entry_id,
            "journal_content_id": self.journal_content_id,
            "reason_code": self.reason_code,
            "created_at": self.created_at,
        }


@dataclass(frozen=True)
class _EntryRecord:
    entry: JournalEntry
    request_id: str
    acknowledgement: Acknowledgement


ApplyHandler = Callable[[JournalEntry, DeviceEnvelope], str]


class RelayServer:
    """Thread-safe in-memory protocol server with a pluggable atomic apply handler.

    Authenticated, well-formed journals receive one signed acknowledgement per
    entry. Invalid envelopes/journals are rejected before any state or apply
    mutation. An apply handler must return a durable result reference and raise
    ApplyRejected only when it definitely did not apply the entry.
    """

    def __init__(self, acknowledgement_secret: bytes, secret_lookup: SecretLookup,
                 revocation_lookup: RevocationLookup, apply_handler: ApplyHandler,
                 *, clock: Optional[Callable[[], int]] = None) -> None:
        self._ack_secret = _secret(acknowledgement_secret, "server acknowledgement secret")
        if not callable(secret_lookup) or not callable(revocation_lookup) or not callable(apply_handler):
            _fail("server lookups and apply handler must be callable")
        self._secret_lookup = secret_lookup
        self._revocation_lookup = revocation_lookup
        self._apply_handler = apply_handler
        self._clock = clock
        self._lock = threading.RLock()
        self._last_sequence: dict[str, int] = {}
        self._journals: dict[tuple[str, str], tuple[str, JournalReceipt]] = {}
        self._entries: dict[tuple[str, str], _EntryRecord] = {}
        self._entry_acks: dict[tuple[str, str, str], Acknowledgement] = {}
        self._idempotency: dict[str, _EntryRecord] = {}
        self._conflicts: list[ConflictReviewRecord] = []
        self._quarantine: list[QuarantineRecord] = []

    @property
    def conflicts(self) -> tuple[ConflictReviewRecord, ...]:
        with self._lock:
            return tuple(self._conflicts)

    @property
    def quarantined(self) -> tuple[QuarantineRecord, ...]:
        with self._lock:
            return tuple(self._quarantine)

    def last_sequence(self, device_id: str) -> int:
        _identifier(device_id, "device_id")
        with self._lock:
            return self._last_sequence.get(device_id, 0)

    def _server_entry_id(self, envelope: DeviceEnvelope, journal: Journal,
                         entry: JournalEntry) -> str:
        return content_id({
            "schema_version": SCHEMA_VERSION,
            "device_id": envelope.device_id,
            "journal_id": journal.journal_id,
            "sequence": journal.sequence,
            "entry_id": entry.entry_id,
            "request_id": entry.request_id,
        })

    def _acknowledge(self, envelope: DeviceEnvelope, journal: Journal,
                     entry: JournalEntry, server_entry_id: str, status: str,
                     timestamp: str, result_reference: str, *,
                     reason_code: Optional[str] = None,
                     reason_detail: Optional[str] = None) -> Acknowledgement:
        acknowledgement = Acknowledgement(
            device_id=envelope.device_id, journal_id=journal.journal_id,
            sequence=journal.sequence, entry_id=entry.entry_id,
            server_entry_id=server_entry_id, status=status, timestamp=timestamp,
            result_reference=result_reference, request_id=entry.request_id,
            reason_code=reason_code, reason_detail=reason_detail,
        )
        signature = _hmac(self._ack_secret, _ACK_DOMAIN, acknowledgement._signed_dict(),
                          max_bytes=MAX_ENVELOPE_BYTES)
        return replace(acknowledgement, signature=signature)

    def _remember(self, envelope: DeviceEnvelope, entry: JournalEntry,
                  acknowledgement: Acknowledgement) -> Acknowledgement:
        record = _EntryRecord(entry, entry.request_id, acknowledgement)
        self._entries.setdefault((envelope.device_id, entry.entry_id), record)
        self._entry_acks.setdefault(
            (envelope.device_id, entry.entry_id, entry.request_id), acknowledgement,
        )
        return acknowledgement

    def _side(self, record: _EntryRecord) -> ConflictSide:
        entry = record.entry
        acknowledgement = record.acknowledgement
        return ConflictSide(
            device_id=acknowledgement.device_id, journal_id=acknowledgement.journal_id,
            sequence=acknowledgement.sequence, entry_id=entry.entry_id,
            entity=entry.entity, operation=entry.operation, payload=entry.payload,
            base_revision=entry.base_revision, idempotency_key=entry.idempotency_key,
            request_id=record.request_id,
            server_entry_id=record.acknowledgement.server_entry_id,
            result_reference=record.acknowledgement.result_reference,
        )

    def _conflict(self, envelope: DeviceEnvelope, journal: Journal,
                  entry: JournalEntry, original: _EntryRecord, timestamp: str,
                  reason_code: str) -> Acknowledgement:
        incoming_id = self._server_entry_id(envelope, journal, entry)
        conflict_id = content_id({
            "original_server_entry_id": original.acknowledgement.server_entry_id,
            "incoming_server_entry_id": incoming_id,
            "original_request_id": original.request_id,
            "incoming_request_id": entry.request_id,
            "idempotency_key": entry.idempotency_key,
        })
        record = ConflictReviewRecord(
            conflict_id=conflict_id, detected_at=timestamp,
            original=self._side(original),
            incoming=ConflictSide(
                device_id=envelope.device_id, journal_id=journal.journal_id,
                sequence=journal.sequence, entry_id=entry.entry_id,
                entity=entry.entity, operation=entry.operation, payload=entry.payload,
                base_revision=entry.base_revision, idempotency_key=entry.idempotency_key,
                request_id=entry.request_id, server_entry_id=incoming_id,
                result_reference=None,
            ),
        )
        self._conflicts.append(record)
        acknowledgement = self._acknowledge(
            envelope, journal, entry, incoming_id, "conflict", timestamp,
            "conflict:" + conflict_id, reason_code=reason_code,
        )
        return self._remember(envelope, entry, acknowledgement)

    def _quarantine_entry(self, envelope: DeviceEnvelope, journal: Journal,
                          entry: JournalEntry, timestamp: str,
                          reason_code: str) -> Acknowledgement:
        server_entry_id = self._server_entry_id(envelope, journal, entry)
        quarantine_id = content_id({
            "journal_content_id": journal.content_id,
            "entry_id": entry.entry_id,
            "request_id": entry.request_id,
        })
        record = QuarantineRecord(
            quarantine_id=quarantine_id, device_id=envelope.device_id,
            journal_id=journal.journal_id, sequence=journal.sequence,
            entry_id=entry.entry_id, journal_content_id=journal.content_id,
            reason_code=reason_code, created_at=timestamp,
        )
        self._quarantine.append(record)
        acknowledgement = self._acknowledge(
            envelope, journal, entry, server_entry_id, "quarantined", timestamp,
            "quarantine:" + quarantine_id, reason_code=reason_code,
        )
        return self._remember(envelope, entry, acknowledgement)

    def _reject(self, envelope: DeviceEnvelope, journal: Journal,
                entry: JournalEntry, timestamp: str, reason_code: str,
                detail: Optional[str] = None) -> Acknowledgement:
        server_entry_id = self._server_entry_id(envelope, journal, entry)
        acknowledgement = self._acknowledge(
            envelope, journal, entry, server_entry_id, "rejected", timestamp,
            "rejected:" + server_entry_id, reason_code=reason_code,
            reason_detail=detail,
        )
        return self._remember(envelope, entry, acknowledgement)

    def _process_entry(self, envelope: DeviceEnvelope, journal: Journal,
                       entry: JournalEntry, timestamp: str) -> Acknowledgement:
        exact_entry = self._entry_acks.get(
            (envelope.device_id, entry.entry_id, entry.request_id)
        )
        if exact_entry is not None:
            return exact_entry
        prior_entry = self._entries.get((envelope.device_id, entry.entry_id))
        if prior_entry is not None:
            return self._conflict(
                envelope, journal, entry, prior_entry, timestamp, "entry_id_reused",
            )

        permission = EntityPermission(entry.entity, entry.operation)
        if permission not in envelope.permissions:
            return self._reject(
                envelope, journal, entry, timestamp, "permission_denied",
                "device permission does not allow this entity/operation",
            )

        if entry.base_revision not in (None, 0) and entry.operation == "create":
            return self._reject(
                envelope, journal, entry, timestamp, "revision_conflict",
                "create entries require a null or zero base_revision",
            )

        prior_key = self._idempotency.get(entry.idempotency_key)
        if prior_key is not None:
            if prior_key.request_id == entry.request_id:
                acknowledgement = self._acknowledge(
                    envelope, journal, entry,
                    prior_key.acknowledgement.server_entry_id, "duplicate", timestamp,
                    prior_key.acknowledgement.result_reference,
                    reason_code="idempotency_replay",
                )
                return self._remember(envelope, entry, acknowledgement)
            return self._conflict(
                envelope, journal, entry, prior_key, timestamp, "idempotency_key_conflict",
            )

        server_entry_id = self._server_entry_id(envelope, journal, entry)
        try:
            result_reference = self._apply_handler(entry, envelope)
        except ApplyRejected as exc:
            reason_detail = exc.detail or "apply handler rejected the entry"
            acknowledgement = self._reject(
                envelope, journal, entry, timestamp, exc.code, reason_detail,
            )
            self._idempotency[entry.idempotency_key] = self._entries[
                (envelope.device_id, entry.entry_id)
            ]
            return acknowledgement
        result_reference = _text(result_reference, "apply result_reference")
        acknowledgement = self._acknowledge(
            envelope, journal, entry, server_entry_id, "applied", timestamp,
            result_reference,
        )
        self._remember(envelope, entry, acknowledgement)
        self._idempotency[entry.idempotency_key] = self._entries[
            (envelope.device_id, entry.entry_id)
        ]
        return acknowledgement

    def receive(self, envelope: Any, journal: Any, *, now: Optional[int] = None,
                clock: Optional[Callable[[], int]] = None) -> JournalReceipt:
        if not isinstance(envelope, DeviceEnvelope):
            envelope = DeviceEnvelope.from_mapping(envelope)
        if not isinstance(journal, Journal):
            journal = Journal.from_mapping(journal)
        effective_clock = self._clock if clock is None else clock
        current_time = _now(effective_clock) if now is None else _unix_seconds(now, "now")
        secret = _lookup_secret(self._secret_lookup, envelope.device_id, envelope.key_id)
        _verify_envelope(envelope, secret, self._revocation_lookup, current_time)
        verify_journal(journal, envelope, secret)
        timestamp = utc_timestamp(current_time)

        with self._lock:
            known = self._journals.get((envelope.device_id, journal.journal_id))
            if known is not None:
                if known[0] != journal.content_id:
                    raise RelayConflictError("journal_id was reused with different content",
                                             code="journal_id_conflict")
                return known[1]

            expected = self._last_sequence.get(envelope.device_id, 0) + 1
            if journal.sequence != expected:
                reason = "sequence_gap" if journal.sequence > expected else "stale_sequence"
                acknowledgements = tuple(
                    self._quarantine_entry(envelope, journal, entry, timestamp, reason)
                    for entry in journal.entries
                )
            else:
                acknowledgements = tuple(
                    self._process_entry(envelope, journal, entry, timestamp)
                    for entry in journal.entries
                )
                self._last_sequence[envelope.device_id] = journal.sequence

            receipt = JournalReceipt(
                device_id=envelope.device_id, journal_id=journal.journal_id,
                sequence=journal.sequence, acknowledgements=acknowledgements,
            )
            self._journals[(envelope.device_id, journal.journal_id)] = (
                journal.content_id, receipt,
            )
            return receipt


@dataclass(frozen=True)
class OutboxMessage:
    envelope: Mapping[str, Any]
    journal: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "envelope", _freeze(_thaw(self.envelope)))
        object.__setattr__(self, "journal", _freeze(_thaw(self.journal)))
        canonical_json(self.envelope, max_bytes=MAX_ENVELOPE_BYTES)
        canonical_json(self.journal)

    def to_dict(self) -> dict[str, Any]:
        return {"envelope": _thaw(self.envelope), "journal": _thaw(self.journal)}


@dataclass(frozen=True)
class InboxMessage:
    envelope: Mapping[str, Any]
    journal: Mapping[str, Any]
    received_at: str

    def __post_init__(self) -> None:
        _timestamp(self.received_at, "received_at")
        object.__setattr__(self, "envelope", _freeze(_thaw(self.envelope)))
        object.__setattr__(self, "journal", _freeze(_thaw(self.journal)))
        canonical_json(self.envelope, max_bytes=MAX_ENVELOPE_BYTES)
        canonical_json(self.journal)

    def to_dict(self) -> dict[str, Any]:
        return {
            "envelope": _thaw(self.envelope), "journal": _thaw(self.journal),
            "received_at": self.received_at,
        }


def _wire_snapshot(value: Any, *, envelope: bool = False) -> Mapping[str, Any]:
    if isinstance(value, (DeviceEnvelope, Journal)):
        value = value.to_dict()
    value = _mapping(value, max_bytes=MAX_ENVELOPE_BYTES if envelope else MAX_MESSAGE_BYTES)
    return _freeze(_thaw(value))


class MemoryTransport:
    """Immutable-snapshot fake outbox/server inbox with optional local delivery."""

    def __init__(self, server: Optional[RelayServer] = None,
                 *, clock: Optional[Callable[[], int]] = None) -> None:
        if server is not None and not isinstance(server, RelayServer):
            _fail("server must be a RelayServer")
        self._server = server
        self._clock = clock
        self._outbox: list[OutboxMessage] = []
        self._inbox: list[InboxMessage] = []

    @property
    def outbox(self) -> tuple[OutboxMessage, ...]:
        return tuple(self._outbox)

    @property
    def server_inbox(self) -> tuple[InboxMessage, ...]:
        return tuple(self._inbox)

    def send(self, envelope: Any, journal: Any) -> Optional[JournalReceipt]:
        envelope_snapshot = _wire_snapshot(envelope, envelope=True)
        journal_snapshot = _wire_snapshot(journal)
        self._outbox.append(OutboxMessage(envelope_snapshot, journal_snapshot))
        if self._server is None:
            return None
        received_at = utc_timestamp(_now(self._clock))
        self._inbox.append(InboxMessage(envelope_snapshot, journal_snapshot, received_at))
        return self._server.receive(envelope_snapshot, journal_snapshot)
