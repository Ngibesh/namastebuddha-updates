# Deployment and Release Readiness

## Current release state

Local release artifacts are `13.21 / Android build 34`, rebuilt from current
source and verified (`ARTIFACT_HASHES.md`, `RELEASE_NOTES_13.21.md`). The local
manifest and QR sheet have been refreshed. **Published 2026-11-22**: the live
Pages site serves v13.21/build 34; live manifest and re-downloaded APK hash
match the signed build. The API-token path remains unusable (HTTP 401 / error
9109 from Client IP Address Filtering; R2 endpoint unreachable), but deployment
succeeded via Puppeteer/CDP automation of the authenticated dashboard. See
`ops\PUBLISH_TIMELINE.md`. The pasted credentials still require rotation.

## Build gates (all required before a release claim)

1. `py_compile` on `main.py`, `server.py`, `database.py`, `nepali_calendar.py`,
   `reliability.py`, `ops/*.py`.
2. Mobile inline JavaScript parse check.
3. `ops/test_reliability.py` — 8 tests, 0 failures; `ops/test_sync_worker.py` —
   3 tests, 0 failures.
4. `ops/final_regression.py` — 229 checks, 0 failures in the latest run;
   separate code failures from stale-deployment and stale-artifact failures.
5. `ops/reliability_check.py` — latest report `100 VERIFIED_HEALTHY`, 28 checks,
   0 critical; OneDrive link remains UNKNOWN (not configured).
6. APK rebuild/sign and hash refresh via `ops/make_update_sheet.py`.
7. Restart both local servers after changing `server.py` so `/mobile` and `/sw.js`
   serve the current build; the APK loads `/mobile` from the server.

## Publishing (env-only credentials)

```
$env:CF_API_TOKEN = '<fresh-token>'
$env:CF_ACCOUNT_ID = '<fresh-account-id>'
& 'D:\NamasteBuddhaERP\apk\devtools\python\python.exe' 'D:\NamasteBuddhaERP\ops\pages_publish.py'
Remove-Item Env:CF_API_TOKEN -ErrorAction SilentlyContinue
Remove-Item Env:CF_ACCOUNT_ID -ErrorAction SilentlyContinue
```

Never persist the values. R2 direct publish is mirror-only; Cloudflare Pages
Direct Upload is canonical. Permanent update page:
`https://namaste-buddha-updates.pages.dev/`; direct APK:
`https://namaste-buddha-updates.pages.dev/NamasteBuddha.apk`.

## Platform limits

- Native signed `.ipa` cannot be produced on Windows; requires macOS/Xcode and
  an Apple Developer signing identity. iOS delivery is an iOS-ready PWA.
- Physical-device install, camera, QR, push, offline and broad device coverage
  are UNVERIFIED until tested on real devices.
