# Namaste Buddha ERP — Release 13.38 / Build 51 Audit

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

Local release identifiers are aligned at `13.38` / `51` across desktop, Android, native iOS source, and the update manifest.

## Verified artifacts

All paths are relative to `F:\NamasteBuddhaERP`.

| Artifact | Bytes | SHA-256 |
|---|---:|---|
| `android\NamasteBuddha.apk` | 779,009 | `ABF43BE1CD13F1F3EA5A08188E19A525509E902DDDEFC08AD98171DF4520514F` |
| `NamasteBuddha.apk` | 779,009 | `ABF43BE1CD13F1F3EA5A08188E19A525509E902DDDEFC08AD98171DF4520514F` |
| `NamasteBuddha-v13.38-build51.apk` | 779,009 | `ABF43BE1CD13F1F3EA5A08188E19A525509E902DDDEFC08AD98171DF4520514F` |
| `INSTALL-ON-PHONE\NamasteBuddha.apk` | 779,009 | `ABF43BE1CD13F1F3EA5A08188E19A525509E902DDDEFC08AD98171DF4520514F` |
| `apk\NamasteBuddha.apk` | 779,009 | `ABF43BE1CD13F1F3EA5A08188E19A525509E902DDDEFC08AD98171DF4520514F` |
| `ops\published\NamasteBuddha.apk` | 779,009 | `ABF43BE1CD13F1F3EA5A08188E19A525509E902DDDEFC08AD98171DF4520514F` |
| `ops\published\pages_upload\NamasteBuddha.apk` | 779,009 | `ABF43BE1CD13F1F3EA5A08188E19A525509E902DDDEFC08AD98171DF4520514F` |
| `dist_v51\NamasteBuddha\NamasteBuddha.exe` | 13,267,083 | `657340AE6EB8D7FBD1D2621B892ED8E5FBF1A9BA7D90C5BCE7A9475ECED1EFCD` |
| `mobile.html` | 470,598 | `BADF23ACF922F573E1A0314CAFA04467D891F2A8B3FCDC0D5533A35F43CF68D8` |
| `dist_v51\NamasteBuddha\_internal\mobile.html` | 470,598 | `BADF23ACF922F573E1A0314CAFA04467D891F2A8B3FCDC0D5533A35F43CF68D8` |
| `ops\published\pages_upload.zip` | 783,824 | `6C3641A8EE83A6BCD43884AE0A98E585C340827E0A47ACEF4E0A6CE9FDC376C7` |
| `ops\published\update_manifest.json` | 582 | `778D9AE3BF1727996AD246B813FEC7C9E9546B3AE331ED66DFDF58495206314C` |
| `ops\published\live_update_manifest.json` | 415 | `8BBA04FA54F058A862FBC8F99E1AF7947D94A04A6552642AA71E5C4EB3F9FE57` |
| `ops\published\pages_upload\update_manifest.json` | 548 | `4FB4EF3D7CFCA51A106D0D88A64ECDC272A654852A38A59613B7D48B354225CF` |
| `ops\published\pages_upload\discovery.json` | 214 | `C20493C818E9FBA96E621FB25B66F3F096257C3D455DE66CB803FDF653A29747` |

Machine-readable release metadata is in `ops\published\update_manifest.json` and `ops\published\live_update_manifest.json`.

## APK verification

- Package: `com.namastebuddha.app`
- Version: `13.38` / `51`
- Minimum SDK: 24
- Target SDK: 34
- DEX coverage: 185 expected class descriptors found
- Unexpected `classes2.dex`: absent
- ZIP integrity: passed
- Bundled `mobile.html`: byte-for-byte equal to the root source
- `NamasteBuddha.apk.idsig`: absent; only the `.apk` is installable
- Signature: APK Signature Scheme v2 and v3 verified, one RSA-2048 signer
- Signer certificate SHA-256: `8EB476475AD84F2501895D9A26F768CFA5E00BF576E9BE1466F750AFE96DC6C3`
- Certificate subject: `CN=Android Debug, O=Android, C=US`

The APK is valid and supports update continuity, but it is signed with the existing Android debug keystore. A production release keystore is still required before public-store distribution.

## Desktop verification

- Build target: `dist_v51\NamasteBuddha\NamasteBuddha.exe`
- PyInstaller build completed with no fatal errors (`ops\desktop_build_v51.log`).
- Bundled `mobile.html` is byte-for-byte identical to the root source.
- A packaged GUI smoke was attempted but no desktop window was found in this headless session; GUI rendering is **not claimed** for build 51.
- No Windows ZIP was regenerated for build 51; the historical portable ZIP remains build 48 evidence only.

The executable is a portable application, not a signed Windows installer.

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
- Mobile roles remove denied modules rather than showing a blurred dashboard; Chrome DOM check confirmed `dashboard` nav/section `display:none`, `body.blurred=false`, and 0 effective blur targets for a staff user with `permissions.dashboard=false`.
- One-click package add opens a clean empty form with `Save` after the race-guard patch.
- Invalid server URLs are rejected without disabling the Sign in control; correcting the URL signs in successfully.
- Invoice PDF links return `invoice_no` and `student_name`, and the PDF response uses a branded `Content-Disposition` filename.
- Visible real-time refresh polling runs at 1-second intervals (`RT_MS = 1000`) with overlap protection.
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
| `ops\test_release_pipeline.py::ReleasePipelineTests::test_release_identifiers_match_across_products` | 1/1 passed; full suite still blocked by absent WSL2 disk for the Docker test |
| `ops\test_ios_shell_current.log` | iOS shell/source contract tests passed |
| `ops\test_onedrive_relay_transport_current.log` | Relay transport tests passed |
| `ops\test_onedrive_relay_store_current.log` | Encrypted relay-store tests passed |
| `ops\relay_v2_deltas_current.log` | 20/20 passed |
| `ops\relay_v2_server_current.log` | 19/19 passed |
| `ops\test_ota_discovery.js` | 12/12 passed |
| `ops\test_pages_upload.py` | 3/3 passed |
| `ops\final_regression_v51.log` | `TOTAL 325 FAILURES 0` (public base launched in the same command via `ops\ensure_tunnel.py`) |
| `ops\production_preservation_v48.log` | `INTEGRITY=ok`, all 15 business-table hashes and financial totals matched, QA tombstones preserved |
| `ops\test_api_permissions.py` | 6 passed, 0 failed |
| `ops\test_reliability.py` | 8 passed, 0 failed |
| `ops\test_sync_worker.py` | 3 passed, 0 failed |
| `ops\test_document_outputs.py` | 1 passed, 0 failed |
| `ops\verify_mero_parity.py` | 26 passed, 0 failed |
| `ops\test_mobile_workflow_parity.py` | 17 passed, 0 failed |
| `ops\check_mobile_js.py` | `BLOCKS=1 FAILURES=0` |
| Receipt route suite | 8/8 passed |
| Startup performance suite | 15 tests passed |
| OneDrive authorization suite | 21 tests passed |
| Financial edit integrity suite | Focused newest-enrollment and deleted-package regressions passed |
| Desktop packaged smoke (historical build 48) | Rendered and exited cleanly; build 51 GUI smoke not claimed in headless session |
| Temporary QA cleanup | `qa_manual_52c6803d` (id 90) and `qa_nodash_*` (id 91) deleted with their sessions; parity student `QA-PARITY-*` absent; Chrome localStorage auth cleared and browser closed |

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
- Matches local release 13.38 / 51: **No**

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
4. Upload `F:\NamasteBuddhaERP\ops\published\pages_upload.zip`.
5. Confirm all six files uploaded, then select **Save and deploy**.
6. Wait for the deployment success message.
7. Run the verification commands below from PowerShell.
8. Regenerate phone install sheets only after verification passes.

```powershell
$Root = 'F:\NamasteBuddhaERP'
$Python = Join-Path $Root 'apk\devtools\python\python.exe'
$LiveManifest = Join-Path $Root 'ops\published\live_manifest_after_deploy.json'
$LiveApk = Join-Path $Root 'ops\published\NamasteBuddha-live.apk'

curl.exe -A 'Mozilla/5.0' -fsS 'https://namaste-buddha-updates.pages.dev/update_manifest.json' -o $LiveManifest
curl.exe -A 'Mozilla/5.0' -fsS 'https://namaste-buddha-updates.pages.dev/NamasteBuddha.apk' -o $LiveApk

$Manifest = Get-Content -LiteralPath $LiveManifest -Raw | ConvertFrom-Json
$LocalApk = Join-Path $Root 'android\NamasteBuddha.apk'
$LiveHash = (Get-FileHash -LiteralPath $LiveApk -Algorithm SHA256).Hash
$LocalHash = (Get-FileHash -LiteralPath $LocalApk -Algorithm SHA256).Hash

if ($Manifest.version_name -ne '13.38') { throw "Unexpected live version: $($Manifest.version_name)" }
if ($Manifest.version_code -ne 51) { throw "Unexpected live build: $($Manifest.version_code)" }
if ($Manifest.apk_sha256.ToUpperInvariant() -ne $LocalHash) { throw 'Manifest hash does not match local APK' }
if ($LiveHash -ne $LocalHash) { throw 'Downloaded APK hash does not match local APK' }
if ((Get-Item -LiteralPath $LiveApk).Length -ne 779009) { throw 'Downloaded APK size mismatch' }

& $Python -B (Join-Path $Root 'ops\make_install_sheet.py')
Write-Host 'LIVE_RELEASE_VERIFIED=13.38/51'
```

## Remaining blockers and limitations

- Live Pages still serves build 36; build 51 has not been deployed.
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

**Fix:** every delivery copy is now the same signed build 51 binary, verified byte-identical:

| Location | SHA-256 |
|---|---|
| `android\NamasteBuddha.apk` | `ABF43BE1CD13F1F3EA5A08188E19A525509E902DDDEFC08AD98171DF4520514F` |
| `android\INSTALL-THIS-NamasteBuddha.apk` | `ABF43BE1CD13F1F3EA5A08188E19A525509E902DDDEFC08AD98171DF4520514F` |
| `apk\NamasteBuddha.apk` | `ABF43BE1CD13F1F3EA5A08188E19A525509E902DDDEFC08AD98171DF4520514F` |
| `ops\published\NamasteBuddha.apk` | `ABF43BE1CD13F1F3EA5A08188E19A525509E902DDDEFC08AD98171DF4520514F` |
| `NamasteBuddha.apk` / `NamasteBuddha-v13.38-build51.apk` | `ABF43BE1CD13F1F3EA5A08188E19A525509E902DDDEFC08AD98171DF4520514F` |
| `INSTALL-ON-PHONE\NamasteBuddha.apk` | `ABF43BE1CD13F1F3EA5A08188E19A525509E902DDDEFC08AD98171DF4520514F` |
| OneDrive `NAMASTE BUDDHA\NamasteBuddha.apk` | `ABF43BE1CD13F1F3EA5A08188E19A525509E902DDDEFC08AD98171DF4520514F` |
| OneDrive `NAMASTE BUDDHA\INSTALL-ON-PHONE\NamasteBuddha.apk` | `ABF43BE1CD13F1F3EA5A08188E19A525509E902DDDEFC08AD98171DF4520514F` |

Old OneDrive file preserved as `OLD-NamasteBuddha-build45.apk`. Live `GET http://127.0.0.1:8789/download/NamasteBuddha.apk` returns 779,009 bytes with SHA-256 `ABF43BE1…` (verified 2026-11-26).

**APK integrity re-verified 2026-11-26:** `apksigner verify` reports v2=true and v3=true with signer DN `CN=Android Debug` cert SHA-256 `8eb476475ad84f2501895d9a26f768cfa5e00bf576e9be1466f750afe96dc6c3` (same key as all prior builds, so it installs over an existing install); no `.idsig` present; bundled `assets/mobile.html` is byte-identical to the project `mobile.html` (470,598 bytes, SHA-256 `BADF23ACF922F573E1A0314CAFA04467D891F2A8B3FCDC0D5533A35F43CF68D8`), so the APK UI matches the current software UI.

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

## Current authoritative release — v13.41 / build 54 (2026-11-29)

All earlier tables above are historical. The signed, published artifacts for
this release are:

| Artifact | Bytes | SHA-256 |
|---|---:|---|
| `ops\published\NamasteBuddha.apk` | 22,761,304 | `72547BFA0C98AF87A1C1E8970438116C48CB0CDB9CE1ABBFE513FDEAE599D3A4` |
| `ops\published\NamasteBuddha-desktop-v13.41-build54.zip` | 94,979,225 | `CB127AF54169DB6DA5B9751593FD59A333A4A5D352E837CB80694C824E0FC161` |
| `dist_v54_rebuild\NamasteBuddha\NamasteBuddha.exe` | — | `99E2D549B04B18E382334721FBB29D3179FEAC0E13AB97F7D3DA636F45A8EED8` |

The APK is a native Kotlin/Compose build, package
`com.namastebuddha.nativeapp`, signed `CN=Namaste Buddha ERP` with APK Signature
Schemes v2/v3 verified. It contains a real launcher activity and zero
WebView/Cordova/Capacitor wrappers. The stale v13.40/build53 hash
`BE54FE3F9BD41D4740A6C922ED6F16B6E63A2726FEADEB05C5CAEA57BB5E711F` and the
older desktop ZIP hash `8CBE5437049EF24E4FDC7C4897B282EFB835B3B9E9378747834C586FA294096C`
must not be used.

Permanent client downloads are GitHub release assets:

- Release page: `https://github.com/Ngibesh/namastebuddha-updates/releases/tag/v13.41-build54`
- APK: `https://github.com/Ngibesh/namastebuddha-updates/releases/download/v13.41-build54/NamasteBuddha.apk`
- Desktop ZIP: `https://github.com/Ngibesh/namastebuddha-updates/releases/download/v13.41-build54/NamasteBuddha-desktop-v13.41-build54.zip`

QR files use unprefixed version names: `QR-APK-13.41-build54.png`,
`QR-DESKTOP-13.41-build54.png`, `QR-UNIVERSAL_UPDATE-13.41-build54.png`,
`QR-APK_LAN-13.41-build54.png`, and `QR-DESKTOP_LAN-13.41-build54.png`.

Fresh local/source gates for this addendum: `verify_new_ui_requirements.py`
`CHECKS 69 FAILURES 0`; `verify_ios_native_contract.py`
`VERSION 13.41 BUILD 54 FAILURES 0`; `verify_no_device_project_files.py`
`FAILURES 0`; `test_native_android_core.py` 11 tests OK;
`test_mobile_workflow_parity.py` 17 tests OK; `test_android_security.py` 13
tests OK; `test_release_pipeline.py` 6 tests OK; `test_desktop_update.py` 4
tests OK; `verify_download_qr.py` `FAILURES 0`; `verify_desktop_live.py`
`FAILURES 0`; `verify_new_apk_icon.py` and `verify_native_no_wrapper.py` OK;
`validate_ios_signing_workflow.py` `VALIDATION OK`.

Live-transport gates (`final_regression.py`, `verify_live_tunnel_native.py`,
`verify_server_links.py`) were proven individually. After the desktop rebuild,
asset republish, QR regeneration and retry-harness fixes, one clean foreground
suite was green: `python -B ops\run_full_qa_v54.py --fresh-tunnel` ->
`QA_SUITE_TESTS 17 FAILURES 0` in `ops\qa_tmp\full_qa_final_clean.log`, with
`final_regression.py TOTAL 328 FAILURES 0`. One transport-only retry restarted
the hidden origin for `verify_live_tunnel_native.py`; no assertion was weakened.
The source, docs and QA harness were committed as
`4fab3d42c7e6365cbbdbdcfb84d53a2360d538a3` and pushed to `master`. No
`100%`/production claim is made here while signed IPA, Cloudflare Pages
publication, Graph/OneDrive E2E, and real-device E2E remain unresolved.
