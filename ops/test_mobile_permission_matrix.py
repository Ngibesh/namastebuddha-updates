#!/usr/bin/env python3
"""Isolated behavioral checks for mobile/API permission mismatches.

Run directly with the project's Python runtime.  The harness creates a disposable
SQLite database, starts ReceiptServer on an ephemeral loopback port, seeds only
synthetic bearer sessions, and exercises the real mobile page in headless Chrome.
It reports the current authorization behavior against desktop-compatible rules.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import unittest
import urllib.error
import urllib.request
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable

# Application imports must never leave bytecode in the source tree.
sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
LOG_PATH = ROOT / "ops" / "mobile_permission_matrix.log"
PRODUCTION_DB = ROOT / "erp.db"
CHROME_CANDIDATES = (
    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
)


@dataclass
class Outcome:
    ok: bool
    detail: str = ""
    value: Any = None


@dataclass
class Result:
    name: str
    status: str
    detail: str


class Reporter:
    def __init__(self) -> None:
        self.results: list[Result] = []
        self._secrets: set[str] = set()
        self.started = _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")

    def protect(self, *values: Any) -> None:
        for value in values:
            if value:
                self._secrets.add(str(value))

    def clean(self, value: Any) -> str:
        text = str(value)
        for secret in sorted(self._secrets, key=len, reverse=True):
            if secret:
                text = text.replace(secret, "<redacted>")
        text = re.sub(
            r"(?i)(authorization[\"']?\s*[:=]\s*[\"']?bearer\s+)[A-Za-z0-9._~+/=-]+",
            r"\1<redacted>",
            text,
        )
        text = re.sub(r"(?i)(password[\"']?\s*[:=]\s*)[^,\s}]+", r"\1<redacted>", text)
        return text.replace("\r", " ").replace("\n", " | ")

    def check(self, name: str, ok: bool, detail: str = "") -> None:
        status = "PASS" if ok else "FAIL"
        self._record(name, status, detail)

    def skip(self, name: str, detail: str) -> None:
        self._record(name, "NOT RUN", detail)

    def _record(self, name: str, status: str, detail: str) -> None:
        result = Result(self.clean(name), status, self.clean(detail))
        self.results.append(result)
        print(f"{result.status} | {result.name} | {result.detail}", flush=True)

    def test(self, name: str, fn: Callable[[], Outcome]) -> Any:
        try:
            outcome = fn()
            if not isinstance(outcome, Outcome):
                raise TypeError("test callback did not return Outcome")
            self._record(name, "PASS" if outcome.ok else "FAIL", outcome.detail)
            return outcome.value if outcome.ok else None
        except Exception as exc:
            self._record(name, "FAIL", f"{type(exc).__name__}: {exc}")
            return None

    def counts(self) -> tuple[int, int, int, int]:
        total = len(self.results)
        passed = sum(item.status == "PASS" for item in self.results)
        failed = sum(item.status == "FAIL" for item in self.results)
        skipped = sum(item.status == "NOT RUN" for item in self.results)
        return total, passed, failed, skipped

    def finish(self) -> int:
        total, passed, failed, skipped = self.counts()
        lines = [
            "Namaste Buddha mobile permission matrix - current source verification",
            f"Started UTC: {self.started}",
            f"Finished UTC: {_dt.datetime.now(_dt.timezone.utc).isoformat(timespec='seconds')}",
            f"Application root: {ROOT}",
            "Isolation: temporary NAMASTE_BUDDHA_DATA_DIR; ephemeral loopback HTTP; synthetic users/tokens only.",
            "The production erp.db was never opened. Receipt tunnel probing was redirected to the temporary folder.",
            "UI: real headless Chrome/CDP; external requests and bundled seed.json were blocked.",
            "Verification used the current application source; this harness does not modify application files.",
            "",
            "CHECKS",
        ]
        for item in self.results:
            lines.append(f"{item.status} | {item.name} | {item.detail}")

        failures = [item for item in self.results if item.status == "FAIL"]
        lines.extend(["", "FAILURES"])
        if not failures:
            lines.append("None")
        for item in failures:
            lines.append(f"{item.name} | {item.detail}")

        lines.extend(["", "ROOT_CAUSE_NOTES"])
        if failures:
            lines.append("Inspect the exact failed checks above against the current application source.")
        else:
            lines.append("None; all behavioral checks passed against the current application source.")
        lines.extend(
            [
                "",
                f"TOTAL {total} PASS {passed} FAIL {failed} NOT RUN {skipped}",
                f"EXIT_CODE {1 if failed else 0}",
                "",
            ]
        )
        LOG_PATH.write_text("\n".join(lines), encoding="utf-8")
        print(f"TOTAL {total} PASS {passed} FAIL {failed} NOT RUN {skipped}", flush=True)
        print(f"LOG {LOG_PATH}", flush=True)
        return 1 if failed else 0


@dataclass
class Session:
    username: str
    role: str
    user_id: int
    token: str = field(repr=False)
    user: dict[str, Any] = field(default_factory=dict)


@dataclass
class HttpResponse:
    status: int
    data: Any


class Api:
    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def request(
        self,
        session: Session,
        method: str,
        path: str,
        payload: Any = None,
        idempotency_key: str | None = None,
        timeout: float = 30.0,
    ) -> HttpResponse:
        headers = {
            "Accept": "application/json",
            "Authorization": "Bearer " + session.token,
            "User-Agent": "NamasteBuddha-Isolated-Permission-Matrix/1.0",
        }
        body = None
        if payload is not None:
            body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        request = urllib.request.Request(
            self.base_url + path, data=body, headers=headers, method=method.upper()
        )
        try:
            with self.opener.open(request, timeout=timeout) as response:
                raw = response.read(1_000_000)
                status = response.status
        except urllib.error.HTTPError as exc:
            status = exc.code
            raw = exc.read(1_000_000)
            exc.close()
        except Exception as exc:
            raise RuntimeError(f"local HTTP {method} {path} failed: {type(exc).__name__}: {exc}") from exc
        try:
            data = json.loads(raw.decode("utf-8")) if raw else None
        except Exception:
            data = {"raw_length": len(raw)}
        return HttpResponse(status, data)


def response_detail(data: Any) -> str:
    if isinstance(data, dict):
        for key in ("detail", "message", "error", "receipt_error"):
            if data.get(key):
                return f"{key}={str(data[key])[:220]}"
        return "response_keys=" + ",".join(sorted(data.keys()))[:220]
    return f"response_type={type(data).__name__}"


def http_outcome(response: HttpResponse, expected: int, extra: str = "") -> Outcome:
    detail = f"HTTP {response.status} (expected {expected})"
    server_detail = response_detail(response.data)
    if server_detail:
        detail += "; " + server_detail
    if extra:
        detail += "; " + extra
    return Outcome(response.status == expected, detail, response.data)


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def db_one(database: Any, sql: str, args: tuple[Any, ...] = ()) -> dict[str, Any] | None:
    conn = sqlite3.connect(database.DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute(sql, args).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def db_all(database: Any, sql: str, args: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    conn = sqlite3.connect(database.DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(row) for row in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


def money_equal(actual: Any, expected: str) -> bool:
    from money import D

    return D(str(actual)) == D(expected)


def seed_fixture(reporter: Reporter, database: Any, server: Any, data_dir: Path) -> dict[str, Any]:
    now = _dt.datetime.now().isoformat(timespec="seconds")
    today = _dt.date.today().isoformat()
    roles = (
        ("admin", "Admin", {}),
        ("administrator", "Administrator", {}),
        ("super_administrator", "Super Administrator", {}),
        ("admissions_only", "Staff", {"admissions": True}),
        ("payments_only", "Staff", {"payments": True}),
        ("billing_only", "Staff", {"billing": True}),
        ("students_no_dashboard", "Staff", {"students": True}),
    )
    sessions: dict[str, Session] = {}
    conn = database.get_db()
    try:
        for key, role, permissions in roles:
            username = "qa_perm_" + key
            password = secrets.token_urlsafe(30)
            token = secrets.token_urlsafe(40)
            reporter.protect(password, token)
            cur = conn.execute(
                """INSERT INTO users(username,password,full_name,role,active,permissions,
                   blur_dashboard,must_change_password,password_algo,created_at)
                   VALUES(?,?,?,?,1,?,?,0,'bcrypt',?)""",
                (
                    username,
                    database.hash_password(password),
                    "QA " + role,
                    role,
                    json.dumps(permissions, separators=(",", ":")),
                    0,
                    now,
                ),
            )
            user_id = int(cur.lastrowid)
            expires = (_dt.datetime.now() + _dt.timedelta(days=1)).isoformat(timespec="seconds")
            conn.execute(
                """INSERT INTO api_sessions(token_hash,user_id,device_name,created_at,expires_at,last_used_at)
                   VALUES(?,?,?,?,?,?)""",
                (server._hash_token(token), user_id, "isolated-permission-matrix", now, expires, now),
            )
            sessions[key] = Session(
                username=username,
                role=role,
                user_id=user_id,
                token=token,
                user={
                    "id": user_id,
                    "username": username,
                    "full_name": "QA " + role,
                    "role": role,
                    "active": 1,
                    "permissions": permissions,
                    "blur_dashboard": False,
                },
            )

        course = conn.execute(
            "SELECT id FROM courses WHERE name='Car - 5 days' AND active=1 AND COALESCE(deleted,0)=0"
        ).fetchone()
        if not course:
            raise AssertionError("authoritative Car - 5 days fixture is missing")
        course_id = int(course["id"])
        student_ids: dict[str, int] = {}
        for key, admission_no in (
            ("payment", "QA-PERM-PAY"),
            ("billing", "QA-PERM-BILL"),
            ("guard", "QA-PERM-GUARD"),
        ):
            cur = conn.execute(
                """INSERT INTO students(admission_no,name,status,admission_date,created_at,updated_at)
                   VALUES(?,?,'Active',?,?,?)""",
                (admission_no, "QA " + key + " student", today, now, now),
            )
            student_ids[key] = int(cur.lastrowid)

        enrollment_ids: dict[str, int] = {}
        for key, total in (("payment", 9000.00), ("billing", 7000.00)):
            start = _dt.date.fromisoformat(today)
            end = start + _dt.timedelta(days=5)
            cur = conn.execute(
                """INSERT INTO student_courses(student_id,course_id,start_date,end_date,status,
                   fee,discount,total_fee,deposit,balance) VALUES(?,?,?,?,'Active',?,0,?,0,?)""",
                (student_ids[key], course_id, start.isoformat(), end.isoformat(), total, total, total),
            )
            enrollment_ids[key] = int(cur.lastrowid)
        conn.commit()
    finally:
        conn.close()

    hashes = [row["token_hash"] for row in db_all(database, "SELECT token_hash FROM api_sessions")]
    expected_hashes = {server._hash_token(session.token) for session in sessions.values()}
    users = db_all(database, "SELECT username FROM users")
    isolated = (
        Path(database.DB_PATH).resolve() == (data_dir / "erp.db").resolve()
        and Path(database.DB_PATH).resolve() != PRODUCTION_DB.resolve()
        and len(hashes) == len(sessions)
        and set(hashes) == expected_hashes
        and all(re.fullmatch(r"[0-9a-f]{64}", value or "") for value in hashes)
        and all(row["username"].startswith("qa_perm_") for row in users)
    )
    if not isolated:
        raise AssertionError("temporary database/session isolation guard failed")
    return {
        "sessions": sessions,
        "course_id": course_id,
        "student_ids": student_ids,
        "enrollment_ids": enrollment_ids,
        "today": today,
    }


def wait_for_server(api: Api, receipt_server: Any) -> None:
    deadline = time.monotonic() + 20
    last = "server did not become ready"
    while time.monotonic() < deadline:
        if receipt_server.error:
            raise RuntimeError("ReceiptServer failed: " + receipt_server.error)
        if receipt_server.server and receipt_server.server.started:
            try:
                response = api.request(Session("health", "Staff", 0, "not-a-real-token"), "GET", "/health", timeout=3)
                if response.status == 200:
                    return
                last = f"HTTP {response.status}"
            except Exception as exc:
                last = str(exc)
        time.sleep(0.05)
    raise RuntimeError("ReceiptServer readiness timeout: " + last)


def financial_snapshot(database: Any) -> dict[str, list[tuple[Any, ...]]]:
    tables = ("payments", "billing", "student_courses", "receipts", "audit_log", "sync_outbox")
    snapshot: dict[str, list[tuple[Any, ...]]] = {}
    conn = sqlite3.connect(database.DB_PATH, timeout=15)
    try:
        for table in tables:
            rows = conn.execute(f'SELECT * FROM "{table}" ORDER BY id').fetchall()
            snapshot[table] = [tuple(row) for row in rows]
    finally:
        conn.close()
    return snapshot


def snapshot_detail(before: dict[str, Any], after: dict[str, Any]) -> str:
    differences = [table for table in before if before[table] != after[table]]
    counts = ", ".join(f"{table}={len(after[table])}" for table in before)
    return f"table_rows[{counts}]; changed_tables={','.join(differences) or 'none'}"


DASHBOARD_INSPECT_JS = r"""
(() => {
  const visible = el => {
    if (!el) return false;
    const style = getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    return style.display !== 'none' && style.visibility !== 'hidden' &&
      Number(style.opacity || 1) !== 0 && rect.width > 0 && rect.height > 0;
  };
  const nav = document.querySelector('#bottom-nav button[data-nav="dashboard"]');
  const view = document.getElementById('view-dashboard');
  const active = document.querySelector('.view.active');
  return {
    route: state.route,
    nav_present: !!nav,
    nav_visible: visible(nav),
    nav_display: nav ? getComputedStyle(nav).display : 'absent',
    view_visible: visible(view),
    view_display: view ? getComputedStyle(view).display : 'absent',
    active_view: active ? active.id : '',
    visible_dashboard_navs: [...document.querySelectorAll('[data-nav="dashboard"]')].filter(visible).length
  };
})()
"""

FINANCIAL_INSPECT_JS = r"""
(() => {
  const visible = el => {
    if (!el) return false;
    const style = getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    return style.display !== 'none' && style.visibility !== 'hidden' &&
      Number(style.opacity || 1) !== 0 && rect.width > 0 && rect.height > 0;
  };
  const root = document.querySelector('#payments-list');
  return {
    route: state.route,
    rows: root ? root.querySelectorAll('.item').length : 0,
    read: root ? [...root.querySelectorAll('.receipt-btn')].filter(visible).length : 0,
    edit: root ? [...root.querySelectorAll('.pay-edit-btn')].filter(visible).length : 0,
    delete: root ? [...root.querySelectorAll('.pay-del-btn')].filter(visible).length : 0
  };
})()
"""

BILLING_INSPECT_JS = r"""
(() => {
  const visible = el => {
    if (!el) return false;
    const style = getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    return style.display !== 'none' && style.visibility !== 'hidden' &&
      Number(style.opacity || 1) !== 0 && rect.width > 0 && rect.height > 0;
  };
  const root = document.querySelector('#billing-list');
  return {
    route: state.route,
    rows: root ? root.querySelectorAll('.item').length : 0,
    read: root ? [...root.querySelectorAll('.inv-btn')].filter(visible).length : 0,
    edit: root ? [...root.querySelectorAll('.bill-edit-btn')].filter(visible).length : 0,
    delete: root ? [...root.querySelectorAll('.bill-del-btn')].filter(visible).length : 0
  };
})()
"""


class CDPError(RuntimeError):
    pass


class CDP:
    def __init__(self, websocket_url: str, server_port: int) -> None:
        import websocket

        self.ws = websocket.create_connection(
            websocket_url, timeout=15, suppress_origin=True
        )
        self.ws.settimeout(None)
        self.server_port = server_port
        self._condition = threading.Condition()
        self._send_lock = threading.Lock()
        self._next_id = 0
        self._responses: dict[int, dict[str, Any]] = {}
        self._events: deque[dict[str, Any]] = deque()
        self.runtime_errors: list[dict[str, Any]] = []
        self._reader_error: BaseException | None = None
        self._closed = False
        self.blocked = {"seed": 0, "external": 0, "service_worker": 0}
        self.blocked_urls: list[str] = []
        self._session_counter = 0
        self._thread = threading.Thread(target=self._reader, name="permission-matrix-cdp", daemon=True)
        self._thread.start()

    def _reader(self) -> None:
        try:
            while not self._closed:
                raw = self.ws.recv()
                if not raw:
                    break
                message = json.loads(raw)
                with self._condition:
                    if "id" in message:
                        self._responses[int(message["id"])] = message
                    else:
                        self._events.append(message)
                    self._condition.notify_all()
        except BaseException as exc:
            if not self._closed:
                with self._condition:
                    self._reader_error = exc
                    self._condition.notify_all()

    def _handle_fetch(self, event: dict[str, Any]) -> None:
        from urllib.parse import urlsplit

        params = event.get("params", {})
        request_id = params.get("requestId")
        url = params.get("request", {}).get("url", "")
        parsed = urlsplit(url)
        path = parsed.path.lower()
        allowed = (
            parsed.scheme == "http"
            and parsed.hostname in ("127.0.0.1", "localhost")
            and parsed.port == self.server_port
        )
        try:
            if path.endswith("/seed.json") or path == "/seed.json":
                self.blocked["seed"] += 1
                self.call(
                    "Fetch.failRequest",
                    {"requestId": request_id, "errorReason": "BlockedByClient"},
                    _drain=False,
                )
            elif path == "/sw.js":
                self.blocked["service_worker"] += 1
                self.call(
                    "Fetch.failRequest",
                    {"requestId": request_id, "errorReason": "BlockedByClient"},
                    _drain=False,
                )
            elif not allowed and parsed.scheme in ("http", "https"):
                self.blocked["external"] += 1
                if len(self.blocked_urls) < 20:
                    self.blocked_urls.append((parsed.hostname or "") + parsed.path)
                self.call(
                    "Fetch.failRequest",
                    {"requestId": request_id, "errorReason": "BlockedByClient"},
                    _drain=False,
                )
            else:
                self.call("Fetch.continueRequest", {"requestId": request_id}, _drain=False)
        except CDPError:
            # Navigation/reload can cancel an intercepted request before its reply.
            pass

    def _drain_events(self) -> None:
        while True:
            with self._condition:
                if not self._events:
                    return
                event = self._events.popleft()
            if event.get("method") == "Fetch.requestPaused":
                self._handle_fetch(event)
            elif event.get("method") == "Runtime.exceptionThrown":
                params = event.get("params", {})
                details = params.get("exceptionDetails", {})
                exception = details.get("exception", {})
                self.runtime_errors.append({
                    "text": details.get("text") or "JavaScript exception",
                    "description": exception.get("description") or "",
                    "url": exception.get("url") or details.get("url") or "",
                    "line": exception.get("lineNumber", details.get("lineNumber")),
                    "column": exception.get("columnNumber", details.get("columnNumber")),
                })
                if len(self.runtime_errors) > 200:
                    del self.runtime_errors[:-200]

    def clear_runtime_errors(self) -> None:
        self._drain_events()
        self.runtime_errors.clear()

    def runtime_error_snapshot(self) -> list[dict[str, Any]]:
        self._drain_events()
        return list(self.runtime_errors)

    def call(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        timeout: float = 20.0,
        _drain: bool = True,
    ) -> dict[str, Any]:
        if _drain:
            self._drain_events()
        with self._condition:
            self._next_id += 1
            request_id = self._next_id
        message = {"id": request_id, "method": method, "params": params or {}}
        with self._send_lock:
            self.ws.send(json.dumps(message, separators=(",", ":")))
        deadline = time.monotonic() + timeout
        while True:
            if _drain:
                self._drain_events()
            with self._condition:
                if request_id in self._responses:
                    response = self._responses.pop(request_id)
                    break
                if self._reader_error:
                    raise CDPError(f"CDP connection closed: {self._reader_error}")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise CDPError(f"CDP timeout for {method}")
                self._condition.wait(min(remaining, 0.25))
        if "error" in response:
            raise CDPError(f"{method}: {response['error'].get('message', 'CDP error')}")
        return response.get("result", {})

    def evaluate(self, expression: str, await_promise: bool = False) -> Any:
        result = self.call(
            "Runtime.evaluate",
            {
                "expression": expression,
                "returnByValue": True,
                "awaitPromise": await_promise,
            },
        )
        if "exceptionDetails" in result:
            details = result["exceptionDetails"]
            text = details.get("exception", {}).get("description") or details.get("text", "JS error")
            raise CDPError(str(text))
        return result.get("result", {}).get("value")

    def wait_eval(self, expression: str, label: str, timeout: float = 20.0) -> Any:
        deadline = time.monotonic() + timeout
        last_error = ""
        while time.monotonic() < deadline:
            try:
                value = self.evaluate(expression)
                if value:
                    return value
            except Exception as exc:
                last_error = str(exc)
            time.sleep(0.1)
        suffix = f"; last_error={last_error}" if last_error else ""
        raise CDPError(f"Timed out waiting for {label}{suffix}")

    def authenticate(self, base_url: str, session: Session) -> None:
        storage = json.dumps(
            {"server": base_url, "token": session.token, "user": session.user},
            separators=(",", ":"),
        )
        source = (
            "try { localStorage.clear(); const s = " + storage + ";"
            "localStorage.setItem('nb_server', s.server);"
            "localStorage.setItem('nb_token', s.token);"
            "localStorage.setItem('nb_user', JSON.stringify(s.user));"
            "} catch (e) {}"
        )
        self._session_counter += 1
        identifier = self.call(
            "Page.addScriptToEvaluateOnNewDocument", {"source": source}
        ).get("identifier")
        try:
            self.call(
                "Page.navigate",
                {"url": base_url + "/mobile?qa_session=" + str(self._session_counter)},
            )
            self.wait_eval(
                "document.readyState === 'complete' && document.body.classList.contains('logged-in') "
                f"&& state.user && Number(state.user.id) === {session.user_id} && state.route !== 'login'",
                f"mobile login for {session.username}",
                timeout=25,
            )
        except Exception as exc:
            try:
                snapshot = self.evaluate(
                    "(() => { let u=null; try { u=JSON.parse(localStorage.getItem('nb_user')||'null'); } catch(e) {}"
                    "return {ready:document.readyState, logged:document.body.classList.contains('logged-in'),"
                    "state_type:typeof state, user_id:typeof state==='undefined'?null:Number(state.user&&state.user.id||0),"
                    "route:typeof state==='undefined'?null:state.route, server:typeof state==='undefined'?null:state.server,"
                    "token_present:typeof state==='undefined'?false:!!state.token, stored_user_id:u?Number(u.id||0):null,"
                    "stored_server:localStorage.getItem('nb_server')}; })()"
                )
                raise CDPError(f"mobile login for {session.username} timed out; snapshot={json.dumps(snapshot, sort_keys=True)}") from exc
            except CDPError:
                raise
            except Exception:
                raise CDPError(f"mobile login for {session.username} timed out: {exc}") from exc
        finally:
            if identifier:
                try:
                    self.call("Page.removeScriptToEvaluateOnNewDocument", {"identifier": identifier})
                except CDPError:
                    pass

    def close(self) -> None:
        try:
            self.call("Browser.close", timeout=1, _drain=False)
        except Exception:
            pass
        self._closed = True
        # The browser can disappear before the reader observes EOF. Shut down
        # the owned socket explicitly so recv() cannot outlive this method.
        try:
            if self.ws.sock is not None:
                self.ws.sock.shutdown(socket.SHUT_RDWR)
        except Exception:
            pass
        try:
            self.ws.close(timeout=1)
        except Exception:
            pass
        self._thread.join(timeout=2)
        if self._thread.is_alive():
            raise RuntimeError("CDP websocket reader thread did not terminate")


class HeadlessBrowser:
    def __init__(self, temp_root: Path, base_url: str) -> None:
        self.temp_root = temp_root
        self.base_url = base_url
        self.profile = temp_root / "chrome-profile"
        self.process: subprocess.Popen[Any] | None = None
        self.cdp: CDP | None = None

    def start(self) -> "HeadlessBrowser":
        chrome = next((path for path in CHROME_CANDIDATES if path.is_file()), None)
        if chrome is None:
            raise FileNotFoundError("installed Google Chrome was not found")
        port = free_port()
        args = [
            str(chrome),
            "--headless=new",
            f"--remote-debugging-port={port}",
            "--remote-debugging-address=127.0.0.1",
            "--remote-allow-origins=*",
            f"--user-data-dir={self.profile}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-gpu",
            "--disable-extensions",
            "--disable-background-networking",
            "--disable-component-update",
            "--disable-default-apps",
            "--disable-domain-reliability",
            "--disable-sync",
            "--disable-breakpad",
            "--disable-crash-reporter",
            "--no-proxy-server",
            "--no-pings",
            "--metrics-recording-only",
            "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1, EXCLUDE localhost",
            "--window-size=430,900",
            "about:blank",
        ]
        self.process = subprocess.Popen(
            args,
            cwd=str(self.temp_root),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=os.name != "nt",
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        version = None
        deadline = time.monotonic() + 20
        last_error = "Chrome did not expose CDP"
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise RuntimeError(f"Chrome exited during startup with code {self.process.returncode}")
            try:
                with opener.open(f"http://127.0.0.1:{port}/json/version", timeout=1) as response:
                    version = json.loads(response.read().decode("utf-8"))
                break
            except Exception as exc:
                last_error = str(exc)
                time.sleep(0.05)
        if not version:
            raise RuntimeError("Chrome CDP readiness timeout: " + last_error)
        try:
            request = urllib.request.Request(
                f"http://127.0.0.1:{port}/json/new?about:blank", method="PUT"
            )
            with opener.open(request, timeout=5) as response:
                target = json.loads(response.read().decode("utf-8"))
            self.cdp = CDP(target["webSocketDebuggerUrl"], int(self.base_url.rsplit(":", 1)[1]))
            self.cdp.call("Page.enable")
            self.cdp.call("Runtime.enable")
            self.cdp.call("Network.enable")
            self.cdp.call("Network.setCacheDisabled", {"cacheDisabled": True})
            self.cdp.call(
                "Fetch.enable",
                {"patterns": [{"urlPattern": "*", "requestStage": "Request"}]},
            )
            self.cdp.call(
                "Emulation.setDeviceMetricsOverride",
                {
                    "width": 430,
                    "height": 900,
                    "deviceScaleFactor": 1,
                    "mobile": True,
                },
            )
            self.cdp.call("Page.navigate", {"url": self.base_url + "/mobile"})
            self.cdp.wait_eval(
                "document.readyState === 'complete' && !!document.querySelector('#login-form')",
                "initial mobile page",
                timeout=25,
            )
            return self
        except Exception:
            self.close()
            raise

    def authenticate(self, base_url: str, session: Session) -> None:
        if not self.cdp:
            raise RuntimeError("CDP session is not available")
        self.cdp.authenticate(base_url, session)

    def _capture_windows_process_handles(self) -> tuple[list[int], list[str]]:
        """Hold handles to this launcher's descendants before Browser.close."""
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        class ProcessEntry(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD),
                ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t),
                ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", wintypes.LONG),
                ("dwFlags", wintypes.DWORD),
                ("szExeFile", wintypes.WCHAR * 260),
            ]

        kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry)]
        kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry)]
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

        snapshot = kernel32.CreateToolhelp32Snapshot(2, 0)  # TH32CS_SNAPPROCESS
        if snapshot == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        rows: list[tuple[int, int]] = []
        try:
            entry = ProcessEntry()
            entry.dwSize = ctypes.sizeof(entry)
            if not kernel32.Process32FirstW(snapshot, ctypes.byref(entry)):
                raise ctypes.WinError(ctypes.get_last_error())
            while True:
                rows.append((int(entry.th32ProcessID), int(entry.th32ParentProcessID)))
                if not kernel32.Process32NextW(snapshot, ctypes.byref(entry)):
                    break
        finally:
            kernel32.CloseHandle(snapshot)

        if self.process is None:
            return [], []
        depth = {self.process.pid: 0}
        changed = True
        while changed:
            changed = False
            for pid, parent in rows:
                if parent in depth and pid not in depth:
                    depth[pid] = depth[parent] + 1
                    changed = True

        handles: list[int] = []
        errors: list[str] = []
        # Children first prevents the browser from spawning more during force-stop.
        for pid in sorted(depth, key=lambda value: (depth[value], value), reverse=True):
            handle = kernel32.OpenProcess(0x00100000 | 0x0001, False, pid)  # SYNCHRONIZE | TERMINATE
            if not handle:
                # Sandboxed Chrome children may deny TERMINATE but still allow
                # a wait handle; taskkill owns their forced termination.
                handle = kernel32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
            if handle:
                handles.append(handle)
            elif ctypes.get_last_error() != 87:  # ERROR_INVALID_PARAMETER: already exited
                errors.append(f"cannot hold owned Chrome PID {pid}: {ctypes.WinError(ctypes.get_last_error())}")
        return handles, errors

    @staticmethod
    def _wait_windows_handles(handles: list[int], timeout: float) -> list[int]:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel32.WaitForSingleObject.restype = wintypes.DWORD
        deadline = time.monotonic() + timeout
        alive: list[int] = []
        for handle in handles:
            remaining = max(0, int((deadline - time.monotonic()) * 1000))
            status = kernel32.WaitForSingleObject(handle, remaining)
            if status == 258:  # WAIT_TIMEOUT
                alive.append(handle)
            elif status != 0:  # WAIT_OBJECT_0
                raise ctypes.WinError(ctypes.get_last_error())
        return alive

    @staticmethod
    def _taskkill_owned_tree(process: subprocess.Popen[Any]) -> None:
        if process.poll() is not None:
            return
        subprocess.run(
            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=30,
            check=True,
        )

    def _stop_windows_process_tree(self, handles: list[int]) -> None:
        import ctypes
        from ctypes import wintypes

        process = self.process
        if process is None:
            return
        if not handles and process.poll() is None:
            self._taskkill_owned_tree(process)
        deadline = time.monotonic() + 3
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            pass
        alive = self._wait_windows_handles(handles, max(0, deadline - time.monotonic()))

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        for handle in alive:
            # A process can exit between the wait and TerminateProcess; the
            # follow-up wait below distinguishes that harmless race.
            kernel32.TerminateProcess(handle, 1)
        # Chrome can keep terminated process objects pending briefly while its
        # crashpad/renderer threads unwind; wait for the actual owned handles.
        alive = self._wait_windows_handles(handles, 30)
        try:
            process.wait(timeout=0)
        except subprocess.TimeoutExpired:
            pass
        if alive or process.poll() is None:
            raise RuntimeError(f"owned Chrome process tree did not terminate; surviving_handles={len(alive)}")

    @staticmethod
    def _stop_posix_process_tree(process: subprocess.Popen[Any]) -> None:
        try:
            process_group = os.getpgid(process.pid)
        except ProcessLookupError:
            process_group = process.pid
        if process_group != process.pid:
            raise RuntimeError("refusing to signal a process group not created by this browser")
        try:
            os.killpg(process_group, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            pass
        try:
            os.killpg(process_group, 0)
        except ProcessLookupError:
            pass
        else:
            os.killpg(process_group, signal.SIGKILL)
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=3)

    def close(self) -> None:
        errors: list[str] = []
        handles: list[int] = []
        process = self.process
        try:
            if process and os.name == "nt" and process.poll() is None:
                try:
                    handles, capture_errors = self._capture_windows_process_handles()
                    errors.extend(capture_errors)
                except Exception as exc:
                    errors.append(f"Chrome process-tree capture failed: {type(exc).__name__}: {exc}")
                # Kill the rooted tree while the launcher is definitely alive.
                # Doing this after Browser.close can orphan sandboxed children
                # before taskkill has a root from which to traverse.
                try:
                    self._taskkill_owned_tree(process)
                except Exception as exc:
                    if process.poll() is None:
                        errors.append(f"owned Chrome tree termination failed: {type(exc).__name__}: {exc}")
            if self.cdp:
                try:
                    self.cdp.close()
                except Exception as exc:
                    errors.append(f"CDP shutdown failed: {type(exc).__name__}: {exc}")
                else:
                    self.cdp = None
            if process:
                try:
                    if os.name == "nt":
                        self._stop_windows_process_tree(handles)
                    else:
                        self._stop_posix_process_tree(process)
                except Exception as exc:
                    errors.append(f"Chrome process shutdown failed: {type(exc).__name__}: {exc}")
        finally:
            if handles:
                import ctypes
                from ctypes import wintypes

                kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
                kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
                for handle in handles:
                    kernel32.CloseHandle(handle)

        profile_error: OSError | None = None
        deadline = time.monotonic() + 10
        while self.profile.exists():
            try:
                shutil.rmtree(self.profile)
            except FileNotFoundError:
                break
            except OSError as exc:
                profile_error = exc
                if time.monotonic() >= deadline:
                    break
                time.sleep(0.1)
        if self.profile.exists():
            detail = f"; last_error={profile_error}" if profile_error else ""
            errors.append(f"Chrome profile is still locked: {self.profile}{detail}")
        if process and process.poll() is not None:
            self.process = None
        if errors:
            raise RuntimeError("; ".join(errors))


class HeadlessBrowserCleanupTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows process-handle regression")
    def test_close_terminates_owned_tree_reader_and_removes_profile(self) -> None:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel32.WaitForSingleObject.restype = wintypes.DWORD
        kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

        class BlockingWebSocket:
            def __init__(self, cdp: CDP) -> None:
                self.cdp = cdp
                self.sock = self
                self.stopped = threading.Event()

            def send(self, payload: str) -> None:
                request = json.loads(payload)
                with self.cdp._condition:
                    self.cdp._responses[request["id"]] = {"id": request["id"], "result": {}}
                    self.cdp._condition.notify_all()

            def recv(self) -> str:
                self.stopped.wait(timeout=10)
                return ""

            def shutdown(self) -> None:
                self.stopped.set()

            def close(self, timeout: float = 3) -> None:
                self.stopped.set()

        with tempfile.TemporaryDirectory(prefix="nb-browser-cleanup-test-") as folder:
            temp_root = Path(folder)
            profile = temp_root / "chrome-profile"
            profile.mkdir()
            (profile / "marker").write_text("disposable", encoding="utf-8")
            pid_file = temp_root / "child.pid"
            child_source = (
                "import os,sys,time;"
                "lock=open(os.path.join(sys.argv[1],'locked'),'w',buffering=1);"
                "lock.write(str(os.getpid()));lock.flush();"
                "open(sys.argv[2],'w').write(str(os.getpid()));"
                "time.sleep(120)"
            )
            parent_source = (
                "import subprocess,sys,time;"
                f"subprocess.Popen([sys.executable,'-B','-c',{child_source!r},sys.argv[1],sys.argv[2]]);"
                "time.sleep(120)"
            )
            process = subprocess.Popen(
                [sys.executable, "-B", "-c", parent_source, str(profile), str(pid_file)],
                cwd=str(temp_root),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            unrelated = subprocess.Popen(
                [sys.executable, "-B", "-c", "import time; time.sleep(120)"],
                cwd=str(temp_root),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            child_handle: int | None = None
            browser = HeadlessBrowser(temp_root, "http://127.0.0.1:1")
            browser.process = process
            cdp = CDP.__new__(CDP)
            cdp.ws = BlockingWebSocket(cdp)
            cdp._condition = threading.Condition()
            cdp._send_lock = threading.Lock()
            cdp._next_id = 0
            cdp._responses = {}
            cdp._events = deque()
            cdp._reader_error = None
            cdp._closed = False
            cdp._thread = threading.Thread(target=cdp._reader, name="cleanup-regression-cdp", daemon=True)
            cdp._thread.start()
            browser.cdp = cdp
            try:
                deadline = time.monotonic() + 5
                child_pid = 0
                while not child_pid and time.monotonic() < deadline:
                    if pid_file.exists():
                        child_pid = int(pid_file.read_text(encoding="ascii") or 0)
                    else:
                        time.sleep(0.02)
                self.assertTrue(child_pid, "controlled child did not start")
                child_handle = kernel32.OpenProcess(0x00100000 | 0x0001, False, child_pid)
                self.assertTrue(child_handle, "cannot hold controlled child handle")

                browser.close()

                self.assertIsNone(browser.process)
                self.assertIsNone(browser.cdp)
                self.assertFalse(cdp._thread.is_alive())
                self.assertFalse(profile.exists())
                self.assertEqual(kernel32.WaitForSingleObject(child_handle, 0), 0)
                self.assertIsNone(unrelated.poll(), "cleanup killed an unrelated process")
            finally:
                if child_handle:
                    if kernel32.WaitForSingleObject(child_handle, 0) == 258:
                        kernel32.TerminateProcess(child_handle, 1)
                    kernel32.WaitForSingleObject(child_handle, 5000)
                    kernel32.CloseHandle(child_handle)
                if process.poll() is None:
                    try:
                        subprocess.run(
                            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            timeout=5,
                            check=False,
                        )
                    except Exception:
                        process.kill()
                    process.wait(timeout=5)
                if unrelated.poll() is None:
                    unrelated.terminate()
                    unrelated.wait(timeout=5)
                if cdp._thread.is_alive():
                    cdp.ws.shutdown()
                    cdp._thread.join(timeout=2)
                if profile.exists():
                    shutil.rmtree(profile)


def path_inside(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def execute_matrix(reporter: Reporter, temp_root: Path) -> None:
    data_dir = temp_root / "data"
    data_dir.mkdir()
    original_cwd = Path.cwd()
    os.chdir(ROOT)
    try:
        # Refuse module reuse that could have bound DB_PATH to the production tree.
        reused = [name for name in ("database", "server", "ledger", "receipts", "invoices") if name in sys.modules]
        if reused:
            raise RuntimeError("run this harness directly in a fresh process; already imported: " + ",".join(reused))
        os.environ["NAMASTE_BUDDHA_DATA_DIR"] = str(data_dir)
        os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
        sys.path.insert(0, str(ROOT))

        import database
        from money import D

        database.init_db()
        import server
        import receipts
        import invoices

        # Prevent receipt generation from reading or probing the operator's real tunnel log.
        receipts._TUNNEL_LOG = str(temp_root / "missing-cloudflared.log")
        receipts._tunnel_cache.update(url="", at=time.time())

        module_paths = {
            "database": Path(database.DB_PATH).resolve(),
            "receipts": Path(receipts.APP_DIR).resolve(),
            "invoices": Path(invoices.APP_DIR).resolve(),
            "admission_forms": (data_dir / "admission_forms").resolve(),
        }
        paths_ok = (
            module_paths["database"] == (data_dir / "erp.db").resolve()
            and module_paths["database"] != PRODUCTION_DB.resolve()
            and all(path_inside(path, temp_root) for path in module_paths.values())
        )
        reporter.check(
            "isolation:database and document roots",
            paths_ok,
            "DB=" + str(module_paths["database"])
            + "; receipts=" + str(module_paths["receipts"])
            + "; invoices=" + str(module_paths["invoices"]),
        )
        if not paths_ok:
            return

        fixture = reporter.test(
            "fixture:synthetic users, hashed sessions, courses and enrollments",
            lambda: Outcome(True, "7 synthetic users; 7 SHA-256 bearer-session hashes; 3 students; 2 enrollments", seed_fixture(reporter, database, server, data_dir)),
        )
        if fixture is None:
            return
        sessions: dict[str, Session] = fixture["sessions"]
        course_id = int(fixture["course_id"])
        student_ids: dict[str, int] = fixture["student_ids"]
        enrollment_ids: dict[str, int] = fixture["enrollment_ids"]
        today = str(fixture["today"])

        port = free_port()
        base_url = f"http://127.0.0.1:{port}"
        os.environ["NAMASTE_PUBLIC_URL"] = base_url
        database.set_setting("receipt_base_url", base_url)
        receipt_server = server.ReceiptServer(host="127.0.0.1", port=port).start()
        api = Api(base_url)
        browser: HeadlessBrowser | None = None
        try:
            reporter.test(
                "http:ephemeral ReceiptServer",
                lambda: Outcome(True, f"loopback port={port}; live_cloud_sync_started={server._live_sync_started}", wait_for_server(api, receipt_server)),
            )
            if not (receipt_server.server and receipt_server.server.started):
                return

            def load_identities() -> Outcome:
                details = []
                for key, session in sessions.items():
                    response = api.request(session, "GET", "/api/auth/me")
                    if response.status != 200 or not isinstance(response.data, dict):
                        return Outcome(False, f"{key}: HTTP {response.status}; {response_detail(response.data)}")
                    user = response.data.get("user") or {}
                    if int(user.get("id") or 0) != session.user_id or user.get("role") != session.role:
                        return Outcome(False, f"{key}: /api/auth/me identity mismatch")
                    session.user = user
                    details.append(key)
                return Outcome(True, "verified /api/auth/me for " + ",".join(details), True)

            if reporter.test("fixture:real session identities", load_identities) is None:
                return

            def get_check(name: str, key: str, path: str, expected: int = 200) -> Any | None:
                def run() -> Outcome:
                    response = api.request(sessions[key], "GET", path)
                    return http_outcome(response, expected)
                return reporter.test(name, run)

            get_check("roles:admin GET /api/users", "admin", "/api/users")
            get_check("roles:administrator GET /api/users", "administrator", "/api/users")
            get_check("roles:super administrator GET /api/users", "super_administrator", "/api/users")
            get_check("roles:payments-only GET /api/users remains 403", "payments_only", "/api/users", 403)

            def selector_check(name: str, key: str, path: str, collection: str, fixture_id: int) -> None:
                def run() -> Outcome:
                    response = api.request(sessions[key], "GET", path)
                    outcome = http_outcome(response, 200)
                    if response.status == 200 and isinstance(response.data, dict):
                        rows = response.data.get(collection)
                        present = isinstance(rows, list) and any(int(row.get("id") or 0) == fixture_id for row in rows)
                        outcome.detail += f"; fixture_id={fixture_id}; present={present}; count={len(rows) if isinstance(rows, list) else 'invalid'}"
                        outcome.ok = present
                    return outcome
                reporter.test(name, run)

            selector_check("selectors:admissions-only students", "admissions_only", "/api/students?limit=500", "students", student_ids["payment"])
            selector_check("selectors:admissions-only courses", "admissions_only", "/api/courses", "courses", course_id)

            def suggestion_check() -> Outcome:
                response = api.request(sessions["admissions_only"], "GET", "/api/suggest?kind=student&q=QA-PERM&limit=20")
                outcome = http_outcome(response, 200)
                if response.status == 200:
                    items = response.data.get("suggestions") or response.data.get("items") or []
                    present = any(int(item.get("id") or 0) == student_ids["payment"] for item in items)
                    outcome.detail += f"; fixture_present={present}; count={len(items)}"
                    outcome.ok = present
                return outcome

            reporter.test("selectors:admissions-only student suggestion", suggestion_check)

            admission_key = "qa-admission-" + secrets.token_hex(8)
            admission_payload = {
                "name": "QA Admission Student",
                "course_id": course_id,
                "package_name": "Car - 5 days",
                "admission_amount": 10000.00,
                "discount_amount": 1234.56,
                "final_amount": 1.00,
                "advance_amount": 3456.78,
                "admission_date": today,
            }

            def create_admission() -> Outcome:
                response = api.request(sessions["admissions_only"], "POST", "/api/students", admission_payload, admission_key)
                outcome = http_outcome(response, 201)
                if response.status == 201 and isinstance(response.data, dict):
                    outcome.ok = bool(response.data.get("id") and response.data.get("enrollment_id"))
                    outcome.detail += f"; student_id={response.data.get('id')}; enrollment_id={response.data.get('enrollment_id')}"
                return outcome

            admission = reporter.test("admission:create with admissions-only session", create_admission)
            if admission:
                student_id = int(admission["id"])
                enrollment_id = int(admission["enrollment_id"])

                def admission_math() -> Outcome:
                    student = db_one(database, "SELECT * FROM students WHERE id=?", (student_id,)) or {}
                    enrollment = db_one(database, "SELECT * FROM student_courses WHERE id=?", (enrollment_id,)) or {}
                    payment = db_one(database, "SELECT * FROM payments WHERE idempotency_key=?", (f"student-advance:{admission_key}",)) or {}
                    checks = {
                        "student_final": money_equal(student.get("final_amount"), "8765.44"),
                        "student_advance": money_equal(student.get("advance_amount"), "3456.78"),
                        "enrollment_total": money_equal(enrollment.get("total_fee"), "8765.44"),
                        "enrollment_deposit": money_equal(enrollment.get("deposit"), "3456.78"),
                        "enrollment_balance": money_equal(enrollment.get("balance"), "5308.66"),
                        "payment_before": money_equal(payment.get("balance_before"), "8765.44"),
                        "payment_after": money_equal(payment.get("balance_after"), "5308.66"),
                        "end_date": enrollment.get("end_date") == (_dt.date.fromisoformat(today) + _dt.timedelta(days=5)).isoformat(),
                    }
                    failed = [key for key, ok in checks.items() if not ok]
                    return Outcome(not failed, "final=8765.44 advance=3456.78 balance=5308.66; failed_fields=" + (",".join(failed) or "none"))

                reporter.test("admission:server-derived totals and advance ledger", admission_math)

                def admission_replay() -> Outcome:
                    response = api.request(sessions["admissions_only"], "POST", "/api/students", admission_payload, admission_key)
                    outcome = Outcome(response.status in (200, 201), f"HTTP {response.status} (expected 200/201); {response_detail(response.data)}")
                    if isinstance(response.data, dict):
                        same = int(response.data.get("id") or 0) == student_id
                        replay = response.data.get("idempotent_replay") is True
                        students = int(db_one(database, "SELECT COUNT(*) AS n FROM students WHERE idempotency_key=?", (admission_key,))["n"])
                        enrollments = int(db_one(database, "SELECT COUNT(*) AS n FROM student_courses WHERE idempotency_key=?", (admission_key + ":enroll",))["n"])
                        payments = int(db_one(database, "SELECT COUNT(*) AS n FROM payments WHERE idempotency_key=?", (f"student-advance:{admission_key}",))["n"])
                        outcome.ok = outcome.ok and same and replay and (students, enrollments, payments) == (1, 1, 1)
                        outcome.detail += f"; same_id={same}; replay={replay}; rows={students}/{enrollments}/{payments}"
                    return outcome

                reporter.test("admission:idempotent replay does not duplicate", admission_replay)

            selector_check("selectors:payments-only students", "payments_only", "/api/students?limit=500", "students", student_ids["payment"])
            selector_check("selectors:payments-only courses", "payments_only", "/api/courses", "courses", course_id)
            selector_check("selectors:payments-only enrollments", "payments_only", "/api/enrollments", "enrollments", enrollment_ids["payment"])

            payment_key = "qa-payment-" + secrets.token_hex(8)
            payment_payload = {
                "student_id": student_ids["payment"],
                "course_id": course_id,
                "enrollment_id": enrollment_ids["payment"],
                "amount": 1234.56,
                "method": "Cash",
                "notes": "Synthetic standalone permission-matrix payment",
                "date": today,
            }

            def create_payment() -> Outcome:
                response = api.request(sessions["payments_only"], "POST", "/api/payments", payment_payload, payment_key)
                outcome = http_outcome(response, 201)
                if response.status == 201 and isinstance(response.data, dict):
                    outcome.ok = bool(response.data.get("id"))
                    outcome.detail += f"; payment_id={response.data.get('id')}"
                return outcome

            payment = reporter.test("payment:create standalone with payments-only session", create_payment)
            if payment:
                payment_id = int(payment["id"])

                def payment_math() -> Outcome:
                    row = db_one(database, "SELECT * FROM payments WHERE id=?", (payment_id,)) or {}
                    enrollment = db_one(database, "SELECT * FROM student_courses WHERE id=?", (enrollment_ids["payment"],)) or {}
                    invoice = db_one(database, "SELECT COUNT(*) AS n FROM billing WHERE student_id=?", (student_ids["payment"],))
                    checks = {
                        "amount": money_equal(row.get("amount"), "1234.56"),
                        "before": money_equal(row.get("balance_before"), "9000.00"),
                        "after": money_equal(row.get("balance_after"), "7765.44"),
                        "deposit": money_equal(enrollment.get("deposit"), "1234.56"),
                        "balance": money_equal(enrollment.get("balance"), "7765.44"),
                        "standalone": not row.get("invoice_no") and int(invoice["n"]) == 0,
                    }
                    failed = [key for key, ok in checks.items() if not ok]
                    return Outcome(not failed, "before=9000.00 after=7765.44 deposit=1234.56; failed_fields=" + (",".join(failed) or "none"))

                reporter.test("payment:standalone ledger calculations", payment_math)

                def payment_replay() -> Outcome:
                    response = api.request(sessions["payments_only"], "POST", "/api/payments", payment_payload, payment_key)
                    count = int(db_one(database, "SELECT COUNT(*) AS n FROM payments WHERE idempotency_key=?", (payment_key,))["n"])
                    same = isinstance(response.data, dict) and int(response.data.get("id") or 0) == payment_id
                    ok = response.status == 201 and same and count == 1
                    return Outcome(ok, f"HTTP {response.status}; same_id={same}; payment_rows={count}")

                reporter.test("payment:idempotent replay does not duplicate", payment_replay)

            selector_check("selectors:billing-only students", "billing_only", "/api/students?limit=500", "students", student_ids["billing"])
            selector_check("selectors:billing-only courses", "billing_only", "/api/courses", "courses", course_id)

            invoice_key = "qa-invoice-" + secrets.token_hex(8)
            invoice_payload = {
                "student_id": student_ids["billing"],
                "course_id": course_id,
                "amount": 5000.00,
                "additional": 125.50,
                "discount": 234.50,
                "paid": 1000.00,
                "advance_amount": 1000.00,
                "method": "Cash",
                "notes": "Synthetic permission-matrix invoice",
                "date": today,
            }

            def create_invoice() -> Outcome:
                response = api.request(sessions["billing_only"], "POST", "/api/billing", invoice_payload, invoice_key)
                outcome = http_outcome(response, 201)
                if response.status == 201 and isinstance(response.data, dict):
                    outcome.ok = bool(response.data.get("billing_id"))
                    outcome.detail += f"; billing_id={response.data.get('billing_id')}"
                return outcome

            invoice = reporter.test("billing:create invoice with billing-only session", create_invoice)
            if invoice:
                billing_id = int(invoice["billing_id"])

                def invoice_math() -> Outcome:
                    row = db_one(database, "SELECT * FROM billing WHERE id=?", (billing_id,)) or {}
                    enrollment = db_one(database, "SELECT * FROM student_courses WHERE id=?", (enrollment_ids["billing"],)) or {}
                    linked = db_one(database, "SELECT * FROM payments WHERE invoice_no=?", (row.get("invoice_no"),)) or {}
                    checks = {
                        "tax": money_equal(row.get("tax"), "125.50"),
                        "total": money_equal(row.get("total"), "4891.00"),
                        "paid": money_equal(row.get("paid"), "1000.00"),
                        "due": money_equal(row.get("due"), "3891.00"),
                        "enrollment_deposit": money_equal(enrollment.get("deposit"), "1000.00"),
                        "enrollment_balance": money_equal(enrollment.get("balance"), "6000.00"),
                        "linked_payment": money_equal(linked.get("amount"), "1000.00"),
                    }
                    failed = [key for key, ok in checks.items() if not ok]
                    return Outcome(not failed, "total=4891.00 paid=1000.00 due=3891.00 balance=6000.00; failed_fields=" + (",".join(failed) or "none"))

                reporter.test("billing:invoice and advance ledger calculations", invoice_math)

                def invoice_replay() -> Outcome:
                    response = api.request(sessions["billing_only"], "POST", "/api/billing", invoice_payload, invoice_key)
                    bills = int(db_one(database, "SELECT COUNT(*) AS n FROM billing WHERE idempotency_key=?", (invoice_key,))["n"])
                    payments = int(db_one(database, "SELECT COUNT(*) AS n FROM payments WHERE idempotency_key=?", (f"api-billing:{invoice_key}",))["n"])
                    same = isinstance(response.data, dict) and int(response.data.get("billing_id") or 0) == billing_id
                    replay = isinstance(response.data, dict) and response.data.get("idempotent_replay") is True
                    ok = response.status in (200, 201) and same and replay and (bills, payments) == (1, 1)
                    return Outcome(ok, f"HTTP {response.status}; same_id={same}; replay={replay}; rows={bills}/{payments}")

                reporter.test("billing:idempotent replay does not duplicate", invoice_replay)

            def create_guards() -> Outcome:
                payment_response = api.request(
                    sessions["admin"], "POST", "/api/payments",
                    {"student_id": student_ids["guard"], "amount": 2.00, "method": "Cash", "notes": "QA mutation guard", "date": today},
                    "qa-guard-payment-" + secrets.token_hex(8),
                )
                invoice_response = api.request(
                    sessions["admin"], "POST", "/api/billing",
                    {"student_id": student_ids["guard"], "amount": 3.00, "paid": 0, "date": today, "notes": "QA mutation guard"},
                    "qa-guard-invoice-" + secrets.token_hex(8),
                )
                ok = payment_response.status == 201 and invoice_response.status == 201
                detail = f"guard payment HTTP {payment_response.status}; guard invoice HTTP {invoice_response.status}"
                if not ok:
                    detail += "; " + response_detail(payment_response.data) + "; " + response_detail(invoice_response.data)
                value = {
                    "payment_id": int(payment_response.data["id"]),
                    "billing_id": int(invoice_response.data["billing_id"]),
                } if ok else None
                return Outcome(ok, detail, value)

            guards = reporter.test("financial:isolated admin mutation guards", create_guards)
            auth_status: dict[tuple[str, str], int] = {}
            if guards:
                actions = (
                    ("payment_patch", "PATCH", f"/api/payments/{guards['payment_id']}", {"notes": "QA forbidden probe"}),
                    ("payment_delete", "DELETE", f"/api/payments/{guards['payment_id']}", None),
                    ("payment_reverse", "POST", f"/api/payments/{guards['payment_id']}/reverse", {"reason": "QA forbidden probe"}),
                    ("invoice_patch", "PATCH", f"/api/billing/{guards['billing_id']}", {"notes": "QA forbidden probe"}),
                    ("invoice_delete", "DELETE", f"/api/billing/{guards['billing_id']}", None),
                    ("generic_invoice_patch", "PATCH", f"/api/records/billing/{guards['billing_id']}", {"notes": "QA forbidden generic probe"}),
                    ("generic_invoice_delete", "DELETE", f"/api/records/billing/{guards['billing_id']}", None),
                    ("generic_payment_patch", "PATCH", f"/api/records/payments/{guards['payment_id']}", {"notes": "QA forbidden generic probe"}),
                    ("generic_payment_delete", "DELETE", f"/api/records/payments/{guards['payment_id']}", None),
                )
                before = financial_snapshot(database)
                for role_key in ("admissions_only", "payments_only", "billing_only"):
                    for action, method, path, payload in actions:
                        def probe(role_key: str = role_key, action: str = action, method: str = method, path: str = path, payload: Any = payload) -> Outcome:
                            response = api.request(sessions[role_key], method, path, payload)
                            auth_status[(role_key, action)] = response.status
                            return http_outcome(response, 403)
                        reporter.test(f"financial:{role_key} {action} remains 403", probe)

                def unchanged() -> Outcome:
                    after = financial_snapshot(database)
                    return Outcome(before == after, snapshot_detail(before, after))

                reporter.test("financial:403 probes leave ledger, receipts, audit and outbox unchanged", unchanged)

                def admin_patch(action: str, path: str, expected: int = 200) -> Outcome:
                    response = api.request(sessions["admin"], "PATCH", path, {"notes": "QA authorized admin probe"})
                    auth_status[("admin", action)] = response.status
                    return http_outcome(response, expected)

                reporter.test("financial:admin payment PATCH remains allowed", lambda: admin_patch("payment_patch", f"/api/payments/{guards['payment_id']}"))
                reporter.test("financial:admin invoice PATCH remains allowed", lambda: admin_patch("invoice_patch", f"/api/billing/{guards['billing_id']}"))
                reporter.test("financial:admin generic invoice PATCH remains allowed", lambda: admin_patch("generic_invoice_patch", f"/api/records/billing/{guards['billing_id']}"))
                reporter.test("financial:admin generic payment PATCH remains unsupported", lambda: admin_patch("generic_payment_patch", f"/api/records/payments/{guards['payment_id']}", 400))

                def record_guard_defense() -> Outcome:
                    from fastapi import HTTPException
                    denied = 0
                    for table in ("billing", "payments"):
                        try:
                            server._record_guard(table, sessions["billing_only"].user, write=True)
                        except HTTPException as exc:
                            denied += int(exc.status_code == 403)
                    return Outcome(denied == 2, f"direct guard denials={denied}/2")

                reporter.test("financial:record guard independently denies generic writes", record_guard_defense)

                for role_key in ("admissions_only", "payments_only", "billing_only"):
                    for action, method in (("student_patch", "PATCH"), ("student_delete", "DELETE")):
                        expected = 403
                        if role_key == "admissions_only" and action == "student_patch":
                            expected = 200
                        def student_probe(role_key: str = role_key, action: str = action, method: str = method, expected: int = expected) -> Outcome:
                            payload = {"phone": "9812345678"} if method == "PATCH" else None
                            response = api.request(sessions[role_key], method, f"/api/students/{student_ids['guard']}", payload)
                            return http_outcome(response, expected)
                        reporter.test(f"students:{role_key} {action} authorization", student_probe)
            else:
                for role_key in ("admissions_only", "payments_only", "billing_only"):
                    reporter.skip(f"financial:{role_key} mutation matrix", "mutation guard fixture unavailable")

            get_check("dashboard:students-only API access remains 403", "students_no_dashboard", "/api/dashboard", 403)

            browser = reporter.test(
                "ui:headless Chrome/CDP runtime",
                lambda: Outcome(True, "real Chrome; 430x900 viewport; loopback-only Fetch interception", HeadlessBrowser(temp_root, base_url).start()),
            )
            ui_names = (
                "ui:dashboard navigation hidden without permission",
                "ui:dashboard view inaccessible without permission",
                "ui:financial payments-only Edit/Del hidden",
                "ui:financial billing-only Edit/Del hidden",
                "ui:financial admin Edit/Del visible",
                "ui:bundled seed and external network blocked",
            )
            if browser is None:
                for name in ui_names:
                    reporter.skip(name, "Chrome/CDP runtime unavailable; API checks were executed")
            else:
                try:
                    def dashboard_nav() -> Outcome:
                        browser.authenticate(base_url, sessions["students_no_dashboard"])
                        data = browser.cdp.evaluate(DASHBOARD_INSPECT_JS)
                        ok = (
                            data.get("route") != "dashboard"
                            and not data.get("nav_visible")
                            and data.get("visible_dashboard_navs") == 0
                            and not data.get("view_visible")
                        )
                        return Outcome(ok, f"route={data.get('route')}; nav_visible={data.get('nav_visible')}; nav_display={data.get('nav_display')}; visible_dashboard_navs={data.get('visible_dashboard_navs')}")

                    reporter.test(ui_names[0], dashboard_nav)

                    def dashboard_direct() -> Outcome:
                        browser.authenticate(base_url, sessions["students_no_dashboard"])
                        browser.cdp.evaluate("go('dashboard')")
                        browser.cdp.wait_eval("state.route !== 'dashboard' && !document.querySelector('#view-dashboard.active')", "dashboard route rejection")
                        data = browser.cdp.evaluate(DASHBOARD_INSPECT_JS)
                        ok = data.get("route") != "dashboard" and not data.get("view_visible") and data.get("active_view") != "view-dashboard"
                        return Outcome(ok, f"route={data.get('route')}; active_view={data.get('active_view')}; view_visible={data.get('view_visible')}; view_display={data.get('view_display')}")

                    reporter.test(ui_names[1], dashboard_direct)

                    def payment_controls() -> Outcome:
                        browser.authenticate(base_url, sessions["payments_only"])
                        browser.cdp.evaluate("state.filters.pay.preset='all'; go('payments')")
                        browser.cdp.wait_eval("document.querySelectorAll('#payments-list .item').length > 0", "payment rows")
                        data = browser.cdp.evaluate(FINANCIAL_INSPECT_JS)
                        statuses = [auth_status.get(("payments_only", key)) for key in ("payment_patch", "payment_delete", "payment_reverse")]
                        ok = (
                            data.get("route") == "payments"
                            and data.get("rows", 0) > 0
                            and data.get("read", 0) == data.get("rows", 0)
                            and data.get("edit") == 0
                            and data.get("delete") == 0
                            and statuses == [403, 403, 403]
                        )
                        return Outcome(ok, f"rows={data.get('rows')}; visible read/edit/delete={data.get('read')}/{data.get('edit')}/{data.get('delete')}; server PATCH/DELETE/reverse={statuses}; expected edit/delete=0/0")

                    reporter.test(ui_names[2], payment_controls)

                    def billing_controls() -> Outcome:
                        browser.authenticate(base_url, sessions["billing_only"])
                        browser.cdp.evaluate("state.filters.bill.preset='all'; go('billing')")
                        browser.cdp.wait_eval("document.querySelectorAll('#billing-list .item').length > 0", "invoice rows")
                        data = browser.cdp.evaluate(BILLING_INSPECT_JS)
                        statuses = [auth_status.get(("billing_only", key)) for key in ("invoice_patch", "invoice_delete")]
                        ok = (
                            data.get("route") == "billing"
                            and data.get("rows", 0) > 0
                            and data.get("read", 0) == data.get("rows", 0)
                            and data.get("edit") == 0
                            and data.get("delete") == 0
                            and statuses == [403, 403]
                        )
                        return Outcome(ok, f"rows={data.get('rows')}; visible read/edit/delete={data.get('read')}/{data.get('edit')}/{data.get('delete')}; server PATCH/DELETE={statuses}; expected edit/delete=0/0")

                    reporter.test(ui_names[3], billing_controls)

                    def admin_controls() -> Outcome:
                        browser.authenticate(base_url, sessions["admin"])
                        browser.cdp.evaluate("state.filters.pay.preset='all'; go('payments')")
                        browser.cdp.wait_eval("document.querySelectorAll('#payments-list .item').length > 0", "admin payment rows")
                        pay = browser.cdp.evaluate(FINANCIAL_INSPECT_JS)
                        browser.cdp.evaluate("state.filters.bill.preset='all'; go('billing')")
                        browser.cdp.wait_eval("document.querySelectorAll('#billing-list .item').length > 0", "admin invoice rows")
                        bill = browser.cdp.evaluate(BILLING_INSPECT_JS)
                        statuses = [auth_status.get(("admin", "payment_patch")), auth_status.get(("admin", "invoice_patch"))]
                        ok = (
                            pay.get("rows", 0) > 0 and bill.get("rows", 0) > 0
                            and pay.get("read") == pay.get("rows") and pay.get("edit") == pay.get("rows") and pay.get("delete") == pay.get("rows")
                            and bill.get("read") == bill.get("rows") and bill.get("edit") == bill.get("rows") and bill.get("delete") == bill.get("rows")
                            and statuses == [200, 200]
                        )
                        return Outcome(ok, f"payment read/edit/delete={pay.get('read')}/{pay.get('edit')}/{pay.get('delete')} of {pay.get('rows')}; invoice read/edit/delete={bill.get('read')}/{bill.get('edit')}/{bill.get('delete')} of {bill.get('rows')}; admin PATCH={statuses}")

                    reporter.test(ui_names[4], admin_controls)

                    def network_isolation() -> Outcome:
                        blocked = dict(browser.cdp.blocked)
                        ok = blocked["seed"] >= 5
                        return Outcome(ok, f"blocked seed.json={blocked['seed']}; external={blocked['external']}; service_worker={blocked['service_worker']}; allowed_origins=loopback only")

                    reporter.test(ui_names[5], network_isolation)
                finally:
                    browser.close()
                    browser = None

            def artifact_isolation() -> Outcome:
                queries = (
                    ("receipts", "SELECT file_path,pdf_path FROM receipts"),
                    ("billing", "SELECT invoice_png,invoice_pdf FROM billing"),
                    ("admission_forms", "SELECT image_path FROM admission_forms"),
                )
                checked: list[Path] = []
                unsafe: list[str] = []
                missing = 0
                for label, sql in queries:
                    for row in db_all(database, sql):
                        for value in row.values():
                            if not value:
                                continue
                            path = Path(str(value))
                            if not path.is_absolute():
                                path = data_dir / path
                            checked.append(path)
                            if not path_inside(path, temp_root):
                                unsafe.append(label)
                            elif not path.is_file():
                                missing += 1
                ok = not unsafe and all(path_inside(path, temp_root) for path in module_paths.values())
                return Outcome(ok, f"document_paths_checked={len(checked)}; unsafe={','.join(sorted(set(unsafe))) or 'none'}; missing_files={missing}")

            reporter.test("isolation:generated document paths remain temporary", artifact_isolation)
        finally:
            if browser:
                browser.close()
            if receipt_server.server:
                receipt_server.server.should_exit = True
            if receipt_server.thread:
                receipt_server.thread.join(timeout=10)
    finally:
        os.chdir(original_cwd)


def main() -> int:
    reporter = Reporter()
    original_public_url = os.environ.get("NAMASTE_PUBLIC_URL")
    original_data_dir = os.environ.get("NAMASTE_BUDDHA_DATA_DIR")
    try:
        with tempfile.TemporaryDirectory(prefix="nb-permission-matrix-") as folder:
            execute_matrix(reporter, Path(folder))
    except Exception as exc:
        reporter.check("harness:fatal error", False, f"{type(exc).__name__}: {exc}")
        if os.environ.get("NB_PERMISSION_MATRIX_DEBUG"):
            traceback.print_exc()
    finally:
        if original_public_url is None:
            os.environ.pop("NAMASTE_PUBLIC_URL", None)
        else:
            os.environ["NAMASTE_PUBLIC_URL"] = original_public_url
        if original_data_dir is None:
            os.environ.pop("NAMASTE_BUDDHA_DATA_DIR", None)
        else:
            os.environ["NAMASTE_BUDDHA_DATA_DIR"] = original_data_dir
    return reporter.finish()


if __name__ == "__main__":
    raise SystemExit(main())
