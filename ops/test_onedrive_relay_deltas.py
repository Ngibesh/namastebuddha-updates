"""Focused production-relay tests using temporary databases and fake transports."""
from __future__ import annotations

import inspect
import json
import os
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

try:
    import pytest
except ImportError:
    class _Raises:
        def __init__(self, expected):
            self.expected = expected
            self.value = None

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback):
            if exc_type is None:
                raise AssertionError(f"Expected {self.expected.__name__}")
            if not issubclass(exc_type, self.expected):
                return False
            self.value = exc
            return True

    # Keep these tests runnable with the bundled Python, which has no pytest.
    pytest = types.SimpleNamespace(fixture=lambda function: function, raises=_Raises)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import database  # noqa: E402
import onedrive_relay as relay  # noqa: E402
import sync_worker  # noqa: E402
from onedrive_relay_store import SQLiteRelayServer  # noqa: E402
from onedrive_relay_transport import (  # noqa: E402
    DELTA_FOLDER,
    MemoryRelayTransport,
    LaptopRelayTransport,
    RelayDeltaPublishResult,
    RelayPollResult,
    decode_delta_batch,
)
from server_relay import ERPSQLiteRelayStore  # noqa: E402


@pytest.fixture
def erp(tmp_path, monkeypatch):
    path = tmp_path / "erp.db"
    monkeypatch.setattr(database, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(database, "DB_PATH", str(path))
    monkeypatch.setenv("NAMASTE_BUDDHA_DATA_DIR", str(tmp_path))
    database.init_db()
    yield path


def _enroll(store, device_id, ack_secret, *, now, expires_at=None):
    store.register_device(device_id, "1", now=now)
    upload_secret = ("upload-" + device_id).encode("ascii")
    upload_secret = upload_secret.ljust(32, b"0")
    key = store.enroll_key(device_id, upload_secret, now=now)
    ack_key = store.enroll_ack_key(
        device_id, ack_secret, now=now,
        expires_at=expires_at if expires_at is not None else now + 3600,
    )
    return upload_secret, key, ack_key


def _wrapper(store, device_id, upload_secret, key_id, sequence, entry, now):
    envelope = relay.sign_envelope(relay.DeviceEnvelope(
        device_id=device_id, user_id="1", issued_at=now - 1, expires_at=now + 3600,
        key_id=key_id,
        permissions=(relay.EntityPermission(entry.entity, entry.operation),),
        revoked=False, revocation_version=0,
    ), upload_secret)
    journal = relay.sign_journal(relay.build_journal(
        envelope, "journal-" + str(sequence), sequence,
        relay.utc_timestamp(now), (entry,),
    ), upload_secret)
    return envelope, journal


def _student_entry(*, base_revision=None, admission_no="ADM-DELTA-1"):
    return relay.JournalEntry(
        entry_id="entry-" + admission_no, entity="student", operation="create",
        payload={
            "admission_no": admission_no, "name": "Delta Student",
            "admission_date": "2026-11-17",
        },
        idempotency_key="idem-" + admission_no, base_revision=base_revision,
    )


def _insert_student(connection, admission_no="ADM-DELTA-1", name="Delta Student"):
    return connection.execute(
        """INSERT INTO students(
               admission_no,name,admission_date,notes,photo_path,status
           ) VALUES (?,?,?,?,?,'Active')""",
        (admission_no, name, "2026-11-17", "private notes", "private/photo.jpg"),
    ).lastrowid


def _remote_batches(transport, device_id, secret):
    page = transport.list_page(DELTA_FOLDER + "/" + device_id, page_size=100)
    return [decode_delta_batch(transport.stored_bytes(item.path), expected_path=item.path)
            for item in page.items if item.is_file]


class SimulatedCrash(BaseException):
    pass


class CrashAfterDeltaTransport(MemoryRelayTransport):
    """Make a delta durable remotely, then lose the process before local commit."""

    def __init__(self):
        super().__init__()
        self.crash_on_next_delta = False
        self.put_counts = {}

    def put_once(self, path, payload):
        self.put_counts[path] = self.put_counts.get(path, 0) + 1
        result = super().put_once(path, payload)
        if self.crash_on_next_delta and path.startswith(DELTA_FOLDER + "/"):
            self.crash_on_next_delta = False
            raise SimulatedCrash("crash after delta upload, before cursor commit")
        return result


def test_ack_expiry_rotation_and_cross_device_forgery(erp, tmp_path):
    now = int(time.time())
    clock = [now]
    applied = []
    store = SQLiteRelayServer(
        erp, b"legacy-internal-ack-secret-0000000000",
        lambda entry, envelope, connection: applied.append(entry.entry_id) or "student:1",
        clock=lambda: clock[0],
    )
    secret_a = b"device-a-ack-secret-000000000000000000"
    secret_b = b"device-b-ack-secret-000000000000000000"
    upload_a, key_a, ack_a = _enroll(store, "device-a", secret_a, now=now)
    _enroll(store, "device-b", secret_b, now=now)
    envelope, journal = _wrapper(
        store, "device-a", upload_a, key_a.key_id, 1, _student_entry(), now,
    )
    first = store.receive(envelope, journal).acknowledgements[0]
    assert first.ack_key_id == ack_a.ack_key_id
    relay.verify_device_acknowledgement(
        first, secret_a, device_id="device-a", ack_key_id=ack_a.ack_key_id,
        expires_at=ack_a.expires_at,
    )
    with pytest.raises(relay.RelayAuthenticationError):
        relay.verify_acknowledgement(first, secret_b)
    with pytest.raises(relay.RelayIntegrityError):
        relay.verify_device_acknowledgement(
            first, secret_a, device_id="device-b", ack_key_id=ack_a.ack_key_id,
        )

    rotated_secret = b"rotated-device-a-ack-secret-0000000000"
    rotated = store.enroll_ack_key(
        "device-a", rotated_secret, now=now + 1, expires_at=now + 7200,
    )
    assert store.get_ack_key("device-a", ack_a.ack_key_id).revoked
    # Already-issued evidence remains verifiable using its historical key.
    relay.verify_device_acknowledgement(
        first, secret_a, device_id="device-a", ack_key_id=ack_a.ack_key_id,
        expires_at=ack_a.expires_at,
    )

    expiring_secret = b"expiring-device-ack-secret-00000000000"
    upload_c, key_c, ack_c = _enroll(
        store, "device-c", expiring_secret, now=now, expires_at=now + 10,
    )
    clock[0] = now + 10
    envelope_c, journal_c = _wrapper(
        store, "device-c", upload_c, key_c.key_id, 1,
        _student_entry(admission_no="ADM-EXPIRED"), now + 10,
    )
    with pytest.raises(relay.RelayAuthorizationError) as caught:
        store.receive(envelope_c, journal_c)
    assert caught.value.code == "ack_key_expired"
    assert applied == ["entry-ADM-DELTA-1"]
    replacement = store.enroll_ack_key(
        "device-c", b"replacement-ack-secret-00000000000000",
        now=now + 10, expires_at=now + 7200,
    )
    store.recover_pending()
    recovered = store.receipt("device-c", "journal-1").acknowledgements[0]
    assert recovered.ack_key_id == replacement.ack_key_id
    assert applied[-1] == "entry-ADM-EXPIRED"


def test_all_create_kinds_reject_stale_base_revision_before_apply(erp):
    now = int(time.time())
    calls = []
    store = SQLiteRelayServer(
        erp, b"legacy-internal-ack-secret-0000000000",
        lambda entry, envelope, connection: calls.append(entry.entity) or "result:1",
        clock=lambda: now,
    )
    upload, key, _ack = _enroll(store, "device-a", b"ack-secret-000000000000000000000000", now=now)
    payloads = {
        "student": {
            "admission_no": "ADM-STALE", "name": "Stale",
            "admission_date": "2026-11-17",
        },
        "enrollment": {
            "student_id": 1, "course_id": 1, "start_date": "2026-11-17",
        },
        "payment": {
            "student_id": 1, "amount": "10.00", "date": "2026-11-17",
        },
        "billing": {
            "invoice_no": "INV-STALE", "student_id": 1,
            "amount": "10.00", "date": "2026-11-17",
        },
    }
    for sequence, entity in enumerate(sorted(payloads), 1):
        entry = relay.JournalEntry(
            entry_id="stale-" + entity, entity=entity, operation="create",
            payload=payloads[entity], idempotency_key="stale-key-" + entity,
            base_revision=sequence,
        )
        envelope, journal = _wrapper(
            store, "device-a", upload, key.key_id, sequence, entry, now,
        )
        acknowledgement = store.receive(envelope, journal).acknowledgements[0]
        assert acknowledgement.status == "rejected"
        assert acknowledgement.reason_code == "revision_conflict"
    assert calls == []


def test_change_log_is_transactional_safe_and_keeps_delete_tombstones(erp):
    connection = database.get_db()
    try:
        student_id = _insert_student(connection)
        course_id = connection.execute("SELECT id FROM courses ORDER BY id LIMIT 1").fetchone()[0]
        enrollment_id = connection.execute(
            """INSERT INTO student_courses(student_id,course_id,start_date,fee)
               VALUES (?,?,?,?)""", (student_id, course_id, "2026-11-17", 1000),
        ).lastrowid
        payment_id = connection.execute(
            """INSERT INTO payments(student_id,course_id,amount,date,notes,idempotency_key)
               VALUES (?,?,?,?,?,?)""",
            (student_id, course_id, 500, "2026-11-17", "private payment", "private-idem"),
        ).lastrowid
        billing_id = connection.execute(
            """INSERT INTO billing(invoice_no,student_id,amount,date,notes,items,idempotency_key)
               VALUES (?,?,?,?,?,?,?)""",
            ("INV-LOG-1", student_id, 500, "2026-11-17", "private bill", "private items", "private-idem"),
        ).lastrowid
        connection.execute("UPDATE students SET name='Updated Safe Name' WHERE id=?", (student_id,))
        connection.commit()
    finally:
        connection.close()

    connection = database.get_db()
    try:
        rows = connection.execute(
            "SELECT revision,entity,entity_id,operation,row_json FROM relay_change_log ORDER BY revision"
        ).fetchall()
        assert [row["revision"] for row in rows] == list(range(1, 6))
        assert {row["entity"] for row in rows[:4]} == {"student", "enrollment", "payment", "billing"}
        for row in rows:
            if row["row_json"] is not None:
                snapshot = json.loads(row["row_json"])
                assert not ({"notes", "photo_path", "items", "idempotency_key"} & set(snapshot))
        student_snapshot = json.loads(rows[-1]["row_json"])
        assert student_snapshot["name"] == "Updated Safe Name"
        # synced is deliberately irrelevant to this independent revision stream.
        connection.execute("UPDATE sync_outbox SET synced=1")
        connection.commit()
        connection.execute("BEGIN IMMEDIATE")
        _insert_student(connection, "ADM-ROLLBACK")
        connection.rollback()
        assert connection.execute("SELECT COUNT(*) FROM relay_change_log").fetchone()[0] == 5
    finally:
        connection.close()

    database.delete_student_cascade(student_id, user="relay-test")
    connection = database.get_db()
    try:
        tombstones = connection.execute(
            """SELECT entity,entity_id,row_json FROM relay_change_log
               WHERE operation='delete' ORDER BY revision"""
        ).fetchall()
        assert {(row["entity"], row["entity_id"]) for row in tombstones} >= {
            ("student", student_id), ("enrollment", enrollment_id),
            ("payment", payment_id), ("billing", billing_id),
        }
        assert all(row["row_json"] is None for row in tombstones)
    finally:
        connection.close()


def test_current_schema_repairs_dropped_relay_trigger_before_marker(erp):
    expected = {
        f"trg_relay_change_{table}_{operation}"
        for table in ("students", "student_courses", "payments", "billing")
        for operation in ("create", "update", "delete")
    }
    connection = database.get_db()
    try:
        assert connection.execute(
            "SELECT value FROM app_meta WHERE key='schema_version'"
        ).fetchone()[0] == "12"
        connection.execute("DROP TRIGGER trg_relay_change_students_update")
        connection.commit()
    finally:
        connection.close()

    observed = []
    original_set_meta = database._set_meta

    def checked_set_meta(connection, key, value):
        if key == "schema_version":
            installed = {
                row[0] for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='trigger'"
                ).fetchall()
            }
            observed.append(expected <= installed)
        original_set_meta(connection, key, value)

    with mock.patch.object(database, "_set_meta", new=checked_set_meta):
        database.init_db()
    assert observed == [True]
    assert database.SCHEMA_VERSION == 12

    connection = database.get_db()
    try:
        installed = {
            row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='trigger'"
            ).fetchall()
        }
        assert expected <= installed
        student_id = _insert_student(connection, "ADM-TRIGGER-REPAIR")
        connection.execute("UPDATE students SET name='Trigger Repaired' WHERE id=?", (student_id,))
        connection.commit()
        rows = connection.execute(
            """SELECT operation,row_json FROM relay_change_log
               WHERE entity='student' AND entity_id=? ORDER BY revision""",
            (student_id,),
        ).fetchall()
    finally:
        connection.close()
    assert [row["operation"] for row in rows] == ["create", "update"]
    assert json.loads(rows[-1]["row_json"])["name"] == "Trigger Repaired"


def test_current_schema_repairs_all_missing_triggers_without_backfill(erp):
    expected = {
        f"trg_relay_change_{table}_{operation}"
        for table in ("students", "student_courses", "payments", "billing")
        for operation in ("create", "update", "delete")
    }
    connection = database.get_db()
    try:
        student_id = _insert_student(connection, "ADM-TRIGGER-ALL")
        connection.commit()
        before = connection.execute(
            "SELECT COUNT(*),COALESCE(MAX(revision),0) FROM relay_change_log"
        ).fetchone()
        for name in expected:
            connection.execute(f"DROP TRIGGER {name}")
        connection.commit()
        assert connection.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='trigger' AND name LIKE 'trg_relay_change_%'"
        ).fetchone()[0] == 0
    finally:
        connection.close()

    database.init_db()
    database.init_db()
    connection = database.get_db()
    try:
        installed = {
            row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='trigger'"
            ).fetchall()
        }
        assert expected <= installed
        after = connection.execute(
            "SELECT COUNT(*),COALESCE(MAX(revision),0) FROM relay_change_log"
        ).fetchone()
        assert tuple(after) == tuple(before)
        connection.execute("UPDATE students SET name='All Triggers Repaired' WHERE id=?", (student_id,))
        connection.commit()
        captured = connection.execute(
            """SELECT revision,operation,row_json FROM relay_change_log
               WHERE entity='student' AND entity_id=? ORDER BY revision""",
            (student_id,),
        ).fetchall()
    finally:
        connection.close()
    assert [row["operation"] for row in captured] == ["create", "update"]
    assert captured[-1]["revision"] == before[1] + 1
    assert json.loads(captured[-1]["row_json"])["name"] == "All Triggers Repaired"


def test_current_schema_repairs_malformed_relay_trigger_definition(erp):
    connection = database.get_db()
    try:
        connection.execute("DROP TRIGGER trg_relay_change_students_update")
        connection.execute("""
            CREATE TRIGGER trg_relay_change_students_update
            AFTER UPDATE ON students BEGIN SELECT 1; END
        """)
        student_id = _insert_student(connection, "ADM-TRIGGER-MALFORMED")
        connection.commit()
    finally:
        connection.close()

    database.init_db()
    connection = database.get_db()
    try:
        definition = connection.execute(
            """SELECT sql FROM sqlite_master
               WHERE type='trigger' AND name='trg_relay_change_students_update'"""
        ).fetchone()[0]
        assert "INSERT INTO relay_change_log" in definition
        connection.execute("UPDATE students SET name='Malformed Repaired' WHERE id=?", (student_id,))
        connection.commit()
        rows = connection.execute(
            """SELECT operation,row_json FROM relay_change_log
               WHERE entity='student' AND entity_id=? ORDER BY revision""",
            (student_id,),
        ).fetchall()
    finally:
        connection.close()
    assert len(rows) == 2
    assert [row["operation"] for row in rows] == ["create", "update"]
    assert json.loads(rows[-1]["row_json"])["name"] == "Malformed Repaired"


def test_deleted_middle_raw_revision_forces_baseline_before_filtering(erp, tmp_path):
    now = int(time.time())
    secret = b"middle-gap-secret-00000000000000000000"
    store = SQLiteRelayServer(
        erp, b"legacy-internal-ack-secret-0000000000",
        lambda entry, envelope, connection: "student:1", clock=lambda: now,
    )
    _enroll(store, "device-a", secret, now=now)
    connection = database.get_db()
    try:
        student_id = _insert_student(connection, "ADM-MIDDLE-GAP")
        connection.commit()
    finally:
        connection.close()
    remote = MemoryRelayTransport()
    worker = LaptopRelayTransport(
        remote, store, tmp_path / "relay-state", clock=lambda: now,
        max_delta_changes=3,
        delta_authorizer=lambda device_id, entity: entity == "student",
    )
    assert worker.publish_deltas_once().baselines == 1
    original_paths = {item.path for item in remote.list_page(
        DELTA_FOLDER + "/device-a", page_size=100,
    ).items}

    connection = database.get_db()
    try:
        connection.execute("UPDATE students SET name='Gap First' WHERE id=?", (student_id,))
        connection.execute(
            """INSERT INTO billing(invoice_no,student_id,amount,date)
               VALUES ('INV-MIDDLE-GAP',?,?,?)""",
            (student_id, 100, "2026-11-17"),
        )
        missing_revision = connection.execute(
            "SELECT MAX(revision) FROM relay_change_log"
        ).fetchone()[0]
        connection.execute("UPDATE students SET name='Gap Last' WHERE id=?", (student_id,))
        connection.execute("DELETE FROM relay_change_log WHERE revision=?", (missing_revision,))
        connection.commit()
    finally:
        connection.close()

    result = worker.publish_deltas_once()
    assert result.baselines == 1 and result.batches == 1 and not result.errors
    new_batches = [
        decode_delta_batch(remote.stored_bytes(item.path), expected_path=item.path)
        for item in remote.list_page(DELTA_FOLDER + "/device-a", page_size=100).items
        if item.path not in original_paths
    ]
    assert len(new_batches) == 1
    assert new_batches[0].baseline and new_batches[0].baseline_complete
    assert new_batches[0].from_revision == 0
    assert new_batches[0].to_revision >= missing_revision + 1
    assert [change.entity for change in new_batches[0].changes] == ["student"]


def test_multipage_baseline_uses_durable_snapshot_after_source_delete(erp, tmp_path):
    now = int(time.time())
    secret = b"snapshot-page-secret-00000000000000000"
    clock = [now]
    store = SQLiteRelayServer(
        erp, b"legacy-internal-ack-secret-0000000000",
        lambda entry, envelope, connection: "student:1", clock=lambda: clock[0],
    )
    _enroll(store, "device-a", secret, now=now)
    connection = database.get_db()
    try:
        first_id = _insert_student(connection, "ADM-SNAPSHOT-1", "Snapshot One")
        second_id = _insert_student(connection, "ADM-SNAPSHOT-2", "Snapshot Two")
        connection.commit()
        target = connection.execute("SELECT MAX(revision) FROM relay_change_log").fetchone()[0]
    finally:
        connection.close()
    remote = MemoryRelayTransport()
    options = {
        "clock": lambda: clock[0], "max_delta_changes": 1,
        "delta_authorizer": lambda device_id, entity: entity == "student",
    }
    worker = LaptopRelayTransport(remote, store, tmp_path / "relay-state", **options)
    first_result = worker.publish_deltas_once()
    assert first_result.baselines == 1 and first_result.changes == 1
    assert first_result.truncated and not first_result.errors
    first_page = _remote_batches(remote, "device-a", secret)[0]
    assert not first_page.baseline_complete
    assert [change.entity_id for change in first_page.changes] == [first_id]
    with worker._connection() as connection:
        snapshot = connection.execute(
            """SELECT baseline_target,row_count FROM relay_delta_baseline_snapshots
               WHERE device_id='device-a'"""
        ).fetchone()
        assert snapshot["baseline_target"] == target and snapshot["row_count"] == 2
        assert connection.execute(
            "SELECT COUNT(*) FROM relay_delta_baseline_snapshot_rows"
        ).fetchone()[0] == 2

    # Removing the already-paged source row would shift a live LIMIT/OFFSET
    # page and hide the remaining row. The immutable snapshot must not shift.
    connection = database.get_db()
    try:
        connection.execute("DELETE FROM students WHERE id=?", (first_id,))
        connection.commit()
    finally:
        connection.close()

    restarted = LaptopRelayTransport(remote, store, tmp_path / "relay-state", **options)
    second_result = restarted.publish_deltas_once()
    assert second_result.baselines == 1 and second_result.changes == 1
    assert not second_result.truncated and not second_result.errors
    pages = _remote_batches(remote, "device-a", secret)
    assert len(pages) == 2
    second_page = next(page for page in pages if page.content_id != first_page.content_id)
    assert second_page.baseline_complete
    assert second_page.to_revision == first_page.to_revision == target
    assert [change.entity_id for change in second_page.changes] == [second_id]
    assert second_page.changes[0].row["name"] == "Snapshot Two"
    with restarted._connection() as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM relay_delta_baseline_snapshots"
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM relay_delta_baseline_snapshot_rows"
        ).fetchone()[0] == 0

    delta_result = restarted.publish_deltas_once()
    assert delta_result.baselines == 0 and delta_result.batches == 1
    delta = next(page for page in _remote_batches(remote, "device-a", secret)
                 if not page.baseline)
    assert delta.from_revision == target
    assert [(change.entity_id, change.operation) for change in delta.changes] == [
        (first_id, "delete"),
    ]
    assert delta.changes[0].row is None


def test_multipage_baseline_crash_replay_keeps_one_snapshot(erp, tmp_path):
    now = int(time.time())
    secret = b"baseline-crash-secret-000000000000000000"
    store = SQLiteRelayServer(
        erp, b"legacy-internal-ack-secret-0000000000",
        lambda entry, envelope, connection: "student:1", clock=lambda: now,
    )
    _enroll(store, "device-a", secret, now=now)
    connection = database.get_db()
    try:
        first_id = _insert_student(connection, "ADM-CRASH-SNAPSHOT-1", "Original One")
        second_id = _insert_student(connection, "ADM-CRASH-SNAPSHOT-2", "Original Two")
        connection.commit()
        target = connection.execute("SELECT MAX(revision) FROM relay_change_log").fetchone()[0]
    finally:
        connection.close()

    remote = CrashAfterDeltaTransport()
    remote.crash_on_next_delta = True
    options = {
        "clock": lambda: now, "max_delta_changes": 1,
        "delta_authorizer": lambda device_id, entity: entity == "student",
    }
    worker = LaptopRelayTransport(remote, store, tmp_path / "relay-state", **options)
    with pytest.raises(SimulatedCrash):
        worker.publish_deltas_once()
    first_page = _remote_batches(remote, "device-a", secret)[0]
    assert not first_page.baseline_complete
    first_path = next(item.path for item in remote.list_page(
        DELTA_FOLDER + "/device-a", page_size=100,
    ).items if item.is_file)
    first_payload = remote.stored_bytes(first_path)
    with worker._connection() as connection:
        cursor = connection.execute(
            "SELECT baseline_started,baseline_complete,baseline_offset FROM relay_delta_cursors"
        ).fetchone()
        assert tuple(cursor) == (1, 0, 0)
        assert connection.execute(
            "SELECT COUNT(*) FROM relay_delta_baseline_snapshot_rows"
        ).fetchone()[0] == 2
        assert connection.execute(
            "SELECT COUNT(*) FROM relay_delta_publications WHERE state='staged'"
        ).fetchone()[0] == 1

    # Mutate every shape of source data after the snapshot but before replay.
    connection = database.get_db()
    try:
        connection.execute("UPDATE students SET name='Changed One' WHERE id=?", (first_id,))
        connection.execute("DELETE FROM students WHERE id=?", (second_id,))
        third_id = _insert_student(connection, "ADM-CRASH-SNAPSHOT-3", "Inserted Later")
        connection.commit()
    finally:
        connection.close()

    restarted = LaptopRelayTransport(remote, store, tmp_path / "relay-state", **options)
    replay = restarted.publish_deltas_once()
    assert replay.baselines == 1 and replay.changes == 1 and replay.truncated
    assert remote.put_counts[first_path] == 2
    assert remote.stored_bytes(first_path) == first_payload
    second = restarted.publish_deltas_once()
    assert second.baselines == 1 and second.changes == 1 and not second.truncated
    pages = _remote_batches(remote, "device-a", secret)
    assert len(pages) == 2
    assert all(page.to_revision == target for page in pages)
    pages_by_entity = {page.changes[0].entity_id: page for page in pages}
    assert set(pages_by_entity) == {first_id, second_id}
    assert pages_by_entity[first_id].changes[0].row["name"] == "Original One"
    assert pages_by_entity[second_id].changes[0].row["name"] == "Original Two"
    assert pages_by_entity[second_id].baseline_complete
    with restarted._connection() as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM relay_delta_baseline_snapshot_rows"
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM relay_delta_publications WHERE state='staged'"
        ).fetchone()[0] == 0

    for _ in range(3):
        delta_result = restarted.publish_deltas_once()
        assert delta_result.baselines == 0 and delta_result.batches == 1
    deltas = [page for page in _remote_batches(remote, "device-a", secret) if not page.baseline]
    assert min(delta.from_revision for delta in deltas) == target
    actual_delta = sorted(
        (change.entity_id, change.operation)
        for delta in deltas for change in delta.changes
    )
    assert actual_delta == [
        (first_id, "update"), (second_id, "delete"), (third_id, "create"),
    ], actual_delta


def test_authorization_change_cleans_and_supersedes_incomplete_snapshot(erp, tmp_path):
    now = int(time.time())
    secret = b"snapshot-supersede-secret-00000000000000"
    store = SQLiteRelayServer(
        erp, b"legacy-internal-ack-secret-0000000000",
        lambda entry, envelope, connection: "student:1", clock=lambda: now,
    )
    _enroll(store, "device-a", secret, now=now)
    connection = database.get_db()
    try:
        _insert_student(connection, "ADM-SUPERSEDE-1")
        _insert_student(connection, "ADM-SUPERSEDE-2")
        connection.commit()
    finally:
        connection.close()
    allowed = {"student": True}
    remote = MemoryRelayTransport()
    worker = LaptopRelayTransport(
        remote, store, tmp_path / "relay-state", clock=lambda: now,
        max_delta_changes=1,
        delta_authorizer=lambda device_id, entity: allowed.get(entity, False),
    )
    assert worker.publish_deltas_once().truncated
    with worker._connection() as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM relay_delta_baseline_snapshots"
        ).fetchone()[0] == 1

    allowed["student"] = False
    result = worker.publish_deltas_once()
    assert result.baselines == 1 and result.changes == 0 and not result.errors
    replacement = next(page for page in _remote_batches(remote, "device-a", secret)
                       if page.baseline_complete)
    assert replacement.baseline and replacement.changes == ()
    with worker._connection() as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM relay_delta_baseline_snapshots"
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM relay_delta_baseline_snapshot_rows"
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT authorizations FROM relay_delta_cursors WHERE device_id='device-a'"
        ).fetchone()[0] == "[]"


def test_signed_baseline_ordered_deltas_cursor_gap_and_binding(erp, tmp_path):
    now = int(time.time())
    secret = b"delta-device-secret-000000000000000000"
    store = SQLiteRelayServer(
        erp, b"legacy-internal-ack-secret-0000000000",
        lambda entry, envelope, connection: "student:1", clock=lambda: now,
    )
    _upload, _key, ack_key = _enroll(store, "device-a", secret, now=now)
    connection = database.get_db()
    try:
        student_id = _insert_student(connection)
        connection.execute(
            """INSERT INTO billing(invoice_no,student_id,amount,date,notes)
               VALUES ('INV-BASELINE',?,?,?,?)""",
            (student_id, 100, "2026-11-17", "not published"),
        )
        connection.commit()
    finally:
        connection.close()
    allowed = {"student": True}
    remote = MemoryRelayTransport()
    worker = LaptopRelayTransport(
        remote, store, tmp_path / "relay-state", clock=lambda: now,
        delta_authorizer=lambda device_id, entity: allowed.get(entity, False),
    )
    first = worker.publish_deltas_once()
    assert first.baselines == 1 and first.batches == 1 and not first.errors
    baseline = _remote_batches(remote, "device-a", secret)[0]
    assert baseline.baseline and baseline.baseline_complete
    assert [change.entity for change in baseline.changes] == ["student"]
    assert "notes" not in baseline.changes[0].row
    relay.verify_delta_batch(
        baseline, secret, device_id="device-a", user_id="1",
        ack_key_id=ack_key.ack_key_id, expires_at=ack_key.expires_at,
    )
    with pytest.raises(relay.RelayAuthenticationError):
        relay.verify_delta_batch(baseline, b"wrong-secret-000000000000000000000000")
    with pytest.raises(relay.RelayIntegrityError):
        relay.verify_delta_batch(baseline, secret, device_id="device-b")
    with pytest.raises(relay.RelayIntegrityError):
        relay.verify_delta_batch(baseline, secret, ack_key_id="another-key")

    # A new worker instance resumes the durable cursor rather than rebaselining.
    worker = LaptopRelayTransport(
        remote, store, tmp_path / "relay-state", clock=lambda: now,
        delta_authorizer=lambda device_id, entity: allowed.get(entity, False),
    )
    assert worker.publish_deltas_once().batches == 0
    connection = database.get_db()
    try:
        connection.execute("UPDATE students SET name='Delta Updated' WHERE id=?", (student_id,))
        connection.execute(
            """INSERT INTO billing(invoice_no,student_id,amount,date)
               VALUES ('INV-DELTA',?,?,?)""", (student_id, 200, "2026-11-18"),
        )
        connection.commit()
        cursor_revision = connection.execute("SELECT MAX(revision) FROM relay_change_log").fetchone()[0]
    finally:
        connection.close()
    delta_result = worker.publish_deltas_once()
    assert delta_result.baselines == 0 and delta_result.batches == 1
    batches = _remote_batches(remote, "device-a", secret)
    delta = [item for item in batches if not item.baseline][-1]
    assert [change.entity for change in delta.changes] == ["student"]
    assert delta.to_revision == cursor_revision
    assert delta.changes[0].row["name"] == "Delta Updated"

    # Revocation changes the authorization set and forces a replacement
    # baseline, so previously published rows cannot remain merely by omission.
    allowed["student"] = False
    revoked = worker.publish_deltas_once()
    assert revoked.baselines == 1 and revoked.changes == 0
    revoked_baseline = [item for item in _remote_batches(remote, "device-a", secret)
                        if item.baseline][-1]
    assert revoked_baseline.changes == ()

    # Re-enable, then remove an intermediate log revision to exercise gap recovery.
    allowed["student"] = True
    assert worker.publish_deltas_once().baselines == 1
    connection = database.get_db()
    try:
        before = connection.execute("SELECT MAX(revision) FROM relay_change_log").fetchone()[0]
        connection.execute("UPDATE students SET name='Gap One' WHERE id=?", (student_id,))
        first_gap = connection.execute("SELECT MAX(revision) FROM relay_change_log").fetchone()[0]
        connection.execute("UPDATE students SET name='Gap Two' WHERE id=?", (student_id,))
        connection.execute("DELETE FROM relay_change_log WHERE revision=?", (first_gap,))
        connection.commit()
    finally:
        connection.close()
    gap = worker.publish_deltas_once()
    assert gap.baselines == 1
    latest = max(_remote_batches(remote, "device-a", secret),
                 key=lambda item: (item.to_revision, item.baseline))
    assert latest.baseline and latest.to_revision >= before


def test_authorization_filtered_interior_revision_remains_wire_compatible(erp, tmp_path):
    now = int(time.time())
    secret = b"filtered-hole-secret-00000000000000000000"
    store = SQLiteRelayServer(
        erp, b"legacy-internal-ack-secret-0000000000",
        lambda entry, envelope, connection: "student:1", clock=lambda: now,
    )
    _enroll(store, "device-a", secret, now=now)
    connection = database.get_db()
    try:
        student_id = _insert_student(connection, "ADM-FILTERED-HOLE")
        connection.commit()
    finally:
        connection.close()
    remote = MemoryRelayTransport()
    worker = LaptopRelayTransport(
        remote, store, tmp_path / "relay-state", clock=lambda: now,
        max_delta_changes=10,
        delta_authorizer=lambda device_id, entity: entity == "student",
    )
    assert worker.publish_deltas_once().baselines == 1
    connection = database.get_db()
    try:
        connection.execute("UPDATE students SET name='Allowed One' WHERE id=?", (student_id,))
        first_revision = connection.execute(
            "SELECT MAX(revision) FROM relay_change_log"
        ).fetchone()[0]
        connection.execute(
            """INSERT INTO billing(invoice_no,student_id,amount,date)
               VALUES ('INV-FILTERED-HOLE',?,?,?)""",
            (student_id, 100, "2026-11-17"),
        )
        connection.execute("UPDATE students SET name='Allowed Two' WHERE id=?", (student_id,))
        last_revision = connection.execute(
            "SELECT MAX(revision) FROM relay_change_log"
        ).fetchone()[0]
        connection.commit()
    finally:
        connection.close()

    result = worker.publish_deltas_once()
    assert result.baselines == 0 and result.batches == 1 and not result.errors
    delta = next(page for page in _remote_batches(remote, "device-a", secret) if not page.baseline)
    assert [change.revision for change in delta.changes] == [first_revision, last_revision]
    assert last_revision == first_revision + 2
    assert delta.to_revision == last_revision
    assert [change.row["name"] for change in delta.changes] == ["Allowed One", "Allowed Two"]


def test_staged_retry_rechecks_rotated_ack_key_before_upload(erp, tmp_path):
    now = int(time.time())
    clock = [now]
    old_secret = b"staged-rotation-old-secret-000000000000"
    new_secret = b"staged-rotation-new-secret-000000000000"
    store = SQLiteRelayServer(
        erp, b"legacy-internal-ack-secret-0000000000",
        lambda entry, envelope, connection: "student:1", clock=lambda: clock[0],
    )
    _enroll(store, "device-a", old_secret, now=now)
    connection = database.get_db()
    try:
        _insert_student(connection, "ADM-STAGED-ROTATION")
        connection.commit()
    finally:
        connection.close()
    remote = MemoryRelayTransport()
    worker = LaptopRelayTransport(
        remote, store, tmp_path / "relay-state", clock=lambda: clock[0],
        delta_authorizer=lambda device_id, entity: entity == "student",
    )
    device = store.enrolled_devices()[0]
    key = store.active_ack_key("device-a", now=now)
    authorizations = relay.canonical_json(["student"], max_bytes=4096)
    built = worker._build_delta_batch(device, key, authorizations, ("student",), now)
    assert built is not None
    staged = worker._stage_delta_publication(built[0], authorizations, now)
    old_path = staged["remote_path"]

    clock[0] = now + 1
    rotated = store.enroll_ack_key(
        "device-a", new_secret, ack_key_id="ack-rotated", now=clock[0],
        expires_at=clock[0] + 3600,
    )
    result = worker.publish_deltas_once()
    assert result.baselines == 1 and result.batches == 1 and not result.errors
    paths = [item.path for item in remote.list_page(
        DELTA_FOLDER + "/device-a", page_size=100,
    ).items]
    assert len(paths) == 1 and old_path not in paths
    replacement = decode_delta_batch(remote.stored_bytes(paths[0]), expected_path=paths[0])
    assert replacement.ack_key_id == rotated.ack_key_id
    relay.verify_delta_batch(
        replacement, new_secret, device_id="device-a", user_id="1",
        ack_key_id=rotated.ack_key_id, expires_at=rotated.expires_at,
    )
    with worker._connection() as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM relay_delta_publications WHERE state='staged'"
        ).fetchone()[0] == 0


def test_rotated_key_after_upload_crash_never_reuploads_retired_path(erp, tmp_path):
    now = int(time.time())
    clock = [now]
    old_secret = b"crash-rotation-old-secret-00000000000000"
    new_secret = b"crash-rotation-new-secret-00000000000000"
    store = SQLiteRelayServer(
        erp, b"legacy-internal-ack-secret-0000000000",
        lambda entry, envelope, connection: "student:1", clock=lambda: clock[0],
    )
    _enroll(store, "device-a", old_secret, now=now)
    connection = database.get_db()
    try:
        _insert_student(connection, "ADM-CRASH-ROTATION")
        connection.commit()
    finally:
        connection.close()

    remote = CrashAfterDeltaTransport()
    remote.crash_on_next_delta = True
    options = {
        "clock": lambda: clock[0],
        "delta_authorizer": lambda device_id, entity: entity == "student",
    }
    worker = LaptopRelayTransport(remote, store, tmp_path / "relay-state", **options)
    with pytest.raises(SimulatedCrash):
        worker.publish_deltas_once()
    old_path = next(item.path for item in remote.list_page(
        DELTA_FOLDER + "/device-a", page_size=100,
    ).items if item.is_file)
    old_payload = remote.stored_bytes(old_path)
    assert decode_delta_batch(old_payload, expected_path=old_path).ack_key_id != "ack-after-crash"

    clock[0] = now + 1
    rotated = store.enroll_ack_key(
        "device-a", new_secret, ack_key_id="ack-after-crash", now=clock[0],
        expires_at=clock[0] + 3600,
    )
    restarted = LaptopRelayTransport(remote, store, tmp_path / "relay-state", **options)
    result = restarted.publish_deltas_once()
    assert result.baselines == 1 and result.batches == 1 and not result.errors
    assert remote.put_counts[old_path] == 1
    assert remote.stored_bytes(old_path) == old_payload
    paths = [item.path for item in remote.list_page(
        DELTA_FOLDER + "/device-a", page_size=100,
    ).items if item.is_file]
    assert len(paths) == 2 and old_path in paths
    replacement_path = next(path for path in paths if path != old_path)
    replacement = decode_delta_batch(remote.stored_bytes(replacement_path),
                                     expected_path=replacement_path)
    assert replacement.ack_key_id == rotated.ack_key_id
    relay.verify_delta_batch(
        replacement, new_secret, device_id="device-a", user_id="1",
        ack_key_id=rotated.ack_key_id, expires_at=rotated.expires_at,
    )
    with restarted._connection() as connection:
        cursor = connection.execute(
            "SELECT revision,baseline_complete FROM relay_delta_cursors WHERE device_id='device-a'"
        ).fetchone()
        assert cursor["baseline_complete"] == 1
        assert connection.execute(
            "SELECT COUNT(*) FROM relay_delta_publications WHERE state='staged'"
        ).fetchone()[0] == 0


def test_expired_staged_key_is_discarded_and_replacement_uses_current_key(erp, tmp_path):
    now = int(time.time())
    clock = [now]
    old_secret = b"staged-expiry-old-secret-00000000000000"
    new_secret = b"staged-expiry-new-secret-00000000000000"
    store = SQLiteRelayServer(
        erp, b"legacy-internal-ack-secret-0000000000",
        lambda entry, envelope, connection: "student:1", clock=lambda: clock[0],
    )
    _enroll(store, "device-a", old_secret, now=now, expires_at=now + 10)
    connection = database.get_db()
    try:
        _insert_student(connection, "ADM-STAGED-EXPIRY")
        connection.commit()
    finally:
        connection.close()
    remote = MemoryRelayTransport()
    worker = LaptopRelayTransport(
        remote, store, tmp_path / "relay-state", clock=lambda: clock[0],
        delta_authorizer=lambda device_id, entity: entity == "student",
    )
    device = store.enrolled_devices()[0]
    key = store.active_ack_key("device-a", now=now)
    authorizations = relay.canonical_json(["student"], max_bytes=4096)
    built = worker._build_delta_batch(device, key, authorizations, ("student",), now)
    assert built is not None
    staged = worker._stage_delta_publication(built[0], authorizations, now)
    old_path = staged["remote_path"]

    clock[0] = key.expires_at
    expired = worker.publish_deltas_once()
    assert expired.batches == 0 and expired.skipped == 1 and not expired.errors
    assert remote.list_page(DELTA_FOLDER + "/device-a", page_size=100).items == ()
    with worker._connection() as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM relay_delta_publications WHERE state='staged'"
        ).fetchone()[0] == 0

    replacement_key = store.enroll_ack_key(
        "device-a", new_secret, ack_key_id="ack-after-expiry", now=clock[0],
        expires_at=clock[0] + 3600,
    )
    replaced = worker.publish_deltas_once()
    assert replaced.baselines == 1 and replaced.batches == 1 and not replaced.errors
    paths = [item.path for item in remote.list_page(
        DELTA_FOLDER + "/device-a", page_size=100,
    ).items]
    assert len(paths) == 1 and old_path not in paths
    batch = decode_delta_batch(remote.stored_bytes(paths[0]), expected_path=paths[0])
    assert batch.ack_key_id == replacement_key.ack_key_id
    relay.verify_delta_batch(
        batch, new_secret, device_id="device-a", user_id="1",
        ack_key_id=replacement_key.ack_key_id, expires_at=replacement_key.expires_at,
    )


def test_key_expiring_after_staging_is_rechecked_at_upload(erp, tmp_path):
    now = int(time.time())
    clock = [now]
    secret = b"upload-expiry-secret-00000000000000000000"
    store = SQLiteRelayServer(
        erp, b"legacy-internal-ack-secret-0000000000",
        lambda entry, envelope, connection: "student:1", clock=lambda: clock[0],
    )
    key = _enroll(store, "device-a", secret, now=now, expires_at=now + 10)[2]
    connection = database.get_db()
    try:
        _insert_student(connection, "ADM-UPLOAD-EXPIRY")
        connection.commit()
    finally:
        connection.close()
    remote = MemoryRelayTransport()
    worker = LaptopRelayTransport(
        remote, store, tmp_path / "relay-state", clock=lambda: clock[0],
        delta_authorizer=lambda device_id, entity: entity == "student",
    )
    original_stage = worker._stage_delta_publication

    def expire_after_stage(batch, authorizations, staged_at):
        publication = original_stage(batch, authorizations, staged_at)
        clock[0] = key.expires_at
        return publication

    with mock.patch.object(worker, "_stage_delta_publication", new=expire_after_stage), \
            mock.patch.object(remote, "put_once", wraps=remote.put_once) as upload:
        result = worker.publish_deltas_once()
    assert result.batches == 0 and result.skipped == 1 and not result.errors
    upload.assert_not_called()
    assert remote.list_page(DELTA_FOLDER + "/device-a", page_size=100).items == ()
    with worker._connection() as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM relay_delta_publications WHERE state='staged'"
        ).fetchone()[0] == 0


def test_new_batch_passes_same_ack_key_upload_gate(erp, tmp_path):
    now = int(time.time())
    old_secret = b"new-gate-old-secret-000000000000000000"
    new_secret = b"new-gate-new-secret-000000000000000000"
    store = SQLiteRelayServer(
        erp, b"legacy-internal-ack-secret-0000000000",
        lambda entry, envelope, connection: "student:1", clock=lambda: now,
    )
    _enroll(store, "device-a", old_secret, now=now)
    connection = database.get_db()
    try:
        _insert_student(connection, "ADM-NEW-BATCH-GATE")
        connection.commit()
    finally:
        connection.close()
    remote = MemoryRelayTransport()
    worker = LaptopRelayTransport(
        remote, store, tmp_path / "relay-state", clock=lambda: now,
        delta_authorizer=lambda device_id, entity: entity == "student",
    )
    original_active = store.active_ack_key
    original_stage = worker._stage_delta_publication
    active_calls = []
    staged_paths = []
    rotated = []

    def rotate_at_upload_gate(device_id, *, now=None):
        active_calls.append(now)
        if len(active_calls) == 2:
            rotated.append(store.enroll_ack_key(
                device_id, new_secret, ack_key_id="ack-new-gate", now=now,
                expires_at=now + 3600,
            ))
        return original_active(device_id, now=now)

    def record_stage(batch, authorizations, now):
        publication = original_stage(batch, authorizations, now)
        staged_paths.append(publication["remote_path"])
        return publication

    with mock.patch.object(store, "active_ack_key", new=rotate_at_upload_gate), \
            mock.patch.object(worker, "_stage_delta_publication", new=record_stage), \
            mock.patch.object(remote, "put_once", wraps=remote.put_once) as upload:
        result = worker.publish_deltas_once()
    assert result.baselines == 1 and result.batches == 1 and not result.errors
    assert len(staged_paths) == 2 and staged_paths[0] != staged_paths[1]
    assert upload.call_count == 1
    assert upload.call_args.args[0] == staged_paths[1]
    assert staged_paths[0] not in [call.args[0] for call in upload.call_args_list]
    batch = decode_delta_batch(remote.stored_bytes(staged_paths[1]),
                               expected_path=staged_paths[1])
    assert batch.ack_key_id == rotated[0].ack_key_id
    relay.verify_delta_batch(
        batch, new_secret, device_id="device-a", user_id="1",
        ack_key_id=rotated[0].ack_key_id, expires_at=rotated[0].expires_at,
    )


def test_live_erp_permission_revocation_filters_outbound_deltas(erp, tmp_path):
    now = int(time.time())
    connection = database.get_db()
    try:
        user_id = connection.execute(
            """INSERT INTO users(username,password,full_name,role,active,permissions)
               VALUES ('delta-user','fixture','Delta User','Receptionist',1,?)""",
            (json.dumps({"admissions": True}),),
        ).lastrowid
        student_id = _insert_student(connection)
        connection.commit()
    finally:
        connection.close()
    secret = b"live-permission-secret-0000000000000000"
    store = ERPSQLiteRelayStore(
        erp, b"legacy-internal-ack-secret-0000000000",
        lambda entry, envelope, connection: "student:1",
        is_admin=lambda user: False, clock=lambda: now,
    )
    store.register_device("device-a", str(user_id), now=now)
    store.enroll_key("device-a", b"upload-secret-00000000000000000000000", now=now)
    store.enroll_ack_key("device-a", secret, now=now, expires_at=now + 3600)
    remote = MemoryRelayTransport()
    worker = LaptopRelayTransport(
        remote, store, tmp_path / "relay-state", clock=lambda: now,
        delta_authorizer=store.device_entity_allowed,
    )
    assert worker.publish_deltas_once().changes == 1
    existing_paths = {item.path for item in remote.list_page(
        DELTA_FOLDER + "/device-a", page_size=100,
    ).items}
    connection = database.get_db()
    try:
        connection.execute("UPDATE users SET permissions=? WHERE id=?", (json.dumps({}), user_id))
        connection.commit()
    finally:
        connection.close()
    revoked = worker.publish_deltas_once()
    assert revoked.baselines == 1 and revoked.changes == 0
    new_batches = [decode_delta_batch(remote.stored_bytes(item.path), expected_path=item.path)
                   for item in remote.list_page(DELTA_FOLDER + "/device-a", page_size=100).items
                   if item.path not in existing_paths]
    assert len(new_batches) == 1 and new_batches[0].baseline
    assert new_batches[0].changes == ()


def test_production_run_once_with_fake_file_transport(erp, tmp_path):
    now = int(time.time())
    secret = b"run-once-delta-secret-000000000000000000"
    store = SQLiteRelayServer(
        erp, b"legacy-internal-ack-secret-0000000000",
        lambda entry, envelope, connection: "student:1", clock=lambda: now,
    )
    _enroll(store, "device-a", secret, now=now)
    connection = database.get_db()
    try:
        _insert_student(connection)
        connection.commit()
    finally:
        connection.close()
    worker = LaptopRelayTransport(
        MemoryRelayTransport(), store, tmp_path / "relay-state", clock=lambda: now,
        delta_authorizer=lambda device_id, entity: entity == "student",
    )
    report = sync_worker.run_once(worker=worker)
    assert report.mode == "live" and not report.errors
    assert report.poll.examined == 0
    assert report.deltas.batches == 1 and report.deltas.changes == 1


def test_production_run_once_uses_fake_worker_and_sanitizes_failures(monkeypatch):
    class FakeWorker:
        def __init__(self):
            self.calls = []

        def poll_once(self, *, max_journals):
            self.calls.append(("poll", max_journals))
            return RelayPollResult(examined=1, applied=1, acknowledged=1)

        def publish_deltas_once(self):
            self.calls.append(("deltas",))
            return RelayDeltaPublishResult(batches=1, changes=2)

    fake = FakeWorker()
    report = sync_worker.run_once(worker=fake, max_journals=7)
    assert report.mode == "live"
    assert fake.calls == [("poll", 7), ("deltas",)]
    assert report.as_dict()["poll"]["applied"] == 1
    assert report.as_dict()["deltas"]["changes"] == 2

    class BrokenWorker(FakeWorker):
        def poll_once(self, *, max_journals):
            raise RuntimeError("Bearer super-secret-token")

    broken = sync_worker.run_once(worker=BrokenWorker()).as_dict()
    assert broken["errors"] == ["relay_runtime_error"]
    assert "super-secret-token" not in str(broken)

    monkeypatch.setattr(sync_worker, "_connected_onedrive_client", lambda client=None: None)
    called = []
    dry = sync_worker.run_once(
        store=object(), data_dir="unused",
        worker_factory=lambda store, path: called.append(path),
    )
    assert dry.mode == "dry_run" and dry.reason == "onedrive_not_connected"
    assert called == []


class _MonkeyPatch:
    def __init__(self):
        self._patchers = []

    def setattr(self, target, name, value):
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self._patchers.append(patcher)

    def setenv(self, name, value):
        patcher = mock.patch.dict(os.environ, {name: value})
        patcher.start()
        self._patchers.append(patcher)

    def undo(self):
        for patcher in reversed(self._patchers):
            patcher.stop()


def _run_with_fixtures(function):
    from contextlib import ExitStack

    parameters = inspect.signature(function).parameters
    with tempfile.TemporaryDirectory(prefix="namaste-relay-delta-") as temp:
        tmp_path = Path(temp)
        monkeypatch = _MonkeyPatch()
        try:
            with ExitStack() as stack:
                if "erp" in parameters:
                    stack.enter_context(mock.patch.object(database, "BASE_DIR", str(tmp_path)))
                    stack.enter_context(mock.patch.object(
                        database, "DB_PATH", str(tmp_path / "erp.db"),
                    ))
                    stack.enter_context(mock.patch.dict(
                        os.environ, {"NAMASTE_BUDDHA_DATA_DIR": str(tmp_path)},
                    ))
                    database.init_db()
                arguments = {}
                if "erp" in parameters:
                    arguments["erp"] = tmp_path / "erp.db"
                if "tmp_path" in parameters:
                    arguments["tmp_path"] = tmp_path
                if "monkeypatch" in parameters:
                    arguments["monkeypatch"] = monkeypatch
                function(**arguments)
        finally:
            monkeypatch.undo()


def load_tests(loader, tests, pattern):
    for name, function in inspect.getmembers(sys.modules[__name__], inspect.isfunction):
        if name.startswith("test_"):
            tests.addTest(unittest.FunctionTestCase(
                lambda function=function: _run_with_fixtures(function),
                description=name,
            ))
    return tests


if __name__ == "__main__":
    unittest.main()
