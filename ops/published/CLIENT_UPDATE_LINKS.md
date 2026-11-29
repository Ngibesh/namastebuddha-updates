# Client update links — v13.40 build 53

## Source restore (next laptop)

- Repository: `https://github.com/Ngibesh/namastebuddha-updates.git`
- Branch: `master`
- Milestone commit: release source commit on `master` with message `Release v13.40 build 53`

```text
git clone https://github.com/Ngibesh/namastebuddha-updates.git F:\NamasteBuddhaERP
cd F:\NamasteBuddhaERP
python -B ops\start_services.py
python -B ops\ensure_tunnel.py 5
```

## ACER / client laptop setup

- Shortcut: `F:\NamasteBuddhaERP\ops\published\ACER client laptop setup - v13.40 build 53.lnk`
- Verified ZIP: `F:\NamasteBuddhaERP\ops\published\NamasteBuddha-desktop-v13.40-build53.zip`
- ZIP SHA-256: `8CBE5437049EF24E4FDC7C4897B282EFB835B3B9E9378747834C586FA294096C` (94,980,542 bytes)

Open the shortcut, extract the ZIP, and run `NamasteBuddha.exe`. Installation is
not silent: Windows requires the user to confirm replacement of an existing app.

Refresh or recreate the shortcut at any time with:

```text
python -B ops\update_client_laptop.py
```

The helper reads `ops\published\update_manifest.json`, verifies the ZIP hash,
and writes only on `F:`.

## Android and iOS

The signed update manifest is `ops\published\update_manifest.json`. Clients read
the current HTTPS origin from the signed address-book mechanism; the origin is
transport only and is never shown as a setup field in the app.

The Cloudflare Pages address `https://namaste-buddha-updates.pages.dev/update_manifest.json`
is still stale (build 36). It must not be offered as an update until a scoped
Cloudflare token is supplied and live publication succeeds. The mobile and
desktop clients therefore reject stale manifests and report "No update
available" instead of attempting a failed install.

## Permanent download links — v13.40 build 53

- Release page: `https://github.com/Ngibesh/namastebuddha-updates/releases/tag/v13.40-build53`
- APK: `https://github.com/Ngibesh/namastebuddha-updates/releases/download/v13.40-build53/NamasteBuddha.apk`
- Desktop ZIP: `https://github.com/Ngibesh/namastebuddha-updates/releases/download/v13.40-build53/NamasteBuddha-desktop-v13.40-build53.zip`

These GitHub release assets are permanent and do not return Cloudflare error
1033. Account-less Cloudflare quick tunnels can rotate, so client downloads and
QR codes do not depend on them. The live origin is used only for API transport
and is never shown as a setup field in any client.

- APK QR: `ops\published\QR-APK-v13.40-build53.png`
- Desktop ZIP QR: `ops\published\QR-DESKTOP-v13.40-build53.png`
- Release-page QR: `ops\published\QR-UNIVERSAL_UPDATE-v13.40-build53.png`
- APK QR, same Wi-Fi: `ops\published\QR-APK_LAN-v13.40-build53.png`
- Desktop ZIP QR, same Wi-Fi: `ops\published\QR-DESKTOP_LAN-v13.40-build53.png`
- Machine-readable links and hashes: `ops\published\QR-LINKS.json`
- Printable sheet: `ops\published\DOWNLOAD-QR-SHEET.html`

Same-Wi-Fi links are stable while this laptop is running:

- `ops\published\ACER update LAN.url`
- `ops\published\Android APK LAN.url`

Internet fallbacks now point at the permanent GitHub assets:
`ACER update internet.url`, `Android APK internet.url`, and
`Universal update internet.url`.

For the ACER/client laptop, the fastest reliable setup remains the local verified
ZIP `ops\published\NamasteBuddha-desktop-v13.40-build53.zip` or the same-Wi-Fi
link while this laptop is running.

## Phone migration

The installed legacy app is `com.namastebuddha.app`, signed with the Android
Debug key. The final native APK is `com.namastebuddha.nativeapp`, signed with
`CN=Namaste Buddha ERP`. Android cannot replace one package/signature with the
other. On the phone: uninstall the legacy app, scan the open APK QR (or use the
permanent APK link), install the native APK, then verify icon, native UI,
offline unlock, queued replay, update checks, QR, search and OneDrive behavior.

## iPhone / iPad IPA

No signed IPA exists in this project. A QR link to an IPA is intentionally not
generated because it would be a fake or broken install link. A signed IPA needs
macOS `xcodebuild` plus Apple signing secrets. The native SwiftUI source is
present under `ios-native/`, but it cannot be compiled or signed on this Windows
host.

## Verified release state — 2026-11-29

- APK SHA-256: `BE54FE3F9BD41D4740A6C922ED6F16B6E63A2726FEADEB05C5CAEA57BB5E711F` (22,347,549 bytes), signed `CN=Namaste Buddha ERP`, v2/v3, package `com.namastebuddha.nativeapp`, version `13.40` / build `53`.
- Desktop EXE SHA-256: `E97223EB74AD73BD486BB703310EE49087CF3CB0D0EE213709AC70ABD31F4A81`; desktop ZIP SHA-256: `8CBE5437049EF24E4FDC7C4897B282EFB835B3B9E9378747834C586FA294096C` (94,980,542 bytes).
- Release QA: `final_regression.py` `TOTAL 325 FAILURES 0`; live native, desktop, new-UI, iOS contract, path hygiene, Android core, Android security, release pipeline, desktop update, QR, icon and wrapper gates all `FAILURES 0`/`OK`.
- The live origin is hidden transport only. Account-less tunnels can rotate, so client downloads use the permanent GitHub assets above.
- Still outstanding: Cloudflare Pages publication (scoped token required), signed IPA/macOS CI, ntfy address-book publication (HTTP 429), Graph/OneDrive owner E2E, and the one-time phone migration. These are not claimed as deployed.
