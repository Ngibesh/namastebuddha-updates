# APK changes that are actually in v13.41 / build 54

If the phone still shows the old screen, the old app is still installed. The
installed legacy app is `com.namastebuddha.app` (v13.39/build52, debug-signed).
The new native APK is a different package, `com.namastebuddha.nativeapp`
(v13.41/build54, signed `CN=Namaste Buddha ERP`). Android cannot replace one
package/signature with another, so uninstall the old app once, then install the
new APK from the QR/link below.

## Verified artifact

- File: `F:\NamasteBuddhaERP\ops\published\NamasteBuddha.apk`
- Bytes: `22,761,304`
- SHA-256: `72547BFA0C98AF87A1C1E8970438116C48CB0CDB9CE1ABBFE513FDEAE599D3A4`
- Package: `com.namastebuddha.nativeapp`
- Version: `13.41` / build `54`
- Real native Kotlin/Jetpack Compose code; no WebView, Cordova, or Capacitor.
- QR: `F:\NamasteBuddhaERP\ops\published\QR-APK-13.41-build54.png`
- Permanent link: `https://github.com/Ngibesh/namastebuddha-updates/releases/download/v13.41-build54/NamasteBuddha.apk`

## UI changes in the APK source

All line references are in
`android-native/app/src/main/java/com/namastebuddha/nativeapp/ui/NativeApp.kt`:

- Billing is now **Income**, and Pay uses the same billing mechanism:
  - `Screen.Income` / `Screen.Pay` at lines 79-80.
  - Dashboard buttons `Income` and `Pay` at lines 308-309.
  - Shared `BillingScreen` at lines 122-129.
  - Package selector, package invoice amount, advanced/paid now, discount and
    additional tax at lines 634, 672, 679, 686 and 694.
  - Custom bill number and **Issued by** last at lines 733 and 741.
  - Automatic advance/balance display at lines 751-752.
  - No visible notes/description field in the shared billing form.
- New student admission was simplified:
  - Admission no., phone, package and the shared billing flow at lines 806,
    827, 634 and 751-752.
  - Removed: father name, email, mother name, citizenship number, medical
    notes, general notes, blood group, instructor, status, temporary address,
    permanent address.
- Attendance date/time:
  - Native `TimePickerDialog` import at line 4 and invocation at line 1088.
  - Digital calendar date selection remains; tapping a time box opens the
    native clock UI.
- Search covers students, admission, Income/Pay, attendance and dashboard;
  labels are merged at lines 1256-1267.
- No user-visible server/setup/retry-server wording. Hidden origins are used
  only by internal discovery and update transport.

## Gate evidence

- `verify_new_ui_requirements.py`: `CHECKS 69 FAILURES 0`.
- `verify_ios_native_contract.py`: `VERSION 13.41 BUILD 54 FAILURES 0`.
- `verify_native_no_wrapper.py`: `FILES 255 FAILURES 0`.
- `verify_new_apk_icon.py`: five real launcher icon densities, `resources.arsc`
  present, `zipalign -c 4` clean.
- `verify_and_publish_native_apk.py`: score `10`.
- `verify_live_tunnel_native.py`: live APK hash and size match the signed local
  artifact.
- `final_regression.py`: `TOTAL 328 FAILURES 0`.

## Honest limits

- A signed iOS `.ipa` does not exist; macOS CI and Apple signing secrets are
  required. No fake IPA link or QR was generated.
- No emulator or attached Android device exists on this host, so on-device
  launch/tap flows are not claimed here. The gates above verify source,
  compiled bytecode, signing, icons, offline/security contracts and live
  update transport.
- Cloudflare Pages still serves an old build; client downloads use permanent
  GitHub release assets instead.
