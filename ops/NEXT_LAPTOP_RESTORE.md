# Next laptop / ACER restore — v13.41 build 54

All commands run from `F:\NamasteBuddhaERP` with `python -B`. No file is written
outside `F:` except the pre-approved OpenCode temp directory.

## 1. Start local services

```text
python -B ops\start_services.py
```

Expected: mobile port `8789` and desktop port `8787` both `healthy=true`.

## 2. Prepare a public origin

```text
python -B ops\ensure_tunnel.py 5
```

Expected: `TUNNEL_READY=https://<current-origin>`.

`ensure_tunnel.py` now adopts or starts the self-healing localtunnel supervisor
first. It only falls back to a Cloudflare quick tunnel if Node.js or the bundled
localtunnel tool is unavailable. The HTTPS origin is transport only: it is never
shown as a setup field in the Android, iOS, or desktop client.

## 3. Refresh client links if the origin changed

The supervisor regenerates these automatically when it publishes a new origin:

- `ops\published\QR-LINKS.json`
- `ops\published\DOWNLOAD-QR-SHEET.html`
- `QR-APK-13.41-build54.png`, `QR-DESKTOP-13.41-build54.png`
- `QR-UNIVERSAL_UPDATE-13.41-build54.png`
- same-Wi-Fi QR files for APK and desktop
- `ACER update LAN.url`, `ACER update internet.url`
- `Android APK LAN.url`, `Android APK internet.url`
- `Universal update internet.url`

Manual refresh:

```text
python -B ops\generate_download_qr.py
python -B ops\verify_download_qr.py
```

## 4. Install or update the ACER client laptop

Preferred, no internet required: copy
`ops\published\NamasteBuddha-desktop-v13.41-build54.zip` to the laptop, extract,
and run `NamasteBuddha.exe`. The verified shortcut is
`ops\published\ACER client laptop setup - v13.41 build 54.lnk`.

Verified hashes for this release:

| Artifact | Bytes | SHA-256 |
|---|---:|---|
| `ops\published\NamasteBuddha.apk` | 22,761,304 | `72547BFA0C98AF87A1C1E8970438116C48CB0CDB9CE1ABBFE513FDEAE599D3A4` |
| `ops\published\NamasteBuddha-desktop-v13.41-build54.zip` | 94,979,225 | `CB127AF54169DB6DA5B9751593FD59A333A4A5D352E837CB80694C824E0FC161` |
| `dist_v54_rebuild\NamasteBuddha\NamasteBuddha.exe` | — | `99E2D549B04B18E382334721FBB29D3179FEAC0E13AB97F7D3DA636F45A8EED8` |

Same Wi-Fi: use `ops\published\ACER update LAN.url` while this laptop is running.
Internet fallback: use `ACER update internet.url` only after
`python -B ops\verify_desktop_live.py` passes.

## 5. Android phone

Uninstall the legacy `com.namastebuddha.app` once, then install
`ops\published\NamasteBuddha.apk` (package `com.namastebuddha.nativeapp`,
signature `CN=Namaste Buddha ERP`). Silent cross-signature replacement is not
attempted. Scan `QR-APK-13.41-build54.png` or use `Android APK LAN.url`.

## 6. iPhone / iPad

No signed IPA exists. The SwiftUI source in `ios-native/` is version `13.41`
build `54` and passes the native contract check, but an installable `.ipa`
requires macOS `xcodebuild` and Apple signing secrets. No fake IPA QR is
generated.

## 7. Verify

```text
python -B ops\verify_live_tunnel_native.py
python -B ops\verify_desktop_live.py
python -B ops\final_regression.py
```

Expected: `FAILURES 0` for all three.
