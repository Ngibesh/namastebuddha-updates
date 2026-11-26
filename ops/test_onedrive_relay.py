"""Fast, isolated tests for the OneDrive device-relay protocol core."""
from __future__ import annotations

import copy
import hashlib
import json
import sys
import unittest
from dataclasses import FrozenInstanceError, replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import onedrive_relay as relay  # noqa: E402


NOW = 1_800_000_000
DEVICE_SECRET = b"fake-device-secret-for-relay-tests-only-32"
OTHER_DEVICE_SECRET = b"other-fake-device-secret-for-tests-only-32"
SERVER_SECRET = b"fake-server-ack-secret-for-relay-tests-only-32"
OTHER_SERVER_SECRET = b"other-fake-server-secret-for-relay-tests-only-32"

SAMPLES = {
    "student": {
        "admission_no": "ADM-001",
        "name": "Test Student",
        "admission_date": "2026-11-17",
        "phone": "9800000000",
    },
    "enrollment": {
        "student_id": 1,
        "course_id": 2,
        "start_date": "2026-11-18",
        "fee": "10000.00",
    },
    "payment": {
        "student_id": 1,
        "amount": "1000.00",
        "date": "2026-11-17",
        "method": "Cash",
    },
    "billing": {
        "invoice_no": "INV-001",
        "student_id": 1,
        "amount": "10000.00",
        "date": "2026-11-17",
        "tax": "130.00",
    },
}


class FakeRegistry:
    def __init__(self) -> None:
        self.secrets = {("device-1", "key-1"): DEVICE_SECRET}
        self.revocations = {
            ("device-1", "key-1"): relay.RevocationState(False, 0),
        }

    def secret_lookup(self, device_id: str, key_id: str):
        return self.secrets.get((device_id, key_id))

    def revocation_lookup(self, device_id: str, key_id: str):
        return self.revocations.get((device_id, key_id))


class FakeApplySink:
    def __init__(self) -> None:
        self.records = []

    def __call__(self, entry: relay.JournalEntry, envelope: relay.DeviceEnvelope) -> str:
        self.records.append((entry, envelope))
        return "applied:" + relay.content_id({
            "entry_id": entry.entry_id,
            "request_id": entry.request_id,
        })


class RejectingSink(FakeApplySink):
    def __call__(self, entry: relay.JournalEntry, envelope: relay.DeviceEnvelope) -> str:
        self.records.append((entry, envelope))
        raise relay.ApplyRejected(
            "revision does not match", code="revision_conflict",
            detail="base revision is stale",
        )


def all_permissions():
    return tuple(
        relay.EntityPermission(entity, operation)
        for entity, operation in sorted(relay.ALLOWLIST)
    )


def make_envelope(registry: FakeRegistry, *, permissions=None, secret=None,
                  **changes) -> relay.DeviceEnvelope:
    values = {
        "device_id": "device-1",
        "user_id": "erp-user-1",
        "issued_at": NOW - 60,
        "expires_at": NOW + 3600,
        "key_id": "key-1",
        "permissions": tuple(permissions or all_permissions()),
        "revoked": False,
        "revocation_version": 0,
    }
    values.update(changes)
    envelope = relay.DeviceEnvelope(**values)
    key = (envelope.device_id, envelope.key_id)
    signing_secret = secret or registry.secrets.get(key, DEVICE_SECRET)
    return relay.sign_envelope(envelope, signing_secret)


def make_entry(*, entity="payment", entry_id="entry-1", idempotency_key="idem-1",
               payload=None, operation="create", base_revision=None) -> relay.JournalEntry:
    return relay.JournalEntry(
        entry_id=entry_id,
        entity=entity,
        operation=operation,
        payload=copy.deepcopy(SAMPLES[entity] if payload is None else payload),
        idempotency_key=idempotency_key,
        base_revision=base_revision,
    )


def make_journal(envelope: relay.DeviceEnvelope, entries, *, sequence=1,
                 journal_id="journal-1", secret=DEVICE_SECRET) -> relay.Journal:
    journal = relay.build_journal(
        envelope, journal_id, sequence, relay.utc_timestamp(NOW - 1), entries,
    )
    return relay.sign_journal(journal, secret)


def make_server(registry=None, sink=None):
    registry = registry or FakeRegistry()
    sink = sink or FakeApplySink()
    server = relay.RelayServer(
        SERVER_SECRET, registry.secret_lookup, registry.revocation_lookup, sink,
        clock=lambda: NOW,
    )
    return server, registry, sink


def receive(server, envelope, journal):
    return server.receive(envelope.to_dict(), journal.to_dict(), now=NOW)


class CanonicalAndSchemaTests(unittest.TestCase):
    def test_canonical_json_and_sha256_content_ids(self):
        value = {"z": 1, "a": {"unicode": "Nepal", "flag": True}}
        expected = '{"a":{"flag":true,"unicode":"Nepal"},"z":1}'
        self.assertEqual(relay.canonical_json(value), expected)
        expected_hash = "sha256:" + hashlib.sha256(expected.encode("utf-8")).hexdigest()
        self.assertEqual(relay.content_id(value), expected_hash)
        self.assertEqual(relay.content_id({"b": 2, "a": 1}),
                         relay.content_id({"a": 1, "b": 2}))

    def test_canonical_json_rejects_non_finite_duplicate_keys_and_oversize(self):
        for value in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(value=value), self.assertRaises(relay.RelayValidationError):
                relay.canonical_json({"number": value})
        for raw in ('{"x":NaN}', '{"x":Infinity}', '{"x":1e999}',
                    '{"x":1,"x":2}'):
            with self.subTest(raw=raw), self.assertRaises(relay.RelayValidationError):
                relay.parse_json(raw)
        with self.assertRaises(relay.RelayValidationError):
            relay.canonical_json("x" * 100, max_bytes=10)
        with self.assertRaises(relay.RelayValidationError):
            relay.parse_json(b"{" + b"x" * 100 + b"}", max_bytes=10)
        with self.assertRaises(relay.RelayValidationError):
            relay.canonical_json({1: "non-string key"})

    def test_payload_allowlist_accepts_only_explicit_create_schemas(self):
        for entity, payload in SAMPLES.items():
            with self.subTest(entity=entity):
                entry = make_entry(entity=entity, payload=payload)
                self.assertEqual(dict(entry.payload), payload)
                self.assertEqual(entry.entity, entity)
                self.assertEqual(entry.operation, "create")
                self.assertTrue(entry.payload_id.startswith("sha256:"))

    def test_payload_rejects_tables_sql_and_unsupported_operations(self):
        cases = [
            ("students", "create", SAMPLES["student"]),
            ("student; DROP TABLE payments", "create", SAMPLES["student"]),
            ("billing", "reverse", SAMPLES["billing"]),
            ("payment", "CREATE", SAMPLES["payment"]),
        ]
        for entity, operation, payload in cases:
            with self.subTest(entity=entity, operation=operation):
                with self.assertRaises(relay.RelayAuthorizationError):
                    make_entry(entity=entity, operation=operation, payload=payload)

    def test_update_and_delete_require_a_positive_base_revision(self):
        for entity, operation in (("student", "update"), ("payment", "delete")):
            with self.subTest(entity=entity, operation=operation):
                with self.assertRaises(relay.RelayValidationError) as caught:
                    make_entry(entity=entity, operation=operation)
                self.assertEqual(caught.exception.code, "revision_conflict")
                for revision in (0, -1):
                    with self.assertRaises(relay.RelayValidationError):
                        make_entry(entity=entity, operation=operation,
                                   base_revision=revision)
                payload = ({"id": 1, "name": "Renamed Student"}
                           if operation == "update" else {"id": 1})
                entry = make_entry(entity=entity, operation=operation,
                                   payload=payload, base_revision=3)
                self.assertEqual(entry.operation, operation)
                self.assertEqual(entry.base_revision, 3)

    def test_payload_rejects_unknown_fields_and_unsafe_values(self):
        invalid_payloads = []
        sql_payload = copy.deepcopy(SAMPLES["payment"])
        sql_payload["sql"] = "DROP TABLE payments"
        invalid_payloads.append(sql_payload)
        for amount in (1.0, float("nan"), float("inf"), "NaN", "Infinity",
                       "-1.00", "1e3", "1000.001", "1000000000000.00"):
            payload = copy.deepcopy(SAMPLES["payment"])
            payload["amount"] = amount
            invalid_payloads.append(payload)
        for student_id in (True, 0, -1, 2 ** 63, "1"):
            payload = copy.deepcopy(SAMPLES["payment"])
            payload["student_id"] = student_id
            invalid_payloads.append(payload)
        nested = copy.deepcopy(SAMPLES["payment"])
        nested["metadata"] = {"arbitrary": "value"}
        invalid_payloads.append(nested)
        for payload in invalid_payloads:
            with self.subTest(payload=payload), self.assertRaises(relay.RelayValidationError):
                make_entry(payload=payload)
        oversized = copy.deepcopy(SAMPLES["student"])
        oversized["name"] = "x" * 201
        with self.assertRaises(relay.RelayValidationError):
            make_entry(entity="student", payload=oversized)
        invalid_date = copy.deepcopy(SAMPLES["student"])
        invalid_date["admission_date"] = "2026-02-30"
        with self.assertRaises(relay.RelayValidationError):
            make_entry(entity="student", payload=invalid_date)

    def test_wire_models_reject_unknown_missing_fields_and_bad_versions(self):
        registry = FakeRegistry()
        envelope = make_envelope(registry)
        journal = make_journal(envelope, [make_entry()])
        raw_envelope = envelope.to_dict()
        raw_envelope["secret"] = DEVICE_SECRET.decode("ascii")
        with self.assertRaises(relay.RelayValidationError):
            relay.DeviceEnvelope.from_mapping(raw_envelope)
        missing = envelope.to_dict()
        del missing["expires_at"]
        with self.assertRaises(relay.RelayValidationError):
            relay.DeviceEnvelope.from_mapping(missing)
        for version in (2, True, "1"):
            changed = envelope.to_dict()
            changed["schema_version"] = version
            with self.subTest(version=version), self.assertRaises(relay.RelayValidationError):
                relay.DeviceEnvelope.from_mapping(changed)
        changed_journal = journal.to_dict()
        changed_journal["table"] = "payments"
        with self.assertRaises(relay.RelayValidationError):
            relay.Journal.from_mapping(changed_journal)
        changed_entry = journal.entries[0].to_dict()
        changed_entry["unexpected"] = 1
        with self.assertRaises(relay.RelayValidationError):
            relay.JournalEntry.from_mapping(changed_entry)

    def test_journal_entry_count_and_nesting_are_bounded(self):
        registry = FakeRegistry()
        envelope = make_envelope(registry)
        entries = [make_entry(entry_id=f"entry-{index}",
                              idempotency_key=f"idem-{index}")
                   for index in range(relay.MAX_JOURNAL_ENTRIES + 1)]
        with self.assertRaises(relay.RelayValidationError):
            relay.build_journal(envelope, "journal-large", 1,
                                relay.utc_timestamp(NOW), entries)
        nested = "leaf"
        for _ in range(relay.MAX_JSON_DEPTH + 2):
            nested = {"nested": nested}
        with self.assertRaises(relay.RelayValidationError):
            relay.canonical_json(nested)


class EnrolmentTests(unittest.TestCase):
    def test_envelope_roundtrip_signature_and_secret_exclusion(self):
        registry = FakeRegistry()
        envelope = make_envelope(registry)
        raw = envelope.to_dict()
        parsed = relay.DeviceEnvelope.from_mapping(raw)
        self.assertEqual(parsed, envelope)
        self.assertEqual(relay.verify_envelope(
            parsed, registry.secret_lookup, registry.revocation_lookup, now=NOW,
        ), envelope)
        self.assertNotIn("secret", raw)
        self.assertNotIn(DEVICE_SECRET.decode("ascii"), json.dumps(raw))
        self.assertEqual(raw["revocation_version"], 0)
        self.assertFalse(raw["revoked"])

    def test_envelope_tampering_and_wrong_secret_are_rejected(self):
        registry = FakeRegistry()
        envelope = make_envelope(registry)
        changes = {
            "user_id": "other-user",
            "expires_at": NOW + 7200,
            "revocation_version": 1,
            "permissions": [{"entity": "student", "operation": "create"}],
        }
        for field_name, value in changes.items():
            raw = envelope.to_dict()
            raw[field_name] = value
            with self.subTest(field=field_name), self.assertRaises(relay.RelayAuthenticationError):
                relay.verify_envelope(raw, registry.secret_lookup,
                                      registry.revocation_lookup, now=NOW)
        registry.secrets[("device-1", "key-1")] = OTHER_DEVICE_SECRET
        with self.assertRaises(relay.RelayAuthenticationError):
            relay.verify_envelope(envelope, registry.secret_lookup,
                                  registry.revocation_lookup, now=NOW)

    def test_unknown_device_and_lookup_errors_fail_closed(self):
        registry = FakeRegistry()
        unknown = make_envelope(registry, device_id="unknown-device")
        with self.assertRaises(relay.RelayAuthenticationError) as caught:
            relay.verify_envelope(unknown, registry.secret_lookup,
                                  registry.revocation_lookup, now=NOW)
        self.assertEqual(caught.exception.code, "unknown_device")

        def broken_secret(_device_id, _key_id):
            raise RuntimeError("secret store unavailable")

        envelope = make_envelope(registry)
        with self.assertRaises(relay.RelayAuthenticationError) as caught:
            relay.verify_envelope(envelope, broken_secret,
                                  registry.revocation_lookup, now=NOW)
        self.assertEqual(caught.exception.code, "secret_lookup_failed")
        registry.revocations.clear()
        with self.assertRaises(relay.RelayAuthorizationError) as caught:
            relay.verify_envelope(envelope, registry.secret_lookup,
                                  registry.revocation_lookup, now=NOW)
        self.assertEqual(caught.exception.code, "unknown_device")

        def broken_revocation(_device_id, _key_id):
            raise RuntimeError("revocation store unavailable")

        with self.assertRaises(relay.RelayAuthorizationError) as caught:
            relay.verify_envelope(envelope, registry.secret_lookup,
                                  broken_revocation, now=NOW)
        self.assertEqual(caught.exception.code, "revocation_lookup_failed")

    def test_expiry_boundary_and_future_issuance_fail_closed(self):
        registry = FakeRegistry()
        envelope = make_envelope(registry)
        with self.assertRaises(relay.RelayAuthorizationError) as caught:
            relay.verify_envelope(envelope, registry.secret_lookup,
                                  registry.revocation_lookup, now=envelope.expires_at)
        self.assertEqual(caught.exception.code, "envelope_expired")
        with self.assertRaises(relay.RelayAuthorizationError) as caught:
            relay.verify_envelope(envelope, registry.secret_lookup,
                                  registry.revocation_lookup, now=envelope.issued_at - 1)
        self.assertEqual(caught.exception.code, "envelope_not_yet_valid")

    def test_revocation_state_and_version_fail_closed(self):
        registry = FakeRegistry()
        envelope = make_envelope(registry)
        registry.revocations[("device-1", "key-1")] = relay.RevocationState(True, 0)
        with self.assertRaises(relay.RelayAuthorizationError) as caught:
            relay.verify_envelope(envelope, registry.secret_lookup,
                                  registry.revocation_lookup, now=NOW)
        self.assertEqual(caught.exception.code, "device_revoked")
        registry.revocations[("device-1", "key-1")] = relay.RevocationState(False, 1)
        with self.assertRaises(relay.RelayAuthorizationError) as caught:
            relay.verify_envelope(envelope, registry.secret_lookup,
                                  registry.revocation_lookup, now=NOW)
        self.assertEqual(caught.exception.code, "stale_revocation_state")
        revoked_envelope = make_envelope(registry, revoked=True)
        with self.assertRaises(relay.RelayAuthorizationError):
            relay.verify_envelope(revoked_envelope, registry.secret_lookup,
                                  registry.revocation_lookup, now=NOW)

    def test_server_rechecks_revocation_before_apply(self):
        registry = FakeRegistry()
        server, _, sink = make_server(registry)
        envelope = make_envelope(registry)
        journal = make_journal(envelope, [make_entry()])
        registry.revocations[("device-1", "key-1")] = relay.RevocationState(True, 0)
        with self.assertRaises(relay.RelayAuthorizationError):
            receive(server, envelope, journal)
        self.assertEqual(sink.records, [])
        self.assertEqual(server.last_sequence("device-1"), 0)


class JournalTests(unittest.TestCase):
    def test_journal_is_deeply_immutable_and_bound_to_envelope(self):
        registry = FakeRegistry()
        envelope = make_envelope(registry)
        entry = make_entry(base_revision=3)
        journal = make_journal(envelope, [entry])
        self.assertEqual(journal.envelope_id, envelope.content_id)
        self.assertEqual(journal.entries_digest,
                         relay.content_id([entry.to_dict()]))
        self.assertEqual(relay.verify_journal(journal, envelope, DEVICE_SECRET), journal)
        with self.assertRaises(FrozenInstanceError):
            entry.entry_id = "changed"
        with self.assertRaises(TypeError):
            entry.payload["amount"] = "2.00"
        with self.assertRaises(FrozenInstanceError):
            journal.sequence = 2
        raw = journal.to_dict()
        raw["entries"][0]["payload"]["amount"] = "999.00"
        self.assertEqual(entry.payload["amount"], "1000.00")

    def test_payload_tampering_is_rejected_without_apply(self):
        registry = FakeRegistry()
        server, _, sink = make_server(registry)
        envelope = make_envelope(registry)
        journal = make_journal(envelope, [make_entry()])
        raw = journal.to_dict()
        raw["entries"][0]["payload"]["amount"] = "2000.00"
        with self.assertRaises(relay.RelayIntegrityError) as caught:
            server.receive(envelope.to_dict(), raw, now=NOW)
        self.assertEqual(caught.exception.code, "entries_digest_mismatch")
        self.assertEqual(sink.records, [])
        self.assertEqual(server.last_sequence("device-1"), 0)

    def test_recomputed_digest_without_device_key_is_rejected(self):
        registry = FakeRegistry()
        server, _, sink = make_server(registry)
        envelope = make_envelope(registry)
        journal = make_journal(envelope, [make_entry()])
        raw = journal.to_dict()
        raw["entries"][0]["payload"]["amount"] = "2000.00"
        raw["entries_digest"] = relay.content_id(raw["entries"])
        with self.assertRaises(relay.RelayAuthenticationError):
            server.receive(envelope.to_dict(), raw, now=NOW)
        self.assertEqual(sink.records, [])
        self.assertEqual(server.last_sequence("device-1"), 0)

    def test_journal_signature_and_binding_tampering_are_rejected(self):
        registry = FakeRegistry()
        envelope = make_envelope(registry)
        journal = make_journal(envelope, [make_entry()])
        raw = journal.to_dict()
        raw["signature"] = "0" * 64
        with self.assertRaises(relay.RelayAuthenticationError):
            relay.verify_journal(raw, envelope, DEVICE_SECRET)
        wrong_device = replace(journal, device_id="device-2")
        with self.assertRaises(relay.RelayIntegrityError):
            relay.verify_journal(wrong_device, envelope, DEVICE_SECRET)
        wrong_envelope = replace(journal, envelope_id="sha256:" + "0" * 64)
        with self.assertRaises(relay.RelayIntegrityError):
            relay.verify_journal(wrong_envelope, envelope, DEVICE_SECRET)
        with self.assertRaises(relay.RelayAuthenticationError):
            relay.verify_journal(journal, envelope, OTHER_DEVICE_SECRET)


class TransportAndServerTests(unittest.TestCase):
    def test_transport_outbox_and_inbox_are_immutable_snapshots(self):
        server, registry, _ = make_server()
        transport = relay.MemoryTransport(server, clock=lambda: NOW)
        envelope = make_envelope(registry)
        journal = make_journal(envelope, [make_entry()])
        raw_envelope = envelope.to_dict()
        raw_journal = journal.to_dict()
        receipt = transport.send(raw_envelope, raw_journal)
        self.assertEqual(receipt.acknowledgements[0].status, "applied")
        raw_envelope["user_id"] = "mutated-after-send"
        raw_journal["entries"][0]["payload"]["amount"] = "99999.00"
        self.assertEqual(transport.outbox[0].envelope["user_id"], "erp-user-1")
        self.assertEqual(transport.outbox[0].journal["entries"][0]["payload"]["amount"],
                         "1000.00")
        self.assertEqual(len(transport.outbox), 1)
        self.assertEqual(len(transport.server_inbox), 1)
        self.assertEqual(transport.server_inbox[0].received_at, relay.utc_timestamp(NOW))
        with self.assertRaises(TypeError):
            transport.outbox[0].journal["entries"][0]["payload"]["amount"] = "1.00"
        with self.assertRaises(AttributeError):
            transport.outbox.append("not-allowed")
        offline = relay.MemoryTransport(clock=lambda: NOW)
        self.assertIsNone(offline.send(envelope, journal))
        self.assertEqual(len(offline.outbox), 1)
        self.assertEqual(offline.server_inbox, ())

    def test_applied_acknowledgement_is_signed_and_verifiable(self):
        server, registry, sink = make_server()
        envelope = make_envelope(registry)
        journal = make_journal(envelope, [make_entry()])
        receipt = receive(server, envelope, journal)
        acknowledgement = receipt.acknowledgements[0]
        self.assertEqual(acknowledgement.status, "applied")
        self.assertEqual(acknowledgement.entry_id, "entry-1")
        self.assertEqual(acknowledgement.timestamp, relay.utc_timestamp(NOW))
        self.assertTrue(acknowledgement.result_reference.startswith("applied:sha256:"))
        self.assertTrue(acknowledgement.server_entry_id.startswith("sha256:"))
        self.assertEqual(relay.verify_acknowledgement(
            acknowledgement.to_dict(), SERVER_SECRET,
        ), acknowledgement)
        self.assertEqual(len(sink.records), 1)
        self.assertEqual(server.last_sequence("device-1"), 1)

    def test_acknowledgement_tampering_and_wrong_server_secret_are_rejected(self):
        server, registry, _ = make_server()
        envelope = make_envelope(registry)
        journal = make_journal(envelope, [make_entry()])
        acknowledgement = receive(server, envelope, journal).acknowledgements[0]
        raw = acknowledgement.to_dict()
        raw["status"] = "duplicate"
        with self.assertRaises(relay.RelayAuthenticationError):
            relay.verify_acknowledgement(raw, SERVER_SECRET)
        with self.assertRaises(relay.RelayAuthenticationError):
            relay.verify_acknowledgement(acknowledgement, OTHER_SERVER_SECRET)
        raw = acknowledgement.to_dict()
        raw["secret"] = "not-allowed"
        with self.assertRaises(relay.RelayValidationError):
            relay.verify_acknowledgement(raw, SERVER_SECRET)

    def test_exact_replay_returns_original_ack_and_applies_once(self):
        server, registry, sink = make_server()
        envelope = make_envelope(registry)
        entry = make_entry()
        first_journal = make_journal(envelope, [entry])
        first = receive(server, envelope, first_journal)
        replay = receive(server, envelope, first_journal)
        self.assertEqual(replay, first)
        second_journal = make_journal(envelope, [entry], sequence=2,
                                      journal_id="journal-2")
        second = receive(server, envelope, second_journal)
        self.assertEqual(second.acknowledgements[0], first.acknowledgements[0])
        self.assertEqual(len(sink.records), 1)
        self.assertEqual(server.last_sequence("device-1"), 2)

    def test_same_key_same_payload_with_new_entry_is_duplicate(self):
        server, registry, sink = make_server()
        envelope = make_envelope(registry)
        first = receive(server, envelope, make_journal(envelope, [make_entry()]))
        reordered_payload = dict(reversed(list(SAMPLES["payment"].items())))
        duplicate_entry = make_entry(entry_id="entry-2", payload=reordered_payload)
        second = receive(server, envelope, make_journal(
            envelope, [duplicate_entry], sequence=2, journal_id="journal-2",
        ))
        acknowledgement = second.acknowledgements[0]
        self.assertEqual(acknowledgement.status, "duplicate")
        self.assertEqual(acknowledgement.server_entry_id,
                         first.acknowledgements[0].server_entry_id)
        self.assertEqual(acknowledgement.result_reference,
                         first.acknowledgements[0].result_reference)
        relay.verify_acknowledgement(acknowledgement, SERVER_SECRET)
        self.assertEqual(len(sink.records), 1)

    def test_conflicting_replay_creates_open_review_without_second_apply(self):
        server, registry, sink = make_server()
        envelope = make_envelope(registry)
        first = receive(server, envelope, make_journal(envelope, [make_entry()]))
        changed = copy.deepcopy(SAMPLES["payment"])
        changed["amount"] = "2000.00"
        conflicting_entry = make_entry(entry_id="entry-2", payload=changed)
        conflicting_journal = make_journal(
            envelope, [conflicting_entry], sequence=2, journal_id="journal-2",
        )
        second = receive(server, envelope, conflicting_journal)
        acknowledgement = second.acknowledgements[0]
        self.assertEqual(acknowledgement.status, "conflict")
        self.assertTrue(acknowledgement.result_reference.startswith("conflict:sha256:"))
        relay.verify_acknowledgement(acknowledgement, SERVER_SECRET)
        self.assertEqual(len(sink.records), 1)
        self.assertEqual(len(server.conflicts), 1)
        conflict = server.conflicts[0]
        self.assertEqual(conflict.review_state, "open")
        self.assertIsNone(conflict.resolution)
        self.assertEqual(conflict.original.payload["amount"], "1000.00")
        self.assertEqual(conflict.incoming.payload["amount"], "2000.00")
        self.assertEqual(conflict.original.journal_id, "journal-1")
        self.assertEqual(conflict.original.sequence, 1)
        self.assertEqual(conflict.incoming.journal_id, "journal-2")
        self.assertEqual(conflict.incoming.sequence, 2)
        self.assertEqual(receive(server, envelope, conflicting_journal), second)
        self.assertEqual(len(server.conflicts), 1)
        self.assertEqual(len(sink.records), 1)
        self.assertEqual(first.acknowledgements[0].status, "applied")

    def test_cross_device_idempotency_conflict_preserves_original_device(self):
        registry = FakeRegistry()
        registry.secrets[("device-2", "key-2")] = OTHER_DEVICE_SECRET
        registry.revocations[("device-2", "key-2")] = relay.RevocationState(False, 0)
        server, _, sink = make_server(registry)
        first_envelope = make_envelope(registry)
        receive(server, first_envelope, make_journal(first_envelope, [make_entry()]))
        second_envelope = make_envelope(
            registry, device_id="device-2", user_id="erp-user-2", key_id="key-2",
            secret=OTHER_DEVICE_SECRET,
        )
        changed = copy.deepcopy(SAMPLES["payment"])
        changed["amount"] = "5000.00"
        second_journal = make_journal(
            second_envelope,
            [make_entry(entry_id="entry-2", payload=changed)],
            journal_id="journal-1", secret=OTHER_DEVICE_SECRET,
        )
        receipt = receive(server, second_envelope, second_journal)
        self.assertEqual(receipt.acknowledgements[0].status, "conflict")
        conflict = server.conflicts[0]
        self.assertEqual(conflict.original.device_id, "device-1")
        self.assertEqual(conflict.incoming.device_id, "device-2")
        self.assertEqual(conflict.original.payload["amount"], "1000.00")
        self.assertEqual(conflict.incoming.payload["amount"], "5000.00")
        self.assertEqual(len(sink.records), 1)

    def test_entry_id_reuse_with_different_content_is_conflict(self):
        server, registry, sink = make_server()
        envelope = make_envelope(registry)
        receive(server, envelope, make_journal(envelope, [make_entry()]))
        changed = copy.deepcopy(SAMPLES["payment"])
        changed["amount"] = "3000.00"
        conflicting_entry = make_entry(entry_id="entry-1", payload=changed,
                                       idempotency_key="idem-2")
        journal = make_journal(envelope, [conflicting_entry], sequence=2,
                               journal_id="journal-2")
        receipt = receive(server, envelope, journal)
        self.assertEqual(receipt.acknowledgements[0].status, "conflict")
        self.assertEqual(server.conflicts[0].incoming.payload["amount"], "3000.00")
        relay.verify_acknowledgement(receipt.acknowledgements[0], SERVER_SECRET)
        again = receive(server, envelope, make_journal(
            envelope, [conflicting_entry], sequence=3, journal_id="journal-3",
        ))
        self.assertEqual(again.acknowledgements[0], receipt.acknowledgements[0])
        self.assertEqual(len(server.conflicts), 1)
        self.assertEqual(len(sink.records), 1)

    def test_out_of_order_sequence_is_quarantined_not_applied(self):
        server, registry, sink = make_server()
        envelope = make_envelope(registry)
        second_entry = make_entry(entry_id="entry-2", idempotency_key="idem-2")
        second_journal = make_journal(envelope, [second_entry], sequence=2,
                                      journal_id="journal-2")
        quarantined = receive(server, envelope, second_journal)
        acknowledgement = quarantined.acknowledgements[0]
        self.assertEqual(acknowledgement.status, "quarantined")
        self.assertEqual(acknowledgement.reason_code, "sequence_gap")
        self.assertTrue(acknowledgement.result_reference.startswith("quarantine:sha256:"))
        relay.verify_acknowledgement(acknowledgement, SERVER_SECRET)
        self.assertEqual(sink.records, [])
        self.assertEqual(server.last_sequence("device-1"), 0)
        first = receive(server, envelope, make_journal(
            envelope, [make_entry()], sequence=1, journal_id="journal-1",
        ))
        self.assertEqual(first.acknowledgements[0].status, "applied")
        self.assertEqual(receive(server, envelope, second_journal), quarantined)
        self.assertEqual(server.last_sequence("device-1"), 1)
        self.assertEqual(len(sink.records), 1)
        self.assertEqual(len(server.quarantined), 1)
        self.assertEqual(server.quarantined[0].reason_code, "sequence_gap")

    def test_unknown_stale_sequence_is_quarantined(self):
        server, registry, sink = make_server()
        envelope = make_envelope(registry)
        receive(server, envelope, make_journal(envelope, [make_entry()]))
        stale = receive(server, envelope, make_journal(
            envelope, [make_entry(entry_id="entry-old", idempotency_key="idem-old")],
            sequence=1, journal_id="journal-old",
        ))
        self.assertEqual(stale.acknowledgements[0].status, "quarantined")
        self.assertEqual(stale.acknowledgements[0].reason_code, "stale_sequence")
        self.assertEqual(len(sink.records), 1)
        self.assertEqual(server.last_sequence("device-1"), 1)

    def test_permission_denial_returns_signed_rejected_ack(self):
        registry = FakeRegistry()
        server, _, sink = make_server(registry)
        envelope = make_envelope(
            registry, permissions=(relay.EntityPermission("student", "create"),),
        )
        journal = make_journal(envelope, [make_entry()])
        receipt = receive(server, envelope, journal)
        acknowledgement = receipt.acknowledgements[0]
        self.assertEqual(acknowledgement.status, "rejected")
        self.assertEqual(acknowledgement.reason_code, "permission_denied")
        self.assertTrue(acknowledgement.result_reference.startswith("rejected:sha256:"))
        relay.verify_acknowledgement(acknowledgement, SERVER_SECRET)
        self.assertEqual(sink.records, [])
        self.assertEqual(server.last_sequence("device-1"), 1)
        self.assertEqual(receive(server, envelope, journal), receipt)

    def test_apply_rejection_is_signed_and_reserves_idempotency_key(self):
        registry = FakeRegistry()
        sink = RejectingSink()
        server, _, _ = make_server(registry, sink)
        envelope = make_envelope(registry)
        first = receive(server, envelope, make_journal(envelope, [make_entry()]))
        self.assertEqual(first.acknowledgements[0].status, "rejected")
        self.assertEqual(first.acknowledgements[0].reason_code, "revision_conflict")
        relay.verify_acknowledgement(first.acknowledgements[0], SERVER_SECRET)
        changed = copy.deepcopy(SAMPLES["payment"])
        changed["amount"] = "4000.00"
        second = receive(server, envelope, make_journal(
            envelope, [make_entry(entry_id="entry-2", payload=changed)],
            sequence=2, journal_id="journal-2",
        ))
        self.assertEqual(second.acknowledgements[0].status, "conflict")
        self.assertEqual(len(sink.records), 1)
        self.assertEqual(len(server.conflicts), 1)

    def test_all_allowlisted_creates_apply_in_one_ordered_journal(self):
        server, registry, sink = make_server()
        envelope = make_envelope(registry)
        entries = [
            make_entry(entity=entity, entry_id=f"entry-{entity}",
                       idempotency_key=f"idem-{entity}")
            for entity in sorted(SAMPLES)
        ]
        receipt = receive(server, envelope, make_journal(envelope, entries))
        self.assertEqual([ack.status for ack in receipt.acknowledgements],
                         ["applied"] * 4)
        self.assertEqual(len(sink.records), 4)
        for acknowledgement in receipt.acknowledgements:
            relay.verify_acknowledgement(acknowledgement, SERVER_SECRET)

    def test_journal_id_reuse_with_different_content_is_rejected(self):
        server, registry, sink = make_server()
        envelope = make_envelope(registry)
        receive(server, envelope, make_journal(envelope, [make_entry()]))
        with self.assertRaises(relay.RelayConflictError) as caught:
            receive(server, envelope, make_journal(
                envelope, [make_entry(entry_id="entry-2", idempotency_key="idem-2")],
                sequence=1, journal_id="journal-1",
            ))
        self.assertEqual(caught.exception.code, "journal_id_conflict")
        self.assertEqual(len(sink.records), 1)
        self.assertEqual(server.last_sequence("device-1"), 1)

    def test_tampered_journal_is_retained_in_inbox_but_not_applied(self):
        server, registry, sink = make_server()
        transport = relay.MemoryTransport(server, clock=lambda: NOW)
        envelope = make_envelope(registry)
        journal = make_journal(envelope, [make_entry()])
        raw = journal.to_dict()
        raw["entries"][0]["payload"]["amount"] = "7777.00"
        with self.assertRaises(relay.RelayIntegrityError):
            transport.send(envelope, raw)
        self.assertEqual(len(transport.outbox), 1)
        self.assertEqual(len(transport.server_inbox), 1)
        self.assertEqual(sink.records, [])
        self.assertEqual(server.last_sequence("device-1"), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
