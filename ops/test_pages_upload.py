"""Offline regression tests for the token-free Pages upload package."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import sys
import tempfile
import unittest
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prepare_pages_upload as prepare  # noqa: E402

SITE = "https://namaste-buddha-updates.pages.dev"
BACKEND = "https://current-backend.example.test"
STALE_BACKEND = "https://stale-backend.example.test"
PRIVATE_SENTINEL = "PRIVATE_CREDENTIAL_SENTINEL"
LIVE_MANIFEST_SENTINEL = b'{"desktop_build": 52, "desktop_sha256": "SENTINEL"}\n'
SYNTHETIC_APK = b"PK\x03\x04synthetic-apk\x00\xff" + bytes(range(256)) * 3
EXPECTED_ASSETS = {
    "index.html",
    "universal_update.html",
    "NamasteBuddha.apk",
    "update_manifest.json",
    "discovery.json",
    "tunnel_url.txt",
}


class PagesUploadTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="namaste-pages-upload-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.apk = SYNTHETIC_APK
        android = self.root / "android"
        android.mkdir()
        (android / "NamasteBuddha.apk").write_bytes(self.apk)
        (android / "AndroidManifest.xml").write_text(
            '<manifest xmlns:android="http://schemas.android.com/apk/res/android" '
            'android:versionCode="47" android:versionName="13.34" />',
            encoding="utf-8",
        )
        (self.root / "NamasteBuddha.apk").write_bytes(b"stale root APK")
        (self.root / "public_url.txt").write_text(BACKEND + "\n", encoding="ascii")
        (self.root / "tunnel_url.txt").write_text(STALE_BACKEND + "\n", encoding="ascii")

        private = self.root / "cloud_tokens"
        private.mkdir()
        (private / "must-not-be-uploaded.txt").write_text(
            PRIVATE_SENTINEL + "\n", encoding="ascii"
        )

        self.out = self.root / "ops" / "published" / "pages_upload"
        self.out.mkdir(parents=True)
        (self.out.parent / "update_manifest.json").write_bytes(LIVE_MANIFEST_SENTINEL)
        (self.out / "keep.txt").write_bytes(b"preserve unrelated data")
        self.zip_path = self.out.parent / "pages_upload.zip"
        self.zip_path.write_bytes(b"previous archive")

    def run_prepare(self):
        stdout = io.StringIO()
        with patch.object(prepare.pp, "ROOT", self.root), contextlib.redirect_stdout(stdout):
            result = prepare.main()
        return result, stdout.getvalue()

    def assert_urls_have_no_credentials(self, value):
        if isinstance(value, dict):
            for item in value.values():
                self.assert_urls_have_no_credentials(item)
        elif isinstance(value, list):
            for item in value:
                self.assert_urls_have_no_credentials(item)
        elif isinstance(value, str) and value.startswith(("https://", "http://")):
            parsed = urlsplit(value)
            self.assertEqual(parsed.scheme, "https")
            self.assertTrue(parsed.hostname)
            self.assertIsNone(parsed.username)
            self.assertIsNone(parsed.password)
            self.assertEqual(parsed.query, "")
            self.assertEqual(parsed.fragment, "")

    def test_package_contract_permanent_urls_and_zip_hashes(self):
        before = datetime.now(timezone.utc)
        result, output = self.run_prepare()
        after = datetime.now(timezone.utc)
        self.assertEqual(result, 0, output)
        self.assertEqual((self.out / "keep.txt").read_bytes(), b"preserve unrelated data")
        self.assertEqual(set(prepare.ASSETS), EXPECTED_ASSETS)
        for name in EXPECTED_ASSETS:
            self.assertTrue((self.out / name).is_file(), name)

        discovery = json.loads((self.out / "discovery.json").read_text(encoding="utf-8"))
        self.assertEqual(
            set(discovery), {"service", "public", "urls", "generated_at"}
        )
        self.assertEqual(discovery["service"], "namaste-buddha")
        self.assertEqual(discovery["public"], BACKEND)
        self.assertEqual(discovery["urls"], [BACKEND])
        self.assertTrue(discovery["generated_at"].endswith("Z"))
        generated = datetime.fromisoformat(discovery["generated_at"][:-1] + "+00:00")
        self.assertEqual(generated.utcoffset(), timedelta(0))
        self.assertLessEqual(before - timedelta(seconds=1), generated)
        self.assertLessEqual(generated, after + timedelta(seconds=1))
        self.assert_urls_have_no_credentials(discovery)

        manifest_bytes = (self.out / "update_manifest.json").read_bytes()
        manifest = json.loads(manifest_bytes)
        apk_url = SITE + "/NamasteBuddha.apk"
        update_url = SITE + "/"
        self.assertEqual(manifest["android_apk"], apk_url)
        self.assertEqual(manifest["universal_update"], update_url)
        self.assertEqual(manifest["ios_pwa"], BACKEND + "/mobile")
        self.assertEqual(manifest["api_base"], BACKEND)
        self.assertEqual(manifest["version_name"], "13.34")
        self.assertEqual(manifest["version_code"], 47)
        apk_hash = hashlib.sha256(self.apk).hexdigest()
        self.assertEqual(manifest["apk_sha256"], apk_hash.upper())
        self.assertEqual(manifest["apk_bytes"], len(self.apk))
        self.assert_urls_have_no_credentials(manifest)
        self.assertEqual((self.out.parent / "update_manifest.json").read_bytes(), LIVE_MANIFEST_SENTINEL)
        self.assertEqual((self.out / "tunnel_url.txt").read_bytes(), (BACKEND + "\n").encode("ascii"))

        page = (self.out / "index.html").read_bytes()
        self.assertEqual(page, (self.out / "universal_update.html").read_bytes())
        self.assertIn(('href="' + apk_url + '"').encode("ascii"), page)
        self.assertIn(('href="' + BACKEND + '/mobile"').encode("ascii"), page)
        self.assertNotIn(STALE_BACKEND.encode("ascii"), page)

        archive_hashes = {}
        disk_hashes = {}
        with zipfile.ZipFile(self.zip_path) as archive:
            self.assertEqual(set(archive.namelist()), EXPECTED_ASSETS)
            self.assertEqual(len(archive.namelist()), len(EXPECTED_ASSETS))
            self.assertIsNone(archive.testzip())
            for name in EXPECTED_ASSETS:
                archived = archive.read(name)
                local = (self.out / name).read_bytes()
                self.assertEqual(archived, local, name)
                self.assertNotIn(PRIVATE_SENTINEL.encode("ascii"), archived)
                self.assertNotIn(STALE_BACKEND.encode("ascii"), archived)
                archive_hashes[name] = hashlib.sha256(archived).hexdigest()
                disk_hashes[name] = hashlib.sha256(local).hexdigest()
        self.assertEqual(archive_hashes, disk_hashes)
        self.assertEqual(archive_hashes["NamasteBuddha.apk"], apk_hash)
        self.assertEqual(list(self.zip_path.parent.glob("pages_upload.zip.*.tmp")), [])
        self.assertIn("ZIP=" + str(self.zip_path), output)
        self.assertIn("ZIP_SHA256=" + hashlib.sha256(self.zip_path.read_bytes()).hexdigest().upper(), output)

    def test_rejects_unsafe_backend_without_replacing_existing_zip(self):
        unsafe_urls = (
            "https://user:password@backend.example.test",
            "https://backend.example.test/?token=" + PRIVATE_SENTINEL,
            "https://backend.example.test/#" + PRIVATE_SENTINEL,
            "https://onedrive.live.com/backend",
            "http://backend.example.test",
        )
        for value in unsafe_urls:
            with self.subTest(url=value):
                (self.root / "public_url.txt").write_text(value + "\n", encoding="ascii")
                (self.root / "tunnel_url.txt").write_text(value + "\n", encoding="ascii")
                result, output = self.run_prepare()
                self.assertEqual(result, 2)
                self.assertIn("ERROR:", output)
                self.assertEqual(self.zip_path.read_bytes(), b"previous archive")
                self.assertFalse((self.out / "discovery.json").exists())

    def test_zip_failure_preserves_previous_archive_and_cleans_temp(self):
        payloads = {name: name.encode("ascii") for name in EXPECTED_ASSETS}
        with patch.object(prepare.zipfile, "ZipFile", side_effect=OSError("synthetic ZIP failure")):
            with self.assertRaisesRegex(OSError, "synthetic ZIP failure"):
                prepare.write_package_zip(self.zip_path, payloads)
        self.assertEqual(self.zip_path.read_bytes(), b"previous archive")
        self.assertEqual(list(self.zip_path.parent.glob("pages_upload.zip.*.tmp")), [])


if __name__ == "__main__":
    unittest.main()
