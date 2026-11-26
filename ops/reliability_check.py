r"""Read-only reliability evidence collector for Namaste Buddha ERP.

Writes only `docs/reliability/RELIABILITY_REPORT.json`; it never modifies the
database, production config, deployments, or credentials.

Usage:
  apk\devtools\python\python.exe ops\reliability_check.py
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from reliability import (  # noqa: E402
    AgentMode, AgentReport, AgentStatus, HealthCheck, score_reliability,
)

DB = ROOT / "erp.db"
BACKUP = ROOT / "backups" / "pre_full_upgrade_20261121_161329.db"
EXPECTED_BACKUP_SHA = "DEDC2D2981A32AC2B0DB818D10F5F7348538F6CB0A966639A6C27B328A4C9B09"
REPORT_PATH = ROOT / "docs" / "reliability" / "RELIABILITY_REPORT.json"
PUBLIC_BASE = (ROOT / "public_url.txt").read_text(encoding="ascii", errors="ignore").strip().rstrip("/")
LOCAL_BASES = ["http://127.0.0.1:8787", "http://127.0.0.1:8789"]
HEALTH_BASES = LOCAL_BASES + ([PUBLIC_BASE] if PUBLIC_BASE else [])


def http_get(base: str, path: str, timeout: int = 12):
    started = time.monotonic()
    try:
        req = urllib.request.Request(base + path, headers={"Accept": "*/*"})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=timeout) as response:
            body = response.read()
            return response.status, dict(response.headers), body, (time.monotonic() - started) * 1000
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read(), (time.monotonic() - started) * 1000
    except Exception as exc:  # noqa: BLE001 - diagnostic only
        return 0, {}, str(exc).encode("utf-8", "ignore"), (time.monotonic() - started) * 1000


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def endpoint_checks():
    results = []
    for base in HEALTH_BASES:
        label = "public" if base == PUBLIC_BASE else "local:" + base.rsplit(":", 1)[-1]
        status, headers, body, latency = http_get(base, "/health")
        ok = status == 200 and b"ok" in body.lower()
        results.append(HealthCheck(
            name=f"health:{label}",
            status=AgentStatus.HEALTHY if ok else AgentStatus.UNKNOWN,
            evidence=(f"status={status}", f"bytes={len(body)}",
                      f"content_type={headers.get('Content-Type', '')}"),
            latency_ms=round(latency, 1),
            critical_failure=False,
        ))
    return results


def database_checks():
    checks = []
    try:
        conn = sqlite3.connect("file:" + str(DB) + "?mode=ro", uri=True)
        try:
            integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
            checks.append(HealthCheck(
                "db:integrity_check",
                AgentStatus.HEALTHY if integrity == "ok" else AgentStatus.CRITICAL,
                (f"result={integrity}",), critical_failure=integrity != "ok",
            ))
            version_row = conn.execute(
                "SELECT value FROM app_meta WHERE key='schema_version'").fetchone()
            checks.append(HealthCheck(
                "db:schema_version",
                AgentStatus.HEALTHY if version_row else AgentStatus.WARNING,
                (f"version={version_row[0] if version_row else 'missing'}",),
            ))
            pending = conn.execute(
                "SELECT COUNT(*) FROM sync_outbox WHERE synced=0").fetchone()[0]
            failed = conn.execute(
                "SELECT COUNT(*) FROM sync_outbox "
                "WHERE attempts>=5 OR (last_error IS NOT NULL AND last_error<>'')"
            ).fetchone()[0]
            oldest = conn.execute(
                "SELECT MIN(created_at) FROM sync_outbox WHERE synced=0").fetchone()[0]
            checks.append(HealthCheck(
                "sync:outbox",
                AgentStatus.HEALTHY if failed == 0 and pending == 0 else AgentStatus.WARNING,
                (f"pending={pending}", f"failed={failed}", f"oldest_pending={oldest or 'none'}"),
            ))
            duplicates = conn.execute(
                "SELECT COUNT(*) FROM (SELECT idempotency_key FROM payments "
                "WHERE idempotency_key IS NOT NULL AND idempotency_key<>'' "
                "GROUP BY idempotency_key HAVING COUNT(*)>1)"
            ).fetchone()[0]
            checks.append(HealthCheck(
                "integrity:payment_idempotency",
                AgentStatus.CRITICAL if duplicates else AgentStatus.HEALTHY,
                (f"duplicate_keys={duplicates}",), critical_failure=bool(duplicates),
            ))
            checks.append(HealthCheck(
                "integrity:record_counts", AgentStatus.HEALTHY,
                (f"students={conn.execute('SELECT COUNT(*) FROM students').fetchone()[0]}",
                 f"payments={conn.execute('SELECT COUNT(*) FROM payments').fetchone()[0]}"),
            ))
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001 - diagnostic only
        checks.append(HealthCheck(
            "db:connect", AgentStatus.CRITICAL, (f"error={type(exc).__name__}: {exc}"[:300],),
            critical_failure=True,
        ))
    return checks


def outbox_diagnosis():
    """Read-only breakdown of pending outbox events; never modifies them."""
    try:
        conn = sqlite3.connect("file:" + str(DB) + "?mode=ro", uri=True)
        try:
            total = conn.execute("SELECT COUNT(*) FROM sync_outbox").fetchone()[0]
            pending = conn.execute(
                "SELECT COUNT(*) FROM sync_outbox WHERE synced=0").fetchone()[0]
            by_entity = [
                {"entity": row[0], "count": row[1]}
                for row in conn.execute(
                    "SELECT entity, COUNT(*) FROM sync_outbox WHERE synced=0 "
                    "GROUP BY entity ORDER BY 2 DESC LIMIT 10")
            ]
            by_operation = [
                {"operation": row[0], "count": row[1]}
                for row in conn.execute(
                    "SELECT operation, COUNT(*) FROM sync_outbox WHERE synced=0 "
                    "GROUP BY operation ORDER BY 2 DESC LIMIT 10")
            ]
            errors = conn.execute(
                "SELECT COUNT(*) FROM sync_outbox WHERE synced=0 "
                "AND last_error IS NOT NULL AND last_error<>''").fetchone()[0]
            attempted = conn.execute(
                "SELECT COUNT(*) FROM sync_outbox WHERE synced=0 AND attempts>0").fetchone()[0]
            oldest, newest = conn.execute(
                "SELECT MIN(created_at), MAX(created_at) FROM sync_outbox "
                "WHERE synced=0").fetchone()
            return {
                "total": total, "pending": pending, "synced": total - pending,
                "by_entity": by_entity, "by_operation": by_operation,
                "with_errors": errors, "with_attempts": attempted,
                "oldest_pending": oldest, "newest_pending": newest,
                "action": "events preserved; investigate before any replay or dismissal",
            }
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001 - diagnostic only
        return {"error": f"{type(exc).__name__}: {exc}"[:300]}


def backup_checks():
    if not BACKUP.exists():
        return [HealthCheck("backup:rollback_snapshot", AgentStatus.CRITICAL,
                            ("missing=" + str(BACKUP.name),), critical_failure=True)]
    digest = sha256_file(BACKUP)
    size = BACKUP.stat().st_size
    checks = [HealthCheck(
        "backup:rollback_snapshot",
        AgentStatus.HEALTHY if digest == EXPECTED_BACKUP_SHA and size > 0 else AgentStatus.CRITICAL,
        (f"sha256={digest}", f"expected={EXPECTED_BACKUP_SHA}", f"size={size}"),
        critical_failure=digest != EXPECTED_BACKUP_SHA,
    )]
    try:
        conn = sqlite3.connect("file:" + str(BACKUP) + "?mode=ro", uri=True)
        try:
            result = conn.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            conn.close()
        checks.append(HealthCheck(
            "backup:sqlite_integrity",
            AgentStatus.HEALTHY if result == "ok" else AgentStatus.CRITICAL,
            (f"result={result}",), critical_failure=result != "ok",
        ))
    except Exception as exc:  # noqa: BLE001 - diagnostic only
        checks.append(HealthCheck("backup:sqlite_integrity", AgentStatus.CRITICAL,
                                  (f"error={type(exc).__name__}: {exc}"[:300],),
                                  critical_failure=True))
    return checks


def source_checks():
    checks = []
    for rel in ("main.py", "server.py", "database.py", "mobile.html",
                "nepali_calendar.py", "reliability.py", "sync_worker.py",
                "ops/reliability_check.py", "ops/sync_dry_run.py",
                "ops/test_reliability.py", "ops/test_sync_worker.py"):
        path = ROOT / rel
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
            if rel.endswith(".py"):
                compile(text, rel, "exec")
            checks.append(HealthCheck("source:" + rel, AgentStatus.HEALTHY,
                                      (f"bytes={len(text.encode('utf-8'))}", "compile=ok" if rel.endswith(".py") else "read=ok")))
        except Exception as exc:  # noqa: BLE001 - diagnostic only
            checks.append(HealthCheck("source:" + rel, AgentStatus.CRITICAL,
                                      (f"error={type(exc).__name__}: {exc}"[:300],),
                                      critical_failure=True))
    return checks


def security_checks():
    env_names = ("CF_API_TOKEN", "CF_ACCOUNT_ID", "ONEDRIVE_CLIENT_SECRET")
    exposed = [name for name in env_names if os.environ.get(name)]
    checks = [HealthCheck(
        "security:env_credential_hygiene",
        AgentStatus.CRITICAL if exposed else AgentStatus.HEALTHY,
        (f"credential_env_present={','.join(exposed) or 'none'}",),
        critical_failure=bool(exposed),
    )]
    token_found = ROOT / "ops" / "token_found.txt"
    checks.append(HealthCheck(
        "security:token_found_absent",
        AgentStatus.CRITICAL if token_found.exists() else AgentStatus.HEALTHY,
        (f"exists={token_found.exists()}",), critical_failure=token_found.exists(),
    ))
    server_text = (ROOT / "server.py").read_text(encoding="utf-8", errors="ignore")
    checks.append(HealthCheck(
        "security:permission_gate",
        AgentStatus.HEALTHY if "_api_permission_gate" in server_text else AgentStatus.CRITICAL,
        ("middleware=_api_permission_gate",),
        critical_failure="_api_permission_gate" not in server_text,
    ))
    try:
        sys.path.insert(0, str(ROOT))
        import onedrive_sync  # noqa: E402
        client = onedrive_sync.OneDriveClient("primary")
        checks.append(HealthCheck(
            "backup:onedrive_link",
            AgentStatus.HEALTHY if client.connected() else AgentStatus.UNKNOWN,
            (f"configured={client.configured()}",
             f"token_present={onedrive_sync.token_present('primary')}",
             "token_values=never-read"),
        ))
    except Exception as exc:  # noqa: BLE001 - diagnostic only
        checks.append(HealthCheck("backup:onedrive_link", AgentStatus.UNKNOWN,
                                  (f"error={type(exc).__name__}: {exc}"[:300],)))
    return checks


def learning_checks():
    kb = ROOT / ".opencode" / "memory" / "incident_knowledge.jsonl"
    ledger = ROOT / "docs" / "reliability" / "TASK_LEDGER.md"
    checks = [HealthCheck("learning:incident_kb",
                          AgentStatus.HEALTHY if kb.exists() else AgentStatus.UNKNOWN,
                          (f"exists={kb.exists()}",))]
    checks.append(HealthCheck("learning:task_ledger",
                              AgentStatus.HEALTHY if ledger.exists() else AgentStatus.UNKNOWN,
                              (f"exists={ledger.exists()}",)))
    return checks


def main() -> int:
    all_checks = []
    all_checks.extend(endpoint_checks())
    all_checks.extend(database_checks())
    all_checks.extend(backup_checks())
    all_checks.extend(source_checks())
    all_checks.extend(security_checks())
    all_checks.extend(learning_checks())
    dry_run_report = REPORT_PATH.parent / "SYNC_DRY_RUN.json"
    all_checks.append(HealthCheck(
        "sync:dry_run_report",
        AgentStatus.HEALTHY if dry_run_report.exists() else AgentStatus.UNKNOWN,
        (f"exists={dry_run_report.exists()}", "read-only dry run; no events marked delivered"),
    ))

    by_name = {check.name: check for check in all_checks}
    health_ok = [c for c in all_checks if c.name.startswith("health:") and c.status is AgentStatus.HEALTHY]
    availability = round(25 * len(health_ok) / max(1, len([c for c in all_checks if c.name.startswith("health:")])), 2)
    integrity = 25 if all(c.status is AgentStatus.HEALTHY for c in all_checks
                          if c.name.startswith(("db:", "integrity:"))) else 0
    sync_check = next((c for c in all_checks if c.name == "sync:outbox"), None)
    sync = 20 if sync_check and sync_check.status is AgentStatus.HEALTHY else (10 if sync_check else 0)
    # Local rollback readiness = verified snapshot + integrity + compile gates.
    # OneDrive connectivity is reported separately (UNKNOWN here) and does not
    # invalidate a verified local snapshot; restore drill remains UNVERIFIED.
    recovery_inputs = [c for c in all_checks
                       if c.name.startswith("source:")
                       or c.name in ("backup:rollback_snapshot", "backup:sqlite_integrity")]
    recovery = 15 if all(c.status is AgentStatus.HEALTHY for c in recovery_inputs) else 0
    security = 10 if all(c.status is AgentStatus.HEALTHY for c in all_checks
                         if c.name.startswith("security:")) else 0
    learning = 5 if all(c.status is AgentStatus.HEALTHY for c in all_checks
                        if c.name.startswith("learning:")) else 0
    critical = any(c.critical_failure for c in all_checks)
    score = score_reliability(
        availability=availability, integrity=integrity, sync=sync,
        recovery=recovery, security=security, learning=learning,
        critical_failure=critical,
    )

    role_checks = {
        "guardian": [c for c in all_checks if c.name.startswith("health:")],
        "pipeline": [c for c in all_checks if c.name.startswith(("health:public", "db:"))],
        "live_sync": [c for c in all_checks if c.name.startswith("sync:")],
        "mobile": [],
        "security": [c for c in all_checks if c.name.startswith("security:")],
        "repair_qa": [c for c in all_checks if c.name.startswith("source:")],
        "backup": [c for c in all_checks if c.name.startswith("backup:")],
        "learning": [c for c in all_checks if c.name.startswith("learning:")],
    }
    agent_reports = []
    for agent_id, checks in role_checks.items():
        if not checks:
            checks = [HealthCheck("role:" + agent_id, AgentStatus.UNKNOWN,
                                  ("no physical-device evidence in this environment",))]
        agent_reports.append(AgentReport(
            agent_id=agent_id,
            component={
                "guardian": "health", "pipeline": "api/database", "live_sync": "outbox",
                "mobile": "android/ios/web clients", "security": "auth/credentials",
                "repair_qa": "source/test gates", "backup": "snapshots/OneDrive",
                "learning": "incident history",
            }[agent_id],
            mode=AgentMode.OBSERVE, checks=checks,
            recommendations=[f"Review {c.name}: {c.evidence[0]}" for c in checks
                             if c.status in (AgentStatus.WARNING, AgentStatus.CRITICAL,
                                             AgentStatus.UNKNOWN)][:5],
        ).as_dict())

    report = {
        "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "target": "Namaste Buddha ERP",
        "mode": "OBSERVE",
        "score": score,
        "outbox_diagnosis": outbox_diagnosis(),
        "health_checks": [c.as_dict() for c in all_checks],
        "agent_reports": agent_reports,
        "unverified": [
            "Physical-device install, camera, QR, push notification and offline behaviour",
            "Native signed IPA (Windows cannot build/sign with Xcode)",
            "OneDrive end-to-end upload/restore (credentials not available here)",
            "Seconds-level live delivery on every Wi-Fi/data network",
            "Release artifacts for the current uncommitted source (version decision pending)",
        ],
        "blocked": [
            "Publishing needs fresh rotated Cloudflare credentials as transient env vars",
            "R2 direct publish remains mirror-only; Pages Direct Upload is canonical",
        ],
        "note": "Scores are evidence-based snapshots, not guarantees of zero failures.",
    }
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print("RELIABILITY_SCORE", score["score"], score["status"])
    print("CHECKS", len(all_checks), "CRITICAL", sum(1 for c in all_checks if c.critical_failure))
    print("REPORT", REPORT_PATH)
    for check in all_checks:
        if check.status in (AgentStatus.CRITICAL, AgentStatus.UNKNOWN, AgentStatus.WARNING):
            print("ATTENTION", check.name, check.status.value, check.evidence[:2])
    return 0 if not critical else 2


if __name__ == "__main__":
    raise SystemExit(main())
