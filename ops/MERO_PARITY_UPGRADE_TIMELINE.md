# Namaste Buddha ERP — Mero-parity upgrade timeline

Date: 2026-11-22
Mode: parallel swarm audit → minimal in-place upgrades → rebuild → verify → redeploy.
Rule: no destructive rebuild, no fake data, no claims without a verifiable artifact.

## Request decomposed into verifiable work packages

| ID | Work package | Acceptance artifact | Status |
|---|---|---|---|
| P01 | Mero public/authenticated recon via Puppeteer | screenshots + route/label report | VERIFIED — evidence below |
| P02 | Course/package inventory and authoritative replacement | DB audit + in-place migration script + zero enrollment/financial loss | VERIFIED — 29 active, financials unchanged |
| P03 | New-student amount + discount → final amount auto-calculation | UI + API regression checks | VERIFIED — `ops\verify_mero_parity.py` 17/0; live API proof |
| P04 | Receipt/invoice/form/expense/statement footer: no notes/description, `issued_by` last | template diff + rendered route checks | VERIFIED — source assertions + document render routes |
| P05 | Permission-driven UI: unauthorized dashboard/sections absent, not blurred | permission matrix tests | VERIFIED — 285-check regression permission matrix |
| P06 | Rebuild EXE, APK, Pages package; iOS path documented | hashes + apksigner + live manifest | VERIFIED — v13.22/35 artifacts + live Pages |
| P07 | Visual comparison tooling research | repo/license/Windows feasibility report | VERIFIED — findings below |

## P01 result — Mero recon (Puppeteer/CDP, read-only)

- Public `GET /` → 200 Flutter SPA; deep paths `/login`, `/new-student` etc → 404
  (navigation is internal Flutter state, not URLs). Fresh browser context shows
  a Login screen, so authentication is required.
- The existing QA profile has a persisted Firebase Auth session in IndexedDB;
  authenticated content renders without entering or exposing any password.
  Reached **New Student Form** via the sidebar. Evidence screenshots:
  `C:\Users\acer\AppData\Local\Temp\opencode\mero_recon\03_new_student_form.png`,
  `04_public_fresh.png`, `05_service_options.png`, `11*.png`, `12*.png`.
- Exact labels observed: **Enter Student Details:** Student name, Phone Number,
  Address, **Amount**, **Discount Amount**, Issued by, Select Date & Time,
  Service, Package, **Final Amount** (auto-calculated), due date, Save Student,
  Save Student & Print Invoice. Service options: Car, Bike, scooter, EV,
  Rickshaw Parking, Car vehicle Parking, Field cash bill pad,
  Car Bike Scooter EV, New Car Parking.
- Invoice/receipt/statement copy observed in the app bundle: Invoice #/Billed To/
  Payment Date/Description/Price/Total/Subtotal/Discount/Total Due; Receipt
  #/Due Payment/Total Receipt; Statements as of … / Particulars / Details /
  Amount / Income / Expenses / Profit-Loss. We implement equivalent **original**
  behavior and do not copy protected artwork or source.

## P02 result — authoritative course catalog

- Source: `_mero_export\centers.json` → `servicesOffered` (29 combinations).
- `ops\inspect_course_catalog.py` produced the exact diff; `ops\align_mero_course_packages.py`
  completed PASS. Backup `backups\before_mero_course_alignment_20261122_191238.db`
  SHA-256 `68EB1141BB9B7DAB80B200B0D43A7980BDCC99B2ED966C77EEDB0F27D8EFCB85`.
- 29 active authoritative packages, 5 inserted, 24 updated, 26 deactivated;
  enrollments/payments/billing/attendance counts and totals unchanged;
  `PRAGMA integrity_check = ok`. Report: `ops\published\course_package_alignment_report.json`.
- Deactivated rows are retained so historical `course_id` references stay valid.

## P03 result — amount / discount / final amount

- Desktop `main.py` new-admission form has Amount, Discount Amount, and a
  read-only Final Amount labelled "Automatic" / `स्वतः`; the value is
  `amount - discount` and cannot be entered by a user.
- Mobile `mobile.html` admission form has `AMOUNT`, `DISCOUNT AMOUNT`, a
  read-only `FINAL AMOUNT · AUTOMATIC` field, and an `ISSUED BY` field showing
  the signed-in staff member. `calcAdmissionFinal()` recalculates on input.
- `server.py` computes `final_amount` server-side on both create and patch via
  `money.compute_total`; a client-supplied final amount is deliberately ignored.
  The three additive columns on `students` are backward compatible and all old
  records remain intact.
- `ops\verify_mero_parity.py`: 14 source/catalog assertions + 3 live API
  assertions = `TOTAL 17 FAILURES 0`. The API test posted admission 18,500 /
  discount 500 with a deliberately wrong client final of 1 and confirmed a
  stored final of 18,000; a patch to discount 1,000 recomputed 17,500. The
  short-lived QA student and session were deleted (0 rows left).
- Regression `ops\final_regression.py`: `TOTAL 285 FAILURES 0` including amount
  route and create/update coverage.

## P04 result — document footers / `issued_by`

- `receipts.py`: notes and "computer generated" footer removed; `Issued by` is
  the final printed line. `invoices.py`: notes/description and generated text
  removed; `Issued by` is printed after the footer line and before the signature
  block, i.e. the last attributed line.
- `server.py` public admission form and receipt page render `Issued by`; the
  receipt page no longer contains the "Generated automatically" footer; the
  public statement PDF embeds the signed-in issuer in a signed short-lived link
  and prints it as the final line. Desktop statements append `Issued by` last.
- Expenses/incomes/services and other attributed tables continue to store
  `issued_by` server-side from the signed-in user; no client-supplied issuer is
  accepted.
- Verified by source assertions in `ops\verify_mero_parity.py` plus live
  document render routes in `ops\final_regression.py` (receipt HTML/PDF,
  statement PDF, report PDF, XLSX exports) — `TOTAL 285 FAILURES 0`.

## P05 result — permission-driven UI removal

- Mobile: the dashboard `<section>` itself now carries `data-perm="dashboard"`
  so unauthorized staff do not see it; `go()` redirects disallowed routes to
  `more`/`settings`, and the unknown-route fallback is `settings`, not
  `dashboard`. Boot lands on dashboard only when `canPerm('dashboard')` is true.
- Desktop: `dashboard` removed from `ALWAYS_VISIBLE`; `show_dashboard()`
  redirects staff without permission to the first allowed module (student,
  admission, payment, billing, debtors, attendance, reports) or settings.
- Permission matrix in `ops\final_regression.py` passes on both local ports:
  staff blocked from users, audit, reminder config, courses, record writes,
  payment/billing edits/deletes and reversal (403); anonymous requests 401;
  admin approved routes 200. `TOTAL 285 FAILURES 0`.

## P07 result — visual comparison tooling

Windows-feasible, license-checked options found by the research agent:

| Tool | License | Use |
|---|---|---|
| `mapbox/pixelmatch` | ISC | objective PNG pixel diff; Node on Windows |
| `microsoft/playwright` | Apache-2.0 | screenshots, `toHaveScreenshot` baselines, traces |
| `americanexpress/jest-image-snapshot` | Apache-2.0 | Jest image similarity thresholds |
| `argos-ci/argos` | MIT | visual diff review UI; Node client on Windows |
| `microsoft/playwright-mcp`, `browser-use/browser-use` | Apache-2.0 / MIT | agent-driven page inspection ("watch pixels") |
| `tabler/tabler` | MIT | original invoice/billing layout inspiration |

Rejected for this task: `invoiceninja` (Elastic License 2.0), `akaunting`
(Business Source License) — source-available, not unrestricted; `lost-pixel`
archived April 2026. `frappe/erpnext` (GPL-3.0) is useful as a domain reference
but imposes copyleft obligations if code is reused.

## P06 result — reproducible build/release path

- APK: `python android\build_apk.py` with bundled JDK/SDK; it compiles, signs,
  zipaligns and calls `apksigner verify --verbose` itself. Version lives in
  `android\AndroidManifest.xml` (`versionCode 35`, `versionName 13.22`).
  Signature uses `android\namaste-debug.keystore` (self-signed debug identity,
  not a Play Store upload key — must be stated honestly).
- EXE: close running `NamasteBuddha.exe`, then
  `python -m PyInstaller NamasteBuddha.spec --clean --noconfirm` with the bundled
  Python/PyInstaller. Use `NamasteBuddha.spec`, not the stale `NamasteBuddhaERP.spec`.
- Pages: `python ops\prepare_pages_upload.py` (needs HTTPS URL in
  `public_url.txt`/`tunnel_url.txt`), zip the 5-file folder, deploy with the
  proven Puppeteer/CDP dashboard script.
- iOS: Capacitor scaffold + Codemagic YAML exist, but a signed `.ipa` needs
  macOS/Xcode/Apple credentials; PWA at `/mobile` is the deliverable here.

## Fixed boundaries (honest, not negotiable)

- The **public shell** of `https://web.merodriving.com/` needed authentication
  for internal screens. With the owner's already-authenticated QA profile, a
  read-only Puppeteer/CDP recon reached the New Student Form and captured labels
  (P01). No bypass, password extraction, or credential reuse was performed.
- Functional behavior may be reimplemented from observed labels. Copying a
  third party's protected code/logo/design assets is not performed.
- A signed native `.ipa` still requires macOS/Xcode/Apple Developer signing;
  Windows can produce only the PWA/Capacitor scaffold.
- Physical-device camera/QR/audio/receipt-download/push/seconds-sync QA remains
  unverified without real devices.
- "100% accuracy" and "0% failure" are targets measured by named test suites,
  not blanket claims. Every score in this file must cite a test log.

## Baseline preserved before changes

- DB backup: `backups\erp_before_user_requested_upgrade_20261122_170452.db`
  SHA-256 `E4E772AA091D312062E190053D17B6FFA06CFEFCF9AC46707BCC93720E351266`
- Course-alignment backup:
  `backups\before_mero_course_alignment_20261122_191238.db` SHA-256
  `68EB1141BB9B7DAB80B200B0D43A7980BDCC99B2ED966C77EEDB0F27D8EFCB85`.
- Previous stable v13.21/build 34 (history only): APK
  `02BED69F0620F7BDFCA88AB54C68CDA14D673C35BC390C69CAC903553A46119D`, EXE
  `5A80481A3713CC49A2349C9DC7570CB9928D04B4DA2B217C1E94FA025FEB6D38`.
- Final v13.22/build 35: APK `EF2BDC5BC7BD7DE7F6CF511FBB57CD8CCF317FC5795AF8B55E09B858DD939E32`,
  EXE `88DB6835546BDFFA55187A45E89533937D7D5289FAA7E2E610E35B9DB9BBB2DD`,
  Pages ZIP `D68D6E2F840D90E1AB5077A1E12F2CD77C69EFA1B067BF2F87969D0CAA574BF6`.
- Regression baseline: `TOTAL 285 FAILURES 0`; final: `TOTAL 285 FAILURES 0`.

## Execution order after audits

1. Apply only minimal, source-level patches to preserve schema/data.
2. Re-run `py_compile`, inline JS parse, `ops\final_regression.py`,
   `ops\test_reliability.py`, `ops\test_sync_worker.py`, receipt route checks,
   secret scan.
3. Rebuild EXE and APK only if their embedded UI/source changed.
4. Regenerate `ops\published\pages_upload` and redeploy with the proven
   Puppeteer/CDP dashboard method.
5. Re-verify live manifest and downloaded APK hash.
6. Record PASS/FAIL per work package with artifact paths in this file.

## Final acceptance evidence (2026-11-22)

| Gate | Command | Result |
|---|---|---|
| Python compile | `py_compile server.py database.py main.py receipts.py invoices.py admission_form.py` | exit 0 |
| Inline JS parse | `node ops\puppeteer_deploy\check_inline_js.js` | `TOTAL 1 FAILURES 0` |
| Full regression | `python ops\final_regression.py` | `TOTAL 285 FAILURES 0` |
| Mero parity | `python ops\verify_mero_parity.py` | `TOTAL 17 FAILURES 0` |
| Reliability unit | `python ops\test_reliability.py` | `TOTAL 8 FAILURES 0` |
| Sync worker unit | `python ops\test_sync_worker.py` | `TOTAL 3 FAILURES 0` |
| Secret scan | `python ops\secret_scan.py` | `SCANNED_FILES=899 SECRET_PREFIX_HITS=0` |
| APK signature | `apksigner verify --verbose NamasteBuddha.apk` | v2 true, v3 true, 1 signer |
| APK metadata | `aapt dump badging NamasteBuddha.apk` | `versionCode='35' versionName='13.22'` |
| Live manifest | `GET https://namaste-buddha-updates.pages.dev/update_manifest.json` | `13.22/35`, hash `EF2BDC5B...39E32` |
| Live APK | download + `Get-FileHash` | 533,123 bytes, hash matches manifest |

QA residue check after the parity test: `QA-PARITY-%` students `[]`, temporary
QA sessions `0`. Owner QA row (user id 60, `MB-1704`,
`student_courses.id 305`, Rs 18,000) was not touched. The Pages deployment was
made through the authenticated Cloudflare dashboard via Puppeteer/CDP with the
cloned non-default Chrome profile; no API token or pasted credential was used.
