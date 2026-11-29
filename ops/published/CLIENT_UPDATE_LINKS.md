# Client update links — v13.39 build 52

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

## QR download links — current live session

- APK QR: `ops\published\QR-APK-13.39-build52.png`
- Desktop ZIP QR: `ops\published\QR-DESKTOP-13.39-build52.png`
- Universal update page QR: `ops\published\QR-UNIVERSAL_UPDATE-13.39-build52.png`
- Machine-readable links and hashes: `ops\published\QR-LINKS.json`

Current origin: `https://harold-dealers-refrigerator-und.trycloudflare.com`

The QR images decode to the APK, desktop ZIP, and `/u` update page on that
origin. This is a quick tunnel, not a permanent host; regenerate the QR images
with `python -B ops\generate_download_qr.py` after refreshing the tunnel.

## iPhone / iPad IPA

No signed IPA exists in this project. A QR link to an IPA is intentionally not
generated because it would be a fake or broken install link. A signed IPA needs
macOS `xcodebuild` plus Apple signing secrets. The native SwiftUI source is
present under `ios-native/`, but it cannot be compiled or signed on this Windows
host.
