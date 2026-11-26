# Reliability Scorecard

Live snapshot: `docs/reliability/RELIABILITY_REPORT.json` (regenerate with
`ops/reliability_check.py`). This document defines the model; it does not
hardcode a score that could become stale.

## Model (100 points)

| Metric | Max | Measured by |
| --- | --- | --- |
| Availability | 25 | `/health` on local bases and current public URL |
| Data integrity | 25 | `PRAGMA integrity_check`, payment idempotency duplicates, record counts |
| Live sync | 20 | `sync_outbox` pending/failed/oldest |
| Recovery & tests | 15 | verified local snapshot hash, SQLite integrity, source compile gates |
| Security | 10 | env credential hygiene, token-file absence, permission gate |
| Learning | 5 | incident knowledge base and task ledger presence |

## Status bands

- 95–100: `VERIFIED_HEALTHY` (all critical checks passed)
- 85–94: `HEALTHY` / Stable (minor issues)
- 70–84: `WARNING`
- below 70: `CRITICAL`

Hard fail: a critical integrity or security finding caps the score at **69** and
forces `CRITICAL`, regardless of the arithmetic. No green status may be shown
while a critical check is unresolved.

Recovery points cover the **local** rollback snapshot and compile gates. An
unconfigured OneDrive link is reported as its own `UNKNOWN` check and listed in
`unverified`; it does not invalidate a hash-verified local snapshot. A restore
drill is still required before calling recovery fully proven.

## Each score must include

measurement window (`generated_at`), data sources (`health_checks[].evidence`),
failed checks (`ATTENTION` lines), passing checks, confidence (status of each
check), unverified metrics (`unverified` list), and a recommendation
(`agent_reports[].recommendations`).

## Reading this project's report

`UNKNOWN` means the check could not be evaluated here (for example, no physical
device or no OneDrive token). It is not a pass. `BLOCKED` items are listed
separately. The score is an evidence snapshot, not a guarantee of zero failures
or of future behaviour.
