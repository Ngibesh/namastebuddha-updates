import json
import re
import sqlite3
from pathlib import Path

root = Path(__file__).resolve().parent.parent
data = json.loads((root / '_mero_export' / 'centers.json').read_text(encoding='utf-8'))
offers = data['servicesOffered']


def package_name(category, days):
    category = str(category).strip()
    days = int(days)
    if category in ('Car', 'Bike', 'scooter'):
        return f'{category} - {days} days'
    if category in ('Car vehicle Parking', 'EV Rickshaw Parking', 'Field cash bill pad Car Bike Scooter', 'EV New Car Parking'):
        day_label = 'single day' if days == 1 else f'{days} days'
        return f'{category} - {day_label}'
    return f'{category} - {days} days'


authoritative = {}
for category, days_map in offers.items():
    for days, price in days_map.items():
        name = package_name(category, days)
        authoritative[name] = (int(days), float(price))
print('AUTHORITATIVE_COUNT=', len(authoritative))
for name, (days, price) in sorted(authoritative.items()):
    print('AUTH|', name, '|', days, '|', price)

conn = sqlite3.connect(root / 'erp.db')
conn.row_factory = sqlite3.Row
rows = conn.execute("""
    SELECT c.id, c.name, c.type, c.duration_days, c.fee, c.active, c.description,
      (SELECT COUNT(*) FROM student_courses sc WHERE sc.course_id=c.id) enrollments,
      (SELECT COUNT(*) FROM payments p WHERE p.course_id=c.id) payments,
      (SELECT COUNT(*) FROM daily_attendance da WHERE da.course_id=c.id) attendance
    FROM courses c ORDER BY c.id
""").fetchall()
norm = lambda s: re.sub(r'\s+', ' ', str(s or '').strip().lower())
auth_norm = {norm(n): (n, v) for n, v in authoritative.items()}
matched = set()
print('COURSE_ROWS=', len(rows))
for r in rows:
    key = norm(r['name'])
    used = r['enrollments'] + r['payments'] + r['attendance']
    is_auth = key in auth_norm
    if is_auth:
        matched.add(key)
    print('COURSE|', r['id'], '|', r['name'], '| type=', r['type'], '| days=', r['duration_days'],
          '| active=', r['active'], '| used=', used, '| auth=', is_auth, '| fee=', r['fee'])
print('MISSING_AUTHORITATIVE=')
for key, (name, value) in auth_norm.items():
    if key not in matched:
        print('MISS|', name, '|', value)
print('NON_AUTHORITATIVE_ACTIVE=')
for r in rows:
    if r['active'] and norm(r['name']) not in auth_norm:
        print('EXTRA|', r['id'], '|', r['name'], '| used=', r['enrollments'] + r['payments'] + r['attendance'])
conn.close()
