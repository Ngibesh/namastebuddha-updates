# Master Plan

## Objective

Upgrade the existing Namaste Buddha desktop application into a reliable, secure, offline-first system with:

- Digitized admission form using the original admission image.
- Branded receipts with QR verification.
- Verified local backup and restore.
- Cloud folder backup and optional Google Drive backup.
- Local/mobile API and Android app.
- Premium light and dark interfaces in English and Nepali.

## Execution loop used

PLANNER → WORKERS/AGENTS → EXECUTE → VERIFY → CRITIQUE → CORRECT → LEARN/SAVE → RE-PLAN

The implementation used focused workers for database, finance, desktop GUI, receipts, admission form, server, mobile API, Android build, testing, and independent audit. `main.py` and `database.py` were integrated by the principal architect.

## Priority outcome

- P0: authentication, database safety, branding, enrollment access, backup/restore, financial ledger, and EXE verification were completed.
- P1: all desktop modules were exercised; reports, search, certificates, attendance, scheduling, accounting, expenses, and user management were repaired or completed.
- P2: local receipt service, mobile API, Android APK, cloud folder backup, and Google Drive OAuth code were implemented.
- P3: public HTTPS deployment, live Google Drive authorization, real-device Android installation testing, and production signing remain blocked by credentials, device authorization, hosting, or release keys.

## Acceptance criteria

- Visible name is exactly `Namaste Buddha`; no ERP suffix or version number appears in the app UI.
- Existing student records and administrator credentials are preserved.
- Payments update enrollments, billing, dashboard, revenue, profit, and reports consistently.
- Receipt QR tokens resolve to receipt pages, images, and PDFs.
- Backup and restore are verified on copied databases before live use.
- Android APK compiles and verifies with `apksigner`.
- Final status distinguishes IMPLEMENTED, TESTED, DEPLOYED, BLOCKED, and NOT IMPLEMENTED.
