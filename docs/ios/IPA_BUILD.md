# Namaste Buddha — iOS delivery options and signed IPA build

## Reality check (what is and is not possible here)

- Xcode, `xcodebuild` and Apple code signing only run on **macOS**. This Windows
  machine cannot compile or sign an `.ipa` locally.
- The Mac that does the work **does not have to be yours**. GitHub Actions and
  Codemagic provide hosted macOS runners. That is the practical route from
  Windows to a signed `.ipa`.
- A signed `.ipa` additionally requires an **Apple Developer Program**
  membership (USD 99/year) and signing material (certificate + provisioning
  profile, or an App Store Connect API key). Those credentials have not been
  supplied, so **no signed `.ipa` exists yet**. The project and pipelines below
  are real, buildable artifacts — not a placeholder — but the final signing
  step cannot run without Apple credentials.
- The **PWA path is already working today** with no Apple account and uses the
  same permanent QR link.

## Option 1 — PWA / Add to Home Screen (available now)

`https://namaste-buddha-updates.pages.dev/` detects iPhone/iPad and shows the
web-app card. Tap **Open Namaste Buddha web app**, then **Share -> Add to Home
Screen**. It uses the same database, permissions, calendar, receipts, and
offline outbox as the APK.

This is the only option that works without Apple tooling and is the recommended
iOS delivery until Apple signing is arranged.

## Option 2 — Capacitor wrapper + GitHub Actions (signed `.ipa`)

Files added for this path:

- `ios-app/package.json` — Capacitor dependencies (`@capacitor/core`,
  `@capacitor/ios`, `@capacitor/cli`).
- `ios-app/capacitor.config.json` — bundle id `com.namastebuddha.erp`, app name
  `Namaste Buddha`, web dir `www`, navigation allowed to the live ERP origin.
- `ios-app/www/index.html` — real bootstrap shell. It reads the two ntfy
  address books used by the APK, picks the newest live HTTPS tunnel, remembers
  it in `localStorage`, and opens `/mobile`. If nothing is reachable it shows an
  offline screen with a retry and manual-address option. This means a tunnel
  rotation does not require rebuilding the IPA.
- `ios-app/patch_info_plist.py` — stdlib `plistlib` script that injects camera
  and photo-library usage descriptions, `ITSAppUsesNonExemptEncryption=false`,
  and version `13.21` / build `34` into the generated `Info.plist`.
- `ios-app/ExportOptions.plist` — reference export options.
- `.github/workflows/build-ios.yml` — macOS runner that installs Capacitor,
  generates the Xcode project with `npx cap add ios`, patches the plist,
  imports the signing identity into a temporary keychain, archives, exports a
  signed `.ipa` and uploads it as a build artifact.

Steps:

1. Enrol in the Apple Developer Program and create an App ID with bundle id
   `com.namastebuddha.erp`.
2. Create an Apple Distribution certificate (`.p12`) and an App Store or ad-hoc
   provisioning profile (`.mobileprovision`) for that bundle id.
3. Push this repository to GitHub and add these **repository secrets**:
   `BUILD_CERTIFICATE_BASE64`, `P12_PASSWORD`,
   `BUILD_PROVISION_PROFILE_BASE64`, `IOS_PROFILE_NAME`,
   `DEVELOPMENT_TEAM`, and optionally `IOS_BUNDLE_ID`.
   Generate base64 with `base64 -i FILE.p12 | pbcopy` (or equivalent).
4. Run **Actions -> Build signed iOS IPA (Namaste Buddha) -> Run workflow**.
5. Download the signed `NamasteBuddha.ipa` artifact. Upload it to App Store
   Connect / TestFlight, or install it ad-hoc on registered devices.

The workflow cleans up the temporary keychain and signing files after every
run. Secrets are never written into the repository.

## Option 3 — Codemagic with managed signing

`codemagic.yaml` in the repository root does the same build with Codemagic's
managed code signing, which removes most of the certificate/keychain work:

1. Create a Codemagic account and connect the repository.
2. Add an App Store Connect API key integration named `NAMASTE_ASC` (Team
   integrations -> Developer Portal) with App Manager or Admin access.
3. Start the `namaste-ios-signed` workflow. Codemagic fetches/creates the
   certificate and profile, builds, and exposes the signed `.ipa` as an artifact.

Codemagic includes free macOS minutes on the individual plan; GitHub Actions
charges per-minute for macOS runners. Check current vendor pricing before use.

## Option 4 — TestFlight distribution

After a signed archive exists, TestFlight is the normal way to install on
iPhones without App Store review for internal testers. External testers need
Apple's review. Automation can be added with Fastlane `pilot` once an App Store
Connect API key is available; it is deliberately not enabled in the workflow
above because upload tooling changes between Xcode versions.

## Option 5 — AltStore / SideStore (free Apple ID, no Developer Program)

AltStore/SideStore can sideload an `.ipa` with a free Apple ID and re-sign it
every seven days. It still needs an `.ipa` produced by Option 2 or 3, and
AltServer on a computer on the same network (SideStore can refresh on-device).
This is fragile for daily staff use and is not recommended as the primary path.

## Option 6 — Enterprise / ad-hoc

An Apple Enterprise Program membership (USD 299/year) allows internal
distribution without the App Store; ad-hoc distribution requires registering
each device UDID (limit 100/year). Both need the signed IPA from Option 2 or 3.

## App Review note

A Capacitor app is a genuine native iOS app (`WKWebView` inside an Xcode
project with its own bundle id, Info.plist and signing identity), but a wrapper
whose entire content is remote web pages can be rejected under App Review
guideline 4.2 unless it includes native functionality. For internal/TestFlight
use this is usually acceptable. The wrapper already includes native camera and
photo-library permission declarations for student photos.

## Verification after a build

- Confirm the `.ipa` is signed: `codesign -dv --verbose=4 Payload/App.app` on a
  Mac, or use Codemagic/GitHub logs and App Store Connect's processing result.
- Confirm version/build `13.21` / `34` in App Store Connect.
- Install on at least one physical iPhone and verify: login, All Students,
  admission camera/gallery, Nepali/English calendar, receipts, permissions,
  offline queue, and the shared QR update page. None of these device checks
  have been performed in this environment.
