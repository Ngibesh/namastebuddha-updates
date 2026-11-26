"""Align the course catalog with the authoritative Mero Driving service list.

In-place and non-destructive:
- never deletes a course row (historical course_id values stay valid)
- deactivates non-authoritative rows so no selector offers them
- keeps every student, enrollment, payment, receipt and attendance row intact
- refreshes catalogue metadata but preserves every existing live duration
"""
import hashlib
import json
import shutil
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from database import (  # noqa: E402
    find_course_name_match, find_mero_package, mero_package_key,
    mero_package_name, normalize_package_name,
)

DB = ROOT / 'erp.db'
CENTERS = ROOT / '_mero_export' / 'centers.json'
REPORT = ROOT / 'ops' / 'published' / 'course_package_alignment_report.json'


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def norm(name):
    return normalize_package_name(name)


def package_name(category, days):
    return mero_package_name(category, days)


def authoritative_packages(centers_path=None):
    data = json.loads(Path(centers_path or CENTERS).read_text(encoding='utf-8'))
    result = {}
    for category, days_map in data['servicesOffered'].items():
        for days, price in days_map.items():
            name = package_name(category, days)
            if find_mero_package(name, category, days) is None:
                raise ValueError(f'centers.json package is absent from the shared Mero catalogue: {name}')
            result[mero_package_key(name)] = {
                'name': name,
                'type': str(category).strip(),
                'duration_days': int(days),
                'fee': float(price),
                'description': f'Mero Driving package. Current catalog price Rs {float(price):,.2f}. Editable in Driving packages.',
            }
    return result


def snapshot(conn):
    checks = {
        'students': 'SELECT COUNT(*) FROM students',
        'student_courses': 'SELECT COUNT(*) FROM student_courses',
        'payments': 'SELECT COUNT(*) FROM payments',
        'payments_total': "SELECT COALESCE(SUM(amount),0) FROM payments",
        'billing': 'SELECT COUNT(*) FROM billing',
        'billing_total': "SELECT COALESCE(SUM(total),0) FROM billing",
        'receipts': 'SELECT COUNT(*) FROM receipts',
        'attendance': 'SELECT COUNT(*) FROM daily_attendance',
        'courses': 'SELECT COUNT(*) FROM courses',
    }
    return {key: conn.execute(sql).fetchone()[0] for key, sql in checks.items()}


def align_courses(conn, auth):
    """Align one connection in its caller's transaction; never hard-delete."""
    rows = conn.execute('SELECT id,name,type,duration_days,fee,description,active,deleted FROM courses ORDER BY id').fetchall()
    deleted_keys = {
        mero_package_key(row['name']) for row in rows if int(row['deleted'] or 0)
    }
    preserved_deleted = [
        {'id': row['id'], 'name': row['name']} for row in rows
        if int(row['deleted'] or 0) and mero_package_key(row['name']) in auth
    ]
    changed, inserted, deactivated = [], [], []
    seen = set()

    for row in rows:
        key = mero_package_key(row['name'])
        spec = auth.get(key)
        if int(row['deleted'] or 0):
            # Tombstones are permanent administrator decisions. Never rename,
            # reprice, reactivate or replace them during alignment.
            continue
        if spec:
            if key in deleted_keys or key in seen:
                # A tombstone (or the first canonical row) wins over duplicate
                # casing/alias rows, so no duplicate can resurrect a deletion.
                if int(row['active'] or 0):
                    conn.execute('UPDATE courses SET active=0 WHERE id=?', (row['id'],))
                    deactivated.append({'id': row['id'], 'name': row['name']})
                continue
            conn.execute(
                'UPDATE courses SET name=?,type=?,fee=?,description=?,active=1 WHERE id=?',
                (spec['name'], spec['type'], spec['fee'], spec['description'], row['id'])
            )
            seen.add(key)
            changed.append({'id': row['id'], 'from': row['name'], 'to': spec['name'], 'fee': spec['fee']})
        elif int(row['active'] or 0):
            conn.execute('UPDATE courses SET active=0 WHERE id=?', (row['id'],))
            deactivated.append({'id': row['id'], 'name': row['name']})

    for key, spec in auth.items():
        if key in seen or key in deleted_keys:
            continue
        # Normalize case and internal whitespace in Python; SQLite lower(trim())
        # alone misses aliases and repeated-space historical labels.
        exists = find_course_name_match(conn, spec['name'])
        if exists:
            if int(exists['deleted'] or 0):
                deleted_keys.add(key)
                preserved_deleted.append({'id': exists['id'], 'name': exists['name']})
                continue
            cur = conn.execute(
                'UPDATE courses SET name=?,type=?,fee=?,description=?,active=1 '
                'WHERE id=? AND COALESCE(deleted,0)=0',
                (spec['name'], spec['type'], spec['fee'], spec['description'], exists['id'])
            )
            if cur.rowcount != 1:
                deleted_keys.add(key)
                preserved_deleted.append({'id': exists['id'], 'name': exists['name']})
                continue
            seen.add(key)
            changed.append({'id': exists['id'], 'from': exists['name'], 'to': spec['name'], 'fee': spec['fee']})
            continue
        cur = conn.execute(
            'INSERT INTO courses(name,type,duration_days,fee,description,active) VALUES(?,?,?,?,?,1)',
            (spec['name'], spec['type'], spec['duration_days'], spec['fee'], spec['description'])
        )
        inserted.append({'id': cur.lastrowid, 'name': spec['name'], 'fee': spec['fee']})
        seen.add(key)

    active_rows = [dict(row) for row in conn.execute(
        'SELECT id,name,fee FROM courses WHERE active=1 AND COALESCE(deleted,0)=0 ORDER BY name'
    )]
    active_keys = {mero_package_key(row['name']) for row in active_rows}
    expected_active_keys = set(auth) - deleted_keys
    integrity = conn.execute('PRAGMA integrity_check').fetchone()[0]
    if active_keys != expected_active_keys:
        raise RuntimeError(
            f'active catalog mismatch: missing={expected_active_keys-active_keys} '
            f'extra={active_keys-expected_active_keys}'
        )
    if integrity != 'ok':
        raise RuntimeError(f'integrity_check={integrity}')
    return {
        'changed': changed, 'inserted': inserted, 'deactivated': deactivated,
        'preserved_deleted': preserved_deleted, 'active_rows': active_rows,
        'integrity_check': integrity,
    }


def main():
    stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    backup = ROOT / 'backups' / f'before_mero_course_alignment_{stamp}.db'
    backup.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(DB, backup)
    before_hash = sha256(backup)

    auth = authoritative_packages()
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    before = snapshot(conn)

    try:
        conn.execute('BEGIN')
        aligned = align_courses(conn, auth)
        after = snapshot(conn)
        business_before = {k: v for k, v in before.items() if k != 'courses'}
        business_after = {k: v for k, v in after.items() if k != 'courses'}
        if business_after != business_before:
            raise RuntimeError(f'data integrity guard failed: before={business_before} after={business_after}')
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    changed = aligned['changed']
    inserted = aligned['inserted']
    deactivated = aligned['deactivated']
    preserved_deleted = aligned['preserved_deleted']
    active_rows = aligned['active_rows']
    integrity = aligned['integrity_check']

    report = {
        'timestamp': stamp,
        'backup': str(backup),
        'backup_sha256': before_hash,
        'authoritative_count': len(auth),
        'active_count': len(active_rows),
        'changed': changed,
        'inserted': inserted,
        'deactivated': deactivated,
        'preserved_deleted': preserved_deleted,
        'before': before,
        'after': after,
        'integrity_check': integrity,
        'result': 'PASS',
    }
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding='utf-8')
    print(json.dumps({
        'result': 'PASS', 'backup': str(backup), 'backup_sha256': before_hash,
        'authoritative': len(auth), 'active': len(active_rows),
        'changed': len(changed), 'inserted': len(inserted), 'deactivated': len(deactivated),
        'report': str(REPORT),
    }, indent=2))


if __name__ == '__main__':
    main()
