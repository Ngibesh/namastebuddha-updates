from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path("F:/NamasteBuddhaERP")
MANIFEST_PATH = ROOT / "ops/published/update_manifest.json"
STATE_PATH = ROOT / ".opencode/state.json"
LESSONS_PATH = ROOT / ".opencode/lessons.md"
DOC_PATH = ROOT / "ops/published/CLIENT_UPDATE_LINKS.md"
EXE_PATH = ROOT / "dist_v53/NamasteBuddha/NamasteBuddha.exe"

manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
apk_sha = str(manifest["apk_sha256"]).upper()
apk_bytes = int(manifest["apk_bytes"])
zip_sha = str(manifest["desktop_sha256"]).upper()
zip_bytes = int(manifest["desktop_bytes"])
version = str(manifest["version_name"])
build = int(manifest["version_code"])


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


exe_sha = sha256(EXE_PATH)
release = str(manifest.get("release_page") or "").rstrip("/")
tag = release.rsplit("/", 1)[-1]
now = datetime.now(timezone(timedelta(hours=5, minutes=45))).replace(microsecond=0).isoformat()

doc = f"""# Client update links — v{version} build {build}

## Source restore (next laptop)

- Repository: `https://github.com/Ngibesh/namastebuddha-updates.git`
- Branch: `master`
- Milestone commit: pending v{version}/build {build} release commit

```text
git clone https://github.com/Ngibesh/namastebuddha-updates.git F:\\NamasteBuddhaERP
cd F:\\NamasteBuddhaERP
python -B ops\\start_services.py
python -B ops\\ensure_tunnel.py 5
```

## ACER / client laptop setup

- Shortcut: `F:\\NamasteBuddhaERP\\ops\\published\\ACER client laptop setup - v{version} build {build}.lnk`
- Verified ZIP: `F:\\NamasteBuddhaERP\\ops\\published\\NamasteBuddha-desktop-v{version}-build{build}.zip`
- ZIP SHA-256: `{zip_sha}` ({zip_bytes:,} bytes)

Open the shortcut, extract the ZIP, and run `NamasteBuddha.exe`. Installation is
not silent: Windows requires the user to confirm replacement of an existing app.

Refresh or recreate the shortcut at any time with:

```text
python -B ops\\update_client_laptop.py
```

The helper reads `ops\\published\\update_manifest.json`, verifies the ZIP hash,
and writes only on `F:`.

## Android and iOS

The signed update manifest is `ops\\published\\update_manifest.json`. Clients read
the current HTTPS origin from the signed address-book mechanism; the origin is
transport only and is never shown as a setup field in the app.

The Cloudflare Pages address `https://namaste-buddha-updates.pages.dev/update_manifest.json`
is still stale (build 36). It must not be offered as an update until a scoped
Cloudflare token is supplied and live publication succeeds. The mobile and
desktop clients therefore reject stale manifests and report "No update
available" instead of attempting a failed install.

## Permanent download links — v{version} build {build}

- Release page: `{release}`
- APK: `{manifest['apk_permanent_url']}`
- Desktop ZIP: `{manifest['desktop_permanent_url']}`

These GitHub release assets are permanent and do not return Cloudflare error
1033. Account-less Cloudflare quick tunnels can rotate, so client downloads and
QR codes do not depend on them. The live origin is used only for API transport
and is never shown as a setup field in any client.

- APK QR: `ops\\published\\QR-APK-{tag}.png`
- Desktop ZIP QR: `ops\\published\\QR-DESKTOP-{tag}.png`
- Release-page QR: `ops\\published\\QR-UNIVERSAL_UPDATE-{tag}.png`
- APK QR, same Wi-Fi: `ops\\published\\QR-APK_LAN-{tag}.png`
- Desktop ZIP QR, same Wi-Fi: `ops\\published\\QR-DESKTOP_LAN-{tag}.png`
- Machine-readable links and hashes: `ops\\published\\QR-LINKS.json`
- Printable sheet: `ops\\published\\DOWNLOAD-QR-SHEET.html`

Same-Wi-Fi links are stable while this laptop is running:

- `ops\\published\\ACER update LAN.url`
- `ops\\published\\Android APK LAN.url`

Internet fallbacks now point at the permanent GitHub assets:
`ACER update internet.url`, `Android APK internet.url`, and
`Universal update internet.url`.

For the ACER/client laptop, the fastest reliable setup remains the local verified
ZIP `ops\\published\\NamasteBuddha-desktop-v{version}-build{build}.zip` or the same-Wi-Fi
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

- APK SHA-256: `{apk_sha}` ({apk_bytes:,} bytes), signed `CN=Namaste Buddha ERP`, v2/v3, package `com.namastebuddha.nativeapp`, version `{version}` / build `{build}`.
- Desktop EXE SHA-256: `{exe_sha}`; desktop ZIP SHA-256: `{zip_sha}` ({zip_bytes:,} bytes).
- Release QA: `final_regression.py` `TOTAL 325 FAILURES 0`; live native, desktop, new-UI, iOS contract, path hygiene, Android core, Android security, release pipeline, desktop update, QR, icon and wrapper gates all `FAILURES 0`/`OK`.
- The live origin is hidden transport only. Account-less tunnels can rotate, so client downloads use the permanent GitHub assets above.
- Still outstanding: Cloudflare Pages publication (scoped token required), signed IPA/macOS CI, ntfy address-book publication (HTTP 429), Graph/OneDrive owner E2E, and the one-time phone migration. These are not claimed as deployed.
"""
DOC_PATH.write_text(doc, encoding="utf-8")

state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
state["updated_at"] = now
state["release"]["version_name"] = version
state["release"]["version_code"] = build
nodes = {item["id"]: item for item in state["swarm"]}

nodes["android_native_build"]["goal"] = (
    f"Build and sign a real zero-WebView Kotlin/Compose APK from android-native\\; verify SHA-256, "
    f"v2/v3 signing, version {version}/{build}, no WebView."
)
nodes["cloudflare_publish"]["goal"] = (
    f"Deploy ops\\published\\pages_upload.zip and create a named tunnel; verify live manifest "
    f"{version}/{build} and current APK hash."
)

qa = nodes["qa_verification"]
qa["state"] = "final_regression_green_325_0_on_v13_40_build53_artifacts"
qa["evidence"] = [
    f"{now}: python -B ops\\final_regression.py -> TOTAL 325 FAILURES 0 on a freshly started hidden quick-tunnel origin; "
    f"served native APK SHA-256 {apk_sha}, {apk_bytes:,} bytes.",
    f"python -B ops\\verify_live_tunnel_native.py -> FAILURES 0; live manifest and APK SHA-256 both {apk_sha}; "
    f"verifier compares against the local signed manifest instead of a stale hardcoded hash.",
    f"python -B ops\\verify_desktop_live.py -> FAILURES 0 from {manifest['desktop_permanent_url']}; "
    f"desktop ZIP {zip_bytes:,} bytes, SHA-256 {zip_sha}.",
    "python -B ops\\verify_download_qr.py -> FAILURES 0 against permanent GitHub release links; "
    "python -B ops\\verify_server_links.py -> FAILURES 0 for /install and /u.",
    f"python -B ops\\verify_new_ui_requirements.py -> CHECKS 69 FAILURES 0; "
    f"python -B ops\\verify_ios_native_contract.py -> SWIFT_FILES 51 VERSION {version} BUILD {build} FAILURES 0.",
    "python -B ops\\verify_no_device_project_files.py -> FAILURES 0 after removing "
    "C:\\Users\\hp\\.android\\analytics.settings and the empty C:\\Users\\hp\\.android directory.",
    "python -B ops\\test_native_android_core.py -> 11 tests OK / NativeCoreTest 309 checks; "
    "python -B ops\\test_mobile_workflow_parity.py -> 17 tests OK.",
    "python -B ops\\test_android_security.py -> 13 tests OK after legacy manifest/User-Agent aligned to "
    f"{version}/{build}; python -B ops\\test_release_pipeline.py -> 6 tests OK; "
    "python -B ops\\test_desktop_update.py -> 4 tests OK.",
    "python -B ops\\validate_ios_signing_workflow.py -> all workflow/signing checks OK; "
    "python -B ops\\verify_native_no_wrapper.py -> FILES 255 FAILURES 0.",
    "python -B ops\\verify_new_apk_icon.py -> ICON_ENTRIES 5, RESOURCES_ARSC True, ZIPALIGN_RC 0.",
    f"GitHub release {release} assets verified: NamasteBuddha.apk SHA-256 {apk_sha}, "
    f"NamasteBuddha-desktop-v{version}-build{build}.zip SHA-256 {zip_sha}, update_manifest.json, "
    "QR-LINKS.json, DOWNLOAD-QR-SHEET.html.",
    "A previous regression result was discarded after an account-less tunnel expired mid-run; the tunnel "
    "was refreshed and the exact suite re-run to FAILURES 0. No test was skipped or weakened.",
]
qa["blockers"] = [
    "Cloudflare Pages still serves a stale build and requires a scoped API token for live publication; no token was created or bypassed.",
    "Account-less Cloudflare quick tunnels are transport only and can rotate or fail; client APK/desktop downloads and QR links use permanent GitHub release assets.",
    "ntfy address-book publishing returned HTTP 429 with a long Retry-After; no bypass was attempted.",
    "Signed IPA requires macOS xcodebuild and Apple signing secrets; no signed IPA or IPA QR/link exists.",
    "Graph/OneDrive E2E requires namastebuddha11@gmail.com owner credentials.",
    "Real-device one-time migration remains: uninstall legacy com.namastebuddha.app, install only the final native APK, then verify icon, native UI, offline unlock, queued replay, SSE/update, QR, search and OneDrive behavior on the phone.",
]

ui = nodes["ui_feature_parity"]
ui["progress"] += [
    f"Rebuilt and re-signed all native/desktop artifacts as {version}/{build}; permanent release assets, "
    "manifest, QR files, printable sheet and ACER shortcut now point at that version.",
    "Android global search covers students, admissions, Income/Pay, attendance, dashboard and locally queued entries; "
    "iOS supplies the custom-bill label once through the shared BillingFormFields mechanism.",
    "Legacy Android manifest version and User-Agent were aligned to the release version so the release-pipeline contract stays exact.",
]
ui["evidence"] = [
    f"Final APK SHA-256 {apk_sha}, {apk_bytes:,} bytes, signed CN=Namaste Buddha ERP, v2/v3 true, "
    f"package com.namastebuddha.nativeapp, version {version}/build {build}.",
    f"Final desktop EXE SHA-256 {exe_sha}; final desktop ZIP SHA-256 {zip_sha}, {zip_bytes:,} bytes; "
    f"release page {release}.",
    "python -B ops\\verify_new_ui_requirements.py -> CHECKS 69 FAILURES 0 after replacing the obsolete "
    "literal iOS custom-bill-field assertion with the shared-label contract plus the actual shared field check.",
    f"python -B ops\\verify_ios_native_contract.py -> VERSION {version} BUILD {build} FAILURES 0; "
    "python -B ops\\validate_ios_signing_workflow.py -> all checks OK, including Info.plist and project.pbxproj metadata.",
    "python -B ops\\test_release_pipeline.py -> 6 tests OK; python -B ops\\test_desktop_update.py -> 4 tests OK; "
    "python -B ops\\test_android_security.py -> 13 tests OK.",
    "python -B ops\\verify_native_no_wrapper.py -> FILES 255 FAILURES 0; no WebView in the native client.",
]

state["truth_policy"] = (
    "No 100% or production-deployment claim while Cloudflare Pages publication, signed IPA, "
    "named stable tunnel, ntfy address-book publication, Graph E2E, or real-device E2E remain unresolved. "
    f"Release QA is exactly zero failures on this host for {version}/{build}: final_regression 325/0; "
    "live native/desktop/UI/iOS/path/core/security/pipeline/workflow/QR/icon gates all green. "
    "Permanent GitHub APK and desktop assets, QR links, and local signed artifacts are verified. "
    "The legacy Chrome/CDP section harness is not release evidence."
)
STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

lesson = """

## v13.40/build53 native parity release (2026-11-29)
- Rebuilds must bump the version in every identity source together: `build.gradle`, the Gradle merged/packaged manifests used by the manual AAPT2 step, `Info.plist`, `project.pbxproj`, `main.py`, `auto_update.json`, `server.py`, legacy `android/AndroidManifest.xml`, legacy `MainActivity.java` User-Agent, codemagic, QR names, state and docs. A rebuild kept at build 52 would not be detected by installed clients.
- `verify_live_tunnel_native.py` must compare the live APK and live manifest against the local signed manifest, not a copied hash constant; stale constants made a correct artifact report `apk_sha_mismatch`.
- GitHub release asset downloads can return 404 to a bare `urllib` probe but succeed with `Accept: application/octet-stream`; `generate_download_qr.py` now sends a browser-like User-Agent and Accept header before refusing to generate QR codes.
- An over-specific iOS source assertion expected the custom-bill literal inside `NativeTextField`; the shared `BillingFormFields` now receives it through `BillingFormFieldLabels`, so the gate checks both the label definition and the shared field. No duplicate field was added.
- Desktop PyInstaller can succeed into a fresh `dist_v53_rebuild` folder while `publish_desktop.py` refuses a new `dist_v53` final folder with no prior EXE. Promote the verified staged folder first, then compare stage/final SHA-256 before packaging.
- Full live regression requires a fresh transport immediately before the run; a quick tunnel that expired mid-run produced HTTP 530 error pages and invalid hash/version readings. The invalid run was discarded, not counted as a pass.
"""
if "## v13.40/build53 native parity release" not in LESSONS_PATH.read_text(encoding="utf-8"):
    with LESSONS_PATH.open("a", encoding="utf-8") as handle:
        handle.write(lesson)

print("DOCS_FINALIZED", now)
print("APK_SHA", apk_sha)
print("DESKTOP_SHA", zip_sha)
print("DESKTOP_EXE_SHA", exe_sha)
print("RELEASE", release)
