# Project State

## Authoritative source

```text
D:\NamasteBuddhaERP
```

The old audited path no longer exists. `D:\NamasteBuddhaERP` is the authoritative working copy.

## Verified backup

```text
D:\NamasteBuddhaERP_Backups\20261108_001218
```

The backup contains the original source, a WAL-safe SQLite backup, schema, row counts, hashes, manifest, and rollback instructions. `PRAGMA integrity_check` returned `ok`.

## Candidate builds

| Artifact | Location | Size | Status |
|---|---|---:|---|
| Desktop executable | `D:\NamasteBuddhaERP\dist\NamasteBuddha\NamasteBuddha.exe` | 18,810,247 bytes | Onedir build; smoke and 120-second GUI run tested |
| Android APK | `D:\NamasteBuddhaERP\android\NamasteBuddha.apk` | 373,298 bytes | Built and signature verified; device install untested |
| Desktop shortcut | Desktop `Namaste Buddha.lnk` | Points to new EXE and icon | Updated |

The original production EXE and installer were preserved in the verified backup and were not overwritten.

## Live database

The migration was tested against a copy of the live database. The copy verified as schema version 4, preserved the administrator, merged 108 duplicate course rows into 12 unique courses, and preserved integrity. The live database and related local files were consolidated into the project/data folder after a verified backup.
