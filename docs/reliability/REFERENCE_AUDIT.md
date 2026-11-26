# Existing-System Audit

Performed by direct file inspection of `D:\NamasteBuddhaERP` on 2026-11-22.
No authenticated external Mero system was available, so parity claims are
limited to the local source tree.

| Item | Finding | Status |
| --- | --- | --- |
| Frontend | `mobile.html` (APK/PWA), `main.py` (Tkinter desktop), `admin_manual.html` | VERIFIED |
| Backend | `server.py` (FastAPI-style, auth + permission middleware) | VERIFIED |
| Database | `erp.db`, SQLite WAL, `database.py` migrations; v10 after additive fix | VERIFIED |
| Android APK | `android/`, `apk/` build toolchain, `NamasteBuddha.apk` artifact tree | VERIFIED (source); artifact stale |
| iOS codebase | No native Xcode project; iOS delivered as PWA | BLOCKED for native IPA |
| Cloud provider | Cloudflare Pages Direct Upload (`ops/pages_publish.py`); R2 mirror-only | VERIFIED |
| Cloudflare config | Deploy via env-only `CF_API_TOKEN` / `CF_ACCOUNT_ID` | VERIFIED (no values stored) |
| OneDrive | `onedrive_sync.py` — device-code OAuth, DPAPI token store, SHA-256 verified uploads | VERIFIED (code); live upload UNVERIFIED |
| Live-update system | `/api/rt/events`, `/api/events`, `sync_outbox`, auto-update manifest | VERIFIED (source); delivery UNVERIFIED |
| QR functionality | `https://namaste-buddha-updates.pages.dev/` permanent link; QR/page checks in regression | VERIFIED |
| Charts / modules | Dashboard, reports, accounting, attendance, scheduling present in `main.py`/`server.py` | VERIFIED (source) |
| Deployment workflow | `ops/pages_publish.py`, `ops/make_update_sheet.py`, `auto_update.json`, `ops\PUBLISH_TIMELINE.md` | VERIFIED (source); published via dashboard/Puppeteer, live v13.21/34 verified |

## Key audit corrections made during this batch

1. `issued_by` migration lines were originally inside the `current < 9` block
   while `erp.db` was already at schema 9 — they never ran. Fixed by adding an
   explicit additive `current < 10` block and bumping `SCHEMA_VERSION = 10`.
2. Live DB before fix: schema 9, `issued_by` absent on 12 tables; after fix:
   schema 10, all 12 columns present, integrity `ok`.
3. `sync_outbox` has a large pending count (see report). This is reported as a
   real finding, not hidden; the events are preserved, not deleted.
4. Attendance has 979 legitimate same-day duplicate records — no
   `UNIQUE(student_id, date)` constraint was added.

## Outstanding gaps

- Fresh rotated Cloudflare credentials required to publish current source.
- Release version/build number not yet chosen; artifacts remain stale.
- No physical device to verify camera, QR, push, offline, or crash behaviour.
