from __future__ import annotations

from pathlib import Path

ROOT = Path("F:/NamasteBuddhaERP")

OLD_TAG = "v13.39-build52"
NEW_TAG = "v13.40-build53"


def edit(rel: str, pairs: list[tuple[str, str]], *, required: bool = True) -> None:
    path = ROOT / rel
    if not path.is_file():
        if required:
            raise SystemExit(f"MISSING {rel}")
        print("SKIP", rel)
        return
    text = path.read_text(encoding="utf-8", errors="replace")
    changed = False
    for old, new in pairs:
        if old not in text:
            if new in text:
                continue
            if required:
                raise SystemExit(f"NOT_FOUND {rel}: {old[:80]!r}")
            continue
        text = text.replace(old, new)
        changed = True
    if changed:
        path.write_text(text, encoding="utf-8")
    print("BUMPED" if changed else "NOCHANGE", rel)


# Native source identity / version constants.
edit("android-native/app/build.gradle", [
    ("versionCode 52", "versionCode 53"),
    ("versionName '13.39'", "versionName '13.40'"),
])
edit("ios-native/Info.plist", [
    ("<string>13.39</string>", "<string>13.40</string>"),
    ("<string>52</string>", "<string>53</string>"),
])
edit("main.py", [('APP_VERSION = "13.39"', 'APP_VERSION = "13.40"')])
edit("auto_update.json", [
    ('"version": "13.39"', '"version": "13.40"'),
    ('"version_code": 52', '"version_code": 53'),
])
edit("codemagic.yaml", [
    ("!= '13.39' or build != '52'", "!= '13.40' or build != '53'"),
    ("expected 13.39/52", "expected 13.40/53"),
])
edit("server.py", [
    ('"version_code": 52, "version_name": "13.39"', '"version_code": 53, "version_name": "13.40"'),
    ('"version_name": "13.39", "version_code": 52', '"version_name": "13.40", "version_code": 53'),
])

# Build, verification and publication scripts.
edit("ops/manual_step1_aapt2.py", [
    ('"52", "--version-name", "13.39"', '"53", "--version-name", "13.40"'),
])
edit("ops/verify_and_publish_native_apk.py", [
    ('code == "52" and name == "13.39"', 'code == "53" and name == "13.40"'),
    ('    manifest["apk_bytes"] = size\n',
     '    manifest["apk_bytes"] = size\n'
     '    manifest["version_name"] = "13.40"\n'
     '    manifest["version_code"] = 53\n'
     '    manifest["version"]["version_name"] = "13.40"\n'
     '    manifest["version"]["version_code"] = 53\n'),
    ('"version_name": "13.39"', '"version_name": "13.40"'),
    ('"version_code": 52', '"version_code": 53'),
])
edit("ops/verify_ios_native_contract.py", [
    ('version != "13.39" or build != "52"', 'version != "13.40" or build != "53"'),
])
edit("ops/verify_new_ui_requirements.py", [
    ('manifest.get("version_name") == "13.39"', 'manifest.get("version_name") == "13.40"'),
    ('manifest.get("version_code") == 52', 'manifest.get("version_code") == 53'),
])
edit("ops/verify_live_tunnel_native.py", [
    ('!= 52:', '!= 53:'),
])
for rel in (
    "ops/localtunnel_supervisor.py",
    "ops/tunnel_supervisor.py",
    "ops/ensure_tunnel.py",
):
    edit(rel, [("EXPECTED_CODE = 52", "EXPECTED_CODE = 53")], required=False)
for rel in (
    "ops/manual_stable_tunnel.py",
    "ops/stabilize_tunnel_once.py",
    "ops/reset_tunnel_clean.py",
):
    edit(rel, [("== 52)", "== 53)")], required=False)
edit("ops/publish_desktop.py", [
    ('DIST = ROOT / "dist_v52"', 'DIST = ROOT / "dist_v53"'),
    ('VERSION = "13.39"', 'VERSION = "13.40"'),
    ("BUILD = 52", "BUILD = 53"),
])
edit("ops/rebuild_desktop_checked.py", [
    ('STAGE_DIST = ROOT / "dist_v52_rebuild"', 'STAGE_DIST = ROOT / "dist_v53_rebuild"'),
    ('STAGE_BUILD = ROOT / "build_v52_rebuild"', 'STAGE_BUILD = ROOT / "build_v53_rebuild"'),
    ('FINAL_DIST = ROOT / "dist_v52"', 'FINAL_DIST = ROOT / "dist_v53"'),
])

# Current release link constants.
edit("ops/generate_download_qr.py", [
    ("QR-{name.upper()}-13.39-build52.png", "QR-{name.upper()}-13.40-build53.png"),
    ("13.39 build 52", "13.40 build 53"),
])
edit("ops/patch_update_flow.py", [(OLD_TAG, NEW_TAG)])
edit("ops/open_apk_qr.py", [("QR-APK-13.39-build52.png", "QR-APK-13.40-build53.png")])
edit("ops/verify_server_links.py", [(OLD_TAG, NEW_TAG)])
edit("ops/restamp_permanent_manifest.py", [(OLD_TAG, NEW_TAG)])
edit("ops/update_github_release_assets.py", [
    (OLD_TAG, NEW_TAG),
    ("version 13.39/build 52", "version 13.40/build 53"),
])
edit("ops/publish_github_release.py", [
    (OLD_TAG, NEW_TAG),
    ("v13.39/build52", "v13.40/build53"),
    ("NamasteBuddha-desktop-v13.39-build52.zip", "NamasteBuddha-desktop-v13.40-build53.zip"),
    ("Namaste Buddha ERP v13.39 build 52", "Namaste Buddha ERP v13.40 build 53"),
    ("v13.39 build 52", "v13.40 build 53"),
])
edit("ops/show_artifact_hashes.py", [("NamasteBuddha-desktop-v13.39-build52.zip", "NamasteBuddha-desktop-v13.40-build53.zip")])
edit("ops/final_release_probe.py", [("NamasteBuddha-desktop-v13.39-build52.zip", "NamasteBuddha-desktop-v13.40-build53.zip")])
edit("ops/release_bookkeeping_probe.py", [("NamasteBuddha-desktop-v13.39-build52.zip", "NamasteBuddha-desktop-v13.40-build53.zip")])
for rel in (
    "ops/stage_milestone.py",
    "ops/commit_candidates.py",
):
    edit(rel, [("13.39-build52", "13.40-build53"), ("v13.39 build 52", "v13.40 build 53")], required=False)
edit("ops/record_qr_artifacts.py", [("13.39-build52", "13.40-build53")], required=False)
edit("ops/finalize_new_ui_release.py", [("v13.39 build-52", "v13.40 build-53")], required=False)
edit("ops/finalize_state.py", [(OLD_TAG, NEW_TAG)])
edit("ops/update_final_state.py", [("VERSION 13.39 BUILD 52", "VERSION 13.40 BUILD 53")])
edit("ops/commit_milestone.py", [("(13.39/52)", "(13.40/53)")])
edit("ops/subagent_package_verify.py", [
    ('EXPECTED_VERSION = "13.39"', 'EXPECTED_VERSION = "13.40"'),
    ("EXPECTED_CODE = 52", "EXPECTED_CODE = 53"),
])
edit("ops/validate_ios_signing_workflow.py", [
    ('EXPECTED_VERSION = "13.39"', 'EXPECTED_VERSION = "13.40"'),
    ('EXPECTED_BUILD = "52"', 'EXPECTED_BUILD = "53"'),
    ("version 13.39 build 52", "version 13.40 build 53"),
])
edit("ops/finalize_new_ui_release.py", [(OLD_TAG, NEW_TAG)], required=False)

# Release notes / state.
edit("ops/published/CLIENT_UPDATE_LINKS.md", [(OLD_TAG, NEW_TAG), ("13.39/build 52", "13.40/build 53")], required=False)
edit(".opencode/state.json", [(OLD_TAG, NEW_TAG), ("13.39/build 52", "13.40/build 53")], required=False)
edit(".opencode/lessons.md", [(OLD_TAG, NEW_TAG), ("13.39/build 52", "13.40/build 53")], required=False)

print("BUMP_DONE", NEW_TAG)
