"""Offline fake-Graph and in-memory tests for the OneDrive relay transport."""
from __future__ import annotations

import contextlib
import io
import json
import logging
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import requests  # noqa: E402
import onedrive_relay as relay  # noqa: E402
from onedrive_relay_store import SQLiteRelayServer  # noqa: E402
from onedrive_relay_transport import (  # noqa: E402
    ACK_FOLDER,
    INBOX_FOLDER,
    MAX_FILE_BYTES,
    RELAY_ROOT,
    MemoryRelayTransport,
    GraphRelayTransport,
    LaptopRelayTransport,
    MobileRelayClient,
    RelayNameConflict,
    RelayPathError,
    RelaySizeError,
    RelayTransportError,
    WorkerBusy,
    acknowledgement_path,
    decode_journal_wrapper,
    encode_journal_wrapper,
    encode_receipt,
    inbox_path,
)
from onedrive_sync import (  # noqa: E402
    GRAPH,
    GraphRequestError,
    OneDriveClient,
)

NOW = 1_800_000_000
DEVICE_SECRET = b"fake-device-secret-for-transport-tests-32"
OTHER_DEVICE_SECRET = b"other-fake-device-secret-for-tests-only-32"
SERVER_SECRET = b"fake-server-secret-for-transport-tests-only-32"
OTHER_SERVER_SECRET = b"other-fake-server-secret-for-tests-only-32"
ACCESS_TOKEN = "fake-access-token-never-log-this"
UPLOAD_SECRET = "fake-upload-url-secret-never-log-this"
PRIVATE_NAME = "Private Student Payload Marker"
PAYMENT = {
    "student_id": 1,
    "amount": "1000.00",
    "date": "2026-11-17",
    "method": "Cash",
}


class SimulatedCrash(BaseException):
    pass


class RecordingSink:
    def __init__(self):
        self.records = []

    def __call__(self, entry, envelope, connection):
        self.records.append((entry.entry_id, entry.request_id))
        return "applied:" + relay.content_id({
            "entry_id": entry.entry_id,
            "request_id": entry.request_id,
        })


class FakeClock:
    def __init__(self, value=NOW):
        self.value = value

    def __call__(self):
        return self.value


class FakeResponse:
    def __init__(self, status_code=200, *, body=None, headers=None, chunks=None):
        self.status_code = status_code
        self._body = body
        self.headers = headers or {}
        self._chunks = chunks
        self.closed = False

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body

    def iter_content(self, chunk_size=64 * 1024):
        if self._chunks is not None:
            yield from self._chunks
        elif isinstance(self._body, bytes):
            yield self._body
        else:
            yield b""

    def close(self):
        self.closed = True


class FakeGraphClient:
    """Graph-shaped adapter over memory; no OAuth, token, or HTTP activity."""

    def __init__(self, memory):
        self.memory = memory
        self.folder_checks = []
        self.folder_creates = []

    def _get_folder_path(self, path):
        self.folder_checks.append(path)
        return path if path in self.memory._folders else None

    def _create_folder(self, parent, name):
        self.folder_creates.append((parent, name))
        self.memory._ensure_parents(f"{parent}/{name}".strip("/"))
        return name

    def upload_bytes(self, path, payload, *, max_bytes=MAX_FILE_BYTES,
                     allow_overwrite=False):
        if len(payload) > max_bytes:
            raise GraphRequestError("oversize", code="size_limit")
        try:
            return {
                "id": "fake-id",
                "name": path.rsplit("/", 1)[-1],
                "size": len(payload),
            } if self.memory.put_once(path, payload) else {}
        except RelayNameConflict:
            raise GraphRequestError("conflict", code="conflict") from None

    def download_bytes(self, path, *, max_bytes=MAX_FILE_BYTES):
        try:
            return self.memory.get_bounded(path, max_bytes=max_bytes)
        except RelaySizeError:
            raise GraphRequestError("oversize", code="size_limit") from None
        except RelayTransportError as exc:
            raise GraphRequestError("missing", code="not_found") from None

    def list_folder_page(self, path, cursor=None, *, page_size=100):
        page = self.memory.list_page(path, cursor, page_size=page_size)
        return tuple({
            "id": item.item_id,
            "name": item.name,
            "size": item.size,
            "is_folder": item.is_folder,
            "is_file": item.is_file,
        } for item in page.items), page.next_cursor


class FlakyDownloadTransport(MemoryRelayTransport):
    def __init__(self, *, failures=0, error_text="", **kwargs):
        super().__init__(**kwargs)
        self.failures = failures
        self.error_text = error_text
        self.download_calls = 0

    def get_bounded(self, path, *, max_bytes=MAX_FILE_BYTES):
        self.download_calls += 1
        if self.failures:
            self.failures -= 1
            raise RelayTransportError(self.error_text or "download unavailable",
                                      code="network_error")
        return super().get_bounded(path, max_bytes=max_bytes)


class CrashAfterAckTransport(MemoryRelayTransport):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.crash_on_ack = False

    def put_once(self, path, payload):
        result = super().put_once(path, payload)
        if self.crash_on_ack and path.startswith(ACK_FOLDER + "/"):
            raise SimulatedCrash("crash after remote ACK became durable")
        return result


class FlakyCursorTransport(MemoryRelayTransport):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.fail_next_cursor = False

    def list_page(self, path, cursor=None, *, page_size=50):
        if cursor is not None and self.fail_next_cursor:
            self.fail_next_cursor = False
            raise RelayTransportError("cursor expired", code="network_error")
        return super().list_page(path, cursor, page_size=page_size)


def bare_client():
    """Avoid OneDriveClient.__init__, which would touch token/config storage."""
    client = object.__new__(OneDriveClient)
    client._headers = lambda extra=None: {
        "Authorization": f"Bearer {ACCESS_TOKEN}",
        **(extra or {}),
    }
    return client


class RelayFixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="onedrive-relay-transport-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.clock = FakeClock()
        self.sink = RecordingSink()
        self.server = self.make_server()
        self.server.register_device("device-1", "erp-user-1")
        self.server.enroll_key("device-1", DEVICE_SECRET, key_id="key-1")
        self.memory = MemoryRelayTransport(page_size=2)
        self.mobile = MobileRelayClient(self.memory)

    def make_server(self, sink=None):
        return SQLiteRelayServer(
            self.root / "relay.sqlite3", SERVER_SECRET, sink or self.sink,
            clock=self.clock,
        )

    def envelope(self, *, device_id="device-1", key_id="key-1",
                 secret=DEVICE_SECRET):
        unsigned = relay.DeviceEnvelope(
            device_id=device_id,
            user_id="erp-user-1",
            issued_at=NOW - 60,
            expires_at=NOW + 3600,
            key_id=key_id,
            permissions=tuple(
                relay.EntityPermission(entity, operation)
                for entity, operation in sorted(relay.ALLOWLIST)
            ),
            revoked=False,
            revocation_version=0,
        )
        return relay.sign_envelope(unsigned, secret)

    def entry(self, *, entry_id="entry-1", idempotency_key="idem-1", amount="1000.00"):
        return relay.JournalEntry(
            entry_id=entry_id,
            entity="payment",
            operation="create",
            payload={"student_id": 1, "amount": amount,
                     "date": "2026-11-17", "method": "Cash"},
            idempotency_key=idempotency_key,
        )

    def journal(self, envelope, *, sequence=1, journal_id="journal-1",
                entry_id="entry-1", idempotency_key="idem-1", amount="1000.00",
                secret=DEVICE_SECRET):
        return relay.sign_journal(relay.build_journal(
            envelope, journal_id, sequence, relay.utc_timestamp(NOW - 1),
            [self.entry(entry_id=entry_id, idempotency_key=idempotency_key,
                        amount=amount)],
        ), secret)

    def worker(self, *, transport=None, data_dir=None, server=None, **kwargs):
        options = {"clock": self.clock, "page_size": 2, "max_list_pages": 30}
        options.update(kwargs)
        return LaptopRelayTransport(
            transport or self.memory, server or self.server,
            data_dir or (self.root / "worker"), **options,
        )

    def enqueue(self, sequence=1, journal_id="journal-1", **journal_kwargs):
        envelope = self.envelope()
        journal = self.journal(
            envelope, sequence=sequence, journal_id=journal_id, **journal_kwargs,
        )
        path = self.mobile.enqueue(envelope, journal)
        return envelope, journal, path


class CanonicalTransportTests(RelayFixture):
    def test_canonical_upload_download_apply_and_signed_ack_roundtrip(self):
        envelope, journal, path = self.enqueue()
        self.assertEqual(path, inbox_path("device-1", 1, "journal-1"))
        self.assertEqual(self.memory.stored_bytes(path), encode_journal_wrapper(envelope, journal))
        self.assertEqual(decode_journal_wrapper(self.memory.stored_bytes(path)),
                         (envelope, journal))

        worker = self.worker()
        result = worker.poll_once()
        self.assertEqual(result.errors, ())
        self.assertEqual(result.acknowledged, 1)
        self.assertEqual(len(self.sink.records), 1)
        expected_receipt = self.server.receipt("device-1", "journal-1")
        ack_path = acknowledgement_path("device-1", "journal-1")
        self.assertEqual(self.memory.stored_bytes(ack_path), encode_receipt(expected_receipt))
        self.assertEqual(
            self.mobile.fetch_receipt(envelope, journal, server_secret=SERVER_SECRET),
            expected_receipt,
        )
        self.assertEqual(
            self.mobile.fetch_acknowledgement(
                envelope, journal, "entry-1", server_secret=SERVER_SECRET,
            ),
            expected_receipt.acknowledgements[0],
        )
        self.assertEqual(worker.work_items()[0].state, "acked")
        self.assertFalse(hasattr(self.mobile, "server_secret"))

    def test_graph_adapter_uses_fixed_layout_and_bounded_helpers(self):
        client = FakeGraphClient(self.memory)
        transport = GraphRelayTransport(client)
        mobile = MobileRelayClient(transport)
        envelope = self.envelope()
        journal = self.journal(envelope)
        path = mobile.enqueue(envelope, journal)
        self.assertEqual(client.folder_checks[0], "Namaste Buddha ERP")
        self.assertIn(("", "Namaste Buddha ERP"), client.folder_creates)
        self.assertIn(("Namaste Buddha ERP", "DEVICE_RELAY"), client.folder_creates)
        self.assertIn(f"{RELAY_ROOT}/inbox", client.folder_checks)
        worker = self.worker(transport=transport, data_dir=self.root / "graph-worker")
        result = worker.poll_once()
        self.assertEqual(result.errors, ())
        self.assertEqual(result.acknowledged, 1)
        self.assertEqual(
            mobile.fetch_receipt(envelope, journal, server_secret=SERVER_SECRET),
            self.server.receipt("device-1", "journal-1"),
        )
        self.assertEqual(transport.get_bounded(path), encode_journal_wrapper(envelope, journal))

    def test_same_name_same_content_is_noop_and_different_content_is_refused(self):
        envelope, journal, path = self.enqueue()
        original = self.memory.stored_bytes(path)
        self.mobile.enqueue(envelope, journal)
        self.assertEqual(self.memory.stored_bytes(path), original)
        changed = self.journal(envelope, amount="2000.00")
        with self.assertRaises(RelayNameConflict):
            self.mobile.enqueue(envelope, changed)
        self.assertEqual(self.memory.stored_bytes(path), original)

    def test_acknowledgement_tamper_wrong_secret_and_binding_are_denied(self):
        envelope, journal, _ = self.enqueue()
        self.worker().poll_once()
        ack_path = acknowledgement_path("device-1", "journal-1")
        raw = self.memory.stored_bytes(ack_path)
        value = json.loads(raw)
        value["acknowledgements"][0]["status"] = "duplicate"
        tampered = relay.canonical_bytes(value)
        self.memory._files[ack_path] = tampered
        with self.assertRaises(relay.RelayAuthenticationError):
            self.mobile.fetch_receipt(envelope, journal, server_secret=SERVER_SECRET)
        self.memory._files[ack_path] = raw
        with self.assertRaises(relay.RelayAuthenticationError):
            self.mobile.fetch_receipt(envelope, journal, server_secret=OTHER_SERVER_SECRET)
        other = self.journal(envelope, sequence=2, journal_id="journal-2",
                             entry_id="entry-2", idempotency_key="idem-2")
        self.memory.put_once(acknowledgement_path("device-1", "journal-2"), raw)
        with self.assertRaises(relay.RelayIntegrityError):
            self.mobile.fetch_receipt(envelope, other, server_secret=SERVER_SECRET)

        other_receipt = self.server.receive(envelope, other)
        rebound = other_receipt.to_dict()
        rebound["journal_id"] = "journal-1"
        rebound["sequence"] = 1
        self.memory._files[ack_path] = relay.canonical_bytes(rebound)
        with self.assertRaises(relay.RelayIntegrityError) as caught:
            self.mobile.fetch_receipt(envelope, journal, server_secret=SERVER_SECRET)
        self.assertEqual(caught.exception.code, "receipt_binding_mismatch")

    def test_replay_after_completed_listing_does_not_reapply(self):
        self.enqueue()
        worker = self.worker()
        self.assertEqual(worker.poll_once().acknowledged, 1)
        first_ack = self.memory.stored_bytes(acknowledgement_path("device-1", "journal-1"))
        result = worker.poll_once()
        self.assertEqual(result.examined, 0)
        self.assertEqual(len(self.sink.records), 1)
        self.assertEqual(self.memory.stored_bytes(acknowledgement_path("device-1", "journal-1")),
                         first_ack)


class ValidationAndQuarantineTests(RelayFixture):
    def test_path_and_size_refusals_do_not_touch_remote_evidence(self):
        envelope = self.envelope()
        journal = self.journal(envelope)
        bad_paths = [
            "../x.json",
            "/Namaste Buddha ERP/DEVICE_RELAY/v1/inbox/device-1/00000000000000000001-journal-1.json",
            f"{INBOX_FOLDER}/../device-1/00000000000000000001-journal-1.json",
            f"{INBOX_FOLDER}/device-1/1-journal-1.json",
            f"{INBOX_FOLDER}/device-1/00000000000000000001-journal-1.json/extra",
            f"{INBOX_FOLDER}/device%2fother/00000000000000000001-journal-1.json",
        ]
        for path in bad_paths:
            with self.subTest(path=path), self.assertRaises(RelayPathError):
                self.memory.put_once(path, b"{}")
        for device_id in ("../device", "device/other", "device:other", ".", ".."):
            with self.subTest(device_id=device_id), self.assertRaises(RelayPathError):
                inbox_path(device_id, 1, "journal-1")
        path = inbox_path("device-1", 1, "journal-1")
        with self.assertRaises(RelaySizeError):
            self.memory.put_once(path, b"x" * (MAX_FILE_BYTES + 1))
        self.memory.put_once(path, b"{}")
        self.memory._files[path] = b"x" * (MAX_FILE_BYTES + 1)
        with self.assertRaises(RelaySizeError):
            self.memory.get_bounded(path)

    def test_malformed_wrapper_is_spooled_and_quarantined_without_apply(self):
        path = inbox_path("device-1", 1, "journal-1")
        malformed = b'{"schema_version":1,"envelope":'
        self.memory.put_once(path, malformed)
        worker = self.worker()
        result = worker.poll_once()
        self.assertEqual(len(self.sink.records), 0)
        self.assertIsNone(self.server.journal_state("device-1", "journal-1"))
        item = worker.work_items()[0]
        self.assertEqual(item.state, "quarantined")
        self.assertEqual(item.last_error_code, "validation_error")
        self.assertEqual(self.memory.stored_bytes(path), malformed)
        with contextlib.closing(sqlite3.connect(worker.database_path)) as connection:
            self.assertEqual(connection.execute(
                "SELECT raw FROM relay_transport_work WHERE remote_path=?", (path,),
            ).fetchone()[0], malformed)
        self.assertIn("validation_error", result.errors)

    def test_noncanonical_unknown_wrapper_and_path_mismatch_are_quarantined(self):
        envelope = self.envelope()
        journal = self.journal(envelope)
        wrapper = {"schema_version": 1, "envelope": envelope.to_dict(),
                   "journal": journal.to_dict()}
        path = inbox_path("device-1", 1, "journal-1")
        self.memory.put_once(path, json.dumps(wrapper, indent=2).encode("utf-8"))
        worker = self.worker()
        worker.poll_once()
        self.assertEqual(worker.work_items()[0].state, "quarantined")
        self.assertEqual(len(self.sink.records), 0)

        other_dir = self.root / "worker-2"
        other_path = inbox_path("device-1", 2, "journal-1")
        self.memory.put_once(other_path, encode_journal_wrapper(envelope, journal))
        second = self.worker(data_dir=other_dir)
        second.poll_once()
        states = {item.remote_path: item for item in second.work_items()}
        self.assertEqual(states[other_path].last_error_code, "path_content_mismatch")
        self.assertEqual(len(self.sink.records), 0)

    def test_signature_denial_uses_real_store_and_retains_wrapper(self):
        envelope = self.envelope(secret=OTHER_DEVICE_SECRET)
        journal = self.journal(envelope, secret=OTHER_DEVICE_SECRET)
        path = self.mobile.enqueue(envelope, journal)
        worker = self.worker()
        result = worker.poll_once()
        self.assertEqual(len(self.sink.records), 0)
        self.assertIsNone(self.server.journal_state("device-1", "journal-1"))
        self.assertEqual(worker.work_items()[0].state, "quarantined")
        self.assertEqual(worker.work_items()[0].last_error_code, "invalid_signature")
        self.assertEqual(self.memory.stored_bytes(path), encode_journal_wrapper(envelope, journal))
        self.assertIn("invalid_signature", result.errors)

    def test_unknown_and_oversize_files_are_reported_not_deleted_or_applied(self):
        unknown = f"{INBOX_FOLDER}/device-1/notes.txt"
        self.memory._ensure_parents(f"{INBOX_FOLDER}/device-1")
        self.memory._files[unknown] = b"not a journal"
        self.memory._ids[unknown] = "memory-unknown"
        oversized = inbox_path("device-1", 1, "journal-large")
        self.memory.put_once(oversized, b"{}")
        self.memory._files[oversized] = b"x" * (MAX_FILE_BYTES + 1)
        worker = self.worker()
        worker.poll_once()
        states = {item.remote_path: item for item in worker.work_items()}
        self.assertEqual(states[unknown].state, "quarantined")
        self.assertEqual(states[unknown].last_error_code, "unknown_file")
        self.assertEqual(states[oversized].state, "quarantined")
        self.assertEqual(states[oversized].last_error_code, "size_limit")
        self.assertEqual(self.memory._files[unknown], b"not a journal")
        self.assertEqual(len(self.memory._files[oversized]), MAX_FILE_BYTES + 1)
        self.assertEqual(len(self.sink.records), 0)

    def test_ack_name_conflict_blocks_instead_of_overwriting(self):
        envelope, journal, _ = self.enqueue()
        transport = CrashAfterAckTransport(page_size=2)
        # Recreate the same inbox object in the crashing transport.
        transport.put_once(inbox_path("device-1", 1, "journal-1"),
                           encode_journal_wrapper(envelope, journal))
        transport.crash_on_ack = True
        worker = self.worker(transport=transport)
        with self.assertRaises(SimulatedCrash):
            worker.poll_once()
        ack_path = acknowledgement_path("device-1", "journal-1")
        transport._files[ack_path] = b"different remote evidence"
        transport.crash_on_ack = False
        worker.poll_once()
        item = worker.work_items()[0]
        self.assertEqual(item.state, "blocked")
        self.assertEqual(item.last_error_code, "remote_name_conflict")
        self.assertEqual(transport.stored_bytes(ack_path), b"different remote evidence")
        self.assertEqual(len(self.sink.records), 1)


class DurabilityAndRetryTests(RelayFixture):
    def test_crash_after_remote_ack_upload_replays_without_duplicate_apply(self):
        envelope = self.envelope()
        journal = self.journal(envelope)
        path = inbox_path("device-1", 1, "journal-1")
        transport = CrashAfterAckTransport(page_size=2)
        transport.put_once(path, encode_journal_wrapper(envelope, journal))
        transport.crash_on_ack = True
        data_dir = self.root / "crash-worker"
        worker = self.worker(transport=transport, data_dir=data_dir)
        with self.assertRaises(SimulatedCrash):
            worker.poll_once()
        self.assertEqual(len(self.sink.records), 1)
        self.assertEqual(worker.work_items()[0].state, "applied")
        self.assertFalse(worker.work_items()[0].acknowledgement_uploaded)
        self.assertIn(acknowledgement_path("device-1", "journal-1"), transport._files)

        restarted_server = self.make_server()
        transport.crash_on_ack = False
        restarted = self.worker(transport=transport, data_dir=data_dir,
                                server=restarted_server)
        result = restarted.poll_once()
        self.assertEqual(result.acknowledged, 1)
        self.assertEqual(restarted.work_items()[0].state, "acked")
        self.assertEqual(len(self.sink.records), 1)
        self.assertEqual(
            restarted_server.receipt("device-1", "journal-1"),
            self.server.receipt("device-1", "journal-1"),
        )

    def test_network_failures_back_off_then_converge(self):
        envelope = self.envelope()
        journal = self.journal(envelope)
        path = self.mobile.enqueue(envelope, journal)
        transport = FlakyDownloadTransport(
            failures=2, error_text=f"network failed {ACCESS_TOKEN} {SERVER_SECRET.decode()} {PRIVATE_NAME}",
            page_size=2,
        )
        transport.put_once(path, encode_journal_wrapper(envelope, journal))
        worker = self.worker(transport=transport, max_attempts=5, backoff_seconds=1)
        first = worker.poll_once()
        item = worker.work_items()[0]
        self.assertEqual(first.errors, ("network_error",))
        self.assertEqual(item.state, "pending")
        self.assertEqual(item.attempts, 1)
        self.assertEqual(item.next_attempt, NOW + 1)
        self.assertEqual(worker.poll_once().examined, 0)
        self.clock.value = NOW + 1
        worker.poll_once()
        self.assertEqual(worker.work_items()[0].attempts, 2)
        self.assertEqual(worker.work_items()[0].next_attempt, NOW + 3)
        self.clock.value = NOW + 3
        result = worker.poll_once()
        self.assertEqual(result.acknowledged, 1)
        self.assertEqual(worker.work_items()[0].state, "acked")
        self.assertEqual(worker.work_items()[0].attempts, 0)
        self.assertEqual(len(self.sink.records), 1)
        self.assertNotIn(ACCESS_TOKEN, repr(first))
        self.assertNotIn(SERVER_SECRET.decode(), repr(worker.work_items()))

    def test_retries_are_bounded_and_failure_remains_visible(self):
        envelope = self.envelope()
        journal = self.journal(envelope)
        path = self.mobile.enqueue(envelope, journal)
        transport = FlakyDownloadTransport(failures=100, page_size=2)
        transport.put_once(path, encode_journal_wrapper(envelope, journal))
        worker = self.worker(transport=transport, max_attempts=2, backoff_seconds=1)
        worker.poll_once()
        self.clock.value = NOW + 1
        result = worker.poll_once()
        item = worker.work_items()[0]
        self.assertEqual(result.blocked, 1)
        self.assertEqual(item.state, "blocked")
        self.assertEqual(item.attempts, 2)
        self.assertEqual(worker.poll_once().examined, 0)
        self.assertEqual(len(self.sink.records), 0)
        self.assertIn(path, transport._files)

    def test_single_worker_lock_refuses_concurrent_poll(self):
        worker = self.worker()
        with worker.worker_lock():
            with self.assertRaises(WorkerBusy):
                worker.poll_once()

    def test_errors_and_logs_do_not_leak_credentials_or_payloads(self):
        envelope = self.envelope()
        private_entry = relay.JournalEntry(
            entry_id="entry-1", entity="payment", operation="create",
            payload={"student_id": 1, "amount": "1000.00",
                     "date": "2026-11-17", "method": PRIVATE_NAME},
            idempotency_key="idem-1",
        )
        journal = relay.sign_journal(relay.build_journal(
            envelope, "journal-1", 1, relay.utc_timestamp(NOW - 1), [private_entry],
        ), DEVICE_SECRET)
        path = self.mobile.enqueue(envelope, journal)
        transport = FlakyDownloadTransport(
            failures=1,
            error_text=f"{ACCESS_TOKEN} {UPLOAD_SECRET} {SERVER_SECRET.decode()} {PRIVATE_NAME}",
            page_size=2,
        )
        transport.put_once(path, encode_journal_wrapper(envelope, journal))
        worker = self.worker(transport=transport)
        stream = io.StringIO()
        logger = logging.getLogger("onedrive-relay-transport-test")
        handler = logging.StreamHandler(stream)
        logger.addHandler(handler)
        self.addCleanup(logger.removeHandler, handler)
        with redirect_stdout(stream), redirect_stderr(stream):
            result = worker.poll_once()
        logged = stream.getvalue()
        for secret in (ACCESS_TOKEN, UPLOAD_SECRET, SERVER_SECRET.decode(), PRIVATE_NAME):
            self.assertNotIn(secret, logged)
            self.assertNotIn(secret, repr(result))
            self.assertNotIn(secret, repr(worker.work_items()))


class PaginationTests(RelayFixture):
    def test_memory_pagination_is_bounded_and_deterministic(self):
        envelope = self.envelope()
        for sequence in range(1, 6):
            journal = self.journal(
                envelope, sequence=sequence, journal_id=f"journal-{sequence}",
                entry_id=f"entry-{sequence}", idempotency_key=f"idem-{sequence}",
            )
            self.mobile.enqueue(envelope, journal)
        transport = MemoryRelayTransport(page_size=2)
        # Use a fresh fake with the same evidence to exercise its own cursor.
        for path, payload in self.memory._files.items():
            transport.put_once(path, payload)
        cursor = None
        names = []
        for _ in range(3):
            page = transport.list_page(f"{INBOX_FOLDER}/device-1", cursor, page_size=2)
            names.extend(item.name for item in page.items)
            cursor = page.next_cursor
        self.assertIsNone(cursor)
        self.assertEqual(names, sorted(names))
        self.assertEqual(len(names), 5)
        with self.assertRaises(ValueError):
            transport.list_page(f"{INBOX_FOLDER}/device-1", "1:other:0", page_size=2)
        with self.assertRaises(ValueError):
            transport.list_page(f"{INBOX_FOLDER}/device-1", page_size=201)

    def test_laptop_cursor_advances_across_restarts_without_loss(self):
        envelope = self.envelope()
        for sequence in range(1, 6):
            journal = self.journal(
                envelope, sequence=sequence, journal_id=f"journal-{sequence}",
                entry_id=f"entry-{sequence}", idempotency_key=f"idem-{sequence}",
            )
            self.mobile.enqueue(envelope, journal)
        data_dir = self.root / "pagination-worker"
        applied = 0
        for _ in range(5):
            worker = self.worker(data_dir=data_dir, max_list_pages=10,
                                 pages_per_device=1)
            result = worker.poll_once(max_journals=1)
            applied += result.acknowledged
        self.assertEqual(applied, 5)
        self.assertEqual(len(self.sink.records), 5)
        self.assertEqual(self.server.last_sequence("device-1"), 5)
        self.assertTrue(all(item.state == "acked" for item in worker.work_items()))

    def test_listing_failure_resets_durable_cursor_and_replays_safely(self):
        envelope = self.envelope()
        for sequence in range(1, 4):
            self.mobile.enqueue(envelope, self.journal(
                envelope, sequence=sequence, journal_id=f"journal-{sequence}",
                entry_id=f"entry-{sequence}", idempotency_key=f"idem-{sequence}",
            ))
        transport = FlakyCursorTransport(page_size=2)
        for path, payload in self.memory._files.items():
            transport.put_once(path, payload)
        worker = self.worker(transport=transport, data_dir=self.root / "cursor-recovery",
                             pages_per_device=1)
        self.assertEqual(worker.poll_once(max_journals=1).acknowledged, 1)
        transport.fail_next_cursor = True
        failed = worker.poll_once(max_journals=1)
        self.assertEqual(failed.errors, ("network_error",))
        self.assertEqual(failed.acknowledged, 1)
        self.assertEqual(worker.poll_once(max_journals=1).acknowledged, 0)
        self.assertEqual(worker.poll_once(max_journals=1).acknowledged, 1)
        self.assertEqual(len(self.sink.records), 3)
        self.assertTrue(all(item.state == "acked" for item in worker.work_items()))


class GenericOneDriveHelperTests(unittest.TestCase):
    def test_upload_bytes_uses_fail_conflict_and_never_sends_auth_to_upload_url(self):
        client = bare_client()
        payload = b'{"canonical":true}'
        session = FakeResponse(201, body={
            "uploadUrl": f"https://public.bc.files.1drv.com/upload?sig={UPLOAD_SECRET}",
        })
        uploaded = FakeResponse(201, body={"id": "item-1", "name": "x.json", "size": len(payload)})
        with mock.patch("onedrive_sync.requests.post", return_value=session) as post, \
                mock.patch("onedrive_sync.requests.put", return_value=uploaded) as put:
            result = client.upload_bytes("Namaste Buddha ERP/x.json", payload)
        self.assertEqual(result["id"], "item-1")
        self.assertEqual(post.call_args.kwargs["json"]["item"]
                         ["@microsoft.graph.conflictBehavior"], "fail")
        self.assertEqual(put.call_args.kwargs["data"], payload)
        self.assertNotIn("Authorization", put.call_args.kwargs["headers"])
        self.assertIn(ACCESS_TOKEN, post.call_args.kwargs["headers"]["Authorization"])

    def test_same_name_upload_conflict_compares_bytes_and_sanitizes_errors(self):
        client = bare_client()
        path = "Namaste Buddha ERP/x.json"
        payload = b"same"
        conflict = FakeResponse(409, body={"error": {"message": ACCESS_TOKEN}})
        existing = FakeResponse(200, body=payload, headers={"Content-Length": "4"})
        with mock.patch("onedrive_sync.requests.post", return_value=conflict), \
                mock.patch("onedrive_sync.requests.get", return_value=existing):
            result = client.upload_bytes(path, payload)
        self.assertEqual(result["size"], 4)
        self.assertIsNone(result["id"])

        different = FakeResponse(200, body=b"other", headers={"Content-Length": "5"})
        with mock.patch("onedrive_sync.requests.post", return_value=conflict), \
                mock.patch("onedrive_sync.requests.get", return_value=different):
            with self.assertRaises(GraphRequestError) as caught:
                client.upload_bytes(path, payload)
        self.assertEqual(caught.exception.code, "conflict")
        self.assertNotIn(ACCESS_TOKEN, str(caught.exception))

        failure = requests.ConnectionError(f"failed URL contains {UPLOAD_SECRET}")
        with mock.patch("onedrive_sync.requests.post", side_effect=failure):
            with self.assertRaises(GraphRequestError) as caught:
                client.upload_bytes(path, payload)
        self.assertEqual(caught.exception.code, "network_error")
        self.assertNotIn(UPLOAD_SECRET, str(caught.exception))

    def test_bounded_download_validates_cdn_and_strips_auth_on_redirect(self):
        client = bare_client()
        redirect = FakeResponse(302, headers={
            "Location": f"https://public.bc.files.1drv.com/file?sig={UPLOAD_SECRET}",
        })
        content = FakeResponse(200, body=b"bounded", headers={"Content-Length": "7"})
        with mock.patch("onedrive_sync.requests.get", side_effect=[redirect, content]) as get:
            self.assertEqual(client.download_bytes("Namaste Buddha ERP/x.json"), b"bounded")
        self.assertIn("Authorization", get.call_args_list[0].kwargs["headers"])
        self.assertNotIn("Authorization", get.call_args_list[1].kwargs["headers"])
        self.assertTrue(redirect.closed and content.closed)

        hostile = FakeResponse(302, headers={"Location": "https://evil.example/file"})
        with mock.patch("onedrive_sync.requests.get", return_value=hostile) as get:
            with self.assertRaises(GraphRequestError) as caught:
                client.download_bytes("Namaste Buddha ERP/x.json")
        self.assertEqual(caught.exception.code, "untrusted_redirect")
        self.assertEqual(get.call_count, 1)

    def test_download_refuses_content_length_and_streaming_overrun(self):
        client = bare_client()
        declared = FakeResponse(200, body=b"small", headers={"Content-Length": "11"})
        with mock.patch("onedrive_sync.requests.get", return_value=declared):
            with self.assertRaises(GraphRequestError) as caught:
                client.download_bytes("Namaste Buddha ERP/x.json", max_bytes=10)
        self.assertEqual(caught.exception.code, "size_limit")
        overrun = FakeResponse(200, chunks=[b"123456", b"78901"])
        with mock.patch("onedrive_sync.requests.get", return_value=overrun):
            with self.assertRaises(GraphRequestError) as caught:
                client.download_bytes("Namaste Buddha ERP/x.json", max_bytes=10)
        self.assertEqual(caught.exception.code, "size_limit")
        self.assertTrue(overrun.closed)

    def test_paginated_listing_is_ordered_bounded_and_cursor_host_checked(self):
        client = bare_client()
        next_link = f"{GRAPH}/me/drive/root:/Namaste%20Buddha%20ERP:/children?$top=2&$orderby=name+asc&$skiptoken=opaque"
        first = FakeResponse(200, body={
            "value": [{"id": "1", "name": "a.json", "size": 2,
                       "file": {}, "@microsoft.graph.downloadUrl": "secret-url"}],
            "@odata.nextLink": next_link,
        })
        second = FakeResponse(200, body={
            "value": [{"id": "2", "name": "b.json", "size": 2, "file": {}}],
        })
        with mock.patch("onedrive_sync.requests.get", side_effect=[first, second]) as get:
            items = client.list_folder("Namaste Buddha ERP", page_size=2, max_pages=2)
        self.assertEqual([item["name"] for item in items], ["a.json", "b.json"])
        self.assertNotIn("downloadUrl", items[0])
        self.assertEqual(get.call_args_list[0].kwargs["params"]["$orderby"], "name asc")
        self.assertEqual(get.call_args_list[0].kwargs["params"]["$top"], 2)

        with mock.patch("onedrive_sync.requests.get", return_value=first):
            with self.assertRaises(GraphRequestError) as caught:
                client.list_folder("Namaste Buddha ERP", page_size=2, max_pages=1)
        self.assertEqual(caught.exception.code, "page_limit")
        with mock.patch("onedrive_sync.requests.get") as get:
            with self.assertRaises(ValueError):
                client.list_folder_page("Namaste Buddha ERP",
                                        "https://evil.example/?$top=2", page_size=2)
        get.assert_not_called()

    def test_existing_backup_upload_dispatch_is_preserved(self):
        client = bare_client()
        with tempfile.TemporaryDirectory(prefix="onedrive-backup-helper-test-") as temp:
            path = Path(temp) / "backup.bin"
            path.write_bytes(b"backup")
            with mock.patch.object(client, "_upload_small", return_value={
                "id": "backup-id", "name": "backup.bin", "size": 6,
            }) as small, mock.patch.object(client, "_upload_resumable") as resumable:
                result = client.upload(str(path), "Namaste Buddha ERP/DATABASE_BACKUPS/backup.bin")
        small.assert_called_once()
        resumable.assert_not_called()
        self.assertEqual(result["id"], "backup-id")


if __name__ == "__main__":
    unittest.main(verbosity=2)
