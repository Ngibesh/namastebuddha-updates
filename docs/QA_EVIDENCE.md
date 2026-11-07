# QA Evidence — 2026-11-08

## Environment

- Project: `D:\NamasteBuddhaERP`
- Desktop: Windows, Python 3.12, Tkinter.
- Local service: FastAPI on a temporary isolated database.
- Android SDK: platform 34, build-tools 34.0.0.
- Device: `R9ZW2049R7L`, authorization state `unauthorized`.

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
