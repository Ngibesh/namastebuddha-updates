"""Isolated FastAPI integration tests for the production OneDrive relay routes."""
from __future__ import annotations

import base64
import contextlib
import datetime
import gc
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
RELAY = ROOT / "android" / "src" / "com" / "namastebuddha" / "app" / "core" / "relay"
CORE = RELAY.parent
HARNESS = ROOT / "ops" / "AndroidRelayWireTest.java"
JDK = Path(os.environ.get("ANDROID_JDK_HOME", str(ROOT / "apk" / "devtools" / "jdk17" / "jdk-17.0.21+9")))

# Import-time receipt/invoice directories must also point at a fixture.
_IMPORT_TEMP = tempfile.TemporaryDirectory(prefix="namaste-relay-import-test-")
_OLD_IMPORT_DATA_DIR = os.environ.get("NAMASTE_BUDDHA_DATA_DIR")
os.environ["NAMASTE_BUDDHA_DATA_DIR"] = _IMPORT_TEMP.name

import database  # noqa: E402
import onedrive_relay as relay  # noqa: E402
import server  # noqa: E402
import server_relay  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


def _cleanup_import_fixture():
    server_relay.clear_relay_store_cache()
    gc.collect()
    for attempt in range(20):
        try:
            _IMPORT_TEMP.cleanup()
            break
        except PermissionError:
            gc.collect()
            if attempt == 19:
                raise
            time.sleep(0.05)
    if _OLD_IMPORT_DATA_DIR is None:
        os.environ.pop("NAMASTE_BUDDHA_DATA_DIR", None)
    else:
        os.environ["NAMASTE_BUDDHA_DATA_DIR"] = _OLD_IMPORT_DATA_DIR


unittest.addModuleCleanup(_cleanup_import_fixture)


class SimulatedCrash(BaseException):
    pass


class ServerRelayIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="namaste-server-relay-test-")
        self.old_data_dir = os.environ.get("NAMASTE_BUDDHA_DATA_DIR")
        self.old_db_path = database.DB_PATH
        self.old_base_dir = database.BASE_DIR
        self.client = None
        self.addCleanup(self._cleanup_fixture)
        os.environ["NAMASTE_BUDDHA_DATA_DIR"] = self.temp.name
        database.BASE_DIR = self.temp.name
        database.DB_PATH = str(Path(self.temp.name) / "erp.db")
        server_relay.clear_relay_store_cache()
        database.init_db()
        self._seed()
        self.client = TestClient(server.app, base_url="https://erp.example")

    def _cleanup_fixture(self):
        if self.client is not None:
            self.client.close()
            self.client = None
        server_relay.clear_relay_store_cache()
        database.DB_PATH = self.old_db_path
        database.BASE_DIR = self.old_base_dir
        if self.old_data_dir is None:
            os.environ.pop("NAMASTE_BUDDHA_DATA_DIR", None)
        else:
            os.environ["NAMASTE_BUDDHA_DATA_DIR"] = self.old_data_dir
        gc.collect()
        for attempt in range(20):
            try:
                self.temp.cleanup()
                break
            except PermissionError:
                gc.collect()
                if attempt == 19:
                    raise
                time.sleep(0.05)

    @contextlib.contextmanager
    def _db(self):
        connection = database.get_db()
        try:
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _seed(self):
        permissions = {
            "admissions": True, "enrollments": True, "students": True,
            "payments": True, "billing": True,
        }
        with self._db() as connection:
            for username, role, full_name, granted in (
                ("relay-admin", "Admin", "Relay Administrator", {}),
                ("relay-staff", "Receptionist", "Relay Staff", permissions),
                ("relay-other", "Receptionist", "Other Relay User", permissions),
            ):
                cursor = connection.execute(
                    """INSERT INTO users(username, password, full_name, role, active, permissions)
                       VALUES (?, ?, ?, ?, 1, ?)""",
                    (username, "fixture-only", full_name, role, json.dumps(granted)),
                )
                token = username + "-bearer-token"
                connection.execute(
                    """INSERT INTO api_sessions(token_hash, user_id, created_at, expires_at)
                       VALUES (?, ?, ?, ?)""",
                    (
                        server._hash_token(token), cursor.lastrowid,
                        "2026-01-01T00:00:00", "2999-01-01T00:00:00",
                    ),
                )
                if username == "relay-admin":
                    self.admin_id = cursor.lastrowid
                    self.admin_token = token
                elif username == "relay-staff":
                    self.staff_id = cursor.lastrowid
                    self.staff_token = token
                else:
                    self.other_id = cursor.lastrowid
                    self.other_token = token
            self.course_id = connection.execute(
                """INSERT INTO courses(name, type, duration_days, fee, active, deleted)
                   VALUES (?, ?, ?, ?, 1, 0)""",
                ("Relay Course", "License", 45, "10000.00"),
            ).lastrowid

    def _headers(self, token=None):
        return {"Authorization": "Bearer " + (token or self.admin_token)}

    def _enroll(self, device_id="device-1", user_id=None, token=None):
        response = self.client.post(
            "/api/relay/devices/enroll",
            headers=self._headers(token),
            json={"device_id": device_id, "user_id": str(user_id or self.staff_id)},
        )
        self.assertEqual(response.status_code, 201, response.text)
        result = response.json()
        encoded = result["secret"]
        secret = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
        self.assertEqual(len(secret), 32)
        self.assertEqual(result["user_id"], str(user_id or self.staff_id))
        ack = result["ack_verification"]
        encoded_ack = ack["secret"]
        ack_secret = base64.urlsafe_b64decode(encoded_ack + "=" * (-len(encoded_ack) % 4))
        self.assertEqual(len(ack_secret), 32)
        self.assertNotEqual(ack_secret, secret)
        self.assertGreater(ack["expires_at"], ack["issued_at"])
        return {
            **result, "secret": secret,
            "ack_verification": {**ack, "secret": ack_secret},
        }

    def _envelope(self, enrollment, *, now=None, user_id=None, permissions=None):
        now = now or int(time.time())
        unsigned = relay.DeviceEnvelope(
            device_id=enrollment["device_id"], user_id=user_id or enrollment["user_id"],
            issued_at=now - 60, expires_at=now + 3600, key_id=enrollment["key_id"],
            permissions=tuple(permissions or (
                relay.EntityPermission(entity, operation)
                for entity, operation in sorted(relay.ALLOWLIST)
            )),
            revoked=False, revocation_version=0,
        )
        return relay.sign_envelope(unsigned, enrollment["secret"]), now

    def _entry(self, entity, payload, *, entry_id=None, key=None):
        return relay.JournalEntry(
            entry_id=entry_id or entity + "-entry",
            entity=entity, operation="create", payload=payload,
            idempotency_key=key or entity + "-idempotency-key",
        )

    def _journal(self, envelope, secret, entries, *, now, sequence=1, journal_id="journal-1"):
        return relay.sign_journal(relay.build_journal(
            envelope, journal_id, sequence, relay.utc_timestamp(now - 1), entries,
        ), secret)

    def _send(self, envelope, journal):
        return self.client.post(
            "/api/relay/receive", json={"envelope": envelope.to_dict(), "journal": journal.to_dict()},
        )

    def _student_payload(self, admission_no="ADM-RELAY-001"):
        return {
            "admission_no": admission_no, "name": "Relay Student",
            "admission_date": "2026-11-17", "father_name": "Relay Father",
            "phone": "9800000000", "email": "relay@example.test",
            "address": "Kathmandu", "license_category": "A",
        }

    def _scalar(self, sql, parameters=()):
        with self._db() as connection:
            return connection.execute(sql, parameters).fetchone()[0]

    def test_admin_enrollment_list_and_non_admin_denial(self):
        denied = self.client.post(
            "/api/relay/devices/enroll", headers=self._headers(self.staff_token),
            json={"device_id": "denied-device", "user_id": str(self.staff_id)},
        )
        self.assertEqual(denied.status_code, 403)
        insecure = self.client.post(
            "http://erp.example/api/relay/devices/enroll", headers=self._headers(),
            json={"device_id": "insecure-device", "user_id": str(self.staff_id)},
        )
        self.assertEqual(insecure.status_code, 403)
        enrollment = self._enroll()
        listing = self.client.get("/api/relay/devices", headers=self._headers())
        self.assertEqual(listing.status_code, 200, listing.text)
        self.assertEqual(listing.json()["devices"][0]["user_id"], str(self.staff_id))
        self.assertNotIn("secret", listing.text)
        self.assertNotIn(base64.urlsafe_b64encode(enrollment["secret"]).decode(), listing.text)
        self.assertEqual(self._scalar(
            "SELECT COUNT(*) FROM relay_devices WHERE device_id = ?", ("device-1",),
        ), 1)
        self.assertEqual(self._scalar(
            "SELECT COUNT(*) FROM relay_devices WHERE device_id IN ('denied-device', 'insecure-device')",
        ), 0)
        for method, path in (
            ("GET", "/api/relay/pending"), ("POST", "/api/relay/recover"),
            ("GET", "/api/relay/conflicts"), ("GET", "/api/relay/quarantined"),
        ):
            with self.subTest(path=path):
                self.assertEqual(getattr(self.client, method.lower())(
                    path, headers=self._headers(self.staff_token),
                ).status_code, 403)
                self.assertEqual(getattr(self.client, method.lower())(
                    path, headers=self._headers(),
                ).status_code, 200)

    def test_staff_self_enrollment_succeeds_with_one_time_credentials(self):
        unauthenticated = self.client.post(
            "/api/relay/devices/self-enroll", json={"device_id": "no-session-device"},
        )
        self.assertEqual(unauthenticated.status_code, 401)

        response = self.client.post(
            "/api/relay/devices/self-enroll", headers=self._headers(self.staff_token),
            json={"device_id": "self-device"},
        )
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.headers["pragma"], "no-cache")
        body = response.json()
        self.assertEqual(set(body), {
            "device_id", "user_id", "enrolled_at", "key_id", "issued_at", "expires_at",
            "secret", "secret_encoding", "secret_bytes", "ack_verification",
        })
        self.assertEqual(body["device_id"], "self-device")
        self.assertEqual(body["user_id"], str(self.staff_id))
        self.assertEqual(body["secret_encoding"], "base64url")
        self.assertEqual(body["secret_bytes"], 32)
        ack = body["ack_verification"]
        self.assertEqual(set(ack), {
            "ack_key_id", "issued_at", "expires_at", "secret",
            "secret_encoding", "secret_bytes",
        })
        self.assertEqual(ack["secret_encoding"], "base64url")
        self.assertEqual(ack["secret_bytes"], 32)
        secret = base64.urlsafe_b64decode(body["secret"] + "=" * (-len(body["secret"]) % 4))
        ack_secret = base64.urlsafe_b64decode(ack["secret"] + "=" * (-len(ack["secret"]) % 4))
        self.assertEqual(len(secret), 32)
        self.assertEqual(len(ack_secret), 32)
        self.assertNotEqual(secret, ack_secret)
        self.assertGreater(ack["expires_at"], ack["issued_at"])
        self.assertEqual(self._scalar(
            "SELECT user_id FROM relay_devices WHERE device_id = ?", ("self-device",),
        ), str(self.staff_id))

        # Enrollment is the only credential disclosure; metadata reads are sanitized.
        listing = self.client.get("/api/relay/devices", headers=self._headers())
        self.assertEqual(listing.status_code, 200, listing.text)
        self.assertNotIn(body["secret"], listing.text)
        self.assertNotIn(ack["secret"], listing.text)
        store = server_relay.get_relay_store(server._is_admin)
        self.assertNotIn("secret", vars(store.get_key("self-device", body["key_id"])))
        self.assertNotIn("secret", vars(store.get_ack_key("self-device", ack["ack_key_id"])))

        enrollment = {
            **body, "secret": secret,
            "ack_verification": {**ack, "secret": ack_secret},
        }
        envelope, now = self._envelope(enrollment)
        journal = self._journal(envelope, secret, [
            self._entry("student", self._student_payload()),
        ], now=now)
        receipt = self._send(envelope, journal)
        self.assertEqual(receipt.status_code, 200, receipt.text)
        acknowledgement = receipt.json()["acknowledgements"][0]
        relay.verify_device_acknowledgement(
            acknowledgement, ack_secret, device_id="self-device",
            ack_key_id=ack["ack_key_id"], expires_at=ack["expires_at"],
        )

    def test_self_enrollment_response_is_byte_canonical_for_android(self):
        device_id = "00112233-4455-6677-8899-aabbccddeeff"
        response = self.client.post(
            "/api/relay/devices/self-enroll", headers=self._headers(self.staff_token),
            json={"device_id": device_id},
        )
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        identity = self.client.get("/api/auth/me", headers=self._headers(self.staff_token))
        self.assertEqual(identity.status_code, 200, identity.text)
        user = identity.json()["user"]
        body = response.json()

        # Negative control: the old server's insertion order is semantically equal
        # but must be rejected by the real Java canonical-byte check.
        legacy = {
            "device_id": body["device_id"], "user_id": body["user_id"],
            "enrolled_at": body["enrolled_at"], "key_id": body["key_id"],
            "issued_at": body["issued_at"], "expires_at": body["expires_at"],
            "secret": body["secret"], "secret_encoding": body["secret_encoding"],
            "secret_bytes": body["secret_bytes"],
            "ack_verification": {
                "ack_key_id": body["ack_verification"]["ack_key_id"],
                "issued_at": body["ack_verification"]["issued_at"],
                "expires_at": body["ack_verification"]["expires_at"],
                "secret": body["ack_verification"]["secret"],
                "secret_encoding": body["ack_verification"]["secret_encoding"],
                "secret_bytes": body["ack_verification"]["secret_bytes"],
            },
        }
        legacy_raw = json.dumps(legacy, separators=(",", ":")).encode("utf-8")
        self.assertEqual(body, json.loads(legacy_raw))
        self.assertNotEqual(response.content, legacy_raw)

        classes = Path(self.temp.name) / "java-classes"
        classes.mkdir()
        sources = sorted(
            source for source in RELAY.glob("*.java")
            if not source.name.endswith("HostTest.java")
        ) + [CORE / name for name in (
            "Clock.java", "JsonValues.java", "NativeRequest.java", "QueuedMutation.java", "ServerBase.java",
        )]
        javac = str(JDK / "bin" / ("javac.exe" if os.name == "nt" else "javac"))
        compiled = subprocess.run(
            [javac, "--release", "8", "-encoding", "UTF-8", "-d", str(classes)]
            + [str(source) for source in sources] + [str(HARNESS)],
            cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", timeout=180,
        )
        self.assertEqual(compiled.returncode, 0, compiled.stdout)

        def contract_command(raw):
            return {
                "op": "enrollment", "origin": "https://erp.example", "token": "fixture-bearer",
                "status": 201, "raw_base64": base64.b64encode(raw).decode("ascii"),
                "device_id": device_id, "user_id": str(self.staff_id), "user": user,
                "now": str(int(time.time())),
            }

        commands = (contract_command(response.content), contract_command(legacy_raw))
        lines = [base64.b64encode(
            json.dumps(command, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        ).decode("ascii") for command in commands]
        java = str(JDK / "bin" / ("java.exe" if os.name == "nt" else "java"))
        result = subprocess.run(
            [java, "-cp", str(classes), "com.namastebuddha.app.core.relay.AndroidRelayWireTest"], cwd=ROOT,
            input="\n".join(lines) + "\n", stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        output = result.stdout.splitlines()
        self.assertEqual(len(output), 2, result.stdout)
        accepted, rejected = [json.loads(base64.b64decode(line).decode("utf-8")) for line in output]
        self.assertIs(accepted.get("ok"), True, accepted)
        self.assertIs(accepted["byte_equal"], True)
        self.assertEqual(response.content, base64.b64decode(accepted["canonical_base64"]))
        self.assertEqual(response.content, relay.canonical_bytes(body, max_bytes=64 * 1024))
        self.assertEqual(accepted["request_url"], "https://erp.example/api/relay/devices/self-enroll")
        self.assertEqual(accepted["request_body"], '{"device_id":"' + device_id + '"}')
        self.assertEqual(accepted["device_id"], device_id)
        self.assertEqual(accepted["user_id"], str(self.staff_id))
        self.assertEqual(accepted["key_id"], body["key_id"])
        self.assertEqual(accepted["ack_key_id"], body["ack_verification"]["ack_key_id"])
        self.assertIs(rejected.get("ok"), False, rejected)
        self.assertEqual(rejected["code"], "validation_error")
        self.assertEqual(rejected["message"], "Enrollment response is not canonical JSON")

    def test_self_enrollment_rejects_another_users_identity_and_device(self):
        server_relay.get_relay_store(server._is_admin)
        supplied_identity = self.client.post(
            "/api/relay/devices/self-enroll", headers=self._headers(self.staff_token),
            json={"device_id": "targeted-device", "user_id": str(self.other_id)},
        )
        self.assertEqual(supplied_identity.status_code, 422)
        self.assertEqual(self._scalar(
            "SELECT COUNT(*) FROM relay_devices WHERE device_id = ?", ("targeted-device",),
        ), 0)

        self._enroll("other-device", self.other_id)
        conflict = self.client.post(
            "/api/relay/devices/self-enroll", headers=self._headers(self.staff_token),
            json={"device_id": "other-device"},
        )
        self.assertEqual(conflict.status_code, 409, conflict.text)
        self.assertEqual(conflict.json()["detail"]["code"], "device_id_conflict")
        self.assertEqual(self._scalar(
            "SELECT user_id FROM relay_devices WHERE device_id = ?", ("other-device",),
        ), str(self.other_id))
        for table in ("relay_device_keys", "relay_device_ack_keys"):
            with self.subTest(table=table):
                self.assertEqual(self._scalar(
                    f"SELECT COUNT(*) FROM {table} WHERE device_id = ?", ("other-device",),
                ), 1)

    def test_self_enrollment_denies_http_and_inactive_users(self):
        insecure = self.client.post(
            "http://erp.example/api/relay/devices/self-enroll",
            headers=self._headers(self.staff_token), json={"device_id": "insecure-self-device"},
        )
        self.assertEqual(insecure.status_code, 403)
        self.assertEqual(insecure.headers["cache-control"], "no-store")
        server_relay.get_relay_store(server._is_admin)
        with self._db() as connection:
            connection.execute("UPDATE users SET active = 0 WHERE id = ?", (self.staff_id,))
        inactive = self.client.post(
            "/api/relay/devices/self-enroll", headers=self._headers(self.staff_token),
            json={"device_id": "inactive-self-device"},
        )
        self.assertEqual(inactive.status_code, 401)
        self.assertEqual(self._scalar(
            "SELECT COUNT(*) FROM relay_devices WHERE device_id IN (?, ?)",
            ("insecure-self-device", "inactive-self-device"),
        ), 0)

    def test_self_enrollment_rejects_malformed_and_oversized_device_ids(self):
        for device_id, status in (
            ("", 400), ("bad/device", 400), ("bad\ndevice", 400),
            ("d" * 129, 400), (123, 422),
        ):
            with self.subTest(device_id=device_id):
                response = self.client.post(
                    "/api/relay/devices/self-enroll", headers=self._headers(self.staff_token),
                    json={"device_id": device_id},
                )
                self.assertEqual(response.status_code, status, response.text)
        self.assertEqual(self._scalar("SELECT COUNT(*) FROM relay_devices"), 0)

    def test_self_enrollment_does_not_change_admin_enrollment_authorization(self):
        own = self.client.post(
            "/api/relay/devices/self-enroll", headers=self._headers(self.staff_token),
            json={"device_id": "staff-own-device"},
        )
        self.assertEqual(own.status_code, 201, own.text)
        denied = self.client.post(
            "/api/relay/devices/enroll", headers=self._headers(self.staff_token),
            json={"device_id": "staff-admin-route", "user_id": str(self.other_id)},
        )
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(self._scalar(
            "SELECT COUNT(*) FROM relay_devices WHERE device_id = ?", ("staff-admin-route",),
        ), 0)
        admin = self.client.post(
            "/api/relay/devices/enroll", headers=self._headers(),
            json={"device_id": "admin-device", "user_id": str(self.other_id)},
        )
        self.assertEqual(admin.status_code, 201, admin.text)
        self.assertEqual(admin.json()["user_id"], str(self.other_id))
        self.assertEqual(self._scalar(
            "SELECT COUNT(*) FROM relay_devices WHERE device_id IN (?, ?)",
            ("staff-own-device", "admin-device"),
        ), 2)

    def test_ack_key_provisioning_rotation_and_no_store(self):
        enrollment_response = self.client.post(
            "/api/relay/devices/enroll", headers=self._headers(),
            json={"device_id": "device-1", "user_id": str(self.staff_id)},
        )
        self.assertEqual(enrollment_response.status_code, 201)
        self.assertEqual(enrollment_response.headers["cache-control"], "no-store")
        body = enrollment_response.json()
        self.assertNotIn("relay-ack-secret", body)
        self.assertNotEqual(body["secret"], body["ack_verification"]["secret"])
        encoded = body["ack_verification"]["secret"]
        first_ack_secret = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
        enrollment = {
            **body, "secret": base64.urlsafe_b64decode(
                body["secret"] + "=" * (-len(body["secret"]) % 4)
            ),
            "ack_verification": {**body["ack_verification"], "secret": first_ack_secret},
        }
        envelope, now = self._envelope(enrollment)
        journal = self._journal(envelope, enrollment["secret"], [
            self._entry("student", self._student_payload()),
        ], now=now)
        first_receipt = self._send(envelope, journal)
        self.assertEqual(first_receipt.status_code, 200, first_receipt.text)
        first_ack = first_receipt.json()["acknowledgements"][0]
        self.assertEqual(first_ack["ack_key_id"], enrollment["ack_verification"]["ack_key_id"])

        denied = self.client.post(
            "/api/relay/devices/device-1/ack-keys/rotate",
            headers=self._headers(self.staff_token), params={"expires_in_seconds": 3600},
        )
        self.assertEqual(denied.status_code, 403)
        insecure = self.client.post(
            "http://erp.example/api/relay/devices/device-1/ack-keys/rotate",
            headers=self._headers(), params={"expires_in_seconds": 3600},
        )
        self.assertEqual(insecure.status_code, 403)
        rotated_response = self.client.post(
            "/api/relay/devices/device-1/ack-keys/rotate",
            headers=self._headers(), params={"expires_in_seconds": 3600},
        )
        self.assertEqual(rotated_response.status_code, 201, rotated_response.text)
        self.assertEqual(rotated_response.headers["cache-control"], "no-store")
        rotated = rotated_response.json()
        self.assertNotEqual(rotated["ack_key_id"], enrollment["ack_verification"]["ack_key_id"])
        encoded = rotated["secret"]
        rotated_secret = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
        store = server_relay.get_relay_store(server._is_admin)
        self.assertTrue(store.get_ack_key("device-1", enrollment["ack_verification"]["ack_key_id"]).revoked)
        self.assertFalse(store.get_ack_key("device-1", rotated["ack_key_id"]).revoked)

        envelope2, now2 = self._envelope({
            **enrollment, "key_id": store.get_key("device-1", enrollment["key_id"]).key_id,
        }, now=now + 60)
        journal2 = self._journal(envelope2, enrollment["secret"], [
            self._entry("student", self._student_payload("ADM-RELAY-002")),
        ], now=now2, sequence=2, journal_id="journal-2")
        second_receipt = self._send(envelope2, journal2)
        self.assertEqual(second_receipt.status_code, 200, second_receipt.text)
        second_ack = second_receipt.json()["acknowledgements"][0]
        self.assertEqual(second_ack["ack_key_id"], rotated["ack_key_id"])
        relay.verify_device_acknowledgement(
            second_ack, rotated_secret, device_id="device-1",
            ack_key_id=rotated["ack_key_id"], expires_at=rotated["expires_at"],
        )
        # Rotation does not invalidate already-delivered evidence.
        relay.verify_device_acknowledgement(
            first_ack, first_ack_secret, device_id="device-1",
            ack_key_id=enrollment["ack_verification"]["ack_key_id"],
            expires_at=enrollment["ack_verification"]["expires_at"],
        )

    def test_unknown_and_invalid_signatures_are_denied(self):
        enrollment = self._enroll()
        envelope, now = self._envelope(enrollment)
        journal = self._journal(envelope, enrollment["secret"], [
            self._entry("student", self._student_payload()),
        ], now=now)
        unknown = dict(envelope.to_dict(), device_id="unknown-device")
        unknown_journal = self._journal(
            relay.DeviceEnvelope.from_mapping(unknown), enrollment["secret"], journal.entries, now=now,
        )
        response = self._send(relay.DeviceEnvelope.from_mapping(unknown), unknown_journal)
        self.assertEqual(response.status_code, 401, response.text)
        self.assertEqual(response.json()["detail"]["code"], "unknown_device")

        invalid_envelope = dict(envelope.to_dict(), signature="0" * 64)
        response = self._send(relay.DeviceEnvelope.from_mapping(invalid_envelope), journal)
        self.assertEqual(response.status_code, 401, response.text)
        self.assertEqual(response.json()["detail"]["code"], "invalid_signature")
        invalid_journal = dict(journal.to_dict(), signature="0" * 64)
        response = self.client.post(
            "/api/relay/receive", json={"envelope": envelope.to_dict(), "journal": invalid_journal},
        )
        self.assertEqual(response.status_code, 401, response.text)
        self.assertEqual(response.json()["detail"]["code"], "invalid_signature")
        self.assertEqual(self._scalar("SELECT COUNT(*) FROM students"), 0)

    def test_user_binding_mismatch_is_denied_before_staging(self):
        enrollment = self._enroll()
        envelope, now = self._envelope(enrollment, user_id=str(self.admin_id))
        journal = self._journal(envelope, enrollment["secret"], [
            self._entry("student", self._student_payload()),
        ], now=now)
        response = self._send(envelope, journal)
        self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(response.json()["detail"]["code"], "device_identity_mismatch")
        self.assertEqual(self._scalar("SELECT COUNT(*) FROM relay_envelopes"), 0)
        self.assertEqual(self._scalar("SELECT COUNT(*) FROM relay_journals"), 0)
        self.assertEqual(self._scalar("SELECT COUNT(*) FROM students"), 0)

    def test_all_four_create_operations_share_the_guarded_transaction(self):
        enrollment = self._enroll()
        envelope, now = self._envelope(enrollment)
        entries = [
            self._entry("student", self._student_payload()),
            self._entry("enrollment", {
                "student_id": 1, "course_id": self.course_id,
                "start_date": "2026-11-18", "fee": "10000.00", "discount": "500.00",
            }),
            self._entry("payment", {
                "student_id": 1, "course_id": self.course_id,
                "amount": "10000.00", "date": "2026-11-18", "method": "Cash",
            }),
            self._entry("billing", {
                "invoice_no": "INV-RELAY-001", "student_id": 1,
                "amount": "500.00", "discount": "50.00", "tax": "100.00",
                "date": "2026-11-18", "method": "Cash",
            }),
        ]
        journal = self._journal(envelope, enrollment["secret"], entries, now=now)
        response = self._send(envelope, journal)
        self.assertEqual(response.status_code, 200, response.text)
        acknowledgements = response.json()["acknowledgements"]
        self.assertEqual([item["status"] for item in acknowledgements], ["applied"] * 4)
        self.assertEqual([item["result_reference"] for item in acknowledgements], [
            "student:1", "enrollment:1", "payment:1", "billing:1",
        ])
        with self._db() as connection:
            course = connection.execute(
                "SELECT end_date, total_fee, deposit, balance FROM student_courses WHERE id = 1",
            ).fetchone()
            payment = connection.execute(
                "SELECT receipt_no, balance_before, balance_after, credit_after, issued_by FROM payments WHERE id = 1",
            ).fetchone()
            bill = connection.execute(
                "SELECT total, paid, due, advance_amount FROM billing WHERE id = 1",
            ).fetchone()
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM admission_forms").fetchone()[0], 1)
        self.assertEqual(course["end_date"], "2027-01-02")
        self.assertEqual(course["total_fee"], 9500.0)
        self.assertEqual(course["deposit"], 9500.0)
        self.assertEqual(course["balance"], 0.0)
        self.assertTrue(payment["receipt_no"].startswith("RCPT-"))
        self.assertEqual(payment["credit_after"], 500.0)
        self.assertEqual(payment["issued_by"], "relay-staff")
        self.assertEqual((bill["total"], bill["paid"], bill["due"], bill["advance_amount"]),
                         (550.0, 0.0, 550.0, 0.0))

    def test_malformed_semantic_data_is_rejected_without_partial_writes(self):
        enrollment = self._enroll()
        envelope, now = self._envelope(enrollment)
        payload = self._student_payload("ADM-RELAY-BAD")
        payload["phone"] = "123"
        journal = self._journal(envelope, enrollment["secret"], [
            self._entry("student", payload),
        ], now=now)
        response = self._send(envelope, journal)
        self.assertEqual(response.status_code, 200, response.text)
        acknowledgement = response.json()["acknowledgements"][0]
        self.assertEqual(acknowledgement["status"], "rejected")
        self.assertEqual(acknowledgement["reason_code"], "invalid_phone")
        self.assertEqual(self._scalar("SELECT COUNT(*) FROM students"), 0)
        self.assertEqual(self._scalar("SELECT COUNT(*) FROM admission_forms"), 0)

    def test_live_permission_revocation_blocks_replay_and_new_journals(self):
        enrollment = self._enroll()
        envelope, now = self._envelope(enrollment)
        journal = self._journal(envelope, enrollment["secret"], [
            self._entry("student", self._student_payload()),
        ], now=now)
        first = self._send(envelope, journal)
        self.assertEqual(first.status_code, 200, first.text)
        with self._db() as connection:
            connection.execute(
                "UPDATE users SET permissions = ? WHERE id = ?",
                (json.dumps({"admissions": False}), self.staff_id),
            )
        replay = self._send(envelope, journal)
        self.assertEqual(replay.status_code, 403, replay.text)
        self.assertEqual(replay.json()["detail"]["code"], "user_permission_denied")
        newer = self._journal(envelope, enrollment["secret"], [
            self._entry("student", self._student_payload("ADM-RELAY-002"), entry_id="student-2", key="student-2"),
        ], now=now, sequence=2, journal_id="journal-2")
        denied = self._send(envelope, newer)
        self.assertEqual(denied.status_code, 403, denied.text)
        store = server_relay.get_relay_store(server._is_admin)
        self.assertIsNone(store.journal_state("device-1", "journal-2"))
        self.assertEqual(self._scalar("SELECT COUNT(*) FROM students"), 1)

    def test_idempotent_exact_replay_and_duplicate_entry_do_not_reapply(self):
        enrollment = self._enroll()
        envelope, now = self._envelope(enrollment)
        entry = self._entry("student", self._student_payload())
        journal = self._journal(envelope, enrollment["secret"], [entry], now=now)
        first = self._send(envelope, journal)
        self.assertEqual(first.status_code, 200, first.text)
        replay = self._send(envelope, journal)
        self.assertEqual(replay.status_code, 200, replay.text)
        self.assertEqual(replay.json(), first.json())
        duplicate_entry = self._entry(
            "student", self._student_payload(), entry_id="student-copy", key=entry.idempotency_key,
        )
        duplicate_journal = self._journal(
            envelope, enrollment["secret"], [duplicate_entry], now=now,
            sequence=2, journal_id="journal-2",
        )
        duplicate = self._send(envelope, duplicate_journal)
        self.assertEqual(duplicate.status_code, 200, duplicate.text)
        acknowledgement = duplicate.json()["acknowledgements"][0]
        self.assertEqual(acknowledgement["status"], "duplicate")
        self.assertEqual(acknowledgement["result_reference"], first.json()["acknowledgements"][0]["result_reference"])
        self.assertEqual(self._scalar("SELECT COUNT(*) FROM students"), 1)

    def test_restart_persists_key_enrolment_and_recovers_pending_journal(self):
        enrollment = self._enroll()
        secret_path = server_relay.acknowledgement_secret_path(database.DB_PATH)
        first_secret = secret_path.read_bytes()
        self.assertEqual(len(first_secret), 32)
        envelope, now = self._envelope(enrollment)
        journal = self._journal(envelope, enrollment["secret"], [
            self._entry("student", self._student_payload()),
        ], now=now)
        original_apply = server_relay.apply_erp_entry

        def crash_after_apply(entry, signed_envelope, connection):
            original_apply(entry, signed_envelope, connection)
            raise SimulatedCrash("crash after ERP write, before relay commit")

        server_relay.clear_relay_store_cache()
        with mock.patch.object(server_relay, "apply_erp_entry", new=crash_after_apply):
            with self.assertRaises(BaseExceptionGroup):
                self._send(envelope, journal)
        self.assertEqual(self._scalar("SELECT COUNT(*) FROM students"), 0)
        self.assertEqual(secret_path.read_bytes(), first_secret)
        server_relay.clear_relay_store_cache()
        with TestClient(server.app, base_url="https://erp.example") as restarted_client:
            status = restarted_client.post(
                "/api/relay/status", json={"envelope": envelope.to_dict(), "journal_id": "journal-1"},
            )
            self.assertEqual(status.status_code, 200, status.text)
            self.assertEqual(server_relay.get_relay_store(server._is_admin).pending_journals(), ())
        self.assertEqual(self._scalar("SELECT COUNT(*) FROM students"), 1)
        self.assertEqual(secret_path.read_bytes(), first_secret)
        receipt = status.json()["receipt"]
        ack_key = enrollment["ack_verification"]
        verified = relay.verify_device_acknowledgement(
            receipt["acknowledgements"][0], ack_key["secret"],
            device_id=enrollment["device_id"], ack_key_id=ack_key["ack_key_id"],
            expires_at=ack_key["expires_at"],
        )
        self.assertEqual(verified.status, "applied")
        # The global sidecar remains internal and is not the device ACK key.
        with self.assertRaises(relay.RelayAuthenticationError):
            relay.verify_acknowledgement(receipt["acknowledgements"][0], first_secret)

    def test_recovery_rechecks_live_permissions(self):
        enrollment = self._enroll()
        envelope, now = self._envelope(enrollment)
        journal = self._journal(envelope, enrollment["secret"], [
            self._entry("student", self._student_payload()),
        ], now=now)
        original_apply = server_relay.apply_erp_entry

        def crash_after_apply(entry, signed_envelope, connection):
            original_apply(entry, signed_envelope, connection)
            raise SimulatedCrash("pending recovery fixture")

        server_relay.clear_relay_store_cache()
        with mock.patch.object(server_relay, "apply_erp_entry", new=crash_after_apply):
            with self.assertRaises(BaseExceptionGroup):
                self._send(envelope, journal)
        with self._db() as connection:
            connection.execute(
                "UPDATE users SET permissions = ? WHERE id = ?",
                (json.dumps({"admissions": False}), self.staff_id),
            )
        server_relay.clear_relay_store_cache()
        denied = server_relay.initialize_relay(is_admin=server._is_admin)
        self.assertFalse(denied[0].recovered)
        self.assertEqual(denied[0].reason_code, "user_permission_denied")
        self.assertEqual(self._scalar("SELECT COUNT(*) FROM students"), 0)
        with self._db() as connection:
            connection.execute(
                "UPDATE users SET permissions = ? WHERE id = ?",
                (json.dumps({"admissions": True}), self.staff_id),
            )
        recovered = server_relay.initialize_relay(is_admin=server._is_admin)
        self.assertTrue(recovered[0].recovered)
        self.assertEqual(self._scalar("SELECT COUNT(*) FROM students"), 1)

    def test_receipt_and_status_are_isolated_by_verified_device(self):
        first = self._enroll("device-1", self.staff_id)
        second = self._enroll("device-2", self.other_id)
        envelope, now = self._envelope(first)
        journal = self._journal(envelope, first["secret"], [
            self._entry("student", self._student_payload()),
        ], now=now)
        self.assertEqual(self._send(envelope, journal).status_code, 200)
        other_envelope, _ = self._envelope(second)
        for path in ("/api/relay/receipt", "/api/relay/status"):
            response = self.client.post(path, json={
                "envelope": other_envelope.to_dict(), "journal_id": "journal-1",
            })
            self.assertEqual(response.status_code, 404, response.text)
            self.assertEqual(response.json()["detail"]["code"], "journal_not_found")
        own = self.client.post("/api/relay/receipt", json={
            "envelope": envelope.to_dict(), "journal_id": "journal-1",
        })
        self.assertEqual(own.status_code, 200, own.text)
        self.assertEqual(own.json()["device_id"], "device-1")

    def test_runtime_status_is_admin_only_and_sanitized(self):
        status = {"mode": "live", "poll": {"applied": 1}, "errors": ["relay_runtime_error"]}
        with mock.patch.object(server, "relay_runtime_status", return_value=status):
            response = self.client.get("/api/relay/runtime", headers=self._headers())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), status)
        self.assertEqual(response.headers["cache-control"], "no-store")
        denied = self.client.get("/api/relay/runtime", headers=self._headers(self.staff_token))
        self.assertEqual(denied.status_code, 403)

    def test_admin_revoke_disables_device_and_rejects_replay(self):
        enrollment = self._enroll()
        envelope, now = self._envelope(enrollment)
        journal = self._journal(envelope, enrollment["secret"], [
            self._entry("student", self._student_payload()),
        ], now=now)
        self.assertEqual(self._send(envelope, journal).status_code, 200)
        denied = self.client.post(
            "/api/relay/devices/device-1/revoke", headers=self._headers(self.staff_token),
        )
        self.assertEqual(denied.status_code, 403)
        revoked = self.client.post(
            "/api/relay/devices/device-1/revoke", headers=self._headers(),
        )
        self.assertEqual(revoked.status_code, 200, revoked.text)
        self.assertEqual(revoked.json()["revoked_keys"], 2)
        replay = self._send(envelope, journal)
        self.assertEqual(replay.status_code, 403, replay.text)
        self.assertIn(replay.json()["detail"]["code"], ("stale_revocation_state", "device_revoked"))
        listing = self.client.get("/api/relay/devices", headers=self._headers())
        self.assertIsNotNone(listing.json()["devices"][0]["disabled_at"])
        self.assertEqual(self._scalar("SELECT COUNT(*) FROM students"), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
