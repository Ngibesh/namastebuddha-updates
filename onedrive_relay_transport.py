"""Bounded OneDrive file transport and durable laptop relay worker.

The only remote layout is::

    Namaste Buddha ERP/DEVICE_RELAY/v1/inbox/<device>/<sequence>-<journal>.json
    Namaste Buddha ERP/DEVICE_RELAY/v1/acknowledgements/<device>/<journal>.json
    Namaste Buddha ERP/DEVICE_RELAY/v1/deltas/<device>/<from>-<to>-<kind>-<hash>.json

Files are immutable evidence: uploads never replace different bytes and this
module never deletes remote objects.  ``MobileRelayClient`` accepts an
acknowledgement secret only as a per-call argument; it deliberately has no
server-secret field, configuration, or persistence.  No network or OAuth flow
is started at import time.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import sqlite3
import threading
import time
import uuid
from abc import ABC, abstractmethod
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

import onedrive_relay as relay
from onedrive_relay_store import DeviceACKKey, SQLiteRelayServer
from onedrive_sync import (
    MAX_GENERIC_FILE_BYTES,
    MAX_LIST_PAGE_SIZE,
    ROOT_FOLDER_NAME,
    GraphRequestError,
    OneDriveClient,
)

RELAY_ROOT = f"{ROOT_FOLDER_NAME}/DEVICE_RELAY/v1"
INBOX_FOLDER = f"{RELAY_ROOT}/inbox"
ACK_FOLDER = f"{RELAY_ROOT}/acknowledgements"
DELTA_FOLDER = f"{RELAY_ROOT}/deltas"
MAX_DELTA_CHANGES = relay.MAX_DELTA_CHANGES
MAX_FILE_BYTES = min(relay.MAX_MESSAGE_BYTES, MAX_GENERIC_FILE_BYTES)
SEQUENCE_WIDTH = 20
MAX_SEQUENCE = 9_223_372_036_854_775_807
MAX_LIST_PAGES = 500
DEFAULT_PAGE_SIZE = 50
DEFAULT_MAX_JOURNALS = 100
DEFAULT_MAX_ATTEMPTS = 5
DEFAULT_BACKOFF_SECONDS = 1
MAX_BACKOFF_SECONDS = 60
TRANSPORT_SCHEMA_VERSION = 4

_PATH_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")
_INBOX_NAME_RE = re.compile(r"([0-9]{20})-([A-Za-z0-9][A-Za-z0-9._-]{0,127})\.json\Z")
_ACK_NAME_RE = re.compile(r"([A-Za-z0-9][A-Za-z0-9._-]{0,127})\.json\Z")
_DELTA_NAME_RE = re.compile(
    r"([0-9]{20})-([0-9]{20})-([bd])-([0-9a-f]{16})\.json\Z"
)
_SAFE_ERROR_CODES = frozenset({
    "relay_error", "validation_error", "integrity_error", "authentication_error",
    "authorization_error", "conflict", "apply_rejected", "invalid_signature",
    "unknown_device", "secret_lookup_failed", "revocation_lookup_failed",
    "stale_revocation_state", "device_revoked", "envelope_expired",
    "envelope_not_yet_valid", "entries_digest_mismatch", "journal_binding_mismatch",
    "journal_id_conflict", "path_content_mismatch", "receipt_binding_mismatch",
    "ack_not_found", "invalid_relay_path", "size_limit", "remote_name_conflict",
    "network_error", "not_found", "page_limit", "untrusted_redirect",
    "invalid_response", "incomplete_upload", "redirect_limit", "unauthorized",
    "rate_limited", "server_error", "http_error", "graph_error", "worker_busy",
    "local_store_busy", "transport_error", "unknown_file", "unknown_folder",
    "invalid_device_folder", "invalid_state", "work_missing", "wal_unavailable",
    "schema_version_mismatch", "lease_lost", "handler_transaction_control",
    "device_id_conflict", "device_disabled", "key_id_conflict",
    "device_key_expired", "device_identity_mismatch", "stored_envelope_mismatch",
    "entry_missing", "journal_not_found", "ack_source_cycle", "ack_missing",
    "ack_source_mismatch", "journal_not_processed", "ack_incomplete",
    "ack_key_missing", "ack_key_binding_mismatch", "ack_device_binding_mismatch",
    "ack_key_expired", "unknown_ack_key", "revision_conflict",
    "delta_device_binding_mismatch", "delta_user_binding_mismatch",
    "delta_key_binding_mismatch", "delta_key_expired", "delta_authorizer_missing",
    "change_log_unavailable", "delta_cursor_gap", "delta_size_limit",
})
_UNSET = object()


class RelayPathError(relay.RelayValidationError):
    code = "invalid_relay_path"


class RelaySizeError(relay.RelayValidationError):
    code = "size_limit"


class RelayNameConflict(relay.RelayConflictError):
    code = "remote_name_conflict"


class RelayTransportError(relay.RelayError):
    """Sanitized transport failure containing no URL, token, or response body."""


class WorkerBusy(RelayTransportError):
    code = "worker_busy"


@dataclass(frozen=True)
class RemoteFile:
    item_id: Optional[str]
    name: str
    path: str
    size: Optional[int]
    is_folder: bool = False
    is_file: bool = True


@dataclass(frozen=True)
class RemotePage:
    items: tuple[RemoteFile, ...]
    next_cursor: Optional[str]


@dataclass(frozen=True)
class RelayPollResult:
    examined: int = 0
    applied: int = 0
    acknowledged: int = 0
    quarantined: int = 0
    blocked: int = 0
    truncated: bool = False
    errors: tuple[str, ...] = ()


@dataclass(frozen=True)
class RelayDeltaPublishResult:
    devices: int = 0
    baselines: int = 0
    batches: int = 0
    changes: int = 0
    skipped: int = 0
    truncated: bool = False
    errors: tuple[str, ...] = ()


@dataclass(frozen=True)
class RelayWorkItem:
    remote_path: str
    device_id: Optional[str]
    journal_id: Optional[str]
    sequence: Optional[int]
    state: str
    attempts: int
    next_attempt: int
    last_error_code: Optional[str]
    acknowledgement_uploaded: bool


def _path_identifier(value: Any, name: str) -> str:
    try:
        value = relay._identifier(value, name)
    except relay.RelayValidationError:
        raise RelayPathError(f"{name} is not safe for a relay path") from None
    if not _PATH_ID_RE.fullmatch(value):
        raise RelayPathError(f"{name} is not safe for a relay path")
    return value


def _sequence(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_SEQUENCE:
        raise RelayPathError("sequence is outside the supported range")
    return value


def inbox_path(device_id: str, sequence: int, journal_id: str) -> str:
    device_id = _path_identifier(device_id, "device_id")
    journal_id = _path_identifier(journal_id, "journal_id")
    sequence = _sequence(sequence)
    return f"{INBOX_FOLDER}/{device_id}/{sequence:0{SEQUENCE_WIDTH}d}-{journal_id}.json"


def acknowledgement_path(device_id: str, journal_id: str) -> str:
    device_id = _path_identifier(device_id, "device_id")
    journal_id = _path_identifier(journal_id, "journal_id")
    return f"{ACK_FOLDER}/{device_id}/{journal_id}.json"


def _revision(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_SEQUENCE:
        raise RelayPathError("revision is outside the supported range")
    return value


def delta_path(device_id: str, from_revision: int, to_revision: int,
               baseline: bool, content_id: str) -> str:
    device_id = _path_identifier(device_id, "device_id")
    from_revision = _revision(from_revision)
    to_revision = _revision(to_revision)
    if not isinstance(content_id, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", content_id):
        raise RelayPathError("delta content ID is invalid")
    if not isinstance(baseline, bool):
        raise RelayPathError("delta baseline marker is invalid")
    kind = "b" if baseline else "d"
    return (f"{DELTA_FOLDER}/{device_id}/{from_revision:0{SEQUENCE_WIDTH}d}-"
            f"{to_revision:0{SEQUENCE_WIDTH}d}-{kind}-{content_id[7:23]}.json")


def parse_delta_path(path: Any) -> tuple[str, int, int, bool, str]:
    if not isinstance(path, str) or "\\" in path or len(path) > 1024:
        raise RelayPathError("delta path is invalid")
    prefix = DELTA_FOLDER + "/"
    if not path.startswith(prefix):
        raise RelayPathError("path is outside the delta folder")
    parts = path[len(prefix):].split("/")
    if len(parts) != 2:
        raise RelayPathError("delta path is invalid")
    device_id = _path_identifier(parts[0], "device_id")
    match = _DELTA_NAME_RE.fullmatch(parts[1])
    if match is None:
        raise RelayPathError("delta filename is invalid")
    from_revision = _revision(int(match.group(1)))
    to_revision = _revision(int(match.group(2)))
    baseline = match.group(3) == "b"
    digest = match.group(4)
    expected = delta_path(device_id, from_revision, to_revision, baseline,
                          "sha256:" + digest + "0" * 48)
    if path != expected:
        raise RelayPathError("delta path is not canonical")
    return device_id, from_revision, to_revision, baseline, digest


def parse_inbox_path(path: Any) -> tuple[str, int, str]:
    if not isinstance(path, str) or "\\" in path or len(path) > 1024:
        raise RelayPathError("inbox path is invalid")
    prefix = INBOX_FOLDER + "/"
    if not path.startswith(prefix):
        raise RelayPathError("path is outside the relay inbox")
    parts = path[len(prefix):].split("/")
    if len(parts) != 2:
        raise RelayPathError("inbox path is invalid")
    device_id = _path_identifier(parts[0], "device_id")
    match = _INBOX_NAME_RE.fullmatch(parts[1])
    if match is None:
        raise RelayPathError("inbox filename is invalid")
    sequence = _sequence(int(match.group(1)))
    journal_id = _path_identifier(match.group(2), "journal_id")
    expected = inbox_path(device_id, sequence, journal_id)
    if path != expected:
        raise RelayPathError("inbox path is not canonical")
    return device_id, sequence, journal_id


def parse_acknowledgement_path(path: Any) -> tuple[str, str]:
    if not isinstance(path, str) or "\\" in path or len(path) > 1024:
        raise RelayPathError("acknowledgement path is invalid")
    prefix = ACK_FOLDER + "/"
    if not path.startswith(prefix):
        raise RelayPathError("path is outside the acknowledgement folder")
    parts = path[len(prefix):].split("/")
    if len(parts) != 2:
        raise RelayPathError("acknowledgement path is invalid")
    device_id = _path_identifier(parts[0], "device_id")
    match = _ACK_NAME_RE.fullmatch(parts[1])
    if match is None:
        raise RelayPathError("acknowledgement filename is invalid")
    journal_id = _path_identifier(match.group(1), "journal_id")
    if path != acknowledgement_path(device_id, journal_id):
        raise RelayPathError("acknowledgement path is not canonical")
    return device_id, journal_id


def validate_file_path(path: Any) -> str:
    try:
        parse_inbox_path(path)
        return path
    except RelayPathError:
        pass
    try:
        parse_acknowledgement_path(path)
        return path
    except RelayPathError:
        pass
    try:
        parse_delta_path(path)
        return path
    except RelayPathError:
        raise RelayPathError("path is not a canonical relay evidence path") from None


def validate_list_path(path: Any) -> str:
    if path in (INBOX_FOLDER, ACK_FOLDER, DELTA_FOLDER):
        return path
    prefix = INBOX_FOLDER + "/"
    if isinstance(path, str) and path.startswith(prefix):
        device_id = _path_identifier(path[len(prefix):], "device_id")
        expected = f"{INBOX_FOLDER}/{device_id}"
        if path == expected:
            return path
    prefix = DELTA_FOLDER + "/"
    if isinstance(path, str) and path.startswith(prefix):
        device_id = _path_identifier(path[len(prefix):], "device_id")
        expected = f"{DELTA_FOLDER}/{device_id}"
        if path == expected:
            return path
    raise RelayPathError("folder is outside the relay listing layout")


def _bounded_bytes(value: Any) -> bytes:
    if not isinstance(value, (bytes, bytearray)):
        raise RelaySizeError("remote content must be bytes")
    value = bytes(value)
    if not value or len(value) > MAX_FILE_BYTES:
        raise RelaySizeError("remote content is empty or exceeds 512 KiB")
    return value


def _same_bytes(left: bytes, right: bytes) -> bool:
    return hmac.compare_digest(hashlib.sha256(left).digest(), hashlib.sha256(right).digest())


class RelayFileTransport(ABC):
    """Small immutable-file transport implemented by Graph and test doubles."""

    @abstractmethod
    def ensure_layout(self) -> None:
        raise NotImplementedError

    @abstractmethod
    def put_once(self, path: str, payload: bytes) -> Optional[RemoteFile]:
        raise NotImplementedError

    @abstractmethod
    def get_bounded(self, path: str, *, max_bytes: int = MAX_FILE_BYTES) -> bytes:
        raise NotImplementedError

    @abstractmethod
    def list_page(self, path: str, cursor: Optional[str] = None, *,
                  page_size: int = DEFAULT_PAGE_SIZE) -> RemotePage:
        raise NotImplementedError


class MemoryRelayTransport(RelayFileTransport):
    """Thread-safe in-memory fake with deterministic bounded pagination."""

    def __init__(self, *, page_size: int = DEFAULT_PAGE_SIZE) -> None:
        if isinstance(page_size, bool) or not isinstance(page_size, int) or not 1 <= page_size <= MAX_LIST_PAGE_SIZE:
            raise ValueError("page_size is outside the supported range")
        self.page_size = page_size
        self._lock = threading.RLock()
        self._files: dict[str, bytes] = {}
        self._folders: set[str] = {RELAY_ROOT, INBOX_FOLDER, ACK_FOLDER, DELTA_FOLDER}
        self._ids: dict[str, str] = {}

    def ensure_layout(self) -> None:
        with self._lock:
            self._folders.update((RELAY_ROOT, INBOX_FOLDER, ACK_FOLDER, DELTA_FOLDER))

    def put_once(self, path: str, payload: bytes) -> Optional[RemoteFile]:
        path = validate_file_path(path)
        payload = _bounded_bytes(payload)
        with self._lock:
            parent = path.rsplit("/", 1)[0]
            self._ensure_parents(parent)
            existing = self._files.get(path)
            if existing is not None:
                if not _same_bytes(existing, payload):
                    raise RelayNameConflict("remote name already contains different content")
                return RemoteFile(self._ids.get(path), path.rsplit("/", 1)[-1], path,
                                  len(existing), is_folder=False, is_file=True)
            self._files[path] = payload
            item_id = "memory-" + hashlib.sha256(path.encode("utf-8")).hexdigest()
            self._ids[path] = item_id
            return RemoteFile(item_id, path.rsplit("/", 1)[-1], path,
                              len(payload), is_folder=False, is_file=True)

    def get_bounded(self, path: str, *, max_bytes: int = MAX_FILE_BYTES) -> bytes:
        path = validate_file_path(path)
        if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or not 1 <= max_bytes <= MAX_FILE_BYTES:
            raise RelaySizeError("max_bytes is outside the supported range")
        with self._lock:
            if path not in self._files:
                raise RelayTransportError("remote file is not present", code="not_found")
            payload = self._files[path]
            if len(payload) > max_bytes:
                raise RelaySizeError("remote content exceeds the requested byte limit")
            return payload

    def list_page(self, path: str, cursor: Optional[str] = None, *,
                  page_size: int = DEFAULT_PAGE_SIZE) -> RemotePage:
        path = validate_list_path(path)
        if isinstance(page_size, bool) or not isinstance(page_size, int) or not 1 <= page_size <= MAX_LIST_PAGE_SIZE:
            raise ValueError("page_size is outside the supported range")
        offset = 0
        if cursor is not None:
            if not isinstance(cursor, str) or len(cursor) > 8192:
                raise ValueError("cursor is invalid")
            try:
                length_text, encoded_path, offset_text = cursor.split(":", 2)
                length = int(length_text)
                offset = int(offset_text)
            except (TypeError, ValueError):
                raise ValueError("cursor is invalid") from None
            if length != len(path) or encoded_path != path or offset < 0:
                raise ValueError("cursor is invalid")
        with self._lock:
            prefix = path + "/"
            children = sorted(
                [child for child in self._folders if child.startswith(prefix)
                 and "/" not in child[len(prefix):]]
                + [child for child in self._files if child.startswith(prefix)
                   and "/" not in child[len(prefix):]],
            )
            if offset > len(children):
                raise ValueError("cursor is outside the listing")
            selected = children[offset:offset + page_size]
            items = []
            for child in selected:
                name = child[len(prefix):]
                is_folder = child in self._folders
                payload = None if is_folder else self._files[child]
                items.append(RemoteFile(
                    None if is_folder else self._ids.get(child), name, child,
                    None if is_folder else len(payload),
                    is_folder=is_folder, is_file=not is_folder,
                ))
            next_offset = offset + len(selected)
            next_cursor = None
            if selected and next_offset < len(children):
                next_cursor = f"{len(path)}:{path}:{next_offset}"
            return RemotePage(tuple(items), next_cursor)

    def stored_bytes(self, path: str) -> bytes:
        path = validate_file_path(path)
        with self._lock:
            return self._files[path]

    def _ensure_parents(self, folder: str) -> None:
        parts = folder.split("/")
        for index in range(1, len(parts) + 1):
            self._folders.add("/".join(parts[:index]))


class GraphRelayTransport(RelayFileTransport):
    """Graph adapter using only the bounded generic ``OneDriveClient`` helpers."""

    def __init__(self, client: OneDriveClient) -> None:
        required = ("upload_bytes", "download_bytes", "list_folder_page")
        if any(not callable(getattr(client, name, None)) for name in required):
            raise ValueError("client does not provide bounded OneDrive helpers")
        self.client = client

    @staticmethod
    def _map_graph_error(exc: GraphRequestError) -> relay.RelayError:
        if exc.code == "conflict":
            return RelayNameConflict("remote name already contains different content")
        if exc.code in ("size_limit", "page_limit"):
            return RelaySizeError("OneDrive response exceeded a relay bound")
        if exc.code in ("not_found", "untrusted_redirect", "invalid_response",
                        "incomplete_upload", "redirect_limit"):
            return RelayTransportError("OneDrive returned an invalid relay response", code=exc.code)
        return RelayTransportError("OneDrive request failed", code="network_error")

    def ensure_layout(self) -> None:
        folders = (ROOT_FOLDER_NAME, f"{ROOT_FOLDER_NAME}/DEVICE_RELAY", RELAY_ROOT,
                   INBOX_FOLDER, ACK_FOLDER, DELTA_FOLDER)
        try:
            for folder in folders:
                if self.client._get_folder_path(folder) is None:
                    parent, _, name = folder.rpartition("/")
                    self.client._create_folder(parent, name)
        except GraphRequestError as exc:
            raise self._map_graph_error(exc) from None
        except Exception:
            raise RelayTransportError("OneDrive folder initialisation failed",
                                      code="network_error") from None

    def put_once(self, path: str, payload: bytes) -> Optional[RemoteFile]:
        path = validate_file_path(path)
        payload = _bounded_bytes(payload)
        try:
            uploaded = self.client.upload_bytes(
                path, payload, max_bytes=MAX_FILE_BYTES, allow_overwrite=False,
            )
        except GraphRequestError as exc:
            raise self._map_graph_error(exc) from None
        except Exception:
            raise RelayTransportError("OneDrive upload failed", code="network_error") from None
        if not isinstance(uploaded, dict):
            raise RelayTransportError("OneDrive returned invalid uploaded-item metadata",
                                      code="invalid_response")
        return RemoteFile(
            uploaded.get("id") if isinstance(uploaded.get("id"), str) else None,
            path.rsplit("/", 1)[-1], path,
            uploaded.get("size") if isinstance(uploaded.get("size"), int) else len(payload),
            is_folder=False, is_file=True,
        )

    def get_bounded(self, path: str, *, max_bytes: int = MAX_FILE_BYTES) -> bytes:
        path = validate_file_path(path)
        if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or not 1 <= max_bytes <= MAX_FILE_BYTES:
            raise RelaySizeError("max_bytes is outside the supported range")
        try:
            return _bounded_bytes(self.client.download_bytes(path, max_bytes=max_bytes))
        except GraphRequestError as exc:
            raise self._map_graph_error(exc) from None
        except relay.RelayError:
            raise
        except Exception:
            raise RelayTransportError("OneDrive download failed", code="network_error") from None

    def list_page(self, path: str, cursor: Optional[str] = None, *,
                  page_size: int = DEFAULT_PAGE_SIZE) -> RemotePage:
        path = validate_list_path(path)
        if isinstance(page_size, bool) or not isinstance(page_size, int) or not 1 <= page_size <= MAX_LIST_PAGE_SIZE:
            raise ValueError("page_size is outside the supported range")
        try:
            values, next_cursor = self.client.list_folder_page(
                path, cursor, page_size=page_size,
            )
        except GraphRequestError as exc:
            raise self._map_graph_error(exc) from None
        except Exception:
            raise RelayTransportError("OneDrive listing failed", code="network_error") from None
        items = []
        for value in values:
            name = value.get("name")
            if not isinstance(name, str) or not name or "/" in name or "\\" in name or name in (".", ".."):
                raise RelayPathError("OneDrive returned an unsafe item name")
            child = f"{path}/{name}"
            is_folder = bool(value.get("is_folder"))
            is_file = bool(value.get("is_file"))
            if is_folder == is_file:
                raise RelayTransportError("OneDrive returned ambiguous item metadata",
                                          code="invalid_response")
            size = value.get("size")
            if size is not None and (isinstance(size, bool) or not isinstance(size, int) or size < 0):
                raise RelayTransportError("OneDrive returned an invalid item size",
                                          code="invalid_response")
            items.append(RemoteFile(
                value.get("id") if isinstance(value.get("id"), str) else None,
                name, child, size, is_folder=is_folder, is_file=is_file,
            ))
        return RemotePage(tuple(items), next_cursor)


def _wire_object(value: Any, model, *, envelope: bool = False):
    if isinstance(value, model):
        return value
    return model.from_mapping(value)


def encode_journal_wrapper(envelope: Any, journal: Any) -> bytes:
    envelope = _wire_object(envelope, relay.DeviceEnvelope, envelope=True)
    journal = _wire_object(journal, relay.Journal)
    if journal.device_id != envelope.device_id or journal.envelope_id != envelope.content_id:
        raise relay.RelayIntegrityError("journal is not bound to its envelope",
                                        code="journal_binding_mismatch")
    _path_identifier(envelope.device_id, "device_id")
    _path_identifier(journal.journal_id, "journal_id")
    _sequence(journal.sequence)
    wrapper = {
        "schema_version": relay.SCHEMA_VERSION,
        "envelope": envelope.to_dict(),
        "journal": journal.to_dict(),
    }
    return relay.canonical_bytes(wrapper, max_bytes=MAX_FILE_BYTES)


def decode_journal_wrapper(payload: Any, *, expected_path: Optional[str] = None
                           ) -> tuple[relay.DeviceEnvelope, relay.Journal]:
    payload = _bounded_bytes(payload)
    value = relay.parse_json(payload, max_bytes=MAX_FILE_BYTES)
    if not isinstance(value, dict) or set(value) != {"schema_version", "envelope", "journal"}:
        raise relay.RelayValidationError("journal wrapper schema is invalid")
    if (isinstance(value["schema_version"], bool)
            or value["schema_version"] != relay.SCHEMA_VERSION):
        raise relay.RelayValidationError("journal wrapper version is unsupported")
    envelope = relay.DeviceEnvelope.from_mapping(value["envelope"])
    journal = relay.Journal.from_mapping(value["journal"])
    if journal.device_id != envelope.device_id or journal.envelope_id != envelope.content_id:
        raise relay.RelayIntegrityError("journal wrapper binding is invalid",
                                        code="journal_binding_mismatch")
    if relay.canonical_bytes(value, max_bytes=MAX_FILE_BYTES) != payload:
        raise relay.RelayValidationError("journal wrapper is not canonical JSON")
    if expected_path is not None:
        device_id, sequence, journal_id = parse_inbox_path(expected_path)
        if (device_id, sequence, journal_id) != (
                envelope.device_id, journal.sequence, journal.journal_id):
            raise relay.RelayIntegrityError("journal wrapper does not match its path",
                                            code="path_content_mismatch")
    return envelope, journal


def encode_delta_batch(batch: relay.DeviceDeltaBatch) -> bytes:
    if not isinstance(batch, relay.DeviceDeltaBatch):
        raise relay.RelayValidationError("delta must be a DeviceDeltaBatch")
    if not batch.signature:
        raise relay.RelayAuthenticationError("delta is unsigned", code="invalid_signature")
    return relay.canonical_bytes(batch.to_dict(), max_bytes=MAX_FILE_BYTES)


def decode_delta_batch(payload: Any, *, expected_path: Optional[str] = None
                       ) -> relay.DeviceDeltaBatch:
    payload = _bounded_bytes(payload)
    value = relay.parse_json(payload, max_bytes=MAX_FILE_BYTES)
    batch = relay.DeviceDeltaBatch.from_mapping(value)
    if relay.canonical_bytes(value, max_bytes=MAX_FILE_BYTES) != payload:
        raise relay.RelayValidationError("delta is not canonical JSON")
    if expected_path is not None:
        device_id, from_revision, to_revision, baseline, digest = parse_delta_path(expected_path)
        if (device_id != batch.device_id or from_revision != batch.from_revision
                or to_revision != batch.to_revision or baseline != batch.baseline
                or not batch.content_id.startswith("sha256:" + digest)):
            raise relay.RelayIntegrityError("delta does not match its immutable path",
                                            code="path_content_mismatch")
    return batch


def encode_receipt(receipt: relay.JournalReceipt) -> bytes:
    if not isinstance(receipt, relay.JournalReceipt):
        raise relay.RelayValidationError("receipt must be a JournalReceipt")
    return relay.canonical_bytes(receipt.to_dict(), max_bytes=MAX_FILE_BYTES)


def decode_receipt(payload: Any, envelope: relay.DeviceEnvelope,
                   journal: relay.Journal) -> relay.JournalReceipt:
    payload = _bounded_bytes(payload)
    value = relay.parse_json(payload, max_bytes=MAX_FILE_BYTES)
    required = {"schema_version", "device_id", "journal_id", "sequence", "acknowledgements"}
    if not isinstance(value, dict) or set(value) != required:
        raise relay.RelayValidationError("receipt schema is invalid")
    if (isinstance(value["schema_version"], bool)
            or value["schema_version"] != relay.SCHEMA_VERSION
            or not isinstance(value["acknowledgements"], list)):
        raise relay.RelayValidationError("receipt schema is invalid")
    if relay.canonical_bytes(value, max_bytes=MAX_FILE_BYTES) != payload:
        raise relay.RelayValidationError("receipt is not canonical JSON")
    acknowledgements = tuple(relay.Acknowledgement.from_mapping(item)
                             for item in value["acknowledgements"])
    receipt = relay.JournalReceipt(
        device_id=value["device_id"], journal_id=value["journal_id"],
        sequence=value["sequence"], acknowledgements=acknowledgements,
        schema_version=value["schema_version"],
    )
    expected = (envelope.device_id, journal.journal_id, journal.sequence)
    if (receipt.device_id, receipt.journal_id, receipt.sequence) != expected:
        raise relay.RelayIntegrityError("receipt is not bound to this journal",
                                        code="receipt_binding_mismatch")
    if len(receipt.acknowledgements) != len(journal.entries):
        raise relay.RelayIntegrityError("receipt acknowledgement count is invalid",
                                        code="receipt_binding_mismatch")
    for acknowledgement, entry in zip(receipt.acknowledgements, journal.entries):
        if ((acknowledgement.device_id, acknowledgement.journal_id,
             acknowledgement.sequence) != expected
                or acknowledgement.entry_id != entry.entry_id
                or acknowledgement.request_id != entry.request_id):
            raise relay.RelayIntegrityError("receipt entry binding is invalid",
                                            code="receipt_binding_mismatch")
    return receipt


class MobileRelayClient:
    """Enqueue signed wrappers and fetch receipts without storing server secrets."""

    def __init__(self, transport: RelayFileTransport) -> None:
        if not isinstance(transport, RelayFileTransport):
            raise ValueError("transport must implement RelayFileTransport")
        self.transport = transport

    def enqueue(self, envelope: Any, journal: Any) -> str:
        payload = encode_journal_wrapper(envelope, journal)
        envelope = relay.DeviceEnvelope.from_mapping(
            envelope.to_dict() if isinstance(envelope, relay.DeviceEnvelope) else envelope
        )
        journal = relay.Journal.from_mapping(
            journal.to_dict() if isinstance(journal, relay.Journal) else journal
        )
        path = inbox_path(envelope.device_id, journal.sequence, journal.journal_id)
        self.transport.ensure_layout()
        self.transport.put_once(path, payload)
        return path

    def fetch_receipt(self, envelope: Any, journal: Any, *,
                      server_secret: bytes, ack_key_id: Optional[str] = None,
                      ack_key_expires_at: Optional[int] = None) -> relay.JournalReceipt:
        envelope = _wire_object(envelope, relay.DeviceEnvelope, envelope=True)
        journal = _wire_object(journal, relay.Journal)
        path = acknowledgement_path(envelope.device_id, journal.journal_id)
        payload = self.transport.get_bounded(path, max_bytes=MAX_FILE_BYTES)
        receipt = decode_receipt(payload, envelope, journal)
        for acknowledgement in receipt.acknowledgements:
            if acknowledgement.ack_key_id is None:
                relay.verify_acknowledgement(acknowledgement, server_secret)
            else:
                relay.verify_device_acknowledgement(
                    acknowledgement, server_secret, device_id=envelope.device_id,
                    ack_key_id=ack_key_id, expires_at=ack_key_expires_at,
                )
        return receipt

    def fetch_acknowledgement(self, envelope: Any, journal: Any, entry_id: str, *,
                              server_secret: bytes, ack_key_id: Optional[str] = None,
                              ack_key_expires_at: Optional[int] = None) -> relay.Acknowledgement:
        entry_id = relay._identifier(entry_id, "entry_id")
        receipt = self.fetch_receipt(
            envelope, journal, server_secret=server_secret, ack_key_id=ack_key_id,
            ack_key_expires_at=ack_key_expires_at,
        )
        matches = [item for item in receipt.acknowledgements if item.entry_id == entry_id]
        if len(matches) != 1:
            raise relay.RelayIntegrityError("entry acknowledgement is missing or ambiguous",
                                            code="ack_not_found")
        return matches[0]

    def fetch_delta(self, path: str, *, server_secret: bytes, device_id: str,
                    user_id: str, ack_key_id: str,
                    ack_key_expires_at: Optional[int] = None) -> relay.DeviceDeltaBatch:
        payload = self.transport.get_bounded(path, max_bytes=MAX_FILE_BYTES)
        batch = decode_delta_batch(payload, expected_path=path)
        return relay.verify_delta_batch(
            batch, server_secret, device_id=device_id, user_id=user_id,
            ack_key_id=ack_key_id, expires_at=ack_key_expires_at,
        )


_WORK_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS relay_transport_meta (
           key TEXT PRIMARY KEY, value TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS relay_transport_work (
           remote_path TEXT PRIMARY KEY,
           device_id TEXT,
           journal_id TEXT,
           sequence INTEGER,
           remote_item_id TEXT,
           remote_size INTEGER,
           raw BLOB,
           state TEXT NOT NULL CHECK (state IN
               ('pending','downloaded','applied','acked','quarantined','blocked')),
           receipt BLOB,
           ack_sha256 TEXT,
           ack_uploaded INTEGER NOT NULL DEFAULT 0 CHECK (ack_uploaded IN (0,1)),
           attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
           next_attempt INTEGER NOT NULL DEFAULT 0,
           last_error_code TEXT,
           created_at INTEGER NOT NULL,
           updated_at INTEGER NOT NULL)""",
    """CREATE INDEX IF NOT EXISTS relay_transport_identity_idx
           ON relay_transport_work(device_id, journal_id)""",
    """CREATE INDEX IF NOT EXISTS relay_transport_due_idx
           ON relay_transport_work(state, next_attempt, created_at, remote_path)""",
    """CREATE TABLE IF NOT EXISTS relay_transport_cursors (
           folder_path TEXT PRIMARY KEY,
           cursor TEXT,
           complete INTEGER NOT NULL DEFAULT 0 CHECK (complete IN (0,1)))""",
    """CREATE TABLE IF NOT EXISTS relay_delta_cursors (
           device_id TEXT PRIMARY KEY,
           revision INTEGER NOT NULL DEFAULT 0 CHECK (revision >= 0),
           baseline_started INTEGER NOT NULL DEFAULT 0 CHECK (baseline_started IN (0,1)),
           baseline_complete INTEGER NOT NULL DEFAULT 0 CHECK (baseline_complete IN (0,1)),
           baseline_target INTEGER NOT NULL DEFAULT 0 CHECK (baseline_target >= 0),
           baseline_offset INTEGER NOT NULL DEFAULT 0 CHECK (baseline_offset >= 0),
           generation_id TEXT,
           authorizations TEXT NOT NULL DEFAULT '[]',
           updated_at INTEGER NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS relay_delta_publications (
           remote_path TEXT PRIMARY KEY,
           device_id TEXT NOT NULL,
           from_revision INTEGER NOT NULL,
           to_revision INTEGER NOT NULL,
           baseline INTEGER NOT NULL CHECK (baseline IN (0,1)),
           baseline_complete INTEGER NOT NULL CHECK (baseline_complete IN (0,1)),
           generation_id TEXT,
           authorizations TEXT NOT NULL,
           payload BLOB NOT NULL,
           state TEXT NOT NULL CHECK (state IN ('staged','published')),
           created_at INTEGER NOT NULL,
           updated_at INTEGER NOT NULL)""",
    """CREATE INDEX IF NOT EXISTS relay_delta_publications_device_idx
           ON relay_delta_publications(device_id, state, created_at)""",
    """CREATE TABLE IF NOT EXISTS relay_delta_baseline_snapshots (
           device_id TEXT NOT NULL,
           authorizations TEXT NOT NULL,
           baseline_target INTEGER NOT NULL CHECK (baseline_target >= 0),
           row_count INTEGER NOT NULL CHECK (row_count >= 0),
           page_size INTEGER NOT NULL CHECK (page_size > 0),
           created_at INTEGER NOT NULL,
           PRIMARY KEY (device_id, authorizations, baseline_target))""",
    """CREATE TABLE IF NOT EXISTS relay_delta_baseline_snapshot_rows (
           device_id TEXT NOT NULL,
           authorizations TEXT NOT NULL,
           baseline_target INTEGER NOT NULL CHECK (baseline_target >= 0),
           position INTEGER NOT NULL CHECK (position >= 0),
           entity TEXT NOT NULL CHECK (entity IN ('student','enrollment','payment','billing')),
           entity_id INTEGER NOT NULL,
           row_json TEXT NOT NULL,
           PRIMARY KEY (device_id, authorizations, baseline_target, position),
           FOREIGN KEY (device_id, authorizations, baseline_target)
               REFERENCES relay_delta_baseline_snapshots
               (device_id, authorizations, baseline_target) ON DELETE CASCADE)""",
)


_DELTA_SNAPSHOT_COLUMNS = {
    "student": (
        "students",
        ("id", "admission_no", "name", "father_name", "phone", "email",
         "address", "license_category", "package_name", "admission_date",
         "status", "admission_amount", "discount_amount", "final_amount",
         "advance_amount", "version", "custom_bill_no"),
    ),
    "enrollment": (
        "student_courses",
        ("id", "student_id", "course_id", "start_date", "end_date",
         "status", "fee", "discount", "total_fee", "deposit", "balance"),
    ),
    "payment": (
        "payments",
        ("id", "student_id", "course_id", "amount", "date", "method",
         "balance_before", "balance_after", "invoice_no", "receipt_no",
         "credit_after", "status", "custom_bill_no"),
    ),
    "billing": (
        "billing",
        ("id", "invoice_no", "student_id", "amount", "discount", "tax",
         "total", "paid", "due", "method", "date", "status",
         "custom_bill_no", "advance_amount", "package_name"),
    ),
}


def _error_code(exc: BaseException) -> str:
    if isinstance(exc, relay.RelayError) and exc.code in _SAFE_ERROR_CODES:
        return exc.code
    if isinstance(exc, sqlite3.OperationalError):
        return "local_store_busy"
    if isinstance(exc, (OSError, TimeoutError)):
        return "network_error"
    return "transport_error"


@contextmanager
def _worker_lock(path: Path) -> Iterator[None]:
    descriptor = os.open(str(path), os.O_RDWR | os.O_CREAT, 0o600)
    locked = False
    try:
        if os.fstat(descriptor).st_size == 0:
            os.write(descriptor, b"\0")
        os.lseek(descriptor, 0, os.SEEK_SET)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            locked = True
        except OSError:
            raise WorkerBusy("another relay worker holds the lock") from None
        yield
    finally:
        if locked:
            try:
                os.lseek(descriptor, 0, os.SEEK_SET)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(descriptor, fcntl.LOCK_UN)
            except OSError:
                pass
        os.close(descriptor)


class LaptopRelayTransport:
    """Crash-safe, single-worker bridge from OneDrive inbox to SQLite relay.

    Local rows retain bounded downloaded evidence and canonical receipts.
    Remote ACK upload happens before ``ack_uploaded`` is committed; a restart
    therefore replays the same immutable ACK name and ``store.receive`` remains
    idempotent.  Remote files are never deleted.
    """

    def __init__(self, transport: RelayFileTransport, server: SQLiteRelayServer,
                 data_dir: str | os.PathLike[str], *,
                 clock: Optional[Callable[[], int]] = None,
                 max_attempts: int = DEFAULT_MAX_ATTEMPTS,
                 backoff_seconds: int = DEFAULT_BACKOFF_SECONDS,
                 page_size: int = DEFAULT_PAGE_SIZE,
                 max_list_pages: int = MAX_LIST_PAGES,
                 pages_per_device: int = 2,
                 delta_authorizer: Optional[Callable[[str, str], bool]] = None,
                 max_delta_devices: int = 500,
                 max_delta_changes: int = MAX_DELTA_CHANGES) -> None:
        if not isinstance(transport, RelayFileTransport):
            raise ValueError("transport must implement RelayFileTransport")
        if not callable(getattr(server, "receive", None)) or not callable(getattr(server, "receipt", None)):
            raise ValueError("server must provide receive and receipt")
        if isinstance(max_attempts, bool) or not isinstance(max_attempts, int) or not 1 <= max_attempts <= 20:
            raise ValueError("max_attempts is outside the supported range")
        if isinstance(backoff_seconds, bool) or not isinstance(backoff_seconds, int) or not 0 <= backoff_seconds <= MAX_BACKOFF_SECONDS:
            raise ValueError("backoff_seconds is outside the supported range")
        if isinstance(page_size, bool) or not isinstance(page_size, int) or not 1 <= page_size <= MAX_LIST_PAGE_SIZE:
            raise ValueError("page_size is outside the supported range")
        if isinstance(max_list_pages, bool) or not isinstance(max_list_pages, int) or not page_size + 1 <= max_list_pages <= MAX_LIST_PAGES:
            raise ValueError("max_list_pages is outside the supported range")
        if isinstance(pages_per_device, bool) or not isinstance(pages_per_device, int) or not 1 <= pages_per_device <= 10:
            raise ValueError("pages_per_device is outside the supported range")
        if delta_authorizer is not None and not callable(delta_authorizer):
            raise ValueError("delta_authorizer must be callable")
        if isinstance(max_delta_devices, bool) or not isinstance(max_delta_devices, int) or not 1 <= max_delta_devices <= 1_000:
            raise ValueError("max_delta_devices is outside the supported range")
        if isinstance(max_delta_changes, bool) or not isinstance(max_delta_changes, int) or not 1 <= max_delta_changes <= MAX_DELTA_CHANGES:
            raise ValueError("max_delta_changes is outside the supported range")
        if clock is not None and not callable(clock):
            raise ValueError("clock must be callable")
        self.transport = transport
        self.server = server
        self.clock = clock or (lambda: int(time.time()))
        self.max_attempts = max_attempts
        self.backoff_seconds = backoff_seconds
        self.page_size = page_size
        self.max_list_pages = max_list_pages
        self.pages_per_device = pages_per_device
        self.delta_authorizer = delta_authorizer
        self.max_delta_devices = max_delta_devices
        self.max_delta_changes = max_delta_changes
        self.data_dir = Path(data_dir).expanduser().absolute()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        if os.name == "posix":
            try:
                os.chmod(self.data_dir, 0o700)
            except OSError:
                pass
        self.database_path = self.data_dir / "relay_transport.sqlite3"
        self.lock_path = self.data_dir / "relay_transport.lock"
        self._initialise()

    def _now(self) -> int:
        value = self.clock()
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError("clock must return non-negative integer seconds")
        return value

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(str(self.database_path), isolation_level=None)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA busy_timeout = 5000")
            connection.execute("PRAGMA synchronous = FULL")
            yield connection
        finally:
            connection.close()

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                yield connection
                connection.commit()
            except BaseException:
                if connection.in_transaction:
                    connection.rollback()
                raise

    def _initialise(self) -> None:
        with self._connection() as connection:
            mode = connection.execute("PRAGMA journal_mode = WAL").fetchone()[0]
            if str(mode).lower() != "wal":
                raise relay.RelayIntegrityError("relay transport WAL mode is unavailable",
                                                code="wal_unavailable")
        with self._transaction() as connection:
            for statement in _WORK_SCHEMA:
                connection.execute(statement)
            # Additive v4 columns. Existing complete v1 cursors remain valid;
            # incomplete generations and unpublished work are rebuilt so page
            # identity can never change underneath an already-published page.
            for table, column, declaration in (
                ("relay_delta_cursors", "generation_id", "TEXT"),
                ("relay_delta_publications", "generation_id", "TEXT"),
                ("relay_delta_baseline_snapshots", "page_size",
                 "INTEGER NOT NULL DEFAULT 100 CHECK (page_size > 0)"),
            ):
                columns = {item["name"] for item in connection.execute(
                    f"PRAGMA table_info({table})"
                ).fetchall()}
                if column not in columns:
                    connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {declaration}")
            connection.execute(
                "INSERT OR IGNORE INTO relay_transport_meta(key,value) VALUES ('schema_version',?)",
                (str(TRANSPORT_SCHEMA_VERSION),),
            )
            row = connection.execute(
                "SELECT value FROM relay_transport_meta WHERE key='schema_version'"
            ).fetchone()
            if row[0] in ("1", "2", "3"):
                connection.execute("DELETE FROM relay_delta_publications WHERE state='staged'")
                connection.execute(
                    "DELETE FROM relay_delta_cursors WHERE baseline_started=1 AND baseline_complete=0"
                )
                connection.execute("DELETE FROM relay_delta_baseline_snapshots")
                connection.execute(
                    "UPDATE relay_transport_meta SET value=? WHERE key='schema_version'",
                    (str(TRANSPORT_SCHEMA_VERSION),),
                )
            elif row[0] != str(TRANSPORT_SCHEMA_VERSION):
                raise relay.RelayIntegrityError("unsupported relay transport schema",
                                                code="schema_version_mismatch")
        if os.name == "posix":
            for suffix in ("", "-wal", "-shm"):
                try:
                    os.chmod(str(self.database_path) + suffix, 0o600)
                except OSError:
                    pass

    def worker_lock(self):
        return _worker_lock(self.lock_path)

    def _cursor(self, connection: sqlite3.Connection, folder: str) -> Optional[str]:
        row = connection.execute(
            "SELECT cursor,complete FROM relay_transport_cursors WHERE folder_path=?",
            (folder,),
        ).fetchone()
        if row is None:
            return None
        if row["complete"]:
            connection.execute(
                "UPDATE relay_transport_cursors SET cursor=NULL,complete=0 WHERE folder_path=?",
                (folder,),
            )
            return None
        return row["cursor"]

    def _save_cursor(self, connection: sqlite3.Connection, folder: str,
                     cursor: Optional[str]) -> None:
        connection.execute(
            """INSERT INTO relay_transport_cursors(folder_path,cursor,complete)
               VALUES (?,?,?) ON CONFLICT(folder_path) DO UPDATE SET
               cursor=excluded.cursor,complete=excluded.complete""",
            (folder, cursor, int(cursor is None)),
        )

    def _quarantine_listing(self, connection: sqlite3.Connection, remote_path: str,
                            item_id: Optional[str], size: Optional[int], code: str,
                            now: int) -> None:
        connection.execute(
            """INSERT INTO relay_transport_work(
                   remote_path,remote_item_id,remote_size,state,last_error_code,
                   created_at,updated_at) VALUES (?,?,?,'quarantined',?,?,?)
               ON CONFLICT(remote_path) DO UPDATE SET
                   remote_item_id=excluded.remote_item_id,
                   remote_size=excluded.remote_size,
                   last_error_code=excluded.last_error_code,
                   updated_at=excluded.updated_at""",
            (remote_path, item_id, size, code, now, now),
        )

    def _upsert_listing(self, connection: sqlite3.Connection, remote: RemoteFile,
                        now: int) -> None:
        if not remote.is_file or remote.is_folder:
            self._quarantine_listing(connection, remote.path, remote.item_id,
                                     remote.size, "unknown_folder", now)
            return
        try:
            device_id, sequence, journal_id = parse_inbox_path(remote.path)
        except RelayPathError:
            self._quarantine_listing(connection, remote.path, remote.item_id,
                                     remote.size, "unknown_file", now)
            return
        if remote.size is not None and remote.size > MAX_FILE_BYTES:
            self._quarantine_listing(connection, remote.path, remote.item_id,
                                     remote.size, "size_limit", now)
            return
        connection.execute(
            """INSERT INTO relay_transport_work(
                   remote_path,device_id,journal_id,sequence,remote_item_id,
                   remote_size,state,created_at,updated_at)
               VALUES (?,?,?,?,?,?,'pending',?,?)
               ON CONFLICT(remote_path) DO UPDATE SET
                   remote_item_id=excluded.remote_item_id,
                   remote_size=excluded.remote_size,
                   updated_at=excluded.updated_at""",
            (remote.path, device_id, journal_id, sequence, remote.item_id,
             remote.size, now, now),
        )

    def _scan_device(self, folder: str, budget: list[int], errors: list[str],
                     now: int) -> None:
        with self._transaction() as connection:
            cursor = self._cursor(connection, folder)
        pages = 0
        while budget[0] > 0 and pages < self.pages_per_device:
            try:
                page = self.transport.list_page(
                    folder, cursor, page_size=self.page_size,
                )
            except Exception as exc:
                errors.append(_error_code(exc))
                # Expired or rejected continuation cursors must not poison the
                # durable scan. Replaying pages is safe because upserts retain
                # the existing work identity and state.
                with self._transaction() as connection:
                    self._save_cursor(connection, folder, None)
                return
            budget[0] -= 1
            pages += 1
            with self._transaction() as connection:
                for remote in page.items:
                    self._upsert_listing(connection, remote, now)
                self._save_cursor(connection, folder, page.next_cursor)
            cursor = page.next_cursor
            if cursor is None:
                return

    def _scan_inbox(self, budget: list[int], errors: list[str], now: int
                    ) -> tuple[bool, int]:
        truncated = False
        quarantined = 0
        with self._transaction() as connection:
            cursor = self._cursor(connection, INBOX_FOLDER)
        while budget[0] > 0:
            try:
                page = self.transport.list_page(
                    INBOX_FOLDER, cursor, page_size=self.page_size,
                )
            except Exception as exc:
                errors.append(_error_code(exc))
                with self._transaction() as connection:
                    self._save_cursor(connection, INBOX_FOLDER, None)
                break
            budget[0] -= 1
            folders = []
            with self._transaction() as connection:
                for remote in page.items:
                    if remote.is_folder and not remote.is_file:
                        try:
                            device_id = _path_identifier(remote.name, "device_id")
                            expected = f"{INBOX_FOLDER}/{device_id}"
                            if remote.path != expected:
                                raise RelayPathError("device folder path is invalid")
                        except RelayPathError:
                            self._quarantine_listing(
                                connection, remote.path, remote.item_id,
                                remote.size, "invalid_device_folder", now,
                            )
                            quarantined += 1
                            continue
                        folders.append(expected)
                    else:
                        self._upsert_listing(connection, remote, now)
                        if not remote.is_file:
                            quarantined += 1
            remaining = len(folders)
            for folder in folders:
                if budget[0] <= 0:
                    truncated = True
                    break
                allocation = min(self.pages_per_device,
                                 max(1, budget[0] // max(1, remaining)))
                self._scan_device(folder, budget, errors, now)
                remaining -= 1
            with self._transaction() as connection:
                self._save_cursor(connection, INBOX_FOLDER, page.next_cursor)
            cursor = page.next_cursor
            if cursor is None:
                break
            if budget[0] <= 0:
                truncated = True
                break
        return truncated, quarantined

    def _set_state(self, remote_path: str, state: str, *, raw: Any = _UNSET,
                   receipt: Any = _UNSET, acknowledgement_uploaded: Any = _UNSET,
                   attempts: int = 0, next_attempt: int = 0,
                   last_error_code: Optional[str] = None, now: int = 0) -> None:
        assignments = ["state=?", "attempts=?", "next_attempt=?",
                       "last_error_code=?", "updated_at=?"]
        values: list[Any] = [state, attempts, next_attempt, last_error_code, now]
        if raw is not _UNSET:
            assignments.append("raw=?")
            values.append(raw)
        if receipt is not _UNSET:
            assignments.append("receipt=?")
            values.append(receipt)
        if acknowledgement_uploaded is not _UNSET:
            assignments.append("ack_uploaded=?")
            values.append(int(acknowledgement_uploaded))
        values.append(remote_path)
        with self._transaction() as connection:
            connection.execute(
                f"UPDATE relay_transport_work SET {','.join(assignments)} WHERE remote_path=?",
                values,
            )

    def _quarantine(self, row: sqlite3.Row, code: str, now: int) -> None:
        current = self._work_row(row["remote_path"])
        self._set_state(row["remote_path"], "quarantined",
                        raw=current["raw"], last_error_code=code, now=now)

    def _blocked(self, row: sqlite3.Row, code: str, now: int) -> None:
        self._set_state(row["remote_path"], "blocked",
                        last_error_code=code, now=now)

    def _retry(self, row: sqlite3.Row, exc: BaseException, now: int) -> bool:
        current = self._work_row(row["remote_path"])
        attempts = int(current["attempts"]) + 1
        if attempts >= self.max_attempts:
            self._set_state(row["remote_path"], "blocked", attempts=attempts,
                            last_error_code=_error_code(exc), now=now)
            return True
        delay = min(MAX_BACKOFF_SECONDS, self.backoff_seconds * (2 ** (attempts - 1)))
        self._set_state(row["remote_path"], current["state"], attempts=attempts,
                        next_attempt=now + delay,
                        last_error_code=_error_code(exc), now=now)
        return False

    def _process_work(self, row: sqlite3.Row, now: int) -> str:
        state = row["state"]
        applied_now = False
        if state == "pending":
            raw = self.transport.get_bounded(row["remote_path"], max_bytes=MAX_FILE_BYTES)
            self._set_state(row["remote_path"], "downloaded", raw=raw, now=now)
            row = self._work_row(row["remote_path"])
            state = "downloaded"
        if state == "downloaded":
            envelope, journal = decode_journal_wrapper(
                row["raw"], expected_path=row["remote_path"],
            )
            receipt = self.server.receive(envelope, journal)
            applied_now = True
            receipt_bytes = encode_receipt(receipt)
            decode_receipt(receipt_bytes, envelope, journal)
            self._set_state(row["remote_path"], "applied", receipt=receipt_bytes,
                            acknowledgement_uploaded=False, now=now)
            row = self._work_row(row["remote_path"])
            state = "applied"
        if state == "applied":
            if row["receipt"] is None:
                envelope, journal = decode_journal_wrapper(
                    row["raw"], expected_path=row["remote_path"],
                )
                receipt_bytes = encode_receipt(self.server.receipt(
                    envelope.device_id, journal.journal_id,
                ))
                decode_receipt(receipt_bytes, envelope, journal)
                self._set_state(row["remote_path"], "applied",
                                receipt=receipt_bytes, now=now)
                row = self._work_row(row["remote_path"])
            try:
                self.transport.put_once(
                    acknowledgement_path(row["device_id"], row["journal_id"]),
                    bytes(row["receipt"]),
                )
            except RelayNameConflict as exc:
                self._blocked(row, exc.code, now)
                return "blocked"
            except RelaySizeError as exc:
                self._blocked(row, exc.code, now)
                return "blocked"
            self._set_state(row["remote_path"], "acked",
                            acknowledgement_uploaded=True, now=now)
            return "applied_acknowledged" if applied_now else "acknowledged"
        raise relay.RelayIntegrityError("unexpected relay work state", code="invalid_state")

    def _work_row(self, remote_path: str) -> sqlite3.Row:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM relay_transport_work WHERE remote_path=?", (remote_path,),
            ).fetchone()
        if row is None:
            raise relay.RelayIntegrityError("relay work row disappeared", code="work_missing")
        return row

    def _process_due(self, limit: int, now: int) -> tuple[int, int, int, int, int, list[str]]:
        examined = applied = acknowledged = quarantined = blocked = 0
        errors: list[str] = []
        with self._connection() as connection:
            rows = connection.execute(
                """SELECT * FROM relay_transport_work
                   WHERE state IN ('pending','downloaded','applied') AND next_attempt<=?
                   ORDER BY created_at,remote_path LIMIT ?""",
                (now, limit),
            ).fetchall()
        for row in rows:
            examined += 1
            try:
                outcome = self._process_work(row, now)
                if outcome == "applied_acknowledged":
                    applied += 1
                    acknowledged += 1
                elif outcome == "acknowledged":
                    acknowledged += 1
            except (relay.RelayValidationError, relay.RelayIntegrityError,
                    relay.RelayAuthenticationError, relay.RelayAuthorizationError,
                    relay.RelayConflictError) as exc:
                self._quarantine(row, _error_code(exc), now)
                quarantined += 1
                errors.append(_error_code(exc))
            except Exception as exc:
                if self._retry(row, exc, now):
                    blocked += 1
                errors.append(_error_code(exc))
        return examined, applied, acknowledged, quarantined, blocked, errors

    @contextmanager
    def _erp_snapshot(self) -> Iterator[sqlite3.Connection]:
        """Open the authoritative ERP database read-only for one consistent view."""
        raw_path = getattr(self.server, "database_path", None)
        if raw_path is None:
            raise relay.RelayIntegrityError("ERP database path is unavailable",
                                            code="change_log_unavailable")
        path = Path(raw_path).expanduser().resolve()
        if not path.is_file():
            raise relay.RelayIntegrityError("ERP database is unavailable",
                                            code="change_log_unavailable")
        connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True,
                                     isolation_level=None)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA query_only = ON")
            connection.execute("BEGIN")
            exists = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='relay_change_log'"
            ).fetchone()
            if exists is None:
                raise relay.RelayIntegrityError("relay change log is unavailable",
                                                code="change_log_unavailable")
            yield connection
        finally:
            if connection.in_transaction:
                connection.rollback()
            connection.close()

    def _delta_cursor(self, device_id: str) -> Optional[sqlite3.Row]:
        with self._connection() as connection:
            return connection.execute(
                "SELECT * FROM relay_delta_cursors WHERE device_id=?", (device_id,),
            ).fetchone()

    def _reset_delta_cursor(self, device_id: str) -> None:
        with self._transaction() as connection:
            connection.execute("DELETE FROM relay_delta_cursors WHERE device_id=?", (device_id,))
            connection.execute(
                "DELETE FROM relay_delta_baseline_snapshots WHERE device_id=?", (device_id,),
            )

    def _baseline_snapshot_page(self, device_id: str, authorizations: str,
                                target: int, offset: int):
        with self._connection() as connection:
            snapshot = connection.execute(
                """SELECT * FROM relay_delta_baseline_snapshots
                   WHERE device_id=? AND authorizations=? AND baseline_target=?""",
                (device_id, authorizations, target),
            ).fetchone()
            if snapshot is None:
                return None
            rows = connection.execute(
                """SELECT entity,entity_id,row_json
                   FROM relay_delta_baseline_snapshot_rows
                   WHERE device_id=? AND authorizations=? AND baseline_target=?
                     AND position>=?
                   ORDER BY position LIMIT ?""",
                (device_id, authorizations, target, offset,
                 int(snapshot["page_size"]) + 1),
            ).fetchall()
        return snapshot, rows

    def _start_baseline_snapshot(self, connection: sqlite3.Connection, device_id: str,
                                 authorizations: str, allowed: tuple[str, ...],
                                 now: int) -> tuple[int, str]:
        """Materialize one authorized baseline and its target from one ERP view."""
        generation_id = uuid.uuid4().hex
        target = int(connection.execute(
            "SELECT COALESCE(MAX(revision),0) FROM relay_change_log"
        ).fetchone()[0])
        queries = []
        for entity in allowed:
            table, columns = _DELTA_SNAPSHOT_COLUMNS[entity]
            fields = ", ".join("'%s', %s" % (column, column) for column in columns)
            queries.append(
                f"SELECT '{entity}' AS entity, id AS entity_id, "
                f"json_object({fields}) AS row_json FROM {table}"
            )
        rows = connection.execute(
            " UNION ALL ".join(queries) + " ORDER BY entity,entity_id"
        ).fetchall() if queries else []
        with self._transaction() as work:
            # A new target supersedes any older unpublished generation for this
            # device. Snapshot rows are insert-only and removed only by cleanup.
            work.execute(
                "DELETE FROM relay_delta_baseline_snapshots WHERE device_id=?", (device_id,),
            )
            work.execute(
                """INSERT INTO relay_delta_baseline_snapshots(
                       device_id,authorizations,baseline_target,row_count,page_size,created_at
                   ) VALUES (?,?,?,?,?,?)""",
                (device_id, authorizations, target, len(rows), self.max_delta_changes, now),
            )
            work.executemany(
                """INSERT INTO relay_delta_baseline_snapshot_rows(
                       device_id,authorizations,baseline_target,position,
                       entity,entity_id,row_json
                   ) VALUES (?,?,?,?,?,?,?)""",
                [
                    (device_id, authorizations, target, position,
                     row["entity"], int(row["entity_id"]), row["row_json"])
                    for position, row in enumerate(rows)
                ],
            )
            work.execute(
                """INSERT INTO relay_delta_cursors(
                       device_id,revision,baseline_started,baseline_complete,
                       baseline_target,baseline_offset,generation_id,authorizations,updated_at
                   ) VALUES (?,0,1,0,?,0,?,?,?)
                   ON CONFLICT(device_id) DO UPDATE SET
                       revision=0,baseline_started=1,baseline_complete=0,
                       baseline_target=excluded.baseline_target,
                       baseline_offset=0,generation_id=excluded.generation_id,
                       authorizations=excluded.authorizations,
                       updated_at=excluded.updated_at""",
                (device_id, target, generation_id, authorizations, now),
            )
        return target, generation_id

    def _pending_delta_publication(self, device_id: str) -> Optional[sqlite3.Row]:
        with self._connection() as connection:
            return connection.execute(
                """SELECT * FROM relay_delta_publications
                   WHERE device_id=? AND state='staged'
                   ORDER BY created_at,remote_path LIMIT 1""",
                (device_id,),
            ).fetchone()

    def _stage_delta_publication(self, batch: relay.DeviceDeltaBatch,
                                 authorizations: str, now: int) -> sqlite3.Row:
        try:
            payload = encode_delta_batch(batch)
        except relay.RelayValidationError as exc:
            raise RelaySizeError("delta exceeds the bounded file size") from exc
        if len(payload) > MAX_FILE_BYTES:
            raise RelaySizeError("delta exceeds the bounded file size")
        path = delta_path(batch.device_id, batch.from_revision, batch.to_revision,
                          batch.baseline, batch.content_id)
        with self._transaction() as connection:
            connection.execute(
                """INSERT OR IGNORE INTO relay_delta_publications(
                       remote_path,device_id,from_revision,to_revision,baseline,
                       baseline_complete,generation_id,authorizations,payload,state,created_at,updated_at
                   ) VALUES (?,?,?,?,?,?,?,?,?,'staged',?,?)""",
                (path, batch.device_id, batch.from_revision, batch.to_revision,
                 int(batch.baseline), int(batch.baseline_complete), batch.generation_id,
                 authorizations, payload, now, now),
            )
            row = connection.execute(
                "SELECT * FROM relay_delta_publications WHERE remote_path=?", (path,),
            ).fetchone()
            if row is None or bytes(row["payload"]) != payload:
                raise relay.RelayIntegrityError("staged delta payload changed",
                                                code="path_content_mismatch")
            return row

    def _commit_delta_publication(self, publication: sqlite3.Row,
                                  batch: relay.DeviceDeltaBatch, now: int) -> None:
        with self._transaction() as connection:
            current = connection.execute(
                "SELECT * FROM relay_delta_cursors WHERE device_id=?",
                (batch.device_id,),
            ).fetchone()
            if batch.baseline:
                snapshot = connection.execute(
                    """SELECT row_count,page_size FROM relay_delta_baseline_snapshots
                       WHERE device_id=? AND authorizations=? AND baseline_target=?""",
                    (batch.device_id, publication["authorizations"], batch.to_revision),
                ).fetchone()
                if snapshot is None:
                    raise relay.RelayIntegrityError("baseline snapshot is missing",
                                                    code="work_missing")
                same_target = (current is not None and current["baseline_started"]
                               and current["baseline_target"] == batch.to_revision
                               and current["generation_id"] == batch.generation_id
                               and current["authorizations"] == publication["authorizations"])
                previous_offset = int(current["baseline_offset"]) if same_target else 0
                page_size = int(snapshot["page_size"])
                page_count = max(1, (int(snapshot["row_count"]) + page_size - 1) // page_size)
                if (batch.schema_version != relay.DELTA_SCHEMA_VERSION
                        or batch.page_index != previous_offset // page_size
                        or batch.page_count != page_count):
                    raise relay.RelayIntegrityError("baseline page identity changed",
                                                    code="path_content_mismatch")
                offset = previous_offset + len(batch.changes)
                if (offset > int(snapshot["row_count"])
                        or (batch.baseline_complete and offset != int(snapshot["row_count"]))
                        or (not batch.baseline_complete and offset >= int(snapshot["row_count"]))):
                    raise relay.RelayIntegrityError("baseline page does not match its snapshot",
                                                    code="path_content_mismatch")
                revision = batch.to_revision if batch.baseline_complete else (
                    int(current["revision"]) if same_target else 0
                )
                connection.execute(
                    """INSERT INTO relay_delta_cursors(
                           device_id,revision,baseline_started,baseline_complete,
                           baseline_target,baseline_offset,authorizations,updated_at
                       ) VALUES (?,?,1,?,?,?,?,?)
                       ON CONFLICT(device_id) DO UPDATE SET
                           revision=excluded.revision,
                           baseline_started=1,
                           baseline_complete=excluded.baseline_complete,
                           baseline_target=excluded.baseline_target,
                           baseline_offset=excluded.baseline_offset,
                           authorizations=excluded.authorizations,
                           updated_at=excluded.updated_at""",
                    (batch.device_id, revision, int(batch.baseline_complete),
                     batch.to_revision, offset, publication["authorizations"], now),
                )
                if batch.baseline_complete:
                    connection.execute(
                        """DELETE FROM relay_delta_baseline_snapshots
                           WHERE device_id=? AND authorizations=? AND baseline_target=?""",
                        (batch.device_id, publication["authorizations"], batch.to_revision),
                    )
            else:
                if (batch.schema_version != relay.DELTA_SCHEMA_VERSION
                        or batch.page_count != 1 or batch.page_index != 0):
                    raise relay.RelayIntegrityError("ordered delta page identity is invalid",
                                                    code="path_content_mismatch")
                connection.execute(
                    """INSERT INTO relay_delta_cursors(
                           device_id,revision,baseline_started,baseline_complete,
                           baseline_target,baseline_offset,authorizations,updated_at
                       ) VALUES (?,?,1,1,?,0,?,?)
                       ON CONFLICT(device_id) DO UPDATE SET
                           revision=excluded.revision,
                           baseline_started=1,
                           baseline_complete=1,
                           baseline_target=excluded.baseline_target,
                           baseline_offset=0,
                           authorizations=excluded.authorizations,
                           updated_at=excluded.updated_at""",
                    (batch.device_id, batch.to_revision, batch.to_revision,
                     publication["authorizations"], now),
                )
            changed = connection.execute(
                "UPDATE relay_delta_publications SET state='published',updated_at=? WHERE remote_path=?",
                (now, publication["remote_path"]),
            ).rowcount
            if changed != 1:
                raise relay.RelayIntegrityError("staged delta disappeared",
                                                code="work_missing")

    def _discard_staged_delta_publication(self, remote_path: str) -> None:
        with self._transaction() as connection:
            changed = connection.execute(
                """DELETE FROM relay_delta_publications
                   WHERE remote_path=? AND state='staged'""",
                (remote_path,),
            ).rowcount
            if changed != 1:
                raise relay.RelayIntegrityError("staged delta disappeared",
                                                code="work_missing")

    def _publish_staged_delta(self, publication: sqlite3.Row, now: int
                              ) -> Optional[tuple[relay.DeviceDeltaBatch, int]]:
        batch = decode_delta_batch(bytes(publication["payload"]),
                                   expected_path=publication["remote_path"])
        relay.verify_delta_batch(
            batch, self.server.ack_secret(batch.device_id, batch.ack_key_id),
            device_id=batch.device_id, ack_key_id=batch.ack_key_id,
            expires_at=batch.expires_at,
        )
        # This is the single upload gate for both retries and newly built pages.
        # It must remain immediately before put_once so rotation/expiry cannot
        # make a previously staged publication current again.
        gate_now = max(now, self._now())
        active = self.server.active_ack_key(batch.device_id, now=gate_now)
        if (active is None or active.revoked or active.expires_at <= gate_now
                or batch.ack_key_id != active.ack_key_id
                or batch.issued_at != active.issued_at
                or batch.expires_at != active.expires_at):
            self._discard_staged_delta_publication(publication["remote_path"])
            return None
        self.transport.put_once(publication["remote_path"], bytes(publication["payload"]))
        self._commit_delta_publication(publication, batch, gate_now)
        return batch, len(batch.changes)

    def _build_delta_batch(self, device, key: DeviceACKKey,
                           authorizations: str, allowed: tuple[str, ...],
                           now: int) -> Optional[tuple[relay.DeviceDeltaBatch, bool]]:
        device_id = device.device_id
        cursor = self._delta_cursor(device_id)
        if cursor is not None and cursor["authorizations"] != authorizations:
            self._reset_delta_cursor(device_id)
            cursor = None
        with self._erp_snapshot() as connection:
            max_revision = int(connection.execute(
                "SELECT COALESCE(MAX(revision),0) FROM relay_change_log"
            ).fetchone()[0])
            baseline = cursor is None or not cursor["baseline_started"] or not cursor["baseline_complete"]
            if cursor is not None and (
                    int(cursor["revision"]) > max_revision
                    or (cursor["baseline_started"] and not cursor["baseline_complete"]
                        and int(cursor["baseline_target"]) > max_revision)):
                self._reset_delta_cursor(device_id)
                cursor = None
                baseline = True
            if not baseline:
                revision = int(cursor["revision"])
                rows = connection.execute(
                    """SELECT revision,entity,entity_id,operation,row_json
                       FROM relay_change_log WHERE revision>?
                       ORDER BY revision LIMIT ?""",
                    (revision, self.max_delta_changes + 1),
                ).fetchall()
                if not rows:
                    return None
                selected = rows[:self.max_delta_changes]
                # Validate the raw selected sequence before permission filtering.
                # A missing unauthorized revision is still missing evidence and
                # must force a baseline rather than a delta spanning the hole.
                if any(int(row["revision"]) != revision + index
                       for index, row in enumerate(selected, 1)):
                    self._reset_delta_cursor(device_id)
                    cursor = None
                    baseline = True
                else:
                    changes = []
                    for row in selected:
                        if row["entity"] not in allowed:
                            continue
                        snapshot = None if row["operation"] == "delete" else json.loads(row["row_json"])
                        changes.append(relay.RelayDeltaChange(
                            revision=int(row["revision"]), entity=row["entity"],
                            entity_id=int(row["entity_id"]), operation=row["operation"],
                            row=snapshot,
                        ))
                    batch = relay.DeviceDeltaBatch(
                        device_id=device_id, user_id=device.user_id,
                        ack_key_id=key.ack_key_id, issued_at=key.issued_at,
                        expires_at=key.expires_at, baseline=False, baseline_complete=False,
                        from_revision=revision, to_revision=int(selected[-1]["revision"]),
                        changes=tuple(changes), timestamp=relay.utc_timestamp(now),
                        schema_version=relay.DELTA_SCHEMA_VERSION,
                        generation_id=uuid.uuid4().hex, page_index=0, page_count=1,
                    )
                    return relay.sign_delta_batch(batch, self.server.ack_secret(
                        device_id, key.ack_key_id,
                    )), len(rows) > self.max_delta_changes

            target = max_revision
            offset = 0
            generation_id = None
            snapshot_page = None
            if cursor is not None and cursor["baseline_started"]:
                generation_id = cursor["generation_id"]
                target = int(cursor["baseline_target"])
                offset = int(cursor["baseline_offset"])
                snapshot_page = self._baseline_snapshot_page(
                    device_id, authorizations, target, offset,
                )
                if (snapshot_page is None or generation_id is None
                        or offset > int(snapshot_page[0]["row_count"])):
                    # Includes incomplete cursors created before transport schema
                    # v3, which could not have a durable immutable snapshot.
                    self._reset_delta_cursor(device_id)
                    cursor = None
                    target = max_revision
                    offset = 0
            if cursor is None or not cursor["baseline_started"]:
                target, generation_id = self._start_baseline_snapshot(
                    connection, device_id, authorizations, allowed, now,
                )
                snapshot_page = self._baseline_snapshot_page(
                    device_id, authorizations, target, 0,
                )
            if snapshot_page is None:
                raise relay.RelayIntegrityError("baseline snapshot is unavailable",
                                                code="work_missing")
            snapshot, rows = snapshot_page
            page_size = int(snapshot["page_size"])
            selected = rows[:page_size]
            complete = len(rows) <= page_size
            page_count = max(1, (int(snapshot["row_count"]) + page_size - 1) // page_size)
            changes = tuple(relay.RelayDeltaChange(
                revision=None, entity=row["entity"], entity_id=int(row["entity_id"]),
                operation="snapshot", row=json.loads(row["row_json"]),
            ) for row in selected)
            batch = relay.DeviceDeltaBatch(
                device_id=device_id, user_id=device.user_id,
                ack_key_id=key.ack_key_id, issued_at=key.issued_at,
                expires_at=key.expires_at, baseline=True, baseline_complete=complete,
                from_revision=0, to_revision=target, changes=changes,
                timestamp=relay.utc_timestamp(now),
                schema_version=relay.DELTA_SCHEMA_VERSION,
                generation_id=generation_id, page_index=offset // page_size,
                page_count=page_count,
            )
            return relay.sign_delta_batch(batch, self.server.ack_secret(
                device_id, key.ack_key_id,
            )), not complete

    def _discard_delta_publication(self, device_id: str) -> None:
        with self._transaction() as connection:
            connection.execute(
                "DELETE FROM relay_delta_publications WHERE device_id=? AND state='staged'",
                (device_id,),
            )
            connection.execute("DELETE FROM relay_delta_cursors WHERE device_id=?", (device_id,))
            connection.execute(
                "DELETE FROM relay_delta_baseline_snapshots WHERE device_id=?", (device_id,),
            )

    def _publish_device_delta(self, device, now: int) -> tuple[Optional[relay.DeviceDeltaBatch], bool]:
        if device.disabled_at is not None:
            return None, False
        if self.delta_authorizer is None:
            raise relay.RelayAuthorizationError(
                "outbound delta authorization is not configured", code="delta_authorizer_missing",
            )
        allowed = tuple(sorted(
            entity for entity in relay.DELTA_ENTITIES
            if self.delta_authorizer(device.device_id, entity)
        ))
        authorizations = relay.canonical_json(list(allowed), max_bytes=4096)
        # One rebuild is enough for a key rotation between staging and the
        # upload gate. A second stale result is skipped rather than looping.
        for _attempt in range(2):
            attempt_now = max(now, self._now())
            publication = self._pending_delta_publication(device.device_id)
            if publication is not None:
                if publication["authorizations"] != authorizations:
                    # Do not upload locally staged data after a live permission
                    # revocation. It was never published, so replacing it is safe.
                    self._discard_delta_publication(device.device_id)
                else:
                    published = self._publish_staged_delta(publication, now)
                    if published is not None:
                        batch, _count = published
                        return batch, batch.baseline and not batch.baseline_complete
            key = self.server.active_ack_key(device.device_id, now=attempt_now)
            if key is None:
                return None, False
            built = self._build_delta_batch(device, key, authorizations, allowed, attempt_now)
            if built is None:
                return None, False
            batch, truncated = built
            publication = self._stage_delta_publication(batch, authorizations, attempt_now)
            published = self._publish_staged_delta(publication, now)
            if published is not None:
                return published[0], truncated
        return None, False

    def publish_deltas_once(self) -> RelayDeltaPublishResult:
        """Publish one bounded, signed baseline/delta page per active device."""
        if self.delta_authorizer is None:
            return RelayDeltaPublishResult(errors=("delta_authorizer_missing",))
        required = ("enrolled_devices", "active_ack_key", "ack_secret")
        if any(not callable(getattr(self.server, name, None)) for name in required):
            return RelayDeltaPublishResult(errors=("change_log_unavailable",))
        baselines = batches = changes = skipped = 0
        truncated = False
        errors: list[str] = []
        with self.worker_lock():
            now = self._now()
            try:
                self.transport.ensure_layout()
                devices = self.server.enrolled_devices(self.max_delta_devices)
            except Exception as exc:
                return RelayDeltaPublishResult(errors=(_error_code(exc),))
            for device in devices:
                try:
                    batch, device_truncated = self._publish_device_delta(device, now)
                    if batch is None:
                        skipped += 1
                    else:
                        batches += 1
                        changes += len(batch.changes)
                        baselines += int(batch.baseline)
                    truncated = truncated or device_truncated
                except Exception as exc:
                    errors.append(_error_code(exc))
        return RelayDeltaPublishResult(
            devices=batches + skipped, baselines=baselines, batches=batches,
            changes=changes, skipped=skipped, truncated=truncated,
            errors=tuple(sorted(set(errors))),
        )

    def work_items(self) -> tuple[RelayWorkItem, ...]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM relay_transport_work ORDER BY created_at,remote_path"
            ).fetchall()
        return tuple(RelayWorkItem(
            remote_path=row["remote_path"], device_id=row["device_id"],
            journal_id=row["journal_id"], sequence=row["sequence"],
            state=row["state"], attempts=row["attempts"],
            next_attempt=row["next_attempt"],
            last_error_code=row["last_error_code"],
            acknowledgement_uploaded=bool(row["ack_uploaded"]),
        ) for row in rows)

    def poll_once(self, *, max_journals: int = DEFAULT_MAX_JOURNALS) -> RelayPollResult:
        if isinstance(max_journals, bool) or not isinstance(max_journals, int) or not 1 <= max_journals <= 1000:
            raise ValueError("max_journals is outside the supported range")
        with self.worker_lock():
            now = self._now()
            try:
                self.transport.ensure_layout()
            except Exception as exc:
                return RelayPollResult(errors=(_error_code(exc),))
            budget = [self.max_list_pages]
            errors: list[str] = []
            truncated, quarantined = self._scan_inbox(budget, errors, now)
            if budget[0] <= 0:
                truncated = True
            examined, applied, acknowledged, newly_quarantined, blocked, process_errors = \
                self._process_due(max_journals, now)
            errors.extend(process_errors)
            return RelayPollResult(
                examined=examined,
                applied=applied,
                acknowledged=acknowledged,
                quarantined=quarantined + newly_quarantined,
                blocked=blocked,
                truncated=truncated,
                errors=tuple(sorted(set(errors))),
            )
