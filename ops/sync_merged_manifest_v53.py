from pathlib import Path

root = Path("F:/NamasteBuddhaERP/android-native/app/build/intermediates")
files = [
    root / "packaged_manifests/release/processReleaseManifestForPackage/AndroidManifest.xml",
    root / "merged_manifests/release/processReleaseManifest/AndroidManifest.xml",
    root / "merged_manifest/release/processReleaseMainManifest/AndroidManifest.xml",
]
for path in files:
    text = path.read_text(encoding="utf-8", errors="replace")
    before = text
    text = text.replace('android:versionCode="52"', 'android:versionCode="53"')
    text = text.replace('android:versionName="13.39"', 'android:versionName="13.40"')
    path.write_text(text, encoding="utf-8")
    print("SYNCED", path, before != text)
