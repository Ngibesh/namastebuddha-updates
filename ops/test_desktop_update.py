#!/usr/bin/env python3
"""Headless verification for the silent desktop auto-update path."""

from __future__ import annotations

import hashlib
import json
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "ops" / "published" / "update_manifest.json"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


class DesktopUpdateTests(unittest.TestCase):
    def test_published_desktop_package_matches_manifest(self):
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        version = manifest["desktop_version"]
        build = int(manifest["desktop_build"])
        archive = ROOT / "ops" / "published" / f"NamasteBuddha-desktop-v{version}-build{build}.zip"
        self.assertTrue(archive.is_file(), f"missing desktop archive: {archive}")
        self.assertEqual(sha256(archive), manifest["desktop_sha256"])
        self.assertEqual(archive.stat().st_size, int(manifest["desktop_bytes"]))
        with zipfile.ZipFile(archive) as package:
            names = set(package.namelist())
        self.assertIn("NamasteBuddha.exe", names)
        self.assertTrue(any(name.startswith("_internal/") for name in names))

    def test_launcher_wires_silent_update_check(self):
        source = (ROOT / "main.py").read_text(encoding="utf-8")
        self.assertIn("APP_BUILD = 52", source)
        self.assertIn('name="desktop-auto-update"', source)
        self.assertIn("def _check_desktop_update(self):", source)
        self.assertIn("apply_desktop_update.py", source)
        spec = (ROOT / "NamasteBuddha.spec").read_text(encoding="utf-8")
        self.assertIn("ops/apply_desktop_update.py", spec)

    def test_server_publishes_desktop_metadata(self):
        source = (ROOT / "server.py").read_text(encoding="utf-8")
        for token in (
            "def _desktop_release_info()",
            '"desktop_version": desktop["version_name"]',
            '"desktop_build": desktop["version_code"]',
            '"desktop_sha256": desktop["sha256"]',
            '@app.get("/download_desktop")',
        ):
            self.assertIn(token, source)

    def test_helper_waits_for_exit_then_merges(self):
        source = (ROOT / "ops" / "apply_desktop_update.py").read_text(encoding="utf-8")
        self.assertIn("tasklist", source)
        self.assertIn("def merge_tree(", source)
        self.assertIn("desktop_update_applied.json", source)


if __name__ == "__main__":
    unittest.main(verbosity=2)
