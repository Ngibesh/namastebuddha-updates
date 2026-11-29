# Client update links — v13.41 build 54

## Source restore (next laptop)

- Repository: `https://github.com/Ngibesh/namastebuddha-updates.git`
- Branch: `master`
- Remote milestone commit `68fa6f7` is stale (`Release v13.40 build 53`); final v13.41/build54 source, state and documentation are being finalized locally.

```text
git clone https://github.com/Ngibesh/namastebuddha-updates.git F:\NamasteBuddhaERP
cd F:\NamasteBuddhaERP
python -B ops\start_services.py
python -B ops\ensure_tunnel.py 5
```

## ACER / client laptop setup

- Shortcut: `F:\NamasteBuddhaERP\ops\published\ACER client laptop setup - v13.41 build 54.lnk`
- Verified ZIP: `F:\NamasteBuddhaERP\ops\published\NamasteBuddha-desktop-v13.41-build54.zip`
- ZIP SHA-256: `CB127AF54169DB6DA5B9751593FD59A333A4A5D352E837CB80694C824E0FC161` (94,979,225 bytes)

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

## Permanent download links — v13.41 build 54

- Release page: `https://github.com/Ngibesh/namastebuddha-updates/releases/tag/v13.41-build54`
- APK: `https://github.com/Ngibesh/namastebuddha-updates/releases/download/v13.41-build54/NamasteBuddha.apk`
- Desktop ZIP: `https://github.com/Ngibesh/namastebuddha-updates/releases/download/v13.41-build54/NamasteBuddha-desktop-v13.41-build54.zip`

These GitHub release assets are permanent and do not return Cloudflare error
1033. Account-less Cloudflare quick tunnels can rotate, so client downloads and
QR codes do not depend on them. The live origin is used only for API transport
and is never shown as a setup field in any client.

- APK QR: `ops\published\QR-APK-13.41-build54.png`
- Desktop ZIP QR: `ops\published\QR-DESKTOP-13.41-build54.png`
- Release-page QR: `ops\published\QR-UNIVERSAL_UPDATE-13.41-build54.png`
- APK QR, same Wi-Fi: `ops\published\QR-APK_LAN-13.41-build54.png`
- Desktop ZIP QR, same Wi-Fi: `ops\published\QR-DESKTOP_LAN-13.41-build54.png`
- Machine-readable links and hashes: `ops\published\QR-LINKS.json`
- Printable sheet: `ops\published\DOWNLOAD-QR-SHEET.html`

Same-Wi-Fi links are stable while this laptop is running:

- `ops\published\ACER update LAN.url`
- `ops\published\Android APK LAN.url`

Internet fallbacks now point at the permanent GitHub assets:
`ACER update internet.url`, `Android APK internet.url`, and
`Universal update internet.url`.

For the ACER/client laptop, the fastest reliable setup remains the local verified
ZIP `ops\published\NamasteBuddha-desktop-v13.41-build54.zip` or the same-Wi-Fi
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

- APK SHA-256: `72547BFA0C98AF87A1C1E8970438116C48CB0CDB9CE1ABBFE513FDEAE599D3A4` (22,761,304 bytes), signed `CN=Namaste Buddha ERP`, v2/v3, package `com.namastebuddha.nativeapp`, version `13.41` / build `54`.
- Desktop EXE SHA-256: `99E2D549B04B18E382334721FBB29D3179FEAC0E13AB97F7D3DA636F45A8EED8`; desktop ZIP SHA-256: `CB127AF54169DB6DA5B9751593FD59A333A4A5D352E837CB80694C824E0FC161` (94,979,225 bytes).
- Release QA evidence captured on 2026-11-29 after the desktop rebuild: `final_regression.py` `TOTAL 328 FAILURES 0`; `verify_live_tunnel_native.py` `FAILURES 0` after one transport-only origin retry; `verify_server_links.py` `FAILURES 0`; desktop live ZIP hash match; 14 local/source gates with `FAILURES 0`, including QR, new-UI, iOS contract, path hygiene, Android core/security, release pipeline, desktop update, icon, wrapper scan and iOS signing workflow.
- The live origin is hidden transport only. Account-less tunnels can rotate, so client downloads use the permanent GitHub assets above.
- Full clean suite after rebuild/republish: `python -B ops\run_full_qa_v54.py --fresh-tunnel` -> `QA_SUITE_TESTS 17 FAILURES 0` on 2026-11-29 (`ops/qa_tmp/full_qa_final_clean.log`).
- Source commit `4fab3d42c7e6365cbbdbdcfb84d53a2360d538a3` is pushed to `master`.
- Still outstanding: Cloudflare Pages publication (scoped token required), signed IPA/macOS CI, ntfy address-book publication (HTTP 429), Graph/OneDrive owner E2E, and the one-time phone migration. These are not claimed as deployed.
