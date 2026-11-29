# Client update links — v13.39 build 52

## Source restore (next laptop)

- Repository: `https://github.com/Ngibesh/namastebuddha-updates.git`
- Branch: `master`
- Milestone commit: `a85cc91`

```text
git clone https://github.com/Ngibesh/namastebuddha-updates.git F:\NamasteBuddhaERP
cd F:\NamasteBuddhaERP
python -B ops\start_services.py
python -B ops\ensure_tunnel.py 5
```

## ACER / client laptop setup

- Shortcut: `F:\NamasteBuddhaERP\ops\published\ACER client laptop setup - v13.39 build 52.lnk`
- Verified ZIP: `F:\NamasteBuddhaERP\ops\published\NamasteBuddha-desktop-v13.39-build52.zip`
- ZIP SHA-256: `7749BEC6709E557D4E374BD8E2BBE6F89A66400D27858032B8398963ACDC93A5`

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

## Permanent download links — v13.39 build 52

- Release page: `https://github.com/Ngibesh/namastebuddha-updates/releases/tag/v13.39-build52`
- APK: `https://github.com/Ngibesh/namastebuddha-updates/releases/download/v13.39-build52/NamasteBuddha.apk`
- Desktop ZIP: `https://github.com/Ngibesh/namastebuddha-updates/releases/download/v13.39-build52/NamasteBuddha-desktop-v13.39-build52.zip`

These GitHub release assets are permanent and do not return Cloudflare error
1033. Cloudflare account-less quick tunnels expired every 1–4 minutes, so client
downloads and QR codes no longer depend on them. The live localtunnel origin is
used only for API transport and is never shown as a setup field in any client.

- APK QR: `ops\published\QR-APK-13.39-build52.png`
- Desktop ZIP QR: `ops\published\QR-DESKTOP-13.39-build52.png`
- Release-page QR: `ops\published\QR-UNIVERSAL_UPDATE-13.39-build52.png`
- APK QR, same Wi-Fi: `ops\published\QR-APK_LAN-13.39-build52.png`
- Desktop ZIP QR, same Wi-Fi: `ops\published\QR-DESKTOP_LAN-13.39-build52.png`
- Machine-readable links and hashes: `ops\published\QR-LINKS.json`
- Printable sheet: `ops\published\DOWNLOAD-QR-SHEET.html`

Same-Wi-Fi links are stable while this laptop is running:

- `ops\published\ACER update LAN.url`
- `ops\published\Android APK LAN.url`

Internet fallbacks now point at the permanent GitHub assets:
`ACER update internet.url`, `Android APK internet.url`, and
`Universal update internet.url`.

For the ACER/client laptop, the fastest reliable setup remains the local verified
ZIP `ops\published\NamasteBuddha-desktop-v13.39-build52.zip` or the same-Wi-Fi
link while this laptop is running.

## iPhone / iPad IPA

No signed IPA exists in this project. A QR link to an IPA is intentionally not
generated because it would be a fake or broken install link. A signed IPA needs
macOS `xcodebuild` plus Apple signing secrets. The native SwiftUI source is
present under `ios-native/`, but it cannot be compiled or signed on this Windows
host.

## Verified release state — 2026-11-29

- APK SHA-256: `82443FB8A28134ED6C16A78F9AAEC388E732F014B3A797251FE6A81103952018` (21,951,331 bytes), signed `CN=Namaste Buddha ERP`, v2/v3, package `com.namastebuddha.nativeapp`, version `13.39` / build `52`.
- Desktop ZIP SHA-256: `7749BEC6709E557D4E374BD8E2BBE6F89A66400D27858032B8398963ACDC93A5` (94,975,144 bytes).
- Release QA: `final_regression.py` `TOTAL 325 FAILURES 0`; live native, desktop, UI, iOS contract, path hygiene, Android core, workflow parity, QR and icon gates all `FAILURES 0`.
- The live origin is hidden transport only. Account-less tunnels can rotate, so client downloads use the permanent GitHub assets above.
- Still outstanding: Cloudflare Pages publication (scoped token required), signed IPA/macOS CI, ntfy address-book publication (HTTP 429), Graph/OneDrive owner E2E, and the one-time phone migration from the legacy debug-signed app. These are not claimed as deployed.
