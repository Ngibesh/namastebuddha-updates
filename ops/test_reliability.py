"""Fast unit checks for reliability primitives (no network, no database writes)."""
from __future__ import annotations

import datetime
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from reliability import (  # noqa: E402
    AgentMode, AgentRegistry, AgentStatus, CircuitBreaker, HealthCheck,
    IncidentStore, RetryPolicy, SyncEvent, TaskLedger, is_heartbeat_stale,
    score_reliability,
)


def test_score_hard_fail() -> None:
    ok = score_reliability(availability=25, integrity=25, sync=20,
                           recovery=15, security=10, learning=5)
    assert ok["score"] == 100 and ok["status"] == "VERIFIED_HEALTHY"
    bad = score_reliability(availability=25, integrity=25, sync=20,
                            recovery=15, security=10, learning=5,
                            critical_failure=True)
    assert bad["score"] == 69 and bad["status"] == "CRITICAL"
    assert bad["verified_healthy"] is False


def test_health_report_status_precedence() -> None:
    from reliability import AgentReport
    report = AgentReport(
        agent_id="guardian", component="health", mode=AgentMode.OBSERVE,
        checks=[HealthCheck("api", AgentStatus.HEALTHY),
                HealthCheck("db", AgentStatus.WARNING)],
    )
    assert report.status is AgentStatus.WARNING
    report.checks.append(HealthCheck("auth", AgentStatus.CRITICAL,
                                     critical_failure=True))
    assert report.status is AgentStatus.CRITICAL


def test_heartbeat_stale() -> None:
    now = time.time()
    fresh = {"lastHeartbeat": datetime.datetime.fromtimestamp(
        now - 10, datetime.timezone.utc).isoformat()}
    stale = {"lastHeartbeat": datetime.datetime.fromtimestamp(
        now - 200, datetime.timezone.utc).isoformat()}
    assert is_heartbeat_stale(fresh, now=now) is False
    assert is_heartbeat_stale(stale, now=now) is True
    assert is_heartbeat_stale({}, now=now) is True
    registry = AgentRegistry()
    registry.heartbeat("guardian")
    assert registry.stale("guardian", now=time.time()) is False


def test_circuit_breaker() -> None:
    breaker = CircuitBreaker(failure_threshold=2, recovery_timeout=10)
    assert breaker.before_call(now=100) is True
    breaker.record_failure(now=100)
    breaker.record_failure(now=101)
    assert breaker.state == "OPEN"
    assert breaker.before_call(now=105) is False
    assert breaker.before_call(now=111) is True
    assert breaker.state == "HALF_OPEN"
    breaker.record_success()
    assert breaker.state == "CLOSED" and breaker.failures == 0


def test_retry_backoff_is_bounded() -> None:
    policy = RetryPolicy(base=1, maximum=8, jitter_ratio=0, rng=lambda: 0.5)
    assert [policy.delay(n) for n in (1, 2, 3, 4, 5)] == [1, 2, 4, 8, 8]


def test_sync_event_notification_has_no_payload() -> None:
    event = SyncEvent(
        event_id="evt-1", event_type="student.created", entity_type="student",
        entity_id="42", payload={"phone": "secret", "notes": "private"},
    )
    safe = event.safe_notification()
    assert "payload" not in safe and "phone" not in safe
    assert safe["entity_id"] == "42"


def test_task_ledger_requires_evidence(tmp_path: Path) -> None:
    ledger = TaskLedger()
    ledger.add("T1", "backup verification", "backup")
    assert ledger.tasks[0]["status"] == "BLOCKED"
    try:
        ledger.verify("T1", [])
    except ValueError:
        pass
    else:
        raise AssertionError("empty evidence should not verify a task")
    ledger.verify("T1", ["hash=DEADBEEF"])
    assert ledger.tasks[0]["status"] == "VERIFIED"


def test_incident_store_strips_secrets(tmp_path: Path) -> None:
    store = IncidentStore(tmp_path / "incidents.jsonl")
    entry = store.record({"symptoms": "timeout", "api_token": "must-not-persist"})
    assert "api_token" not in entry
    assert "must-not-persist" not in store.path.read_text(encoding="utf-8")


if __name__ == "__main__":
    tests = [value for name, value in sorted(globals().items())
             if name.startswith("test_") and callable(value)]
    for test in tests:
        if test is test_incident_store_strips_secrets or test is test_task_ledger_requires_evidence:
            import tempfile
            with tempfile.TemporaryDirectory() as folder:
                test(Path(folder))
        else:
            test()
        print("PASS", test.__name__)
    print("TOTAL", len(tests), "FAILURES 0")
