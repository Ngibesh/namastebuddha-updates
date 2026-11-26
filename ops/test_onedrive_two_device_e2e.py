#!/usr/bin/env python3
"""Bidirectional two-device relay E2E over the bounded transport contract.

This is not a live Microsoft Graph test: it uses the same immutable-file
transport interface with an in-memory OneDrive stand-in. It proves that two
devices can enqueue independent journals, one laptop worker can apply both to
one durable SQLite relay, and each device can fetch its own signed receipt.
Live tenant credentials are still required for the Graph leg.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import onedrive_relay as relay  # noqa: E402
from onedrive_relay_store import SQLiteRelayServer  # noqa: E402
from onedrive_relay_transport import (  # noqa: E402
    LaptopRelayTransport,
    MemoryRelayTransport,
    MobileRelayClient,
)

NOW = 1_800_000_000
SERVER_SECRET = b"two-device-e2e-server-secret-0123456789"
SECRETS = {
    "device-alpha": b"two-device-e2e-alpha-secret-0123456789",
    "device-beta": b"two-device-e2e-beta-secret--0123456789",
}
USER_ID = "erp-user-two-device-e2e"


class Clock:
    def __call__(self) -> int:
        return NOW


class RecordingSink:
    def __init__(self) -> None:
        self.records = []

    def __call__(self, entry, envelope, connection) -> str:
        self.records.append((envelope.device_id, entry.entry_id))
        return "applied:" + entry.entry_id


def make_envelope(device_id: str):
    unsigned = relay.DeviceEnvelope(
        device_id=device_id,
        user_id=USER_ID,
        issued_at=NOW - 60,
        expires_at=NOW + 3600,
        key_id="key-" + device_id,
        permissions=tuple(
            relay.EntityPermission(entity, operation)
            for entity, operation in sorted(relay.ALLOWLIST)
        ),
        revoked=False,
        revocation_version=0,
    )
    return relay.sign_envelope(unsigned, SECRETS[device_id])


def make_journal(envelope, *, sequence: int, journal_id: str,
                 entry_id: str, idempotency_key: str, amount: str):
    entry = relay.JournalEntry(
        entry_id=entry_id,
        entity="payment",
        operation="create",
        payload={
            "student_id": sequence,
            "amount": amount,
            "date": "2026-11-27",
            "method": "Cash",
        },
        idempotency_key=idempotency_key,
    )
    return relay.sign_journal(relay.build_journal(
        envelope, journal_id, sequence, relay.utc_timestamp(NOW - 1), [entry],
    ), SECRETS[envelope.device_id])


def make_server(root: Path, sink):
    clock = Clock()
    server = SQLiteRelayServer(
        root / "relay.sqlite3", SERVER_SECRET, sink, clock=clock,
    )
    for device_id in SECRETS:
        server.register_device(device_id, USER_ID)
        server.enroll_key(
            device_id, SECRETS[device_id], key_id="key-" + device_id,
        )
    return server, clock


class TwoDeviceRelayE2E(unittest.TestCase):
    def test_bidirectional_journals_and_receipts_converge(self):
        with tempfile.TemporaryDirectory(prefix="two-device-relay-e2e-") as folder:
            root = Path(folder)
            sink = RecordingSink()
            server, clock = make_server(root, sink)
            transport = MemoryRelayTransport(page_size=2)
            alpha = MobileRelayClient(transport)
            beta = MobileRelayClient(transport)

            alpha_envelope = make_envelope("device-alpha")
            beta_envelope = make_envelope("device-beta")
            alpha_journal = make_journal(
                alpha_envelope, sequence=1, journal_id="alpha-journal-1",
                entry_id="alpha-entry-1", idempotency_key="alpha-idem-1",
                amount="1000.00",
            )
            beta_journal = make_journal(
                beta_envelope, sequence=1, journal_id="beta-journal-1",
                entry_id="beta-entry-1", idempotency_key="beta-idem-1",
                amount="2000.00",
            )
            alpha_path = alpha.enqueue(alpha_envelope, alpha_journal)
            beta_path = beta.enqueue(beta_envelope, beta_journal)
            self.assertIn("device-alpha", alpha_path)
            self.assertIn("device-beta", beta_path)

            worker = LaptopRelayTransport(
                transport, server, root / "worker", clock=clock,
                page_size=2, max_list_pages=30,
            )
            first = worker.poll_once()
            self.assertEqual(first.errors, (), first.errors)
            self.assertEqual(first.applied, 2, first)
            self.assertEqual(first.acknowledged, 2, first)
            self.assertEqual(first.blocked, 0, first)
            self.assertEqual(first.quarantined, 0, first)

            alpha_receipt = alpha.fetch_receipt(
                alpha_envelope, alpha_journal, server_secret=SERVER_SECRET,
            )
            beta_receipt = beta.fetch_receipt(
                beta_envelope, beta_journal, server_secret=SERVER_SECRET,
            )
            self.assertEqual(
                [item.entry_id for item in alpha_receipt.acknowledgements],
                ["alpha-entry-1"],
            )
            self.assertEqual(
                [item.entry_id for item in beta_receipt.acknowledgements],
                ["beta-entry-1"],
            )
            self.assertEqual(
                sorted(sink.records),
                sorted([
                    ("device-alpha", "alpha-entry-1"),
                    ("device-beta", "beta-entry-1"),
                ]),
            )

            second = worker.poll_once()
            self.assertEqual(second.errors, (), second.errors)
            self.assertEqual(second.applied, 0, second)
            self.assertEqual(second.acknowledged, 0, second)
            self.assertEqual(
                [item.state for item in worker.work_items()],
                ["acked", "acked"],
            )

    def test_receipt_for_other_device_is_not_accepted(self):
        with tempfile.TemporaryDirectory(prefix="two-device-relay-negative-") as folder:
            root = Path(folder)
            sink = RecordingSink()
            server, clock = make_server(root, sink)
            transport = MemoryRelayTransport(page_size=2)
            alpha = MobileRelayClient(transport)
            beta = MobileRelayClient(transport)
            alpha_envelope = make_envelope("device-alpha")
            alpha_journal = make_journal(
                alpha_envelope, sequence=1, journal_id="alpha-only",
                entry_id="alpha-entry", idempotency_key="alpha-idem",
                amount="3000.00",
            )
            alpha.enqueue(alpha_envelope, alpha_journal)
            worker = LaptopRelayTransport(
                transport, server, root / "worker", clock=clock,
                page_size=2, max_list_pages=30,
            )
            self.assertEqual(worker.poll_once().acknowledged, 1)

            beta_envelope = make_envelope("device-beta")
            with self.assertRaises(relay.RelayError):
                beta.fetch_receipt(
                    beta_envelope, alpha_journal, server_secret=SERVER_SECRET,
                )


if __name__ == "__main__":
    unittest.main(verbosity=2)
