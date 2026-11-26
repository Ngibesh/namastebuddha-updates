"""Cross-language source contract and Python-derived iOS relay golden vectors.

Windows CI has no Xcode, so this test deliberately validates the Swift source
contract and the golden literals consumed by the uncompiled XCTest suite.
"""
from __future__ import annotations

import ast
import re
import sys
import unittest
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import onedrive_relay as relay  # noqa: E402

IOS = ROOT / "ios-native"
RELAY_DIR = IOS / "Shared" / "Relay"
SWIFT_TEST = IOS / "Tests" / "NBProtocolTests" / "NBRelayWireTests.swift"
NOW = 1_800_000_000
DEVICE_SECRET = b"fake-device-secret-for-relay-tests-only-32"
SERVER_SECRET = b"fake-server-ack-secret-for-relay-tests-only-32"


def swift_sources() -> str:
    return "\n".join(path.read_text(encoding="utf-8") for path in sorted(RELAY_DIR.glob("*.swift")))


def golden_vectors() -> dict[str, str]:
    permissions = tuple(
        relay.EntityPermission(entity, "create")
        for entity in sorted({"student", "enrollment", "payment", "billing"})
    )
    envelope = relay.sign_envelope(relay.DeviceEnvelope(
        device_id="device-1", user_id="erp-user-1", issued_at=NOW - 60,
        expires_at=NOW + 3600, key_id="key-1", permissions=permissions,
        revoked=False, revocation_version=0,
    ), DEVICE_SECRET)
    entry = relay.JournalEntry(
        entry_id="entry-1", entity="payment", operation="create",
        payload={
            "student_id": 1, "amount": "1000.00", "date": "2026-11-17",
            "method": "Cash",
        },
        idempotency_key="idem-1",
    )
    journal = relay.sign_journal(relay.build_journal(
        envelope, "journal-1", 1, relay.utc_timestamp(NOW - 1), [entry],
    ), DEVICE_SECRET)
    acknowledgement = relay.Acknowledgement(
        device_id="device-1", journal_id="journal-1", sequence=1,
        entry_id="entry-1", server_entry_id=entry.request_id, status="applied",
        timestamp=relay.utc_timestamp(NOW), result_reference="student:1",
        request_id=entry.request_id,
    )
    acknowledgement = replace(acknowledgement, signature=relay._hmac(
        SERVER_SECRET, relay._ACK_DOMAIN, acknowledgement._signed_dict(),
        max_bytes=relay.MAX_ENVELOPE_BYTES,
    ))
    device_acknowledgement = replace(acknowledgement, ack_key_id="ack-key-1")
    device_acknowledgement = replace(device_acknowledgement, signature=relay._hmac(
        SERVER_SECRET, relay._ACK_DOMAIN, device_acknowledgement._signed_dict(),
        max_bytes=relay.MAX_ENVELOPE_BYTES,
    ))
    change = relay.RelayDeltaChange(
        revision=1, entity="payment", entity_id=7, operation="update",
        row={"id": 7, "amount": "10.00", "note": "Nepal"},
    )
    delta = relay.sign_delta_batch(relay.DeviceDeltaBatch(
        device_id="device-1", user_id="erp-user-1", ack_key_id="ack-key-1",
        issued_at=NOW - 60, expires_at=NOW + 3600, baseline=False,
        baseline_complete=False, from_revision=0, to_revision=1,
        changes=[change], timestamp=relay.utc_timestamp(NOW),
    ), DEVICE_SECRET)
    canonical_value = {
        "z": 1, "a": {"unicode": "Nepal", "flag": True},
        "large": 9007199254740993, "float": 1e-7, "zero": -0.0,
    }
    return {
        "canonical": relay.canonical_json(canonical_value),
        "content_id": relay.content_id(canonical_value),
        "envelope_signed": relay.canonical_json(envelope._signed_dict()),
        "envelope_signature": envelope.signature,
        "envelope_content_id": envelope.content_id,
        "entry_payload_id": entry.payload_id,
        "entry_request_id": entry.request_id,
        "journal_signed": relay.canonical_json(journal._signed_dict()),
        "journal_signature": journal.signature,
        "journal_digest": journal.entries_digest,
        "journal_content_id": journal.content_id,
        "ack_signed": relay.canonical_json(acknowledgement._signed_dict()),
        "ack_signature": acknowledgement.signature,
        "device_ack_signature": device_acknowledgement.signature,
        "delta_signed": relay.canonical_json(delta._signed_dict()),
        "delta_signature": delta.signature,
        "delta_content_id": delta.content_id,
    }


def swift_string_constant(source: str, name: str) -> str:
    match = re.search(rf'private let {re.escape(name)} = "([^"]*)"', source)
    if not match:
        raise AssertionError(f"missing Swift string golden {name}")
    return match.group(1)


def swift_raw_constant(source: str, name: str) -> str:
    match = re.search(rf'private let {re.escape(name)} = #"(.*?)"#', source, re.S)
    if not match:
        raise AssertionError(f"missing Swift raw-string golden {name}")
    return match.group(1)


def struct_source(source: str, name: str) -> str:
    match = re.search(rf"public struct {re.escape(name)}\b(.*?)\n\}}", source, re.S)
    if not match:
        raise AssertionError(f"missing Swift model {name}")
    return match.group(1)


class IOSRelayWireContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.source = swift_sources()
        cls.swift_test = SWIFT_TEST.read_text(encoding="utf-8")
        cls.wire = (RELAY_DIR / "RelayWire.swift").read_text(encoding="utf-8")
        cls.payloads = (RELAY_DIR / "RelayPayloads.swift").read_text(encoding="utf-8")
        cls.json_source = (RELAY_DIR / "RelayJSON.swift").read_text(encoding="utf-8")
        cls.controller = (IOS / "App" / "Networking" / "OneDriveRelayController.swift").read_text(encoding="utf-8")

    def test_package_includes_recursive_shared_sources_and_tests(self) -> None:
        package = (IOS / "Package.swift").read_text(encoding="utf-8")
        self.assertIn('.target(name: "NBProtocol", path: "Shared")', package)
        self.assertIn('path: "Tests/NBProtocolTests"', package)
        self.assertIn("import CryptoKit", self.wire)
        self.assertIn("import Foundation", self.json_source)

    def test_constants_and_exact_nul_terminated_domains_match_python(self) -> None:
        constants = {
            "schemaVersion": relay.SCHEMA_VERSION,
            "maxMessageBytes": relay.MAX_MESSAGE_BYTES,
            "maxEnvelopeBytes": relay.MAX_ENVELOPE_BYTES,
            "maxPayloadBytes": relay.MAX_PAYLOAD_BYTES,
            "maxJournalEntries": relay.MAX_JOURNAL_ENTRIES,
            "maxJSONDepth": relay.MAX_JSON_DEPTH,
            "maxIDLength": relay.MAX_ID_LENGTH,
            "maxTextLength": relay.MAX_TEXT_LENGTH,
            "maxDatabaseID": relay.MAX_DATABASE_ID,
            "minSecretBytes": relay.MIN_SECRET_BYTES,
            "maxSecretBytes": relay.MAX_SECRET_BYTES,
            "maxDeltaChanges": relay.MAX_DELTA_CHANGES,
        }
        for name, expected in constants.items():
            with self.subTest(name=name):
                match = re.search(
                    rf"public static let {name} = ([0-9_]+(?:\s*\*\s*[0-9_]+)*)",
                    self.wire,
                )
                self.assertIsNotNone(match)
                self.assertEqual(eval(match.group(1).replace("_", "")), expected)
        domains = {
            "envelopeDomain": relay._ENVELOPE_DOMAIN,
            "journalDomain": relay._JOURNAL_DOMAIN,
            "acknowledgementDomain": relay._ACK_DOMAIN,
            "deltaDomain": relay._DELTA_DOMAIN,
        }
        for name, expected in domains.items():
            with self.subTest(domain=name):
                match = re.search(
                    rf'public static let {name} = Data\("((?:\\.|[^"\\])*)"\.utf8\)',
                    self.wire,
                )
                self.assertIsNotNone(match)
                self.assertEqual(ast.literal_eval('"' + match.group(1) + '"').encode("utf-8"), expected)
                self.assertTrue(expected.endswith(b"\0"))
        self.assertIn("var message = domain", self.wire)
        self.assertIn("message.append(try canonicalData(value, maxBytes: maxBytes))", self.wire)
        self.assertIn("HMAC<SHA256>.authenticationCode", self.wire)
        self.assertIn("HMAC<SHA256>.isValidAuthenticationCode", self.wire)

    def test_payload_schema_fields_required_flags_and_bounds_match_python(self) -> None:
        parsed: dict[str, dict[str, tuple[str, bool, int]]] = {}
        field_pattern = re.compile(
            r'"([^"]+)": RelayPayloadField\(kind: \.(\w+)'
            r'(?:, required: (true))?(?:, maximum: (\d+))?\)'
        )
        for entity, schema in relay.PAYLOAD_SCHEMAS.items():
            block = re.search(
                rf'"{re.escape(entity)}": \[\n(.*?)\n        \],', self.payloads, re.S
            )
            self.assertIsNotNone(block, entity)
            parsed[entity] = {
                name: (
                    "positive_money" if kind == "positiveMoney" else kind,
                    required == "true",
                    int(maximum) if maximum else relay.MAX_TEXT_LENGTH,
                )
                for name, kind, required, maximum in field_pattern.findall(block.group(1))
            }
        expected = {
            entity: {
                name: (rule.kind, rule.required, rule.maximum)
                for name, rule in schema.items()
            }
            for entity, schema in relay.PAYLOAD_SCHEMAS.items()
        }
        self.assertEqual(parsed, expected)
        self.assertEqual(set(parsed), {entity for entity, _operation in relay.ALLOWLIST})
        for expression in [
            "RelayWire.maxPayloadBytes + 2048",
            "64 * 1024",
            "maximum: 512",
            "minimum: 0",
            "maximum: RelayWire.maxInt64",
        ]:
            self.assertIn(expression, self.source)

    def test_signed_message_field_sets_match_python_models(self) -> None:
        expected_fields = {
            "DeviceEnvelope": set(relay.DeviceEnvelope(
                device_id="device-1", user_id="1", issued_at=0, expires_at=1,
                key_id="key-1", permissions=(relay.EntityPermission("student", "create"),),
                revoked=False, revocation_version=0,
            )._signed_dict()),
            "Journal": {"created_at", "device_id", "entries_digest", "envelope_id", "journal_id", "schema_version", "sequence"},
            "Acknowledgement": {
                "schema_version", "device_id", "journal_id", "sequence", "entry_id",
                "server_entry_id", "status", "timestamp", "result_reference",
                "request_id", "reason_code", "reason_detail",
            },
            "DeviceDeltaBatch": {
                "schema_version", "device_id", "user_id", "ack_key_id", "issued_at",
                "expires_at", "baseline", "baseline_complete", "from_revision",
                "to_revision", "changes", "timestamp",
            },
        }
        for model, expected in expected_fields.items():
            with self.subTest(model=model):
                block = struct_source(self.source, model)
                signed = re.search(r"public var signedJSON: RelayJSON \{(.*?)\n    \}", block, re.S)
                self.assertIsNotNone(signed)
                actual = set(re.findall(r'"([^"]+)":', signed.group(1)))
                self.assertEqual(actual, expected)
        entry = struct_source(self.source, "JournalEntry")
        request = re.search(r"public var requestJSON: RelayJSON \{(.*?)\n    \}", entry, re.S)
        self.assertIsNotNone(request)
        self.assertEqual(
            set(re.findall(r'"([^"]+)":', request.group(1))),
            {"schema_version", "entity", "operation", "payload", "idempotency_key"},
        )
        self.assertIn('object["base_revision"] = .int64(baseRevision)', request.group(1))
        self.assertIn('if let ackKeyID { object["ack_key_id"] = .string(ackKeyID) }', self.source)

    def test_python_derived_golden_literals_match_swift_xctest_source(self) -> None:
        vectors = golden_vectors()
        raw_names = {
            "canonical": "goldenCanonical",
            "envelope_signed": "goldenEnvelopeSignedJSON",
            "journal_signed": "goldenJournalSignedJSON",
            "ack_signed": "goldenACKSignedJSON",
            "delta_signed": "goldenDeltaSignedJSON",
        }
        string_names = {
            "content_id": "goldenContentID",
            "envelope_signature": "goldenEnvelopeSignature",
            "envelope_content_id": "goldenEnvelopeContentID",
            "entry_payload_id": "goldenEntryPayloadID",
            "entry_request_id": "goldenEntryRequestID",
            "journal_signature": "goldenJournalSignature",
            "journal_content_id": "goldenJournalContentID",
            "ack_signature": "goldenACKSignature",
            "device_ack_signature": "goldenDeviceACKSignature",
            "delta_signature": "goldenDeltaSignature",
            "delta_content_id": "goldenDeltaContentID",
        }
        for key, name in raw_names.items():
            with self.subTest(golden=name):
                self.assertEqual(swift_raw_constant(self.swift_test, name), vectors[key])
        for key, name in string_names.items():
            with self.subTest(golden=name):
                self.assertEqual(swift_string_constant(self.swift_test, name), vectors[key])
        self.assertIn(
            f'"{vectors["journal_digest"]}"', self.swift_test
        )

    def test_strict_canonical_and_model_guards_are_present_without_stubs(self) -> None:
        for fragment in [
            "case integer(String)",
            "duplicate JSON object key",
            "non-finite JSON numbers are not allowed",
            "unicodeScalars.lexicographicallyPrecedes",
            "pythonFloatString",
            "number.isFinite",
            "String(data: data, encoding: .utf8)",
        ]:
            self.assertIn(fragment, self.json_source)
        for fragment in [
            "missing required field",
            "unknown field",
            "duplicate permission",
            "entries_digest_mismatch",
            "journal_binding_mismatch",
            "ack_key_missing",
            "delta_key_expired",
        ]:
            self.assertIn(fragment, self.source)
        combined = self.source + "\n" + self.swift_test
        self.assertIsNone(re.search(r"\b(?:TODO|FIXME|stub)\b", combined, re.I))
        self.assertNotIn("fatalError", combined)

    def test_native_relay_enrollment_and_ack_rotation_use_expected_wire_contracts(self) -> None:
        enroll = self.controller[
            self.controller.index("    public func enroll()"):
            self.controller.index("    public func rotateACKKey()")
        ]
        rotate = self.controller[
            self.controller.index("    public func rotateACKKey()"):
            self.controller.index("    public func disconnect()")
        ]
        self.assertIn('let body = try JSONEncoder().encode(["device_id": device])', enroll)
        self.assertIn(
            'let json = try await relayJSON(session: session, path: "/api/relay/devices/self-enroll", body: body)',
            enroll,
        )
        self.assertNotIn('"user_id"', enroll)
        self.assertIn(
            'let json = try await relayJSON(session: session, path: path, body: Data("{}".utf8))',
            rotate,
        )
        self.assertNotIn("adminJSON", rotate)

    def test_xctest_covers_wire_models_payloads_and_rejection_paths(self) -> None:
        required_tests = {
            "testCanonicalGoldenVectorPreservesIntegerPrecisionAndFloatSpelling",
            "testStrictParserRejectsDuplicateKeysNonfiniteInvalidUTF8AndDepth",
            "testGoldenEnvelopeAndJournalSignaturesAndContentIDs",
            "testGoldenLegacyAndDeviceAcknowledgementSignatures",
            "testGoldenDeltaSignatureBindingAndCursorValidation",
            "testAllCreatePayloadSchemasAndBounds",
            "testModelsRejectUnknownFieldsDuplicatePermissionsAndDigestTampering",
        }
        actual = set(re.findall(r"func (test\w+)\(", self.swift_test))
        self.assertTrue(required_tests.issubset(actual))


if __name__ == "__main__":
    unittest.main()
