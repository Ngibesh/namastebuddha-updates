# Cloud Sync Architecture

The central synchronization layer is the authenticated local service (`server.py`). It exposes receipts, admission verification, dashboard, students, courses, enrollments, payments, events, and generic record endpoints. Google Drive is a file storage and backup layer, not a live relational database.

Flow:

1. Desktop commits a local SQLite transaction.
2. Triggers or the ledger insert a durable `sync_outbox` event.
3. Clients poll `/api/events` or use the API directly.
4. The server applies or returns records.
5. Drive jobs can upload documents/snapshots and are verified by SHA-256.

This keeps transactional consistency in the database while mirroring files to Drive.
