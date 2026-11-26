"""Host-JVM tests for the Android OneDrive Graph transport and public OAuth client.

Run:
    python ops/test_android_graph_transport.py -v

The harness compiles the real production sources with --release 8, then runs a
pure-Java URLConnection abstraction. It uses no Graph/OAuth network, Android SDK,
credentials, database, git, or production Python modules.
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
RELAY = ROOT / "android" / "src" / "com" / "namastebuddha" / "app" / "core" / "relay"
HARNESS = ROOT / "ops" / "AndroidGraphTransportTest.java"
JDK = Path(os.environ.get("ANDROID_JDK_HOME", str(ROOT / "apk" / "devtools" / "jdk17" / "jdk-17.0.21+9")))
SOURCES = [
    RELAY / "RelayTransport.java",
    RELAY / "GraphRelayTransport.java",
    RELAY / "OneDriveOAuth.java",
    HARNESS,
]


class AndroidGraphTransportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        javac = JDK / "bin" / ("javac.exe" if os.name == "nt" else "javac")
        cls.java = JDK / "bin" / ("java.exe" if os.name == "nt" else "java")
        if not javac.is_file() or not cls.java.is_file():
            raise RuntimeError(f"Host JDK not found: {JDK}")
        cls.temp = tempfile.TemporaryDirectory(prefix="android-graph-transport-")
        cls.classes = Path(cls.temp.name) / "classes"
        cls.classes.mkdir()
        command = [str(javac), "--release", "8", "-encoding", "UTF-8", "-d", str(cls.classes)]
        command.extend(str(path) for path in SOURCES)
        compiled = subprocess.run(command, capture_output=True, text=True, timeout=120)
        if compiled.returncode:
            cls.temp.cleanup()
            raise AssertionError(f"Java 8 compilation failed:\n{compiled.stdout}{compiled.stderr}")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp.cleanup()

    def run_group(self, group: str) -> str:
        completed = subprocess.run(
            [str(self.java), "-cp", str(self.classes),
             "com.namastebuddha.app.core.relay.AndroidGraphTransportTest", group],
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertIn(f"PASS {group} (", completed.stdout)
        return completed.stdout.strip()

    def test_validation_and_byte_arguments(self) -> None:
        self.run_group("validation")

    def test_listing_order_and_cursor_binding(self) -> None:
        self.run_group("listing")

    def test_immutable_upload_conflict_and_redirect_isolation(self) -> None:
        self.run_group("upload")

    def test_download_bounds_redirects_and_header_limits(self) -> None:
        self.run_group("download")

    def test_oauth_polling_refresh_and_tampered_json(self) -> None:
        self.run_group("oauth")

    def test_production_sources_remain_host_only_and_https(self) -> None:
        for path in SOURCES[:3]:
            source = path.read_text(encoding="utf-8")
            self.assertNotIn("import android.", source)
            self.assertNotIn("http://", source)
            self.assertNotIn("TODO", source)
        graph = (RELAY / "GraphRelayTransport.java").read_text(encoding="utf-8")
        oauth = (RELAY / "OneDriveOAuth.java").read_text(encoding="utf-8")
        self.assertIn('"https://graph.microsoft.com/v1.0"', graph)
        self.assertIn('"https://login.microsoftonline.com/common/oauth2/v2.0"', oauth)
        self.assertIn("HttpURLConnection", graph)
        self.assertIn("setInstanceFollowRedirects(false)", graph)


if __name__ == "__main__":
    unittest.main()
