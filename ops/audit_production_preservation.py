"""Read-only comparison of production business data against the release baseline."""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

BUSINESS_TABLES = (
    "students", "student_courses", "payments", "receipts", "billing",
    "daily_attendance", "admission_forms", "audit_log", "expenses", "incomes",
    "instructors", "employees", "vehicles", "inventory", "courses",
)


def table_digest(connection: sqlite3.Connection, table: str) -> tuple[int, str]:
    columns = [row[1] for row in connection.execute(f'PRAGMA table_info("{table}")')]
    value = hashlib.sha256()
    value.update(table.encode("utf-8") + b"\0")
    value.update(("|".join(columns).encode("utf-8")) + b"\0")
    count = 0
    for row in connection.execute(f'SELECT * FROM "{table}" ORDER BY rowid'):
        count += 1
        value.update(json.dumps(tuple(row), ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8") + b"\n")
    return count, value.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument("--baseline", type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    baseline_path = args.baseline or root / "ops" / "published" / "production_integrity_2026-11-26.json"
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    database = root / "erp.db"
    connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
    connection.execute("PRAGMA query_only=ON")
    try:
        integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
        tables = {}
        comparisons = {}
        for table in BUSINESS_TABLES:
            if table not in baseline["tables"]:
                continue
            count, digest = table_digest(connection, table)
            tables[table] = {"rows": count, "sha256": digest}
            previous = baseline["tables"].get(table)
            if previous:
                comparisons[table] = count == previous["rows"] and digest == previous["sha256"]
        qa = [row[0] for row in connection.execute(
            "SELECT id FROM courses WHERE name LIKE 'QA DELETE ME%' ORDER BY id"
        )]
        baseline_qa = [entry["id"] for entry in baseline.get("qa_tombstones", []) if entry.get("table") == "courses"]
        active_mero = connection.execute(
            "SELECT COUNT(*) FROM courses WHERE COALESCE(deleted,0)=0 AND COALESCE(active,0)=1"
        ).fetchone()[0]
        totals = {}
        for table, columns in (
            ("payments", ("amount",)),
            ("billing", ("total", "paid", "due")),
            ("student_courses", ("fee", "discount", "total_fee", "deposit", "balance")),
        ):
            expressions = ", ".join(
                f'COALESCE(SUM("{column}"),0) AS "{column}"' for column in columns
            )
            row = connection.execute(f'SELECT {expressions} FROM "{table}"').fetchone()
            totals[table] = dict(zip(columns, row))
    finally:
        connection.close()
    report = {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "database": str(database),
        "mode": "read-only",
        "integrity": integrity,
        "baseline": str(baseline_path),
        "business_tables": tables,
        "business_tables_match_baseline": comparisons,
        "all_business_tables_match": bool(comparisons) and all(comparisons.values()),
        "financial_totals": totals,
        "financial_totals_match_baseline": totals == baseline.get("totals"),
        "qa_tombstone_ids": qa,
        "qa_tombstones_match_baseline": qa == baseline_qa,
        "active_non_deleted_courses": active_mero,
    }
    report["preserved"] = (
        integrity == "ok"
        and report["all_business_tables_match"]
        and report["financial_totals_match_baseline"]
        and report["qa_tombstones_match_baseline"]
    )
    output = root / "ops" / "published" / "production_preservation_v48.json"
    output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print("INTEGRITY=" + integrity)
    print("ALL_BUSINESS_TABLES_MATCH=" + str(report["all_business_tables_match"]).lower())
    print("FINANCIAL_TOTALS_MATCH=" + str(report["financial_totals_match_baseline"]).lower())
    print("QA_TOMBSTONES_MATCH=" + str(report["qa_tombstones_match_baseline"]).lower())
    print("COMPARISONS=" + json.dumps(comparisons, sort_keys=True))
    print("QA_TOMBSTONES=" + str(qa))
    print("ACTIVE_NON_DELETED_COURSES=" + str(active_mero))
    print("PRESERVED=" + str(report["preserved"]).lower())
    print("REPORT=" + str(output))
    return 0 if report["preserved"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
