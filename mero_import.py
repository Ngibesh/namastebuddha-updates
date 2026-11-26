"""Authorized one-way migration: Mero Driving center data -> Namaste Buddha ERP.

Source: the center's own authenticated Mero Driving session/API export in
``_mero_export`` (1,382 students, receipts, invoices, expenses, attendance...).

Guarantees
----------
* Default mode is DRY RUN. Pass ``--apply`` to write.
* A verified pre-import backup is created before any write.
* Additive only: no existing row is updated or deleted.
* Idempotent: every record is keyed by its Mero identifier, so reruns skip.
* Every source record is also stored verbatim in ``mero_archive``.
* Receipts are the student-level cash truth. Mero's auto-generated
  "Receipt Payment" income rows are archived but not counted again, because
  they duplicate the receipts (and contain duplicates themselves).
* Standalone non-receipt income is imported normally.
"""
import datetime
import hashlib
import json
import os
import sqlite3
import sys
from collections import Counter, defaultdict

ROOT = os.path.dirname(os.path.abspath(__file__))
EX = os.path.join(ROOT, '_mero_export')
DB = os.path.join(ROOT, 'erp.db')
BACKUPS = os.path.join(ROOT, 'backups')
APPLY = '--apply' in sys.argv
NEPAL = datetime.timezone(datetime.timedelta(hours=5, minutes=45))
NOW = datetime.datetime.now().replace(microsecond=0)
NOW_S = NOW.isoformat()
STAMP = NOW.strftime('%Y%m%d_%H%M%S')


def load(name):
    with open(os.path.join(EX, name + '.json'), 'r', encoding='utf-8') as f:
        return json.load(f)


def nepal_dt(value):
    """Convert a Mero UTC timestamp to (Nepal date, Nepal HH:MM)."""
    if value in (None, ''):
        return '', ''
    s = str(value).strip()
    try:
        if s.endswith('Z'):
            dt = datetime.datetime.fromisoformat(s[:-1]).replace(tzinfo=datetime.timezone.utc)
        else:
            dt = datetime.datetime.fromisoformat(s)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=datetime.timezone.utc)
        local = dt.astimezone(NEPAL)
        return local.date().isoformat(), local.strftime('%H:%M')
    except Exception:
        return s[:10], ''


def nepal_date(value):
    return nepal_dt(value)[0]


def nepal_stamp(value):
    d, t = nepal_dt(value)
    return f'{d} {t}:00' if d and t else (d or '')


def norm_method(mode):
    m = (mode or '').strip().lower()
    if m == 'cash':
        return 'Cash'
    if m in ('bank', 'bank transfer', 'cheque'):
        return 'Cheque' if m == 'cheque' else 'Bank Transfer'
    if m in ('wallet', 'esewa', 'khalti', 'fonepay', 'online', 'digital'):
        return 'Digital Payment'
    return 'Other' if m else 'Cash'


def digits(v):
    return ''.join(ch for ch in str(v or '') if ch.isdigit())


def invoice_status(due, paid, date_s):
    try:
        due_f, paid_f = float(due or 0), float(paid or 0)
    except (TypeError, ValueError):
        return 'Issued'
    if due_f <= 0 and paid_f > 0:
        return 'Paid'
    if paid_f > 0 and due_f > 0:
        return 'Partially Paid'
    if due_f > 0 and date_s:
        try:
            if (datetime.date.today() - datetime.date.fromisoformat(str(date_s)[:10])).days > 30:
                return 'Overdue'
        except ValueError:
            pass
    return 'Issued'


# ---------------------------------------------------------------------------
# Load source
# ---------------------------------------------------------------------------
centers = load('centers')
students = load('students')
receipts = load('receipts')
invoices = load('invoices')
income_rows = load('income')
expense_rows = load('expenses')
instructor_rows = load('instructors')
inquiry_rows = load('inquiries')
income_categories = load('income_categories')
asset_rows = load('assets')
manifest = load('manifest')

prices = {str(k).strip(): v for k, v in (centers.get('servicesOffered') or {}).items()}

receipts_by_student = defaultdict(list)
orphan_receipts = []
for r in receipts:
    sid = (r.get('student') or {}).get('id')
    if sid is None:
        orphan_receipts.append(r)
    else:
        receipts_by_student[int(sid)].append(r)
for rows in receipts_by_student.values():
    rows.sort(key=lambda r: (str(r.get('payment_date') or ''), int(r.get('id') or 0)))

invoice_by_student = {}
for v in invoices:
    sid = (v.get('student') or {}).get('id')
    if sid is not None:
        invoice_by_student[int(sid)] = v

paid_by_student = {}
receipt_count_by_student = {}
for sid, rows in receipts_by_student.items():
    paid_by_student[sid] = round(sum(float(r.get('amount') or 0) for r in rows), 2)
    receipt_count_by_student[sid] = len(rows)

# Attendance feedback (actual sessions) flattened
attendance_rows = []
for s in students:
    sid = int(s['id'])
    for f in (s.get('instructor_feedback_list') or []):
        attendance_rows.append((sid, f))

# ---------------------------------------------------------------------------
# Income reconciliation (multiset, one receipt <-> one income row)
# ---------------------------------------------------------------------------
receipt_keys = Counter()
for r in receipts:
    st = r.get('student') or {}
    if st.get('id') is None:
        continue
    receipt_keys[(int(st.get('student_id') or 0), round(float(r.get('amount') or 0), 2), str(r.get('payment_date') or '')[:10])] += 1

income_keys = Counter()
non_receipt_income = []
for i in income_rows:
    if (i.get('topic') or '').strip().lower() != 'receipt payment':
        non_receipt_income.append(i)
        continue
    import re
    m = re.search(r'student\(id:\s*(\d+)\)', i.get('remarks') or '', re.I)
    sid_field = int(m.group(1)) if m else 0
    income_keys[(sid_field, round(float(i.get('amount') or 0), 2), str(i.get('Date') or '')[:10])] += 1

matched_pairs = 0
matched_amount = 0.0
surplus_rows = 0
surplus_income = 0.0
unmatched_receipts = 0
unmatched_receipt_amount = 0.0
for key in set(receipt_keys) | set(income_keys):
    rc, ic, amt = receipt_keys.get(key, 0), income_keys.get(key, 0), key[1]
    pairs = min(rc, ic)
    matched_pairs += pairs
    matched_amount += pairs * amt
    if ic > rc:
        surplus_rows += ic - rc
        surplus_income += (ic - rc) * amt
    if rc > ic:
        unmatched_receipts += rc - ic
        unmatched_receipt_amount += (rc - ic) * amt

payments_total = round(sum(float(r.get('amount') or 0) for r in receipts if r.get('student')), 2)
income_target = round(sum(float(i.get('amount') or 0) for i in income_rows), 2)
non_receipt_total = round(sum(float(i.get('amount') or 0) for i in non_receipt_income), 2)
erp_counted_income = round(payments_total + non_receipt_total, 2)
income_delta = round(erp_counted_income - income_target, 2)

# ---------------------------------------------------------------------------
# Course/package catalogue
# ---------------------------------------------------------------------------
combos = Counter()
combo_fees = defaultdict(list)
for s in students:
    days = int(s.get('package') or 0)
    svc = str(s.get('service') or '').strip()
    combos[(svc, days)] += 1
    combo_fees[(svc, days)].append(float(s.get('fee') or 0))


def catalog_price(svc, days):
    price = prices.get(svc, {}).get(str(days))
    if price is None:
        vals = sorted(combo_fees[(svc, days)])
        price = vals[len(vals) // 2] if vals else 0
    return float(price)


def course_name(svc, days):
    category = str(svc or '').strip()
    days = max(1, int(days or 0))
    if category.casefold() in ('car', 'bike', 'scooter'):
        return f'{category} - {days} days'
    return f'{category} - ' + ('single day' if days == 1 else f'{days} days')


# ---------------------------------------------------------------------------
# Plan
# ---------------------------------------------------------------------------
print('=== PLAN ===')
print('mode', 'APPLY' if APPLY else 'DRY-RUN')
print('students', len(students), 'receipts', len(receipts), 'attached', sum(receipt_count_by_student.values()),
      'orphan', len(orphan_receipts))
print('invoices', len(invoice_by_student), 'expenses', len(expense_rows), 'instructors', len(instructor_rows),
      'inquiries', len(inquiry_rows), 'assets', len(asset_rows), 'income categories', len(income_categories))
print('attendance sessions', len(attendance_rows))
print('income target', f'{income_target:,.2f}', 'payments', f'{payments_total:,.2f}',
      'standalone income', f'{non_receipt_total:,.2f}', 'ERP counted income', f'{erp_counted_income:,.2f}',
      'delta vs Mero', f'{income_delta:,.2f}')
print('income matching: one-to-one', matched_pairs, f'({matched_amount:,.2f})',
      '| archived surplus rows', surplus_rows, f'({surplus_income:,.2f})',
      '| receipts absent from Mero income', unmatched_receipts, f'({unmatched_receipt_amount:,.2f})')
print('course/package combos', len(combos))
for (svc, days), n in sorted(combos.items()):
    print(f'  {svc:42s} {days:3d}d x{n:4d} catalog Rs {catalog_price(svc, days):,.0f}')

archive_expected = (1 + len(students) + len(receipts) + len(invoices) + len(income_rows) + len(expense_rows)
                    + len(instructor_rows) + len(inquiry_rows) + len(income_categories) + len(asset_rows)
                    + len(attendance_rows))
print('archive rows expected', archive_expected)

if not APPLY:
    print('\nDRY RUN complete. Re-run with --apply to write.')
    sys.exit(0)

# ---------------------------------------------------------------------------
# Backup before any schema/data write
# ---------------------------------------------------------------------------
os.makedirs(BACKUPS, exist_ok=True)
backup_path = os.path.join(BACKUPS, f'erp_before_mero_import_{STAMP}.db')
src = sqlite3.connect(DB, timeout=60)
try:
    try:
        src.execute('PRAGMA wal_checkpoint(TRUNCATE)')
    except Exception:
        pass
    dst = sqlite3.connect(backup_path)
    try:
        src.backup(dst)
    finally:
        dst.close()
finally:
    src.close()
check = sqlite3.connect(backup_path)
try:
    ok = check.execute('PRAGMA integrity_check').fetchone()[0]
finally:
    check.close()
if ok != 'ok':
    raise SystemExit(f'Backup integrity check failed: {ok}')
print('backup', backup_path, 'integrity', ok)

# Ensure additive schema v7 exists (income_categories + mero_archive)
sys.path.insert(0, ROOT)
import database  # noqa: E402
database.init_db()

conn = sqlite3.connect(DB, timeout=90)
conn.row_factory = sqlite3.Row
conn.execute('PRAGMA foreign_keys=ON')
conn.execute('PRAGMA busy_timeout=90000')

summary = {
    'started_at': NOW_S, 'source': 'https://web.merodriving.com/',
    'center': centers.get('name'), 'center_number': centers.get('centerNumber'),
    'backup': backup_path, 'counts': {}, 'totals': {},
    'income_reconciliation': {
        'mero_income_total': income_target,
        'erp_payments_total': payments_total,
        'standalone_income_total': non_receipt_total,
        'erp_counted_income_total': erp_counted_income,
        'difference': income_delta,
        'one_to_one_matched_rows': matched_pairs,
        'archived_duplicate_income_rows': surplus_rows,
        'archived_duplicate_income_amount': round(surplus_income, 2),
        'receipts_absent_from_mero_income': unmatched_receipts,
        'receipts_absent_from_mero_income_amount': round(unmatched_receipt_amount, 2),
        'note': ('Receipts are the cash truth and are imported as payments. Mero auto-generated '
                 '"Receipt Payment" income rows duplicate receipts (and contain duplicate entries), '
                 'so they are preserved verbatim in mero_archive but not counted as income again.'),
    },
}

try:
    conn.execute('BEGIN IMMEDIATE')

    # ---------------------------------------------------------------
    # 1. Verbatim archive of every source record
    # ---------------------------------------------------------------
    def archive_many(entity, rows, id_getter):
        payload = []
        for row in rows:
            sid = id_getter(row)
            if sid is None:
                # Aggregate/summary rows have no primary key. Give them a stable
                # content hash so they are preserved too and reruns stay idempotent.
                blob = json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
                sid = 'no-id-' + hashlib.sha256(blob.encode('utf-8')).hexdigest()[:16]
            payload.append((entity, str(sid), json.dumps(row, ensure_ascii=False, separators=(',', ':')), NOW_S))
        if payload:
            conn.executemany(
                'INSERT OR IGNORE INTO mero_archive(entity,source_id,payload,imported_at) VALUES(?,?,?,?)',
                payload,
            )
        return len(payload)

    archive_counts = {}
    archive_counts['center'] = archive_many('center', [centers], lambda x: x.get('centerNumber'))
    archive_counts['students'] = archive_many('student', students, lambda x: x.get('id'))
    archive_counts['receipts'] = archive_many('receipt', receipts, lambda x: x.get('id'))
    archive_counts['invoices'] = archive_many('invoice', invoices, lambda x: x.get('id'))
    archive_counts['income'] = archive_many('income', income_rows, lambda x: x.get('id') or x.get('income_no'))
    archive_counts['expenses'] = archive_many('expense', expense_rows, lambda x: x.get('id') or x.get('expense_no'))
    archive_counts['instructors'] = archive_many('instructor', instructor_rows, lambda x: x.get('id'))
    archive_counts['inquiries'] = archive_many('inquiry', inquiry_rows, lambda x: x.get('id'))
    archive_counts['income_categories'] = archive_many('income_category', income_categories, lambda x: x.get('id'))
    archive_counts['assets'] = archive_many('asset', asset_rows, lambda x: x.get('id'))
    archive_counts['attendance'] = archive_many('attendance', attendance_rows, lambda x: (x[1] or {}).get('id'))
    archive_counts['manifest'] = archive_many('manifest', [manifest], lambda x: 'mero_export_manifest')
    summary['counts']['archive_rows'] = sum(archive_counts.values())
    summary['counts']['archive_by_entity'] = archive_counts

    # ---------------------------------------------------------------
    # 2. Income categories
    # ---------------------------------------------------------------
    income_cat_map = {}
    for c in income_categories:
        name = (c.get('name') or '').strip()
        if not name:
            continue
        conn.execute('INSERT OR IGNORE INTO income_categories(name,active,created_at) VALUES(?,1,?)', (name, NOW_S))
        row = conn.execute('SELECT id FROM income_categories WHERE name=?', (name,)).fetchone()
        income_cat_map[int(c.get('id'))] = row['id'] if row else None
    summary['counts']['income_categories_synced'] = len(income_cat_map)

    # ---------------------------------------------------------------
    # 3. Instructors
    # ---------------------------------------------------------------
    instructor_added = 0
    existing_instructors = conn.execute('SELECT id, phone FROM instructors').fetchall()
    by_phone = {digits(r['phone']): r['id'] for r in existing_instructors if digits(r['phone'])}
    for ins in instructor_rows:
        phone = digits(ins.get('phone'))
        if phone and phone in by_phone:
            continue
        name = (ins.get('name') or '').strip()
        if not name:
            continue
        conn.execute(
            'INSERT INTO instructors(name, license_no, phone, salary, address, email, status) VALUES(?,?,?,?,?,?,?)',
            (name, f"MERO-INS-{ins.get('instructor_id') or ins.get('id')}", phone, None, '', '', 'Active'),
        )
        if phone:
            by_phone[phone] = conn.execute('SELECT last_insert_rowid()').fetchone()[0]
        instructor_added += 1
    summary['counts']['instructors_added'] = instructor_added

    # ---------------------------------------------------------------
    # 4. Courses (packages)
    # ---------------------------------------------------------------
    # The source catalogue, not historical student combinations, owns package
    # creation. Normalized tombstone matches block aliases and casing variants;
    # unknown combinations fail the transaction instead of creating custom rows.
    course_map, course_added = database.ensure_mero_courses(conn, combos)
    summary['counts']['courses_added'] = course_added

    # ---------------------------------------------------------------
    # 5. Students + enrollments
    # ---------------------------------------------------------------
    student_added = 0
    enrollment_added = 0
    mero_to_erp = {}
    student_course = {}
    status_counter = Counter()
    for s in students:
        mero_id = int(s.get('id'))
        adm = f'MB-{mero_id}'
        days = int(s.get('package') or 0)
        svc = str(s.get('service') or '').strip()
        fee = float(s.get('fee') or 0)
        due = float(s.get('amount_remaining') or 0)
        disc = float(s.get('discount_amount') or 0)
        row = conn.execute('SELECT id FROM students WHERE admission_no=?', (adm,)).fetchone()
        if row:
            mero_to_erp[mero_id] = row['id']
            enr = conn.execute(
                'SELECT course_id FROM student_courses WHERE student_id=? ORDER BY id DESC LIMIT 1',
                (row['id'],),
            ).fetchone()
            if enr:
                student_course[mero_id] = enr['course_id']
            else:
                cid = course_map[(svc, days)]
                student_course[mero_id] = cid
                conn.execute(
                    """INSERT INTO student_courses(student_id,course_id,start_date,end_date,status,
                           fee,discount,total_fee,deposit,balance)
                       VALUES(?,?,?,?,?,?,?,?,?,?)""",
                    (row['id'], cid, nepal_date(s.get('enrollment_date')), '', 'Active',
                     fee, disc, fee, paid_by_student.get(mero_id, 0.0), due),
                )
            continue
        att_rows = s.get('instructor_feedback_list') or []
        att = max(int(float(s.get('attendance') or 0)), len(att_rows))
        status = 'Completed' if (days > 0 and att >= days and due <= 0) else 'Active'
        status_counter[status] += 1
        progress = min(100, round(att * 100 / days)) if days > 0 else 0
        notes = (
            f"MeroID={mero_id}; MeroStudentNo={s.get('student_id')}; Shift={s.get('shift') or ''}; "
            f"ShiftHours={s.get('shiftTimeDuration')}; Attendance={att}; Discount={disc:.2f}; "
            f"Due={due:.2f}; Verified={bool(s.get('is_verified'))}; FromApp={bool(s.get('from_app'))}"
        )
        cur = conn.execute(
            """INSERT INTO students(admission_no,name,address,phone,license_category,package_name,
                   admission_date,status,progress,notes,created_at,updated_at,version)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,1)""",
            (adm, (s.get('name') or '').strip(), (s.get('adress') or '').strip(), digits(s.get('phone')),
             svc, f'{days} days' if days > 0 else 'Single day',
             nepal_date(s.get('enrollment_date')), status, progress, notes,
             nepal_stamp(s.get('enrollment_date')) or NOW_S, NOW_S),
        )
        erp_id = cur.lastrowid
        mero_to_erp[mero_id] = erp_id
        student_added += 1
        start = nepal_date(s.get('enrollment_date'))
        try:
            end = (datetime.date.fromisoformat(start) + datetime.timedelta(days=max(1, days))).isoformat() if start else ''
        except ValueError:
            end = ''
        cid = course_map[(svc, days)]
        student_course[mero_id] = cid
        conn.execute(
            """INSERT INTO student_courses(student_id,course_id,start_date,end_date,status,fee,discount,
                   total_fee,deposit,balance)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (erp_id, cid, start, end, status, fee, disc, fee, paid_by_student.get(mero_id, 0.0), due),
        )
        enrollment_added += 1
    summary['counts']['students_added'] = student_added
    summary['counts']['enrollments_added'] = enrollment_added
    summary['counts']['student_status'] = dict(status_counter)

    # ---------------------------------------------------------------
    # 6. Payments (receipts)
    # ---------------------------------------------------------------
    payment_added = 0
    skipped_payments = 0
    students_by_id = {int(s['id']): s for s in students}
    for mero_id, rows in receipts_by_student.items():
        erp_id = mero_to_erp[mero_id]
        s = students_by_id[mero_id]
        cid = student_course[mero_id]
        total_fee = float(s.get('fee') or 0)
        running = total_fee
        inv = invoice_by_student.get(mero_id)
        invoice_no = f"MERO-INV-{inv.get('invoice_id')}" if inv else None
        for r in rows:
            idem = f"mero-receipt-{int(r.get('id'))}"
            if conn.execute('SELECT id FROM payments WHERE idempotency_key=?', (idem,)).fetchone():
                skipped_payments += 1
                continue
            amount = float(r.get('amount') or 0)
            before = round(running, 2)
            after = round(running - amount, 2)
            running = after
            credit = round(max(0.0, -after), 2)
            conn.execute(
                """INSERT INTO payments(student_id,course_id,amount,date,method,notes,balance_before,
                       balance_after,invoice_no,receipt_no,idempotency_key,credit_after,status)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?, 'Posted')""",
                (erp_id, cid, amount, nepal_date(r.get('payment_date')), norm_method(r.get('payment_mode')),
                 f"Mero receipt {r.get('receipt_id')}; mode={r.get('payment_mode')}; issued_by={r.get('issued_by')}",
                 before, after, invoice_no, f"MERO-RCPT-{r.get('receipt_id')}", idem, credit),
            )
            payment_added += 1
    summary['counts']['payments_added'] = payment_added
    summary['counts']['payments_skipped_existing'] = skipped_payments

    # ---------------------------------------------------------------
    # 7. Invoices / billing
    # ---------------------------------------------------------------
    billing_added = 0
    for mero_id, inv in invoice_by_student.items():
        erp_id = mero_to_erp.get(mero_id)
        if not erp_id:
            continue
        invoice_no = f"MERO-INV-{inv.get('invoice_id')}"
        if conn.execute('SELECT id FROM billing WHERE invoice_no=?', (invoice_no,)).fetchone():
            continue
        s = students_by_id[mero_id]
        total = float(inv.get('amount') or 0)
        due = float(inv.get('amount_remaining') or 0)
        paid = round(total - due, 2)
        date_s = nepal_date(inv.get('Date'))
        rows = receipts_by_student.get(mero_id, [])
        method = norm_method(rows[0].get('payment_mode')) if rows else 'Cash'
        conn.execute(
            """INSERT INTO billing(invoice_no,student_id,amount,discount,tax,total,paid,due,method,date,
                   items,notes,status)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (invoice_no, erp_id, total, float(s.get('discount_amount') or 0), 0, total, paid, due,
             method, date_s, inv.get('topic') or 'New student enrollment',
             f"Mero invoice {inv.get('invoice_id')}; due_date={nepal_date(inv.get('due_date'))}; "
             f"issued_by={inv.get('issued_by')}",
             invoice_status(due, paid, date_s)),
        )
        billing_added += 1
    summary['counts']['billing_added'] = billing_added

    # ---------------------------------------------------------------
    # 8. Standalone income (non-receipt only)
    # ---------------------------------------------------------------
    income_added = 0
    for i in non_receipt_income:
        marker = f"[Mero income #{i.get('income_no') or i.get('id')}]"
        if conn.execute('SELECT id FROM incomes WHERE description LIKE ?', (marker + '%',)).fetchone():
            continue
        cat = i.get('category') or {}
        cat_name = (cat.get('name') or 'Other Income').strip()
        cat_id = income_cat_map.get(int(cat.get('id'))) if cat.get('id') is not None else None
        conn.execute(
            """INSERT INTO incomes(category,amount,date,description,source,method,status,category_id)
               VALUES(?,?,?,?,?,?, 'Posted', ?)""",
            (cat_name, float(i.get('amount') or 0), nepal_date(i.get('Date')),
             f"{marker} {(i.get('remarks') or '').strip()}".strip(),
             f"Mero: {i.get('topic') or 'Income'}", norm_method(i.get('payment_mode')), cat_id),
        )
        income_added += 1
    summary['counts']['incomes_added'] = income_added
    summary['totals']['income_target'] = income_target
    summary['totals']['payments_total'] = payments_total
    summary['totals']['standalone_income_total'] = non_receipt_total
    summary['totals']['erp_counted_income_total'] = erp_counted_income
    summary['totals']['income_difference'] = income_delta

    # ---------------------------------------------------------------
    # 9. Expenses + categories
    # ---------------------------------------------------------------
    expense_added = 0
    exp_cat_added = 0
    exp_cat_map = {}
    for e in expense_rows:
        marker = f"MERO-EXP-{e.get('expense_no') or e.get('id')}"
        if conn.execute('SELECT id FROM expenses WHERE receipt=?', (marker,)).fetchone():
            continue
        cat = e.get('category') or {}
        cat_name = (cat.get('name') or 'Miscellaneous').strip()
        if cat.get('id') is not None:
            if int(cat.get('id')) not in exp_cat_map:
                conn.execute('INSERT OR IGNORE INTO expense_categories(name,active,created_at) VALUES(?,1,?)',
                             (cat_name, NOW_S))
                row = conn.execute('SELECT id FROM expense_categories WHERE name=?', (cat_name,)).fetchone()
                exp_cat_map[int(cat.get('id'))] = row['id'] if row else None
            cat_id = exp_cat_map[int(cat.get('id'))]
        else:
            conn.execute('INSERT OR IGNORE INTO expense_categories(name,active,created_at) VALUES(?,1,?)',
                         (cat_name, NOW_S))
            cat_id = conn.execute('SELECT id FROM expense_categories WHERE name=?', (cat_name,)).fetchone()['id']
        if conn.execute('SELECT id FROM expense_categories WHERE name=?', (cat_name,)).fetchone() and cat_id is None:
            cat_id = conn.execute('SELECT id FROM expense_categories WHERE name=?', (cat_name,)).fetchone()['id']
        conn.execute(
            """INSERT INTO expenses(category,amount,date,description,receipt,recurring,vendor,method,
                   status,category_id)
               VALUES(?,?,?,?,?,0,?,?, 'Posted', ?)""",
            (cat_name, float(e.get('amount') or 0), nepal_date(e.get('Date')),
             (f"{e.get('topic') or ''} {e.get('remarks') or ''}").strip(), marker,
             (e.get('remarks') or ''), norm_method(e.get('payment_mode')), cat_id),
        )
        expense_added += 1
    summary['counts']['expenses_added'] = expense_added

    # ---------------------------------------------------------------
    # 10. Inquiries
    # ---------------------------------------------------------------
    inquiry_added = 0
    for q in inquiry_rows:
        marker = f"[Mero inquiry #{q.get('inquiry_no') or q.get('id')}]"
        if conn.execute('SELECT id FROM inquiries WHERE notes LIKE ?', (marker + '%',)).fetchone():
            continue
        conn.execute(
            """INSERT INTO inquiries(name,phone,email,address,interested_course,source,status,
                   follow_up_date,notes,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            ((q.get('name') or '').strip(), digits(q.get('phone')), '', (q.get('adress') or '').strip(),
             (q.get('service') or '').strip(), 'Mero Driving', 'Joined' if q.get('completed') else 'New',
             '', f"{marker} {(q.get('remarks') or '').strip()}".strip(),
             nepal_stamp(q.get('Date')) or NOW_S, NOW_S),
        )
        inquiry_added += 1
    summary['counts']['inquiries_added'] = inquiry_added

    # ---------------------------------------------------------------
    # 11. Assets
    # ---------------------------------------------------------------
    asset_added = 0
    for a in asset_rows:
        asset_no = str(a.get('asset_number') or a.get('asset_id') or a.get('id'))
        if conn.execute('SELECT id FROM assets WHERE asset_no=?', (asset_no,)).fetchone():
            continue
        conn.execute(
            """INSERT INTO assets(asset_no,name,category,purchase_date,cost,status,notes,created_at)
               VALUES(?,?,?,?,?,?,?,?)""",
            (asset_no, (a.get('name') or '').strip(), (a.get('category') or '').strip(), None,
             float(a.get('amount') or 0), 'In Use',
             f"Mero asset {a.get('asset_id') or a.get('id')}; {(a.get('remarks') or '').strip()}".strip(), NOW_S),
        )
        asset_added += 1
    summary['counts']['assets_added'] = asset_added

    # ---------------------------------------------------------------
    # 12. Attendance history
    # ---------------------------------------------------------------
    existing_att_markers = set()
    for row in conn.execute("SELECT notes FROM daily_attendance WHERE notes LIKE '[Mero attendance #%'"):
        text = row['notes'] or ''
        end = text.find(']')
        if end > 0:
            existing_att_markers.add(text[:end + 1])
    attendance_added = 0
    attendance_skipped = 0
    for mero_id, f in attendance_rows:
        marker = f"[Mero attendance #{f.get('id')}]"
        if marker in existing_att_markers:
            attendance_skipped += 1
            continue
        erp_id = mero_to_erp.get(mero_id)
        cid = student_course.get(mero_id)
        if not erp_id or not cid:
            continue
        date_s, check_in = nepal_dt(f.get('entry_time'))
        _, check_out = nepal_dt(f.get('exit_time'))
        if not date_s:
            continue
        feedback = (f.get('feedback') or '').strip()
        conn.execute(
            """INSERT INTO daily_attendance(student_id,course_id,date,status,check_in,check_out,notes)
               VALUES(?,?,?, 'Present', ?,?,?)""",
            (erp_id, cid, date_s, check_in, check_out,
             (marker + ' ' + feedback).strip()),
        )
        existing_att_markers.add(marker)
        attendance_added += 1
    summary['counts']['attendance_added'] = attendance_added
    summary['counts']['attendance_skipped_existing'] = attendance_skipped

    # ---------------------------------------------------------------
    # 13. Settings + audit
    # ---------------------------------------------------------------
    summary['finished_at'] = datetime.datetime.now().replace(microsecond=0).isoformat()
    recon_note = (
        f"Mero reported income Rs {income_target:,.2f}. ERP imports receipts as payments "
        f"Rs {payments_total:,.2f} plus standalone income Rs {non_receipt_total:,.2f} = "
        f"Rs {erp_counted_income:,.2f}. Difference Rs {income_delta:,.2f} = receipts present in the "
        f"receipt ledger but absent from Mero's auto-generated income ledger ({unmatched_receipts} rows, "
        f"Rs {unmatched_receipt_amount:,.2f}). Mero's income ledger also contains {surplus_rows} duplicate "
        f"receipt-payment rows worth Rs {surplus_income:,.2f}, archived verbatim in mero_archive and not "
        f"counted again."
    )
    def put_setting(key, value):
        conn.execute('INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                     (key, value))
    put_setting('mero_import_last', json.dumps(summary, ensure_ascii=False))
    put_setting('mero_import_export_dir', EX)
    put_setting('mero_import_manifest_path', os.path.join(EX, 'manifest.json'))
    put_setting('mero_import_applied_at', NOW_S)
    put_setting('mero_income_reconciliation', recon_note)
    put_setting('mero_import_archive_rows', str(summary['counts'].get('archive_rows', 0)))
    conn.execute('INSERT INTO audit_log(user,action,timestamp,details) VALUES(?,?,?,?)',
                 ('system-import', 'Mero Driving authorized full data import', NOW_S,
                  json.dumps(summary, ensure_ascii=False)))
    conn.commit()
except Exception as exc:
    conn.rollback()
    conn.close()
    raise SystemExit(f'IMPORT FAILED, rolled back: {exc}')

# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------
def one(sql, args=()):
    return conn.execute(sql, args).fetchone()[0]


checks = {
    'students_imported': one("SELECT COUNT(*) FROM students WHERE admission_no LIKE 'MB-%'"),
    'enrollments_imported': one("SELECT COUNT(*) FROM student_courses sc JOIN students s ON s.id=sc.student_id WHERE s.admission_no LIKE 'MB-%'"),
    'payments_imported': one("SELECT COUNT(*) FROM payments WHERE idempotency_key LIKE 'mero-receipt-%'"),
    'billing_imported': one("SELECT COUNT(*) FROM billing WHERE invoice_no LIKE 'MERO-INV-%'"),
    'expenses_imported': one("SELECT COUNT(*) FROM expenses WHERE receipt LIKE 'MERO-EXP-%'"),
    'incomes_imported': one("SELECT COUNT(*) FROM incomes WHERE description LIKE '[Mero income #%'"),
    'attendance_imported': one("SELECT COUNT(*) FROM daily_attendance WHERE notes LIKE '[Mero attendance #%'"),
    'instructors_imported': one("SELECT COUNT(*) FROM instructors WHERE license_no LIKE 'MERO-INS-%'"),
    'instructor_phones_present': len(
        {digits(i.get('phone')) for i in instructor_rows if digits(i.get('phone'))}
        & {digits(r[0]) for r in conn.execute('SELECT phone FROM instructors').fetchall()}
    ),
    'inquiries_imported': one("SELECT COUNT(*) FROM inquiries WHERE source='Mero Driving'"),
    'assets_imported': one("SELECT COUNT(*) FROM assets WHERE notes LIKE 'Mero asset%'"),
    'archive_rows': one('SELECT COUNT(*) FROM mero_archive'),
    'income_categories_total': one('SELECT COUNT(*) FROM income_categories'),
    'fee_sum': one("SELECT ROUND(COALESCE(SUM(total_fee),0),2) FROM student_courses sc JOIN students s ON s.id=sc.student_id WHERE s.admission_no LIKE 'MB-%'"),
    'deposit_sum': one("SELECT ROUND(COALESCE(SUM(deposit),0),2) FROM student_courses sc JOIN students s ON s.id=sc.student_id WHERE s.admission_no LIKE 'MB-%'"),
    'balance_sum': one("SELECT ROUND(COALESCE(SUM(balance),0),2) FROM student_courses sc JOIN students s ON s.id=sc.student_id WHERE s.admission_no LIKE 'MB-%'"),
    'payment_sum': one("SELECT ROUND(COALESCE(SUM(amount),0),2) FROM payments WHERE idempotency_key LIKE 'mero-receipt-%'"),
    'billing_total_sum': one("SELECT ROUND(COALESCE(SUM(total),0),2) FROM billing WHERE invoice_no LIKE 'MERO-INV-%'"),
    'billing_paid_sum': one("SELECT ROUND(COALESCE(SUM(paid),0),2) FROM billing WHERE invoice_no LIKE 'MERO-INV-%'"),
    'billing_due_sum': one("SELECT ROUND(COALESCE(SUM(due),0),2) FROM billing WHERE invoice_no LIKE 'MERO-INV-%'"),
    'expense_sum': one("SELECT ROUND(COALESCE(SUM(amount),0),2) FROM expenses WHERE receipt LIKE 'MERO-EXP-%'"),
    'income_sum': one("SELECT ROUND(COALESCE(SUM(amount),0),2) FROM incomes WHERE description LIKE '[Mero income #%'"),
    'duplicate_admission': one("SELECT COUNT(*) FROM (SELECT admission_no FROM students GROUP BY admission_no HAVING COUNT(*)>1)"),
    'duplicate_receipt': one("SELECT COUNT(*) FROM (SELECT receipt_no FROM payments WHERE receipt_no IS NOT NULL GROUP BY receipt_no HAVING COUNT(*)>1)"),
    'duplicate_invoice': one("SELECT COUNT(*) FROM (SELECT invoice_no FROM billing GROUP BY invoice_no HAVING COUNT(*)>1)"),
    'fk_violations': len(conn.execute('PRAGMA foreign_key_check').fetchall()),
    'integrity': one('PRAGMA integrity_check'),
}
summary['verification'] = checks
print('\n=== VERIFICATION ===')
print(json.dumps(checks, indent=2))

expected = {
    'students_imported': len(students),
    'enrollments_imported': len(students),
    'payments_imported': sum(receipt_count_by_student.values()),
    'billing_imported': len(invoice_by_student),
    'expenses_imported': len(expense_rows),
    'incomes_imported': len(non_receipt_income),
    'attendance_imported': len(attendance_rows),
    'instructor_phones_present': len({digits(i.get('phone')) for i in instructor_rows if digits(i.get('phone'))}),
    'inquiries_imported': len(inquiry_rows),
    'assets_imported': len(asset_rows),
    'archive_rows': archive_expected + 1,  # + manifest
    'fee_sum': 8423855.0,
    'deposit_sum': 6670405.0,
    'balance_sum': 1771450.0,
    'payment_sum': 6670405.0,
    'billing_total_sum': 8423855.0,
    'billing_paid_sum': 6652405.0,
    'billing_due_sum': 1771450.0,
    'expense_sum': 5389297.0,
    'income_sum': 14250.0,
    'duplicate_admission': 0,
    'duplicate_receipt': 0,
    'duplicate_invoice': 0,
    'fk_violations': 0,
    'integrity': 'ok',
}
problems = []
for key, want in expected.items():
    got = checks.get(key)
    if isinstance(want, float):
        if abs(float(got) - want) > 0.5:
            problems.append((key, got, want))
    elif got != want:
        problems.append((key, got, want))
if abs(round(float(checks['payment_sum']) + float(checks['income_sum']), 2) - erp_counted_income) > 0.5:
    problems.append(('erp_income_total', round(float(checks['payment_sum']) + float(checks['income_sum']), 2), erp_counted_income))
if problems:
    print('\nMISMATCHES:')
    for p in problems:
        print(' ', p)
    raise SystemExit('Verification mismatches found; review required (data committed).')
print('\nALL RECONCILIATION CHECKS PASSED')
print('Income reconciliation:', recon_note)
conn.close()
print('DONE')
