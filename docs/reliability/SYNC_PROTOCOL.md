# Live Sync Protocol — current state and target

## Target design

```
Client mutation (event_id + idempotency_key)
   -> LOCAL_PENDING in device outbox
   -> SENDING over authenticated HTTPS
   -> server validates permissions and commits to erp.db
   -> SERVER_COMMITTED + outbox event in same transaction
   -> dispatcher publishes safe notification (identifiers only)
   -> DELIVERED / ACKNOWLEDGED by each device
   -> reconciliation by cursor on reconnect
```

Only the authoritative database commit confirms a business record is saved.
An optimistic UI update is never treated as confirmation.

## Event states

`LOCAL_PENDING`, `SENDING`, `SERVER_COMMITTED`, `DELIVERED`, `ACKNOWLEDGED`,
`RETRYING`, `CONFLICT`, `FAILED`, `NEEDS_REVIEW`.

## Event fields

`id`, `type`, `entity_type`, `entity_id`, `schema_version`, `device_id`,
`idempotency_key`, `created_at`, `updated_at`, `retry_count`, `status`, and a
minimal `payload`. `reliability.SyncEvent.safe_notification()` strips the
payload for delivery.

## Retry

Exponential backoff with bounded jitter: 1s, 2s, 4s, 8s, 16s, capped, with a
retry budget. `reliability.RetryPolicy` implements the delays;
`CircuitBreaker` (CLOSED / OPEN / HALF_OPEN) prevents retry storms.

- Transient network failure: keep the event, retry, resume on reconnect.
- Authentication failure: pause syncing, request valid auth, keep local data.
- Conflict: never blindly overwrite; preserve both versions; escalate financial
  and sensitive conflicts.
- Permanently invalid record: stop retrying, preserve the data, mark
  `NEEDS_REVIEW`, notify admin; no infinite loop.

## Current implementation status

| Part | Status | Evidence |
| --- | --- | --- |
| `sync_outbox` durable table with `idempotency_key UNIQUE` | VERIFIED (schema) | `database.py` / live DB |
| `server.py` writes events on snapshot shipping | VERIFIED (source) | `sync_outbox SET synced=1` path |
| `/api/rt/events`, `/api/events` | VERIFIED (source) | routes present |
| `SyncEvent` / `RetryPolicy` / `CircuitBreaker` primitives | VERIFIED (unit) | `ops/test_reliability.py` |
| Durable device-side queue with ack/cursor | UNVERIFIED / TARGET | shell only |
| WebSocket/SSE dispatcher with per-device cursor | UNVERIFIED / TARGET | not production-wired |
| Seconds-level delivery on any Wi-Fi/data | UNVERIFIED | target, not guarantee |

Current report shows a non-zero `sync_outbox` pending count. Events are
preserved; the collector reports this as WARNING rather than deleting them.

`sync_worker.py` implements a **dry-run** delivery skeleton: deduplication by
idempotency key, bounded exponential retry, circuit breaking and identifier-only
notifications. `ops/sync_dry_run.py` runs it against the first 50 pending rows
and writes `SYNC_DRY_RUN.json`; it makes no database writes and no network calls.
It is verification scaffolding, not a production dispatcher.

Diagnosis from `outbox_diagnosis` in `RELIABILITY_REPORT.json`: all pending rows
are `billing` / `update`, with 0 attempts and no recorded errors, created in a
roughly 30-minute window on 2026-11-21. This pattern is consistent with a bulk
import that queued events but had no dispatcher consuming them — it is not
evidence of delivery failure. No event was replayed, dismissed, or marked
synced; that requires an owner decision after confirming the affected records
were shipped.

## Module propagation target

- New student -> student list, search suggestions, course enrolment, packages,
  dashboard, fees, attendance, reports.
- Payment/bill/receipt -> payment history, balance, receipts, invoice status,
  debtors, income, charts, dashboard, both clients.
- Attendance -> register, student profile, analytics, course stats, reports.

No separate inconsistent copies per module; clients refetch authorized data.
