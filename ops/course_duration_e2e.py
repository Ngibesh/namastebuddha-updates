"""Isolated end-to-end checks for editable Mero package durations.

The real API and desktop persistence helpers run against a freshly initialized
temporary database. An existing authoritative Mero package is selected from
that database; no package is created for the duration probe. The checks cover
integer durations at both range boundaries and a custom value, enrollment end
dates, invalid input, selectors, and permanent deletion tombstones.

The production database, credentials, documents, and cloud configuration are
never opened. Every fixture row and generated file is removed with its
TemporaryDirectory. Run with the bundled interpreter, for example:

    apk/devtools/python/python.exe -B ops/course_duration_e2e.py
"""
from __future__ import annotations

import contextlib
import datetime as dt
import gc
import os
from pathlib import Path
import secrets
import sys
import tempfile
import time
import traceback
from types import SimpleNamespace
from typing import Any, Iterator

ROOT = Path(__file__).resolve().parents[1]
PRODUCTION_DB = (ROOT / "erp.db").resolve()
VALID_DURATIONS = (1, 63, 3650)
START_DATE = dt.date(2026, 2, 1)
TEMP_PREFIX = "namaste-course-duration-e2e-"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def isolated_database_path(path: str | os.PathLike[str], root: Path) -> Path:
    """Accept only this run's <temporary-root>/erp.db, never the production DB."""
    candidate = Path(path).expanduser().resolve()
    temporary_root = Path(root).expanduser().resolve()
    require(candidate != PRODUCTION_DB, "refusing to use the production ERP database")
    try:
        relative = candidate.relative_to(temporary_root)
    except ValueError as exc:
        raise AssertionError("database path is outside the temporary fixture") from exc
    require(relative.parts == ("erp.db",), "database must be erp.db directly in the temporary root")
    return candidate


def _require_temp_binding(value: str | os.PathLike[str], root: Path, label: str) -> None:
    path = Path(value).expanduser().resolve()
    require(path != PRODUCTION_DB, f"{label} points at the production database")
    try:
        path.relative_to(root)
    except ValueError as exc:
        raise AssertionError(f"{label} points outside the temporary fixture: {path}") from exc


def assert_isolated_bindings(modules: SimpleNamespace, root: Path) -> Path:
    """Fail closed if an import-bound application path can reach production data."""
    configured_root = Path(os.environ.get("NAMASTE_BUDDHA_DATA_DIR", "")).resolve()
    require(configured_root == root, "NAMASTE_BUDDHA_DATA_DIR is not the temporary fixture")
    db_path = isolated_database_path(modules.database.DB_PATH, root)
    bindings = (
        ("database.BASE_DIR", modules.database.BASE_DIR),
        ("invoices.APP_DIR", modules.invoices.APP_DIR),
        ("invoices.INVOICE_DIR", modules.invoices.INVOICE_DIR),
        ("receipts.APP_DIR", modules.receipts.APP_DIR),
        ("receipts.RECEIPT_DIR", modules.receipts.RECEIPT_DIR),
        ("admission_form.APP_DIR", modules.admission_form.APP_DIR),
        ("admission_form.FORM_DIR", modules.admission_form.FORM_DIR),
        ("onedrive_sync.APP_DIR", modules.onedrive_sync.APP_DIR),
        ("onedrive_sync.CONFIG_PATH", modules.onedrive_sync.CONFIG_PATH),
        ("onedrive_sync.TOKEN_DIR", modules.onedrive_sync.TOKEN_DIR),
        ("cloud_backup.APP_DIR", modules.cloud_backup.APP_DIR),
        ("cloud_backup.CONFIG_PATH", modules.cloud_backup.CONFIG_PATH),
        ("cloud_backup.TOKEN_DIR", modules.cloud_backup.TOKEN_DIR),
        ("cloud_backup.DEFAULT_CLIENT_PATH", modules.cloud_backup.DEFAULT_CLIENT_PATH),
        ("server.DB_PATH", modules.server.DB_PATH),
        ("server.INVOICE_DIR", modules.server.INVOICE_DIR),
        ("main.DB_PATH", modules.main.DB_PATH),
        ("main.CLOUD_TOKEN_DIR", modules.main.CLOUD_TOKEN_DIR),
    )
    for label, value in bindings:
        _require_temp_binding(value, root, label)
    return db_path


@contextlib.contextmanager
def project_fixture() -> Iterator[SimpleNamespace]:
    """Import the application only after redirecting all data paths to a temp dir."""
    temporary = tempfile.TemporaryDirectory(prefix=TEMP_PREFIX)
    root = Path(temporary.name).resolve()
    old_data_dir = os.environ.get("NAMASTE_BUDDHA_DATA_DIR")
    old_sys_path = sys.path[:]
    old_dont_write_bytecode = sys.dont_write_bytecode
    client = None
    try:
        os.environ["NAMASTE_BUDDHA_DATA_DIR"] = str(root)
        sys.dont_write_bytecode = True
        sys.path.insert(0, str(ROOT))

        # These imports can create directories or bind path constants. The
        # environment override must therefore be in place before the first one.
        import database
        import invoices
        import receipts
        import admission_form
        import onedrive_sync
        import cloud_backup
        import server
        import main
        from fastapi.testclient import TestClient

        modules = SimpleNamespace(
            database=database,
            invoices=invoices,
            receipts=receipts,
            admission_form=admission_form,
            onedrive_sync=onedrive_sync,
            cloud_backup=cloud_backup,
            server=server,
            main=main,
        )
        db_path = assert_isolated_bindings(modules, root)
        database.init_db()
        db_path = assert_isolated_bindings(modules, root)

        token = "qa-duration-" + secrets.token_urlsafe(24)
        conn = database.get_db()
        try:
            user_id = conn.execute(
                """INSERT INTO users(username,password,full_name,role,active,permissions)
                   VALUES(?,?,?,?,1,'{}')""",
                ("qa-duration-admin", "fixture-only", "Course Duration E2E", "Admin"),
            ).lastrowid
            conn.execute(
                """INSERT INTO api_sessions(token_hash,user_id,device_name,created_at,expires_at)
                   VALUES(?,?,?,?,?)""",
                (
                    server._hash_token(token), user_id, "course-duration-e2e",
                    "2026-01-01T00:00:00", "2999-01-01T00:00:00",
                ),
            )
            conn.commit()
        finally:
            conn.close()

        client = TestClient(server.app, base_url="https://erp.example.test")
        yield SimpleNamespace(
            root=root, db_path=db_path, client=client, token=token,
            headers={"Authorization": "Bearer " + token}, **vars(modules),
        )
    finally:
        if client is not None:
            client.close()
            client = None
        sys.path[:] = old_sys_path
        sys.dont_write_bytecode = old_dont_write_bytecode
        if old_data_dir is None:
            os.environ.pop("NAMASTE_BUDDHA_DATA_DIR", None)
        else:
            os.environ["NAMASTE_BUDDHA_DATA_DIR"] = old_data_dir
        gc.collect()
        for attempt in range(20):
            try:
                temporary.cleanup()
                break
            except PermissionError:
                gc.collect()
                if attempt == 19:
                    raise
                time.sleep(0.05)


def request_json(
    client: Any, method: str, path: str, headers: dict[str, str],
    expected: int | tuple[int, ...] = 200, **kwargs: Any,
) -> Any:
    response = client.request(method, path, headers=headers, **kwargs)
    expected_statuses = (expected,) if isinstance(expected, int) else expected
    require(
        response.status_code in expected_statuses,
        f"{method} {path}: expected {expected_statuses}, got {response.status_code}: {response.text[:400]}",
    )
    return response.json()


def course_row(conn: Any, course_id: int) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM courses WHERE id=?", (course_id,)).fetchone()
    require(row is not None, f"course {course_id} is missing instead of tombstoned")
    return dict(row)


def enrollment_rows(conn: Any) -> list[dict[str, Any]]:
    return [dict(row) for row in conn.execute("SELECT * FROM student_courses ORDER BY id")]


def catalogue_course(client: Any, headers: dict[str, str], course_id: int) -> dict[str, Any] | None:
    payload = request_json(client, "GET", "/api/courses", headers)
    return next((row for row in payload["courses"] if int(row["id"]) == course_id), None)


def assert_desktop_selector(fixture: SimpleNamespace, course_id: int, name: str, present: bool) -> None:
    conn = fixture.database.get_db()
    try:
        selected_ids = [int(row[0]) for row in fixture.main.selectable_mero_course_rows(conn)]
        packages = fixture.main.suggest_packages(name, limit=100)
        courses = fixture.main.suggest_courses(name, limit=100)
    finally:
        conn.close()
    require((course_id in selected_ids) is present, "desktop course selector has the wrong membership")
    require((name in packages) is present, "desktop package selector has the wrong membership")
    require(any(item.startswith(f"{course_id}:") for item in courses) is present,
            "desktop enrollment selector has the wrong membership")


def assert_stored_duration(fixture: SimpleNamespace, course_id: int, days: int) -> None:
    conn = fixture.database.get_db()
    try:
        row = conn.execute(
            "SELECT duration_days,typeof(duration_days),active,deleted FROM courses WHERE id=?",
            (course_id,),
        ).fetchone()
    finally:
        conn.close()
    require(row is not None and tuple(row) == (days, "integer", 1, 0),
            f"duration {days} was not persisted as an active integer: {tuple(row) if row else None}")


def exercise_contracts(fixture: SimpleNamespace) -> dict[str, Any]:
    database = fixture.database
    main = fixture.main
    client = fixture.client
    headers = fixture.headers

    catalogue = request_json(client, "GET", "/api/courses", headers)["courses"]
    candidates = [
        row for row in catalogue
        if row.get("selectable")
        and database.find_mero_package_identity(row.get("name"), row.get("type")) is not None
    ]
    require(candidates, "temporary database has no selectable authoritative Mero package")
    selected = next((row for row in candidates if row.get("name") == "Car - 7 days"), candidates[0])
    course_id = int(selected["id"])
    name = str(selected["name"])
    course_type = str(selected["type"])
    spec = database.find_mero_package_identity(name, course_type)
    require(spec is not None, "selected package is not in the authoritative Mero catalogue")
    conn = database.get_db()
    try:
        original = course_row(conn, course_id)
    finally:
        conn.close()
    require(int(original["active"]) == 1 and int(original["deleted"] or 0) == 0,
            "selected package was not an existing live row")
    print(f"SELECTED existing Mero package id={course_id} name={name!r} duration={original['duration_days']}")

    conn = database.get_db()
    try:
        student_id = conn.execute(
            "INSERT INTO students(admission_no,name,status) VALUES(?,?,'Active')",
            ("QA-DURATION-" + secrets.token_hex(4), "QA Duration Enrollment"),
        ).lastrowid
        conn.commit()
    finally:
        conn.close()

    enrollment_ids: list[int] = []
    for days in VALID_DURATIONS:
        before_enrollments_conn = database.get_db()
        try:
            before_enrollments = enrollment_rows(before_enrollments_conn)
        finally:
            before_enrollments_conn.close()

        request_json(
            client, "PATCH", f"/api/courses/{course_id}", headers,
            json={"duration_days": days},
        )
        assert_stored_duration(fixture, course_id, days)
        current = catalogue_course(client, headers, course_id)
        require(current is not None and int(current["duration_days"]) == days and current["selectable"],
                f"API catalogue did not retain selectable duration {days}")
        assert_desktop_selector(fixture, course_id, name, True)

        enrollment = request_json(
            client, "POST", "/api/enrollments", headers, expected=201,
            json={
                "student_id": student_id, "course_id": course_id,
                "start_date": START_DATE.isoformat(), "end_date": "",
                "idempotency_key": "duration-" + secrets.token_hex(8),
            },
        )
        enrollment_id = int(enrollment["id"])
        enrollment_ids.append(enrollment_id)
        expected_end = (START_DATE + dt.timedelta(days=days)).isoformat()
        conn = database.get_db()
        try:
            stored = conn.execute(
                "SELECT start_date,end_date FROM student_courses WHERE id=?", (enrollment_id,),
            ).fetchone()
            after_enrollments = enrollment_rows(conn)
        finally:
            conn.close()
        require(stored is not None and tuple(stored) == (START_DATE.isoformat(), expected_end),
                f"new enrollment did not use duration {days}: {tuple(stored) if stored else None}")
        require(after_enrollments[:-1] == before_enrollments,
                "editing duration rewrote an existing enrollment")
        api_enrollments = request_json(client, "GET", "/api/enrollments", headers)["enrollments"]
        api_row = next(row for row in api_enrollments if int(row["id"]) == enrollment_id)
        require(api_row["end_date"] == expected_end, "enrollment API returned the wrong end date")
        print(f"PASS API integer duration {days}: persisted, selectable, end_date={expected_end}")

    # The desktop passes entry-widget strings into this real persistence helper.
    conn = database.get_db()
    try:
        current = course_row(conn, course_id)
        saved_name = main.save_driving_package(
            conn, course_id=course_id, name=f"  {name.upper()}  ", course_type=course_type.upper(),
            duration_days="63", fee=current["fee"], description=current["description"],
            active=1, issued_by="Course Duration E2E Desktop",
        )
        conn.commit()
    finally:
        conn.close()
    require(saved_name == name, "desktop helper changed the authoritative package identity")
    assert_stored_duration(fixture, course_id, 63)
    assert_desktop_selector(fixture, course_id, name, True)
    require(catalogue_course(client, headers, course_id)["duration_days"] == 63,
            "desktop duration edit was not visible through the API")
    print("PASS desktop helper: string '63' persisted without reverting to catalogue duration")

    # Admission with a package uses the same duration to create its enrollment.
    admission = request_json(
        client, "POST", "/api/students", headers, expected=201,
        json={
            "admission_no": "QA-DURATION-ADMISSION-" + secrets.token_hex(3),
            "name": "QA Duration Admission", "phone": "", "course_id": course_id,
            "package_name": "", "admission_date": START_DATE.isoformat(),
            "admission_amount": 0, "discount_amount": 0, "advance_amount": 0,
        },
    )
    admission_enrollment_id = int(admission["enrollment_id"])
    expected_admission_end = (START_DATE + dt.timedelta(days=63)).isoformat()
    conn = database.get_db()
    try:
        admitted_dates = conn.execute(
            "SELECT start_date,end_date FROM student_courses WHERE id=?", (admission_enrollment_id,),
        ).fetchone()
    finally:
        conn.close()
    require(tuple(admitted_dates) == (START_DATE.isoformat(), expected_admission_end),
            "package admission did not derive its enrollment end date from the custom duration")
    print(f"PASS package admission: new enrollment end_date={expected_admission_end}")

    invalid_api_values = (
        (0, 400), (-1, 400), (3651, 400), (None, 400),
        ("63", 422), ("not-a-number", 422), (63.5, 422), (63.0, 422),
        (True, 422), (False, 422), ([], 422), ({}, 422),
    )
    conn = database.get_db()
    try:
        baseline_course = course_row(conn, course_id)
        baseline_enrollments = enrollment_rows(conn)
        baseline_course_count = conn.execute("SELECT COUNT(*) FROM courses").fetchone()[0]
    finally:
        conn.close()
    for value, expected_status in invalid_api_values:
        request_json(
            client, "PATCH", f"/api/courses/{course_id}", headers,
            expected=expected_status, json={"duration_days": value},
        )
        conn = database.get_db()
        try:
            require(course_row(conn, course_id) == baseline_course,
                    f"invalid API duration {value!r} modified the package")
            require(enrollment_rows(conn) == baseline_enrollments,
                    f"invalid API duration {value!r} modified enrollment history")
            require(conn.execute("SELECT COUNT(*) FROM courses").fetchone()[0] == baseline_course_count,
                    f"invalid API duration {value!r} created a package")
        finally:
            conn.close()
        print(f"PASS reject API duration {value!r}: HTTP {expected_status}, package unchanged")

    invalid_desktop_values = (0, -1, 3651, None, "", "bad", "63.5", 63.5, True, False)
    for value in invalid_desktop_values:
        conn = database.get_db()
        try:
            try:
                main.save_driving_package(
                    conn, course_id=course_id, name=name, course_type=course_type,
                    duration_days=value, fee=baseline_course["fee"],
                    description=baseline_course["description"], active=1,
                    issued_by="Course Duration E2E Desktop",
                )
            except ValueError:
                conn.rollback()
            else:
                raise AssertionError(f"desktop helper accepted invalid duration {value!r}")
            require(course_row(conn, course_id) == baseline_course,
                    f"invalid desktop duration {value!r} modified the package")
            require(enrollment_rows(conn) == baseline_enrollments,
                    f"invalid desktop duration {value!r} modified enrollment history")
        finally:
            conn.close()
        print(f"PASS reject desktop duration {value!r}: package unchanged")

    # Desktop activation must preserve a valid custom duration.
    conn = database.get_db()
    try:
        main.set_driving_package_active(conn, course_id, 0, "Course Duration E2E Desktop")
        main.set_driving_package_active(conn, course_id, 1, "Course Duration E2E Desktop")
        conn.commit()
    finally:
        conn.close()
    assert_stored_duration(fixture, course_id, 63)
    print("PASS desktop deactivate/reactivate: custom duration 63 preserved")

    conn = database.get_db()
    try:
        before_delete_enrollments = enrollment_rows(conn)
        audit_before_delete = conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]
    finally:
        conn.close()
    deleted = request_json(client, "DELETE", f"/api/courses/{course_id}", headers)
    require(deleted.get("deleted") == "archived", "DELETE did not report archival")
    conn = database.get_db()
    try:
        tombstone = course_row(conn, course_id)
        audit_after_delete = conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]
    finally:
        conn.close()
    require(int(tombstone["deleted"]) == 1 and int(tombstone["active"]) == 0,
            "DELETE did not leave an inactive tombstone row")
    require(audit_after_delete == audit_before_delete + 1, "DELETE did not record exactly one audit event")
    require(catalogue_course(client, headers, course_id) is None,
            "deleted package remains in the default API catalogue")
    archived = request_json(client, "GET", "/api/courses?include_deleted=1", headers)["courses"]
    archived_row = next(row for row in archived if int(row["id"]) == course_id)
    require(int(archived_row["deleted"]) == 1 and not archived_row["selectable"],
            "archived package is not an unselectable tombstone")
    assert_desktop_selector(fixture, course_id, name, False)
    for kind in ("course", "package"):
        suggestions = request_json(
            client, "GET", "/api/suggest", headers, params={"kind": kind, "q": name},
        )["suggestions"]
        require(not any(item.get("label") == name for item in suggestions),
                f"deleted package remains in {kind} suggestions")
    conn = database.get_db()
    try:
        require(enrollment_rows(conn) == before_delete_enrollments,
                "deleting a package rewrote historical enrollments")
    finally:
        conn.close()
    history = request_json(client, "GET", "/api/enrollments", headers)["enrollments"]
    require({int(row["id"]) for row in history} == {row["id"] for row in before_delete_enrollments},
            "deleted package history disappeared from the enrollment API")
    print("PASS DELETE: inactive tombstone, hidden selectors, historical enrollments preserved")

    def assert_tombstone_unchanged() -> None:
        conn = database.get_db()
        try:
            require(course_row(conn, course_id) == tombstone, "deleted package row was modified or restored")
            require(enrollment_rows(conn) == before_delete_enrollments,
                    "restoration attempt modified enrollment history")
        finally:
            conn.close()

    request_json(
        client, "PATCH", f"/api/courses/{course_id}", headers, expected=409,
        json={"duration_days": 45, "active": 1},
    )
    assert_tombstone_unchanged()
    request_json(
        client, "POST", "/api/courses", headers, expected=409,
        json={"name": name, "type": course_type, "duration_days": spec["duration_days"]},
    )
    assert_tombstone_unchanged()
    conn = database.get_db()
    try:
        for operation in ("save", "activate"):
            try:
                if operation == "save":
                    main.save_driving_package(
                        conn, course_id=course_id, name=name, course_type=course_type,
                        duration_days=63, fee=tombstone["fee"],
                        description=tombstone["description"], active=1,
                        issued_by="Course Duration E2E Desktop",
                    )
                else:
                    main.set_driving_package_active(conn, course_id, 1, "Course Duration E2E Desktop")
            except ValueError:
                conn.rollback()
            else:
                raise AssertionError(f"desktop {operation} restored a deleted package")
        require(course_row(conn, course_id) == tombstone, "desktop restoration changed the tombstone")
        require(conn.execute(
            "SELECT COUNT(*) FROM courses WHERE id=?", (course_id,),
        ).fetchone()[0] == 1, "tombstone row was hard-deleted")
    finally:
        conn.close()
    request_json(
        client, "POST", "/api/enrollments", headers, expected=400,
        json={"student_id": student_id, "course_id": course_id, "start_date": START_DATE.isoformat()},
    )
    conn = database.get_db()
    try:
        student_count = conn.execute("SELECT COUNT(*) FROM students").fetchone()[0]
    finally:
        conn.close()
    request_json(
        client, "POST", "/api/students", headers, expected=400,
        json={"name": "QA Deleted Package Admission", "course_id": course_id,
              "admission_date": START_DATE.isoformat()},
    )
    conn = database.get_db()
    try:
        require(conn.execute("SELECT COUNT(*) FROM students").fetchone()[0] == student_count,
                "rejected admission created a student")
    finally:
        conn.close()
    assert_tombstone_unchanged()
    print("PASS restoration rejected: API edit/create/enroll/admit and desktop save/activate")

    request_json(client, "DELETE", f"/api/courses/{course_id}", headers)
    conn = database.get_db()
    try:
        require(course_row(conn, course_id) == tombstone, "DELETE replay rewrote the original tombstone")
        require(conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0] == audit_after_delete,
                "DELETE replay duplicated the audit event")

        # Model restart and Mero synchronization. Neither may resurrect the row.
        database.init_db()
        _, added = database.ensure_mero_courses(conn)
        conn.commit()
        require(added == 0, "Mero synchronization recreated a tombstoned package")
        require(course_row(conn, course_id) == tombstone, "restart or Mero sync restored the tombstone")
        require(enrollment_rows(conn) == before_delete_enrollments,
                "restart or Mero sync rewrote enrollment history")
    finally:
        conn.close()
    require(catalogue_course(client, headers, course_id) is None,
            "package reappeared in the catalogue after restart/sync")
    assert_desktop_selector(fixture, course_id, name, False)
    assert_tombstone_unchanged()
    print("PASS permanent tombstone: DELETE replay, init_db, and Mero sync cannot restore it")

    return {
        "course_id": course_id,
        "package": name,
        "valid_durations": list(VALID_DURATIONS),
        "invalid_api_values": len(invalid_api_values),
        "invalid_desktop_values": len(invalid_desktop_values),
        "enrollment_ids": enrollment_ids + [admission_enrollment_id],
    }


def run_checks() -> dict[str, Any]:
    with project_fixture() as fixture:
        summary = exercise_contracts(fixture)
        temporary_root = fixture.root
    require(not temporary_root.exists(), f"temporary fixture was not removed: {temporary_root}")
    summary["temporary_root"] = str(temporary_root)
    summary["cleaned"] = True
    return summary


def main() -> int:
    try:
        summary = run_checks()
    except Exception as exc:
        print(f"RESULT FAIL {type(exc).__name__}: {exc}")
        traceback.print_exc()
        return 1
    print(f"TEMPORARY_DB {Path(summary['temporary_root']) / 'erp.db'}")
    print("TEMP_CLEANUP PASS: temporary database, sessions, enrollments, and documents removed")
    print(
        "RESULT PASS "
        f"package={summary['package']!r} durations={summary['valid_durations']} "
        f"invalid_api={summary['invalid_api_values']} invalid_desktop={summary['invalid_desktop_values']} "
        "tombstone=permanent"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
