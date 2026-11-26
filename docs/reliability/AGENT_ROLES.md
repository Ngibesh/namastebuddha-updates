# Agent Roles and Control Gates

The "swarm" is a set of **deterministic, advisory roles** implemented in
`reliability.py` (`AgentRegistry`, `AgentReport`, `HealthCheck`). It is not an
autonomous production writer.

## Roles

| ID | Role | Responsibility | Source |
| --- | --- | --- | --- |
| `guardian` | Guardian | health, latency, stale heartbeats | `ops/reliability_check.py` `endpoint_checks()` |
| `pipeline` | Pipeline | API, DNS/TLS through public URL, DB connectivity | same |
| `live_sync` | Live Sync | outbox pending/failed, deduplication targets | `database_checks()` |
| `mobile` | Mobile | Android/iOS/web client health | no device evidence → UNKNOWN |
| `security` | Security | env credential hygiene, permission gate | `security_checks()` |
| `repair_qa` | Repair & QA | compile gates, regression tests | `source_checks()`, `ops/final_regression.py` |
| `backup` | Backup | snapshot hash, SQLite integrity, OneDrive link | `backup_checks()`, `security_checks()` |
| `learning` | Learning | incident KB and task ledger presence | `learning_checks()` |

Specialist views (Planner, API Watchdog, Database Sentinel, Sync Coordinator,
Android Keeper, iOS Keeper, Web Keeper, OneDrive Bridge, Security Watch, Repair
Worker, QA Critic, Meta-Learning Agent) map onto these eight roles; they do not
add separate write permissions.

## Modes

`OBSERVE -> DIAGNOSE -> PLAN -> SAFE_REPAIR -> VERIFY -> ESCALATE -> LEARN`

Agents may move automatically among OBSERVE, DIAGNOSE, PLAN and VERIFY.

## Approval gate

Automatic and allowed without human approval:

- read-only checks and report generation;
- retry of idempotent jobs with bounded backoff;
- creating diagnostic reports and verified backups;
- additive, reversible schema columns applied through `database.py`.

Requires explicit owner/operator approval:

- destructive migrations, deletes, balance/payment rewrites;
- access-control changes, disabling security protections;
- production code deployment, DNS/certificate/routing changes;
- rollback to an older database snapshot;
- publishing artifacts with credentials.

The orchestrator does not accept an agent's success message as proof. A task
is `VERIFIED` only with named evidence (hash, test log, command output).
`UNVERIFIED`, `BLOCKED`, `FAILED` are first-class states.

## Heartbeats

Heartbeats are recorded via `AgentRegistry.heartbeat()` and stale after 90 s by
default. In production they must be persisted durably, not held only in RAM.
