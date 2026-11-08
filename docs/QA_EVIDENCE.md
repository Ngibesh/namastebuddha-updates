# QA Evidence — 2026-11-08

## Environment

- Project: `D:\NamasteBuddhaERP`
- Desktop: Windows, Python 3.12, Tkinter.
- Local service: FastAPI on a temporary isolated database.
- Android SDK: platform 34, build-tools 34.0.0.
- Device: `R9ZW2049R7L`, authorization state `unauthorized`.

## Scrollbars

- Main content area now uses a scrollable canvas with scrollbar and mouse-wheel support.
- Dashboard screenshot verifies sidebar and main content rendering.
- GUI smoke with isolated data dir: PASS.

## Admission form scroll/zoom verification

- Outer scrollregion grows with the rendered form.
- Vertical mouse-wheel scrolling changes `yview`.
- Fit-width, 50%, 75%, 100%, 125%, and 150% zoom modes work.
- Full-size mode is 1276x1754.
- Admission QR save/render test still passes.

## QR, search, and receipt checks

- LAN IP auto-resolution: `receipt_base_url` maps loopback to the PC LAN address.
- `/receipts/{token}/download.png` returns `Content-Disposition: attachment`.
- Searchable student picker finds same-name students and shows admission number and phone.
- Billing double-click resolves to the linked posted payment receipt; Payments double-click opens the receipt.

## Self-close hardening

- Replaced one-file packaging with a stable onedir desktop build.
- Removed stale one-file EXE that could be launched by accident.
- Removed hidden quit shortcut.
- Added normal-exit marker and keep-alive relaunch.
- Forced-kill test: process terminated, keeper relaunched it, and the app returned to the login/dashboard window.

## 2026-11-08 production hardening pass

- Auto-close hardening: removed Ctrl+Q quit shortcut, added clean window-close handling, and restart-if-unexpected-exit logic.
- Data consolidation: database, receipts, admission forms, backups, cloud tokens, and reports now live in the project/data folder.
- Admission form: changed to full-size display (`SCALE = 1.0`) with scroll.
- Admission QR: post-save QR generation, token storage, `/admissions/{token}` verification page, and QR paste into rendered output verified.
- Settings: admin password change GUI verified.
- GUI smoke with isolated project data dir: PASS.
- API idempotency with isolated project data dir: PASS.
- EXE smoke with isolated data dir: PASS, exit 0.
- EXE first-run screenshot: PASS.

## Functional evidence

| Test | Result |
|---|---|
| Compile all Python modules | PASS |
| GUI smoke: 24 module pages, 11 forms, settings, dashboard screenshot | PASS, 36/36 |
| Login security: unauthenticated navigation, wrong password, correct login, legacy hash upgrade, forced change, lockout | PASS |
| User management: add user, bcrypt, role, must-change | PASS |
| Reports: 15 HTML and 15 CSV, receipt preview, invoice print, search, light theme | PASS |
| API: unauthenticated dashboard, login, dashboard, student, course, enrollment, payment, duplicate idempotency, events | PASS |
| Receipt service: health, page, PNG, PDF, invalid token 404 | PASS |
| Backup/restore: backup validation, mutation, restore, integrity `ok` | PASS |
| Cloud folder backup: backup, list, validate, restore | PASS |
| EXE `--smoke-test` in temp APPDATA | PASS, exit 0 |
| APK badging | Label `Namaste Buddha` |

## UI/UX evidence

- Dark dashboard screenshot verified.
- First-run screen verified with official logo and no prefilled credentials.
- Light theme was toggled programmatically and rendered without exception.
- Dashboard charts render with populated test data.
- Sidebar actions are reachable in screenshot.
- Full cross-resolution, screen-reader, and Android device matrix: NOT TESTED.

## Security evidence

Verified:

- Missing API token returns 401.
- Mobile bearer login works.
- Password lockout and forced change work.
- Legacy hash upgrades to bcrypt.
- User creation stores bcrypt.
- Receipt token invalid lookup returns 404.

Not verified:

- OWASP ZAP scan.
- Full RBAC permission matrix.
- Android Keystore token encryption.
- Production signing.
- Live Google Drive authorization.

## Performance evidence

Verified:

- API functional flow completes quickly on a small synthetic database.
- EXE launches to first-run/login in the test environment.
- Reports generate for all 15 types.

Not verified:

- 10,000-record load.
- k6/JMeter concurrency.
- Slow-network/loss profiles.
- Memory profiling.

## Beta/UAT evidence

- Internal QA evidence exists.
- Stakeholder UAT: NOT TESTED.
- Telemetry: NOT IMPLEMENTED.
- Production sign-off: BLOCKED.
