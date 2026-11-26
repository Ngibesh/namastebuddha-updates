#!/usr/bin/env python3
"""Exercise every mobile section and editor against disposable data in Chrome."""
from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
import re
import secrets
import sys
import tempfile
import time
import traceback
import urllib.error
import urllib.request
from unittest.mock import patch
from urllib.parse import urlsplit

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ops"))
import test_mobile_permission_matrix as harness
from test_mobile_permission_matrix import Outcome

harness.LOG_PATH = ROOT / "ops" / "mobile_sections_ui.log"
SHOTS = ROOT / "ops" / "ui_sections"

INSPECT_JS = r"""
(() => {
  const visible = el => !!el && getComputedStyle(el).display !== 'none' &&
    getComputedStyle(el).visibility !== 'hidden' && el.getBoundingClientRect().width > 0;
  const active = document.querySelector('.view.active');
  const toast = document.getElementById('toast');
  return {
    view: active ? active.id : '', route: state.route,
    title: document.getElementById('module-title')?.textContent || '',
    rows: document.querySelectorAll('#module-list .item').length,
    form_visible: visible(document.getElementById('module-form')),
    fields: [...document.querySelectorAll('#module-form [data-name]')].filter(visible).map(el => el.dataset.name),
    locked_fields: [...document.querySelectorAll('#module-form [data-name]')].filter(visible)
      .filter(el => el.disabled || el.readOnly).map(el => el.dataset.name),
    loading: active ? active.querySelectorAll('.spinner').length : 0,
    all_loading: [...document.querySelectorAll('.spinner')].map(el => el.closest('.view')?.id || el.parentElement?.id || 'outside'),
    list_text: document.getElementById('module-list')?.textContent || '',
    toast: visible(toast) ? toast.textContent : '', toast_error: visible(toast) && toast.classList.contains('error'),
    overflow: document.documentElement.scrollWidth - innerWidth,
    errors: window.__qaUIErrors || []
  };
})()
"""

EXPECTED_ADD_FIELDS = {
    "courses": {"name", "type", "duration_days", "fee", "description", "active"},
    "services": {"name", "type", "duration_days", "price_per_day", "total_price", "description"},
    "inquiries": {"name", "phone", "email", "address", "interested_course", "source", "status", "follow_up_date", "notes"},
    "assets": {"asset_no", "name", "category", "purchase_date", "cost", "status", "notes"},
    "instructors": {"name", "license_no", "phone", "salary", "email", "status"},
    "employees": {"name", "role", "phone", "salary", "join_date", "status"},
    "vehicles": {"reg_no", "type", "model", "insurance_date", "fitness_date", "status", "notes"},
    "inventory": {"item", "category", "quantity", "unit_price", "supplier", "min_stock"},
    "scheduling": {"student_search", "instructor_id", "vehicle_id", "date", "time", "type", "status", "notes"},
    "attendance": {"student_search", "course_id", "date", "status", "check_in", "check_out", "notes"},
    "staff_attendance": {"staff_name", "date", "status", "check_in", "check_out", "notes"},
    "license_tests": {"student_search", "test_type", "date", "result", "score", "notes"},
    "certificates": {"student_search", "type", "issue_date", "cert_no"},
    "enrollments": {"student_search", "course_id", "start_date", "end_date", "status", "fee", "discount", "deposit"},
    "incomes": {"category", "amount", "date", "source", "method", "description"},
}
EXPECTED_EDIT_FIELDS = {
    **EXPECTED_ADD_FIELDS,
    "enrollments": {"course_id", "start_date", "end_date", "status", "fee", "discount", "deposit"},
    "notifications": {"message", "type", "date", "read"},
    "users": {"full_name", "role", "phone", "email", "active"},
}

RECORD_FIXTURES = {
    "services": ("/api/records/services", {"name": "QA UI Service", "type": "License", "duration_days": 37, "price_per_day": 500}),
    "inquiries": ("/api/records/inquiries", {"name": "QA UI Inquiry", "phone": "9800000101", "status": "New", "notes": "QA UI NOTES SENTINEL"}),
    "assets": ("/api/records/assets", {"name": "QA UI Asset", "category": "Office", "cost": 1000, "notes": "QA UI NOTES SENTINEL"}),
    "instructors": ("/api/instructors", {"name": "QA UI Instructor", "license_no": "QA-LIC", "phone": "9800000102", "salary": 1000}),
    "employees": ("/api/employees", {"name": "QA UI Employee", "role": "Staff", "phone": "9800000103", "salary": 1000}),
    "vehicles": ("/api/vehicles", {"reg_no": "QA-UI-001", "type": "Car", "model": "QA"}),
    "inventory": ("/api/inventory", {"item": "QA UI Item", "category": "Office", "quantity": 2, "unit_price": 50}),
    "scheduling": ("/api/scheduling", {"type": "Class", "status": "Scheduled"}),
    "attendance": ("/api/attendance", {"status": "Present"}),
    "staff_attendance": ("/api/records/staff_attendance", {"staff_name": "QA UI Staff", "status": "Present"}),
    "license_tests": ("/api/license_tests", {"test_type": "Trial", "result": "Pass", "score": 80}),
    "certificates": ("/api/certificates", {"type": "QA Certificate", "cert_no": "QA-UI-CERT"}),
    "notifications": ("/api/records/notifications", {"message": "QA UI notification", "type": "Info", "read": 0}),
    "incomes": ("/api/incomes", {"category": "QA Income", "amount": 100, "source": "UI test", "method": "Cash"}),
}


def seed_records(reporter, api, session, fixture):
    today = fixture["today"]
    student_id = fixture["student_ids"]["payment"]
    created = {}
    for key, (endpoint, payload) in RECORD_FIXTURES.items():
        body = dict(payload)
        if key in {"scheduling", "attendance", "staff_attendance", "license_tests", "certificates", "notifications", "incomes"}:
            body["date"] = today
        if key == "certificates":
            body["issue_date"] = today
        if key == "inquiries":
            body["follow_up_date"] = today
        if key == "assets":
            body["purchase_date"] = today
        if key in {"attendance", "license_tests", "certificates", "scheduling"}:
            body["student_id"] = student_id
        if key in {"attendance", "scheduling"}:
            body["course_id"] = fixture["course_id"]
        response = api.request(session, "POST", endpoint, body)
        row = response.data if isinstance(response.data, dict) else {}
        created[key] = row.get("id") or (row.get("record") or {}).get("id")
        reporter.check(f"fixture:{key} UI edit row", response.status in (200, 201) and bool(created[key]),
                       f"HTTP {response.status}; {harness.response_detail(response.data)}")
    return created


def shot(cdp, name):
    SHOTS.mkdir(exist_ok=True)
    result = cdp.call("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": False})
    import base64
    (SHOTS / f"{name}.png").write_bytes(base64.b64decode(result["data"]))


def inspect(cdp):
    return cdp.evaluate(INSPECT_JS)


def assert_clean(reporter, name, info, expected_view=None):
    problems = []
    if expected_view and info["view"] != expected_view:
        problems.append(f"view={info['view']} expected={expected_view}")
    if info["loading"]:
        problems.append("section still loading")
    if info["toast_error"] or info["errors"]:
        problems.append(f"errors={info['errors']}; toast={info['toast']}")
    if info["overflow"] > 1:
        problems.append(f"horizontal overflow={info['overflow']}px")
    if any(word in info["list_text"].lower() for word in ("failed to", "unauthorized", "not allowed")):
        problems.append(f"list error={info['list_text'][:100]}")
    reporter.check(name, not problems, "; ".join(problems) or
                   f"view={info['view']} rows={info['rows']} fields={len(info['fields'])}")


def fetch_public(url):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(urllib.request.Request(url, headers={"Accept": "*/*"}), timeout=10) as response:
            return response.status, response.headers.get("Content-Type", ""), response.read(2_000_000)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers.get("Content-Type", ""), exc.read(100_000)


def decode_qr(url):
    import cv2
    import numpy as np

    status, content_type, payload = fetch_public(url)
    if not payload:
        return status, content_type, ""
    image = cv2.imdecode(np.frombuffer(payload, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        return status, content_type, ""
    detector = cv2.QRCodeDetector()
    candidates = [image, cv2.resize(image, None, fx=2, fy=2, interpolation=cv2.INTER_NEAREST)]
    padded = cv2.copyMakeBorder(image, 40, 40, 40, 40, cv2.BORDER_CONSTANT, value=(255, 255, 255))
    candidates.append(padded)
    candidates.append(cv2.cvtColor(padded, cv2.COLOR_BGR2GRAY))
    for candidate in candidates:
        decoded = detector.detectAndDecode(candidate)[0]
        if decoded:
            return status, content_type, decoded
        ok, decoded_multi = detector.detectAndDecodeMulti(candidate)[:2]
        if ok and decoded_multi and decoded_multi[0]:
            return status, content_type, decoded_multi[0]
    return status, content_type, ""


def exercise_undated_records(reporter, api, session, today):
    marker = "QA Undated " + secrets.token_hex(5)
    for table, endpoint, payload in (
        ("inquiries", "/api/records/inquiries", {"name": marker + " Inquiry", "phone": "9800000199", "status": "New"}),
        ("assets", "/api/records/assets", {"name": marker + " Asset", "category": "Office", "cost": 10}),
    ):
        created = api.request(session, "POST", endpoint, payload)
        listed = api.request(session, "GET", f"/api/records?table={table}&from={today}&to={today}")
        records = (listed.data or {}).get("records", []) if isinstance(listed.data, dict) else []
        reporter.check(f"ui:{table} blank date visible via created_at", created.status in (200, 201)
                       and listed.status == 200 and any(item.get("name") == payload["name"] for item in records),
                       f"create={created.status}; list={listed.status}; records={len(records)}")


def open_section(cdp, key):
    cdp.evaluate(f"document.querySelector('#module-grid [data-module=\"{key}\"]').click()")
    special = {"statement", "revenue", "profit", "search", "students", "debtors", "payments", "invoices", "expenses", "reports"}
    if key not in special:
        cdp.wait_eval(f"currentModule === {json.dumps(key)} && state.moduleReadyKey === {json.dumps(key)} && "
                      "!document.querySelector('#module-list .spinner')", key + " ready")
    return inspect(cdp)


def exercise_module_race(reporter, cdp):
    cdp.evaluate("go('more')")
    cdp.wait_eval("document.getElementById('view-more').classList.contains('active')", "modules for race check")
    cdp.evaluate("""(() => {
      window.__qaOriginalRefs = loadModuleReferences;
      window.__qaRefReleases = [];
      loadModuleReferences = key => new Promise(resolve => window.__qaRefReleases.push(resolve))
        .then(() => window.__qaOriginalRefs(key));
    })()""")
    cdp.evaluate("document.querySelector('#module-grid [data-module=\"attendance\"]').click()")
    cdp.wait_eval("currentModule === 'attendance' && state.moduleReadyKey === ''", "delayed attendance references")
    cdp.evaluate("document.querySelector('#module-grid [data-module=\"scheduling\"]').click()")
    cdp.wait_eval("currentModule === 'scheduling' && window.__qaRefReleases.length === 2", "rapid section switch")
    cdp.evaluate("window.__qaRefReleases.splice(0).forEach(release => release())")
    cdp.wait_eval("currentModule === 'scheduling' && state.moduleReadyKey === 'scheduling' && "
                  "!document.querySelector('#module-list .spinner')", "new section wins race")
    result = cdp.evaluate("""({title:document.getElementById('module-title').textContent,
      attendanceFields:document.querySelectorAll('#module-form [data-name="check_in"]').length,
      schedulingFields:document.querySelectorAll('#module-form [data-name="instructor_id"]').length})""")
    reporter.check("ui:rapid module switch rejects stale responses", result["title"] == "Scheduling"
                   and result["attendanceFields"] == 0 and result["schedulingFields"] > 0, str(result))
    cdp.evaluate("loadModuleReferences = window.__qaOriginalRefs")
    cdp.evaluate("go('more')")
    cdp.wait_eval("document.getElementById('view-more').classList.contains('active')", "return after race check")


def exercise_modules(reporter, cdp, api, session, database):
    modules = cdp.evaluate("[...document.querySelectorAll('#module-grid [data-module]')].map(b=>b.dataset.module)")
    expected = {"statement", "revenue", "profit", "search", "courses", "services", "students", "inquiries",
                "debtors", "enrollments", "payments", "invoices", "expenses", "incomes", "attendance",
                "staff_attendance", "scheduling", "license_tests", "certificates", "instructors", "vehicles",
                "employees", "inventory", "assets", "reports", "notifications", "users", "audit_log"}
    reporter.check("ui:all 28 modules rendered", set(modules) == expected and len(modules) == 28,
                   f"count={len(modules)} modules={','.join(modules)}")
    routes = {"statement": "view-statement", "revenue": "view-revenue", "profit": "view-profit",
              "search": "view-search", "students": "view-students", "debtors": "view-debtors",
              "payments": "view-payments", "invoices": "view-billing", "expenses": "view-expenses",
              "reports": "view-reports"}
    editable = set(RECORD_FIXTURES) | {"courses", "enrollments", "notifications", "users"}
    for key in modules:
        def run(key=key):
            info = open_section(cdp, key)
            view = routes.get(key, "view-module")
            cdp.wait_eval(f"document.getElementById('{view}').classList.contains('active')", key + " view")
            if key not in routes:
                cdp.wait_eval("!document.querySelector('#module-list .spinner')", key + " list")
            elif key == "reports":
                cdp.wait_eval("document.querySelectorAll('#report-kpis .kpi').length === 10 && "
                              "!document.querySelector('#view-reports .spinner')", key + " report ready")
            elif key == "revenue":
                cdp.wait_eval("document.querySelectorAll('#revenue-month-chart .rev-col').length === 13 && "
                              "document.querySelectorAll('#revenue-year-chart .rev-col').length === 5 && "
                              "document.querySelectorAll('#revenue-kpis .kpi').length === 5", key + " analytics")
            elif key == "profit":
                cdp.wait_eval("document.querySelectorAll('#profit-month-chart .rev-col').length === 13 && "
                              "document.querySelectorAll('#profit-periods .kpi').length === 4", key + " analytics")
            elif key in {"payments", "invoices", "expenses"}:
                list_selector = {"payments": "#payments-list", "invoices": "#billing-list",
                                 "expenses": "#expenses-list"}[key]
                cdp.wait_eval(f"!document.querySelector('{list_selector} .spinner')", key + " list ready")
            else:
                cdp.wait_eval(f"!document.querySelector('#{view} .spinner')", key + " ready")
            info = inspect(cdp)
            assert_clean(reporter, f"ui:{key} opens", info, view)
            if key in routes:
                return Outcome(True, f"{key} rendered")
            if key == "audit_log":
                reporter.check("ui:audit_log read-only", info["rows"] > 0 and not cdp.evaluate(
                    "!!document.querySelector('#module-list [data-record-id] .pill-red')"), "audit rows visible; no delete")
                return Outcome(True, "audit log rendered")
            add_expected = key not in {"notifications", "users", "audit_log"}
            if add_expected:
                cdp.evaluate("document.getElementById('module-toggle').click()")
                time.sleep(0.1)
                form = inspect(cdp)
                expected_fields = EXPECTED_ADD_FIELDS.get(key, set())
                reporter.check(f"ui:{key} add editor", form["form_visible"] and set(form["fields"]) == expected_fields
                               and not form["locked_fields"],
                               f"visible={form['form_visible']} fields={form['fields']} locked={form['locked_fields']}")
                cdp.evaluate("document.getElementById('module-toggle').click()")
            else:
                reporter.check(f"ui:{key} add editor", cdp.evaluate(
                    "document.getElementById('module-toggle').classList.contains('hidden')"),
                    "read-only/no-create section hides Add")
            if key not in editable:
                return Outcome(True, "add editor checked")
            if not info["rows"]:
                reporter.check(f"ui:{key} edit control", False, "no fixture row rendered")
                return Outcome(False, "fixture row missing")
            edited_id = int(cdp.evaluate("""(() => { const b=[...document.querySelectorAll('#module-list .item .pill-gold')]
              .find(x=>x.textContent.trim()==='Edit'); if(!b)throw new Error('Edit button missing');
              const item=b.closest('[data-record-id]');if(!item)throw new Error('Edited row id missing');
              b.click();return Number(item.dataset.recordId);})()""") or 0)
            cdp.wait_eval("document.getElementById('module-form').classList.contains('hidden') === false", key + " edit form")
            form = inspect(cdp)
            expected_fields = EXPECTED_EDIT_FIELDS.get(key, set())
            reporter.check(f"ui:{key} edit editor", form["form_visible"] and set(form["fields"]) == expected_fields
                           and not form["locked_fields"],
                           f"fields={form['fields']} locked={form['locked_fields']}")
            target_course = None
            if key == "enrollments":
                target_course = cdp.evaluate("""(() => {const select=document.querySelector('#module-form [data-name="course_id"]');
                  const current=Number(select.value);const option=[...select.options]
                    .find(o=>Number(o.value)>0 && Number(o.value)!==current && !o.disabled);
                  if(!option)throw new Error('Another authoritative package is missing');
                  select.value=option.value;select.dispatchEvent(new Event('change',{bubbles:true}));
                  return {id:Number(option.value),name:option.dataset.name};})()""")
            field = "fee" if key in {"courses", "enrollments"} else "duration_days" if key == "services" else None
            if not field:
                field = cdp.evaluate("""(() => { const e=[...document.querySelectorAll('#module-form [data-name]')]
                  .find(x=>!['student_id','student_search','date','time'].includes(x.dataset.name) &&
                    ['text','number','email','tel'].includes(x.type)); return e ? e.dataset.name : ''; })()""")
            changed = cdp.evaluate(f"""(() => {{ const e=document.querySelector('#module-form [data-name="{field}"]');
              if(!e) return false; if(e.type==='number') e.value=String(Number(e.value||0)+1);
              else e.value=(e.value || 'QA UI') + ' UI'; e.dispatchEvent(new Event('input',{{bubbles:true}}));
              document.querySelector('#module-form').requestSubmit(); return true; }})()""")
            try:
                cdp.wait_eval("document.getElementById('module-form').classList.contains('hidden')", key + " save")
            except harness.CDPError:
                details = inspect(cdp)
                validity = cdp.evaluate("""(() => {const f=document.getElementById('module-form');
                  return {valid:f.checkValidity(),invalid:[...f.elements].filter(e=>!e.validity.valid)
                    .map(e=>({name:e.dataset.name||e.id,value:e.value,message:e.validationMessage}))};})()""")
                reporter.check(f"ui:{key} save validation", False, json.dumps({"ui": details, "validity": validity}))
                return Outcome(False, "save failed")
            time.sleep(0.25)
            after = inspect(cdp)
            reporter.check(f"ui:{key} saves edits", changed and not after["toast_error"] and not after["errors"],
                           f"field={field}; toast={after['toast']}; errors={after['errors']}")
            if key == "enrollments":
                response = api.request(session, "GET", "/api/enrollments?limit=500")
                enrollments = (response.data or {}).get("enrollments", []) if isinstance(response.data, dict) else []
                persisted = next((item for item in enrollments if int(item.get("id") or 0) == edited_id), None)
                db_row = harness.db_one(database, "SELECT course_id FROM student_courses WHERE id=?", (edited_id,))
                reporter.check("ui:enrollments package reassignment persists via API/DB",
                               response.status == 200 and bool(persisted) and bool(target_course)
                               and int(persisted.get("course_id") or 0) == target_course["id"]
                               and int((db_row or {}).get("course_id") or 0) == target_course["id"],
                               f"enrollment_id={edited_id}; api_course={(persisted or {}).get('course_id')}; "
                               f"db_course={(db_row or {}).get('course_id')}; target={target_course}")
            return Outcome(changed and not after["toast_error"] and not after["errors"], f"{key} edit saved")
        reporter.test(f"ui:{key} section/editor behavior", run)
        cdp.evaluate("go('more')")
        cdp.wait_eval("document.getElementById('view-more').classList.contains('active')", "return to modules")


def exercise_course_lifecycle(reporter, cdp, api, session, database, fixture):
    name = "EV Rickshaw Parking - 2 days"
    cdp.evaluate("go('more')")
    cdp.wait_eval("document.getElementById('view-more').classList.contains('active')", "modules for course lifecycle")
    open_section(cdp, "courses")
    cdp.wait_eval("!document.querySelector('#module-list .spinner')", "course list")
    response = api.request(session, "GET", "/api/courses")
    rows = (response.data or {}).get("courses", []) if isinstance(response.data, dict) else []
    row = next((item for item in rows if item.get("name") == name), None)
    course_id = int((row or {}).get("id") or 0)
    reporter.check("parity:authoritative package is available", response.status == 200 and bool(row)
                   and int(row.get("duration_days") or 0) == 2,
                   f"id={course_id}; duration={(row or {}).get('duration_days')}")
    if not course_id:
        return

    cdp.wait_eval("document.getElementById('module-list').textContent.includes(" + json.dumps(name) + ")", "Mero package row")
    cdp.evaluate("""(() => {const item=[...document.querySelectorAll('#module-list .item')]
      .find(x=>x.textContent.includes(%s));if(!item)throw new Error('Mero package row missing');
      item.querySelector('[data-course-edit]').click();})()""" % json.dumps(name))
    cdp.wait_eval("!document.getElementById('module-form').classList.contains('hidden')", "course edit form")
    editor = cdp.evaluate("""(() => {const el=document.querySelector('#module-form [data-name="duration_days"]');
      const hint=el.closest('.field').nextElementSibling;
      return {tag:el.tagName,type:el.type,min:el.min,max:el.max,value:el.value,locked:el.disabled||el.readOnly,
        hint:hint ? hint.textContent : ''};})()""")
    reporter.check("parity:course duration allows Mero overrides", editor["tag"] == "INPUT"
                   and editor["type"] == "number" and editor["value"] == "2" and not editor["locked"]
                   and "whole number from 1 to 3650" in editor["hint"], str(editor))
    cdp.evaluate("""(() => {const el=document.querySelector('#module-form [data-name="duration_days"]');
      el.value='3';el.dispatchEvent(new Event('input',{bubbles:true}));
      document.getElementById('module-form').requestSubmit();})()""")
    cdp.wait_eval("document.getElementById('module-form').classList.contains('hidden')", "Mero duration override save")
    response = api.request(session, "GET", "/api/courses")
    row = next((item for item in (response.data or {}).get("courses", []) if item.get("id") == course_id), None)
    db_row = harness.db_one(database, "SELECT duration_days FROM courses WHERE id=?", (course_id,))
    reporter.check("parity:custom Mero duration persists", response.status == 200 and bool(row)
                   and int(row.get("duration_days") or 0) == 3
                   and int((db_row or {}).get("duration_days") or 0) == 3,
                   f"api_duration={(row or {}).get('duration_days')}; db_duration={(db_row or {}).get('duration_days')}")

    cdp.wait_eval("document.getElementById('module-list').textContent.includes(" + json.dumps(name) + ")", "course after duration save")
    cdp.evaluate("""(() => {const item=[...document.querySelectorAll('#module-list .item')]
      .find(x=>x.textContent.includes(%s));if(!item)throw new Error('Mero package row missing');
      item.querySelector('[data-course-edit]').click();})()""" % json.dumps(name))
    cdp.wait_eval("!document.getElementById('module-form').classList.contains('hidden')", "course fee edit form")
    previous_fee = float((row or {}).get("fee") or 0)
    cdp.evaluate("""(() => {const fee=document.querySelector('#module-form [data-name="fee"]');
      fee.value=String(Number(fee.value||0)+1);fee.dispatchEvent(new Event('input',{bubbles:true}));
      document.getElementById('module-form').requestSubmit();})()""")
    cdp.wait_eval("document.getElementById('module-form').classList.contains('hidden')", "Mero package fee edit")
    response = api.request(session, "GET", "/api/courses")
    row = next((item for item in (response.data or {}).get("courses", []) if item.get("id") == course_id), None)
    reporter.check("parity:Mero package fee edit", response.status == 200 and bool(row)
                   and int(row.get("duration_days") or 0) == 3
                   and harness.money_equal(row.get("fee"), str(round(previous_fee + 1, 2))),
                   f"duration={(row or {}).get('duration_days')}; fee={(row or {}).get('fee')}")

    student_id = int(fixture["student_ids"]["payment"])
    start_date = fixture["today"]
    expected_end = (dt.date.fromisoformat(start_date) + dt.timedelta(days=3)).isoformat()
    open_section(cdp, "enrollments")
    cdp.wait_eval("!!document.querySelector('#module-form [data-name=\"course_id\"]')", "override enrollment selector")
    cdp.evaluate("document.getElementById('module-toggle').click()")
    cdp.wait_eval("!document.getElementById('module-form').classList.contains('hidden')", "override enrollment form")
    cdp.evaluate("""(() => {const set=(name,value)=>{const el=document.querySelector(`#module-form [data-name="${name}"]`);
        if(!el)throw new Error('Missing '+name);el.value=value;el.dispatchEvent(new Event('input',{bubbles:true}));
        el.dispatchEvent(new Event('change',{bubbles:true}));};
      set('student_search','QA payment student');set('student_id',%s);set('course_id',%s);
      set('start_date',%s);set('end_date','');set('fee',%s);set('discount','0');set('deposit','0');
      document.getElementById('module-form').requestSubmit();})()""" % (
        json.dumps(str(student_id)), json.dumps(str(course_id)), json.dumps(start_date),
        json.dumps(str((row or {}).get("fee") or 0))))
    cdp.wait_eval("document.getElementById('module-form').classList.contains('hidden')", "override enrollment save")
    response = api.request(session, "GET", "/api/enrollments?limit=500")
    enrollments = (response.data or {}).get("enrollments", []) if isinstance(response.data, dict) else []
    enrollment = next((item for item in enrollments if int(item.get("student_id") or 0) == student_id
                       and int(item.get("course_id") or 0) == course_id and item.get("start_date") == start_date), None)
    enrollment_id = int((enrollment or {}).get("id") or 0)
    db_enrollment = harness.db_one(database, "SELECT course_id,end_date FROM student_courses WHERE id=?", (enrollment_id,))
    reporter.check("parity:new enrollment end date uses duration override", response.status == 200 and bool(enrollment)
                   and enrollment.get("end_date") == expected_end
                   and int((db_enrollment or {}).get("course_id") or 0) == course_id
                   and (db_enrollment or {}).get("end_date") == expected_end,
                   f"enrollment_id={enrollment_id}; api_end={(enrollment or {}).get('end_date')}; "
                   f"db_end={(db_enrollment or {}).get('end_date')}; expected={expected_end}")

    for module in ("enrollments", "attendance"):
        open_section(cdp, module)
        cdp.wait_eval("!!document.querySelector('#module-form [data-name=\"course_id\"]')", module + " package selector")
        cdp.evaluate("document.getElementById('module-toggle').click()")
        present = cdp.evaluate("""(() => [...document.querySelectorAll('#module-form [data-name="course_id"] option')]
          .some(o=>o.dataset.name===%s))()""" % json.dumps(name))
        reporter.check(f"parity:{module} uses real package selector", present, name)

    open_section(cdp, "courses")
    cdp.wait_eval("document.getElementById('module-list').textContent.includes(" + json.dumps(name) + ")", "course before delete")
    cdp.evaluate("window.confirm=()=>true")
    cdp.evaluate("""(() => {const item=[...document.querySelectorAll('#module-list .item')]
      .find(x=>x.textContent.includes(%s));if(!item)throw new Error('Course row missing before delete');
      item.querySelector('[data-course-delete]').click();})()""" % json.dumps(name))
    cdp.wait_eval("!document.getElementById('module-list').textContent.includes(" + json.dumps(name) + ")",
                  "deleted course row removed")
    response = api.request(session, "GET", "/api/courses")
    remaining = [item for item in (response.data or {}).get("courses", []) if item.get("id") == course_id]
    tombstone = harness.db_one(database, "SELECT deleted,active FROM courses WHERE id=?", (course_id,))
    reporter.check("parity:course permanent delete", response.status == 200 and not remaining
                   and bool(tombstone) and int(tombstone.get("deleted") or 0) == 1
                   and int(tombstone.get("active") or 0) == 0,
                   f"remaining={len(remaining)}; tombstone={tombstone}")
    open_section(cdp, "enrollments")
    cdp.wait_eval("!!document.querySelector('#module-form [data-name=\"course_id\"]')", "selector after delete")
    cdp.evaluate("document.getElementById('module-toggle').click()")
    absent = cdp.evaluate("""(() => [...document.querySelectorAll('#module-form [data-name="course_id"] option')]
      .every(o=>o.dataset.name!==%s))()""" % json.dumps(name))
    reporter.check("parity:deleted package absent from selectors", absent, name)

    open_section(cdp, "courses")
    cdp.evaluate("document.getElementById('module-toggle').click()")
    cdp.wait_eval("!document.getElementById('module-form').classList.contains('hidden')", "course recreate form")
    cdp.evaluate("""(() => {
      const set=(name,value)=>{const el=document.querySelector(`#module-form [data-name="${name}"]`);
        if(!el)throw new Error('Missing '+name);el.value=value;el.dispatchEvent(new Event('input',{bubbles:true}));};
      set('name', %s);set('type','EV Rickshaw Parking');set('duration_days','2');set('fee','1');set('active','1');
      document.getElementById('module-form').requestSubmit();return true;
    })()""" % json.dumps(name))
    cdp.wait_eval("document.getElementById('module-form').classList.contains('hidden') || "
                  "(document.getElementById('toast').classList.contains('error') && "
                  "getComputedStyle(document.getElementById('toast')).display !== 'none')",
                  "deleted package recreate result", timeout=10)
    replay = inspect(cdp)
    reporter.check("parity:deleted package cannot be recreated", replay["form_visible"] and replay["toast_error"],
                   json.dumps(replay))


def exercise_financial_forms(reporter, cdp, api, session, fixture):
    student_id = fixture["student_ids"]["payment"]
    course_id = fixture["course_id"]
    marker = "QA OUTPUT NOTES " + secrets.token_hex(5)
    payment_bill = "QA-PAY-" + secrets.token_hex(4)
    invoice_bill = "QA-INV-" + secrets.token_hex(4)

    cdp.evaluate("go('payments')")
    cdp.wait_eval("document.getElementById('view-payments').classList.contains('active')", "payments form route")
    cdp.evaluate("document.getElementById('add-receipt-amount').click()")
    cdp.wait_eval("!document.getElementById('payment-form').classList.contains('hidden') && "
                  "document.getElementById('pay-student').options.length > 1", "receipt form")
    cdp.evaluate("""(() => {const s=document.getElementById('pay-student');s.value=%s;
      s.dispatchEvent(new Event('change',{bubbles:true}));})()""" % json.dumps(str(student_id)))
    cdp.wait_eval("[...document.getElementById('pay-enrollment').options].some(o=>o.value)", "payment enrollment target")
    cdp.evaluate("""(() => {const select=document.getElementById('pay-enrollment');
      const target=[...select.options].find(o=>Number(o.dataset.course)===%s);
      if(!target)throw new Error('Payment target course is missing');select.value=target.value;
      select.dispatchEvent(new Event('change',{bubbles:true}));})()""" % course_id)
    cdp.evaluate("""(() => {const set=(id,value)=>{const el=document.getElementById(id);el.value=value;
      el.dispatchEvent(new Event('input',{bubbles:true}));};
      set('pay-amount','1234.56');set('pay-method','Cash');set('pay-custom-bill',%s);set('pay-notes',%s);
      document.getElementById('payment-form').requestSubmit();})()""" % (json.dumps(payment_bill), json.dumps(marker)))
    cdp.wait_eval("document.getElementById('payment-form').classList.contains('hidden')", "receipt submit")
    response = api.request(session, "GET", "/api/payments?limit=500")
    payments = (response.data or {}).get("payments", []) if isinstance(response.data, dict) else []
    payment = next((item for item in payments if item.get("custom_bill_no") == payment_bill), None)
    payment_id = int((payment or {}).get("id") or 0)
    reporter.check("parity:receipt package/target/custom bill write", response.status == 200 and bool(payment)
                   and harness.money_equal(payment.get("amount"), "1234.56")
                   and int(payment.get("course_id") or 0) == course_id
                   and payment.get("custom_bill_no") == payment_bill and bool(payment.get("receipt_no")),
                   f"payment_id={payment_id}; keys={sorted((payment or {}).keys())}")

    cdp.evaluate("go('billing')")
    cdp.wait_eval("document.getElementById('view-billing').classList.contains('active')", "invoice route")
    cdp.evaluate("document.getElementById('billing-toggle').click()")
    cdp.wait_eval("!document.getElementById('billing-form').classList.contains('hidden') && "
                  "document.getElementById('bill-student').options.length > 1 && "
                  "[...document.getElementById('bill-course').options].some(o=>o.value)", "invoice form")
    cdp.evaluate("""(() => {const set=(id,value)=>{const el=document.getElementById(id);el.value=value;
      el.dispatchEvent(new Event('input',{bubbles:true}));el.dispatchEvent(new Event('change',{bubbles:true}));};
      set('bill-student',%s);set('bill-course',%s);set('bill-amount','5000');set('bill-additional','125');
      set('bill-discount','200');set('bill-paid','1000');set('bill-custom-bill',%s);set('bill-notes',%s);
      updateBillSummary();})()""" % (json.dumps(str(student_id)), json.dumps(str(course_id)),
                                      json.dumps(invoice_bill), json.dumps(marker)))
    totals = cdp.evaluate("({final:document.getElementById('bill-sum-final').textContent,"
                          "paid:document.getElementById('bill-sum-paid').textContent,"
                          "due:document.getElementById('bill-sum-due').textContent})")
    reporter.check("parity:invoice automatic final/advance/due", totals == {
        "final": "Rs. 4,925.00", "paid": "Rs. 1,000.00", "due": "Rs. 3,925.00"}, str(totals))
    invoice_package = cdp.evaluate("selectedPackage('#bill-course').name")
    cdp.evaluate("document.getElementById('billing-form').requestSubmit()")
    cdp.wait_eval("document.getElementById('billing-form').classList.contains('hidden')", "invoice submit")
    response = api.request(session, "GET", "/api/billing?limit=500")
    invoices = (response.data or {}).get("billing", []) if isinstance(response.data, dict) else []
    invoice = next((item for item in invoices if item.get("custom_bill_no") == invoice_bill), None)
    invoice_id = int((invoice or {}).get("id") or 0)
    reporter.check("parity:invoice package/discount/advance/custom bill write", response.status == 200 and bool(invoice)
                   and harness.money_equal(invoice.get("total"), "4925.00")
                   and harness.money_equal(invoice.get("paid"), "1000.00")
                   and harness.money_equal(invoice.get("due"), "3925.00")
                   and invoice.get("package_name") == invoice_package
                   and invoice.get("custom_bill_no") == invoice_bill
                   and harness.money_equal(invoice.get("advance_amount"), "1000.00"),
                   f"invoice_id={invoice_id}; total={(invoice or {}).get('total')}; package={(invoice or {}).get('package_name')}")
    return payment_id, invoice_id, marker


def verify_generated_documents(reporter, receipts, invoices, payment_id, invoice_id, marker):
    if not payment_id or not invoice_id:
        reporter.check("parity:generated receipt/invoice output", False, "UI-created document IDs unavailable")
        return
    from PIL import ImageDraw

    original = ImageDraw.ImageDraw.text
    receipt_text, invoice_text = [], []

    def receipt_recorder(draw, xy, text, *args, **kwargs):
        receipt_text.append(str(text))
        return original(draw, xy, text, *args, **kwargs)

    def invoice_recorder(draw, xy, text, *args, **kwargs):
        invoice_text.append(str(text))
        return original(draw, xy, text, *args, **kwargs)

    with patch.object(ImageDraw.ImageDraw, "text", receipt_recorder):
        receipts.render_receipt(payment_id)
    with patch.object(ImageDraw.ImageDraw, "text", invoice_recorder):
        invoices.render_invoice(invoice_id)
    receipt_ok = (bool(receipt_text) and receipt_text[-1].startswith("Issued by: QA Admin")
                  and any("Rs." in text and "1,234.56" in text for text in receipt_text)
                  and any("Car - 5 days" in text for text in receipt_text)
                  and any(text == "Bill No" for text in receipt_text)
                  and any(text.startswith("QA-PAY-") for text in receipt_text))
    invoice_ok = (bool(invoice_text) and invoice_text[-1].startswith("Issued by: QA Admin")
                  and any(text.startswith("Bill No: QA-INV-") for text in invoice_text)
                  and all(any(expected in text for text in invoice_text) for expected in (
                      "Car - 5 days", "Additional charges / tax", "Discount",
                      "Rs. 4,925.00", "Rs. 1,000.00", "Rs. 3,925.00")))
    clean = all(marker not in text and "notes" not in text.lower() and "description" not in text.lower()
                for text in receipt_text + invoice_text)
    reporter.check("parity:receipt PIL output Rs/package/bill/Issued-by-last", receipt_ok,
                   f"last={receipt_text[-1] if receipt_text else ''}; draws={len(receipt_text)}")
    reporter.check("parity:invoice PIL output Rs/discount/advance/bill/Issued-by-last", invoice_ok,
                   f"last={invoice_text[-1] if invoice_text else ''}; draws={len(invoice_text)}")
    reporter.check("parity:receipt/invoice omit notes and description", clean, marker)


def exercise_search_and_print(reporter, cdp, fixture, created):
    for query, label in (("QA UI Instructor", "Instructor"), ("QA-UI-001", "Vehicle"),
                         ("QA-UI-CERT", "Certificate")):
        cdp.evaluate("go('search')")
        cdp.wait_eval("document.getElementById('view-search').classList.contains('active')", "search route")
        cdp.evaluate("document.getElementById('all-search-input').value=%s;"
                     "document.getElementById('all-search-run').click()" % json.dumps(query))
        cdp.wait_eval("document.getElementById('all-search-status').textContent.includes('matching records')", query + " search")
        text = cdp.evaluate("document.getElementById('all-search-results').textContent")
        reporter.check(f"parity:search includes {label.lower()}", query in text and label in text, text[:240])

    cdp.evaluate("""(() => {window.__qaPrints=[];
      window.addEventListener('nb-print-request',e=>{window.__qaPrints.push(e.detail);
        const f=document.getElementById('nb-print-frame');if(f&&f.contentWindow)f.contentWindow.print=()=>{};});
    })()""")
    cdp.evaluate("go('more')")
    cdp.wait_eval("document.getElementById('view-more').classList.contains('active')", "modules for print")
    open_section(cdp, "certificates")
    cdp.wait_eval("!!document.querySelector('[data-certificate-print]')", "certificate print control")
    before = cdp.evaluate("window.__qaPrints.length")
    cdp.evaluate("document.querySelector('[data-certificate-print]').click()")
    cdp.wait_eval("window.__qaPrints.length > " + str(before), "certificate print request")
    printed = cdp.evaluate("window.__qaPrints[window.__qaPrints.length-1]")
    reporter.check("parity:certificate print content", "QA-UI-CERT" in printed["html"]
                   and "QA payment student" in printed["html"] and "Authorized Signature" in printed["html"],
                   f"title={printed['title']}; chars={len(printed['html'])}")
    for module in ("inquiries", "assets", "certificates"):
        open_section(cdp, module)
        cdp.wait_eval("!document.getElementById('module-statement').classList.contains('hidden')", module + " statement")
        before = cdp.evaluate("window.__qaPrints.length")
        cdp.evaluate("document.getElementById('module-statement').click()")
        cdp.wait_eval("window.__qaPrints.length > " + str(before), module + " statement print")
        html = cdp.evaluate("window.__qaPrints[window.__qaPrints.length-1].html")
        reporter.check(f"parity:{module} statement excludes notes", "<table>" in html
                       and "QA UI NOTES SENTINEL" not in html and "notes" not in html.lower(),
                       f"chars={len(html)}")


def exercise_analytics_values(reporter, cdp, api, session):
    today = cdp.evaluate("nepalToday()")
    response = api.request(session, "GET", "/api/statement?from=" + today + "&to=" + today)
    statement = response.data if isinstance(response.data, dict) else {}
    revenue = float((statement.get("income") or {}).get("fees") or 0)
    expense = float(statement.get("expenses") or 0)
    cdp.evaluate("go('revenue')")
    cdp.wait_eval("document.querySelectorAll('#revenue-kpis .kpi').length === 5", "revenue KPI values")
    actual = cdp.evaluate("document.querySelector('#revenue-kpis .kpi .k-value').textContent")
    reporter.check("parity:revenue Today equals posted fee payments", response.status == 200
                   and actual == "Rs. {:,.2f}".format(revenue), f"expected={revenue}; actual={actual}")
    cdp.evaluate("go('profit')")
    cdp.wait_eval("document.querySelectorAll('#profit-periods .kpi').length === 4", "profit KPI values")
    values = cdp.evaluate("[...document.querySelectorAll('#profit-periods .kpi:first-child .stat-line b')].map(x=>x.textContent)")
    expected = ["Rs. {:,.2f}".format(revenue), "Rs. {:,.2f}".format(expense),
                "Rs. {:,.2f}".format(revenue - expense)]
    reporter.check("parity:profit Today equals revenue minus expenses", values == expected,
                   f"expected={expected}; actual={values}")


def exercise_offline_expense(reporter, cdp, api, session, database):
    marker = "QA Offline " + secrets.token_hex(6)
    cdp.evaluate("go('expenses')")
    cdp.wait_eval("document.getElementById('view-expenses').classList.contains('active') && "
                  "!document.querySelector('#expenses-list .spinner')", "online expense cache")
    cdp.wait_eval("'serviceWorker' in navigator && !!navigator.serviceWorker.controller", "service worker control")
    shell = cdp.evaluate("""(async () => {const names=await caches.keys();let cached=false;
      for(const name of names){cached=!!(await (await caches.open(name)).match(location.origin+'/mobile')) || cached;}
      return {active:!!navigator.serviceWorker.controller,names,cached};})()""", await_promise=True)
    reporter.check("parity:offline shell cached by service worker", bool(shell.get("cached")), str(shell))
    cdp.call("Network.emulateNetworkConditions", {
        "offline": True, "latency": 0, "downloadThroughput": 0, "uploadThroughput": 0})
    cdp.wait_eval("navigator.onLine === false", "Chrome offline")
    cdp.evaluate("document.getElementById('expense-toggle').click()")
    cdp.wait_eval("!document.getElementById('expense-form').classList.contains('hidden')", "offline expense form")
    cdp.evaluate("""(() => {const set=(id,value)=>{const el=document.getElementById(id);el.value=value;
      el.dispatchEvent(new Event('input',{bubbles:true}));};
      set('exp-category',%s);set('exp-amount','321.09');set('exp-date',nepalToday());
      set('exp-vendor','QA Offline Vendor');set('exp-method','Cash');set('exp-description','durable replay probe');
      document.getElementById('expense-form').requestSubmit();})()""" % json.dumps(marker))
    try:
        cdp.wait_eval("nbQueue().items.some(i=>i.path==='/api/expenses' && i.status==='LOCAL_PENDING')", "offline queue item", timeout=10)
    except harness.CDPError:
        details = cdp.evaluate("""(() => {const f=document.getElementById('expense-form');
          return {valid:f.checkValidity(),values:[...f.elements].filter(e=>e.name||e.id).map(e=>({id:e.id,value:e.value,valid:e.validity.valid,message:e.validationMessage})),
            queue:nbQueue().items,scopeReady:nbScopeReady(),scope:NB_SCOPE_ID,local:nbLocalActive(),token:!!state.token};})()""")
        reporter.check("parity:offline expense queues durably", False, json.dumps(details))
        cdp.call("Network.emulateNetworkConditions", {
            "offline": False, "latency": 0, "downloadThroughput": -1, "uploadThroughput": -1})
        return
    queued = cdp.evaluate("nbQueue().items.find(i=>i.path==='/api/expenses')")
    stored = cdp.evaluate("""(() => {const keys=Object.keys(localStorage).filter(k=>k.startsWith('nb_offline_queue:v1:'));
      return {keys,text:keys.map(k=>localStorage.getItem(k)).join('')};})()""")
    safe = (bool(stored["keys"]) and marker in stored["text"] and session.token not in stored["text"]
            and not any(str(k).lower() == "authorization" for k in queued.get("headers", {})))
    reporter.check("parity:offline write durable/scoped/no bearer", safe,
                   f"keys={len(stored['keys'])}; queue_id={queued['id']}; headers={sorted(queued.get('headers', {}))}")
    cdp.call("Page.reload")
    try:
        cdp.wait_eval("document.readyState==='complete' && document.body.classList.contains('logged-in') && "
                      "typeof nbQueue==='function' && nbScopeReady()", "offline reload", timeout=15)
    except harness.CDPError:
        details = cdp.evaluate("""(() => {let s=null;try{s=JSON.parse(localStorage.getItem('nb_user')||'null');}catch(e){}
          return {url:location.href,ready:document.readyState,logged:document.body.classList.contains('logged-in'),
            scopeReady:typeof nbScopeReady==='function'?nbScopeReady():false,scope:typeof NB_SCOPE_ID==='undefined'?null:NB_SCOPE_ID,
            storedUser:s&&s.id,token:typeof state==='undefined'?false:!!state.token,
            controlled:!!navigator.serviceWorker.controller,queue:typeof nbQueue==='function'?nbQueue().items:null};})()""")
        reporter.check("parity:offline app restarts from cached shell", False, str(details))
        cdp.call("Network.emulateNetworkConditions", {
            "offline": False, "latency": 0, "downloadThroughput": -1, "uploadThroughput": -1})
        return
    persisted = cdp.evaluate("nbQueue().items.some(i=>i.path==='/api/expenses' && i.body.includes(" +
                             json.dumps(marker) + "))")
    reporter.check("parity:offline queue survives reload", persisted, marker)
    cdp.call("Network.emulateNetworkConditions", {
        "offline": False, "latency": 0, "downloadThroughput": -1, "uploadThroughput": -1})
    cdp.wait_eval("navigator.onLine === true", "Chrome reconnect")
    cdp.evaluate("nbQueueDrain()", await_promise=True)
    cdp.wait_eval("nbQueue().items.length === 0", "queue acknowledged")
    rows = harness.db_all(database, "SELECT id,category,amount FROM expenses WHERE category=?", (marker,))
    reporter.check("parity:offline replay creates exactly one row", len(rows) == 1
                   and harness.money_equal(rows[0].get("amount"), "321.09"), f"rows={rows}")
    cdp.evaluate("nbQueueDrain()", await_promise=True)
    rows_again = harness.db_all(database, "SELECT id FROM expenses WHERE category=?", (marker,))
    reporter.check("parity:offline replay is idempotent", len(rows_again) == 1, f"rows={len(rows_again)}")


def exercise_core(reporter, cdp, base):
    cdp.evaluate("go('dashboard')")
    cdp.wait_eval("document.getElementById('view-dashboard').classList.contains('active') && "
                  "!document.querySelector('#view-dashboard .spinner')", "dashboard section")
    reporter.check("ui:dashboard section renders", not inspect(cdp)["errors"], "dashboard runtime clean")

    cdp.evaluate("go('admission')")
    cdp.wait_eval("document.getElementById('view-admission').classList.contains('active')", "admission form")
    required = ["a-name", "a-custom-bill", "a-course", "a-amount", "a-discount-amount", "a-final", "a-advance", "a-balance"]
    present = cdp.evaluate("[" + ",".join(json.dumps("#" + item) for item in required) + "].map(s=>!!document.querySelector(s))")
    reporter.check("ui:digital admission controls", all(present), f"controls={dict(zip(required, present))}")
    cdp.evaluate("document.getElementById('a-amount').value='10000';document.getElementById('a-discount-amount').value='1234.56';document.getElementById('a-advance').value='3456.78';calcAdmissionFinal()")
    values = cdp.evaluate("({final:document.getElementById('a-final').value,balance:document.getElementById('a-balance').value,readonly:document.getElementById('a-final').readOnly})")
    reporter.check("ui:admission automatic money", values["readonly"] and values["final"] == "8765.44" and values["balance"] == "5308.66", str(values))
    shot(cdp, "digital-admission")

    cdp.evaluate("state.studentCourse='All';state.studentQuery='';go('students')")
    cdp.wait_eval("document.querySelectorAll('#students-list .item').length > 0", "student rows", timeout=30)
    cdp.evaluate("document.querySelector('#students-list .item').click()")
    cdp.wait_eval("document.getElementById('view-student').classList.contains('active') && "
                  "state.sdBase && Number(state.sdBase.id)===Number(state.currentStudent) && "
                  "document.getElementById('sd-name').textContent !== '…'", "student detail")
    cdp.evaluate("document.getElementById('sd-edit').click()")
    cdp.wait_eval("!document.getElementById('sd-edit-form').classList.contains('hidden')", "student edit form")
    cdp.wait_eval("document.querySelectorAll('#sd-enrollments .sd-enroll-edit').length > 0", "enrollment edit controls")
    cdp.evaluate("document.querySelector('#sd-enrollments .sd-enroll-edit').click()")
    cdp.wait_eval("Number(document.getElementById('enroll-edit-id').value) > 0 && "
                  "document.getElementById('enroll-deposit').readOnly", "enrollment edit mode")
    student_edit = cdp.evaluate("""(() => {const ids=['edit-admission','edit-name','edit-father','edit-mother','edit-phone',
      'edit-status','edit-license','edit-package','edit-address','edit-dob','edit-blood','edit-citizenship',
      'edit-guardian','edit-emergency','edit-email','edit-custom-bill','edit-temp-address'];
      return {editable:ids.filter(id=>{const e=document.getElementById(id);return e&&!e.disabled&&!e.readOnly;}),
        api_gaps:{date:document.getElementById('edit-admission-date').readOnly,
          instructor:document.getElementById('edit-instructor').disabled,
          notes:document.getElementById('edit-notes').readOnly},
        enrollment_fields:['enroll-course','enroll-start','enroll-end','enroll-status','enroll-fee','enroll-discount']
          .filter(id=>{const e=document.getElementById(id);return !!e&&!e.disabled&&!e.readOnly;}),
        deposit_readonly:document.getElementById('enroll-deposit').readOnly};})()""")
    reporter.check("ui:student edit supported fields", len(student_edit["editable"]) == 17
                   and not any(student_edit["api_gaps"].values()) and len(student_edit["enrollment_fields"]) == 6
                   and student_edit["deposit_readonly"],
                   str(student_edit))
    cdp.evaluate("document.getElementById('enroll-cancel').click()")
    enrollment_reset = cdp.evaluate("""(() => ({edit_id:document.getElementById('enroll-edit-id').value,
      deposit:document.getElementById('enroll-deposit').value,
      readonly:document.getElementById('enroll-deposit').readOnly,
      label:document.getElementById('enroll-deposit-label').textContent}))()""")
    reporter.check("ui:enrollment cancel restores editable advance", enrollment_reset["edit_id"] == ""
                   and enrollment_reset["deposit"] == "0" and not enrollment_reset["readonly"]
                   and enrollment_reset["label"] == "DEPOSIT", str(enrollment_reset))
    cdp.evaluate("document.getElementById('sd-edit').click()")
    cdp.evaluate("""(() => {
      window.__qaOpened=[];
      window.__qaOriginalNative=window.NamasteNative || null;
      window.NamasteNative=Object.assign({}, window.NamasteNative || {}, {
        openExternal: url => window.__qaOpened.push(String(url))
      });
      window.open=url => { window.__qaOpened.push(String(url)); return null; };
    })()""")
    cdp.evaluate("document.getElementById('sd-admission').click()")
    cdp.wait_eval("window.__qaOpened.length === 1", "external admission link")
    url = cdp.evaluate("window.__qaOpened[0]")
    cdp.evaluate("window.NamasteNative=window.__qaOriginalNative")
    parts = urlsplit(url)
    segments = parts.path.strip("/").split("/")
    valid_link = (parts.scheme == "http" and parts.netloc == urlsplit(base).netloc
                  and len(segments) == 2 and segments[0] == "admissions" and len(segments[1]) >= 16)
    reporter.check("ui:student digital admission QR link", valid_link, url)
    public_status = 0
    public_data = {}
    token = segments[1] if len(segments) == 2 else ""
    if valid_link:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(urllib.request.Request(
                base + "/api/public/admissions/" + token, headers={"Accept": "application/json"}
            ), timeout=10) as response:
                public_status = response.status
                public_data = json.loads(response.read(1_000_000).decode("utf-8"))
        except urllib.error.HTTPError as exc:
            public_status = exc.code
            exc.close()
    reporter.check("ui:public digital admission form data", public_status == 200
                   and public_data.get("token") == segments[1] and bool(public_data.get("form_no")),
                   f"HTTP {public_status}; form={public_data.get('form_no')}; student={public_data.get('student_id')}")
    if valid_link:
        qr_status, qr_type, decoded = decode_qr(base + "/admissions/" + token + "/qr.png")
        decoded_parts = urlsplit(decoded) if decoded else None
        reporter.check("ui:admission QR image decodes to public form", qr_status == 200
                       and "image/png" in qr_type and bool(decoded_parts)
                       and decoded_parts.path == parts.path and len(decoded_parts.path.strip("/").split("/")) == 2,
                       f"HTTP {qr_status}; decoded={decoded}")
        page_status, page_type, page = fetch_public(url)
        html = page.decode("utf-8", "replace")
        reporter.check("ui:QR destination is no-login editable admission form", page_status == 200
                       and "text/html" in page_type and 'id="public-admission-form"' in html
                       and 'id="admission-save"' in html, f"HTTP {page_status}; bytes={len(page)}")
    shot(cdp, "student-admission-link")

    cdp.evaluate("go('settings')")
    cdp.wait_eval("document.getElementById('view-settings').classList.contains('active')", "settings")
    cdp.evaluate("document.getElementById('theme-toggle').click()")
    light = cdp.evaluate("document.body.classList.contains('light') && localStorage.getItem('nb_theme')==='light'")
    reporter.check("ui:light theme persists", light, f"light={light}")
    shot(cdp, "settings-light")
    cdp.evaluate("document.getElementById('theme-toggle').click()")
    cdp.evaluate("(()=>{const s=document.getElementById('lang-select');s.value='ne';s.dispatchEvent(new Event('change'));})()")
    nepali = cdp.evaluate("localStorage.getItem('nb_lang')==='ne' && document.documentElement.lang==='ne'")
    reporter.check("ui:Nepali language applies", nepali, f"nepali={nepali}")
    shot(cdp, "settings-nepali")
    cdp.evaluate("(()=>{const s=document.getElementById('lang-select');s.value='en';s.dispatchEvent(new Event('change'));})()")


def exercise_student_refresh_races(reporter, cdp):
    cdp.evaluate("""(() => {
      const q=window.__qaStudentRace={originalApi:api,originalEnrollments:loadStudentEnrollments,
        snapshot:{student:state.currentStudent,request:state.studentRequestId,financial:state.studentFinancialRequest,
          fee:document.getElementById('sd-fee').textContent,paid:document.getElementById('sd-paid').textContent,
          due:document.getElementById('sd-due').textContent,credit:document.getElementById('sd-credit').textContent,
          payments:document.getElementById('sd-payments').innerHTML},started:false,enrollCalls:0,release:null};
      q.response=new Promise(resolve=>{q.release=resolve;});
      api=async path=>{
        if(path===`/api/students/${state.currentStudent}/financials`){q.started=true;return q.response;}
        return q.originalApi(path);
      };
      loadStudentEnrollments=async()=>{q.enrollCalls++;};
      q.refresh=refreshStudentLive();
    })()""")
    cdp.wait_eval("window.__qaStudentRace.started", "stale financial request starts")
    cdp.evaluate("""(() => {
      const q=window.__qaStudentRace;state.currentStudent=Number(q.snapshot.student)+1000000;state.studentRequestId++;
      document.getElementById('sd-fee').textContent='QA NEW STUDENT FEE';
      document.getElementById('sd-payments').innerHTML='<div id="qa-new-student-payments">QA NEW PAYMENTS</div>';
      q.release({total_fee:999999,total_paid:888888,total_due:111111,credit:777777,payments:[{id:1}]});
    })()""")
    cdp.evaluate("window.__qaStudentRace.refresh", await_promise=True)
    stale_financial = cdp.evaluate("""({fee:document.getElementById('sd-fee').textContent,
      payments:document.getElementById('sd-payments').textContent,enrollCalls:window.__qaStudentRace.enrollCalls})""")
    reporter.check("sync:stale financial response cannot overwrite another student", stale_financial["fee"] == "QA NEW STUDENT FEE"
                   and "QA NEW PAYMENTS" in stale_financial["payments"] and stale_financial["enrollCalls"] == 0,
                   str(stale_financial))
    cdp.evaluate("""(() => {
      const q=window.__qaStudentRace,s=q.snapshot;api=q.originalApi;loadStudentEnrollments=q.originalEnrollments;
      state.currentStudent=s.student;state.studentRequestId=s.request;state.studentFinancialRequest=s.financial;
      document.getElementById('sd-fee').textContent=s.fee;document.getElementById('sd-paid').textContent=s.paid;
      document.getElementById('sd-due').textContent=s.due;document.getElementById('sd-credit').textContent=s.credit;
      document.getElementById('sd-payments').innerHTML=s.payments;
    })()""")

    cdp.evaluate("""(() => {
      const select=document.getElementById('enroll-course');
      window.__qaCourseRace={originalCatalog:loadPackageCatalog,html:select.innerHTML,value:select.value,
        calls:0,started:false,release:null};
      state.enrollmentFormOpen=true;
      loadPackageCatalog=async()=>{window.__qaCourseRace.calls++;return[];};
    })()""")
    cdp.evaluate("fillCourseSelect('#enroll-course')", await_promise=True)
    pre_guard = cdp.evaluate("window.__qaCourseRace.calls")
    reporter.check("sync:enrollment edit blocks course catalogue refresh before loading", pre_guard == 0,
                   f"catalogue_calls={pre_guard}")
    cdp.evaluate("""(() => {
      const q=window.__qaCourseRace;state.enrollmentFormOpen=false;q.response=new Promise(resolve=>{q.release=resolve;});
      loadPackageCatalog=async()=>{q.started=true;return q.response;};q.fill=fillCourseSelect('#enroll-course');
    })()""")
    cdp.wait_eval("window.__qaCourseRace.started", "late course catalogue starts")
    cdp.evaluate("""(() => {
      const q=window.__qaCourseRace,select=document.getElementById('enroll-course');
      state.enrollmentFormOpen=true;
      const option=document.createElement('option');option.value='qa-edit-selection';option.textContent='QA EDIT SELECTION';
      select.appendChild(option);select.value='qa-edit-selection';
      q.release([{id:'qa-late-course',name:'QA LATE COURSE',fee:9999,duration_days:1}]);
    })()""")
    cdp.evaluate("window.__qaCourseRace.fill", await_promise=True)
    late_course = cdp.evaluate("""({value:document.getElementById('enroll-course').value,
      kept:[...document.getElementById('enroll-course').options].some(o=>o.value==='qa-edit-selection'),
      late:[...document.getElementById('enroll-course').options].some(o=>o.value==='qa-late-course')})""")
    reporter.check("sync:late catalogue response cannot overwrite enrollment selection", late_course["value"] == "qa-edit-selection"
                   and late_course["kept"] and not late_course["late"], str(late_course))
    cdp.evaluate("""(() => {
      const q=window.__qaCourseRace,select=document.getElementById('enroll-course');
      loadPackageCatalog=q.originalCatalog;state.enrollmentFormOpen=false;select.innerHTML=q.html;select.value=q.value;
    })()""")


def exercise_sync_refresh_safety(reporter, cdp):
    cdp.evaluate("state.studentCourse='All';state.studentQuery='';go('students')")
    cdp.wait_eval("document.querySelectorAll('#students-list .item').length > 0", "sync safety students", timeout=30)
    cdp.evaluate("""(() => {
      window.__qaOriginalOpenStudent=openStudent;
      window.__qaOpenCalls=[];
      window.openStudent=async (...args)=>{window.__qaOpenCalls.push(args);return window.__qaOriginalOpenStudent(...args);};
      document.querySelector('#students-list .item').click();
    })()""")
    cdp.wait_eval("state.route==='student' && state.sdBase && document.getElementById('sd-name').textContent!=='…'", "sync safety student detail")
    cdp.evaluate("window.__qaOpenCalls=[];state.enrollmentFormOpen=false;document.getElementById('sd-edit-form').classList.add('hidden');document.activeElement.blur()")
    cdp.evaluate("nbRefreshVisibleAfterReplay()", await_promise=True)
    idle = cdp.evaluate("window.__qaOpenCalls")
    reporter.check("sync:idle student detail refreshes without opening a new form", len(idle) == 1
                   and len(idle[0]) == 2 and idle[0][1] is True, f"calls={idle}")

    cdp.evaluate("document.getElementById('sd-edit').click()")
    cdp.wait_eval("!document.getElementById('sd-edit-form').classList.contains('hidden') && "
                  "!document.getElementById('sd-edit').disabled", "sync safety student edit")
    cdp.evaluate("""(() => {
      const name=document.getElementById('edit-name');name.focus();
      name.value='QA DIRTY STUDENT ' + Date.now();name.dispatchEvent(new Event('input',{bubbles:true}));name.blur();
      window.__qaDirtyName=name.value;window.__qaOpenCalls=[];
    })()""")
    cdp.evaluate("nbRefreshVisibleAfterReplay()", await_promise=True)
    dirty_student = cdp.evaluate("({value:document.getElementById('edit-name').value,expected:window.__qaDirtyName,calls:window.__qaOpenCalls,dirty:nbFormDirty(document.getElementById('sd-edit-form'))})")
    reporter.check("sync:dirty student edit survives replay refresh", dirty_student["value"] == dirty_student["expected"]
                   and not dirty_student["calls"] and dirty_student["dirty"], str(dirty_student))
    cdp.evaluate("document.getElementById('sd-edit-form').reset();document.getElementById('sd-edit-form').classList.add('hidden')")

    cdp.evaluate("document.querySelector('#sd-enrollments .sd-enroll-edit').click()")
    cdp.wait_eval("Number(document.getElementById('enroll-edit-id').value)>0", "sync safety enrollment edit")
    cdp.evaluate("""(() => {
      const fee=document.getElementById('enroll-fee');fee.focus();fee.value='4321.09';fee.dispatchEvent(new Event('input',{bubbles:true}));fee.blur();
      window.__qaDirtyFee=fee.value;window.__qaDirtyEnrollment=document.getElementById('enroll-edit-id').value;window.__qaOpenCalls=[];
    })()""")
    cdp.evaluate("nbRefreshVisibleAfterReplay()", await_promise=True)
    dirty_enrollment = cdp.evaluate("({fee:document.getElementById('enroll-fee').value,expected:window.__qaDirtyFee,id:document.getElementById('enroll-edit-id').value,expected_id:window.__qaDirtyEnrollment,calls:window.__qaOpenCalls,dirty:nbFormDirty(document.getElementById('enroll-form'))})")
    reporter.check("sync:dirty enrollment edit survives replay refresh", dirty_enrollment["fee"] == dirty_enrollment["expected"]
                   and dirty_enrollment["id"] == dirty_enrollment["expected_id"] and not dirty_enrollment["calls"]
                   and dirty_enrollment["dirty"], str(dirty_enrollment))
    cdp.evaluate("""(() => {
      const fee=document.getElementById('enroll-fee');fee.focus();
      const form=document.getElementById('enroll-form');form.reset();
      window.__qaResetState={focused:document.activeElement===fee,contains:form.contains(document.activeElement),
        open:state.enrollmentFormOpen,typing:rtIsTyping(),dirty:nbFormDirty(form)};
    })()""")
    reset_state = cdp.evaluate("window.__qaResetState")
    reporter.check("sync:reset blurs enrollment input and resumes realtime refresh", not reset_state["focused"]
                   and not reset_state["contains"] and not reset_state["open"] and not reset_state["typing"]
                   and not reset_state["dirty"], str(reset_state))
    exercise_student_refresh_races(reporter, cdp)

    cdp.evaluate("state.studentQuery='';go('students')")
    cdp.wait_eval("state.route==='students'", "sync safety list route")
    cdp.evaluate("""(() => {
      window.__qaOriginalLoadStudents=loadStudents;window.__qaLoadCalls=0;window.__qaLoadActive=0;window.__qaLoadMax=0;
      window.__qaReleaseLoad=null;
      window.loadStudents=async () => {window.__qaLoadCalls++;window.__qaLoadActive++;window.__qaLoadMax=Math.max(window.__qaLoadMax,window.__qaLoadActive);
        await new Promise(resolve=>{window.__qaReleaseLoad=resolve;});window.__qaLoadActive--;};
      window.__qaRefreshOne=nbRefreshVisibleAfterReplay();window.__qaRefreshTwo=nbRefreshVisibleAfterReplay();
    })()""")
    cdp.wait_eval("window.__qaLoadCalls===1 && window.__qaLoadActive===1", "single-flight refresh starts once")
    cdp.evaluate("window.__qaReleaseLoad()")
    cdp.wait_eval("window.__qaLoadCalls===2 && window.__qaLoadActive===1", "queued refresh runs after first")
    cdp.evaluate("window.__qaReleaseLoad()")
    cdp.wait_eval("window.__qaLoadActive===0 && !_nbRefreshBusy", "single-flight refresh drains")
    cdp.evaluate("Promise.all([window.__qaRefreshOne,window.__qaRefreshTwo]);loadStudents=window.__qaOriginalLoadStudents")
    flight = cdp.evaluate("({calls:window.__qaLoadCalls,max:window.__qaLoadMax,busy:_nbRefreshBusy})")
    reporter.check("sync:replay and realtime refresh cannot overlap", flight["calls"] == 2 and flight["max"] == 1
                   and not flight["busy"], str(flight))

    cdp.evaluate("go('debtors')")
    cdp.wait_eval("document.querySelectorAll('#debtor-list [data-debtor-id]').length>0", "sync safety debtors", timeout=30)
    cdp.evaluate("""(() => {
      window.__qaDebtorCalls=[];window.openStudent=async id=>{window.__qaDebtorCalls.push(id);};
    })()""")
    cdp.evaluate("loadDebtors(true)", await_promise=True)
    cdp.evaluate("loadDebtors(true)", await_promise=True)
    cdp.evaluate("document.querySelector('#debtor-list [data-debtor-id]').click()")
    debtor_calls = cdp.evaluate("window.__qaDebtorCalls")
    reporter.check("sync:repeated debtor refresh keeps one click handler", len(debtor_calls) == 1, f"calls={debtor_calls}")
    exercise_debtor_refresh_race(reporter, cdp)
    cdp.evaluate("window.openStudent=window.__qaOriginalOpenStudent")


def exercise_debtor_refresh_race(reporter, cdp):
    cdp.evaluate("""(() => {
      const q=window.__qaDebtorRace={originalApi:api,course:state.debtorCourse,query:state.debtorQuery,requests:[]};
      api=async path=>new Promise(resolve=>q.requests.push({path,resolve}));q.first=loadDebtors(true);
    })()""")
    cdp.wait_eval("window.__qaDebtorRace.requests.length===1", "first debtor request starts")
    cdp.evaluate("""(() => {
      const q=window.__qaDebtorRace;state.debtorQuery='QA NEW FILTER';q.second=loadDebtors(true);
    })()""")
    cdp.wait_eval("window.__qaDebtorRace.requests.length===2", "second debtor request starts")
    cdp.evaluate("""(() => {
      const q=window.__qaDebtorRace;q.requests[1].resolve({summary:{debtors:1,total:123,by_course:{Car:123}},
        debtors:[{id:9990001,name:'QA NEW DEBTOR',admission_no:'QA-NEW',course_name:'Car',paid:10,balance:123,payment_status:'Due'}]});
    })()""")
    cdp.evaluate("window.__qaDebtorRace.second", await_promise=True)
    cdp.evaluate("""(() => {
      const q=window.__qaDebtorRace;q.requests[0].resolve({summary:{debtors:1,total:999,by_course:{Bike:999}},
        debtors:[{id:9990002,name:'QA STALE DEBTOR',admission_no:'QA-STALE',course_name:'Bike',paid:1,balance:999,payment_status:'Due'}]});
    })()""")
    cdp.evaluate("window.__qaDebtorRace.first", await_promise=True)
    stale_debtor = cdp.evaluate("""({text:document.getElementById('debtor-list').textContent,
      query:state.debtorQuery,request:state.debtorRequestId})""")
    reporter.check("sync:stale debtor response cannot overwrite newer filter results", "QA NEW DEBTOR" in stale_debtor["text"]
                   and "QA STALE DEBTOR" not in stale_debtor["text"] and stale_debtor["query"] == "QA NEW FILTER",
                   str(stale_debtor))
    cdp.evaluate("""(() => {
      const q=window.__qaDebtorRace;api=q.originalApi;state.debtorCourse=q.course;state.debtorQuery=q.query;
    })()""")
    cdp.evaluate("loadDebtors(true)", await_promise=True)


def exercise_one_drive_relay(reporter, cdp):
    cdp.evaluate("go('settings')")
    cdp.wait_eval("document.getElementById('view-settings').classList.contains('active')", "OneDrive settings")
    web_hidden = cdp.evaluate("document.getElementById('onedrive-relay-card').classList.contains('hidden')")
    reporter.check("ui:OneDrive controls hidden in ordinary browser", web_hidden, f"hidden={web_hidden}")
    cdp.evaluate("""(() => {
      window.__qaOriginalNative = window.NamasteNative || null;
      window.__qaOriginalOpen = window.open;
      window.__qaOriginalConfirm = window.confirm;
      const relay = {
        status: {connected:false, enrolled:false, pending_journals:0, challenge_uri:'', challenge_code:''},
        connectCalls:0, enrollCalls:0, syncCalls:0, dropCalls:0, dropKeys:[], failNextConnect:false,
        resolveConnect:null, opened:[], pending:[], replayReport:null
      };
      window.__qaRelay = relay;
      const nativeScope = 'v1:' + 'a'.repeat(64);
      window.NamasteNative = {
        offlineScope: () => nativeScope,
        setSession: () => nativeScope,
        relayStatus: async () => JSON.parse(JSON.stringify(relay.status)),
        relayConnect: () => {
          relay.connectCalls++;
          if (relay.failNextConnect) {
            relay.failNextConnect = false;
            return Promise.reject(new Error('Native request rejected'));
          }
          relay.status.challenge_uri = 'https://microsoft.com/devicelogin';
          relay.status.challenge_code = 'QA-DEVICE-CODE';
          return new Promise(resolve => { relay.resolveConnect = resolve; });
        },
        relayEnroll: async () => {
          relay.enrollCalls++;
          relay.status.enrolled = true;
          relay.status.challenge_uri = '';
          relay.status.challenge_code = '';
          return JSON.parse(JSON.stringify(relay.status));
        },
        nativeQueueVersion: () => 1,
        enqueueMutation: async () => ({}),
        pendingMutations: async () => JSON.parse(JSON.stringify(relay.pending)),
        replayNow: async () => {
          relay.syncCalls++;
          return JSON.parse(JSON.stringify(relay.replayReport || {attempted:1, acknowledged:1, retryScheduled:0, blocked:0, reason:'EMPTY'}));
        },
        retryMutation: async () => true,
        dropMutation: async key => {
          relay.dropCalls++;
          relay.dropKeys.push(String(key));
          throw new Error('relay_journal_locked');
        },
        importLegacyMutations: async () => 0,
        openExternal: url => relay.opened.push(String(url))
      };
      window.open = url => { relay.opened.push(String(url)); return null; };
      nbRelayLastStatus = null; nbRelayMessage = null; nbRelayBusy = false;
      loadSettings();
    })()""")
    cdp.wait_eval("!document.getElementById('onedrive-relay-card').classList.contains('hidden') && "
                  "nbRelayLastStatus && !nbRelayStatusBusy", "native OneDrive controls")
    initial = cdp.evaluate("""({connect:!document.getElementById('onedrive-relay-connect').disabled,
      enroll:!document.getElementById('onedrive-relay-enroll').disabled,
      sync:!document.getElementById('onedrive-relay-sync').disabled,
      status:document.getElementById('onedrive-relay-status').textContent})""")
    reporter.check("ui:OneDrive initial state gates actions", initial["connect"] and not initial["enroll"]
                   and not initial["sync"] and initial["status"] == "Not connected", str(initial))
    cdp.evaluate("document.getElementById('onedrive-relay-connect').click()")
    cdp.wait_eval("window.__qaRelay.connectCalls === 1 && "
                  "!document.getElementById('onedrive-relay-challenge').classList.contains('hidden')",
                  "OneDrive device-code challenge")
    challenge = cdp.evaluate("""({code:document.getElementById('onedrive-relay-code').textContent,
      open:!document.getElementById('onedrive-relay-open').disabled,
      busy:document.getElementById('onedrive-relay-connect').disabled})""")
    reporter.check("ui:OneDrive device code and verification action", challenge["code"] == "QA-DEVICE-CODE"
                   and challenge["open"] and challenge["busy"], str(challenge))
    cdp.evaluate("document.getElementById('onedrive-relay-open').click()")
    opened = cdp.evaluate("window.__qaRelay.opened")
    reporter.check("ui:OneDrive verification opens trusted Microsoft URL", opened == ["https://microsoft.com/devicelogin"], str(opened))
    shot(cdp, "settings-onedrive-challenge")
    cdp.evaluate("""(() => {const r=window.__qaRelay;r.status.connected=true;r.status.challenge_uri='';
      r.status.challenge_code='';r.resolveConnect(r.status);})()""")
    cdp.wait_eval("window.__qaRelay.connectCalls === 1 && nbRelayLastStatus.connected === true && "
                  "!nbRelayBusy && !document.getElementById('onedrive-relay-enroll').disabled", "OneDrive connected")
    connected = cdp.evaluate("document.getElementById('onedrive-relay-status').textContent")
    reporter.check("ui:OneDrive connected status", "device not enrolled" in connected, connected)
    cdp.evaluate("document.getElementById('onedrive-relay-enroll').click()")
    cdp.wait_eval("window.__qaRelay.enrollCalls === 1 && nbRelayLastStatus.enrolled === true && "
                  "!nbRelayBusy && !document.getElementById('onedrive-relay-sync').disabled", "OneDrive enrolled")
    enrolled = cdp.evaluate("""({status:document.getElementById('onedrive-relay-status').textContent,
      message:document.getElementById('onedrive-relay-message').textContent})""")
    reporter.check("ui:OneDrive device enrollment", "device enrolled" in enrolled["status"]
                   and "Verified OneDrive sync is ready" in enrolled["message"], str(enrolled))
    cdp.wait_eval("!rtBusy && !_nbDraining && !nbRelayBusy && nbScopeReady() && "
                  "!document.getElementById('onedrive-relay-sync').disabled", "OneDrive manual sync ready")
    cdp.evaluate("window.__qaRelay.manualBaseline=window.__qaRelay.syncCalls")
    cdp.evaluate("document.getElementById('onedrive-relay-sync').click()")
    cdp.wait_eval("window.__qaRelay.syncCalls === window.__qaRelay.manualBaseline+1 || !nbRelayBusy",
                  "OneDrive manual sync dispatch", timeout=5)
    dispatch = cdp.evaluate("""({calls:window.__qaRelay.syncCalls,baseline:window.__qaRelay.manualBaseline,
      busy:nbRelayBusy,status:nbRelayLastStatus,message:document.getElementById('onedrive-relay-message').textContent,
      scope:nbScopeReady(),local:nbLocalActive(),signed:signedIn(),online:navigator.onLine,rtBusy,_nbDraining,
      native:!!nbNativeQueue(),disabled:document.getElementById('onedrive-relay-sync').disabled,errors:window.__qaUIErrors})""")
    reporter.check("ui:OneDrive manual sync dispatches to native replay", dispatch["calls"] == dispatch["baseline"] + 1,
                   json.dumps(dispatch))
    if dispatch["calls"] != dispatch["baseline"] + 1:
        raise RuntimeError("OneDrive manual sync did not dispatch exactly once: " + json.dumps(dispatch))
    cdp.wait_eval("window.__qaRelay.syncCalls === window.__qaRelay.manualBaseline+1 && !nbRelayBusy && "
                  "document.getElementById('onedrive-relay-message').textContent.includes('1 change acknowledged')",
                  "OneDrive manual sync")
    synced = cdp.evaluate("document.getElementById('onedrive-relay-message').textContent")
    reporter.check("ui:OneDrive manual sync report", "1 change acknowledged" in synced, synced)
    report_cases = [
        ("BUSY", {"attempted": 0, "acknowledged": 0, "retryScheduled": 0, "blocked": 0, "reason": "BUSY"}, "already running"),
        ("RETRY_WAIT", {"attempted": 1, "acknowledged": 0, "retryScheduled": 1, "blocked": 0, "reason": "RETRY_WAIT"}, "waiting to retry"),
        ("BLOCKED", {"attempted": 1, "acknowledged": 0, "retryScheduled": 0, "blocked": 1, "reason": "BLOCKED"}, "need review"),
        ("QUEUE_FAILURE", {"attempted": 1, "acknowledged": 0, "retryScheduled": 0, "blocked": 0, "reason": "QUEUE_FAILURE"}, "could not complete"),
        ("MISSING_REASON", {"attempted": 1, "acknowledged": 1, "retryScheduled": 0, "blocked": 0}, "could not complete"),
    ]
    for label, report, expected in report_cases:
        cdp.evaluate("window.__qaRelay.replayReport=" + json.dumps(report))
        cdp.evaluate("window.__qaRelay.manualBaseline=window.__qaRelay.syncCalls")
        cdp.evaluate("document.getElementById('onedrive-relay-sync').click()")
        cdp.wait_eval("window.__qaRelay.syncCalls===window.__qaRelay.manualBaseline+1 && !nbRelayBusy && "
                      f"document.getElementById('onedrive-relay-message').textContent.includes({json.dumps(expected)})",
                      "OneDrive report " + label)
        outcome = cdp.evaluate("""({message:document.getElementById('onedrive-relay-message').textContent,
          error:nbRelayMessage && nbRelayMessage.error===true,color:document.getElementById('onedrive-relay-message').style.color})""")
        reporter.check("ui:OneDrive " + label + " report never claims success", outcome["error"]
                       and expected in outcome["message"] and "Sync finished" not in outcome["message"]
                       and outcome["color"] == "rgb(220, 38, 38)", str(outcome))
    cdp.evaluate("window.__qaRelay.replayReport=null")
    cdp.evaluate("""(() => {
      const key='qa-journal-locked';
      window.__qaRelay.pending=[{id:key,key,method:'POST',path:'/api/payments',body:'{}',
        createdAt:Date.now(),status:'LOCAL_PENDING',attempts:0,nextAt:0,error:''}];
      window.confirm=()=>true;
    })()""")
    cdp.evaluate("nbRefreshNativeQueue()", await_promise=True)
    cdp.evaluate("nbQueuePanel()", await_promise=True)
    cdp.evaluate("window.__qaDropKey=document.querySelector('#nb-queue-panel [data-nbd]').dataset.nbd;"
                 "window.__qaConfirmResult=window.confirm('drop?')")
    cdp.evaluate("document.querySelector('#nb-queue-panel [data-nbd]').onclick()", await_promise=True)
    locked_en = cdp.evaluate("""({message:document.getElementById('toast').textContent,
      error:document.getElementById('toast').classList.contains('error'),pending:nbQueue().items.length,
      key:window.__qaDropKey,rows:document.querySelectorAll('#nb-queue-panel [data-nbd]').length,
      currentKeys:Array.from(document.querySelectorAll('#nb-queue-panel [data-nbd]')).map(b=>b.dataset.nbd),
      dropCalls:window.__qaRelay.dropCalls,dropKeys:window.__qaRelay.dropKeys,confirmResult:window.__qaConfirmResult,queue:nbQueue().items})""")
    reporter.check("ui:journal-locked Android drop is refused in English", locked_en["pending"] == 1
                   and locked_en["key"] == "qa-journal-locked" and locked_en["dropKeys"] == ["qa-journal-locked"]
                   and locked_en["rows"] == 1 and locked_en["error"]
                   and "already in OneDrive sync" in locked_en["message"], str(locked_en))
    cdp.evaluate("state.lang='ne';document.querySelector('#nb-queue-panel [data-nbd]').onclick()", await_promise=True)
    locked_ne = cdp.evaluate("""({message:document.getElementById('toast').textContent,
      error:document.getElementById('toast').classList.contains('error'),pending:nbQueue().items.length,
      calls:window.__qaRelay.dropCalls})""")
    reporter.check("ui:journal-locked Android drop localizes to Nepali", locked_ne["pending"] == 1
                   and locked_ne["calls"] == 2 and locked_ne["error"]
                   and "OneDrive समक्रमणमा पुगिसक्यो" in locked_ne["message"], str(locked_ne))
    cdp.evaluate("""(() => {state.lang='en';window.__qaRelay.pending=[];
      const panel=document.getElementById('nb-queue-panel');if(panel)panel.remove();})()""")
    cdp.evaluate("nbRefreshNativeQueue();nbQueueBadge()", await_promise=True)
    cdp.evaluate("state.lang='ne';applyLanguage();nbRelayRender()")
    nepali = cdp.evaluate("document.getElementById('onedrive-relay-status').textContent")
    reporter.check("ui:OneDrive status localizes to Nepali", "जोडिएको" in nepali and "दर्ता" in nepali, nepali)
    cdp.evaluate("state.lang='en';applyLanguage();nbRelayRender()")
    cdp.evaluate("""(() => {const r=window.__qaRelay;r.status.connected=false;r.status.enrolled=false;
      r.status.challenge_uri='';r.status.challenge_code='';r.failNextConnect=true;nbRelayRefresh();})()""")
    cdp.wait_eval("!document.getElementById('onedrive-relay-connect').disabled", "OneDrive retry enabled")
    cdp.evaluate("document.getElementById('onedrive-relay-connect').click()")
    cdp.wait_eval("window.__qaRelay.connectCalls === 2 && !nbRelayBusy && "
                  "document.getElementById('onedrive-relay-message').textContent.includes('could not complete')",
                  "OneDrive failure state")
    failure = cdp.evaluate("document.getElementById('onedrive-relay-message').textContent")
    reporter.check("ui:OneDrive failure is visible without exposing native details", "could not complete" in failure
                   and "Native request rejected" not in failure, failure)
    cdp.evaluate("""(() => {const r=window.__qaRelay;r.status.challenge_uri='https://evil.test/device';
      r.status.challenge_code='UNTRUSTED';nbRelayRefresh();})()""")
    cdp.wait_eval("nbRelayLastStatus.challenge_uri === 'https://evil.test/device' && !nbRelayStatusBusy", "untrusted challenge status")
    unsafe = cdp.evaluate("""({hidden:document.getElementById('onedrive-relay-challenge').classList.contains('hidden'),
      disabled:document.getElementById('onedrive-relay-open').disabled})""")
    reporter.check("ui:OneDrive rejects untrusted verification URLs", unsafe["hidden"] and unsafe["disabled"], str(unsafe))
    cdp.evaluate("""(() => {nbRelayStopPolling();nbRelayLastStatus=null;nbRelayMessage=null;nbRelayBusy=false;
      window.confirm=window.__qaOriginalConfirm;window.NamasteNative=window.__qaOriginalNative;
      window.open=window.__qaOriginalOpen;loadSettings();})()""")
    cdp.wait_eval("document.getElementById('onedrive-relay-card').classList.contains('hidden')", "OneDrive cleanup")
    cdp.evaluate("nbSetScope('');nbScopeInit()", await_promise=True)
    cdp.wait_eval("nbScopeReady() && !nbNativeQueue()", "browser offline scope restored")


def exercise_receipt_qr(reporter, api, session, base, payment_id):
    response = api.request(session, "GET", f"/api/receipts/by-payment/{payment_id}")
    receipt = response.data if isinstance(response.data, dict) else {}
    token = str(receipt.get("token") or "")
    receipt_url = base + "/receipts/" + token
    qr_status, qr_type, decoded = decode_qr(receipt_url + "/qr.png") if token else (0, "", "")
    qr_details = bool(decoded) and "RECEIPT " in decoded and "Issued by:" in decoded
    reporter.check("parity:receipt QR image decodes without a dead LAN link", response.status == 200 and bool(token)
                   and qr_status == 200 and "image/png" in qr_type and qr_details
                   and "Rs Rs." not in decoded and "http://" not in decoded and "https://" not in decoded,
                   f"HTTP {response.status}/{qr_status}; decoded={decoded}")
    page_status, page_type, payload = fetch_public(receipt_url) if token else (0, "", b"")
    html = payload.decode("utf-8", "replace")
    match = re.search(r'href="(/admissions/[A-Za-z0-9_-]+)"', html)
    reporter.check("parity:scanned receipt opens without staff login", page_status == 200
                   and "text/html" in page_type and "Digital admission form" in html and bool(match),
                   f"HTTP {page_status}; admission_link={match.group(1) if match else ''}")
    if match:
        admission_status, admission_type, admission = fetch_public(base + match.group(1))
        reporter.check("parity:receipt reaches digital admission form", admission_status == 200
                       and "text/html" in admission_type and b'id="public-admission-form"' in admission,
                       f"HTTP {admission_status}; bytes={len(admission)}")


def execute(reporter, temp_root):
    data_dir = temp_root / "data"
    data_dir.mkdir()
    original_cwd = Path.cwd()
    os.chdir(ROOT)
    browser = None
    receipt_server = None
    try:
        reused = [name for name in ("database", "server", "ledger", "receipts", "invoices") if name in sys.modules]
        if reused:
            raise RuntimeError("fresh process required; already imported: " + ",".join(reused))
        os.environ["NAMASTE_BUDDHA_DATA_DIR"] = str(data_dir)
        os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
        sys.path.insert(0, str(ROOT))
        import database
        database.init_db()
        import server
        import receipts
        import invoices
        receipts._TUNNEL_LOG = str(temp_root / "missing-cloudflared.log")
        receipts._tunnel_cache.update(url="", at=time.time())
        paths = [Path(database.DB_PATH).resolve(), Path(receipts.APP_DIR).resolve(), Path(invoices.APP_DIR).resolve()]
        isolated = paths[0] == (data_dir / "erp.db").resolve() and paths[0] != harness.PRODUCTION_DB.resolve() and all(
            harness.path_inside(path, temp_root) for path in paths)
        reporter.check("isolation:temporary database/documents", isolated, "; ".join(map(str, paths)))
        if not isolated:
            return
        fixture = harness.seed_fixture(reporter, database, server, data_dir)
        port = harness.free_port()
        base = f"http://127.0.0.1:{port}"
        os.environ["NAMASTE_PUBLIC_URL"] = base
        database.set_setting("receipt_base_url", base)
        receipt_server = server.ReceiptServer(host="127.0.0.1", port=port).start()
        api = harness.Api(base)
        harness.wait_for_server(api, receipt_server)
        session = fixture["sessions"]["admin"]
        identity = api.request(session, "GET", "/api/auth/me")
        session.user = (identity.data or {}).get("user", session.user)
        reporter.check("fixture:admin identity", identity.status == 200 and session.user["id"] == session.user_id,
                       f"HTTP {identity.status}")
        created = seed_records(reporter, api, session, fixture)
        exercise_undated_records(reporter, api, session, fixture["today"])
        browser = harness.HeadlessBrowser(temp_root, base).start()
        browser.authenticate(base, session)
        cdp = browser.cdp
        cdp.evaluate("""window.__qaUIErrors=[];window.addEventListener('error',e=>__qaUIErrors.push(e.message));
          window.addEventListener('unhandledrejection',e=>__qaUIErrors.push(String(e.reason)));
          const original=console.error;console.error=(...args)=>{__qaUIErrors.push(args.map(String).join(' '));original(...args)};""")
        if os.environ.get("NB_MOBILE_RELAY_ONLY"):
            exercise_one_drive_relay(reporter, cdp)
            return
        cdp.evaluate("go('more')")
        cdp.wait_eval("document.getElementById('view-more').classList.contains('active')", "modules")
        exercise_modules(reporter, cdp, api, session, database)
        exercise_module_race(reporter, cdp)
        exercise_course_lifecycle(reporter, cdp, api, session, database, fixture)
        payment_id, invoice_id, marker = exercise_financial_forms(reporter, cdp, api, session, fixture)
        verify_generated_documents(reporter, receipts, invoices, payment_id, invoice_id, marker)
        exercise_core(reporter, cdp, base)
        exercise_sync_refresh_safety(reporter, cdp)
        exercise_one_drive_relay(reporter, cdp)
        exercise_receipt_qr(reporter, api, session, base, payment_id)
        exercise_search_and_print(reporter, cdp, fixture, created)
        exercise_offline_expense(reporter, cdp, api, session, database)
        exercise_analytics_values(reporter, cdp, api, session)
        final = inspect(cdp)
        reporter.check("ui:no runtime errors overall", not final["errors"], str(final["errors"])[:500])
        expected_egress = {"ntfy.sh/nb-erp-c58a1d72f3/json", "ntfy.sh/nb-erp-b71d4e90a2/json",
                           "namaste-buddha-updates.pages.dev/update_manifest.json"}
        observed_egress = set(cdp.blocked_urls)
        reporter.check("ui:external network blocked", cdp.blocked["seed"] >= 1
                       and observed_egress and observed_egress <= expected_egress,
                       f"blocked_external={cdp.blocked['external']}; urls={sorted(observed_egress)}; seed={cdp.blocked['seed']}")
    finally:
        if browser:
            try:
                browser.close()
            except Exception as exc:
                reporter.check("harness:browser cleanup", False, f"{type(exc).__name__}: {exc}")
        if receipt_server:
            if receipt_server.server:
                receipt_server.server.should_exit = True
            if receipt_server.thread:
                receipt_server.thread.join(timeout=10)
        os.chdir(original_cwd)


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
    reporter = harness.Reporter()
    original_public = os.environ.get("NAMASTE_PUBLIC_URL")
    original_data = os.environ.get("NAMASTE_BUDDHA_DATA_DIR")
    try:
        with tempfile.TemporaryDirectory(prefix="nb-mobile-sections-", ignore_cleanup_errors=True) as folder:
            execute(reporter, Path(folder))
    except Exception as exc:
        reporter.check("harness:fatal error", False, f"{type(exc).__name__}: {exc}")
        if os.environ.get("NB_MOBILE_SECTIONS_DEBUG"):
            traceback.print_exc()
    finally:
        if original_public is None:
            os.environ.pop("NAMASTE_PUBLIC_URL", None)
        else:
            os.environ["NAMASTE_PUBLIC_URL"] = original_public
        if original_data is None:
            os.environ.pop("NAMASTE_BUDDHA_DATA_DIR", None)
        else:
            os.environ["NAMASTE_BUDDHA_DATA_DIR"] = original_data
    return reporter.finish()


if __name__ == "__main__":
    raise SystemExit(main())
