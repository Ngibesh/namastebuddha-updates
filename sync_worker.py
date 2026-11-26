"""OneDrive relay runtime plus the preserved read-only outbox dry run.

The production path is invoked by the existing ERP server startup. It performs
no OAuth or network work at import time, never creates OS autostart entries, and
falls back to an explicit sanitized dry-run status when OneDrive is not
configured/connected. Durable spooling, locking, retries, quarantine, ACK
upload, and delta cursors live in :mod:`onedrive_relay_transport`.
"""
from __future__ import annotations

import logging
import os
import sqlite3
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from reliability import CircuitBreaker, RetryPolicy, SyncEvent


class DryRunTransport:
    """Collects safe notifications in memory. No network, no side effects."""

    def __init__(self) -> None:
        self.published: list[dict[str, Any]] = []
        self.failures: list[str] = []

    def publish(self, event: SyncEvent) -> None:
        self.published.append(event.safe_notification())


@dataclass
class DryRunReport:
    scanned: int = 0
    published: int = 0
    duplicate_keys_skipped: int = 0
    blocked_by_circuit: int = 0
    failed: int = 0
    notifications: list[dict[str, Any]] = field(default_factory=list)
    retry_delays: list[float] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "scanned": self.scanned,
            "published": self.published,
            "duplicate_keys_skipped": self.duplicate_keys_skipped,
            "blocked_by_circuit": self.blocked_by_circuit,
            "failed": self.failed,
            "retry_delays": self.retry_delays,
            "notifications": self.notifications,
            "side_effects": "none (dry run)",
        }


def load_pending(db_path: Path, limit: int = 50) -> list[SyncEvent]:
    """Read pending outbox rows as SyncEvent shells. Never writes."""
    conn = sqlite3.connect("file:" + str(db_path) + "?mode=ro", uri=True)
    try:
        rows = conn.execute(
            "SELECT id, entity, entity_id, operation, created_at, idempotency_key "
            "FROM sync_outbox WHERE synced=0 ORDER BY id LIMIT ?",
            (max(1, int(limit)),),
        ).fetchall()
    finally:
        conn.close()
    events = []
    for row in rows:
        events.append(SyncEvent(
            event_id=f"outbox-{row[0]}",
            event_type=f"{row[3]}.{row[1]}",
            entity_type=str(row[1]),
            entity_id=str(row[2] or ""),
            idempotency_key=str(row[5] or ""),
            created_at=str(row[4] or ""),
            payload={},  # notifications carry identifiers only
        ))
    return events


def dry_run(events: list[SyncEvent], *, transport: DryRunTransport | None = None,
            policy: RetryPolicy | None = None,
            breaker: CircuitBreaker | None = None,
            max_retries: int = 5) -> DryRunReport:
    """Simulate delivery with deduplication, retry and circuit protection."""
    transport = transport or DryRunTransport()
    policy = policy or RetryPolicy()
    breaker = breaker or CircuitBreaker()
    report = DryRunReport()
    seen: set[str] = set()

    for event in events:
        report.scanned += 1
        key = event.idempotency_key or event.event_id
        if key in seen:
            report.duplicate_keys_skipped += 1
            continue
        if not breaker.before_call():
            report.blocked_by_circuit += 1
            continue

        attempt = 0
        while attempt <= max_retries:
            attempt += 1
            try:
                transport.publish(event)
                breaker.record_success()
                report.published += 1
                seen.add(key)
                break
            except Exception as exc:  # noqa: BLE001 - dry-run failure path
                event.retry_count = attempt
                event.status = "RETRYING"
                breaker.record_failure()
                if attempt <= max_retries:
                    report.retry_delays.append(policy.delay(attempt))
                else:
                    report.failed += 1
                    event.status = "NEEDS_REVIEW"
                    break
                if not breaker.before_call():
                    report.blocked_by_circuit += 1
                    break

    report.notifications = list(transport.published)
    return report


_LOG = logging.getLogger(__name__)
_DEFAULT_POLL_SECONDS = 5
_RUNTIME_LOCK = threading.RLock()
_RUNTIME_STOP: Optional[threading.Event] = None
_RUNTIME_THREAD: Optional[threading.Thread] = None
_RUNTIME_STATUS: dict[str, Any] = {"mode": "stopped"}


@dataclass(frozen=True)
class RelayRunReport:
    mode: str
    reason: Optional[str] = None
    poll: Any = None
    deltas: Any = None
    errors: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        def convert(value: Any) -> Any:
            if value is None or isinstance(value, (str, int, float, bool)):
                return value
            if isinstance(value, dict):
                return {str(key): convert(item) for key, item in value.items()}
            if isinstance(value, (list, tuple)):
                return [convert(item) for item in value]
            if hasattr(value, "as_dict"):
                return convert(value.as_dict())
            return convert(asdict(value))

        return {
            "mode": self.mode, "reason": self.reason,
            "poll": convert(self.poll), "deltas": convert(self.deltas),
            "errors": list(self.errors),
        }


def _safe_error(exc: BaseException) -> str:
    code = getattr(exc, "code", None)
    if isinstance(code, str) and code.replace("_", "").isalnum() and len(code) <= 80:
        return code
    return "relay_runtime_error"


def _poll_interval(value: Any = None) -> int:
    raw = os.environ.get("NAMASTE_RELAY_POLL_SECONDS") if value is None else value
    try:
        interval = int(raw)
    except (TypeError, ValueError):
        return _DEFAULT_POLL_SECONDS
    return min(60, max(1, interval))


def _relay_data_dir(value: Any = None) -> Path:
    if value is not None:
        return Path(value).expanduser().absolute()
    configured = os.environ.get("NAMASTE_RELAY_DATA_DIR")
    if configured:
        return Path(configured).expanduser().absolute()
    import database
    return Path(database.DB_PATH).expanduser().absolute().parent / "relay_runtime"


def _connected_onedrive_client(client: Any = None):
    """Select a configured/connected account without logging identity or tokens."""
    from onedrive_sync import OneDriveClient

    candidates = []
    if client is not None:
        candidates.append(client)
    else:
        label = os.environ.get("NAMASTE_RELAY_ONEDRIVE_ACCOUNT", "primary")
        candidates.append(OneDriveClient(label))
    for candidate in candidates:
        try:
            if candidate.configured() and candidate.connected():
                return candidate
        except Exception:
            continue
    return None


def _production_worker(store: Any, data_dir: Path, client: Any):
    from onedrive_relay_transport import GraphRelayTransport, LaptopRelayTransport
    authorizer = getattr(store, "device_entity_allowed", None)
    return LaptopRelayTransport(
        GraphRelayTransport(client), store, data_dir,
        delta_authorizer=authorizer if callable(authorizer) else None,
    )


def run_once(*, worker: Any = None, store: Any = None, data_dir: Any = None,
             client: Any = None,
             worker_factory: Optional[Callable[[Any, Path], Any]] = None,
             max_journals: int = 100) -> RelayRunReport:
    """Run one bounded inbound/outbound relay cycle.

    ``worker``/``worker_factory`` are injection points for focused tests. The
    default path lazily constructs the Graph-backed laptop transport only after
    a local configuration/token check. No exception text, account label, token,
    URL, or response body is included in status reports.
    """
    errors: list[str] = []
    if worker is None:
        # An explicitly injected factory is a test/local integration seam and
        # does not consult real OAuth configuration. The default path always
        # performs the local configured/connected check first.
        connected = client if worker_factory is not None else _connected_onedrive_client(client)
        if connected is None:
            return RelayRunReport(mode="dry_run", reason="onedrive_not_connected")
        try:
            if store is None:
                from server_relay import get_relay_store
                store = get_relay_store()
            factory = worker_factory or _production_worker
            worker = factory(store, _relay_data_dir(data_dir))
        except Exception as exc:
            errors.append(_safe_error(exc))
            return RelayRunReport(mode="dry_run", reason="relay_initialization_failed",
                                  errors=tuple(errors))
    if worker is None:
        return RelayRunReport(mode="dry_run", reason="relay_worker_unavailable")

    poll = None
    deltas = None
    try:
        poll = worker.poll_once(max_journals=max_journals)
    except Exception as exc:
        errors.append(_safe_error(exc))
    publish = getattr(worker, "publish_deltas_once", None)
    if callable(publish):
        try:
            deltas = publish()
        except Exception as exc:
            errors.append(_safe_error(exc))
    return RelayRunReport(
        mode="live", poll=poll, deltas=deltas,
        errors=tuple(sorted(set(errors))),
    )


def relay_runtime_status() -> dict[str, Any]:
    with _RUNTIME_LOCK:
        return dict(_RUNTIME_STATUS)


def stop_relay_runtime(*, timeout: float = 10) -> bool:
    global _RUNTIME_STOP, _RUNTIME_THREAD
    with _RUNTIME_LOCK:
        stop = _RUNTIME_STOP
        thread = _RUNTIME_THREAD
    if stop is not None:
        stop.set()
    if thread is not None and thread.is_alive() and thread is not threading.current_thread():
        thread.join(timeout=timeout)
        return not thread.is_alive()
    return True


def start_relay_runtime(*, store: Any = None, data_dir: Any = None,
                        poll_interval: Any = None,
                        worker_factory: Optional[Callable[[Any, Path], Any]] = None) -> bool:
    """Start one daemon polling thread; never install an OS autostart entry."""
    global _RUNTIME_STOP, _RUNTIME_THREAD, _RUNTIME_STATUS
    interval = _poll_interval(poll_interval)
    with _RUNTIME_LOCK:
        if _RUNTIME_THREAD is not None and _RUNTIME_THREAD.is_alive():
            return False
        stop = threading.Event()
        _RUNTIME_STOP = stop
        _RUNTIME_STATUS = {"mode": "starting", "poll_seconds": interval}

        def target() -> None:
            nonlocal stop
            while not stop.is_set():
                try:
                    report = run_once(
                        store=store, data_dir=data_dir, worker_factory=worker_factory,
                    )
                    status = report.as_dict()
                    with _RUNTIME_LOCK:
                        if _RUNTIME_STOP is stop:
                            _RUNTIME_STATUS = status
                    _LOG.info(
                        "OneDrive relay status: mode=%s reason=%s errors=%s",
                        report.mode, report.reason or "none", ",".join(report.errors) or "none",
                    )
                except Exception:
                    # One bad iteration must never kill the relay thread.
                    _LOG.exception("OneDrive relay iteration failed; retrying after interval")
                    with _RUNTIME_LOCK:
                        if _RUNTIME_STOP is stop:
                            _RUNTIME_STATUS = {"mode": "error", "poll_seconds": interval}
                if stop.wait(interval):
                    break
            with _RUNTIME_LOCK:
                if _RUNTIME_STOP is stop:
                    _RUNTIME_STATUS = {"mode": "stopped"}

        thread = threading.Thread(
            target=target, name="namaste-onedrive-relay", daemon=True,
        )
        _RUNTIME_THREAD = thread
        thread.start()
        return True


__all__ = [
    "DryRunReport", "DryRunTransport", "RelayRunReport", "dry_run", "load_pending",
    "relay_runtime_status", "run_once", "start_relay_runtime", "stop_relay_runtime",
]
