#!/usr/bin/env python3
"""Active launchers must derive paths from the USB drive, not an old laptop."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

ACTIVE_FILES = (
    "START-PHONE-SERVER.bat",
    "main.py",
    "server.py",
    "NamasteBuddha.spec",
    "android/build_apk.py",
    "ops/watchdog_v2.ps1",
    "ops/publish_from_owner_pc.ps1",
    "ops/OPEN_PUBLISH_HELPER.ps1",
    "ops/FINALIZE_IOS_WINDOWS.ps1",
    "ops/find_pasted_token.py",
    "ops/puppeteer_deploy/check_cookies.py",
    "ops/set_onedrive_seed.py",
    "ops/start_services.py",
    "ops/start_tunnel.py",
    "ops/ensure_tunnel.py",
    "ops/ensure_base.py",
    "ops/publish_desktop.py",
    "ops/publish_apk.py",
    "ops/prepare_pages_upload.py",
    "ops/pages_publish.py",
    "ops/make_update_sheet.py",
    ".github/workflows/pages-deploy.yml",
    ".github/workflows/build-ios.yml",
    ".github/workflows/ios-build.yml",
)

STALE = (r"D:\\NamasteBuddhaERP", r"C:\\Users\\acer")


class PathHygieneTests(unittest.TestCase):
    def test_active_launchers_have_no_stale_absolute_paths(self):
        for rel in ACTIVE_FILES:
            path = ROOT / rel
            self.assertTrue(path.is_file(), f"missing active file: {rel}")
            text = path.read_text(encoding="utf-8", errors="replace")
            for pattern in STALE:
                self.assertIsNone(
                    re.search(pattern, text),
                    f"{rel} contains stale absolute path matching {pattern}",
                )

    def test_watchdog_uses_its_own_location_and_hardened_launcher(self):
        text = (ROOT / "ops" / "watchdog_v2.ps1").read_text(encoding="utf-8")
        self.assertIn("Split-Path -Parent $PSScriptRoot", text)
        self.assertIn("ops\\ensure_tunnel.py", text)
        self.assertIn("make_update_sheet.py", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
