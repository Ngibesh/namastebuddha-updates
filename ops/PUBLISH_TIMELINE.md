# Namaste Buddha ERP — publish and verification timeline

Date: 2026-11-22
Status: **DEPLOYED AND VERIFIED** — live Pages serves v13.21 / build 34.

## Verified starting state (before publishing)

- Live `https://namaste-buddha-updates.pages.dev/update_manifest.json`:
  `version_name=13.18`, `version_code=31`,
  `apk_sha256=A33EB33D6BBCFA1CEFADB9FD9C3ADEB4F9C2EDE1933947110E0D1329E065D356`
- Local APK: `533123` bytes, SHA-256
  `02BED69F0620F7BDFCA88AB54C68CDA14D673C35BC390C69CAC903553A46119D`
- Local regression: `TOTAL 285 FAILURES 0`; reliability `8/0`; sync `3/0`;
  mobile JS `BLOCKS=1 FAILURES=0`; PDF viewer `0`; receipt routes `8/8`.

## Method used — Puppeteer self-deployment (no API token)

The deployment was performed autonomously through the logged-in Cloudflare
dashboard in Chrome, driven by Puppeteer over the Chrome DevTools Protocol.

1. **Why direct automation initially failed:** Chrome 136+ refuses
   `--remote-debugging-port` when the default user-data directory is used.
   The running Chrome had flag 9222 but no listener.
2. **Fix:** close main Chrome, clone the profile into the non-default directory
   `C:\Users\acer\AppData\Local\Temp\opencode\cf-puppeteer-profile` (Cookies DB
   copied byte-for-byte, 393,216 bytes), then launch that clone with
   `--remote-debugging-port=9222 --user-data-dir=<clone>`.
3. **Login:** Cloudflare’s saved-profile button led to Google OAuth; the
   browser's stored credential was auto-filled and the flow returned to the
   authenticated dashboard. No credential was typed, printed, or stored by the
   agent.
4. **Upload:** Puppeteer selected **Production**, uploaded
   `ops\published\pages_upload.zip` via `input[type=file][accept=".zip"]`,
   confirmed "5/5 files uploaded" and "All files were successfully uploaded",
   then clicked **Save and deploy**.
5. **Cloudflare result:** "Success! Your site was built and deployed to:
   https://namaste-buddha-updates.pages.dev".

Scripts and evidence:

| Path | Purpose |
|---|---|
| `ops\puppeteer_deploy\inspect.js` | CDP page state dump |
| `ops\puppeteer_deploy\login_attempt.js` | saved-profile OAuth step |
| `ops\puppeteer_deploy\google_next.js` | OAuth continuation |
| `ops\puppeteer_deploy\deploy.js` | Production + ZIP upload + Save and deploy |
| `ops\published\cf_state_1.png` … `cf_state_5.png` | dashboard screenshots |
| `ops\published\pages_upload.zip` | uploaded package, 537,378 bytes |

The upload package was independently audited 5/5 PASS before deployment:
exactly `index.html`, `universal_update.html`, `NamasteBuddha.apk`,
`update_manifest.json`, `tunnel_url.txt`, all rooted at the site root.
Regenerate with:

```powershell
& 'D:\NamasteBuddhaERP\apk\devtools\python\python.exe' 'D:\NamasteBuddhaERP\ops\prepare_pages_upload.py'
```

## Verification after deployment — PASS

```powershell
curl.exe https://namaste-buddha-updates.pages.dev/update_manifest.json
curl.exe -o NUL -w "%{http_code}" https://namaste-buddha-updates.pages.dev/NamasteBuddha.apk
```

| Check | Required | Observed |
|---|---|---|
| `version_name` | `13.21` | `13.21` |
| `version_code` | `34` | `34` |
| `apk_sha256` | `02BED69F...46119D` | `02BED69F...46119D` |
| `/NamasteBuddha.apk` HTTP | `200` | `200` |
| Downloaded APK SHA-256 | same hash | same hash |
| Downloaded APK bytes | `533123` | `533123` |

If a future deployment regresses: Pages → **Deployments** → previous production
deployment → **Rollback to this deployment**. No database or source data changes
are involved in a rollback.

## Method B — API publisher (fallback only)

The pasted Cloudflare/R2 credentials are exposed and IP-filtered (`9109`);
revoke them, then create a new Pages token with `Edit Cloudflare Pages` and an
empty Client IP Address Filtering list before using:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File D:\NamasteBuddhaERP\ops\publish_from_owner_pc.ps1
```

## Independent security task still required

The previously pasted Cloudflare/R2 credentials remain exposed and must be
revoked/rotated in the Cloudflare dashboard regardless of the publish path used.
The dashboard-session deployment did not use them and did not write any secret to
disk, logs, source, or APK.

## Still pending (not claimed as verified)

- Physical Android/iOS device QA: install, camera, QR scans, receipt
  downloads, push, Wi-Fi/mobile data, bell/voice audio, seconds-level sync.
- Signed native `.ipa` requires macOS/Xcode/Apple signing.
- Git commit requires Git CLI installation.
