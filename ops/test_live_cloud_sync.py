"""Focused rolling OneDrive snapshot regressions using temporary DBs only."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

_TEMP = tempfile.TemporaryDirectory(prefix="namaste-live-cloud-")
_PREVIOUS_DATA_DIR = os.environ.get("NAMASTE_BUDDHA_DATA_DIR")
os.environ["NAMASTE_BUDDHA_DATA_DIR"] = _TEMP.name

import cloud_backup  # noqa: E402
import database  # noqa: E402
import server  # noqa: E402

database.init_db()
if Path(database.DB_PATH).resolve() != Path(_TEMP.name).resolve() / "erp.db":
    raise RuntimeError("Refusing to run live cloud tests outside the temporary data directory")


class LiveCloudSyncTests(unittest.TestCase):
    def setUp(self):
        conn = database.get_db()
        try:
            conn.execute("DELETE FROM sync_outbox")
            conn.commit()
        finally:
            conn.close()
        self.db_path = database.DB_PATH
        self.folder = Path(_TEMP.name) / "OneDrive" / "NAMASTE BUDDHA"
        self.folder.mkdir(parents=True, exist_ok=True)
        self.destination = self.folder / "namaste_buddha_live.db"
        self.state = {"last_signature": None, "pending": None, "attempts": 0, "next_retry_at": 0.0}

    def _add_outbox(self, key):
        conn = sqlite3.connect(self.db_path)
        try:
            cursor = conn.execute(
                """INSERT INTO sync_outbox(entity,entity_id,operation,payload,created_at,synced,attempts,idempotency_key)
                   VALUES('billing','1','update','{}',datetime('now'),0,0,?)""",
                (key,),
            )
            conn.commit()
            return cursor.lastrowid
        finally:
            conn.close()

    def _outbox(self, row_id):
        conn = sqlite3.connect(self.db_path)
        try:
            return conn.execute(
                "SELECT synced, acknowledged_at FROM sync_outbox WHERE id=?", (row_id,)
            ).fetchone()
        finally:
            conn.close()

    def test_wal_commit_changes_signature_without_main_db_change(self):
        conn = sqlite3.connect(self.db_path, timeout=15)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA wal_autocheckpoint=0")
            before = server._sqlite_change_signature(self.db_path)
            conn.execute("INSERT INTO sync_outbox(entity,operation) VALUES('billing','update')")
            conn.commit()
            after = server._sqlite_change_signature(self.db_path)
        finally:
            conn.close()
        self.assertEqual(before[0], after[0], "WAL-only commit must leave the main DB signature unchanged")
        self.assertNotEqual(before[1], after[1], "WAL activity must change the sync signature")

    def test_only_rows_in_remote_confirmed_snapshot_are_acknowledged(self):
        first_id = self._add_outbox("live-first")

        def confirm(_folder, expected_sha256):
            self.assertEqual(hashlib.sha256(self.destination.read_bytes()).hexdigest(), expected_sha256)
            self._add_outbox("live-during-upload")
            return {"sha256": expected_sha256, "verified": True}

        with patch.object(cloud_backup, "verify_onedrive_snapshot", side_effect=confirm) as verify:
            status = server._live_cloud_sync_tick(str(self.folder), self.state, self.db_path)
        verify.assert_called_once()
        self.assertEqual(status["status"], "SYNCHRONIZED")
        self.assertEqual(status["remote_confirmation"], "sha256")
        self.assertTrue(self.destination.is_file())
        self.assertEqual(self._outbox(first_id)[0], 1)
        conn = sqlite3.connect(self.db_path)
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM sync_outbox WHERE synced=0").fetchone()[0], 1)
        finally:
            conn.close()

    def test_missing_hash_and_version_never_acknowledges_outbox(self):
        row_id = self._add_outbox("live-no-confirmation")
        with patch.object(cloud_backup, "verify_onedrive_snapshot", return_value={"verified": True}):
            status = server._live_cloud_sync_tick(str(self.folder), self.state, self.db_path)
        self.assertEqual(status["status"], "RETRY_SCHEDULED")
        self.assertEqual(self._outbox(row_id)[0], 0)
        self.assertIsNotNone(self.state["pending"])

    def test_remote_item_version_is_accepted_as_confirmation(self):
        row_id = self._add_outbox("live-version")
        with patch.object(cloud_backup, "verify_onedrive_snapshot", return_value={"version": "remote-version-1"}):
            status = server._live_cloud_sync_tick(str(self.folder), self.state, self.db_path)
        self.assertEqual(status["status"], "SYNCHRONIZED")
        self.assertEqual(status["remote_confirmation"], "version")
        self.assertEqual(self._outbox(row_id)[0], 1)

    def test_failure_is_sanitized_and_retried_until_confirmed(self):
        row_id = self._add_outbox("live-retry")
        calls = []

        def verify(_folder, expected_sha256):
            calls.append(expected_sha256)
            if len(calls) == 1:
                raise requests.ConnectionError(
                    "upload failed at https://onedrive.test/upload?uploadId=1&sig=DO-NOT-EXPOSE"
                )
            return {"sha256": expected_sha256, "verified": True}

        with patch.object(cloud_backup, "verify_onedrive_snapshot", side_effect=verify) as remote:
            failed = server._live_cloud_sync_tick(str(self.folder), self.state, self.db_path)
            self.assertEqual(failed["status"], "RETRY_SCHEDULED")
            self.assertEqual(failed["attempts"], 1)
            self.assertGreater(failed["retry_in_seconds"], 0)
            self.assertNotIn("DO-NOT-EXPOSE", failed["last_error"])
            self.assertNotIn("https://", failed["last_error"])
            self.assertEqual(self._outbox(row_id)[0], 0)
            self.assertTrue(self.destination.is_file(), "local rolling snapshot behavior must be preserved")

            server._live_cloud_sync_tick(str(self.folder), self.state, self.db_path)
            self.assertEqual(remote.call_count, 1, "backoff must prevent an immediate retry")
            self.state["next_retry_at"] = 0.0
            recovered = server._live_cloud_sync_tick(str(self.folder), self.state, self.db_path)
        self.assertEqual(recovered["status"], "SYNCHRONIZED")
        self.assertEqual(remote.call_count, 2)
        self.assertEqual(self._outbox(row_id)[0], 1)

    def test_remote_hash_mismatch_retains_pending_outbox(self):
        row_id = self._add_outbox("live-mismatch")
        with patch.object(cloud_backup, "verify_onedrive_snapshot", return_value={"sha256": "0" * 64}):
            status = server._live_cloud_sync_tick(str(self.folder), self.state, self.db_path)
        self.assertEqual(status["status"], "RETRY_SCHEDULED")
        self.assertEqual(self._outbox(row_id)[0], 0)
        self.assertIsNone(self.state["last_signature"], "a stale local rolling file must be replaced on retry")

    def test_remote_verifier_hashes_the_matching_onedrive_path(self):
        payload = b"temporary snapshot bytes"
        expected = hashlib.sha256(payload).hexdigest()
        downloaded = []

        class FakeClient:
            def download_path_raw(self, remote_path, destination):
                downloaded.append((remote_path, destination))
                Path(destination).write_bytes(payload)

        with patch.object(cloud_backup, "_onedrive_client_for_live_sync", return_value=FakeClient()):
            result = cloud_backup.verify_onedrive_snapshot(str(self.folder), expected)
        self.assertEqual(result["sha256"], expected)
        self.assertEqual(downloaded[0][0], "NAMASTE BUDDHA/namaste_buddha_live.db")
        self.assertFalse(Path(downloaded[0][1]).exists(), "verification download must be cleaned up")

    def test_remote_verifier_rejects_different_content(self):
        class FakeClient:
            def download_path_raw(self, _remote_path, destination):
                Path(destination).write_bytes(b"different bytes")

        with patch.object(cloud_backup, "_onedrive_client_for_live_sync", return_value=FakeClient()):
            with self.assertRaisesRegex(RuntimeError, "SHA-256 mismatch"):
                cloud_backup.verify_onedrive_snapshot(str(self.folder), hashlib.sha256(b"expected").hexdigest())

    def test_error_telemetry_redacts_urls_and_tokens(self):
        error = requests.ConnectionError("https://onedrive.test/upload?sig=SECRET&authkey=SECRET2")
        message = cloud_backup._safe_cloud_error(error)
        self.assertNotIn("SECRET", message)
        self.assertNotIn("https://", message)
        runtime = cloud_backup._safe_cloud_error(RuntimeError("access_token=SECRET3 failed"))
        self.assertNotIn("SECRET3", runtime)


def tearDownModule():
    if _PREVIOUS_DATA_DIR is None:
        os.environ.pop("NAMASTE_BUDDHA_DATA_DIR", None)
    else:
        os.environ["NAMASTE_BUDDHA_DATA_DIR"] = _PREVIOUS_DATA_DIR
    _TEMP.cleanup()


if __name__ == "__main__":
    unittest.main(verbosity=2)
