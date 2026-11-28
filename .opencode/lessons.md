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
