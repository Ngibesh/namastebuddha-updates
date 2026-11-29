from __future__ import annotations

import plistlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
IOS = ROOT / "ios-native"
FORBIDDEN = [
    "WKWebView", "UIWebView", "WebKit", "SFSafariViewController",
    "JSContext", "loadHTMLString", "javaScript", "Capacitor", "Cordova",
]
VISIBLE_SERVER_MARKERS = [
    "Server Address", "SERVER ADDRESS", "serverAddress", "server address",
    "Text(session.origin)", "Text(origin)", "selectedOrigin)",
]
SOURCE_COMPILE_BLOCKERS = ["sorted(where:", "13.38 (51)", "NamasteBuddhaNative/13.38"]

swift_files = sorted(IOS.rglob("*.swift"))
failures: list[str] = []
for path in swift_files:
    text = path.read_text(encoding="utf-8", errors="replace")
    for marker in FORBIDDEN:
        if marker in text:
            failures.append(f"{path.relative_to(ROOT).as_posix()}: forbidden {marker}")
    if path.relative_to(IOS).parts[:1] == ("UI",):
        for marker in VISIBLE_SERVER_MARKERS:
            if marker in text:
                failures.append(f"{path.relative_to(ROOT).as_posix()}: visible server marker {marker}")
    for marker in SOURCE_COMPILE_BLOCKERS:
        if marker in text:
            failures.append(f"{path.relative_to(ROOT).as_posix()}: stale/blocker marker {marker}")

project = (IOS / "NamasteBuddha.xcodeproj" / "project.pbxproj").read_text(encoding="utf-8")
if "-lsqlite3" not in project:
    failures.append("project.pbxproj: missing SQLite3 linkage")

info = plistlib.loads((IOS / "Info.plist").read_bytes())
version = str(info.get("CFBundleShortVersionString", ""))
build = str(info.get("CFBundleVersion", ""))
if version != "13.40" or build != "53":
    failures.append(f"version mismatch {version}/{build}")

for required in ["NamasteBuddha.xcodeproj/project.pbxproj", "Package.swift",
                 "NamasteBuddha.entitlements"]:
    if not (IOS / required).is_file():
        failures.append(f"missing {required}")

print("SWIFT_FILES", len(swift_files))
print("VERSION", version, "BUILD", build)
print("FAILURES", len(failures))
for failure in failures:
    print("FAIL", failure)
raise SystemExit(1 if failures else 0)
