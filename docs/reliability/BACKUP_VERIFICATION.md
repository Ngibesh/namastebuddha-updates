# Backup Verification

All hashes are SHA-256, computed with `Get-FileHash` or an equivalent stdlib
reader. A backup is trusted only when the hash matches **and**
`PRAGMA integrity_check = ok`.

## Verified snapshots

| Snapshot | Size (bytes) | SHA-256 | Integrity | Purpose |
| --- | ---: | --- | --- | --- |
| `backups/pre_full_upgrade_20261121_161329.db` | 32,673,792 | `DEDC2D2981A32AC2B0DB818D10F5F7348538F6CB0A966639A6C27B328A4C9B09` | previously verified | Pre-feature rollback point |
| `backups/pre_v10_migration_20261122_122034.db` | 34,308,096 | `6D5863BFD7F77ACBF6A6E0CFCB31B82FE5B8ADB7A44451D0FD9B1DBDE3E17BD0` | `ok` | Consistent online backup taken immediately before the additive v10 migration |

The pre-v10 snapshot was created with `sqlite3.Connection.backup()` while the
desktop and phone test processes held connections, so it is a consistent copy
rather than a raw file copy of a WAL-mode database.

## Migration verification

| Check | Before | After |
| --- | --- | --- |
| `schema_version` | 9 | 10 |
| Tables missing `issued_by` | 12 | 0 |
| `PRAGMA integrity_check` | `ok` | `ok` |

Affected tables: courses, daily_attendance, expenses, incomes, inquiries,
assets, services, inventory, scheduling, license_tests, vehicles,
staff_attendance. No rows were deleted or rewritten by the v10 migration.

## Not yet verified

- OneDrive remote upload/restore (no credentials in this environment).
- Restore drill into a separate file from either snapshot.
- Automatic scheduled backup job.

## Verification commands

```
Get-FileHash -Algorithm SHA256 -LiteralPath 'D:\NamasteBuddhaERP\backups\pre_full_upgrade_20261121_161329.db'
Get-FileHash -Algorithm SHA256 -LiteralPath 'D:\NamasteBuddhaERP\backups\pre_v10_migration_20261122_122034.db'
```
