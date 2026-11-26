# APK UI handoff — keep the existing UI, ship it in the APK

Read this before touching any APK UI work. The APK must show **exactly** the UI that
the desktop/phone servers serve. Do not redesign, restyle, or rename anything.

## Source of truth
- UI source: `mobile.html` (single file, ~332 KB, sha256 `cf6fb873e9ce05b7…`).
- The APK runs it from `file:///android_asset/mobile.html` (WebView, `MainActivity`),
  so the same file powers software, phone browser and APK. One file, one UI.
- `android/build_apk.py` copies `mobile.html` into `assets/mobile.html`. Never edit the
  asset by hand; edit `mobile.html` and rebuild.

## Non-negotiable UI contract
Screens (routes): login, dashboard, students, payments, billing, expenses, debtors,
reports, statement, more, admission. 393 element IDs exist; treat them as public API.

Must stay present and working:
- Light/dark theme toggle and EN/नेपाली switch (`#lang-select`).
- New student fields: amount, package, discount, automatic final amount, advance pay,
  custom bill number.
- Course duration is a free-typed number (never a day list), all sections editable.
- Receipt/invoice/form/expense end with **Issued by** as the last table row; no notes line.
- Receipt QR opens on the customer's phone and links to the digital admission form.
- Staff without dashboard permission see no dashboard at all (no blur placeholder).
- Offline: `nb_offline_queue` outbox + `nb_read_cache` + native bridge
  (`NamasteNative.recordGet/readGet/saveQueue/readQueue/saveSnapshot/readSnapshot`).
- Update button pulls the new build; install is always `NamasteBuddha.apk` (never `.idsig`).

## Verify parity before and after any APK change
```
apk/devtools/python/python.exe ops/verify_apk_ui_parity.py
```
Exit 0 = the APK asset is byte-identical to `mobile.html` and every required marker is
present. Any UI edit means: edit `mobile.html` → rebuild APK → run the gate again.

## Server-less direction (in progress, do not fork the UI for it)
Today the app still needs a reachable server to sign in; when it is unreachable it reads
from the on-device cache and queues writes. The server-less path is being built as:
1. Local-first reads/writes on the device (no login wall when a device cache exists).
2. OneDrive as the sync channel (PC publishes the snapshot, phones pull it; phone writes
   replay through the outbox with idempotency keys).
None of this changes the UI. Do not build a second UI or a new APK layout.
