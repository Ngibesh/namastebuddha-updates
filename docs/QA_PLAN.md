# QA Plan — Namaste Buddha

## Scope

This QA plan covers the actual implementation:

- Desktop app: Python/Tkinter on Windows, packaged as `NamasteBuddha.exe`.
- Database: local SQLite in the project/data folder (`erp.db`), with receipts, admission forms, backups, and cloud tokens in the same data area.
- Local service: FastAPI receipt and mobile API.
- Android app: native Java Android app in `android/`.
- Receipt web page: small HTML page served by FastAPI.

Cross-browser testing applies only to the receipt web page. There is no iOS app, React app, Flutter app, Node backend, Firebase, or GraphQL.

## Entry criteria

- [ ] Candidate EXE builds with `python -m PyInstaller NamasteBuddha.spec --clean --noconfirm`.
- [ ] APK builds with `python android/build_apk.py`.
- [ ] `apksigner verify` passes for the APK.
- [ ] Test data is synthetic and isolated in a temporary database.
- [ ] Live database is backed up before any production pilot.

## Exit criteria

- [ ] All P0 defects closed.
- [ ] No critical functional regression in login, payment, receipt, backup, restore, dashboard, or API.
- [ ] GUI smoke suite passes.
- [ ] Security scans have no high-severity findings without an approved exception.
- [ ] Staging UAT sign-off is recorded.

## QA statuses

Use these statuses in QA sign-off:

- **PASS**: executed and evidence exists.
- **PARTIAL**: executed for the listed cases only.
- **NOT TESTED**: no evidence yet.
- **BLOCKED**: cannot run because credentials, device, hosting, or signing material are missing.

---

# 1. Functional and Feature Testing

## Unit tests

| Area | Check | Expected result | Current status |
|---|---|---|---|
| Money arithmetic | `money.D`, `compute_total`, `compute_due`, `compute_credit` | Decimal rounding, no binary-float drift | PARTIAL — covered through ledger tests |
| Ledger | Partial payment | Deposit and balance update; billing paid/due update | PASS |
| Ledger | Overpayment | Surplus recorded as credit, not revenue | PASS |
| Ledger | Duplicate idempotency key | Existing payment returned; no duplicate row | PASS |
| Ledger | Reversal | Original marked reversed and counter-entry posted | PARTIAL |
| Database | Migration on isolated live copy | Admin preserved, courses merged, schema version 4, integrity `ok` | PASS |
| Database | Foreign keys and unique admission/course constraints | Invalid references and duplicates rejected | PASS |
| Receipts | Token generation | Unguessable 32-byte token; unknown token returns 404 | PASS |
| Translations | Load English and Nepali | Both parse; missing keys fall back to English | PARTIAL |
| Android parser | API JSON parsing | Missing fields do not crash screens | NOT TESTED on device |

## Integration tests

| Flow | Steps | Expected result | Current status |
|---|---|---|---|
| Desktop login | Enter wrong password | Error shown; failed attempt increments | PASS |
| Desktop login | Enter correct password after legacy hash | Hash upgraded to bcrypt; forced change shown | PASS |
| Desktop lockout | Fail 5 attempts | Account locked for 15 minutes | PASS |
| API login | POST `/api/auth/login` | Bearer token and user object returned | PASS |
| API authorization | GET `/api/dashboard` without token | `401 Missing bearer token` | PASS |
| API student create | POST `/api/students` | Student persisted and audit written | PASS |
| API payment | POST `/api/payments` with idempotency key | One payment, receipt generated | PASS |
| API duplicate payment | Repeat same idempotency key | Same payment ID returned, no second charge | PASS |
| Receipt page | GET `/receipts/{token}` | HTML receipt and student data shown | PASS |
| Receipt download | GET image/PDF routes | Correct content types and file bytes | PASS |
| Backup/restore | Create, mutate, restore | Data returns to backup state; integrity `ok` | PASS |
| Cloud folder backup | Backup, list, restore | Verified copy in selected folder and restore works | PASS |
| GUI pages | Open 24 desktop pages | All render without exceptions | PASS, 36/36 smoke |

## End-to-end scenarios

### E2E-01 — First-run administrator to dashboard

1. Launch candidate EXE with an empty temporary `NAMASTE_BUDDHA_DATA_DIR`.
2. Verify first-run administrator setup appears.
3. Create administrator with a valid password.
4. Sign in.
5. Verify dashboard renders.
6. Confirm no prefilled username/password.

Expected: administrator created, session starts, dashboard loads.

### E2E-02 — Admission to enrollment to payment to receipt

1. Create student.
2. Create or select course.
3. Create enrollment.
4. Record payment.
5. Verify balance decreases.
6. Open View Receipt.
7. Verify token, image, PDF, and QR target.
8. Download the receipt from the local service.

Expected: payment, ledger, receipt, dashboard, revenue, and reports all agree.

### E2E-03 — Android online flow

1. Start desktop service.
2. Open Android app.
3. Enter server URL.
4. Sign in.
5. Create student.
6. Record payment.
7. Download receipt image/PDF.

Expected: same database record appears on desktop; receipt is the same token.

### E2E-04 — Android offline queue

1. Sign in while online.
2. Disconnect network or stop service.
3. Create student/payment.
4. Verify operation is queued.
5. Reconnect.
6. Tap Process pending sync.
7. Verify one eventual record and no duplicate payment.

Expected: queued operation posts once and is removed from queue.

### E2E-05 — Backup and restore

1. Create a verified backup.
2. Change a student name or delete a test record.
3. Restore backup.
4. Validate database integrity.
5. Confirm the pre-restore backup exists.

Expected: data returns to backup state; current state is preserved as a new pre-restore backup.

### E2E-06 — Report generation

1. Generate each of 15 reports.
2. Confirm HTML and CSV files are created.
3. Open one HTML report.
4. Confirm branding, title, and current data are present.

Expected: 15 HTML and 15 CSV files.

## Regression checklist

- [ ] Startup does not reset the administrator.
- [ ] Startup does not create duplicate courses.
- [ ] Sidebar still exposes Course Enrollments and Backup/Restore.
- [ ] Expense Edit/Delete remains accessible.
- [ ] Student save/edit works.
- [ ] Course duplicate shows a friendly error.
- [ ] Student delete with history blocks with an explanation.
- [ ] Revenue/profit use posted payments, not billing totals.
- [ ] Receipt endpoint remains inaccessible without a valid token.
- [ ] API remains inaccessible without a bearer token.
- [ ] Nepali mode loads without JSON errors.
- [ ] Android APK label remains `Namaste Buddha`.

---

# 2. UI/Visual and Design QA

## Design system audit

| Item | Desktop | Android | Current status |
|---|---|---|---|
| Visible name | Exactly `Namaste Buddha` | Exactly `Namaste Buddha` | PASS |
| ERP suffix | Not shown | Not shown | PASS |
| Version number | Not shown | App UI has no version display; APK metadata uses `Namaste Buddha` | PASS |
| Logo | Official logo in splash/login/first-run and receipt context | Official logo in app header and launcher | PASS by code and screenshots |
| Dark theme | Dark default throughout | Dark default; light toggle implemented | PARTIAL — screenshots mostly dark |
| Light theme | Implemented | Implemented | PARTIAL — programmatic check only |
| Typography | Segoe UI sizes across dashboard, forms, tables | Native Android type sizes | PARTIAL |
| Spacing | Cards and forms use consistent padding | Programmatic layouts use dp spacing | PARTIAL |

## Desktop matrix

Test on:

- 1280x720.
- 1366x768.
- 1600x900.
- 1920x1080.
- 100%, 125%, and 150% Windows display scaling.

Checks:

- Sidebar scrolls and Backup/Theme/Logout remain reachable.
- Dashboard cards do not clip amounts.
- 13-month and 5-year charts render even with zero months and negative profit.
- Tables scroll horizontally and vertically.
- Dialogs remain inside the viewport.
- Nepali and English strings do not overflow.
- No white panels appear inside the dark theme.

## Android matrix

| Device class | Required check |
|---|---|
| Small phone, 5.0–5.7 inch | Buttons and lists usable; no horizontal clipping |
| Standard phone, 6.1–6.8 inch | Dashboard cards readable |
| Large phone, 6.9+ inch | Lists not stretched excessively |
| Android 12–14 | Notifications/permissions/download behavior |
| Low-RAM device | Large student list and receipt download |
| Dark/light system setting | App theme persists independent of system |
| Font scaling | Large font does not hide actions |

## Receipt-page browser matrix

Only the receipt page is web-based. Test:

- Chrome desktop.
- Microsoft Edge.
- Firefox.
- Android Chrome.
- iOS Safari if the URL is shared to a phone.

Checks:

- Receipt page is responsive on mobile.
- Image and PDF buttons work.
- Download starts or displays files correctly.
- Invalid tokens show a clean 404.
- No receipt data leaks through predictable IDs.

## Accessibility spot checks

| Check | Desktop expectation | Android expectation |
|---|---|---|
| Contrast | Card text and labels readable in dark/light | Same |
| Focus | Tab order reaches every form control | Touch targets at least 44dp where possible |
| Keyboard | Enter/Esc and shortcuts do not bypass auth | Back button safe |
| Error text | Field-specific messages | Inline status messages |
| Screen reader | Tkinter support is limited; verify labels | Test TalkBack for main buttons and lists |

---

# 3. Usability and Accessibility QA

## Heuristic checklist

- [ ] System status is visible for login, payment, backup, sync, and receipt generation.
- [ ] Destructive actions warn and explain consequences.
- [ ] Duplicate admission/course errors prevent invalid data.
- [ ] Payment and restore actions require confirmation where appropriate.
- [ ] Empty states explain what to do next.
- [ ] Pending sync count is visible.
- [ ] Offline student/payment creates say they are queued, not saved.
- [ ] Receipt failures do not hide the already-posted payment.
- [ ] User can recover from invalid student/course selection.
- [ ] Settings changes explain when restart is required.

## Accessibility checklist

- [ ] All action controls have visible labels.
- [ ] Key actions can be keyboard reached on desktop.
- [ ] Focus is visible on desktop buttons/fields.
- [ ] Error messages do not rely on color alone.
- [ ] Android touch targets are reachable.
- [ ] Font scaling does not break dashboard cards.
- [ ] Receipt QR is accompanied by a text token fallback.
- [ ] Receipt page remains readable at 200% browser zoom.

## Exploratory session script

1. Try to create a student with duplicate admission number.
2. Try payment with zero/negative amount.
3. Try payment with an invalid student ID.
4. Try restore with a non-SQLite file.
5. Try enrollment with fee lower than discount.
6. Try opening receipt with an invalid token.
7. Try sign-in with locked account.
8. Try changing password during forced-change mode.
9. Try API access without a token.
10. Try queue sync with the service stopped.

Record each as defect, usability issue, or expected rejection.

---

# 4. Performance and Reliability QA

## Desktop performance

| Test | Method | Target |
|---|---|---|
| Cold start, EXE | Time until first-run/login is interactive | Record baseline; optimize only if regression exceeds 20% |
| Dashboard with 10,000 students | Create synthetic dataset and open dashboard/students | No UI freeze or unhandled exception |
| Search with 10,000 students | Type progressively and measure response | Search completes and results match |
| Report with 5,000 payments | Generate revenue report | File generated without dialog lockup |
| Backup 100 MB database | Run backup/restore | Verified backup completes |
| Receipt generation | 100 synthetic payments | No duplicate payments or failures |

## API load testing

Use k6 or JMeter against a staging database:

- 20 concurrent dashboard reads.
- 10 concurrent student searches.
- 5 concurrent payment posts with distinct idempotency keys.
- Slow network profile: 400 ms latency, 2% packet loss.
- Offline spike: stop server during a payment POST, then restart.

Success criteria:

- No duplicate payments.
- No 500s under normal load.
- P95 API response time reported.
- No SQLite `database is locked` failures exposed to users.

## Offline and network handling

- [ ] API returns errors that distinguish network failure from server validation failure.
- [ ] Android queues creates only on network failure.
- [ ] Server validation errors are not queued.
- [ ] Queued payments remain after app restart.
- [ ] Sync removes successful operations.
- [ ] Duplicate admission number on retry does not create a second student.
- [ ] Receipt remains local if cloud upload fails.

## Current reliability evidence

- GUI smoke: PASS, 36/36.
- API functional test: PASS.
- Backup/restore: PASS.
- EXE smoke: PASS.
- Load/stress test: NOT TESTED.

---

# 5. Security and Compliance

## Authentication and session tests

- [ ] Wrong password increments failed attempts.
- [ ] Five failures lock account for 15 minutes.
- [ ] Correct password resets attempts.
- [ ] Legacy hash is upgraded to bcrypt.
- [ ] Forced password change blocks navigation.
- [ ] User cannot disable the last Super Administrator.
- [ ] Disabled user cannot sign in.
- [ ] API logout invalidates the bearer token.
- [ ] Expired API token returns 401.
- [ ] Missing API token returns 401.

## API security tests

- [ ] SQL injection string in student search returns no unauthorized rows.
- [ ] Invalid table name in `/api/records` returns 400.
- [ ] Non-numeric student ID returns a validation error.
- [ ] Receipt token guesses do not enumerate receipts.
- [ ] Receipt page returns no-store/noindex headers.
- [ ] Payment without auth returns 401.
- [ ] Payment reversal requires auth.
- [ ] Audit log records login, payment, restore, and user actions.

## RBAC gap

The desktop app has roles, but not every action is protected by a role check. Before production:

- [ ] Define permissions for Super Administrator, Administrator, Accountant, Receptionist, Instructor, and Read-only auditor.
- [ ] Apply role checks before edit/delete, restore, user management, payment reversal, and settings changes.
- [ ] Add negative permission tests for each denied role.

## Secrets and storage

- [ ] No Google credentials or tokens are bundled.
- [ ] No student personal data appears in logs.
- [ ] Android token should be moved to Android Keystore-backed storage before production.
- [ ] Google tokens should use OS-protected or encrypted storage before production.
- [ ] Debug keystore must not be used for store release.

## Recommended scans

- OWASP ZAP baseline scan against the local service.
- Python Bandit for unsafe patterns.
- `pip-audit` for Python dependencies.
- Android lint and APK signature verification.
- Manual review of receipt endpoint headers and file downloads.

---

# 6. UAT and Beta Launch

## Staging pilot

1. Deploy candidate EXE and APK to a staging PC/phone.
2. Use synthetic student and payment data.
3. Have one accountant and one receptionist complete daily workflows.
4. Test Android LAN login and receipt download.
5. Create and restore a backup.
6. Record defects by severity.

## Acceptance sign-off

| Stakeholder | Scenario | Sign-off |
|---|---|---|
| Owner | Branding and official logo | Pending |
| Accountant | Payment, billing, expense, revenue, profit, reports | Pending |
| Receptionist | Admission, enrollment, attendance, receipts | Pending |
| Instructor | Scheduling and license tests | Pending |
| Administrator | User management, backup, restore, cloud setup | Pending |

## Telemetry recommendation

Add crash/error telemetry before beta:

- Desktop: log unhandled exceptions to `error.log` in the project/data folder without student personal data.
- Android: integrate Sentry or Crashlytics.
- Server: log HTTP 5xx and failed receipt generation with request IDs.
- Track backup/sync failures.

## Current UAT status

- Internal automated and GUI evidence: PASS.
- Stakeholder UAT: NOT TESTED.
- Beta telemetry: NOT IMPLEMENTED.
- Production deployment: BLOCKED until stakeholder sign-off and production signing.
