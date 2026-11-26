# Known Issues

Last verified against release 13.35 / build 48 on 2026-11-26. This file records current limits; older status reports may describe earlier releases.

## External gates

1. **Production OneDrive connection** — BLOCKED. Device-code authorization and DPAPI-protected token storage are implemented, but no connected production account has completed a verified backup/relay round-trip. Local APK copies are not evidence of OneDrive synchronization.
2. **Permanent update host** — STALE. `https://namaste-buddha-updates.pages.dev/` still served build 36 at the last check. Build 48 is packaged in `ops/published/pages_upload.zip`, but the Cloudflare dashboard session is logged out. The prohibited legacy API token must not be used.
3. **Stable public backend** — BLOCKED. Method B currently uses a temporary Cloudflare quick tunnel. It works while the tunnel process is alive, but its hostname is not permanent. Method A remains private LAN HTTP.
4. **Android device test** — BLOCKED. No authorized device or emulator/system image is currently available. Host-JVM, APK signature, package-content, and browser UI tests do not replace an on-device install/reconnect test.
5. **Native iOS build/device test** — BLOCKED. Swift source exists, but this Windows environment has no Swift/Xcode toolchain or iOS device. Source-contract tests are not compilation or App Store evidence.
6. **Production signing** — BLOCKED. The current APK is signed with `CN=Android Debug`; no organization release key has been supplied. AAB/R8/ProGuard production output has not been verified.
7. **NSIS installer** — NOT VERIFIED. The portable desktop ZIP is verified; an NSIS `.exe` installer requires `makensis.exe` and a separate packaging test.

## Implementation limits

- The Android application uses a native Java security/storage/replay core with a `mobile.html` WebView ERP interface. It is not a fully native Android screen implementation.
- Native Android offline replay currently proves idempotent server handling only for `POST /api/students`, `/api/enrollments`, `/api/payments`, and `/api/billing`. Other modules rely on the web offline cache/queue and direct API behavior.
- Relay v2 backend baselines and deltas are tested. Mobile client update/delete journals and complete multipage baseline handling must pass their focused contract suites before being treated as production-ready.
- The native iOS application uses SwiftUI, protected SQLite snapshots, a durable FIFO mutation queue, and Keychain token storage. Cross-device relay v2 parity is not yet fully verified.
- Real Android and iOS disconnect/reconnect/conflict tests have not been run on devices.
- The existing ERP contains many CRUD/reporting sections, but substantive General Ledger, POS, payroll, CRM pipeline, multi-branch, multi-currency, BS/AD calendar, and VAT implementations have not been established by the current audit.
- Bluetooth thermal printing, biometric authentication, barcode scanning, and FCM/APNs push delivery have not been verified end-to-end.
- API, UI, uptime, and sync-latency targets are not proven by unit tests. No 99.99% uptime or universal zero-failure claim is made.
- Method A private LAN HTTP is vulnerable to man-in-the-middle attacks without a trusted LAN certificate. Public origins require HTTPS.

## Current verified baseline

- Desktop release: `dist_v48/NamasteBuddha/NamasteBuddha.exe`.
- Android release: `android/NamasteBuddha.apk`, version 13.35 / build 48.
- APK signature, zipalign, bundled `mobile.html`, and Method A/Method B download hashes were verified.
- Production-preservation audit passed for all 15 business-table hashes, financial totals, and QA tombstones.
- Mobile UI suite: 203/203 passed.
- Permission matrix: 74/74 passed.
- Final regression suite: 322 tests, 0 failures.
- Backend relay-v2 delta suite: 20/20 passed.
- Backend relay integration suite: 19/19 passed.

## Security and operations

- Do not print, publish, or commit `cloud_config.json`, `autologin.flag`, `client_access.jsonl`, `cloud_tokens`, OAuth tokens, or Cloudflare credentials.
- Historical records indicate legacy Cloudflare credentials require owner-side revocation/rotation. No credential value should be copied into logs or public pages.
- No new autostart is authorized. Start services only through the existing manual launchers.
- Do not delete QA rows, production backups, or preserved historical/package tombstones without explicit approval.
