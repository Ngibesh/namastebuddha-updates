from pathlib import Path

ROOT = Path("F:/NamasteBuddhaERP")
BANNED = ("WebView", "SFSafariViewController", "Cordova", "Capacitor", "android.webkit")
failures = []
checked = 0
for folder, exts in (("android-native", {".kt", ".xml", ".gradle"}), ("ios-native", {".swift", ".plist", ".pbxproj"})):
    for path in (ROOT / folder).rglob("*"):
        if path.is_file() and path.suffix in exts:
            checked += 1
            text = path.read_text(encoding="utf-8", errors="ignore")
            for token in BANNED:
                if token in text:
                    failures.append(f"{path}: {token}")
print("FILES", checked, "FAILURES", len(failures))
for failure in failures:
    print(failure)
raise SystemExit(1 if failures else 0)
