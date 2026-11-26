"""Dry-run outbox worker tests — temp DB only, no production writes."""
from __future__ import annotations

import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from reliability import CircuitBreaker, RetryPolicy, SyncEvent  # noqa: E402
from sync_worker import DryRunTransport, dry_run, load_pending  # noqa: E402


def test_dedupe_and_safe_payload():
    transport = DryRunTransport()
    events = [
        SyncEvent("e1", "student.created", "student", "1",
                  idempotency_key="idem-1", payload={"phone": "secret"}),
        SyncEvent("e2", "student.created", "student", "1",
                  idempotency_key="idem-1", payload={"phone": "secret"}),
    ]
    report = dry_run(events, transport=transport,
                     policy=RetryPolicy(base=0, maximum=0, jitter_ratio=0))
    assert report.published == 1
    assert report.duplicate_keys_skipped == 1
    assert report.notifications[0]["entity_id"] == "1"
    assert "payload" not in report.notifications[0]
    assert "phone" not in str(report.notifications)


def test_circuit_breaks_retry_storm():
    class FailingTransport(DryRunTransport):
        def publish(self, event):
            raise RuntimeError("simulated outage")

    events = [SyncEvent(f"e{i}", "payment.created", "payment", str(i),
                        idempotency_key=f"k{i}") for i in range(3)]
    report = dry_run(
        events, transport=FailingTransport(),
        policy=RetryPolicy(base=1, maximum=8, jitter_ratio=0, rng=lambda: 0.5),
        breaker=CircuitBreaker(failure_threshold=2, recovery_timeout=3600),
        max_retries=2,
    )
    assert report.published == 0
    assert report.blocked_by_circuit >= 1
    assert report.retry_delays, "bounded retry delays should be recorded"


def test_load_pending_is_read_only():
    with tempfile.TemporaryDirectory() as folder:
        db = Path(folder) / "outbox.db"
        conn = sqlite3.connect(str(db))
        conn.execute(
            "CREATE TABLE sync_outbox (id INTEGER PRIMARY KEY, entity TEXT, "
            "entity_id TEXT, operation TEXT, created_at TEXT, synced INTEGER, "
            "idempotency_key TEXT)")
        conn.execute(
            "INSERT INTO sync_outbox VALUES(1,'billing','7','update',"
            "'2026-11-21 14:29:18',0,'k1')")
        conn.execute(
            "INSERT INTO sync_outbox VALUES(2,'billing','7','update',"
            "'2026-11-21 14:29:19',1,'k2')")
        conn.commit()
        conn.close()
        events = load_pending(db)
        assert len(events) == 1
        assert events[0].entity_type == "billing"
        assert events[0].payload == {}
        check = sqlite3.connect(str(db))
        assert check.execute("SELECT COUNT(*) FROM sync_outbox").fetchone()[0] == 2
        check.close()


if __name__ == "__main__":
    tests = [value for name, value in sorted(globals().items())
             if name.startswith("test_") and callable(value)]
    for test in tests:
        test()
        print("PASS", test.__name__)
    print("TOTAL", len(tests), "FAILURES 0")
