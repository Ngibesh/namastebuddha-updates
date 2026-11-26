"""Focused safety and CLI checks for ops/course_duration_e2e.py.

The CLI regression runs in a fresh subprocess so application imports cannot
inherit database paths from another test module. No production database or
credentials are opened.
"""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops" / "course_duration_e2e.py"
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True

from ops import course_duration_e2e as e2e  # noqa: E402


class CourseDurationE2ETests(unittest.TestCase):
    def test_database_guard_rejects_production_and_unowned_paths(self):
        with tempfile.TemporaryDirectory(prefix="namaste-duration-guard-") as folder:
            root = Path(folder).resolve()
            accepted = e2e.isolated_database_path(root / "erp.db", root)
            self.assertEqual(accepted, root / "erp.db")
            rejected = (
                e2e.PRODUCTION_DB,
                root.parent / "erp.db",
                root / "nested" / "erp.db",
                root,
            )
            for path in rejected:
                with self.subTest(path=path):
                    with self.assertRaises(AssertionError):
                        e2e.isolated_database_path(path, root)

    def test_cli_overrides_hostile_data_dir_and_removes_fixture(self):
        env = os.environ.copy()
        # A caller may accidentally point at production. The script must replace
        # this before importing database or any path-binding application module.
        env["NAMASTE_BUDDHA_DATA_DIR"] = str(ROOT)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        completed = subprocess.run(
            [sys.executable, "-B", str(SCRIPT)],
            cwd=ROOT, env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=180,
        )
        output = completed.stdout + completed.stderr
        self.assertEqual(completed.returncode, 0, output)
        self.assertIn("SELECTED existing Mero package", completed.stdout)
        self.assertIn("durations=[1, 63, 3650]", completed.stdout)
        self.assertIn("invalid_api=12 invalid_desktop=10", completed.stdout)
        self.assertIn("tombstone=permanent", completed.stdout)
        self.assertIn("TEMP_CLEANUP PASS", completed.stdout)
        self.assertNotIn("QA DELETE ME", completed.stdout)

        temporary_lines = [
            line for line in completed.stdout.splitlines() if line.startswith("TEMPORARY_DB ")
        ]
        self.assertEqual(len(temporary_lines), 1, completed.stdout)
        temporary_db = Path(temporary_lines[0].split(" ", 1)[1])
        self.assertEqual(temporary_db.name, "erp.db")
        self.assertTrue(temporary_db.parent.name.startswith(e2e.TEMP_PREFIX))
        self.assertNotEqual(temporary_db.resolve(), e2e.PRODUCTION_DB)
        self.assertFalse(temporary_db.parent.exists(), "temporary fixture survived the CLI run")


if __name__ == "__main__":
    unittest.main()
