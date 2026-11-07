# Architecture

## Current implementation

```text
Desktop application
    |
    | local services and database access
    |
Local SQLite database in the project/data folder (`erp.db`), with receipts, admission forms, backups, cloud tokens, and reports in the same data area
    |
    | transactional payment ledger and sync outbox
    |
FastAPI local service
    |-- receipt verification pages, PNG, and PDF downloads
    |-- authenticated mobile API
    |-- student, enrollment, payment, dashboard, records, and event endpoints
    |
Android app
    |-- signs in with the same user accounts
    |-- polls events for dashboard changes
    |-- creates students and payments online or queues them offline
    |-- downloads receipt images and PDFs
```

Google Drive is a backup destination, not the live database. The Drive client in `cloud_backup.py` uploads verified SQLite backups after the user supplies their own OAuth client JSON and authorizes an account.

## Data and financial flow

- `database.py` owns schema, migrations, authentication, settings, backups, and restore.
- `ledger.py` records payments atomically and updates enrollments/billing.
- `money.py` uses `Decimal` arithmetic.
- `receipts.py` renders branded PNG/PDF receipts and creates unguessable tokens.
- `server.py` serves receipts and the authenticated API.
- `main.py` is the desktop interface.
- `android/` contains the native Android application and build script.

## Sync model

The local service is the integration point for desktop and Android. The Android app polls `/api/events` for recent payment and audit changes. Student and payment creates can be queued while offline and submitted later; payment submissions include idempotency keys. The desktop dashboard and API totals read the same SQLite database.

A public, multi-location centralized backend with WebSocket realtime streaming was not deployed. That remains a hosting deployment task.
