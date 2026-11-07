# Test Results

All destructive tests used isolated temporary databases. No real student record was deleted or reset.

## Multi-account/storage and sync addendum — 2026-11-08

- Schema v5 migration on isolated copy: PASS, 45 sync triggers, integrity `ok`.
- Storage allocation and Drive job queue with no connected account: PASS, job safely `RETRY_SCHEDULED`.
- Storage Manager window opens in GUI smoke: PASS.
- Install package copy to `C:\Namaste Buddha\NamasteBuddha`: PASS.
- Uninstall app files while preserving data: PASS.

## QA verification — 2026-11-08

A six-pillar QA pass was executed and recorded in `docs/QA_PLAN.md` and `docs/QA_EVIDENCE.md`.

- GUI smoke: PASS, 36/36.
- API login, authorization, student, enrollment, payment, duplicate idempotency, and events: PASS.
- Receipt page, image, PDF, and invalid-token 404: PASS.
- Login lockout, legacy hash upgrade, forced change, and user management: PASS.
- Backup/restore and cloud-folder restore: PASS.
- EXE smoke: PASS.
- APK badging: label `Namaste Buddha`.
- Load/stress testing: NOT TESTED.
- Real-device Android install: NOT TESTED because the device is unauthorized.
- Live Google Drive and public HTTPS deployment: BLOCKED.
- Project data consolidation: database, receipts, admission forms, backups, cloud tokens, and reports now live in the project/data folder.
- Admission QR: post-save QR file/token and `/admissions/{token}` page verified.
- Admin password-change GUI: PASS.
- EXE GUI stayed open in the post-rebuild smoke run.

## Passing suites

| Suite | Result |
|---|---|
| Python compile check for `main.py`, `database.py`, `server.py`, `cloud_backup.py`, ledger, money, receipts, admission form, translations | Pass |
| Migration test on isolated live-database copy | Pass |
| Ledger test: full payment, partial payment, overpayment credit, idempotency, billing consistency | Pass |
| Receipt service test: token URL, HTML page, PNG download, PDF download, invalid token 404 | Pass |
| Mobile API test: login, dashboard, student create, course list, enrollment create, payment create, duplicate payment, events | Pass |
| Backup test | Pass |
| Restore test | Pass |
| Cloud folder backup test | Pass |
| Login test: wrong password, lockout, legacy SHA-256 upgrade, forced change, unauthenticated navigation blocked | Pass |
| User management test: add user, bcrypt hash, password verification, must-change flag | Pass |
| Reports test: 15 HTML reports and 15 CSV reports, receipt preview, invoice print, search, light theme | Pass |
| GUI smoke test: 24 pages, 11 forms, settings, screenshot | Pass, 36/36 |
| EXE `--smoke-test` in temporary APPDATA | Pass |
| EXE first-run screenshot | Pass |
| Android APK build and `apksigner verify` | Pass |

## Screenshot

The desktop dashboard screenshot is saved at:

```text
C:\Users\hp\AppData\Local\Temp\opencode\audit\upgraded-dashboard.png
```

The EXE first-run screenshot is saved at:

```text
C:\Users\hp\AppData\Local\Temp\opencode\audit\exe-first-run.png
```

## Not tested

- Real-device Android installation: the attached device reported `unauthorized`.
- Live Google Drive authorization: no OAuth client credentials or account consent were available.
- Public HTTPS receipt deployment: no hosting, domain, or TLS configuration was available.
- NSIS installer compilation: NSIS compiler was not installed.
- Production signing: no organization release key was available.
