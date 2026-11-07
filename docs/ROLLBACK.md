# Rollback

## Verified backup

```text
D:\NamasteBuddhaERP_Backups\20261108_001218
```

The backup includes:

- Original source.
- WAL-safe SQLite backup.
- Database schema and row counts.
- SHA-256 hashes.
- Manifest.
- The original production EXE and installer hashes.
- Rollback instructions.

## Rollback procedure

1. Stop the desktop app.
2. Keep a copy of the current app directory and database.
3. Open the verified backup directory.
4. Restore `D:\NamasteBuddhaERP` from the source copy.
5. Restore the SQLite backup to the project data folder as `erp.db`.
6. Confirm `PRAGMA integrity_check` returns `ok`.
7. Launch the original application and sign in.

## Application restore

The upgraded app's Backup/Restore module validates a selected SQLite backup before restoring it. It also creates a pre-restore backup and rolls back if the restored database fails validation.

## Candidate assets

Original production assets were preserved outside the new candidate outputs:

- Original EXE SHA-256: `11B8858367F154389DBBA890C92D4B298B9BB7D6E02F2B51E9F9FAE074B9FFF1`
- Original installer SHA-256: `D962164346C969DE51EE9BC18E0BCA5B521AF1485D66058D44D4AE66A73B4949`
