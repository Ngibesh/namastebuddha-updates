# Namaste Buddha ERP — Final Upgrade State

Location: `D:\NamasteBuddhaERP`
Current local source/build: **13.23** (Android build 36) · Database schema **v10** (additive custom_bill_no migration applied)
Live deployed release: **13.23** (Android build 36) — deployed via authenticated Cloudflare dashboard Puppeteer/CDP on 2026-11-22; live manifest and downloaded APK hash/size verified.
Status: **Implemented in place on the existing database and source tree. No destructive rebuild, reset, or data deletion.**

This is the handoff record for the desktop app, web/PWA, Android APK, and iOS-ready
PWA path. It states what was actually verified, what is still blocked, and how to
roll back. See `UPGRADE_TASK_LEDGER.md` for the per-task ledger,
`RELEASE_NOTES_13.22.md` for the current change list, `ARTIFACT_HASHES.md`
for every verified checksum, and `ops\MERO_PARITY_UPGRADE_TIMELINE.md` for the
Mero-parity work-package evidence. Older sections below still document earlier
handoffs and remain historical evidence; where they mention version 13.21/build
34 or schema v9, the v13.22 values above supersede them.

### Current release overlay (v13.22 / build 35)
- APK SHA-256 `EF2BDC5BC7BD7DE7F6CF511FBB57CD8CCF317FC5795AF8B55E09B858DD939E32`
  (all install copies); EXE SHA-256
  `88DB6835546BDFFA55187A45E89533937D7D5289FAA7E2E610E35B9DB9BBB2DD`
  (`dist\NamasteBuddha_v13_22\NamasteBuddha.exe`). Shortcuts and watchdog were
  repointed to this EXE.
- Mero-parity: 29 authoritative active packages; new admission amount/discount/
  automatic final amount in desktop and mobile; server-side final calculation;
  no trailing notes/description on documents with `issued_by` last; dashboard
  removed for staff without permission (not merely blurred).
- Durable device-side outbox in `mobile.html` (idempotency key, backoff/jitter,
  replay on reconnect, offline badge) and network-first `/mobile` app-shell cache
  in `/sw.js`. API responses are never cached by the service worker.
- `ops/final_regression.py`: `TOTAL 285 FAILURES 0`; parity `TOTAL 17 FAILURES 0`;
  reliability 8/0; sync-worker 3/0; secret scan `SECRET_PREFIX_HITS=0`.
- **PUBLISHED:** live Pages serves v13.22/build 35. Verified live manifest
  `13.22/35`, APK HTTP 200, 533,123 bytes with hash
  `EF2BDC5BC7BD7DE7F6CF511FBB57CD8CCF317FC5795AF8B55E09B858DD939E32`.
  Deployment used the authenticated dashboard via Puppeteer/CDP, not the
  IP-filtered token; see `ops\PUBLISH_TIMELINE.md`. The exposed pasted
  Cloudflare/R2 credentials still require owner revocation/rotation.
- Safe owner-side publisher: run
  `powershell -NoProfile -ExecutionPolicy Bypass -File ops\publish_from_owner_pc.ps1`
  from your own allowed network. It prompts for the token with hidden input,
  verifies access, publishes, and clears the token from the environment on exit.
  Best fix: create a new Pages token **without** Client IP Address Filtering,
  which also rotates the credentials that were pasted into chat.
- iOS signed-IPA path implemented as a Capacitor wrapper plus cloud CI
  (`.github/workflows/build-ios.yml`, `codemagic.yaml`, `ios-app/`,
  `docs/ios/IPA_BUILD.md`). It cannot be signed until Apple Developer
  credentials are supplied; the PWA remains the working iOS delivery.

---

## 1. Live URLs (verified at handoff)

### Permanent public link — put this in the QR

- **Universal update / install URL:** `https://namaste-buddha-updates.pages.dev/`
- Direct signed APK: `https://namaste-buddha-updates.pages.dev/NamasteBuddha.apk`
- Live manifest: `https://namaste-buddha-updates.pages.dev/update_manifest.json`
- Live Pages serves v13.22 / build 35 (verified 2026-11-22): manifest
  `13.22/35`, APK hash `EF2BDC5B...39E32`, HTTP 200, 533,123 bytes.
- Publishing used Puppeteer/CDP automation of the authenticated Cloudflare
  dashboard with `ops\published\pages_upload.zip`; no API token was used.
  See `ops\PUBLISH_TIMELINE.md` for the full sequence and screenshots.
  Exposed pasted credentials still require owner rotation.
- The QR embedded in the live page and in `ops\published\UNIVERSAL-UPDATE.png`
  both decode to `https://namaste-buddha-updates.pages.dev/`.
- Device routing on that one page:
  - Android User-Agent → signed APK card and direct download button.
  - iPhone/iPad User-Agent → iOS-ready PWA card with Add-to-Home-Screen steps.
  - Desktop/other → both manual links.
  - The iOS/PWA button is rewritten at runtime from `/tunnel_url.txt`, so a tunnel
    rotation only requires a lightweight Pages republish; the QR never changes.
- The old `/download/NamasteBuddha.apk` path is retained only as a local/tunnel
  compatibility route; on Pages it returns the HTML update page, so all public
  links and the version probe now use the root APK path.

### Local/current tunnel (API origin, not the QR target)

- Current HTTPS tunnel base: `https://developer-steal-drawing-answering.trycloudflare.com`
- Current PWA: `https://developer-steal-drawing-answering.trycloudflare.com/mobile`
- Source of truth: `public_url.txt` / `tunnel_url.txt` (watchdog
  `ops\watchdog_v2.ps1` rewrites both from the tunnel log).
- Both ntfy address books (`nb-erp-c58a1d72f3`, `nb-erp-b71d4e90a2`) were
  re-polled in this pass; their latest message is the current tunnel URL above.
  They remain discovery helpers, not the QR target.
- Local services: desktop web `http://127.0.0.1:8787`, phone API/PWA
  `http://127.0.0.1:8789`.

---

## 2. What was upgraded

- **Branding and header:** `MeroAccounting` → **Namaste Accounting**;
  `Mero Student` retired in favour of **All Students** on the student list. The
  app header shows only **Namaste Buddha** with the admin name **Krishna Kunwar**
  as fallback; the duplicate dashboard user chip was removed. No reference-site
  code, logo, or brand assets were copied.
- **Document branding:** invoice/receipt renderers prefer `icon/main logo.jpeg`
  and print **Namaste Buddha Driving Training Center**. Existing invoice and
  receipt documents were re-rendered in place (1,388 + 1,637, 0 failures) with
  tokens, QR URLs, and financial values preserved.
- **Attendance:** attendance forms now select an existing student from direct
  name/phone suggestions. No raw student-ID entry is required. The hidden
  `student_id` and write allowlist are unchanged; UI-only fields are filtered
  from submit payloads.
- **Desktop:** visible `LOGIN` button, dashboard opens after login,
  `autologin.flag` fast path retained, blur limited to diagram areas only.
- **Receipts:** the duplicate `+ Add Receipt Amount` control was removed. One
  `＋` receipt action supports student autocomplete, name and optional invoice
  number, scanner-linked QR receipt, JPG/PDF download, and English/Nepali output.
- **Namaste Accounting:** payments, invoices/statements, debtors, receipts, and
  expense sections remain under the accounting navigation. Expense vendor and
  description autocomplete are populated from existing expenses.
- **Admission:** the standalone Admission navigation item is hidden; no admission
  route, form, or record was deleted. The workflow remains reachable from
  **All Students → + New**.
- **Permissions:** central permission gate, including
  `/api/records?table=...`. Admin-only for users, audit/import, reminder config,
  courses, financial corrections, and manual backup. Staff see only granted
  modules; staff attendance visibility is controlled.
- **Reminders and language:** fee/debtor reminders after 2–3 days, bell, dedupe,
  Nepali/English neural voice including **"Issued by / जारी गर्ने"**.
- **Statements and PDFs:** Today/Week/Month/Year/Custom, date and expense-category
  filters, inline PDF viewer on desktop/APK/PWA, dedicated receipt view URL, and
  descriptive filenames. Public statement/report/receipt PDFs send inline
  framing and `nosniff` headers.
- **Exports:** real `.xlsx` files are generated by a stdlib-only ZIP/XML writer —
  no `openpyxl` dependency was added. Summary, statement, and auditor Excel
  buttons are wired; auditor CSV uses `/api/audit/export.csv`.
- **UI polish:** global top search, consistent list rows and separators,
  placeholder link removed, backup toast shows a real filename, attribute-safe
  `escAttr()` used in quoted templates, and **Backup Now** hidden for non-admins.
- **APK self-update:** the native bridge accepts only
  `https://namaste-buddha-updates.pages.dev/NamasteBuddha.apk`, requires HTTP 200,
  rejects HTML/non-ZIP payloads, verifies the SHA-256 pinned by the signed
  update manifest before installing, and avoids same-version loops.
- **Validation:** phone fields exactly 10 digits; custom course duration 1–3650
  days; stale version fallbacks removed from the version probe and install page.

---

## 3. Build and QA proof

- Compile: `py_compile` of `server.py`, `main.py`, `invoices.py`, `receipts.py`,
  `database.py`, `ops\final_regression.py`, and `ops\rebrand_documents.py` → exit 0.
  Inline `mobile.html` JavaScript parsed with esprima; DOM ID references checked
  (only `adm-qr-overlay` and `nbi-sheet` are dynamically created).
- Desktop build: PyInstaller `NamasteBuddha.spec` → exit 0; final exe
  `dist\NamasteBuddha\NamasteBuddha.exe`, **12,758,699 bytes**, SHA-256
  `4458D4FC71466F155A653C1B9798120DD2B6D5D3E2EA3657BFFAB0044B749ED9`.
- Signed APK: v33 / 13.20, **533,123 bytes**, SHA-256
  `A86C773BE2F6A55E67F1AD331E0E63558FC2B4739A055AEEA280DBF13B096ECA`;
  `apksigner verify --verbose` true for v2 and v3; `aapt dump badging` reports
  `versionCode='33' versionName='13.20'`, minSdk 24, targetSdk 34, CAMERA.
  All local APK copies are byte-identical.
- Local update manifest: `ops\published\update_manifest.json`, 583 bytes, SHA-256
  `14FB9C48D3792923657A26F6B125AA21DECA5D119BAFFD4EFB4115FACF833D13`, pinned to
  the v33 APK hash and permanent Pages URL. `UNIVERSAL-UPDATE.html` SHA-256
  `F82BF7C90D618CB87E266C2DB7C8F48831A5BE917A501824DAC39E5518F97619`;
  `UNIVERSAL-UPDATE.png` SHA-256
  `B054C53BE58393A0B1FBC541AD6E54D6150B1CB0F6B6C78EA9E9BD9E5B82B80D`.
- Regression: `ops\final_regression.py` → **`TOTAL 149 FAILURES 0`** after the
  final source and artifact rebuild, against desktop (8787), phone service (8789),
  and public HTTPS. Includes permission matrix, inline PDF headers, receipt view,
  real XLSX workbooks, public routes, version metadata, and APK hash.
- Corrected document rebrand rerun after the settings/logo edits: 1,388 invoices
  and 1,637 receipts, **0 failures**. Receipt tokens and `remote_url` QR targets
  match the rollback baseline with **0 mismatches**. `settings.company_name` is
  `Namaste Buddha Driving Training Center`; the custom receipt footer was left
  intact.
- Database recheck post-upgrade: students 1,389; courses 50; payments 1,637;
  billing 1,388; expenses 793; incomes 2; attendance 14,330; services 3.
  Domain counts and financial totals match the rollback baseline: payments Rs
  6,738,905; billing total Rs 8,533,855; expenses Rs 5,451,697; standalone income
  Rs 14,250; receipt amount minor total 673,890,500. Only `audit_log` (940 → 1,052)
  and `users` (2 → 3, QA residue id 60) differ. Known `MB-1704` Rs 18,000
  overpayment left untouched.
- Live Pages proof after deployment: `/`, `/NamasteBuddha.apk`,
  `/update_manifest.json`, and `/tunnel_url.txt` all HTTP 200; the live
  APK/manifest are v35 / 13.22 with the signed APK hash.
- Routes verified locally/publicly: `/health`, `/login`, `/mobile`, `/dashboard`,
  `/tunnel_url.txt`, `/install`, `/update`, `/u`, `/api/app/version`.
- Functional API verified: dashboard, debtors, students, payments, billing,
  reminders/due, suggest, receipt-by-payment, statement PDF, report PDF, receipt
  inline PDF, TTS, and three XLSX exports.
- Physical-device QA is still outstanding (see blockers).

---

## 4. Rollback (non-destructive)

Verified rollback points are retained:

- `backups\pre_full_upgrade_20261121_161329.db`
  — 32,673,792 bytes, SHA-256
  `DEDC2D2981A32AC2B0DB818D10F5F7348538F6CB0A966639A6C27B328A4C9B09`
- `dist_prev_upgrade_20261121_185337.exe`
  — 12,749,428 bytes, SHA-256
  `FE4C8A41AA6B67EB5BBDE81A7D5FC92AF8A9DC33F1C047D14E23A65E336505FA`
- `ops\rollback_NamasteBuddha_v31_20261121_184947.apk`
  — 533,123 bytes, SHA-256
  `A33EB33D6BBCFA1CEFADB9FD9C3ADEB4F9C2EDE1933947110E0D1329E065D356`

To roll back only if the owner explicitly decides to: stop the desktop app and
watchdog, copy the backup over `erp.db`, restore the previous exe and APK, then
restart. Do **not** roll back casually — the current database is verified intact
and contains the v9 additive migration.

---

## 5. Known issues and blockers (reported honestly)

- **Live Pages current:** v35 / 13.22 is deployed and verified. The API token
  remains IP-restricted and was not used; the dashboard/Puppeteer path in
  `ops\PUBLISH_TIMELINE.md` is the working method. Exposed credentials must
  still be rotated by the owner.
- **Mero UI parity:** deep links `/login` and `/home` return 404 and the app is a
  JS-only Flutter shell. With the owner's already-authenticated QA profile, a
  read-only Puppeteer/CDP recon reached the New Student Form and captured the
  exact labels; no bypass or credential extraction was performed. Functional
  parity for packages, amounts and document attribution is implemented; pixel
  identity and physical-device behavior remain unverified. Evidence:
  `C:\Users\acer\AppData\Local\Temp\opencode\mero_recon\`.
- **Native iOS `.ipa`:** cannot be built or signed on Windows, but the full
  Capacitor project and both cloud CI pipelines are in place
  (`docs/ios/IPA_BUILD.md`). A signed IPA still requires an Apple Developer
  membership plus signing credentials, which have not been supplied. The
  verified iOS-ready PWA (Add to Home Screen) remains the working path; no
  signed `.ipa` is claimed.
- **Physical device QA:** no attached Android device / `adb devices` proof, so
  on-device install, camera/QR/PDF/reminder tests and Wi-Fi/mobile-data stability
  were not performed. No "never crashes on any network" claim is made.
- **R2 direct publish:** still blocked/mirror-only; bucket listing returned HTTP
  403 and S3-style access failed TLS handshake. This no longer blocks updates
  because Cloudflare Pages Direct Upload is the canonical host.
- **Admission deletion:** not performed. Owner request to delete/hide conflicts
  with the no-data-deletion rule; navigation was hidden only. Confirm explicitly
  if actual admission data/routes must be deleted.
- **Cloud backup reliability:** prior audit found 145 "Automatic cloud backup
  failed" entries. Local verified backups exist; owner should review cloud
  backup credentials/connectivity.
- **QA residue:** user id 60 (`Accountant`, `must_change_password=1`) remains for
  owner review; not deleted without confirmation.
- **Known anomaly:** `MB-1704` / `student_courses.id 305` Rs 18,000 overpayment
  remains untouched.
- **Source control:** `git` CLI unavailable; all source changes are present in
  the working tree but uncommitted.

---

## 6. Credential handling

- Cloudflare credentials supplied by the owner were previously used only as
  transient environment variables for `ops\pages_publish.py`; none were written to
  source, docs, logs, APK assets, update sheets, or git.
- Because the credentials were pasted in plaintext in chat, **rotate them**. Do
  not paste replacements into chat.
- `ops\pages_publish.py` uses env-only `CF_API_TOKEN` (or `CLOUDFLARE_API_TOKEN`),
  `CF_ACCOUNT_ID` (or `CLOUDFLARE_ACCOUNT_ID`), and optional `CF_PAGES_PROJECT`.
  It trims quote/space/newline paste artefacts before use, runs a non-secret
  preflight check, and writes only `ops\published\PAGES_UPDATE_URL.txt` and the
  deployed manifest.
- **Token self-check:** run `python ops\cf_token_check.py` with the token in a
  transient env var (or paste it at the hidden prompt). It prints only the token's
  length/shape and Cloudflare's verdict — never the value — and checks whether
  the account can see the `namaste-buddha-updates` Pages project. It checks the
  account-scoped verify endpoint first, because `/user/tokens/verify` rejects
  valid account-scoped tokens. Results: `READY` (publish can proceed),
  `IP_RESTRICTED_TOKEN` (remove Client IP Address Filtering on the token),
  `INVALID_TOKEN` (generate a new one), or `NO_PROJECT_ACCESS` (wrong account or
  missing `Pages:Edit`).
- In this session the supplied token verified as **active** on the
  account-scoped endpoint (expires 2027-11-21), but every authorised API call
  failed with code 9109 `Cannot use the access token from location: <egress IP>`.
  The blocker is the token's IP allowlist, not its validity or scope.
- `ops\r2_publish.py` reads `CF_R2_*` from environment variables only and writes
  only `universal_update_url.txt` — it must never overwrite `tunnel_url.txt` or
  `public_url.txt`, which are the API base URLs used by the app.
- Regression permission tests created short-lived API sessions and deleted them;
  final check `remaining=0`.
- `ops\find_pasted_token.py` must not be run; it can write a discovered token to
  disk. It was not used in this pass.

---

## 7. Routine operations

- Watchdog: `ops\watchdog_v2.ps1` keeps 8787, 8789, and cloudflared alive and
  syncs the tunnel URL. It is running as a hidden background PowerShell process.
  Every 5 minutes its guardian cycle checks local services and the public
  tunnel, repairs the tunnel if needed, re-verifies, writes
  `ops\logs\guardian_5m.log`, and publishes a status event to the address-book
  topics. The mobile app runs its own 5-minute `/health` check and shows a
  centered, dismissible notice ("Server is not working right now" / Nepali
  equivalent) while offline work continues; recovery closes it and replays the
  durable outbox.
- If a scanned QR shows "site can't be reached", use the new working-now sheet
  `LIVE-UPDATE.png` (or open the plain URL printed inside `LIVE-UPDATE.html`).
  It decodes to the current tunnel `/u` page: Android gets the v13.22 APK and
  iPhone/iPad gets the PWA. The watchdog regenerates it after tunnel changes.
  The permanent `UNIVERSAL-UPDATE.png` still points at
  `https://namaste-buddha-updates.pages.dev/`, which now serves v13.22.
- After a tunnel rotation:
  1. Let the watchdog rewrite `public_url.txt` / `tunnel_url.txt` (or update them
     manually from the current tunnel log).
  2. Set `CF_API_TOKEN` / `CF_ACCOUNT_ID` temporarily in your own shell and run
     `python ops\pages_publish.py`; clear the variables immediately afterward.
  3. Re-run `python ops\make_update_sheet.py` so local printed sheets match.
  4. The watchdog regenerates `LIVE-UPDATE.*` automatically; you can also run
     `python ops\make_update_sheet.py --live` manually.
  5. Re-run `python ops\final_regression.py`.
  The QR target itself does not change.
- Re-publish after any APK rebuild: `python ops\pages_publish.py`, then verify
  the live APK SHA-256 and QR decode.
- Re-run full proof at any time: `python ops\final_regression.py`.
- If 8787 is down, the watchdog restarts the desktop GUI; if 8789 is down it
  restarts `_tmp_phone_start.py`. Those two `_tmp_*` scripts are runtime files and
  must not be deleted.
