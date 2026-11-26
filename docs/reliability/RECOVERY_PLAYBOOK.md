# Recovery Playbook

## Principles

- The authoritative database is `erp.db`. Never restore over it without a
  verified, recent backup and an explicit owner decision.
- Additive columns and new rows are preserved. No DROP TABLE, no reset.
- Any restore is a P0/P1 action requiring approval and a recorded evidence trail.

## Verified snapshots

See `BACKUP_VERIFICATION.md` for paths, sizes and SHA-256 hashes.

- `backups/pre_full_upgrade_20261121_161329.db` — before the feature batch.
- `backups/pre_v10_migration_20261122_122034.db` — before the additive v10
  attribution migration (created with SQLite online backup while apps ran).

## Safe recovery sequence (requires approval)

1. Stop or quiesce writers (desktop/phone test processes) to avoid split state.
2. Create a fresh consistent backup of the current DB with `conn.backup()` and
   record its SHA-256. Do not skip this even when the DB looks damaged.
3. Verify the chosen snapshot: `PRAGMA integrity_check` and SHA-256 match.
4. Restore to a **separate file** first (e.g. `erp_restore_test.db`) and run
   integrity and record-count checks there.
5. Only after those checks pass, swap the restore into place with the owner's
   approval, preserving the current file as evidence.
6. Rerun `ops/reliability_check.py` and `ops/final_regression.py`.
7. Record the outcome in the incident knowledge base and task ledger.

## Specific recovery cases

| Case | Action |
| --- | --- |
| Missing `issued_by` column on a v9 database | rerun additive v10 migration via `database._migrate()`; no data rewrite |
| `sync_outbox` pending backlog | preserve events; retry with bounded backoff; never truncate |
| Duplicate payment idempotency key | P0 — stop writes, preserve rows, escalate; do not auto-delete |
| Failed Cloudflare publish | keep last known good deployment; retry with fresh transient credentials |
| Stale APK manifest | rebuild artifacts after version decision; do not hand-edit hashes |
| OneDrive upload failure | retry idempotent upload; only mark VERIFIED after checksum match |

## Known unverified recoveries

Server restart, device restart during sync, rollback drill on a cloned DB,
and OneDrive restore have **not** been executed in this environment. They are
recorded as UNVERIFIED, not as passing tests.
