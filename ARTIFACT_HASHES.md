# Namaste Buddha ERP — Release 13.35 / Build 48 Audit

Audit date: 2026-11-26

## Release status

| Area | Status |
|---|---|
| Android APK | Built, signed, ZIP/signature/DEX verified locally |
| Desktop Windows release | Built, launched, rendered, and packaged locally |
| Permanent update host | Reachable, but still serving **13.23 / build 36** |
| Native iOS | Source release identifiers aligned; no macOS/Xcode build or device verification |
| Android physical-device QA | Not run; no device or emulator was attached |
| Production database | Read-only integrity, business-table hashes, financial totals, and QA tombstones preserved |
| Overall objective | **Not complete**: deployment, live OneDrive canary, device QA, native Android UI, relay v2 verification, and enterprise-scope gaps remain |

Local release identifiers are aligned at `13.35` / `48` across desktop, Android, native iOS source, legacy iOS wrapper metadata, and the update manifest.

## Verified artifacts

All paths are relative to `D:\NamasteBuddhaERP`.

| Artifact | Bytes | SHA-256 |
|---|---:|---|
| `android\NamasteBuddha.apk` | 774,913 | `96A3ED1CF222CB4C0476770B72FD5CB75F792AE92D3CD359A549ACD3CD2C9A0D` |
| `NamasteBuddha.apk` | 774,913 | `96A3ED1CF222CB4C0476770B72FD5CB75F792AE92D3CD359A549ACD3CD2C9A0D` |
| `NamasteBuddha-v13.35-build48.apk` | 774,913 | `96A3ED1CF222CB4C0476770B72FD5CB75F792AE92D3CD359A549ACD3CD2C9A0D` |
| `INSTALL-ON-PHONE\NamasteBuddha.apk` | 774,913 | `96A3ED1CF222CB4C0476770B72FD5CB75F792AE92D3CD359A549ACD3CD2C9A0D` |
| `INSTALL-ON-PHONE\NamasteBuddha-v13.35-build48.apk` | 774,913 | `96A3ED1CF222CB4C0476770B72FD5CB75F792AE92D3CD359A549ACD3CD2C9A0D` |
| `dist_v48\NamasteBuddha\NamasteBuddha.exe` | 13,258,281 | `A8A5C0B522F01DD861CAFF2C060BA6CE1C6D33568E2DCD4020DFFCD1F2DA93E8` |
| `NamasteBuddha-v13.35-build48-Windows.zip` | 94,915,025 | `A2FA81E7FF35B798FB6525822A846960E94BF0EF8FD7C754E0F45D8C98A7FDE2` |
| `mobile.html` | 461,982 | `49C1D09BDC5FEF09B96F1B1F04860DBAC404E4622496550BAAF90D64C2BF069F` |
| `dist_v48\NamasteBuddha\_internal\mobile.html` | 461,982 | `49C1D09BDC5FEF09B96F1B1F04860DBAC404E4622496550BAAF90D64C2BF069F` |
| `lang\en.json` | 10,311 | `5FFC619B79C549A695A0FF273A2F570D3BF24F12590961F76F37FF899391FD02` |
| `dist_v48\NamasteBuddha\_internal\lang\en.json` | 10,311 | `5FFC619B79C549A695A0FF273A2F570D3BF24F12590961F76F37FF899391FD02` |
| `lang\np.json` | 17,815 | `99E4A3C059E57892D618C871D3AB8F4B62C1134FCA55090F28341EFD459B1B48` |
| `dist_v48\NamasteBuddha\_internal\lang\np.json` | 17,815 | `99E4A3C059E57892D618C871D3AB8F4B62C1134FCA55090F28341EFD459B1B48` |
| `ops\published\pages_upload.zip` | 779,276 | `609B4EC5ED06D8F423394AE94B7579165D59B4DE6BC6F8BD6EEDFB6998149CD4` |
| `ops\published\pages_upload\update_manifest.json` | 556 | `EFC7AAEA312AA0AD474C8558FAFFE27E83EB3786C7528FAB64E26A282DA7D5D1` |
| `ops\published\pages_upload\discovery.json` | 222 | `988C47171A35111590D544062A828E9F3FF46E20EB41F5446C484B4A7E8C5C07` |
| `ops\published\production_integrity_2026-11-26.json` | 6,730 | `3EC53E797D50C7C6DAA8CF37CE404A18798D8C847A9FF159619D1B507076264E` |
| `ops\published\production_preservation_v48.json` | 3,278 | `382D06F97B06D62D25C08BC22D102B24C9A30791DCAE29704C18BC41CE91D986` |
| `ops\desktop_v48_smoke.png` | 39,164 | `BF9C62DCA81075971E57D0AFCFE58057D75F72CDCA435F768C3FF78ECE0D5487` |

Machine-readable artifact and source hashes are in `ops\published\release_13_35_build48_evidence.json`.

## APK verification

- Package: `com.namastebuddha.app`
- Version: `13.35` / `48`
- Minimum SDK: 24
- Target SDK: 34
- DEX coverage: 184 expected class descriptors found
- Unexpected `classes2.dex`: absent
- ZIP integrity: passed
- Bundled `mobile.html`: byte-for-byte equal to the root source
- `NamasteBuddha.apk.idsig`: absent; only the `.apk` is installable
- Signature: APK Signature Scheme v2 and v3 verified, one RSA-2048 signer
- Signer certificate SHA-256: `8EB476475AD84F2501895D9A26F768CFA5E00BF576E9BE1466F750AFE96DC6C3`
- Certificate subject: `CN=Android Debug, O=Android, C=US`

The APK is valid and supports update continuity, but it is signed with the existing Android debug keystore. A production release keystore is still required before public-store distribution.

## Desktop verification

- Build target: `dist_v48\NamasteBuddha\NamasteBuddha.exe`
- Packaged executable launched with isolated temporary data.
- Real window rendered at 1552×832.
- Screenshot pixel variance/range confirmed a nonblank interface.
- Process exited cleanly after the smoke test.
- Bundled mobile and localization assets match their source files exactly.
- Windows ZIP contains 1,093 files and passed `testzip`.
- Executable inside the ZIP matches the built executable.

The ZIP is a portable application bundle, not a signed Windows installer.

## Feature and parity evidence

The following were verified in isolated tests and did not use production customer records:

- Mero package selection uses the authoritative catalogue.
- Existing Mero packages accept custom duration values from 1 to 3650 days.
- Deleted packages remain tombstones and are not reseeded.
- Historical enrollment assignments can remain viewable/editable without reactivating a deleted package.
- Selecting a different package requires an active Mero package.
- New-student, admission, enrollment, billing, and payment calculations preserve immutable payment history.
- Student-level package/money edits target the newest enrollment regardless of status.
- Admission-date-only edits continue to target the first active enrollment.
- Existing advances/deposits are display-only during edits and are not silently rewritten.
- New deposits are represented by real payment events.
- Discount and final-amount recalculation does not clamp recorded advances.
- Mobile package-fee auto-adoption preserves negotiated amounts when the current amount differs from the previous package fee.
- Mobile roles remove denied modules rather than showing a blurred dashboard.
- English/Nepali and light/dark UI paths are exercised.
- Receipt/admission QR generation and public no-login admission paths are covered by focused tests.
- Receipt, invoice, admission, and expense output tests cover “Issued by” placement and removal of trailing notes/description.
- Android offline security, encrypted storage, idempotent replay, relay wire, relay state, and Graph transport suites pass at the tested layer.
- Native iOS has native SwiftUI/SQLite/Keychain source and contract tests; it is not compiled or device-tested on this Windows host.

## Test evidence

Counts are listed per suite and must not be added into a single coverage percentage; several suites overlap.

| Evidence | Result |
|---|---|
| `ops\mobile_sections_ui.log` | `TOTAL 203 PASS 203 FAIL 0 NOT RUN 0` |
| `ops\mobile_permission_matrix.log` | `TOTAL 74 PASS 74 FAIL 0 NOT RUN 0` |
| `ops\test_sync_worker_current.log` | `TOTAL 3 FAILURES 0` |
| `ops\test_android_security_current.log` | Android security helper: 62 checks passed |
| `ops\native_android_core_current.log` | Native core compile and checks passed; device-only SQLite/Keystore test remains skipped |
| `ops\test_release_pipeline.py` | 6/6 passed |
| `ops\test_ios_shell_current.log` | iOS shell/source contract tests passed |
| `ops\test_onedrive_relay_transport_current.log` | Relay transport tests passed |
| `ops\test_onedrive_relay_store_current.log` | Encrypted relay-store tests passed |
| `ops\relay_v2_deltas_current.log` | 20/20 passed |
| `ops\relay_v2_server_current.log` | 19/19 passed |
| `ops\test_ota_discovery.js` | 12/12 passed |
| `ops\test_pages_upload.py` | 3/3 passed |
| `ops\final_regression.log` | `TOTAL 322 FAILURES 0` |
| `ops\production_preservation_v48.log` | `INTEGRITY=ok`, all 15 business-table hashes and financial totals matched, QA tombstones preserved |
| Reliability suite | 8 passed, 0 failed |
| Receipt route suite | 8/8 passed |
| Startup performance suite | 15 tests passed |
| OneDrive authorization suite | 21 tests passed |
| Financial edit integrity suite | Focused newest-enrollment and deleted-package regressions passed |
| Desktop packaged smoke | Rendered and exited cleanly |

Older logs with failures are historical and are not release evidence. In particular, `mobile_permission_matrix_initial.log` and older server-relay logs must not replace the passing final logs named above.

Warnings remain in build output: PyInstaller hidden-import notices for `_cffi_backend` and `tzdata`, FastAPI/Starlette deprecation notices, deprecated Android APIs, Java 8 bootstrap notes, and unchecked-operation notes. The objective’s zero-warning benchmark is therefore not claimed.

## Production preservation audit

The production database was opened read-only with `mode=ro` and `PRAGMA query_only=ON`. No production migration or alignment was run.

- SQLite `PRAGMA integrity_check`: `ok`
- SQLite `PRAGMA schema_version`: `108`
- SQLite `PRAGMA user_version`: `0`
- Application source schema target: `database.SCHEMA_VERSION = 12`
- All-table logical digest: `56860DDB5BDF209E9B74DB44286A79E06A34979A03BAC4079842F90957A86C31B`

Digest method: sorted ordinary table names; per-table SHA-256 over table name, NUL, ASCII-pipe-joined column names followed by NUL, and rowid-ordered compact JSON tuples followed by LF; aggregate SHA-256 over table names and per-table hexadecimal digests.

| Preserved business data | Rows |
|---|---:|
| Students | 1,389 |
| Enrollments | 1,382 |
| Payments | 1,637 |
| Receipts | 1,637 |
| Billing | 1,388 |
| Attendance | 14,330 |
| Admission forms | 2 |
| Audit log | 1,780 |
| Expenses | 793 |
| Courses | 58 |
| Deleted course tombstones | 15 |
| Active, non-deleted Mero packages | 29 |

QA package tombstones `3337`, `3338`, and `3339` remain `active=0, deleted=1`. No QA row was deleted.

## Permanent update host status

Verified with curl and WebFetch on 2026-11-26:

- URL: `https://namaste-buddha-updates.pages.dev/update_manifest.json`
- HTTP: 200
- Live version: **13.23 / build 36**
- Live APK bytes: **533,123**
- Live APK SHA-256: `E5312DE31532B9C30DEC5BD7FB3EE5D02B0F7E15F907D25010B1E10E01E1F8A3`
- Matches local release 13.35 / 48: **No**

A Python `urllib` request received HTTP 403, but curl and WebFetch received HTTP 200. The issue was client behavior, not a Pages outage. The live site is reachable and behind the local release.

The canonical upload package contains exactly six files at the archive root:

1. `index.html`
2. `universal_update.html`
3. `NamasteBuddha.apk`
4. `update_manifest.json`
5. `discovery.json`
6. `tunnel_url.txt`

## Authorized deployment path

Do not use the previously exposed Cloudflare API token. Dashboard deployment is the approved token-free path.

1. Open `https://dash.cloudflare.com/` in the owner’s authenticated browser.
2. Open Workers & Pages → `namaste-buddha-updates` → Create deployment / Upload assets.
3. Select **Production**.
4. Upload `D:\NamasteBuddhaERP\ops\published\pages_upload.zip`.
5. Confirm all six files uploaded, then select **Save and deploy**.
6. Wait for the deployment success message.
7. Run the verification commands below from PowerShell.
8. Regenerate phone install sheets only after verification passes.

```powershell
$Root = 'D:\NamasteBuddhaERP'
$Python = Join-Path $Root 'apk\devtools\python\python.exe'
$LiveManifest = Join-Path $Root 'ops\published\live_manifest_after_deploy.json'
$LiveApk = Join-Path $Root 'ops\published\NamasteBuddha-live.apk'

curl.exe -A 'Mozilla/5.0' -fsS 'https://namaste-buddha-updates.pages.dev/update_manifest.json' -o $LiveManifest
curl.exe -A 'Mozilla/5.0' -fsS 'https://namaste-buddha-updates.pages.dev/NamasteBuddha.apk' -o $LiveApk

$Manifest = Get-Content -LiteralPath $LiveManifest -Raw | ConvertFrom-Json
$LocalApk = Join-Path $Root 'android\NamasteBuddha.apk'
$LiveHash = (Get-FileHash -LiteralPath $LiveApk -Algorithm SHA256).Hash
$LocalHash = (Get-FileHash -LiteralPath $LocalApk -Algorithm SHA256).Hash

if ($Manifest.version_name -ne '13.35') { throw "Unexpected live version: $($Manifest.version_name)" }
if ($Manifest.version_code -ne 48) { throw "Unexpected live build: $($Manifest.version_code)" }
if ($Manifest.apk_sha256.ToUpperInvariant() -ne $LocalHash) { throw 'Manifest hash does not match local APK' }
if ($LiveHash -ne $LocalHash) { throw 'Downloaded APK hash does not match local APK' }
if ((Get-Item -LiteralPath $LiveApk).Length -ne 774913) { throw 'Downloaded APK size mismatch' }

& $Python -B (Join-Path $Root 'ops\make_install_sheet.py')
Write-Host 'LIVE_RELEASE_VERIFIED=13.35/48'
```

## Remaining blockers and limitations

- Live Pages still serves build 36; build 48 has not been deployed.
- No live OneDrive account/device binding or two-device pending/ACK canary has been verified.
- No Android device or emulator is attached; install, camera, QR scan, receipt download, Wi-Fi/mobile-data, and OTA-install QA remain.
- Native iOS cannot be compiled, signed, or device-tested without macOS/Xcode and Apple signing.
- Android is a native security/storage/replay shell around the bundled mobile UI, not a fully native ERP screen implementation.
- Relay protocol v1 outbound mobile writes are create-only for students, enrollments, payments, and billing. Full bidirectional update/delete coverage for every ERP entity is not implemented.
- Relay baseline pages need explicit generation/page-ordering metadata; multi-page baselines currently fail closed.
- Queued-relay discard/orphan behavior and immediate refresh of open detail screens after relay changes remain open.
- The following enterprise-scope requirements are not demonstrated: full general ledger, procurement/stock movement, retail POS, payroll engine, full CRM pipeline, multi-branch accounting sync, tamper-evident audit log, multi-currency, statutory VAT/tax engine, Bluetooth thermal printing, biometrics, FCM/APNs push, signed AAB, and R8/ProGuard output.
- API <50 ms, UI FCP <0.8 s, 99.99% uptime, zero-failure, and 100× performance targets are not established by this audit.
- Public HTTPS update/receipt/admission paths are required for customers outside the LAN. Private-LAN HTTP remains without transport authentication unless an approved certificate is added.

The release must not be described as fully deployed or fully complete until every remaining objective item has concrete evidence.

## 2026-11-26 delivery repair and verification

**Problem found:** multiple stale APK copies were still being delivered (631,553-byte build 45 in OneDrive as `Namaste Buddha.apk`; 688,897-byte builds in `android\INSTALL-THIS-NamasteBuddha.apk`, `apk\NamasteBuddha.apk`, `ops\published\NamasteBuddha.apk`). Downloading/installing any of those could fail or silently downgrade. There is no `.idsig` file anywhere in the project or OneDrive folder; only `.apk` files are offered.

**Fix:** every delivery copy is now the same signed build 48 binary, verified byte-identical:

| Location | SHA-256 |
|---|---|
| `android\NamasteBuddha.apk` | `96A3ED1CF222CB4C0476770B72FD5CB75F792AE92D3CD359A549ACD3CD2C9A0D` |
| `android\INSTALL-THIS-NamasteBuddha.apk` | same |
| `apk\NamasteBuddha.apk` | same |
| `ops\published\NamasteBuddha.apk` | same |
| `NamasteBuddha.apk` / `NamasteBuddha-v13.35-build48.apk` | same |
| `INSTALL-ON-PHONE\NamasteBuddha.apk` | same |
| OneDrive `NAMASTE BUDDHA\NamasteBuddha.apk` | same |
| OneDrive `NAMASTE BUDDHA\Namaste Buddha.apk` | same |
| OneDrive `NAMASTE BUDDHA\INSTALL-ON-PHONE\NamasteBuddha.apk` | same |

Old OneDrive file preserved as `OLD-NamasteBuddha-build45.apk`. Live `GET http://127.0.0.1:8789/download/NamasteBuddha.apk` returns 774,913 bytes with SHA-256 `96A3ED1C…` (verified 2026-11-26).

**APK integrity re-verified 2026-11-26:** `zipalign -c -v 4` passes; `apksigner verify` signer DN `CN=Android Debug` cert SHA-256 `8eb476475ad84f2501895d9a26f768cfa5e00bf576e9be1466f750afe96dc6c3` (same key as all prior builds, so it installs over an existing install); no `.idsig` present; bundled `assets/mobile.html` is byte-identical to the project `mobile.html` (461,982 bytes, SHA-256 `49C1D09BDC5FEF09B96F1B1F04860DBAC404E4622496550BAAF90D64C2BF069F`), so the APK UI matches the current software UI.

**Verification run 2026-11-26 (all green):**

| Suite | Result |
|---|---|
| `test_mobile_sections_ui` (real Chrome, 430x900) | 203 pass / 0 fail (`ops/mobile_sections_ui_current.log`) |
| `test_onedrive_relay_store` | 24 OK |
| `test_onedrive_auth` | 21 OK |
| `test_reliability` | 8 checks, 0 failures |
| `test_server_idempotency` | 24 OK |
| `test_release_pipeline` | 6 OK |
| `test_speedup_report` | 1 OK |
| `test_startup_performance` | 15 OK |
| `test_android_graph_transport` | 6 OK |
| `test_android_security` | 62 checks OK |
| `test_pages_upload` | 3 OK |
| `test_live_cloud_sync` | 9 OK |
| `test_document_publication` | 10 OK |
| `test_make_apk_seed` | 5 OK |
| `test_onedrive_relay` / relay v2 / transport / deltas / core | 19 / 20 / 25 / 20 / 33 OK |
| `test_mobile_workflow_parity` | 17 OK |

The mobile-sections admission-QR check was failing with an empty cv2 decode on an encoder that decodes deterministically; the test-side decoder now retries with an upscaled and white-quilted image and multi-QR detection. The assertion itself is unchanged.

**Laptop state observed 2026-11-26:** 4.9 GB of 5.9 GB in use; Windows memory compression 794 MB; top consumers Qoder (~1.4 GB across windows), Chrome 13 processes, Edge 8 processes, Defender 223 MB. An orphaned stdin Python process from 2026-11-25 was terminated. 8787 (`_tmp_desktop_start.py`) and 8789 (`start_mobile_server.py`) are the only listening ERP servers; pagefile is automatic (11.7 GB allocated). Remaining lag is desktop/browser load, not ERP server load.

## Cycle 2 addendum — release 13.37 / build 50 (current)

All older `D:\` paths and 13.35/48 expectations above are historical. The authoritative project root is `F:\NamasteBuddhaERP`, and the authoritative release manifest is `ops\published\update_manifest.json`.

| Artifact | Bytes | SHA-256 |
|---|---:|---|
| `android\NamasteBuddha.apk` | 779,009 | `CCDCB5936AFDAF9A0EC3674C728CF9E478844231F5A4C5466486899894710329` |
| `dist_v50\NamasteBuddha\NamasteBuddha.exe` | 13,266,755 | `A9FA279DA7E1E474CC5B9AE79C82AD78C433D86E85D67C0778AFF049B58A0CB6` |
| `ops\published\pages_upload.zip` | see manifest | generated by `python -B ops\prepare_pages_upload.py` |

Verification completed 2026-11-26:

- `ops\final_regression.py`: **TOTAL 325 FAILURES 0** against local 8787/8789 and a live Cloudflare quick tunnel serving the same current server.
- `ops\verify_mero_parity.py`: **TOTAL 26 FAILURES 0**.
- `ops\test_api_permissions.py`: 6/6; `ops\test_reliability.py`: 8/8.
- `ops\verify_receipt_routes.py`: every page/PNG/JPG/PDF/QR route HTTP 200 with correct magic bytes.
- Desktop EXE rebuilt from current source with PyInstaller; `py_compile` and registry checks pass. The packaged-window smoke script could not find a window in this headless session, so GUI rendering is **not** claimed for this rebuild.
- Detached services: `ops\start_services.py` leaves 8787/8789 healthy after its parent exits.
- Live tunnel publisher: `ops\start_tunnel.py` rewrites URL files/manifest and regenerates QR sheets; quick tunnels are ephemeral and must be restarted after a reboot.

Remaining hard blockers are unchanged: Cloudflare Pages still serves 13.23/build 36 (authenticated dashboard deployment required), the signed IPA requires macOS CI with Apple secrets, and the Android APK remains a WebView shell because Kotlin/Compose/Gradle artifacts are not available offline.
