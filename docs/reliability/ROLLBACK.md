# Rollback Guide

Rollback is an approval-gated P0/P1 operation. It is reversible only if the
current state is first preserved.

## Database rollback

1. Quiesce writers (desktop and phone test processes).
2. Create a consistent online backup of the current `erp.db` using
   `sqlite3.Connection.backup()` and record its SHA-256.
3. Choose a verified snapshot from `BACKUP_VERIFICATION.md`.
4. Restore into a separate file, verify `PRAGMA integrity_check` and record
   counts, then swap with owner approval.
5. Re-run `ops/reliability_check.py` and `ops/final_regression.py`.
6. Record the event in the incident knowledge base and task ledger.

Never drop tables, reset the database, or delete records to roll back.

## Schema-rollback note

The v10 migration only **adds** nullable `issued_by` columns. Older application
code that does not reference them remains compatible, so a code rollback does
not require removing the columns. Do not reverse the migration by dropping
columns while newer clients may be writing to them.

## Deployment rollback

- Cloudflare Pages: keep the last known good deployment id and re-publish it
  with fresh transient credentials. Current stale deployment id in earlier
  evidence: `6a37d153-7333-4cfc-ac1b-6dc353c57268` (`v31/13.18`) — restore only
  if the owner confirms that state is acceptable.
- APK: keep the previous signed APK and its hash; restore the update manifest
  together with the matching artifact so clients do not see a hash mismatch.

## Verification after any rollback

A rollback is `VERIFIED` only with: snapshot hash match, integrity `ok`,
record counts consistent with the chosen snapshot, regression test output, and
a named reliability report. Otherwise it stays `UNVERIFIED`.
