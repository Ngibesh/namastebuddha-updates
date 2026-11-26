"""Temp-SQLite and fake-transport tests for the durable OneDrive relay store."""
from __future__ import annotations

import base64
import concurrent.futures
import contextlib
import copy
import hashlib
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import onedrive_relay as relay  # noqa: E402
from onedrive_relay_store import (  # noqa: E402
    DEFAULT_BUSY_TIMEOUT_MS,
    LeaseLost,
    SQLiteRelayServer,
)

NOW = 1_800_000_000
DEVICE_SECRET = b"fake-device-secret-for-durable-relay-tests-32"
SERVER_SECRET = b"fake-server-secret-for-durable-relay-tests-32"
OTHER_DEVICE_SECRET = b"other-fake-device-secret-for-relay-tests-32"
PAYMENT = {
    "student_id": 1,
    "amount": "1000.00",
    "date": "2026-11-17",
    "method": "Cash",
}
STUDENT = {
    "admission_no": "ADM-001",
    "name": "Test Student",
    "admission_date": "2026-11-17",
}
ENROLLMENT = {
    "student_id": 1,
    "course_id": 2,
    "start_date": "2026-11-18",
    "fee": "10000.00",
}
# Structurally valid Ed25519 SubjectPublicKeyInfo; identity metadata only.
PUBLIC_KEY_DER = bytes.fromhex("302a300506032b6570032100") + bytes.fromhex(
    "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a"
)
PUBLIC_KEY_BODY = base64.b64encode(PUBLIC_KEY_DER).decode("ascii")
PUBLIC_KEY_PEM = (
    "-----BEGIN PUBLIC KEY-----\n"
    + "\n".join(PUBLIC_KEY_BODY[i:i + 64] for i in range(0, len(PUBLIC_KEY_BODY), 64))
    + "\n-----END PUBLIC KEY-----\n"
)


class FakeClock:
    def __init__(self, value=NOW):
        self.value = value

    def __call__(self):
        return self.value


class SimulatedCrash(BaseException):
    pass


class RecordingSink:
    def __init__(self):
        self.records = []

    def __call__(self, entry, envelope, connection):
        self.records.append((entry.entry_id, entry.request_id))
        return "applied:" + relay.content_id({
            "entry_id": entry.entry_id, "request_id": entry.request_id,
        })


class DomainSink(RecordingSink):
    def __call__(self, entry, envelope, connection):
        self.records.append((entry.entry_id, entry.request_id))
        if entry.entity == "student":
            student_id = int(entry.payload["admission_no"].split("-")[1])
            connection.execute(
                "INSERT INTO domain_students(id, admission_no) VALUES (?, ?)",
                (student_id, entry.payload["admission_no"]),
            )
            return f"student:{student_id}"
        if entry.entity == "enrollment":
            student_id = entry.payload["student_id"]
            connection.execute(
                """INSERT INTO domain_enrollments(id, student_id, course_id)
                   VALUES (?, ?, ?)""",
                (student_id, student_id, entry.payload["course_id"]),
            )
            return f"enrollment:{student_id}:{entry.payload['course_id']}"
        return "applied:" + entry.request_id


class CrashAfterApplyCommit(SQLiteRelayServer):
    def _finalize_acknowledgements(self, device_id, journal_id):
        raise SimulatedCrash("response lost after apply commit, before ACK signature")


class DurableRelayStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="onedrive-relay-store-test-")
        self.addCleanup(self.temp.cleanup)
        self.db_path = Path(self.temp.name) / "relay.sqlite3"
        self.clock = FakeClock()
        self.sink = RecordingSink()
        self.server = self.make_server(self.sink)
        self.server.register_device("device-1", "erp-user-1")
        self.key = self.server.enroll_key(
            "device-1", DEVICE_SECRET, key_id="key-1", public_key_pem=PUBLIC_KEY_PEM,
        )

    def make_server(self, handler=None, *, busy_timeout_ms=DEFAULT_BUSY_TIMEOUT_MS,
                    server_type=SQLiteRelayServer):
        return server_type(
            self.db_path, SERVER_SECRET, handler or self.sink,
            clock=self.clock, busy_timeout_ms=busy_timeout_ms,
        )

    def connect(self):
        connection = sqlite3.connect(str(self.db_path), isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def create_domain_schema(self):
        with contextlib.closing(self.connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """CREATE TABLE domain_students(
                       id INTEGER PRIMARY KEY, admission_no TEXT NOT NULL UNIQUE)"""
            )
            connection.execute(
                """CREATE TABLE domain_enrollments(
                       id INTEGER PRIMARY KEY,
                       student_id INTEGER NOT NULL REFERENCES domain_students(id),
                       course_id INTEGER NOT NULL)"""
            )
            connection.commit()

    def envelope(self, *, device_id="device-1", key_id="key-1", secret=DEVICE_SECRET,
                 user_id=None, revocation_version=0, revoked=False, expires_at=NOW + 3600,
                 permissions=None):
        unsigned = relay.DeviceEnvelope(
            device_id=device_id,
            user_id=user_id or ("erp-user-2" if device_id != "device-1" else "erp-user-1"),
            issued_at=NOW - 60,
            expires_at=expires_at,
            key_id=key_id,
            permissions=tuple(permissions or (
                relay.EntityPermission(entity, operation)
                for entity, operation in sorted(relay.ALLOWLIST)
            )),
            revoked=revoked,
            revocation_version=revocation_version,
        )
        return relay.sign_envelope(unsigned, secret)

    def entry(self, *, entry_id="entry-1", idempotency_key="idem-1", payload=None,
              entity="payment"):
        if payload is None:
            payload = {"student": STUDENT, "enrollment": ENROLLMENT}.get(entity, PAYMENT)
        return relay.JournalEntry(
            entry_id=entry_id,
            entity=entity,
            operation="create",
            payload=copy.deepcopy(payload),
            idempotency_key=idempotency_key,
        )

    def journal(self, envelope, entries=None, *, sequence=1, journal_id="journal-1",
                secret=DEVICE_SECRET):
        return relay.sign_journal(relay.build_journal(
            envelope, journal_id, sequence, relay.utc_timestamp(NOW - 1),
            entries or [self.entry()],
        ), secret)

    def receive(self, envelope, journal, server=None):
        return (server or self.server).receive(envelope, journal)

    def test_wal_foreign_keys_busy_timeout_and_stable_enrolment_ids(self):
        with self.server._read_transaction() as connection:
            self.assertEqual(connection.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            self.assertEqual(connection.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            self.assertEqual(
                connection.execute("PRAGMA busy_timeout").fetchone()[0],
                DEFAULT_BUSY_TIMEOUT_MS,
            )
            self.assertEqual(connection.execute("PRAGMA synchronous").fetchone()[0], 2)
        restarted = self.make_server()
        self.assertEqual(restarted.get_device("device-1"), self.server.get_device("device-1"))
        self.assertEqual(restarted.get_key("device-1", "key-1"), self.key)
        self.assertEqual(
            restarted.register_device("device-1", "erp-user-1"),
            self.server.register_device("device-1", "erp-user-1"),
        )
        with self.assertRaises(relay.RelayConflictError) as caught:
            restarted.register_device("device-1", "another-user")
        self.assertEqual(caught.exception.code, "device_id_conflict")
        with self.assertRaises(relay.RelayConflictError):
            restarted.enroll_key("device-1", DEVICE_SECRET, key_id="key-1")
        generated = restarted.enroll_key("device-1", DEVICE_SECRET)
        self.assertTrue(generated.key_id.startswith("key-"))
        self.assertEqual(restarted.get_key("device-1", generated.key_id), generated)
        self.assertNotIn("secret", repr(generated))
        self.assertEqual(self.key.public_key_fingerprint,
                         "sha256:" + hashlib.sha256(PUBLIC_KEY_DER).hexdigest())

    def test_signed_envelope_cannot_impersonate_another_enrolled_user(self):
        envelope = self.envelope(user_id="erp-user-2")
        journal = self.journal(envelope)
        with self.assertRaises(relay.RelayAuthorizationError) as caught:
            self.receive(envelope, journal)
        self.assertEqual(caught.exception.code, "device_identity_mismatch")
        self.assertEqual(self.sink.records, [])
        with self.server._read_transaction() as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM relay_envelopes").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM relay_journals").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM relay_acknowledgements").fetchone()[0], 0)

    def test_user_binding_is_rechecked_before_recovery_apply(self):
        envelope = self.envelope()
        journal = self.journal(envelope)
        self.assertEqual(self.server._stage(envelope, journal, NOW), "received")
        with contextlib.closing(self.connect()) as connection:
            connection.execute(
                "UPDATE relay_devices SET user_id = ? WHERE device_id = ?",
                ("erp-user-2", "device-1"),
            )
        with self.assertRaises(relay.RelayAuthorizationError) as caught:
            self.server._process_staged("device-1", "journal-1", NOW)
        self.assertEqual(caught.exception.code, "device_identity_mismatch")
        self.assertEqual(self.sink.records, [])
        self.assertEqual(self.server.journal_state("device-1", "journal-1").status, "received")
        self.assertEqual(self.server.last_sequence("device-1"), 0)

    def test_verified_journal_is_committed_before_apply(self):
        observations = []

        class ObservingSink(RecordingSink):
            def __call__(self, entry, envelope, connection):
                observations.append((
                    connection.execute(
                        "SELECT status FROM relay_journals WHERE device_id = ? AND journal_id = ?",
                        (envelope.device_id, "journal-1"),
                    ).fetchone()[0],
                    connection.execute(
                        "SELECT status FROM relay_journal_entries WHERE entry_id = ?",
                        (entry.entry_id,),
                    ).fetchone()[0],
                    connection.execute("SELECT COUNT(*) FROM relay_acknowledgements").fetchone()[0],
                ))
                return super().__call__(entry, envelope, connection)

        server = self.make_server(ObservingSink())
        envelope = self.envelope()
        receipt = self.receive(envelope, self.journal(envelope), server)
        self.assertEqual(observations, [("received", "staged", 0)])
        self.assertEqual(receipt.acknowledgements[0].status, "applied")
        self.assertEqual(server.journal_state("device-1", "journal-1").status, "processed")

    def test_crash_before_commit_rolls_back_dependent_mutations_and_resumes(self):
        self.create_domain_schema()

        class CrashSink(DomainSink):
            def __call__(self, entry, envelope, connection):
                result = super().__call__(entry, envelope, connection)
                connection.execute(
                    "INSERT INTO domain_enrollments(id, student_id, course_id) VALUES (99, 1, 2)",
                )
                raise SimulatedCrash("process died before relay commit")

        crash_sink = CrashSink()
        server = self.make_server(crash_sink)
        envelope = self.envelope()
        journal = self.journal(envelope, [
            self.entry(entity="student", entry_id="student-1", idempotency_key="student-key"),
            self.entry(entity="enrollment", entry_id="enrollment-1",
                       idempotency_key="enrollment-key", payload=ENROLLMENT),
        ])
        with self.assertRaises(SimulatedCrash):
            self.receive(envelope, journal, server)
        with contextlib.closing(self.connect()) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM domain_students").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM domain_enrollments").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM relay_acknowledgements").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM relay_idempotency_records").fetchone()[0], 0)
        self.assertEqual(server.journal_state("device-1", "journal-1").status, "received")
        self.assertEqual(server.last_sequence("device-1"), 0)
        self.assertEqual(len(server.pending_journals()), 1)

        recovery_sink = DomainSink()
        restarted = self.make_server(recovery_sink)
        receipt = self.receive(envelope, journal, restarted)
        self.assertEqual([ack.status for ack in receipt.acknowledgements], ["applied", "applied"])
        self.assertEqual(len(recovery_sink.records), 2)
        self.assertEqual(restarted.last_sequence("device-1"), 1)
        with contextlib.closing(self.connect()) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM domain_students").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM domain_enrollments").fetchone()[0], 1)
        self.assertEqual(restarted.pending_journals(), ())

    def test_process_crash_before_commit_recovers_from_wal(self):
        self.create_domain_schema()
        envelope = self.envelope()
        journal = self.journal(envelope, [
            self.entry(entity="student", entry_id="student-1", idempotency_key="student-key"),
            self.entry(entity="enrollment", entry_id="enrollment-1",
                       idempotency_key="enrollment-key", payload=ENROLLMENT),
        ])
        child = r'''
import json
import os
import sys
sys.path.insert(0, sys.argv[1])
import onedrive_relay_store as store
def apply(entry, envelope, connection):
    if entry.entity == "student":
        connection.execute(
            "INSERT INTO domain_students(id, admission_no) VALUES (1, ?)",
            (entry.payload["admission_no"],),
        )
    else:
        connection.execute(
            "INSERT INTO domain_enrollments(id, student_id, course_id) VALUES (1, 1, 2)",
        )
    os._exit(23)
server = store.SQLiteRelayServer(
    sys.argv[2], b"fake-server-secret-for-durable-relay-tests-32", apply,
    clock=lambda: int(sys.argv[5]),
)
server.receive(json.loads(sys.argv[3]), json.loads(sys.argv[4]))
'''
        result = subprocess.run(
            [sys.executable, "-c", child, str(ROOT), str(self.db_path),
             relay.canonical_json(envelope.to_dict()), relay.canonical_json(journal.to_dict()),
             str(self.clock.value)],
            cwd=str(ROOT), capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 23, result.stderr)
        with contextlib.closing(self.connect()) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM domain_students").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM domain_enrollments").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM relay_acknowledgements").fetchone()[0], 0)
        self.assertEqual(self.server.journal_state("device-1", "journal-1").status, "received")
        restarted = self.make_server(DomainSink())
        receipt = self.receive(envelope, journal, restarted)
        self.assertEqual([ack.status for ack in receipt.acknowledgements], ["applied", "applied"])
        with contextlib.closing(self.connect()) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM domain_students").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM domain_enrollments").fetchone()[0], 1)

    def test_ack_loss_after_commit_replays_signed_receipt_without_reapply(self):
        crash_server = self.make_server(
            self.sink, server_type=CrashAfterApplyCommit,
        )
        envelope = self.envelope()
        journal = self.journal(envelope)
        transport = relay.MemoryTransport(crash_server, clock=self.clock)
        with self.assertRaises(SimulatedCrash):
            transport.send(envelope.to_dict(), journal.to_dict())
        self.assertEqual(len(transport.outbox), 1)
        self.assertEqual(len(transport.server_inbox), 1)
        with contextlib.closing(self.connect()) as connection:
            row = connection.execute(
                "SELECT signature FROM relay_acknowledgements WHERE journal_id = 'journal-1'",
            ).fetchone()
            self.assertIsNone(row["signature"])
            self.assertEqual(connection.execute(
                "SELECT status FROM relay_journals WHERE journal_id = 'journal-1'",
            ).fetchone()[0], "processed")
        self.assertEqual(len(self.sink.records), 1)

        restarted = self.make_server(self.sink)
        replay_transport = relay.MemoryTransport(restarted, clock=self.clock)
        receipt = replay_transport.send(envelope.to_dict(), journal.to_dict())
        self.assertEqual(len(self.sink.records), 1)
        self.assertEqual(restarted.last_sequence("device-1"), 1)
        self.assertEqual(
            relay.verify_acknowledgement(receipt.acknowledgements[0].to_dict(), SERVER_SECRET),
            receipt.acknowledgements[0],
        )
        with contextlib.closing(self.connect()) as connection:
            self.assertIsNotNone(connection.execute(
                "SELECT signature FROM relay_acknowledgements WHERE journal_id = 'journal-1'",
            ).fetchone()["signature"])

    def test_restart_replay_duplicate_and_idempotency_conflict(self):
        envelope = self.envelope()
        first_journal = self.journal(envelope)
        first = self.receive(envelope, first_journal)
        restarted = self.make_server(self.sink)
        self.assertEqual(self.receive(envelope, first_journal, restarted), first)
        self.assertEqual(len(self.sink.records), 1)

        duplicate_entry = self.entry(entry_id="entry-2")
        duplicate_journal = self.journal(
            envelope, [duplicate_entry], sequence=2, journal_id="journal-2",
        )
        duplicate = self.receive(envelope, duplicate_journal, restarted)
        duplicate_ack = duplicate.acknowledgements[0]
        self.assertEqual(duplicate_ack.status, "duplicate")
        self.assertEqual(duplicate_ack.server_entry_id, first.acknowledgements[0].server_entry_id)
        self.assertEqual(duplicate_ack.result_reference, first.acknowledgements[0].result_reference)
        self.assertEqual(len(self.sink.records), 1)

        changed = dict(PAYMENT, amount="2000.00")
        conflict_journal = self.journal(
            envelope,
            [self.entry(entry_id="entry-3", payload=changed)],
            sequence=3, journal_id="journal-3",
        )
        conflict = self.receive(envelope, conflict_journal, restarted)
        self.assertEqual(conflict.acknowledgements[0].status, "conflict")
        self.assertEqual(conflict.acknowledgements[0].reason_code, "idempotency_key_conflict")
        self.assertEqual(len(restarted.conflicts), 1)
        self.assertEqual(restarted.conflicts[0].original.payload["amount"], "1000.00")
        self.assertEqual(restarted.conflicts[0].incoming.payload["amount"], "2000.00")
        again = self.make_server(self.sink)
        self.assertEqual(self.receive(envelope, conflict_journal, again), conflict)
        self.assertEqual(len(self.sink.records), 1)

    def test_cross_device_idempotency_conflict_preserves_original(self):
        envelope = self.envelope()
        self.receive(envelope, self.journal(envelope))
        self.server.register_device("device-2", "erp-user-2")
        self.server.enroll_key(
            "device-2", OTHER_DEVICE_SECRET, key_id="key-2",
        )
        other = self.envelope(
            device_id="device-2", key_id="key-2", secret=OTHER_DEVICE_SECRET,
        )
        changed = dict(PAYMENT, amount="5000.00")
        journal = self.journal(
            other,
            [self.entry(entry_id="entry-2", payload=changed)],
            journal_id="journal-1", secret=OTHER_DEVICE_SECRET,
        )
        receipt = self.receive(other, journal)
        self.assertEqual(receipt.acknowledgements[0].status, "conflict")
        restarted = self.make_server(self.sink)
        self.assertEqual(restarted.conflicts[0].original.device_id, "device-1")
        self.assertEqual(restarted.conflicts[0].incoming.device_id, "device-2")
        self.assertEqual(len(self.sink.records), 1)

    def test_exact_entry_repeated_in_one_journal_copies_original_ack(self):
        envelope = self.envelope()
        entry = self.entry()
        journal = self.journal(envelope, [entry, entry])
        receipt = self.receive(envelope, journal)
        self.assertEqual(len(self.sink.records), 1)
        self.assertEqual(receipt.acknowledgements[0], receipt.acknowledgements[1])
        self.assertEqual(receipt.acknowledgements[0].status, "applied")
        restarted = self.make_server(self.sink)
        self.assertEqual(restarted.receipt("device-1", "journal-1"), receipt)

    def test_entry_id_reuse_creates_persistent_conflict(self):
        envelope = self.envelope()
        self.receive(envelope, self.journal(envelope))
        changed = dict(PAYMENT, amount="3000.00")
        journal = self.journal(
            envelope,
            [self.entry(entry_id="entry-1", idempotency_key="idem-2", payload=changed)],
            sequence=2, journal_id="journal-2",
        )
        receipt = self.receive(envelope, journal)
        self.assertEqual(receipt.acknowledgements[0].status, "conflict")
        self.assertEqual(receipt.acknowledgements[0].reason_code, "entry_id_reused")
        restarted = self.make_server(self.sink)
        self.assertEqual(restarted.conflicts[0].incoming.payload["amount"], "3000.00")
        self.assertEqual(len(self.sink.records), 1)

    def test_out_of_order_and_stale_journals_are_quarantined_durably(self):
        envelope = self.envelope()
        second_entry = self.entry(entry_id="entry-2", idempotency_key="idem-2")
        second_journal = self.journal(
            envelope, [second_entry], sequence=2, journal_id="journal-2",
        )
        second = self.receive(envelope, second_journal)
        self.assertEqual(second.acknowledgements[0].status, "quarantined")
        self.assertEqual(second.acknowledgements[0].reason_code, "sequence_gap")
        self.assertEqual(self.server.last_sequence("device-1"), 0)
        self.assertEqual(len(self.server.quarantined), 1)
        self.receive(envelope, self.journal(envelope))
        restarted = self.make_server(self.sink)
        self.assertEqual(self.receive(envelope, second_journal, restarted), second)
        self.assertEqual(restarted.last_sequence("device-1"), 1)
        stale = self.receive(envelope, self.journal(
            envelope,
            [self.entry(entry_id="entry-old", idempotency_key="idem-old")],
            sequence=1, journal_id="journal-old",
        ), restarted)
        self.assertEqual(stale.acknowledgements[0].reason_code, "stale_sequence")
        self.assertEqual(len(restarted.quarantined), 2)
        self.assertEqual(len(self.sink.records), 1)

    def test_revocation_expiry_and_key_expiry_fail_closed(self):
        envelope = self.envelope()
        journal = self.journal(envelope)
        self.server.revoke_key("device-1", "key-1")
        with self.assertRaises(relay.RelayAuthorizationError) as caught:
            self.receive(envelope, journal)
        self.assertEqual(caught.exception.code, "stale_revocation_state")
        self.assertIsNone(self.server.journal_state("device-1", "journal-1"))

        current_envelope = self.envelope(revocation_version=1)
        with self.assertRaises(relay.RelayAuthorizationError) as caught:
            self.receive(current_envelope, self.journal(current_envelope))
        self.assertEqual(caught.exception.code, "device_revoked")

        self.server.register_device("device-2", "erp-user-2")
        self.server.enroll_key(
            "device-2", DEVICE_SECRET, key_id="key-2", expires_at=NOW + 10,
        )
        expiring_key_envelope = self.envelope(
            device_id="device-2", key_id="key-2", expires_at=NOW + 3600,
        )
        self.clock.value = NOW + 10
        with self.assertRaises(relay.RelayAuthorizationError) as caught:
            self.receive(expiring_key_envelope, self.journal(
                expiring_key_envelope, journal_id="journal-2",
            ))
        self.assertEqual(caught.exception.code, "device_key_expired")

        self.server.register_device("device-3", "erp-user-3")
        self.server.enroll_key("device-3", DEVICE_SECRET, key_id="key-3")
        expired_envelope = self.envelope(
            device_id="device-3", key_id="key-3", expires_at=NOW + 10,
        )
        with self.assertRaises(relay.RelayAuthorizationError) as caught:
            self.receive(expired_envelope, self.journal(
                expired_envelope, journal_id="journal-3",
            ))
        self.assertEqual(caught.exception.code, "envelope_expired")
        self.assertEqual(self.server.pending_journals(), ())

    def test_revocation_between_stage_and_apply_leaves_pending_unapplied(self):
        envelope = self.envelope()
        journal = self.journal(envelope)
        self.assertEqual(self.server._stage(envelope, journal, NOW), "received")
        self.server.revoke_key("device-1", "key-1")
        with self.assertRaises(relay.RelayAuthorizationError):
            self.server._process_staged("device-1", "journal-1", NOW)
        self.assertEqual(self.server.journal_state("device-1", "journal-1").status, "received")
        self.assertEqual(self.server.last_sequence("device-1"), 0)
        self.assertEqual(self.sink.records, [])
        self.assertEqual(len(self.server.pending_journals()), 1)

    def test_key_rotation_uses_new_stable_key_and_rejects_old_key(self):
        old_envelope = self.envelope()
        self.server.revoke_key("device-1", "key-1")
        new_key = self.server.enroll_key("device-1", DEVICE_SECRET, key_id="key-2")
        new_envelope = self.envelope(key_id="key-2", revocation_version=0)
        receipt = self.receive(new_envelope, self.journal(
            new_envelope, [self.entry(entry_id="entry-new", idempotency_key="idem-new")],
        ))
        self.assertEqual(receipt.acknowledgements[0].status, "applied")
        self.assertEqual(self.server.get_key("device-1", "key-2"), new_key)
        with self.assertRaises(relay.RelayAuthorizationError):
            self.receive(old_envelope, self.journal(old_envelope, sequence=2,
                                                    journal_id="old-journal"))

    def test_active_ack_key_secret_requires_exact_unexpired_key(self):
        old_secret = b"old-active-ack-secret-for-exact-key-test"
        new_secret = b"new-active-ack-secret-for-exact-key-test"
        old = self.server.enroll_ack_key(
            "device-1", old_secret, ack_key_id="ack-old", expires_at=NOW + 10,
        )
        active = self.server.active_ack_key_secret("device-1", "ack-old")
        self.assertIsNotNone(active)
        self.assertEqual(active[0], old)
        self.assertEqual(active[1], old_secret)

        self.clock.value = NOW + 1
        new = self.server.enroll_ack_key(
            "device-1", new_secret, ack_key_id="ack-new", expires_at=NOW + 100,
        )
        self.assertIsNone(self.server.active_ack_key_secret("device-1", "ack-old"))
        active = self.server.active_ack_key_secret("device-1", "ack-new")
        self.assertEqual(active[0], new)
        self.assertEqual(active[1], new_secret)
        historical = self.server.get_ack_key("device-1", "ack-old")
        self.assertTrue(historical.revoked)
        self.assertEqual(self.server.ack_secret("device-1", "ack-old"), old_secret)

        self.clock.value = new.expires_at
        self.assertIsNone(self.server.active_ack_key_secret("device-1", "ack-new"))
        self.assertEqual(self.server.get_ack_key("device-1", "ack-new"), new)

    def test_permission_and_definitive_apply_rejection(self):
        denied_envelope = self.envelope(permissions=(
            relay.EntityPermission("student", "create"),
        ))
        denied = self.receive(denied_envelope, self.journal(denied_envelope))
        self.assertEqual(denied.acknowledgements[0].status, "rejected")
        self.assertEqual(denied.acknowledgements[0].reason_code, "permission_denied")
        self.assertEqual(self.sink.records, [])

        class RejectingSink(RecordingSink):
            def __call__(self, entry, envelope, connection):
                super().__call__(entry, envelope, connection)
                raise relay.ApplyRejected(
                    "stale base revision", code="revision_conflict",
                    detail="base revision is stale",
                )

        rejecting = self.make_server(RejectingSink())
        envelope = self.envelope()
        rejected = self.receive(envelope, self.journal(
            envelope,
            [self.entry(entry_id="entry-rejected", idempotency_key="idem-rejected")],
            sequence=2, journal_id="journal-rejected",
        ), rejecting)
        self.assertEqual(rejected.acknowledgements[0].status, "rejected")
        self.assertEqual(rejected.acknowledgements[0].reason_code, "revision_conflict")
        changed = dict(PAYMENT, amount="4000.00")
        conflict = self.receive(envelope, self.journal(
            envelope,
            [self.entry(entry_id="entry-3", idempotency_key="idem-rejected", payload=changed)],
            sequence=3, journal_id="journal-3",
        ), rejecting)
        self.assertEqual(conflict.acknowledgements[0].status, "conflict")
        self.assertEqual(conflict.acknowledgements[0].reason_code, "idempotency_key_conflict")
        self.assertEqual(len(rejecting.conflicts), 1)

    def test_concurrent_same_journal_applies_once(self):
        first = self.make_server(self.sink, busy_timeout_ms=10_000)
        second = self.make_server(self.sink, busy_timeout_ms=10_000)
        envelope = self.envelope()
        journal = self.journal(envelope)
        barrier = threading.Barrier(2)

        def send(server):
            barrier.wait(timeout=5)
            return server.receive(envelope, journal)

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(send, first), executor.submit(send, second)]
            receipts = [future.result(timeout=15) for future in futures]
        self.assertEqual(receipts[0], receipts[1])
        self.assertEqual(len(self.sink.records), 1)
        self.assertEqual(first.last_sequence("device-1"), 1)
        self.assertEqual(second.last_sequence("device-1"), 1)

    def test_concurrent_lease_contention_renewal_expiry_and_release(self):
        first = self.make_server()
        second = self.make_server()
        barrier = threading.Barrier(2)

        def acquire(server, owner):
            barrier.wait(timeout=5)
            return server.acquire_lease("apply-worker", owner, 10, now=NOW)

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            futures = [
                executor.submit(acquire, first, "worker-a"),
                executor.submit(acquire, second, "worker-b"),
            ]
            leases = [future.result(timeout=15) for future in futures]
        held = [lease for lease in leases if lease is not None]
        self.assertEqual(len(held), 1)
        lease = held[0]
        self.assertEqual(lease.fencing_token, 1)
        with self.assertRaises(LeaseLost):
            second.renew_lease("apply-worker", "wrong-token", 10, now=NOW)
        with self.assertRaises(LeaseLost):
            second.release_lease("apply-worker", "wrong-token", now=NOW)
        renewed = first.renew_lease("apply-worker", lease.token, 20, now=NOW + 5)
        self.assertEqual(renewed.fencing_token, 1)
        self.assertEqual(renewed.expires_at, NOW + 25)
        self.assertIsNone(second.acquire_lease("apply-worker", "worker-b", 10, now=NOW + 24))
        replacement = second.acquire_lease("apply-worker", "worker-b", 10, now=NOW + 25)
        self.assertIsNotNone(replacement)
        self.assertEqual(replacement.fencing_token, 2)
        with self.assertRaises(LeaseLost):
            first.renew_lease("apply-worker", lease.token, 10, now=NOW + 25)
        second.release_lease("apply-worker", replacement.token, now=NOW + 26)
        with self.assertRaises(LeaseLost):
            second.release_lease("apply-worker", replacement.token, now=NOW + 26)
        third = first.acquire_lease("apply-worker", "worker-c", 10, now=NOW + 26)
        self.assertEqual(third.fencing_token, 3)

    def test_dependent_mutations_share_transaction_and_foreign_keys_rollback(self):
        self.create_domain_schema()
        sink = DomainSink()
        server = self.make_server(sink)
        envelope = self.envelope()
        entries = [
            self.entry(entity="student", entry_id="student-1", idempotency_key="student-key",
                       payload=STUDENT),
            self.entry(entity="enrollment", entry_id="enrollment-1",
                       idempotency_key="enrollment-key", payload=ENROLLMENT),
        ]
        receipt = self.receive(envelope, self.journal(envelope, entries), server)
        self.assertEqual([ack.status for ack in receipt.acknowledgements], ["applied", "applied"])
        with contextlib.closing(self.connect()) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM domain_students").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM domain_enrollments").fetchone()[0], 1)

        class BrokenDependencySink(DomainSink):
            def __call__(self, entry, envelope, connection):
                if entry.entity == "student":
                    connection.execute(
                        "INSERT INTO domain_students(id, admission_no) VALUES (2, ?)",
                        (entry.payload["admission_no"],),
                    )
                    return "student:2"
                connection.execute(
                    "INSERT INTO domain_enrollments(id, student_id, course_id) VALUES (2, 999, 2)",
                )
                return "unreachable"

        broken = self.make_server(BrokenDependencySink())
        second_student = dict(STUDENT, admission_no="ADM-002")
        second_entries = [
            self.entry(entity="student", entry_id="student-2", idempotency_key="student-key-2",
                       payload=second_student),
            self.entry(entity="enrollment", entry_id="enrollment-2",
                       idempotency_key="enrollment-key-2", payload=dict(ENROLLMENT, student_id=2)),
        ]
        with self.assertRaises(sqlite3.IntegrityError):
            self.receive(envelope, self.journal(
                envelope, second_entries, sequence=2, journal_id="journal-2",
            ), broken)
        with contextlib.closing(self.connect()) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM domain_students").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM domain_enrollments").fetchone()[0], 1)
        self.assertEqual(broken.journal_state("device-1", "journal-2").status, "received")
        self.assertEqual(broken.last_sequence("device-1"), 1)

    def test_handler_cannot_commit_change_pragmas_or_detach(self):
        attempts = []

        class HostileHandler(RecordingSink):
            def __call__(self, entry, envelope, connection):
                attempts.append("called")
                connection.commit()

        server = self.make_server(HostileHandler())
        envelope = self.envelope()
        journal = self.journal(envelope)
        with self.assertRaises(relay.RelayIntegrityError) as caught:
            self.receive(envelope, journal, server)
        self.assertEqual(caught.exception.code, "handler_transaction_control")
        self.assertEqual(attempts, ["called"])
        self.assertEqual(server.journal_state("device-1", "journal-1").status, "received")
        with contextlib.closing(self.connect()) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM relay_acknowledgements").fetchone()[0], 0)

        class DetachHandler(RecordingSink):
            def __call__(self, entry, envelope, connection):
                connection.cursor().execute("PRAGMA foreign_keys = OFF")

        detached = self.make_server(DetachHandler())
        with self.assertRaises(relay.RelayIntegrityError):
            self.receive(envelope, journal, detached)

    def test_signed_ack_verification_and_database_tamper_detection(self):
        envelope = self.envelope()
        receipt = self.receive(envelope, self.journal(envelope))
        acknowledgement = receipt.acknowledgements[0]
        self.assertEqual(
            relay.verify_acknowledgement(acknowledgement.to_dict(), SERVER_SECRET),
            acknowledgement,
        )
        with contextlib.closing(self.connect()) as connection:
            connection.execute(
                "UPDATE relay_acknowledgements SET signature = ? WHERE journal_id = ?",
                ("0" * 64, "journal-1"),
            )
        with self.assertRaises(relay.RelayAuthenticationError):
            self.server.receipt("device-1", "journal-1")

    def test_tampered_wire_and_journal_id_reuse_do_not_apply(self):
        envelope = self.envelope()
        journal = self.journal(envelope)
        raw = journal.to_dict()
        raw["entries"][0]["payload"]["amount"] = "9999.00"
        transport = relay.MemoryTransport(self.server, clock=self.clock)
        with self.assertRaises(relay.RelayIntegrityError):
            transport.send(envelope.to_dict(), raw)
        self.assertEqual(len(transport.server_inbox), 1)
        self.assertIsNone(self.server.journal_state("device-1", "journal-1"))
        self.assertEqual(self.sink.records, [])

        self.receive(envelope, journal)
        with self.assertRaises(relay.RelayConflictError) as caught:
            self.receive(envelope, self.journal(
                envelope,
                [self.entry(entry_id="entry-2", idempotency_key="idem-2")],
                sequence=1, journal_id="journal-1",
            ))
        self.assertEqual(caught.exception.code, "journal_id_conflict")
        self.assertEqual(len(self.sink.records), 1)

    def test_device_revocation_disables_all_keys_and_is_idempotent(self):
        second = self.server.enroll_key("device-1", DEVICE_SECRET, key_id="key-2")
        self.assertEqual(self.server.revoke_device("device-1"), 2)
        self.assertEqual(self.server.revoke_device("device-1"), 0)
        self.assertIsNotNone(self.server.get_device("device-1").disabled_at)
        self.assertTrue(self.server.get_key("device-1", second.key_id).revoked)
        with self.assertRaises(relay.RelayAuthorizationError):
            self.server.enroll_key("device-1", DEVICE_SECRET, key_id="key-3")


if __name__ == "__main__":
    unittest.main(verbosity=2)
