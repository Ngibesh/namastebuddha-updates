"""Cross-language contract tests for the native Android OneDrive relay wire core.

Run with the repository's bundled Python/JDK:
    python ops/test_android_relay_wire.py

The canonical Python relay generates every golden value. The test compiles and
runs the real Java sources on the host JVM; it does not build an APK or use
Graph, OAuth, Android storage, a database, credentials, or the network.
"""

from __future__ import annotations

import base64
import copy
from contextlib import contextmanager
from dataclasses import replace
import gc
import hashlib
import hmac
import json
import os
from pathlib import Path
import random
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import onedrive_relay as relay  # noqa: E402

RELAY = ROOT / "android" / "src" / "com" / "namastebuddha" / "app" / "core" / "relay"
CORE = RELAY.parent
HARNESS = ROOT / "ops" / "AndroidRelayWireTest.java"
JDK = Path(os.environ.get("ANDROID_JDK_HOME", str(ROOT / "apk" / "devtools" / "jdk17" / "jdk-17.0.21+9")))
NOW = 1_800_000_000
DEVICE_SECRET = bytes(range(32))
OTHER_DEVICE_SECRET = bytes(range(32, 64))
SERVER_SECRET = bytes(range(64, 96))
OTHER_SERVER_SECRET = bytes(range(96, 128))
DELTA_SECRET = bytes(range(128, 160))
OTHER_DELTA_SECRET = bytes(range(160, 192))
DOMAINS = {
    "envelope": b"onedrive-relay/envelope/v1\0",
    "journal": b"onedrive-relay/journal/v1\0",
    "acknowledgement": b"onedrive-relay/acknowledgement/v1\0",
    "delta": b"onedrive-relay/delta/v1\0",
}
SAMPLES = {
    "student": {
        "admission_no": "ADM-001", "name": "Test Student",
        "admission_date": "2026-11-17", "phone": "9800000000",
    },
    "enrollment": {
        "student_id": 1, "course_id": 2, "start_date": "2026-11-18", "fee": "10000.00",
    },
    "payment": {
        "student_id": 1, "amount": "1000.00", "date": "2026-11-17", "method": "Cash",
    },
    "billing": {
        "invoice_no": "INV-001", "student_id": 1, "amount": "10000.00",
        "date": "2026-11-17", "tax": "130.00",
    },
}
ERROR = {"ok": False}


def b64(value: bytes) -> str:
    return base64.b64encode(value).decode("ascii")


def make_envelope(*, user_id="erp-user-1", secret=DEVICE_SECRET):
    permissions = tuple(relay.EntityPermission(entity, "create") for entity, _ in sorted(relay.ALLOWLIST))
    envelope = relay.DeviceEnvelope(
        device_id="device-1", user_id=user_id, issued_at=NOW - 60, expires_at=NOW + 3600,
        key_id="key-1", permissions=permissions, revoked=False, revocation_version=0,
    )
    return relay.sign_envelope(envelope, secret)


def make_entry(entity="payment", *, entry_id="entry-1", idempotency_key="idem-1", base_revision=None,
               payload=None):
    return relay.JournalEntry(
        entry_id=entry_id, entity=entity, operation="create",
        payload=copy.deepcopy(SAMPLES[entity] if payload is None else payload),
        idempotency_key=idempotency_key, base_revision=base_revision,
    )


def make_journal(envelope=None, entries=None, *, secret=DEVICE_SECRET):
    envelope = envelope or make_envelope()
    entries = entries if entries is not None else [make_entry()]
    journal = relay.build_journal(
        envelope, "journal-1", 1, relay.utc_timestamp(NOW - 1), entries,
    )
    return relay.sign_journal(journal, secret)


def make_ack(*, keyed=False, status="applied", secret=SERVER_SECRET):
    values = dict(
        device_id="device-1", journal_id="journal-1", sequence=1, entry_id="entry-1",
        server_entry_id=relay.content_id({"server": 1}), status=status,
        timestamp=relay.utc_timestamp(NOW), result_reference="applied:sha256:" + "a" * 64,
        request_id=relay.content_id({"request": 1}),
    )
    if keyed:
        values["ack_key_id"] = "ack-key-1"
        values["reason_code"] = "idempotency_replay"
        values["reason_detail"] = "Already applied"
    ack = relay.Acknowledgement(**values)
    signature = relay._hmac(secret, DOMAINS["acknowledgement"], ack._signed_dict(),
                            max_bytes=relay.MAX_ENVELOPE_BYTES)
    return replace(ack, signature=signature)


def make_delta(*, baseline=True, secret=DELTA_SECRET):
    if baseline:
        changes = (
            relay.RelayDeltaChange(None, "student", 1, "snapshot", {
                "id": 1, "name": "Snapshot \U0001d11e", "score": 1e-7,
                "nested": {"z": -0.0, "a": True},
            }),
            relay.RelayDeltaChange(None, "payment", 2, "snapshot", {
                "id": 2, "amount": "10.00", "note": "Nepal \u0928\u0947\u092a\u093e\u0932\u0940",
            }),
        )
    else:
        changes = (
            relay.RelayDeltaChange(1, "enrollment", 3, "create", {"id": 3, "course_id": 2}),
            relay.RelayDeltaChange(2, "student", 1, "update", {"id": 1, "name": "Updated"}),
            relay.RelayDeltaChange(3, "billing", 4, "delete"),
        )
    batch = relay.DeviceDeltaBatch(
        device_id="device-1", user_id=7, ack_key_id="ack-key-1", issued_at=NOW - 60,
        expires_at=NOW + 3600, baseline=baseline, baseline_complete=True,
        from_revision=0, to_revision=9 if baseline else 3, changes=changes,
        timestamp=relay.utc_timestamp(NOW),
    )
    return relay.sign_delta_batch(batch, secret)


def expected_error(call):
    try:
        call()
    except relay.RelayError:
        return ERROR
    raise AssertionError("Canonical Python relay accepted an invalid test vector")


def signature_valid(model, secret, domain, max_bytes):
    signature = model.signature
    return bool(signature) and hmac.compare_digest(
        signature, relay._hmac(secret, domain, model._signed_dict(), max_bytes=max_bytes),
    )


def expected_envelope(raw, secret=DEVICE_SECRET):
    model = relay.DeviceEnvelope.from_mapping(raw)
    signature = relay._hmac(secret, DOMAINS["envelope"], model._signed_dict(),
                            max_bytes=relay.MAX_ENVELOPE_BYTES)
    return {
        "ok": True, "wire": model.to_dict(), "content_id": model.content_id,
        "signature": signature,
        "valid": signature_valid(model, secret, DOMAINS["envelope"], relay.MAX_ENVELOPE_BYTES),
    }


def expected_journal(raw, envelope_raw, secret=DEVICE_SECRET):
    model = relay.Journal.from_mapping(raw)
    envelope = relay.DeviceEnvelope.from_mapping(envelope_raw)
    signature = relay._hmac(secret, DOMAINS["journal"], model._signed_dict(),
                            max_bytes=relay.MAX_MESSAGE_BYTES)
    bound = model.device_id == envelope.device_id and model.envelope_id == envelope.content_id
    return {
        "ok": True, "wire": model.to_dict(), "content_id": model.content_id,
        "signature": signature,
        "valid": bound and signature_valid(model, secret, DOMAINS["journal"], relay.MAX_MESSAGE_BYTES),
    }


def expected_ack(raw, secret=SERVER_SECRET):
    model = relay.Acknowledgement.from_mapping(raw)
    signature = relay._hmac(secret, DOMAINS["acknowledgement"], model._signed_dict(),
                            max_bytes=relay.MAX_ENVELOPE_BYTES)
    return {
        "ok": True, "wire": model.to_dict(), "signature": signature,
        "valid": signature_valid(model, secret, DOMAINS["acknowledgement"], relay.MAX_ENVELOPE_BYTES),
    }


def expected_delta(raw, secret=DELTA_SECRET):
    model = relay.DeviceDeltaBatch.from_mapping(raw)
    signature = relay._hmac(secret, DOMAINS["delta"], model._signed_dict(),
                            max_bytes=relay.MAX_MESSAGE_BYTES)
    return {
        "ok": True, "wire": model.to_dict(), "content_id": model.content_id,
        "signature": signature,
        "valid": signature_valid(model, secret, DOMAINS["delta"], relay.MAX_MESSAGE_BYTES),
    }


@contextmanager
def temporary_directory(prefix):
    temp = Path(tempfile.mkdtemp(prefix=prefix))
    try:
        yield temp
    finally:
        gc.collect()
        for attempt in range(10):
            try:
                shutil.rmtree(temp)
                break
            except PermissionError:
                if attempt == 9:
                    raise
                time.sleep(0.05)


def standalone_java_sources():
    relay_sources = sorted(
        source for source in RELAY.glob("*.java")
        if not source.name.endswith("HostTest.java")
    )
    # RelayJournalFactory and RelaySyncEngine use the pure-JVM queue core.
    core_sources = [CORE / name for name in (
        "Clock.java", "JsonValues.java", "NativeRequest.java", "QueuedMutation.java", "ServerBase.java",
    )]
    return relay_sources + core_sources


class AndroidRelayWireTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = temporary_directory("nb-android-relay-")
        cls.directory = cls.temporary.__enter__()
        cls.classes = cls.directory / "classes"
        cls.classes.mkdir()
        sources = standalone_java_sources()
        if len(sources) < 19:
            raise AssertionError(f"Expected complete host relay source set, found {len(sources)} files")
        cls.compile_command = [
            str(JDK / "bin" / ("javac.exe" if os.name == "nt" else "javac")),
            "--release", "8", "-encoding", "UTF-8", "-d", str(cls.classes),
        ] + [str(source) for source in sources] + [str(HARNESS)]
        compiled = subprocess.run(
            cls.compile_command, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", timeout=180,
        )
        if compiled.returncode != 0:
            cls.temporary.__exit__(None, None, None)
            raise AssertionError(compiled.stdout)
        if compiled.stdout.strip():
            print(compiled.stdout.strip())
        print(f"PASS Java 8 compile: {len(sources)} host relay/core sources plus host harness")

    @classmethod
    def tearDownClass(cls):
        cls.temporary.__exit__(None, None, None)

    def run_vectors(self, vectors):
        lines = []
        for _name, command, _expected in vectors:
            raw = json.dumps(command, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            lines.append(b64(raw))
        java = str(JDK / "bin" / ("java.exe" if os.name == "nt" else "java"))
        result = subprocess.run(
            [java, "-cp", str(self.classes), "com.namastebuddha.app.core.relay.AndroidRelayWireTest"], cwd=ROOT,
            input="\n".join(lines) + "\n", stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", timeout=180,
        )
        self.assertEqual(0, result.returncode, result.stdout)
        output = result.stdout.splitlines()
        self.assertEqual(len(vectors), len(output), result.stdout)
        for (name, _command, expected), line in zip(vectors, output):
            actual = json.loads(base64.b64decode(line).decode("utf-8"))
            if expected.get("ok") is False:
                self.assertIs(actual.get("ok"), False, name)
                self.assertIsInstance(actual.get("code"), str, name)
            else:
                self.assertEqual(expected, actual, name)

    def test_canonical_json_sha256_hmac_and_encoding_golden_vectors(self):
        vectors = []
        values = [
            {"z": 1, "a": {"unicode": "Nepal", "flag": True}},
            {"text": "\"\\/\b\f\n\r\t\x00\x1f\x7f\u2028\u2029", "music": "\U0001d11e"},
            {"\ue000": "bmp", "\U00010000": "supplementary", "a": 1},
            [0, -1, 2**63, -(2**63) - 1, 2**200, -(2**200)],
        ]
        for index, value in enumerate(values):
            vectors.append((f"canonical-{index}", {"op": "canonical", "value": value},
                            {"ok": True, "value": relay.canonical_json(value)}))
        float_values = [
            0.0, -0.0, 1.0, -1.0, 1e-4, 1e-5, 1e15, 1e16, 1e20, 1e-7,
            1.2345678901234567, 1.2345678901234568, 1e23, 5e-324,
            float.fromhex("0x1.0000000000000p-1022"), float.fromhex("0x1.fffffffffffffp+1023"),
        ]
        for index, value in enumerate(float_values):
            vectors.append((f"known-double-{index}", {"op": "canonical", "value": value},
                            {"ok": True, "value": relay.canonical_json(value)}))
        nested = "leaf"
        for _ in range(relay.MAX_JSON_DEPTH):
            nested = {"n": nested}
        vectors.append(("depth-8", {"op": "depth", "levels": relay.MAX_JSON_DEPTH},
                        {"ok": True, "value": relay.canonical_json(nested)}))
        randomizer = random.Random(0x4F4E454452495645)
        for index in range(256):
            value = struct.unpack(">d", randomizer.getrandbits(64).to_bytes(8, "big"))[0]
            if value != value or value in (float("inf"), float("-inf")):
                continue
            vectors.append((f"random-double-{index}", {"op": "canonical", "value": value},
                            {"ok": True, "value": relay.canonical_json(value)}))
        sample = {"b": 2, "a": [1, "x", False, None]}
        vectors.append(("content-id", {"op": "content_id", "value": sample},
                        {"ok": True, "value": relay.content_id(sample)}))
        for name, domain in DOMAINS.items():
            value = {"domain": name, "z": 1, "a": "\u0928\u0947\u092a\u093e\u0932\u0940"}
            vectors.append((f"hmac-{name}", {
                "op": "hmac", "secret_base64": b64(DEVICE_SECRET), "domain": domain.decode("ascii"),
                "value": value,
            }, {"ok": True, "value": relay._hmac(DEVICE_SECRET, domain, value)}))
        raw_hash = bytes(range(256))
        vectors.append(("sha256", {"op": "sha256", "raw_base64": b64(raw_hash)},
                        {"ok": True, "value": hashlib.sha256(raw_hash).hexdigest()}))
        for index, raw in enumerate((b"", b"f", b"fo", b"foo", b"foob", b"fooba", b"foobar", raw_hash)):
            encoded = base64.b64encode(raw).decode("ascii")
            vectors.append((f"base64-{index}", {"op": "base64", "value": encoded},
                            {"ok": True, "value": encoded}))
            vectors.append((f"hex-{index}", {"op": "hex", "value": raw.hex()},
                            {"ok": True, "value": encoded}))
        self.run_vectors(vectors)
        print(f"PASS canonical/crypto golden vectors: {len(vectors)}")

    def test_strict_parser_and_canonical_rejections(self):
        vectors = []
        valid_raw = [
            b'{"z":1,"a":[true,null,-0.0,1e-7]}',
            b' \n { "slash":"\\/", "pair":"\\ud834\\udd1e" } \t',
            b'[9007199254740993,1.2345678901234567,1e-999]',
        ]
        for index, raw in enumerate(valid_raw):
            parsed = relay.parse_json(raw)
            vectors.append((f"parse-valid-{index}", {
                "op": "parse", "raw_base64": b64(raw),
            }, {"ok": True, "value": parsed, "canonical": relay.canonical_json(parsed)}))
        invalid_raw = [
            b'{"x":NaN}', b'{"x":Infinity}', b'{"x":-Infinity}', b'{"x":1e999}',
            b'{"x":1,"x":2}', b'{"x":{"y":1,"y":2}}', b'{"x":01}', b'{"x":1.}',
            b'{"x":1e}', b'{"x":"\\ud800"}', b'"\xff"', b'{} trailing', b'',
        ]
        for index, raw in enumerate(invalid_raw):
            expected = expected_error(lambda raw=raw: relay.canonical_json(relay.parse_json(raw)))
            vectors.append((f"parse-invalid-{index}", {
                "op": "parse", "raw_base64": b64(raw),
            }, expected))
        too_deep = "leaf"
        for _ in range(relay.MAX_JSON_DEPTH + 1):
            too_deep = {"n": too_deep}
        vectors.extend([
            ("depth", {"op": "depth", "levels": relay.MAX_JSON_DEPTH + 1}, ERROR),
            ("max-bytes", {"op": "canonical", "value": "abcdef", "max_bytes": 5}, ERROR),
            ("zero-max", {"op": "canonical", "value": {}, "max_bytes": 0}, ERROR),
            ("nonfinite-nan", {"op": "nonfinite", "kind": "nan"}, ERROR),
            ("nonfinite-inf", {"op": "nonfinite", "kind": "inf"}, ERROR),
            ("nonfinite-neg-inf", {"op": "nonfinite", "kind": "-inf"}, ERROR),
            ("unsupported-key", {"op": "unsupported"}, ERROR),
            ("bad-base64", {"op": "base64", "value": "AA=A"}, ERROR),
            ("bad-hex", {"op": "hex", "value": "xyz"}, ERROR),
            ("short-secret", {"op": "hmac", "secret_base64": b64(b"short"),
                              "domain": DOMAINS["envelope"].decode("ascii"), "value": {}},
             expected_error(lambda: relay.sign_envelope(make_envelope(), b"short"))),
        ])
        self.run_vectors(vectors)
        print(f"PASS strict parser/rejection vectors: {len(vectors)}")

    def test_payload_entry_and_immutability_vectors(self):
        vectors = []
        for entity, payload in SAMPLES.items():
            validated = relay.validate_payload(entity, payload)
            vectors.append((f"payload-{entity}", {
                "op": "payload", "entity": entity, "payload": payload,
            }, {"ok": True, "value": relay.canonical_json(validated)}))
            entry = make_entry(entity)
            vectors.append((f"entry-{entity}", {"op": "entry", "raw": entry.to_dict()}, {
                "ok": True, "wire": entry.to_dict(), "payload_id": entry.payload_id,
                "request_id": entry.request_id,
            }))
        for revision in (None, 0, 3):
            entry = make_entry(base_revision=revision)
            vectors.append((f"entry-revision-{revision}", {"op": "entry", "raw": entry.to_dict()}, {
                "ok": True, "wire": entry.to_map() if hasattr(entry, "to_map") else entry.to_dict(),
                "payload_id": entry.payload_id, "request_id": entry.request_id,
            }))
        edge_student = {
            "admission_no": "A" * 64, "name": "\U0001d11e" * 200,
            "admission_date": "2024-02-29", "father_name": "Father", "phone": "1" * 32,
            "email": "e" * 254, "address": "a" * 500, "license_category": "l" * 64,
        }
        vectors.append(("payload-text-boundaries", {
            "op": "payload", "entity": "student", "payload": edge_student,
        }, {"ok": True, "value": relay.canonical_json(relay.validate_payload("student", edge_student))}))
        envelope = make_envelope()
        entry = make_entry()
        change = relay.RelayDeltaChange(1, "student", 1, "update", {
            "id": 1, "name": "Original", "nested": {"value": 1},
        })
        vectors.append(("immutable", {
            "op": "immutable", "entry": entry.to_dict(), "envelope": envelope.to_dict(),
            "delta_change": change.to_dict(),
        }, {"ok": True, "entry_source_detached": True, "entry_payload_locked": True,
            "entry_copy_detached": True, "permissions_locked": True, "envelope_copy_detached": True,
            "delta_row_locked": True, "delta_copy_detached": True}))
        self.run_vectors(vectors)
        print(f"PASS payload/entry/immutability vectors: {len(vectors)}")

    def test_unsafe_payloads_and_schema_bounds(self):
        vectors = []

        def reject_payload(name, entity, payload):
            vectors.append((name, {"op": "payload", "entity": entity, "payload": payload},
                            expected_error(lambda: relay.validate_payload(entity, payload))))

        for index, amount in enumerate((1.0, "NaN", "Infinity", "-1.00", "1e3", "1000.001",
                                        "1000000000000.00", "0.00")):
            payload = copy.deepcopy(SAMPLES["payment"])
            payload["amount"] = amount
            reject_payload(f"unsafe-amount-{index}", "payment", payload)
        for index, student_id in enumerate((True, 0, -1, 2**63, "1")):
            payload = copy.deepcopy(SAMPLES["payment"])
            payload["student_id"] = student_id
            reject_payload(f"unsafe-id-{index}", "payment", payload)
        sql = copy.deepcopy(SAMPLES["payment"])
        sql["sql"] = "DROP TABLE payments"
        reject_payload("sql-field", "payment", sql)
        nested = copy.deepcopy(SAMPLES["payment"])
        nested["metadata"] = {"arbitrary": "value"}
        reject_payload("nested-field", "payment", nested)
        for index, name in enumerate(("x" * 201, " leading", "trailing ", "line\nbreak", "\U0001d11e" * 201)):
            payload = copy.deepcopy(SAMPLES["student"])
            payload["name"] = name
            reject_payload(f"unsafe-text-{index}", "student", payload)
        for index, date in enumerate(("2026-02-30", "2023-02-29", "0000-01-01", "2026-13-01", "2026-1-01")):
            payload = copy.deepcopy(SAMPLES["student"])
            payload["admission_date"] = date
            reject_payload(f"unsafe-date-{index}", "student", payload)
        reject_payload("unknown-entity", "students", SAMPLES["student"])
        reject_payload("nonfinite-wire", "payment", '{"student_id":1,"amount":NaN,"date":"2026-11-17"}')
        reject_payload("overflow-wire", "payment", '{"student_id":1,"amount":1e999,"date":"2026-11-17"}')
        reject_payload("duplicate-wire", "payment", '{"student_id":1,"student_id":2,"amount":"1.00","date":"2026-11-17"}')
        reject_payload("oversize-wire", "student", " " * (relay.MAX_PAYLOAD_BYTES + 1))

        entry = make_entry().to_dict()
        for index, operation in enumerate(("update", "delete", "CREATE")):
            raw = copy.deepcopy(entry)
            raw["operation"] = operation
            vectors.append((f"unsafe-operation-{index}", {"op": "entry", "raw": raw},
                            expected_error(lambda raw=raw: relay.JournalEntry.from_mapping(raw))))
        for index, revision in enumerate((-1, relay.MAX_DATABASE_ID + 1, True, 1.0)):
            raw = copy.deepcopy(entry)
            raw["base_revision"] = revision
            vectors.append((f"unsafe-revision-{index}", {"op": "entry", "raw": raw},
                            expected_error(lambda raw=raw: relay.JournalEntry.from_mapping(raw))))
        raw = copy.deepcopy(entry)
        raw["unexpected"] = 1
        vectors.append(("unknown-entry-field", {"op": "entry", "raw": raw},
                        expected_error(lambda: relay.JournalEntry.from_mapping(raw))))

        entries = [make_entry(entry_id=f"entry-{index}", idempotency_key=f"idem-{index}")
                   for index in range(relay.MAX_JOURNAL_ENTRIES)]
        journal = make_journal(entries=entries)
        vectors.append(("journal-100", {
            "op": "journal", "raw": journal.to_dict(), "envelope": make_envelope().to_dict(),
            "secret_base64": b64(DEVICE_SECRET),
        }, expected_journal(journal.to_dict(), make_envelope().to_dict())))
        too_many = journal.to_dict()
        extra = make_entry(entry_id="entry-extra", idempotency_key="idem-extra").to_dict()
        too_many["entries"].append(extra)
        too_many["entries_digest"] = relay.content_id(too_many["entries"])
        vectors.append(("journal-101", {
            "op": "journal", "raw": too_many, "envelope": make_envelope().to_dict(),
            "secret_base64": b64(DEVICE_SECRET),
        }, expected_error(lambda: relay.Journal.from_mapping(too_many))))

        changes = [relay.RelayDeltaChange(index, "student", index, "update", {"id": index})
                   for index in range(1, relay.MAX_DELTA_CHANGES + 1)]
        batch = relay.DeviceDeltaBatch(
            "device-1", "1", "ack-key-1", NOW - 60, NOW + 60, False, True, 0,
            relay.MAX_DELTA_CHANGES, changes, relay.utc_timestamp(NOW),
        )
        batch = relay.sign_delta_batch(batch, DELTA_SECRET)
        vectors.append(("delta-100", {
            "op": "delta", "raw": batch.to_dict(), "secret_base64": b64(DELTA_SECRET),
        }, expected_delta(batch.to_dict())))
        too_many_delta = batch.to_dict()
        too_many_delta["changes"].append(relay.RelayDeltaChange(
            101, "student", 101, "update", {"id": 101}).to_dict())
        vectors.append(("delta-101", {
            "op": "delta", "raw": too_many_delta, "secret_base64": b64(DELTA_SECRET),
        }, expected_error(lambda: relay.DeviceDeltaBatch.from_mapping(too_many_delta))))
        self.run_vectors(vectors)
        print(f"PASS unsafe payload/boundary vectors: {len(vectors)}")

    def test_envelope_journal_ack_delta_signatures_and_tampering(self):
        vectors = []
        envelope = make_envelope()
        envelope_raw = envelope.to_dict()
        vectors.append(("envelope-valid", {
            "op": "envelope", "raw": envelope_raw, "secret_base64": b64(DEVICE_SECRET),
        }, expected_envelope(envelope_raw)))
        integer_user = make_envelope(user_id=7).to_dict()
        vectors.append(("envelope-integer-user", {
            "op": "envelope", "raw": integer_user, "secret_base64": b64(DEVICE_SECRET),
        }, expected_envelope(integer_user)))
        unsigned = copy.deepcopy(envelope_raw)
        unsigned.pop("signature")
        vectors.append(("envelope-unsigned", {
            "op": "envelope", "raw": unsigned, "secret_base64": b64(DEVICE_SECRET),
        }, expected_envelope(unsigned)))
        for index, (field, value) in enumerate((
            ("user_id", "other-user"), ("expires_at", NOW + 7200),
            ("revocation_version", 1), ("permissions", [{"entity": "student", "operation": "create"}]),
            ("signature", "0" * 64),
        )):
            raw = copy.deepcopy(envelope_raw)
            raw[field] = value
            vectors.append((f"envelope-tamper-{index}", {
                "op": "envelope", "raw": raw, "secret_base64": b64(DEVICE_SECRET),
            }, expected_envelope(raw)))
        vectors.append(("envelope-wrong-key", {
            "op": "envelope", "raw": envelope_raw, "secret_base64": b64(OTHER_DEVICE_SECRET),
        }, expected_envelope(envelope_raw, OTHER_DEVICE_SECRET)))
        for index, mutate in enumerate((
            lambda raw: raw.update(secret="not-allowed"),
            lambda raw: raw.pop("expires_at"),
            lambda raw: raw.update(schema_version=2),
            lambda raw: raw.update(schema_version=True),
            lambda raw: raw["permissions"].append(copy.deepcopy(raw["permissions"][0])),
        )):
            raw = copy.deepcopy(envelope_raw)
            mutate(raw)
            vectors.append((f"envelope-invalid-{index}", {
                "op": "envelope", "raw": raw, "secret_base64": b64(DEVICE_SECRET),
            }, expected_error(lambda raw=raw: relay.DeviceEnvelope.from_mapping(raw))))

        journal = make_journal()
        journal_raw = journal.to_dict()
        vectors.append(("journal-valid", {
            "op": "journal", "raw": journal_raw, "envelope": envelope_raw,
            "secret_base64": b64(DEVICE_SECRET),
        }, expected_journal(journal_raw, envelope_raw)))
        tampered = copy.deepcopy(journal_raw)
        tampered["entries"][0]["payload"]["amount"] = "2000.00"
        vectors.append(("journal-digest-tamper", {
            "op": "journal", "raw": copy.deepcopy(tampered), "envelope": envelope_raw,
            "secret_base64": b64(DEVICE_SECRET),
        }, expected_error(lambda: relay.Journal.from_mapping(tampered))))
        tampered["entries_digest"] = relay.content_id(tampered["entries"])
        vectors.append(("journal-resigned-digest-without-key", {
            "op": "journal", "raw": tampered, "envelope": envelope_raw,
            "secret_base64": b64(DEVICE_SECRET),
        }, expected_journal(tampered, envelope_raw)))
        wrong_binding = copy.deepcopy(journal_raw)
        wrong_binding["device_id"] = "device-2"
        vectors.append(("journal-binding-tamper", {
            "op": "journal", "raw": wrong_binding, "envelope": envelope_raw,
            "secret_base64": b64(DEVICE_SECRET),
        }, expected_journal(wrong_binding, envelope_raw)))
        vectors.append(("journal-wrong-key", {
            "op": "journal", "raw": journal_raw, "envelope": envelope_raw,
            "secret_base64": b64(OTHER_DEVICE_SECRET),
        }, expected_journal(journal_raw, envelope_raw, OTHER_DEVICE_SECRET)))

        for keyed in (False, True):
            ack = make_ack(keyed=keyed)
            raw = ack.to_dict()
            vectors.append((f"ack-valid-{keyed}", {
                "op": "ack", "raw": raw, "secret_base64": b64(SERVER_SECRET),
            }, expected_ack(raw)))
            tampered = copy.deepcopy(raw)
            tampered["status"] = "duplicate"
            vectors.append((f"ack-tamper-{keyed}", {
                "op": "ack", "raw": tampered, "secret_base64": b64(SERVER_SECRET),
            }, expected_ack(tampered)))
            vectors.append((f"ack-wrong-key-{keyed}", {
                "op": "ack", "raw": raw, "secret_base64": b64(OTHER_SERVER_SECRET),
            }, expected_ack(raw, OTHER_SERVER_SECRET)))
        keyed_raw = make_ack(keyed=True).to_dict()
        legacy_form = copy.deepcopy(keyed_raw)
        legacy_form.pop("ack_key_id")
        vectors.append(("ack-key-removed", {
            "op": "ack", "raw": legacy_form, "secret_base64": b64(SERVER_SECRET),
        }, expected_ack(legacy_form)))
        for index, status in enumerate(sorted(relay.ACK_STATUSES)):
            raw = make_ack(status=status).to_dict()
            vectors.append((f"ack-status-{index}", {
                "op": "ack", "raw": raw, "secret_base64": b64(SERVER_SECRET),
            }, expected_ack(raw)))

        for baseline in (False, True):
            batch = make_delta(baseline=baseline)
            raw = batch.to_dict()
            vectors.append((f"delta-valid-{baseline}", {
                "op": "delta", "raw": raw, "secret_base64": b64(DELTA_SECRET),
            }, expected_delta(raw)))
            tampered = copy.deepcopy(raw)
            if baseline:
                tampered["changes"][0]["row"]["name"] = "Tampered"
            else:
                tampered["changes"][1]["row"]["name"] = "Tampered"
            vectors.append((f"delta-tamper-{baseline}", {
                "op": "delta", "raw": tampered, "secret_base64": b64(DELTA_SECRET),
            }, expected_delta(tampered)))
            vectors.append((f"delta-wrong-key-{baseline}", {
                "op": "delta", "raw": raw, "secret_base64": b64(OTHER_DELTA_SECRET),
            }, expected_delta(raw, OTHER_DELTA_SECRET)))
        self.run_vectors(vectors)
        print(f"PASS signed model/tamper vectors: {len(vectors)}")

    def test_delta_validation_and_wire_shape_rejections(self):
        vectors = []
        baseline = make_delta().to_dict()
        ordered = make_delta(baseline=False).to_dict()

        def reject_delta(name, raw):
            vectors.append((name, {"op": "delta", "raw": raw, "secret_base64": b64(DELTA_SECRET)},
                            expected_error(lambda: relay.DeviceDeltaBatch.from_mapping(raw))))

        raw = copy.deepcopy(baseline)
        raw["changes"][0]["operation"] = "update"
        raw["changes"][0]["revision"] = 1
        reject_delta("baseline-update", raw)
        raw = copy.deepcopy(ordered)
        raw["changes"][0]["operation"] = "snapshot"
        raw["changes"][0]["revision"] = None
        reject_delta("ordered-snapshot", raw)
        raw = copy.deepcopy(ordered)
        raw["changes"][1]["revision"] = 1
        reject_delta("duplicate-revision", raw)
        raw = copy.deepcopy(ordered)
        raw["changes"][0]["revision"] = 0
        reject_delta("revision-at-from-cursor", raw)
        raw = copy.deepcopy(ordered)
        raw["changes"][0]["revision"] = 4
        reject_delta("revision-past-to-cursor", raw)
        raw = copy.deepcopy(ordered)
        raw["changes"][2]["row"] = {"id": 4}
        reject_delta("delete-with-row", raw)
        raw = copy.deepcopy(baseline)
        raw["changes"][0]["revision"] = 1
        reject_delta("snapshot-with-revision", raw)
        raw = copy.deepcopy(baseline)
        raw["changes"][0]["row"]["id"] = 2
        reject_delta("row-id-mismatch", raw)
        raw = copy.deepcopy(baseline)
        raw["from_revision"] = 1
        reject_delta("baseline-nonzero-cursor", raw)
        raw = copy.deepcopy(ordered)
        raw["to_revision"] = raw["from_revision"]
        reject_delta("ordered-no-advance", raw)
        raw = copy.deepcopy(baseline)
        raw["user_id"] = True
        reject_delta("delta-bool-user", raw)
        raw = copy.deepcopy(baseline)
        raw["timestamp"] = "2026-02-30T00:00:00Z"
        reject_delta("delta-invalid-timestamp", raw)
        raw = copy.deepcopy(baseline)
        raw["signature"] = "A" * 64
        reject_delta("delta-uppercase-signature", raw)
        raw = copy.deepcopy(baseline)
        raw["unknown"] = 1
        reject_delta("delta-unknown-field", raw)
        self.run_vectors(vectors)
        print(f"PASS delta/schema rejection vectors: {len(vectors)}")

    def test_sources_are_host_portable_and_complete(self):
        for source in RELAY.glob("*.java"):
            text = source.read_text(encoding="utf-8-sig")
            self.assertNotRegex(text, r"(?m)^\s*import\s+android\.", source.name)
            self.assertNotIn("org.json", text, source.name)
            self.assertNotIn("TODO", text, source.name)
            self.assertNotIn("FIXME", text, source.name)
        self.assertIn("onedrive-relay/acknowledgement/v1\\0",
                      (RELAY / "RelayCrypto.java").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
