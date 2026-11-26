# Incident Runbook

## Severity

| Level | Examples | Response |
| --- | --- | --- |
| P0 | confirmed data loss, DB corruption, auth breach, duplicate payment, production down | immediate escalation; preserve evidence; stop unsafe automation; human-approved recovery |
| P1 | severe sync delay, financial module down, major API failure, many devices offline | diagnose, bounded retry, recover dependency, escalate if unresolved |
| P2 | partial failure, one device affected, noncritical degradation | repair, verify, record |
| P3 | minor UI issue, slow response | queue corrective work, monitor |

Hard-fail triggers (cannot be scored healthy): lost confirmed payment, broken
authentication, unrecoverable DB corruption, duplicate payment creation,
unverified recovery.

## Detection

Run the read-only collector:

```
& 'D:\NamasteBuddhaERP\apk\devtools\python\python.exe' 'D:\NamasteBuddhaERP\ops\reliability_check.py'
```

It prints `RELIABILITY_SCORE`, `CHECKS`, `CRITICAL` and any `ATTENTION` lines,
and writes `docs/reliability/RELIABILITY_REPORT.json`. It never writes to the
database or deployments.

## Response steps

1. **Preserve evidence** — copy the report and relevant logs; do not clear them.
2. **Classify** severity using the table above.
3. **Protect data** — if writes are unsafe, apply the circuit breaker
   (`reliability.CircuitBreaker`) at the call site; never delete queued records.
4. **Diagnose** — use the named check (e.g. `db:integrity_check`,
   `sync:outbox`, `integrity:payment_idempotency`) and its evidence strings.
5. **Plan** — define success criteria and rollback before changing anything.
6. **Repair** — only allowlisted reversible actions (see `AGENT_ROLES.md`).
7. **Verify** — rerun the collector plus `ops/final_regression.py`; require
   named evidence before changing a task to `VERIFIED`.
8. **Record** — append a sanitized entry to `.opencode/memory/incident_knowledge.jsonl`
   via `reliability.IncidentStore` (secrets are stripped automatically).
9. **Learn** — update thresholds/runbooks only after verification.

## Escalation contacts / owner decisions

Release version/build number and any production deployment require the owner's
decision. Credentials must be supplied transiently as environment variables
and removed after use; never paste them into files, logs, source or the APK.
