# Database Migrations

## Current schema

The migration system versions the database in `app_meta.schema_version`. The current schema is version 4.

## Safe migration behavior

- `init_db()` creates missing tables with `CREATE TABLE IF NOT EXISTS`.
- Existing user accounts are not reset.
- The existing administrator is preserved.
- Existing student records are preserved.
- Duplicate courses are merged using references, then a case-insensitive unique index prevents future duplicates.
- Missing columns are added only when absent.
- `PRAGMA optimize` runs after migration.
- Foreign keys remain enabled by the application connection.

## New tables

- `expense_categories`
- `admission_forms`
- `receipts`
- `sync_outbox`
- `app_meta`
- `api_sessions`
- v4 adds `admission_forms.token` for admission-form QR verification

## Course de-duplication

The isolated live-database test verified:

- Before migration: 108 course rows, including duplicates.
- After migration: 12 unique courses.
- Unique index present.
- Administrator preserved.
- `integrity_check`: `ok`.

## Rollback

Use the verified backup in `D:\NamasteBuddhaERP_Backups\20261108_001218`. Restore the source and database from that directory only after validating the backup with the application's normal restore path. See `docs/ROLLBACK.md`.
