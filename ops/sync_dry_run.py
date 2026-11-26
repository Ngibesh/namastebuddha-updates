r"""Read-only dry-run of the pending outbox.

Writes only docs/reliability/SYNC_DRY_RUN.json. No database writes, no network
calls, no events marked delivered. This is a verification artifact, not a
production sync worker.
"""
from __future__ import annotations

import datetime
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from reliability import CircuitBreaker, RetryPolicy  # noqa: E402
from sync_worker import dry_run, load_pending  # noqa: E402

DB = ROOT / "erp.db"
REPORT = ROOT / "docs" / "reliability" / "SYNC_DRY_RUN.json"


def main() -> int:
    events = load_pending(DB, limit=50)
    report = dry_run(
        events,
        policy=RetryPolicy(base=1, maximum=8, jitter_ratio=0.2),
        breaker=CircuitBreaker(failure_threshold=5, recovery_timeout=30.0),
    )
    payload = {
        "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "source": "erp.db sync_outbox (read-only)",
        "limit": 50,
        "result": report.as_dict(),
        "note": "Dry run only. No event was marked delivered and no network call was made.",
    }
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("SCANNED", report.scanned, "PUBLISHED_DRY", report.published,
          "DUPLICATES", report.duplicate_keys_skipped,
          "BLOCKED", report.blocked_by_circuit, "FAILED", report.failed)
    print("REPORT", REPORT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
