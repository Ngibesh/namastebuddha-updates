"""Stdlib reliability primitives for Namaste Buddha ERP.

Importing this module has no side effects and performs no production writes.
Agent roles here are deterministic advisory checks; they never bypass
authentication, permissions, or the approved change gate.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import random
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Iterable


class AgentStatus(str, Enum):
    VERIFIED_HEALTHY = "VERIFIED_HEALTHY"
    HEALTHY = "HEALTHY"
    WARNING = "WARNING"
    CRITICAL = "CRITICAL"
    UNKNOWN = "UNKNOWN"


class AgentMode(str, Enum):
    OBSERVE = "OBSERVE"
    DIAGNOSE = "DIAGNOSE"
    PLAN = "PLAN"
    SAFE_REPAIR = "SAFE_REPAIR"
    VERIFY = "VERIFY"
    ESCALATE = "ESCALATE"
    LEARN = "LEARN"


class IncidentSeverity(str, Enum):
    P0 = "P0"
    P1 = "P1"
    P2 = "P2"
    P3 = "P3"


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class HealthCheck:
    name: str
    status: AgentStatus
    evidence: tuple[str, ...] = ()
    latency_ms: float | None = None
    critical_failure: bool = False
    checked_at: str = field(default_factory=_now)

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "status": self.status.value,
            "latency_ms": self.latency_ms,
            "evidence": list(self.evidence),
            "critical_failure": self.critical_failure,
            "checked_at": self.checked_at,
        }


@dataclass
class AgentReport:
    agent_id: str
    component: str
    mode: AgentMode
    checks: list[HealthCheck] = field(default_factory=list)
    recommendations: list[str] = field(default_factory=list)
    timestamp: str = field(default_factory=_now)

    @property
    def status(self) -> AgentStatus:
        if any(c.critical_failure for c in self.checks):
            return AgentStatus.CRITICAL
        statuses = {c.status for c in self.checks}
        if AgentStatus.UNKNOWN in statuses or not self.checks:
            return AgentStatus.UNKNOWN
        if AgentStatus.CRITICAL in statuses:
            return AgentStatus.CRITICAL
        if AgentStatus.WARNING in statuses:
            return AgentStatus.WARNING
        return AgentStatus.HEALTHY

    def as_dict(self) -> dict[str, Any]:
        return {
            "agent_id": self.agent_id,
            "component": self.component,
            "mode": self.mode.value,
            "status": self.status.value,
            "checks": [c.as_dict() for c in self.checks],
            "recommendations": list(self.recommendations),
            "timestamp": self.timestamp,
        }


SCORE_WEIGHTS = {
    "availability": 25,
    "integrity": 25,
    "sync": 20,
    "recovery": 15,
    "security": 10,
    "learning": 5,
}


def score_reliability(*, availability: float, integrity: float, sync: float,
                      recovery: float, security: float, learning: float,
                      critical_failure: bool = False) -> dict[str, Any]:
    """Evidence-based score with hard-fail protection.

    Component values are points already awarded within their published maximum.
    A critical integrity/security failure can never display a green status.
    """
    values = {
        "availability": availability, "integrity": integrity, "sync": sync,
        "recovery": recovery, "security": security, "learning": learning,
    }
    bounded = {}
    for key, value in values.items():
        try:
            number = float(value)
        except (TypeError, ValueError):
            number = 0.0
        bounded[key] = round(max(0.0, min(SCORE_WEIGHTS[key], number)), 2)
    raw = round(sum(bounded.values()), 2)
    score = min(raw, 69.0) if critical_failure else raw
    if critical_failure:
        status = AgentStatus.CRITICAL
    elif score >= 95:
        status = AgentStatus.VERIFIED_HEALTHY
    elif score >= 85:
        status = AgentStatus.HEALTHY
    elif score >= 70:
        status = AgentStatus.WARNING
    else:
        status = AgentStatus.CRITICAL
    return {
        "score": score,
        "status": status.value,
        "verified_healthy": bool(score >= 95 and not critical_failure),
        "critical_failure": bool(critical_failure),
        "components": bounded,
        "weights": dict(SCORE_WEIGHTS),
        "scored_at": _now(),
    }


def is_heartbeat_stale(heartbeat: dict[str, Any], max_age_ms: int = 90_000,
                       now: float | None = None) -> bool:
    raw = heartbeat.get("lastHeartbeat") or heartbeat.get("last_heartbeat")
    try:
        last = datetime.datetime.fromisoformat(str(raw).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return True
    current = time.time() if now is None else now
    return not (last <= current) or (current - last) * 1000 > max_age_ms


class CircuitBreaker:
    """CLOSED -> OPEN -> HALF_OPEN state machine; no background threads."""

    CLOSED, OPEN, HALF_OPEN = "CLOSED", "OPEN", "HALF_OPEN"

    def __init__(self, failure_threshold: int = 5, recovery_timeout: float = 30.0):
        self.failure_threshold = max(1, int(failure_threshold))
        self.recovery_timeout = max(0.0, float(recovery_timeout))
        self.state = self.CLOSED
        self.failures = 0
        self.opened_at: float | None = None

    def before_call(self, now: float | None = None) -> bool:
        current = time.time() if now is None else now
        if self.state == self.OPEN:
            if self.opened_at is None or current - self.opened_at < self.recovery_timeout:
                return False
            self.state = self.HALF_OPEN
        return True

    def record_success(self) -> None:
        self.failures = 0
        self.state = self.CLOSED
        self.opened_at = None

    def record_failure(self, now: float | None = None) -> None:
        current = time.time() if now is None else now
        self.failures += 1
        if self.failures >= self.failure_threshold:
            self.state = self.OPEN
            self.opened_at = current

    def as_dict(self) -> dict[str, Any]:
        return {
            "state": self.state, "failures": self.failures,
            "opened_at": self.opened_at, "recovery_timeout": self.recovery_timeout,
        }


class RetryPolicy:
    """Exponential backoff with bounded random jitter."""

    def __init__(self, base: float = 1.0, maximum: float = 30.0,
                 jitter_ratio: float = 0.2, rng: Callable[[], float] | None = None):
        self.base = max(0.0, float(base))
        self.maximum = max(self.base, float(maximum))
        self.jitter_ratio = max(0.0, min(1.0, float(jitter_ratio)))
        self.rng = rng or random.random

    def delay(self, attempt: int) -> float:
        """Delay in seconds before retry `attempt` (1-based)."""
        attempt = max(1, int(attempt))
        base_delay = min(self.maximum, self.base * (2 ** (attempt - 1)))
        jitter = (self.rng() * 2 - 1) * self.jitter_ratio * base_delay
        return round(max(0.0, min(self.maximum * 1.5, base_delay + jitter)), 3)


@dataclass
class SyncEvent:
    """A durable event shell. Keep sensitive detail out of `payload`."""
    event_id: str
    event_type: str
    entity_type: str
    entity_id: str
    schema_version: int = 1
    device_id: str = ""
    idempotency_key: str = ""
    created_at: str = field(default_factory=_now)
    updated_at: str = field(default_factory=_now)
    retry_count: int = 0
    status: str = "LOCAL_PENDING"
    payload: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.event_id, "type": self.event_type,
            "entity_type": self.entity_type, "entity_id": self.entity_id,
            "schema_version": self.schema_version, "device_id": self.device_id,
            "idempotency_key": self.idempotency_key or self.event_id,
            "created_at": self.created_at, "updated_at": self.updated_at,
            "retry_count": self.retry_count, "status": self.status,
            "payload": dict(self.payload),
        }

    def safe_notification(self) -> dict[str, Any]:
        """Identifiers only; clients fetch details through the authorized API."""
        return {
            "event_id": self.event_id, "type": self.event_type,
            "entity_type": self.entity_type, "entity_id": self.entity_id,
            "schema_version": self.schema_version, "created_at": self.created_at,
        }


class AgentRegistry:
    """Role registry and heartbeats. Persist heartbeats durably in deployment."""

    ROLES = {
        "guardian": ("Guardian", "health, latency, crash signals"),
        "pipeline": ("Pipeline", "API, cloud, database connectivity"),
        "live_sync": ("Live Sync", "outbox, delivery, deduplication"),
        "mobile": ("Mobile", "Android/iOS/web client health"),
        "security": ("Security", "auth, credentials, permissions"),
        "repair_qa": ("Repair & QA", "tests, safe repair, rollback"),
        "backup": ("Backup", "database snapshots and OneDrive verification"),
        "learning": ("Learning", "incident history and recommendations"),
    }

    def __init__(self) -> None:
        self.heartbeats: dict[str, dict[str, Any]] = {}

    def heartbeat(self, agent_id: str, mode: AgentMode = AgentMode.OBSERVE,
                  task: str | None = None) -> dict[str, Any]:
        if agent_id not in self.ROLES:
            raise KeyError("unknown agent: " + agent_id)
        record = {
            "agentId": agent_id, "component": self.ROLES[agent_id][1],
            "mode": mode.value, "lastHeartbeat": _now(),
            "consecutiveFailures": 0, "currentTask": task,
        }
        self.heartbeats[agent_id] = record
        return dict(record)

    def stale(self, agent_id: str, max_age_ms: int = 90_000,
              now: float | None = None) -> bool:
        record = self.heartbeats.get(agent_id)
        return not record or is_heartbeat_stale(record, max_age_ms, now)

    def as_dict(self) -> dict[str, Any]:
        return {key: dict(value) for key, value in self.heartbeats.items()}


class IncidentStore:
    """Append-only JSONL incident knowledge base with no secret fields."""

    FORBIDDEN_KEYS = {"password", "token", "secret", "api_key", "apikey"}

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    @classmethod
    def sanitize(cls, incident: dict[str, Any]) -> dict[str, Any]:
        clean = {}
        for key, value in incident.items():
            if any(word in str(key).lower() for word in cls.FORBIDDEN_KEYS):
                continue
            if isinstance(value, (str, int, float, bool)) or value is None:
                clean[str(key)] = value
            else:
                clean[str(key)] = str(value)[:500]
        return clean

    def record(self, incident: dict[str, Any]) -> dict[str, Any]:
        entry = self.sanitize(incident)
        entry.setdefault("incident_id", hashlib.sha256(
            (_now() + str(entry.get("symptoms", ""))).encode("utf-8")).hexdigest()[:16])
        entry.setdefault("timestamp", _now())
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")
        return entry


class TaskLedger:
    """Explicit task states: no task is COMPLETE without recorded evidence."""

    ACTIVE = {"BLOCKED", "UNVERIFIED", "IN_PROGRESS", "FAILED", "VERIFIED"}

    def __init__(self, tasks: Iterable[dict[str, Any]] = ()):
        self.tasks: list[dict[str, Any]] = []
        for task in tasks:
            self.add(**task)

    def add(self, task_id: str, title: str, owner: str,
            status: str = "BLOCKED", evidence: Iterable[str] = (),
            next_action: str = "") -> dict[str, Any]:
        if status not in self.ACTIVE:
            raise ValueError("unsupported task status: " + status)
        task = {
            "task_id": task_id, "title": title, "owner": owner,
            "status": status, "evidence": list(evidence),
            "next_action": next_action, "updated_at": _now(),
        }
        self.tasks.append(task)
        return task

    def verify(self, task_id: str, evidence: Iterable[str]) -> dict[str, Any]:
        for task in self.tasks:
            if task["task_id"] == task_id:
                evidence_list = list(evidence)
                if not evidence_list:
                    raise ValueError("verification requires evidence")
                task["status"] = "VERIFIED"
                task["evidence"] = evidence_list
                task["updated_at"] = _now()
                return task
        raise KeyError("unknown task: " + task_id)

    def as_list(self) -> list[dict[str, Any]]:
        return [dict(task) for task in self.tasks]


__all__ = [
    "AgentMode", "AgentReport", "AgentRegistry", "AgentStatus", "CircuitBreaker",
    "HealthCheck", "IncidentSeverity", "IncidentStore", "RetryPolicy",
    "SCORE_WEIGHTS", "SyncEvent", "TaskLedger", "is_heartbeat_stale",
    "score_reliability",
]
