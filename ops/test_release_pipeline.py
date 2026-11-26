from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import plistlib
import py_compile
import re
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = (
    ROOT / ".github" / "workflows" / "build-ios.yml",
    ROOT / ".github" / "workflows" / "ios-build.yml",
)


def _bash_executable() -> str:
    """Prefer a real Git Bash over the Windows WSL shim named bash.exe."""
    override = os.environ.get("BASH")
    if override:
        return override
    roots = (
        os.environ.get("ProgramFiles"),
        os.environ.get("ProgramFiles(x86)"),
        os.environ.get("LOCALAPPDATA"),
    )
    candidates = []
    for base in roots:
        if not base:
            continue
        root = Path(base)
        candidates.extend((
            root / "Git" / "bin" / "bash.exe",
            root / "Programs" / "Git" / "bin" / "bash.exe",
        ))
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return "bash"


class ReleasePipelineTests(unittest.TestCase):
    def test_release_identifiers_match_across_products(self):
        manifest = ET.parse(ROOT / "android" / "AndroidManifest.xml").getroot()
        ns = "{http://schemas.android.com/apk/res/android}"
        code = manifest.get(ns + "versionCode")
        name = manifest.get(ns + "versionName")
        with (ROOT / "ios-native" / "Info.plist").open("rb") as handle:
            info = plistlib.load(handle)
        project = (ROOT / "ios-native" / "NamasteBuddha.xcodeproj" / "project.pbxproj").read_text(encoding="utf-8")
        main = (ROOT / "main.py").read_text(encoding="utf-8")
        server = (ROOT / "server.py").read_text(encoding="utf-8")
        android = (ROOT / "android" / "src" / "com" / "namastebuddha" / "app" / "MainActivity.java").read_text(encoding="utf-8")
        self.assertTrue(code and code.isdigit())
        self.assertRegex(name, r"^\d+\.\d+$")
        self.assertEqual(info["CFBundleShortVersionString"], name)
        self.assertEqual(info["CFBundleVersion"], code)
        self.assertIn(f"MARKETING_VERSION = {name};", project)
        self.assertIn(f"CURRENT_PROJECT_VERSION = {code};", project)
        self.assertIn(f'APP_VERSION = "{name}"', main)
        self.assertIn(f'"version_code": {code}, "version_name": "{name}"', server)
        self.assertIn(f'NamasteBuddha/{name}"', android)

    def test_desktop_spec_packages_relay_and_discovery_modules(self):
        spec = ROOT / "NamasteBuddha.spec"
        py_compile.compile(str(spec), doraise=True)
        text = spec.read_text(encoding="utf-8-sig")
        required = (
            "server_relay", "onedrive_relay", "onedrive_relay_store",
            "onedrive_relay_transport", "sync_worker", "reliability",
            "lan_discovery", "nepali_calendar",
        )
        previous = sys.path[:]
        try:
            sys.path.insert(0, str(ROOT))
            for module in required:
                with self.subTest(module=module):
                    self.assertIn('"' + module + '"', text)
                    self.assertIsNotNone(importlib.util.find_spec(module))
        finally:
            sys.path[:] = previous

    def test_release_packager_copies_apk_and_verifies_desktop_zip(self):
        with tempfile.TemporaryDirectory(prefix="nb-release-package-") as temporary:
            root = Path(temporary)
            manifest = root / "android" / "AndroidManifest.xml"
            manifest.parent.mkdir(parents=True)
            manifest.write_text(
                '<manifest xmlns:android="http://schemas.android.com/apk/res/android" '
                'android:versionCode="48" android:versionName="13.35"/>', encoding="utf-8"
            )
            apk = root / "android" / "NamasteBuddha.apk"
            apk.write_bytes(b"verified-apk")
            desktop = root / "dist_v48" / "NamasteBuddha"
            (desktop / "_internal").mkdir(parents=True)
            (desktop / "NamasteBuddha.exe").write_bytes(b"desktop-exe")
            (desktop / "_internal" / "mobile.html").write_bytes(b"mobile-ui")
            (root / "mobile.html").write_bytes(b"mobile-ui")
            for language in ("en", "np"):
                (root / "lang").mkdir(exist_ok=True)
                (root / "lang" / f"{language}.json").write_bytes(language.encode())
                (desktop / "_internal" / "lang").mkdir(exist_ok=True)
                (desktop / "_internal" / "lang" / f"{language}.json").write_bytes(language.encode())
            result = subprocess.run(
                [sys.executable, str(ROOT / "ops" / "package_release.py"), "--root", str(root)],
                cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            )
            self.assertEqual(result.returncode, 0, result.stdout)
            named = root / "NamasteBuddha-v13.35-build48.apk"
            self.assertEqual(named.read_bytes(), b"verified-apk")
            self.assertEqual((root / "NamasteBuddha.apk").read_bytes(), b"verified-apk")
            archive_path = root / "NamasteBuddha-v13.35-build48-Windows.zip"
            with zipfile.ZipFile(archive_path) as archive:
                self.assertIsNone(archive.testzip())
                self.assertEqual(archive.read("NamasteBuddha.exe"), b"desktop-exe")
                self.assertEqual(archive.read("_internal/mobile.html"), b"mobile-ui")
            evidence = json.loads((root / "ops" / "published" / "release_13_35_build48_evidence.json").read_text())
            self.assertEqual(evidence["windows_zip_entries"], 4)
            self.assertFalse(evidence["apk_idsig_present"])
            expected = hashlib.sha256(b"verified-apk").hexdigest().upper()
            self.assertEqual(evidence["artifacts"][named.name]["sha256"], expected)

    def test_ios_workflows_build_native_project_not_capacitor_wrapper(self):
        for workflow in WORKFLOWS:
            with self.subTest(workflow=workflow.name):
                text = workflow.read_text(encoding="utf-8-sig")
                self.assertIn("-project ios-native/NamasteBuddha.xcodeproj", text)
                self.assertIn("-scheme NamasteBuddha", text)
                self.assertIn("ios-native/Info.plist", text)
                self.assertIn("CFBundleShortVersionString", text)
                self.assertIn("CFBundleVersion", text)
                for stale in ("ios-app", "npx cap", "Capacitor", "App.xcworkspace"):
                    self.assertNotIn(stale, text)
            signed = WORKFLOWS[0].read_text(encoding="utf-8-sig")
            manual = WORKFLOWS[1].read_text(encoding="utf-8-sig")
            self.assertIn("ios-native/**", signed)
            self.assertIn("NamasteBuddha.app", manual)

    def test_ios_workflows_derive_version_from_native_plist(self):
        with (ROOT / "ios-native" / "Info.plist").open("rb") as handle:
            info = plistlib.load(handle)
        self.assertTrue(info["CFBundleShortVersionString"])
        self.assertTrue(info["CFBundleVersion"])
        for workflow in WORKFLOWS:
            with self.subTest(workflow=workflow.name):
                text = workflow.read_text(encoding="utf-8-sig")
                self.assertIn("ios-native/Info.plist", text)
                self.assertIn("CFBundleShortVersionString", text)
                self.assertIn("CFBundleVersion", text)
                self.assertNotRegex(text, r"(?m)^\s*IOS_(VERSION|BUILD):")

    def test_ios_workflow_run_blocks_have_valid_shell_syntax(self):
        try:
            import yaml
        except ImportError as exc:
            self.skipTest(f"PyYAML unavailable: {exc}")
        checked = 0
        for workflow in WORKFLOWS:
            data = yaml.safe_load(workflow.read_text(encoding="utf-8-sig"))
            for job in data.get("jobs", {}).values():
                for step in job.get("steps", []):
                    script = step.get("run")
                    if not script:
                        continue
                    script = re.sub(r"\$\{\{.*?\}\}", "QA_PLACEHOLDER", script)
                    # Windows resolves the bare name to the WSL shim even when
                    # Git Bash is installed, so select a real bash explicitly.
                    result = subprocess.run(
                        [_bash_executable(), "-n"], input=script, text=True,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    )
                    with self.subTest(workflow=workflow.name, step=step.get("name")):
                        self.assertEqual(result.returncode, 0, result.stdout)
                    checked += 1
        self.assertGreaterEqual(checked, 8)


if __name__ == "__main__":
    unittest.main(verbosity=2)
