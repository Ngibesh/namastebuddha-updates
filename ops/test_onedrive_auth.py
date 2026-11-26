"""Fake-backed OneDrive authorization and provider-routing regressions.

No test contacts Microsoft Graph or either provider's identity endpoints.
All writable state is redirected to temporary directories.
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import cloud_backup  # noqa: E402
import onedrive_sync  # noqa: E402

CLIENT_ID = "11111111-2222-3333-4444-555555555555"


class FakeResponse:
    def __init__(self, status_code, body=None, text="FAKE_RESPONSE_BODY"):
        self.status_code = status_code
        self._body = body or {}
        self.content = b"{}" if self._body else b""
        self.text = text

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise AssertionError("Fake HTTP failure")


class PathResolutionTests(unittest.TestCase):
    def _probe(self, data_dir=None, frozen_exe=None, meipass=None):
        with tempfile.TemporaryDirectory(prefix="namaste-onedrive-paths-") as folder:
            env = os.environ.copy()
            env["PYTHONPATH"] = str(ROOT)
            env.pop("NAMASTE_BUDDHA_DATA_DIR", None)
            if data_dir is not None:
                env["NAMASTE_BUDDHA_DATA_DIR"] = data_dir
            code = textwrap.dedent("""
                import json, os, sys
                frozen_exe = os.environ.get("FAKE_FROZEN_EXE")
                if frozen_exe:
                    sys.frozen = True
                    sys.executable = frozen_exe
                meipass = os.environ.get("FAKE_MEIPASS")
                if meipass:
                    sys._MEIPASS = meipass
                import database, onedrive_sync, cloud_backup
                print(json.dumps({
                    "base": database.BASE_DIR,
                    "db": database.DB_PATH,
                    "od_app": onedrive_sync.APP_DIR,
                    "od_config": onedrive_sync.CONFIG_PATH,
                    "od_tokens": onedrive_sync.TOKEN_DIR,
                    "cloud_app": cloud_backup.APP_DIR,
                    "cloud_config": cloud_backup.CONFIG_PATH,
                    "cloud_tokens": cloud_backup.TOKEN_DIR,
                }))
            """)
            env["FAKE_FROZEN_EXE"] = frozen_exe or ""
            env["FAKE_MEIPASS"] = meipass or ""
            completed = subprocess.run(
                [sys.executable, "-c", code], cwd=folder, env=env,
                text=True, capture_output=True, timeout=30, check=True,
            )
            return folder, json.loads(completed.stdout)

    def _assert_unified(self, paths, expected):
        expected = os.path.normcase(os.path.abspath(expected))
        self.assertEqual(os.path.normcase(os.path.abspath(paths["base"])), expected)
        self.assertEqual(os.path.normcase(os.path.abspath(paths["od_app"])), expected)
        self.assertEqual(os.path.normcase(os.path.abspath(paths["cloud_app"])), expected)
        self.assertEqual(os.path.normcase(os.path.dirname(paths["db"])), expected)
        for key in ("od_config", "cloud_config"):
            self.assertEqual(os.path.normcase(paths[key]), os.path.normcase(os.path.join(expected, "cloud_config.json")))
        for key in ("od_tokens", "cloud_tokens"):
            self.assertEqual(os.path.normcase(paths[key]), os.path.normcase(os.path.join(expected, "cloud_tokens")))

    def test_source_paths_use_database_directory_not_import_location(self):
        _, paths = self._probe(meipass=os.path.join(ROOT, "fake-meipass"))
        self._assert_unified(paths, ROOT)

    def test_frozen_dist_and_dist_version_paths_use_project_data_directory(self):
        for dist_name in ("dist", "dist_v46", "dist_v47", "dist_v48"):
            with self.subTest(dist_name=dist_name):
                folder, paths = self._probe(
                    frozen_exe=os.path.join(ROOT, dist_name, "NamasteBuddha", "NamasteBuddha.exe"),
                    meipass=os.path.join(ROOT, "fake-meipass"),
                )
                self._assert_unified(paths, ROOT)

    def test_frozen_standalone_executable_uses_executable_directory(self):
        with tempfile.TemporaryDirectory(prefix="namaste-frozen-") as folder:
            exe_dir = os.path.join(folder, "Desktop")
            _, paths = self._probe(frozen_exe=os.path.join(exe_dir, "NamasteBuddha.exe"))
            self._assert_unified(paths, exe_dir)

    def test_data_dir_override_wins_for_source_and_frozen_runs(self):
        with tempfile.TemporaryDirectory(prefix="namaste-override-") as folder:
            for frozen_exe in (None, os.path.join(folder, "dist", "NamasteBuddha", "NamasteBuddha.exe")):
                with self.subTest(frozen=bool(frozen_exe)):
                    _, paths = self._probe(data_dir=folder, frozen_exe=frozen_exe)
                    self._assert_unified(paths, folder)


class ConfigAndStorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="namaste-onedrive-config-")
        self.addCleanup(self.temp.cleanup)
        self.config_path = os.path.join(self.temp.name, "cloud_config.json")
        self.token_dir = os.path.join(self.temp.name, "cloud_tokens")
        self.config_patch = patch.object(onedrive_sync, "CONFIG_PATH", self.config_path)
        self.token_patch = patch.object(onedrive_sync, "TOKEN_DIR", self.token_dir)
        self.config_patch.start(); self.token_patch.start()
        self.addCleanup(self.config_patch.stop); self.addCleanup(self.token_patch.stop)
        self.post_patch = patch.object(onedrive_sync.requests, "post", side_effect=AssertionError("Network forbidden"))
        self.get_patch = patch.object(onedrive_sync.requests, "get", side_effect=AssertionError("Network forbidden"))
        self.post_patch.start(); self.get_patch.start()
        self.addCleanup(self.post_patch.stop); self.addCleanup(self.get_patch.stop)

    def test_client_id_validation_rejects_missing_secret_and_url_values(self):
        self.assertEqual(onedrive_sync.validate_client_id("  " + CLIENT_ID.upper() + "  "), CLIENT_ID)
        for invalid in ("", "not-a-guid", "FAKE_CLIENT_SECRET", "https://example.invalid/client"):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError) as caught:
                    onedrive_sync.validate_client_id(invalid)
                if invalid:
                    self.assertNotIn(invalid, str(caught.exception))
        with self.assertRaises(ValueError):
            onedrive_sync.request_device_code("FAKE_CLIENT_SECRET")

    def test_save_client_id_preserves_other_settings_and_stores_no_secret(self):
        original = {"google_client": "client.json", "folder": "backups", "accounts": {"legacy": {"provider": "google"}},
                    "onedrive_client_secret": ""}
        Path(self.config_path).write_text(json.dumps(original), encoding="utf-8")
        self.assertEqual(onedrive_sync.save_client_id(CLIENT_ID.upper()), CLIENT_ID)
        saved = json.loads(Path(self.config_path).read_text(encoding="utf-8"))
        self.assertEqual(saved["onedrive_client_id"], CLIENT_ID)
        self.assertEqual(saved["google_client"], original["google_client"])
        self.assertEqual(saved["folder"], original["folder"])
        self.assertEqual(saved["accounts"], original["accounts"])
        self.assertNotIn("client_secret", saved)
        self.assertNotIn("onedrive_client_secret", saved)
        self.assertNotIn("FAKE_CLIENT_SECRET", Path(self.config_path).read_text(encoding="utf-8"))

    def test_unreadable_config_is_not_overwritten(self):
        original = "{not valid json"
        Path(self.config_path).write_text(original, encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "no changes were saved"):
            onedrive_sync.save_client_id(CLIENT_ID)
        self.assertEqual(Path(self.config_path).read_text(encoding="utf-8"), original)

    def test_configured_requires_a_valid_public_client_id(self):
        for value, expected in (("", False), ("bad", False), (CLIENT_ID, True)):
            with self.subTest(expected=expected), patch.object(onedrive_sync, "_load_config", return_value={"onedrive_client_id": value}):
                self.assertEqual(onedrive_sync.OneDriveClient("primary").configured(), expected)
                self.assertEqual(onedrive_sync.get_client_id(), CLIENT_ID if expected else "")

    def test_dpapi_unavailable_fails_closed_without_creating_a_token_file(self):
        with patch.object(onedrive_sync, "_dpapi_available", return_value=False), \
                patch.object(onedrive_sync, "_dpapi_encrypt", side_effect=AssertionError("Must not encrypt")):
            with self.assertRaisesRegex(RuntimeError, "DPAPI"):
                onedrive_sync.save_token("primary", {"access_token": "FAKE_ACCESS"})
        self.assertFalse(Path(onedrive_sync.token_path("primary")).exists())

    def test_dpapi_encryption_failure_does_not_leave_a_partial_token_file(self):
        with patch.object(onedrive_sync, "_dpapi_available", return_value=True), \
                patch.object(onedrive_sync, "_dpapi_encrypt", side_effect=RuntimeError("DPAPI failed")):
            with self.assertRaisesRegex(RuntimeError, "DPAPI failed"):
                onedrive_sync.save_token("primary", {"access_token": "FAKE_ACCESS"})
        self.assertFalse(Path(onedrive_sync.token_path("primary")).exists())


class DeviceCodeStateTests(unittest.TestCase):
    def setUp(self):
        self.post_patch = patch.object(onedrive_sync.requests, "post", side_effect=AssertionError("Network forbidden"))
        self.get_patch = patch.object(onedrive_sync.requests, "get", side_effect=AssertionError("Network forbidden"))
        self.post_patch.start(); self.get_patch.start()
        self.addCleanup(self.post_patch.stop); self.addCleanup(self.get_patch.stop)

    def test_pending_slow_down_then_success_uses_fake_clock(self):
        responses = [
            FakeResponse(400, {"error": "authorization_pending"}),
            FakeResponse(400, {"error": "slow_down"}),
            FakeResponse(200, {"access_token": "FAKE_ACCESS", "refresh_token": "FAKE_REFRESH", "expires_in": "3600"}),
        ]
        now = [0.0]
        sleeps = []

        def sleep(seconds):
            sleeps.append(seconds)
            now[0] += seconds

        with patch.object(onedrive_sync.requests, "post", side_effect=responses) as post, \
                patch.object(onedrive_sync.time, "time", side_effect=lambda: now[0]), \
                patch.object(onedrive_sync.time, "sleep", side_effect=sleep):
            token = onedrive_sync.poll_for_token(CLIENT_ID, "FAKE_DEVICE_CODE", interval=5, expires_in=60)
        self.assertEqual(sleeps, [5, 5, 10])
        self.assertEqual(post.call_count, 3)
        self.assertEqual(token["expires_in"], 3600)
        self.assertIn("access_token", token)
        self.assertIn("refresh_token", token)

    def test_authorize_callbacks_challenge_and_uses_server_expiry(self):
        challenge = {
            "device_code": "FAKE_DEVICE_CODE", "user_code": "FAKE_USER_CODE",
            "verification_uri": "https://microsoft.com/devicelogin", "interval": 3, "expires_in": 17,
        }
        callbacks = []
        with patch.object(onedrive_sync, "request_device_code", return_value=challenge), \
                patch.object(onedrive_sync, "poll_for_token", return_value={"access_token": "FAKE_ACCESS"}) as poll, \
                patch.object(onedrive_sync, "save_token") as save:
            token = onedrive_sync.authorize(CLIENT_ID, label="primary", on_code_callback=lambda uri, code: callbacks.append((uri, code)))
        self.assertEqual(callbacks, [("https://microsoft.com/devicelogin", "FAKE_USER_CODE")])
        poll.assert_called_once_with(CLIENT_ID, "FAKE_DEVICE_CODE", interval=3, expires_in=17)
        save.assert_called_once()
        self.assertEqual(save.call_args.args[0], "primary")
        self.assertEqual(save.call_args.args[1]["client_id"], CLIENT_ID)
        self.assertEqual(token["client_id"], CLIENT_ID)

    def test_declined_authorization_never_saves_a_token(self):
        with patch.object(onedrive_sync, "request_device_code", return_value={
            "device_code": "FAKE_DEVICE_CODE", "user_code": "FAKE_USER_CODE",
            "verification_uri": "https://microsoft.com/devicelogin",
        }), patch.object(onedrive_sync, "poll_for_token", side_effect=RuntimeError("authorization_declined")), \
                patch.object(onedrive_sync, "save_token") as save:
            with self.assertRaisesRegex(RuntimeError, "authorization_declined"):
                onedrive_sync.authorize(CLIENT_ID, on_code_callback=lambda _uri, _code: None)
        save.assert_not_called()

    def test_pending_until_deadline_times_out_without_network_or_real_sleep(self):
        now = [0.0]

        def sleep(seconds):
            now[0] += seconds

        with patch.object(onedrive_sync.requests, "post", return_value=FakeResponse(400, {"error": "authorization_pending"})), \
                patch.object(onedrive_sync.time, "time", side_effect=lambda: now[0]), \
                patch.object(onedrive_sync.time, "sleep", side_effect=sleep):
            with self.assertRaisesRegex(RuntimeError, "timed out"):
                onedrive_sync.poll_for_token(CLIENT_ID, "FAKE_DEVICE_CODE", interval=5, expires_in=10)

    def test_terminal_error_does_not_expose_response_body(self):
        response = FakeResponse(400, {"error": "invalid_grant"}, text="FAKE_RESPONSE_SECRET")
        with patch.object(onedrive_sync.requests, "post", return_value=response), \
                patch.object(onedrive_sync.time, "sleep"):
            with self.assertRaises(RuntimeError) as caught:
                onedrive_sync.poll_for_token(CLIENT_ID, "FAKE_DEVICE_CODE", interval=1, expires_in=5)
        self.assertIn("invalid_grant", str(caught.exception))
        self.assertNotIn("FAKE_RESPONSE_SECRET", str(caught.exception))


class ProviderRoutingTests(unittest.TestCase):
    def setUp(self):
        self.google_instances = []
        self.onedrive_instances = []
        self.saved_configs = []
        outer = self

        class FakeGoogle:
            def __init__(self, label):
                self.label = label
                self.authorized = False
                self.disconnected = False
                outer.google_instances.append(self)

            def authorize(self):
                self.authorized = True

            def disconnect(self):
                self.disconnected = True

        class FakeOneDrive:
            client_id = CLIENT_ID

            def __init__(self, label):
                self.label = label
                self.identity_calls = 0
                self.disconnected = False
                outer.onedrive_instances.append(self)

            def configured(self):
                return True

            def connected(self):
                return True

            def verified_identity(self):
                self.identity_calls += 1
                return {"email": "verified@example.invalid", "verified": True}

            def disconnect(self):
                self.disconnected = True

        self.FakeGoogle = FakeGoogle
        self.FakeOneDrive = FakeOneDrive
        for target, name, value in ((cloud_backup, "GoogleDriveClient", FakeGoogle),
                                    (cloud_backup, "OneDriveClient", FakeOneDrive),
                                    (cloud_backup, "ONEDRIVE_AVAILABLE", True),
                                    (cloud_backup, "onedrive_sync", onedrive_sync)):
            patcher = patch.object(target, name, value)
            patcher.start(); self.addCleanup(patcher.stop)
        self.post_patch = patch.object(onedrive_sync.requests, "post", side_effect=AssertionError("Network forbidden"))
        self.get_patch = patch.object(onedrive_sync.requests, "get", side_effect=AssertionError("Network forbidden"))
        self.post_patch.start(); self.get_patch.start()
        self.addCleanup(self.post_patch.stop); self.addCleanup(self.get_patch.stop)

    def _config(self, provider):
        return {"accounts": {"primary": {"provider": provider}}, "allocation": {}}

    def _patch_config(self, config):
        load = patch.object(cloud_backup, "_load_config", side_effect=lambda: copy.deepcopy(config))
        save = patch.object(cloud_backup, "_save_config", side_effect=lambda value: self.saved_configs.append(copy.deepcopy(value)))
        load.start(); save.start()
        self.addCleanup(load.stop); self.addCleanup(save.stop)

    def test_add_account_selects_provider_and_preserves_existing_accounts(self):
        config = {"accounts": {"legacy": {"provider": "google", "priority": 2}}}
        self._patch_config(config)
        cloud_backup.add_storage_account("primary", provider="onedrive", priority=7)
        saved = self.saved_configs[-1]
        self.assertEqual(saved["accounts"]["primary"]["provider"], "onedrive")
        self.assertEqual(saved["accounts"]["primary"]["priority"], 7)
        self.assertEqual(saved["accounts"]["legacy"], config["accounts"]["legacy"])
        with self.assertRaises(ValueError):
            cloud_backup.add_storage_account("bad", provider="other")

    def test_onedrive_reauthorize_uses_device_code_and_verified_identity(self):
        self._patch_config(self._config("onedrive"))
        callbacks = []
        with patch.object(onedrive_sync, "save_client_id", return_value=CLIENT_ID), \
                patch.object(onedrive_sync, "authorize", return_value={"access_token": "FAKE_ACCESS"}) as authorize:
            result = cloud_backup.authorize_storage_account("primary", on_code_callback=callbacks.append, client_id=CLIENT_ID)
        authorize.assert_called_once_with(CLIENT_ID, label="primary", on_code_callback=callbacks.append)
        self.assertEqual(result["provider"], "onedrive")
        self.assertEqual(result["identity"]["email"], "verified@example.invalid")
        self.assertEqual(self.onedrive_instances[0].identity_calls, 1)
        self.assertEqual(self.google_instances, [])
        self.assertEqual(self.saved_configs[-1]["accounts"]["primary"]["status"], "Connected")

    def test_google_reauthorize_keeps_google_flow_and_never_calls_onedrive(self):
        self._patch_config(self._config("google"))
        with patch.object(onedrive_sync, "authorize", side_effect=AssertionError("OneDrive must not be used")) as authorize:
            result = cloud_backup.authorize_storage_account("primary")
        authorize.assert_not_called()
        self.assertEqual(result["provider"], "google")
        self.assertTrue(self.google_instances[0].authorized)
        self.assertEqual(self.onedrive_instances, [])

    def test_disconnect_selects_only_the_accounts_provider_client(self):
        for provider, expected_class in (("google", self.FakeGoogle), ("onedrive", self.FakeOneDrive)):
            with self.subTest(provider=provider):
                self.google_instances.clear(); self.onedrive_instances.clear(); self.saved_configs.clear()
                self._patch_config(self._config(provider))
                client = cloud_backup.disconnect_storage_account("primary")
                self.assertIsInstance(client, expected_class)
                self.assertTrue(client.disconnected)
                other = self.onedrive_instances if provider == "google" else self.google_instances
                self.assertEqual(other, [])
                self.assertEqual(self.saved_configs[-1]["accounts"]["primary"]["status"], "Not Connected")

    def test_invalid_or_unavailable_onedrive_never_falls_back_to_google(self):
        self._patch_config({"accounts": {"primary": {"provider": "invalid"}}})
        with self.assertRaises(ValueError):
            cloud_backup._storage_client("primary")
        self.assertEqual(self.google_instances, [])

        self._patch_config(self._config("onedrive"))
        with patch.object(cloud_backup, "ONEDRIVE_AVAILABLE", False):
            with self.assertRaisesRegex(RuntimeError, "unavailable"):
                cloud_backup._storage_client("primary")
        self.assertEqual(self.google_instances, [])

    def test_live_sync_skips_connected_token_without_valid_client_id(self):
        self._patch_config(self._config("onedrive"))
        with patch.object(cloud_backup, "OneDriveClient") as factory:
            factory.return_value.configured.return_value = False
            factory.return_value.connected.return_value = True
            with self.assertRaisesRegex(RuntimeError, "No connected OneDrive account"):
                cloud_backup._onedrive_client_for_live_sync()
            factory.return_value.connected.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
