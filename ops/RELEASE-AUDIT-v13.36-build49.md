# Namaste Buddha ERP — Release 13.36 / Android build 49

Date: 2026-11-26 (NPT). Desktop release stays 13.35 build 48; this release ships the
latest mobile UI inside a new signed APK.

## Artifact

| Field | Value |
| --- | --- |
| APK | `D:\NamasteBuddhaERP\android\NamasteBuddha.apk` |
| Staged copy | `D:\NamasteBuddhaERP\ops\published\NamasteBuddha.apk` |
| Version | 13.36 (versionCode 49) |
| Size | 779,009 bytes |
| SHA-256 | `B3F5D08F1962EEC41D49F805B92C82A25E039630D1DB0F0F655B0DCC89BCC80E` |
| Signature | v2 + v3 verified by `apksigner verify` |
| Bundled UI | `assets/mobile.html` sha256 `70de0fad…e1ebd`, byte-identical to `D:\NamasteBuddhaERP\mobile.html` |
| Evidence JSON | `D:\NamasteBuddhaERP\ops\published\release_13_36_build49_evidence.json` |
| Build log | `D:\NamasteBuddhaERP\ops\apk_build49.log` (DEX coverage + signature gate) |

`.idsig` files are signature sidecars and are never installable. The install page
(`/install`, `server.py:6616`) and `android/READ-ME-INSTALL.txt` both state this.

## What changed in this release

1. Offline edit/delete replay on the device lane keeps the real server id, so a
   pending change now lines up with its cached row (`mobile.html` `nbQueueMirror`).
2. The lane drain resolves its base URL correctly on bundled `file://` origins
   (`nbLaneDrain`), so queued edits replay when the app returns online.
3. Manifest, User-Agent and install sheet bumped to 13.36 / 49; the APK now
   bundles the current mobile UI for cold-start offline use.

## Verification gates (all run against the live servers on 8787/8789)

| Gate | Command | Result |
| --- | --- | --- |
| Ordered lane replay | `node ops/lane_e2e.js` | `RESULT PASS lane_e2e failures=0` (10 checks) |
| Mobile sections parity | `python -B ops/test_mobile_sections_ui.py` | `TOTAL 203 PASS 203 FAIL 0` |
| Course/package lifecycle | `python -B ops/test_course_package_fixes.py` | `Ran 20 tests ... OK` |
| Staff permissions/financial RBAC | `python -B ops/test_mobile_permission_matrix.py` | `TOTAL 74 PASS 74 FAIL 0` |
| APK build | `python -B android/build_apk.py` | DEX coverage verified, v2+v3 signed, exit 0 |
| Runtime health | `GET /health` (8787), `GET /mobile` and `/install` (8789) | 200 / 200 / 200 |
| Full project regression | `python -B ops/final_regression.py` | `TOTAL 325 FAILURES 0` |
| Reliability core | `python -B ops/test_reliability.py` | `TOTAL 8 FAILURES 0` |
| Sync worker | `python -B ops/test_sync_worker.py` | `TOTAL 3 FAILURES 0` |
| Backend consistency | `python -B ops/test_backend_consistency.py` | `Ran 6 tests ... OK` |
| iOS native shell contracts | `python -B ops/test_ios_shell.py` | `Ran 25 tests ... OK` |
| iOS relay wire | `python -B ops/test_ios_relay_wire.py` | `Ran 8 tests ... OK` |
| Secret scan | `python -B ops/secret_scan.py` | 1,187 files, 0 hits (Cloudflare/AWS/GitHub/OpenAI/JWT/private keys) |
| Mobile JS syntax | `python -B ops/check_mobile_js.py` | `BLOCKS=1 FAILURES=0` |
| APK ↔ software UI parity | `python -B ops/verify_apk_ui_parity.py` | `RESULT OK — APK UI matches the software UI exactly` (asset sha `70de0fad…`, 11 routes, 13 markers, 29 public packages, no private/credential data) |
| Desktop exe smoke | `python -B ops/smoke_desktop_exe.py` | `DESKTOP_RENDERED=True`, `DESKTOP_EXITED=True`, 1552x832 window |
| Public tunnel | `/health`, `/install`, `/u`, `/download/NamasteBuddha.apk` | 200, 200, 200, 200 (779,009 b) |
| OneDrive delivery copies | `NamasteBuddha.apk`, `Namaste Buddha.apk`, `NamasteBuddha-v49.apk`, `INSTALL-ON-PHONE\\NamasteBuddha.apk` | all 4 = `b3f5d08f…` / 779,009 b; build 48 archived to `OLD-BUILDS\\` |

The 11 initial `final_regression.py` failures were stale source needles (single-line
`from database import`, `namaste-shell-v3`, `migrateLegacy`, unscoped `putCache(path,json)`,
`SCHEMA_VERSION = 10`, etc.). Each was checked against the live code first — the
features exist under the current scoped API — then the needles were updated to match
(`putCache(scope, path, json)`, `adoptLegacy`, shell cache v4, schema 12, Mero course
SQL with `COALESCE(deleted,0)=0`). No product code was changed to satisfy a test.

Covered behaviours proven by those suites: editable custom duration (1–3650) in
course, admission and enrollment; Mero-only catalogue with permanent tombstones;
amount + package + discount + automatic final amount + advance pay + custom bill
number; "Issued by" last with no trailing notes; receipt QR decoding to the
no-login digital admission form; dashboard removed entirely (not blurred) when
permission is missing; offline queue durability, idempotent replay and scoped
storage without bearer tokens; 60-second update check.

## Owner-only steps remaining

These need the user's Windows session, a physical phone, or a macOS host and
cannot be completed by the agent:

1. Optional: run `C:\Users\acer\SPEED-UP-LAPTOP.ps1` elevated (laptop speed-up;
   needs UAC, so it cannot run unattended from this agent).
2. On each phone: install/upgrade from OneDrive `NAMASTE BUDDHA\NamasteBuddha.apk`
   or `https://inputs-missile-flows-weight.trycloudflare.com/install`, then allow
   install from that source and tap Install once.
3. Finish the OneDrive device-code connection on the phone if not yet connected.
4. Build/sign the iOS IPA on macOS with Xcode (source under `ios/`); no macOS
   host is available in this environment, so only the Swift source and its
   contract tests (25/25 + 8/8) are proven here.

Already completed by the agent this round: APK published to all four OneDrive
copies and verified byte-identical; build 48 archived to `OLD-BUILDS\`; install
guides rewritten for 13.36/49; `LIVE-UPDATE*.html/.png` regenerated for v13.36
build 49; `/install` and `/api/app/version` already report 49/13.36.

## Known limitations

- Android install, camera QR scan and OTA download are device-only checks; the
  APK was verified structurally (signature, manifest, bundled assets) but not
  installed here because no device/emulator is attached.
- Desktop exe 13.35/48 is unchanged this release because no Python/desktop UI
  code changed; only the shared mobile UI and APK were rebuilt.
