# Native iOS build on Codemagic

The `namaste-ios-signed` workflow in `codemagic.yaml` builds the real SwiftUI Xcode
project `ios-native/NamasteBuddha.xcodeproj` (scheme `NamasteBuddha`) using
`xcodebuild archive` and `xcodebuild -exportArchive`. It does not use Capacitor,
npm, `npx cap`, or a WebView; `ios-app/` is not part of this workflow.

Bundle id is `com.namastebuddha.ios`, matching the native project. Version and build
number are read from `ios-native/Info.plist` (13.37 / 50), exported to later steps,
and verified in the archive before export.

## Requirements on Codemagic

- A macOS build instance (`mac_mini_m2`) with Xcode; `xcodebuild` and keychain
  signing do not exist on Windows.
- The App Store Connect API key integration named `NAMASTE_ASC`.
- An Apple Distribution certificate and App Store provisioning profile for
  `com.namastebuddha.ios` in Codemagic Code Signing identities.

`xcode-project use-profiles` is run without `--warn-only`; missing signing files,
metadata mismatch, or a failed archive/export stops the build (no `|| true`).
The signed IPA and both `xcodebuild` logs are published as artifacts.

This Windows laptop cannot produce a signed `.ipa`: it requires macOS CI and the
Apple signing secrets above. No IPA was built locally.
