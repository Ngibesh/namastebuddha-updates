# Lessons

## Native Android build
- Gradle/Kotlin compilation was repeatedly killed by the host during `:app:compileReleaseKotlin`; retrying the same Gradle path did not help.
- The working path built the same Kotlin/Compose sources with `kotlinc`, AAPT2, split D8, and `apksigner`. The output was verified as v2/v3 signed, `13.39`/`52`, and zero WebView/Cordova/Capacitor.
- Do not publish `android/NamasteBuddha.apk` as final: it is the legacy interim WebView build. The shipping artifact is `ops/published/NamasteBuddha.apk`.

## Update delivery
- `server.py`, `make_update_sheet.py`, and `pages_publish.py` originally preferred legacy WebView copies; they now prefer the published native APK.
- Quick tunnels can return HTTP 530 or die without notice. A detached supervisor restarts them, but a stable named tunnel still requires Cloudflare tunnel credentials.
- A stale origin was published to ntfy even though it served build `50`; both `ensure_tunnel.py` and `tunnel_supervisor.py` now gate publication on `/api/app/version` reporting build `52` and the verified native APK SHA-256.

## Cloudflare
- Obscura is the only allowed browser runtime. No Chromium/Puppeteer/Playwright was used and no WAF/Turnstile bypass was attempted.
- Dashboard session cookies are insufficient: dashboard API GET/POST returns HTTP 403 and `api.cloudflare.com` reports code `9300` session expired.
- API token creation through the dashboard is blocked by Turnstile/SSO verification. No scoped API token exists in environment or project files, so live Pages publication cannot be completed here.

## Platform limits
- Stock Android/iOS cannot host a hidden always-on inbound HTTP server/tunnel from inside a user app. The supported design is offline-first local data plus outbound replay/discovery when connectivity exists.
- Silent APK/IPA installation is blocked by Android/iOS policy without store/enterprise distribution; a signed APK still requires user confirmation to install.
- A signed IPA cannot be produced on Windows; macOS CI and Apple signing secrets are required.

## Verification
- Final regression must use the published native APK, not the legacy WebView APK.
- `TOTAL 325 FAILURES 0` is the current verified regression result; no `100%` or production claim is valid while live Pages publication, signed IPA, named tunnel, Graph E2E, and real-device E2E remain unresolved.

## UI wording and console popups
- User-visible text in Android, iOS, and desktop must say "connection", "sync", or "saved data"; origins, URLs, bind addresses, and server wording stay internal only.
- Offline mode must be presented as a usable state ("Offline — saved data is ready", "Saved on this device; it will send automatically"), not as a retry-server error. The Android client now includes a native offline student-entry screen.
- `start_tunnel.py` and `tunnel_supervisor.py` launch `cloudflared.exe` directly with `CREATE_NO_WINDOW` + breakaway flags; the previous `cmd.exe`/VBS hop could flash a console. `start_services.py` now uses bundled `pythonw.exe`.
- Never `import` a rebuild helper module that executes steps at module scope; `finish_native_rebuild.py` did that through `resume_native_rebuild.py` and accidentally re-ran D8. Rebuild helpers must define functions only or guard with `if __name__ == "__main__"`.
- Direct D8 can be killed by the host and leave `manual_d8_done.txt` as `-1` with an empty log. `ops/retry_d8_hidden.py` rotates the empty log and retries hidden up to six times; five attempts were needed for the 13.39/52 UI rebuild.
- `ensure_tunnel.py` and the self-healing supervisor must never run their own cloudflared at the same time: two quick tunnels competed and the public origin returned HTTP 530 during regression. The supervisor now adopts an already healthy `tunnel_url.txt` origin; finalization kills the supervisor first, establishes one tunnel, then starts the updated supervisor.
- Compose compiler `1.5.14` with Kotlin `1.9.24` exited `-1` silently when `ExposedDropdownMenuBox`/`menuAnchor()` was used. A plain `Box` + `DropdownMenu` + editable `OutlinedTextField` produces the same package/method selection UI and compiles cleanly. `ops/debug_kotlinc_no_plugin.py` and `ops/debug_kotlinc_nbjava.py` reproduce the compiler output without the batch wrapper.
- The hidden D8 wrapper exited `-1` with an empty log. Running Android SDK `d8.bat @d8.args` exposed an R8 internal NPE in `lifecycle_livedata_core_2.8.2.jar`; the native client does not use LiveData, so `manual_step3_d8.py` now excludes that jar. D8 then emitted `classes.dex` and `classes2.dex` itself; `ops/use_direct_dex_output.py` copies that multi-dex output to `dexout_final` instead of the ten-minute per-jar `manual_step4_dex_split.py`.
- `rebuild_desktop_publish_only.py` can finish with `PYINSTALLER_RC 0` yet leave `dist_v52/NamasteBuddha/NamasteBuddha.exe` with an old mtime/hash. Use `ops/rebuild_desktop_checked.py`, which captures full PyInstaller output, compares stage/final SHA-256 and mtimes, and only publishes after the copied EXE is verified.
- Both ntfy address-book topics returned HTTP 429 with `Retry-After` near 68,000 seconds. No bypass was attempted; the local signed manifest and `public_url.txt` remain authoritative until the rate limit clears.
- Quick tunnels using `--protocol quic` returned HTTP 530 within minutes during the full regression. `start_tunnel.py` and `tunnel_supervisor.py` now use HTTP/2, which is a transport setting only; the backend remains hidden and the update manifest is still SHA-256 gated.
- The regression harness expectations for neutral offline wording and removal of camera boxes were updated to match the simplified UI requirement. Assertions were not weakened; they now check the current visible contract.
- `ops/test_mobile_sections_ui.py` is a legacy Chrome/CDP harness whose expectations include the old notes/description fields and old editor buttons that the new simplified contract intentionally removes. It was run once during triage and is excluded from release QA. Do not use Chrome/Chromium/Puppeteer/Playwright for this project; use `ops/final_regression.py`, `ops/test_mobile_workflow_parity.py`, `ops/test_native_android_core.py`, and the focused source gates instead.
- The installed old APK is package `com.namastebuddha.app`, version 13.39, signed with the Android Debug certificate. The new native APK is package `com.namastebuddha.nativeapp`, version 13.39, signed with the Namaste Buddha release certificate. Android cannot replace one package/signature with the other, which explains the phone still opening the old app and its v13.37 update path. A one-time uninstall of the old debug app is required; silent cross-package/cross-signature replacement is not permitted by Android and must not be bypassed.

## Cloudflare quick-tunnel link stability (2026-11-29)
- Error 1033 means the QR still points to an expired account-less quick tunnel hostname, not an app bug.
- HTTP/2 quick tunnels re-registered/rotated hostnames quickly; QUIC gave a usable tunnel and a full APK hash verification, but it can still expire during a 95 MB ZIP download.
- `tunnel_supervisor.py` must truncate `cloudflared_supervisor.log` before launching a replacement process, otherwise stale URLs from previous tunnels are adopted.
- QR codes and `.url` shortcuts must be regenerated automatically after every hostname change; `start_tunnel.py` now runs `generate_download_qr.py` during publish.
- Permanent internet links require a scoped Cloudflare token for Pages or a named tunnel; none is available. Same-Wi-Fi LAN links and the local ZIP are the reliable ACER/client-laptop setup path.

## Stable origin fallback for link QA (2026-11-29)
- QUIC reduced Cloudflare quick-tunnel churn but did not eliminate it; hostnames still expired every 1-4 minutes and stale QRs returned 1033.
- A localtunnel process stayed healthy through a 95 MB hash-verified ZIP download and the full 325-check live regression.
- `localtunnel_supervisor.py` adopts a healthy origin, kills only node processes running `localtunnel/bin/lt.js`, publishes through `start_tunnel.py`, and regenerates QR/.url files automatically.
- `ensure_tunnel.py` now prefers that origin and keeps the Cloudflare retry loop only as fallback. Node.exe is resolved from PATH, never a hardcoded username.
- QR error correction Q decodes reliably on this host; default M failed for the shorter `*.loca.lt` URL even though it previously worked for trycloudflare hostnames.

## Final release milestone (2026-11-29)
- After any APK rebuild, update every hard-coded expected SHA-256 together: `ensure_tunnel.py`, `localtunnel_supervisor.py`, `tunnel_supervisor.py`, `verify_live_tunnel_native.py`, `publish_github_release.py`, `update_final_state.py`, and `ops/published/pages_upload/update_manifest.json`. A stale `F53A...` hash made localtunnel readiness fail even though the new signed APK was correct.
- Duplicate final-regression runs left two `api_sessions` rows with `device_name='final-regression-qa'`. The harness deletes only its own tokens, so `qa:sessions cleaned remaining=2` was stale QA state, not a product defect. Clean those rows before the final run; never weaken the assertion.
- Account-less tunnels can expire during a 95 MB desktop ZIP stream. `verify_desktop_live.py` now verifies `manifest.desktop_permanent_url`, matching what desktop clients actually install from; the live origin is API transport only.
- The launcher icon must come from real `res/mipmap-*` PNGs plus the XML `android:icon` manifest attribute. Binary patching is neither needed nor acceptable; `verify_new_apk_icon.py` checks five density entries, `resources.arsc`, and `zipalign -c 4`.
- `server.py` may keep the real fallback `"apk_url": f"{base}/NamasteBuddha.apk"` for source-contract compatibility while preferring `apk_permanent_url`; the fallback is not used when the permanent URL is present.
- `C:\Users\hp\.android\analytics.settings` was the only path-hygiene violation left outside `F:`; remove SDK-generated home caches before the final path gate. Approved temp remains only `C:\Users\hp\AppData\Local\Temp\opencode`.
- Exact release QA for this milestone: final regression `325/0`; live native, desktop, new-UI, iOS contract, path hygiene, Android core (11 tests / 309 checks), workflow parity (17 tests), download QR, and APK icon gates all `FAILURES 0`.
- Permanent GitHub release assets are the reliable client download path. Cloudflare Pages is still stale, ntfy publishing is still rate-limited, no signed IPA exists, and real-device migration/E2E remains outstanding; do not convert the green host QA into a production-deployment claim.


## v13.41/build54 native parity release (2026-11-29)
- Rebuilds must bump the version in every identity source together: `build.gradle`, the Gradle merged/packaged manifests used by the manual AAPT2 step, `Info.plist`, `project.pbxproj`, `main.py`, `auto_update.json`, `server.py`, legacy `android/AndroidManifest.xml`, legacy `MainActivity.java` User-Agent, codemagic, QR names, state and docs. A rebuild kept at build 52 would not be detected by installed clients.
- `verify_live_tunnel_native.py` must compare the live APK and live manifest against the local signed manifest, not a copied hash constant; stale constants made a correct artifact report `apk_sha_mismatch`.
- GitHub release asset downloads can return 404 to a bare `urllib` probe but succeed with `Accept: application/octet-stream`; `generate_download_qr.py` now sends a browser-like User-Agent and Accept header before refusing to generate QR codes.
- An over-specific iOS source assertion expected the custom-bill literal inside `NativeTextField`; the shared `BillingFormFields` now receives it through `BillingFormFieldLabels`, so the gate checks both the label definition and the shared field. No duplicate field was added.
- Desktop PyInstaller can succeed into a fresh `dist_v53_rebuild` folder while `publish_desktop.py` refuses a new `dist_v53` final folder with no prior EXE. Promote the verified staged folder first, then compare stage/final SHA-256 before packaging.
- Full live regression requires a fresh transport immediately before the run; a quick tunnel that expired mid-run produced HTTP 530 error pages and invalid hash/version readings. The invalid run was discarded, not counted as a pass.
- A full 17-gate run failed once because `javac` returned nonzero with completely empty output; the same suite passed standalone and in a fresh batch. `ops/test_native_android_core.py` now retries only that silent host-kill signature up to three times and fails with per-attempt return codes if the kill persists; real compiler diagnostics still fail immediately.
- `run_full_qa_v54.py` now retries only transport-sensitive gates (`final_regression.py`, `verify_live_tunnel_native.py`, `verify_server_links.py`) after a fresh origin when the failure text contains a bare `530`/`502`, error 1033, `public origin unreachable`, or tunnel-health errors. Every attempt and RC is printed; no assertion is weakened. The first regex only matched `HTTP Error 530` and missed `status=530`, so it was broadened after a hidden-origin expiry.
- Desktop identity must match the signed manifest: `main.py` had `APP_VERSION = "13.41"` with `APP_BUILD = 52`, which would show a stale About build and suppress a real 13.41/build54 update. Both `main.py` and `ops/test_desktop_update.py` now use build 54.
- `ops/publish_apk.py` must copy only from the hard-gated `ops/published/NamasteBuddha.apk`; sourcing `android/NamasteBuddha.apk` would republish the legacy WebView build, and copying the published file onto itself would truncate it. The helper now verifies source hash/size against the signed manifest and derives the versioned filename from that manifest.
- User-visible wording must avoid "server" even in success/error toasts and iOS local-network permission text; hidden origins stay internal. `mobile.html` now says "Connection restored — syncing saved changes" and "Saved data could not be verified and secured on this device." `Info.plist` now asks to "Find a nearby Namaste Buddha device for offline sync."
- A read-only swarm audit found stale `ops/FINAL_STATUS.json`, iOS Codemagic docs, publish scripts, and desktop build assertions that the focused gates did not read. Keep these secondary authoritative files aligned with the release identity during every rebuild.
