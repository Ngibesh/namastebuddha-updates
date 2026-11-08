# Final Status Report

## Original project location

```text
D:\NamasteBuddhaERP
```

The old audited path no longer exists. `D:\NamasteBuddhaERP` is the authoritative working copy.

## Visible branding

**IMPLEMENTED**

- The visible software name is exactly **Namaste Buddha**.
- No ERP suffix and no version number are shown in the desktop UI, window title, splash, login, first-run screen, receipts, reports, Android header, or Android manifest label.
- Internal storage directory and database filenames remain unchanged for compatibility and are not presented as branding.

## New architecture

**IMPLEMENTED / TESTED LOCALLY**

- Desktop Tkinter app backed by SQLite.
- Unified Decimal ledger and transactional payments.
- Local FastAPI receipt, admission-QR, and mobile API service.
- Authenticated API sessions.
- Android native Java app using the same accounts and API.
- Local sync via polling events and an Android offline create queue.
- Google Drive is treated as a backup destination, not the live database.
- Storage accounts, allocation strategies, thresholds, Drive jobs, upload verification, and retry statuses are implemented.

## Files modified or added

Modified:

- `main.py`
- `database.py`
- `translations.py`
- `lang/en.json`
- `lang/np.json`
- `build.bat`
- `installer.nsi`

Added:

- `money.py`
- `ledger.py`
- `receipts.py`
- `admission_form.py`
- `server.py`
- `cloud_backup.py`
- `NamasteBuddha.spec`
- `namaste.ico`
- `README.md`
- `docs/*`
- `android/*`

## Database migrations

**IMPLEMENTED / TESTED**

- Schema version 4.
- Preserves administrator and student records.
- Merges duplicate courses to a unique set.
- Adds expense categories, admission forms, receipts, sync outbox, app metadata, and API session tables.
- Adds indexes and constraints.
- Migration was tested on an isolated copy of the live database.

## Modules repaired

**IMPLEMENTED / TESTED**

All desktop areas were exercised:

- Login and authentication.
- Dashboard.
- Admission and Students.
- Courses and Course Enrollments.
- Attendance.
- Payments and Billing.
- Revenue, Expenses, and Profit.
- Instructors and Vehicles.
- Inventory and Employees.
- Scheduling.
- License tests and Certificates.
- Accounting, Reports, Search, Settings, Backup/Restore, User Management, and About.
- Digital Admission Form.

## Implemented features

- Secure first-run administrator setup.
- bcrypt/PBKDF2 authentication with lockout and forced password change.
- User add/reset/disable management.
- Decimal ledger with idempotent payments, credit, billing updates, and reversal.
- Branded receipt PNG/PDF and QR verification service.
- Original admission-form image with digital overlays, full-page scroll/zoom UI, photo, save, export, print, and post-save QR generation.
- Admission-form QR token endpoint for verification.
- Premium black dark theme for desktop and Android.
- QR URLs auto-resolve to the PC LAN address and download the receipt image as an attachment.
- Searchable student picker in Billing and Payments with admission number and phone for duplicates.
- Double-click in Billing/Payments opens the related receipt.
- Non-quitting keyboard behavior and clean window close handling.
- Scrollable main content area with scrollbar and mouse-wheel support in every section.
- Onedir stable desktop build and keep-alive relaunch for unexpected termination.
- Normal-exit marker so intentional closes are not restarted.
- Heartbeat setting updated while the app is running.
- Database and local data files consolidated in the project/data folder.
- Expense categories and receipt attachments.
- 15 reports in HTML and CSV.
- Light/dark premium themes in English and Nepali.
- Verified local backup and restore.
- Automatic daily backup.
- Cloud-folder backup.
- Google Drive OAuth backup client.
- Authenticated mobile API.
- Native Android app with dashboard, students, admission, payments, receipts, courses, enrollments, records, settings, offline queue, and theme toggle.
- Desktop and Android builds.

## Google accounts

**BLOCKED / NOT CONNECTED**

- No Google account credentials, OAuth client JSON, refresh token, or account consent were supplied in this environment.
- The intended primary administrator email `ngibeshlamamoktan@gmail.com` is stored as a configurable setting; it does not by itself grant ERP privileges.
- The desktop app verifies Google OIDC identity before treating an account as connected.
- The main administrator Drive identity can be configured later; it is not hardcoded.
- No Google storage quota can be reported until an account is connected.
- Sub-account token storage and per-account quota reporting are implemented in `cloud_backup.py`, but live multi-account quotas were not tested.
- A Google file is labelled BACKED UP only after upload, download, and SHA-256 verification.

## Storage and backup

- Local verified backup: **IMPLEMENTED / TESTED**.
- Cloud folder backup: **IMPLEMENTED / TESTED**.
- Google Drive API upload: **IMPLEMENTED / UNTESTED** because no credentials were available.
- Drive backup folders and resumable upload are implemented in the client code; no live Drive folder or quota result is claimed.

## Synchronization and offline behavior

- Local API and Android synchronization: **IMPLEMENTED / TESTED LOCALLY**.
- Database triggers now capture student, course, enrollment, billing, expense, instructor, employee, vehicle, scheduling, attendance, license test, certificate, inventory, and notification changes into the durable sync outbox.
- Android polls `/api/events` every 10 seconds while the dashboard is open.
- Android student and payment creates are queued offline and synchronized later.
- Payment retries use idempotency keys, so a duplicate submit does not create a duplicate payment.
- Local desktop/API record identity was compared in the cross-device semantics test.
- Real Android disconnect/reconnect/conflict testing remains **NOT TESTED**.
- Public internet central backend and WebSocket realtime streaming: **BLOCKED / NOT DEPLOYED**.

## Receipt and QR results

**IMPLEMENTED / TESTED**

- Tokenized receipt pages work locally.
- PNG and PDF downloads work.
- An unknown token returns 404.
- Printed QR URLs can be changed to a LAN address or public HTTPS base URL.
- Public HTTPS exposure remains **BLOCKED** until hosting/domain/TLS are provided.

## Builds

| Artifact | Result |
|---|---|
| `D:\NamasteBuddhaERP\dist\NamasteBuddha\NamasteBuddha.exe` | **IMPLEMENTED / TESTED**; 18,810,247 bytes (onedir build) |
| `D:\NamasteBuddhaERP\android\NamasteBuddha.apk` | **IMPLEMENTED / SIGNATURE VERIFIED**; 373,298 bytes |
| `D:\NamasteBuddhaERP\Namaste Install.zip` | **IMPLEMENTED / INSTALL AND UNINSTALL TESTED**; NSIS `.exe` installer remains **BLOCKED** because `makensis.exe` is not installed |
| `D:\NamasteBuddhaERP\Namaste Install.apk` | **IMPLEMENTED / SIGNATURE VERIFIED**; same APK as `android\NamasteBuddha.apk` |
| Desktop shortcut | **IMPLEMENTED**; `Namaste Buddha.lnk` now points to the new EXE and icon |
| Production signing | **BLOCKED**; no organization release key supplied |

## Website audit

**IMPLEMENTED / LIMITATION REPORTED**

- `https://merodriving.com/` was inspected through HTTP and its public assets.
- The site is a MeroDriving single-page app.
- No verified relationship to Namaste Buddha Motor Driving Center was found.
- No MeroDriving content should be treated as company content without authorization.

## Security findings

Fixed:

- Administrator reset on startup.
- Prefilled credentials.
- Shortcut and navigation authentication bypass.
- Forced password-change bypass.
- Legacy password hash upgrade.
- Duplicate course seeding.
- Nepali JSON syntax.
- Broken backup path.
- Financial float calculations.
- Predictable or unauthenticated receipt access.

Remaining hardening:

- Android token storage is not Keystore-encrypted.
- LAN receipt service requires firewall and network trust.
- Google OAuth token protection should be upgraded before production rollout.
- Release signing keys are not available.

## Performance measurements

- Desktop EXE smoke test: passed.
- Desktop first-run launch: verified by screenshot.
- Android APK signature verification: passed with v2 and v3 schemes.
- Android SDK platform 34, build-tools 34.0.0, and platform-tools were installed during the build.
- No invented performance benchmarks are claimed.

## Test results

| Suite | Result |
|---|---|
| Compile checks | Pass |
| Migration on isolated live copy | Pass |
| Ledger and idempotency | Pass |
| Receipt service | Pass |
| Mobile API | Pass |
| Login/security | Pass |
| User management | Pass |
| Reports, receipt preview, invoice print, search, themes | Pass |
| GUI smoke | 36 passes, 0 failures |
| Backup and restore | Pass |
| Cloud folder backup | Pass |
| EXE smoke and first-run | Pass |
| Android APK build and signature | Pass |
| Android real-device install | Not tested; device unauthorized |
| Live Google Drive | Not tested; no credentials |
| Public HTTPS deployment | Not tested; no hosting/TLS |
| NSIS installer | Not tested; compiler unavailable |

## Remaining defects and blockers

- Real-device Android installation requires an authorized device.
- Google Drive requires OAuth client credentials and user consent.
- Public receipt sharing requires hosting and TLS.
- NSIS installer requires `makensis.exe`.
- Production signing requires organization release keys.
- The earlier APK and EXE remain debug/candidate assets until the production gate in `docs/DEPLOYMENT.md` is completed.

## Rollback

Use the verified backup:

```text
D:\NamasteBuddhaERP_Backups\20261108_001218
```

See `docs/ROLLBACK.md`.
