"""Focused, data-free regression checks for mobile workflow parity.

Run with:
  apk/devtools/python/python.exe ops/test_mobile_workflow_parity.py

The tests only read source files. JavaScript is compiled/evaluated in Node with
mocked state; no server, database, credentials, or QA records are used.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MOBILE = ROOT / "mobile.html"
SERVER = ROOT / "server.py"
SOURCE = MOBILE.read_text(encoding="utf-8", errors="strict")
SERVER_SOURCE = SERVER.read_text(encoding="utf-8", errors="strict")

NODE_RUNNER = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');
const source = fs.readFileSync(0, 'utf8');
function extract(name) {
  const match = source.match(new RegExp('(?:async\\s+)?function\\s+' + name + '\\s*\\('));
  if (!match) throw new Error('Missing function ' + name);
  const start = match.index;
  const open = source.indexOf('{', start + match[0].length);
  let depth = 0;
  let quote = '';
  let escaped = false;
  for (let i = open; i < source.length; i++) {
    const ch = source[i];
    if (quote) {
      if (escaped) escaped = false;
      else if (ch === '\\') escaped = true;
      else if (ch === quote) quote = '';
      continue;
    }
    if (ch === "'" || ch === '"' || ch === '`') { quote = ch; continue; }
    if (source.slice(i, i + 2) === '//') { i = source.indexOf('\n', i + 2); if (i < 0) break; continue; }
    if (source.slice(i, i + 2) === '/*') { i = source.indexOf('*/', i + 2); if (i < 0) break; i++; continue; }
    if (ch === '{') depth++;
    else if (ch === '}' && --depth === 0) return source.slice(start, i + 1);
  }
  throw new Error('Unclosed function ' + name);
}
const ctx = {console, URLSearchParams, assert};
vm.createContext(ctx);
"""


def run_node(test_script: str) -> dict:
    proc = subprocess.run(
        ["node", "-e", NODE_RUNNER + test_script],
        input=SOURCE,
        text=True,
        encoding="utf-8",
        capture_output=True,
        timeout=60,
        check=False,
    )
    if proc.returncode:
        raise AssertionError(f"Node contract check failed:\n{proc.stdout}\n{proc.stderr}")
    return json.loads(proc.stdout.strip().splitlines()[-1])


def mero_catalogue_specs() -> list[dict]:
    script = (
        "import json, database; "
        "print(json.dumps([{'name': row[0], 'type': row[1], "
        "'duration_days': int(row[2])} for row in database.MERO_COURSES]))"
    )
    env = dict(os.environ)
    with tempfile.TemporaryDirectory(prefix="namaste-mobile-catalogue-") as temp:
        env["NAMASTE_BUDDHA_DATA_DIR"] = temp
        proc = subprocess.run(
            [sys.executable, "-c", script],
            cwd=ROOT,
            env=env,
            text=True,
            capture_output=True,
            timeout=60,
            check=False,
        )
    if proc.returncode:
        raise AssertionError(f"Could not read authoritative catalogue:\n{proc.stdout}\n{proc.stderr}")
    rows = json.loads(proc.stdout.strip().splitlines()[-1])
    return rows


def model_body(name: str) -> str:
    match = re.search(
        rf"class {re.escape(name)}\(BaseModel\):\n(.*?)(?=\n\nclass |\n\ndef |\Z)",
        SERVER_SOURCE,
        re.S,
    )
    if not match:
        raise AssertionError(f"Server model not found: {name}")
    return match.group(1)


def section(start: str, end: str) -> str:
    return SOURCE.split(start, 1)[1].split(end, 1)[0]


class MobileWorkflowParityTests(unittest.TestCase):
    def test_inline_javascript_compiles(self):
        result = run_node(r"""
const blocks = [...source.matchAll(/<script(?![^>]*\bsrc=)[^>]*>([\s\S]*?)<\/script>/gi)];
assert(blocks.length > 0, 'No inline scripts found');
for (const block of blocks) new vm.Script(block[1]);
console.log(JSON.stringify({blocks: blocks.length}));
""")
        self.assertGreaterEqual(result["blocks"], 1)

    def test_required_mobile_controls_exist(self):
        required = [
            "enroll-edit-id", "enroll-start", "enroll-end", "enroll-status",
            "enroll-sum-total", "enroll-cancel", "sd-enrollments",
            "pay-enrollment", "pay-target-help", "bill-additional", "bill-sum-additional",
            "edit-admission", "edit-father", "edit-mother", "edit-admission-date",
            "edit-instructor", "edit-notes", "edit-api-gap-note",
        ]
        for control in required:
            with self.subTest(control=control):
                self.assertEqual(SOURCE.count(f'id="{control}"'), 1)
        for status in ("Active", "Completed", "Cancelled", "On Hold"):
            self.assertIn(f"<option>{status}</option>", SOURCE)
        self.assertIn('id="edit-admission-date" type="date" required', SOURCE)
        self.assertIn('id="edit-instructor"><option value="0">Unassigned</option>', SOURCE)
        self.assertIn('<textarea id="edit-notes" rows="3" maxlength="2000"', SOURCE)
        self.assertIn('id="billing-toggle" data-perm="billing"', SOURCE)
        self.assertIn('id="add-receipt-amount"', SOURCE)
        self.assertRegex(
            SOURCE,
            r"const isDateField = t => \{\s*if \([^\n]*\bt\.readOnly\b[^\n]*\bt\.disabled\b",
            "The custom picker must ignore read-only and disabled inputs",
        )

    def test_onedrive_relay_controls_use_scoped_native_bridge(self):
        required = [
            "onedrive-relay-card", "onedrive-relay-status", "onedrive-relay-details",
            "onedrive-relay-challenge", "onedrive-relay-code", "onedrive-relay-open",
            "onedrive-relay-connect", "onedrive-relay-enroll", "onedrive-relay-sync",
            "onedrive-relay-message",
        ]
        for control in required:
            with self.subTest(control=control):
                self.assertEqual(SOURCE.count(f'id="{control}"'), 1)
        relay = section("let nbRelayLastStatus", "function loadSettings")
        for needle in (
            "native.relayStatus()", "native.relayConnect()", "native.relayEnroll()",
            "nbQueueDrain()", "nbNativeQueue()", "nbRelayStopPolling()", "document.hidden",
            "!signedIn() || nbLocalActive()", "url.hostname.endsWith('.microsoft.com')",
            "url.hostname.endsWith('.microsoftonline.com')",
        ):
            self.assertIn(needle, relay)
        self.assertNotIn("localStorage", relay)
        self.assertNotIn("state.token", relay)
        result = run_node(r"""
ctx.URL = URL;
vm.runInContext(['nbRelayChallengeUrl', 'nbRelayNative'].map(extract).join('\n'), ctx);
assert.strictEqual(ctx.nbRelayChallengeUrl('https://microsoft.com/devicelogin'),
  'https://microsoft.com/devicelogin');
assert.strictEqual(new URL(ctx.nbRelayChallengeUrl('https://login.microsoftonline.com/device')).href,
  'https://login.microsoftonline.com/device');
assert.strictEqual(ctx.nbRelayChallengeUrl('http://microsoft.com/devicelogin'), '');
assert.strictEqual(ctx.nbRelayChallengeUrl('https://microsoft.com.evil.test/device'), '');
assert.strictEqual(ctx.nbRelayChallengeUrl('https://microsoftonline.com.evil.test/device'), '');
assert.strictEqual(ctx.nbRelayChallengeUrl('https://evil.test/?next=https://microsoft.com'), '');
ctx.nbNative = () => null;
assert.strictEqual(ctx.nbRelayNative(), null);
ctx.nbNative = () => ({relayStatus(){}, relayConnect(){}, relayEnroll(){}});
assert.strictEqual(typeof ctx.nbRelayNative().relayStatus, 'function');
ctx.nbNative = () => ({relayStatus(){}, relayConnect(){}});
assert.strictEqual(ctx.nbRelayNative(), null);
console.log(JSON.stringify({controls: true, scopedBridge: true, safeChallengeURL: true}));
""")
        self.assertEqual(result, {"controls": True, "scopedBridge": True, "safeChallengeURL": True})

    def test_calculation_and_payload_contracts(self):
        result = run_node(r"""
const names = ['moneyInput', 'studentEditTotals', 'enrollmentTotals', 'billingTotals',
  'enrollmentCreatePayload', 'enrollmentUpdatePayload', 'paymentTargetFields'];
vm.runInContext(names.map(extract).join('\n'), ctx);
const st = ctx.studentEditTotals(5000, 7000);
assert.strictEqual(st.amount, 5000);
assert.strictEqual(st.discount, 7000);
assert.strictEqual(st.final, 0);
const et = ctx.enrollmentTotals(1000, 1200, 100);
assert.strictEqual(et.total, 0);
assert.strictEqual(et.balance, 0);
const bt = ctx.billingTotals(1000, 125, 200, 5000);
assert.strictEqual(bt.total, 925);
assert.strictEqual(bt.paid, 925);
assert.strictEqual(bt.due, 0);
const create = ctx.enrollmentCreatePayload(7, 3, {
  start_date: '2026-11-01', end_date: '', status: 'Active', fee: '', discount: '50', deposit: '100'
});
assert.strictEqual(create.fee, null);
assert.strictEqual(create.student_id, 7);
assert.strictEqual(create.course_id, 3);
assert.strictEqual(create.start_date, '2026-11-01');
assert.strictEqual(create.deposit, 100);
const update = ctx.enrollmentUpdatePayload({
  course_id: 4, start_date: '2026-11-02', end_date: '2026-12-02', status: 'Completed', fee: '900', discount: '0', deposit: '100'
});
assert(!('student_id' in update));
assert(!('deposit' in update));
assert.strictEqual(update.course_id, 4);
assert.strictEqual(update.status, 'Completed');
const unchangedCourse = ctx.enrollmentUpdatePayload({start_date: '2026-11-02'});
assert(!('course_id' in unchangedCourse));
assert.deepStrictEqual(JSON.parse(JSON.stringify(ctx.paymentTargetFields({enrollment_id: 9, course_id: 3}))),
  {enrollment_id: 9, course_id: 3});
assert.deepStrictEqual(JSON.parse(JSON.stringify(ctx.paymentTargetFields(null))), {});
console.log(JSON.stringify({student: st, enrollment: et, billing: bt, create, update}));
""")
        self.assertEqual(result["billing"]["total"], 925)
        self.assertEqual(result["update"]["course_id"], 4)
        self.assertEqual(result["student"]["discount"], 7000)
        self.assertEqual(result["student"]["final"], 0)

    def test_mero_catalogue_and_offline_mutation_guards(self):
        result = run_node(r"""
const start = source.indexOf('const NB_MERO_PACKAGE_DAYS');
const end = source.indexOf('/* ============ SERVER-LESS MODE', start);
assert(start >= 0 && end > start, 'Mero catalogue block missing');
vm.runInContext(source.slice(start, end), ctx);
vm.runInContext(extract('nbLocalCourseMutationError'), ctx);
const catalogueSize = vm.runInContext('NB_MERO_PACKAGE_SPECS.length', ctx);
assert.strictEqual(catalogueSize, 29);
const alias = 'Field cash bill pad Car Bike Scooter - 1 days';
const canonical = 'Field cash bill pad Car Bike Scooter - single day';
assert.strictEqual(ctx.nbPackageKey(alias), ctx.nbPackageKey(canonical));
assert.strictEqual(ctx.nbMeroPackageSpec(alias).name, canonical);
assert.strictEqual(ctx.nbSelectableCourse({name:'Car - 5 days', duration_days:5, active:1, deleted:0}), true);
assert.strictEqual(ctx.nbSelectableCourse({name:'Car - 5 days', type:'Car', duration_days:6, active:1, deleted:0}), true);
assert.strictEqual(ctx.nbSelectableCourse({name:'Car - 5 days', duration_days:3650, active:1, deleted:0}), true);
assert.strictEqual(ctx.nbSelectableCourse({name:'QA Custom', duration_days:5, active:1, deleted:0}), false);
assert.strictEqual(ctx.nbSelectableCourse({name:'Car - 5 days', type:'Bike', duration_days:6, active:1, deleted:0}), false);
assert.strictEqual(ctx.nbSelectableCourse({name:'Car - 5 days', duration_days:0, active:1, deleted:0}), false);
assert.strictEqual(ctx.nbSelectableCourse({name:'Car - 5 days', duration_days:3651, active:1, deleted:0}), false);
assert.strictEqual(ctx.nbSelectableCourse({name:'Car - 5 days', duration_days:1.5, active:1, deleted:0}), false);
assert.strictEqual(ctx.nbSelectableCourse({name:'Car - 5 days', duration_days:5, active:0, deleted:0}), false);
assert.strictEqual(ctx.nbSelectableCourse({name:'Car - 5 days', duration_days:5, active:1, deleted:1}), false);
assert(ctx.nbCoursePayloadError({name:'QA Custom', type:'QA', duration_days:5}));
assert(ctx.nbCoursePayloadError({name:'Car - 5 days', type:'Bike', duration_days:5}));
assert(ctx.nbCoursePayloadError({name:'Car - 5 days', duration_days:5}));
assert(ctx.nbCoursePayloadError({name:'Car - 5 days', type:'Car'}));
assert(ctx.nbCoursePayloadError({name:'Car - 5 days', type:'Car', duration_days:6}));
assert(ctx.nbCoursePayloadError({name:'Car - 1 days', type:'Car', duration_days:true}));
assert.strictEqual(ctx.nbCoursePayloadError({name:'Car - 5 days', type:'Car', duration_days:6}, true), '');
assert(ctx.nbCoursePayloadError({name:'Car - 5 days', type:'Bike', duration_days:6}, true));
assert(ctx.nbCoursePayloadError({name:'Car - 5 days', type:'Car', duration_days:3651}, true));
const courses = [
  {id:1, name:'Car - 5 days', type:'Car', duration_days:5, active:1, deleted:0},
  {id:2, name:'Bike - 5 days', type:'Bike', duration_days:5, active:1, deleted:0},
  {id:3, name:'QA Historical', type:'QA', duration_days:9, active:0, deleted:0}
];
ctx.nbLocalGet = () => ({courses});
ctx.nbLocalOverlay = () => ctx.overlays;
ctx.overlays = [{m:'DELETE', p:'/api/courses/9', b:{name:alias}}];
assert(ctx.nbLocalCourseMutationError('/api/courses', 'POST', {name:canonical, type:'Field cash bill pad Car Bike Scooter', duration_days:1}));
assert(ctx.nbLocalCourseMutationError('/api/courses', 'POST', {name:'QA Custom', type:'QA', duration_days:5}));
assert(ctx.nbLocalCourseMutationError('/api/courses', 'POST', {name:'Car - 5 days', type:'Car', duration_days:6}));
assert(ctx.nbLocalCourseMutationError('/api/courses', 'POST', {name:'scooter - 3 days', type:'scooter'}));
assert.strictEqual(ctx.nbLocalCourseMutationError('/api/courses', 'POST', {name:'scooter - 3 days', type:'scooter', duration_days:3}), '');
assert.strictEqual(ctx.nbLocalCourseMutationError('/api/courses/1', 'PATCH', {duration_days:6}), '');
assert(ctx.nbLocalCourseMutationError('/api/courses/1', 'PATCH', {duration_days:0}));
assert(ctx.nbLocalCourseMutationError('/api/courses/1', 'PATCH', {duration_days:3651}));
assert(ctx.nbLocalCourseMutationError('/api/courses/1', 'PATCH', {duration_days:1.5}));
assert(ctx.nbLocalCourseMutationError('/api/courses/3', 'PATCH', {name:'Car - 5 days', type:'Car', duration_days:5}));
assert(ctx.nbLocalCourseMutationError('/api/courses/1', 'PATCH', {name:'Bike - 5 days', type:'Bike', duration_days:5}));
assert.strictEqual(ctx.nbLocalCourseMutationError('/api/courses/3', 'PATCH', {fee:123}), '');
assert.strictEqual(ctx.nbLocalCourseMutationError('/api/courses/3', 'PATCH', {active:1}), 'Choose an existing Mero Driving package; name and type must match the catalogue and duration must be a whole number from 1 to 3650.');
const specs = JSON.parse(vm.runInContext('JSON.stringify(NB_MERO_PACKAGE_SPECS)', ctx));
console.log(JSON.stringify({catalogue: catalogueSize, specs, guards:'ok'}));
""")
        self.assertEqual(result["catalogue"], 29)
        self.assertEqual(result["guards"], "ok")
        key = lambda spec: (spec["name"], spec["type"], spec["duration_days"])
        self.assertEqual(sorted(result["specs"], key=key), sorted(mero_catalogue_specs(), key=key))

    def test_seed_parser_retains_custom_duration_and_filters_non_mero_rows(self):
        result = run_node(r"""
const start = source.indexOf('const NB_MERO_PACKAGE_DAYS');
const end = source.indexOf('/* ============ SERVER-LESS MODE', start);
vm.runInContext(source.slice(start, end), ctx);
vm.runInContext(extract('nbSeedParse'), ctx);
ctx.normalizeErpBase = value => String(value || '').replace(/\/+$/, '');
ctx.nbSeedSourceAllowed = () => true;
const seed = {format:1, kind:'public-bootstrap', generated_at:'2026-11-26T10:00:00',
  product:'QA', sources:['https://updates.example'], paths:{'/api/courses':{courses:[
    {id:1, name:'Car - 5 days', duration_days:6, fee:5000, active:1, deleted:0},
    {id:2, name:'QA Custom', duration_days:5, fee:1, active:1, deleted:0},
    {id:3, name:'Car - 5 days', duration_days:7, fee:1, active:1, deleted:1}
  ]}}};
const parsed = ctx.nbSeedParse(JSON.stringify(seed));
assert(parsed);
assert.deepStrictEqual(JSON.parse(JSON.stringify(parsed.paths['/api/courses'].courses)), [
  {id:1, name:'Car - 5 days', duration_days:6, fee:5000, active:1, deleted:0}
]);
seed.paths['/api/courses'].courses[0].duration_days = 3651;
assert.strictEqual(ctx.nbSeedParse(seed), null);
console.log(JSON.stringify({duration:6, filtered:2, outOfRangeRejected:true}));
""")
        self.assertEqual(result, {"duration": 6, "filtered": 2, "outOfRangeRejected": True})

    def test_offline_course_override_drives_overlay_and_enrollment_end_date(self):
        result = run_node(r"""
(async () => {
  const start = source.indexOf('const NB_MERO_PACKAGE_DAYS');
  const end = source.indexOf('/* ============ SERVER-LESS MODE', start);
  vm.runInContext(source.slice(start, end), ctx);
  vm.runInContext(['moneyInput', 'enrollmentTotals', 'nbLocalApplyOverlay', 'nbLocalCourseMutationError',
    'nbLocalMutate'].map(extract).join('\n'), ctx);
  const courses = [{id:1, name:'Car - 5 days', type:'Car', duration_days:5, fee:5000, active:1, deleted:0}];
  ctx.overlays = [];
  ctx.nbLocalOverlay = () => ctx.overlays;
  ctx.nbLocalGet = path => ctx.nbLocalApplyOverlay(path, {courses});
  ctx.nbSeedFind = path => path === '/api/students?limit=500'
    ? {students:[{id:7, name:'QA Student'}]} : path === '/api/courses' ? {courses} : undefined;
  ctx.nbCacheGet = () => undefined;
  ctx.nbLocalOverlayAdd = entry => ctx.overlays.push(entry);
  ctx.nbQueueAdd = async () => {};
  ctx.nbRequestUuid = () => 'qa-request';
  ctx.nbLocalTableFor = () => 'courses';
  ctx.nbSeedPrimeCache = () => {};
  await ctx.nbLocalMutate('/api/courses/1', {method:'PATCH', body:JSON.stringify({duration_days:6})});
  assert.strictEqual(ctx.nbLocalGet('/api/courses').courses[0].duration_days, 6);
  const enrollment = await ctx.nbLocalMutate('/api/enrollments', {method:'POST', body:JSON.stringify({
    student_id:7, course_id:1, start_date:'2026-11-01', end_date:'', status:'Active',
    fee:null, discount:0, deposit:0
  })});
  assert.strictEqual(enrollment.end_date, '2026-11-07');
  const listed = ctx.nbLocalApplyOverlay('/api/enrollments', {enrollments:[]});
  assert.strictEqual(listed.enrollments[0].end_date, '2026-11-07');
  console.log(JSON.stringify({duration:6, endDate:enrollment.end_date, overlay:true}));
})().catch(error => { console.error(error); process.exit(1); });
""")
        self.assertEqual(result, {"duration": 6, "endDate": "2026-11-07", "overlay": True})

    def test_offline_package_and_instructor_catalogues_are_scoped(self):
        result = run_node(r"""
(async () => {
  const start = source.indexOf('const NB_MERO_PACKAGE_DAYS');
  const end = source.indexOf('/* ============ SERVER-LESS MODE', start);
  vm.runInContext(source.slice(start, end), ctx);
  vm.runInContext(['normalizeInstructorReferences', 'instructorCacheKey', 'loadInstructorReferences',
    'fillInstructorSelect', 'loadPackageCatalog', 'fillStudentPackageSelect',
    'selectedStudentPackage'].map(extract).join('\n'), ctx);
  ctx.NB_PACKAGE_CACHE = 'nb_package_catalog';
  ctx.NB_INSTRUCTOR_CACHE = 'nb_instructor_refs';
  ctx.state = {server: 'https://erp.invalid', token: 'synthetic', instructorReferences: [], instructorReferencesPromise: null, instructorIdentity: ''};
  ctx.identity = 'scope-a';
  ctx.nbScopeReady = () => true;
  ctx.nbScopeIdentity = () => ctx.identity;
  ctx.nbScopedKey = key => key + ':' + ctx.identity;
  ctx.esc = value => String(value == null ? '' : value).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  ctx.escAttr = ctx.esc;
  ctx.rs = value => 'Rs ' + value;
  const store = new Map([
    ['nb_instructor_refs:scope-a', JSON.stringify([{id: 4, name: 'Cached & Instructor'}, {id: 4, name: 'Duplicate'}, {id: 0, name: 'Invalid'}])],
    ['nb_package_catalog:scope-a', JSON.stringify([
      {id: 1, name: 'Car - 5 days', type: 'Car', duration_days: 5, fee: 5000, active: 1, deleted: 0},
      {id: 2, name: 'QA Custom', type: 'QA', duration_days: 5, fee: 1, active: 1, deleted: 0},
      {id: 3, name: 'Bike - 5 days', type: 'Bike', duration_days: 5, fee: 4000, active: 1, deleted: 1},
      {id: 5, name: 'Car - 5 days', type: 'Car', duration_days: 6, fee: 2, active: 1, deleted: 0}
    ])]
  ]);
  ctx.localStorage = {getItem: key => store.get(key) || null, setItem: (key, value) => store.set(key, String(value))};
  ctx.api = async () => { throw new Error('offline'); };
  const instructors = await ctx.loadInstructorReferences();
  assert.deepStrictEqual(JSON.parse(JSON.stringify(instructors)), [{id: 4, name: 'Cached & Instructor'}]);
  const packages = await ctx.loadPackageCatalog();
  assert.deepStrictEqual(JSON.parse(JSON.stringify(packages)), [
    {id: 1, name: 'Car - 5 days', type: 'Car', duration_days: 5, fee: 5000, active: 1, deleted: 0},
    {id: 5, name: 'Car - 5 days', type: 'Car', duration_days: 6, fee: 2, active: 1, deleted: 0}
  ]);
  const elements = {
    '#instructor': {innerHTML: '', value: '0'},
    '#edit-package': {innerHTML: '', value: '', dataset: {}, selectedOptions: []}
  };
  ctx.$ = selector => elements[selector] || null;
  ctx.fillInstructorSelect('#instructor', instructors, 99, 'Former <Instructor>');
  assert(elements['#instructor'].innerHTML.includes('value="99"'));
  assert(elements['#instructor'].innerHTML.includes('Former &lt;Instructor&gt;'));
  assert.strictEqual(elements['#instructor'].value, '99');
  const active = ctx.fillStudentPackageSelect(packages, {course_id: 1, package_name: 'Car - 5 days'});
  assert.strictEqual(active.id, 1);
  assert.strictEqual(elements['#edit-package'].value, '1');
  const historical = ctx.fillStudentPackageSelect(packages, {course_id: 77, package_name: 'Deleted "Mero" Package'});
  assert.strictEqual(historical, null);
  assert(elements['#edit-package'].innerHTML.includes('data-historical="1" selected disabled'));
  assert(elements['#edit-package'].innerHTML.includes('Deleted &quot;Mero&quot; Package'));
  assert.strictEqual(elements['#edit-package'].value, 'Deleted "Mero" Package');
  elements['#edit-package'].selectedOptions = [{dataset: {historical: '1', name: 'Deleted "Mero" Package'}, value: 'Deleted "Mero" Package'}];
  assert.strictEqual(ctx.selectedStudentPackage().historical, true);
  const pending = [];
  ctx.api = path => new Promise(resolve => pending.push({path, resolve}));
  const firstInstructors = ctx.loadInstructorReferences();
  await Promise.resolve();
  ctx.identity = 'scope-b';
  const secondInstructors = ctx.loadInstructorReferences();
  await Promise.resolve();
  assert.strictEqual(pending.length, 2);
  pending[0].resolve({instructors: [{id: 1, name: 'Old identity'}]});
  await Promise.resolve();
  pending[1].resolve({instructors: [{id: 2, name: 'Current identity'}]});
  const [firstResult, secondResult] = await Promise.all([firstInstructors, secondInstructors]);
  assert.strictEqual(firstResult[0].name, 'Current identity');
  assert.strictEqual(secondResult[0].name, 'Current identity');
  assert.strictEqual(ctx.state.instructorReferences[0].name, 'Current identity');
  assert.strictEqual(ctx.state.instructorReferencesPromise, null);
  const packagePending = [];
  ctx.api = path => new Promise(resolve => packagePending.push({path, resolve}));
  const firstPackages = ctx.loadPackageCatalog();
  await Promise.resolve();
  ctx.identity = 'scope-c';
  const secondPackages = ctx.loadPackageCatalog();
  await Promise.resolve();
  assert.strictEqual(packagePending.length, 2);
  packagePending[0].resolve({courses: [{id: 10, name: 'Car - 5 days', type: 'Car', duration_days: 5, active: 1, deleted: 0}]});
  packagePending[1].resolve({courses: [{id: 11, name: 'Bike - 5 days', type: 'Bike', duration_days: 5, active: 1, deleted: 0}]});
  const [oldPackages, currentPackages] = await Promise.all([firstPackages, secondPackages]);
  assert.strictEqual(oldPackages[0].id, 11);
  assert.strictEqual(currentPackages[0].id, 11);
  assert(store.has('nb_package_catalog:scope-c'));
  console.log(JSON.stringify({offline: true, scoped: true, historical: true, identityRace: true}));
})().catch(error => { console.error(error); process.exit(1); });
""")
        self.assertEqual(result, {"offline": True, "scoped": True, "historical": True, "identityRace": True})
        self.assertIn("if (state.instructorReferencesPromise === pending) state.instructorReferencesPromise = null;", SOURCE)
        self.assertIn("if (state.packageCatalogPromise === pending) state.packageCatalogPromise = null;", SOURCE)

    def test_permission_helpers_match_server_write_rules(self):
        result = run_node(r"""
vm.runInContext(['isAdmin', 'canPerm', 'canEnrollmentWrite', 'canStudentEdit', 'canStudentDelete'].map(extract).join('\n'), ctx);
function check(role, permissions, expected) {
  ctx.state = {user: {role, permissions}};
  const actual = [ctx.canEnrollmentWrite(), ctx.canStudentEdit(), ctx.canStudentDelete()];
  assert.deepStrictEqual(actual, expected, role + ':' + JSON.stringify(permissions));
}
check('admin', {}, [true, true, true]);
check('staff', {enrollments: true}, [true, false, false]);
check('staff', {students: true}, [true, true, true]);
check('staff', {admissions: true}, [false, true, false]);
check('staff', {payments: true}, [false, false, false]);
console.log(JSON.stringify({permissions: 'ok'}));
""")
        self.assertEqual(result["permissions"], "ok")

    def test_offline_enrollment_and_student_patch_overlays(self):
        result = run_node(r"""
vm.runInContext(['moneyInput', 'enrollmentTotals', 'nbLocalApplyOverlay'].map(extract).join('\n'), ctx);
ctx.nbLocalOverlay = () => ctx.overlays;
ctx.overlays = [{id: 901, m: 'POST', p: '/api/enrollments', b: {
  student_id: 7, course_id: 3, start_date: '2026-11-01', end_date: '', status: 'Active',
  fee: null, discount: 500, deposit: 1000
}, res: {id: 901, fee: 10000, course_name: 'Car', student_name: 'Student', end_date: '2026-12-01'}}];
let out = ctx.nbLocalApplyOverlay('/api/enrollments', {enrollments: [{id: 1, student_id: 7}]});
assert.strictEqual(out.enrollments[0].id, 901);
assert.strictEqual(out.enrollments[0].total_fee, 9500);
assert.strictEqual(out.enrollments[0].balance, 8500);
assert.strictEqual(out.enrollments[0].end_date, '2026-12-01');
ctx.overlays.push({id: 902, m: 'PATCH', p: '/api/enrollments/901', b: {
  status: 'Completed', discount: 1000, deposit: 2000
}, res: {id: 901}});
out = ctx.nbLocalApplyOverlay('/api/enrollments', {enrollments: [{id: 1, student_id: 7}]});
assert.strictEqual(out.enrollments[0].status, 'Completed');
assert.strictEqual(out.enrollments[0].total_fee, 9000);
assert.strictEqual(out.enrollments[0].deposit, 1000);
assert.strictEqual(out.enrollments[0].balance, 8000);
ctx.overlays.push({id: 903, m: 'DELETE', p: '/api/enrollments/901', b: {}, res: {id: 901}});
out = ctx.nbLocalApplyOverlay('/api/enrollments', {enrollments: [{id: 1, student_id: 7}]});
assert.strictEqual(out.enrollments.length, 1);
ctx.overlays = [{id: 999, m: 'PATCH', p: '/api/students/7', b: {name: 'New name', admission_no: 'ADM-7', advance_amount: 9000}, res: {id: 7}}];
out = ctx.nbLocalApplyOverlay('/api/students/7', {id: 7, name: 'Old name', advance_amount: 250});
assert.strictEqual(out.name, 'New name');
assert.strictEqual(out.admission_no, 'ADM-7');
assert.strictEqual(out.advance_amount, 250);
ctx.overlays = [{id: 998, m: 'PATCH', p: '/api/enrollments/1', b: {fee: 2000, discount: 200, deposit: 500}, res: {id: 1}}];
out = ctx.nbLocalApplyOverlay('/api/students/7/financials', {
  student: {id: 7}, enrollments: [{id: 1, fee: 1000, discount: 0, total_fee: 1000, deposit: 0, balance: 1000}],
  total_fee: 1000, total_paid: 0, total_due: 1000, credit: 0
});
assert.strictEqual(out.total_fee, 1800);
assert.strictEqual(out.total_paid, 0);
assert.strictEqual(out.total_due, 1800);
console.log(JSON.stringify({overlay: 'ok'}));
""")
        self.assertEqual(result["overlay"], "ok")

    def test_offline_payment_projection_matches_ledger_allocation(self):
        result = run_node(r"""
vm.runInContext(['moneyInput', 'enrollmentTotals', 'applyOfflinePaymentToFinancials',
  'nbLocalApplyOverlay'].map(extract).join('\n'), ctx);
const base = () => ({student: {id: 7, name: 'Student Seven'}, credit: 25,
  payments: [{id: 88, student_id: 8, amount: 900}], billing: [{id: 89, student_id: 8, total: 900}], enrollments: [
  {id: 1, student_id: 7, course_id: 3, status: 'Active', fee: 1000, discount: 0, total_fee: 1000, deposit: 0, balance: 1000},
  {id: 2, student_id: 7, course_id: 3, status: 'Completed', fee: 500, discount: 0, total_fee: 500, deposit: 0, balance: 500},
  {id: 3, student_id: 8, course_id: 3, status: 'Active', fee: 900, discount: 0, total_fee: 900, deposit: 0, balance: 900},
  {id: 4, student_id: 7, course_id: 4, status: 'Active', fee: 2000, discount: 0, total_fee: 2000, deposit: 0, balance: 2000}
]});
let data = base();
const explicitCredit = ctx.applyOfflinePaymentToFinancials(data, {amount: 600, enrollment_id: 2}, 7);
assert.strictEqual(explicitCredit, 100);
assert.strictEqual(data.enrollments[1].deposit, 500);
assert.strictEqual(data.enrollments[1].balance, 0);
assert.strictEqual(data.enrollments[0].deposit, 0);
data = base();
const automaticCredit = ctx.applyOfflinePaymentToFinancials(data, {amount: 2500}, 7);
assert.strictEqual(automaticCredit, 0);
assert.strictEqual(data.enrollments[0].deposit, 1000);
assert.strictEqual(data.enrollments[3].deposit, 1500);
assert.strictEqual(data.enrollments[3].balance, 500);
assert.strictEqual(data.enrollments[2].deposit, 0);
ctx.nbLocalOverlay = () => [{id: 901, m: 'POST', p: '/api/payments', b: {
  student_id: 7, amount: 600, enrollment_id: 2, method: 'Cash'
}}];
data = ctx.nbLocalApplyOverlay('/api/students/7/financials', base());
assert.strictEqual(data.total_fee, 3500);
assert.strictEqual(data.total_paid, 500);
assert.strictEqual(data.total_due, 3000);
assert.strictEqual(data.credit, 125);
assert.strictEqual(data.payments.length, 1);
assert.strictEqual(data.payments[0].status, 'Pending sync');
assert.strictEqual(data.payments[0].offline, true);
const courseData = base();
courseData.enrollments.push({id: 5, student_id: 7, course_id: 3, status: 'Active', fee: 750, discount: 0, total_fee: 750, deposit: 0, balance: 750});
assert.strictEqual(ctx.applyOfflinePaymentToFinancials(courseData, {amount: 900, course_id: 3}, 7), 0);
assert.strictEqual(courseData.enrollments[0].deposit, 900);
assert.strictEqual(courseData.enrollments[4].deposit, 0);
const fallbackData = base();
fallbackData.enrollments.push({id: 5, student_id: 7, course_id: 3, status: 'Active', fee: 750, discount: 0, total_fee: 750, deposit: 0, balance: 750});
assert.strictEqual(ctx.applyOfflinePaymentToFinancials(fallbackData, {amount: 2400, course_id: 999}, 7), 0);
assert.strictEqual(fallbackData.enrollments[0].deposit, 1000);
assert.strictEqual(fallbackData.enrollments[4].deposit, 0);
assert.strictEqual(fallbackData.enrollments[3].deposit, 1400);
console.log(JSON.stringify({explicitCredit, automaticCredit, courseOnlyFirst: true, totals: [data.total_fee, data.total_paid, data.total_due, data.credit]}));
""")
        self.assertEqual(result["explicitCredit"], 100)
        self.assertEqual(result["automaticCredit"], 0)
        self.assertTrue(result["courseOnlyFirst"])
        self.assertEqual(result["totals"], [3500, 500, 3000, 125])

    def test_offline_billing_projection_and_student_isolation(self):
        result = run_node(r"""
vm.runInContext(['moneyInput', 'enrollmentTotals', 'billingTotals', 'applyOfflinePaymentToFinancials',
  'nbLocalApplyOverlay'].map(extract).join('\n'), ctx);
const base = () => ({student: {id: 7, name: 'Student Seven'}, credit: 0, payments: [], billing: [], total: 0, enrollments: [
  {id: 1, student_id: 7, course_id: 3, status: 'Active', fee: 1000, discount: 0, total_fee: 1000, deposit: 0, balance: 1000}
]});
ctx.nbLocalOverlay = () => [
  {id: 902, m: 'POST', p: '/api/billing', b: {student_id: 8, amount: 5000, paid: 5000}},
  {id: 903, m: 'POST', p: '/api/payments', b: {student_id: 8, amount: 700}},
  {id: 904, m: 'POST', p: '/api/billing', b: {
    student_id: 7, amount: 1000, additional: 125, discount: 200, advance_amount: 100, paid: 800,
    course_id: 3, method: 'Cash', custom_bill_no: 'CLIENT-44'
  }}
];
const data = ctx.nbLocalApplyOverlay('/api/students/7/financials', base());
assert.strictEqual(data.billing.length, 1);
assert.strictEqual(data.payments.length, 1);
assert.strictEqual(data.total, 1);
const bill = data.billing[0];
assert.strictEqual(bill.total, 925);
assert.strictEqual(bill.paid, 800);
assert.strictEqual(bill.due, 125);
assert.strictEqual(bill.offline, true);
assert.strictEqual(data.payments[0].amount, 800);
assert.strictEqual(data.payments[0].custom_bill_no, 'CLIENT-44');
assert.strictEqual(data.enrollments[0].deposit, 800);
assert.strictEqual(data.enrollments[0].balance, 200);
assert.strictEqual(data.total_due, 200);
ctx.nbLocalOverlay = () => [{id: 905, m: 'POST', p: '/api/enrollments', b: {
  student_id: 7, course_id: 3, fee: 1000, discount: 0, deposit: 0
}, res: {id: 905, fee: 1000}}];
const enrollmentData = ctx.nbLocalApplyOverlay('/api/students/7/financials', base());
assert.strictEqual(enrollmentData.enrollments.length, 2);
console.log(JSON.stringify({bill: {total: bill.total, paid: bill.paid, due: bill.due}, deposits: data.enrollments[0].deposit, rows: [data.billing.length, data.payments.length], enrollments: enrollmentData.enrollments.length}));
""")
        self.assertEqual(result["bill"], {"total": 925, "paid": 800, "due": 125})
        self.assertEqual(result["deposits"], 800)
        self.assertEqual(result["rows"], [1, 1])
        self.assertEqual(result["enrollments"], 2)

    def test_pending_payment_and_invoice_rows_hide_server_actions(self):
        result = run_node(r"""
vm.runInContext(['isAdmin', 'paymentRow', 'billingActions'].map(extract).join('\n'), ctx);
ctx.isAdmin = () => true;
ctx.esc = value => String(value == null ? '' : value);
ctx.rs = value => String(value);
ctx.brandNumber = value => String(value || '');
const pendingPayment = ctx.paymentRow({id: -1, student_id: 7, amount: 500, offline: true, status: 'Pending sync'});
const postedPayment = ctx.paymentRow({id: 1, student_id: 7, amount: 500, receipt_no: 'R-1'});
assert(!pendingPayment.includes('receipt-btn'));
assert(!pendingPayment.includes('receipt-pdf-btn'));
assert(!pendingPayment.includes('pay-edit-btn'));
assert(!pendingPayment.includes('pay-del-btn'));
assert(pendingPayment.includes('Pending sync'));
assert(postedPayment.includes('receipt-btn'));
assert(postedPayment.includes('pay-edit-btn'));
assert.strictEqual(ctx.billingActions({id: -1, offline: true}), '');
assert(ctx.billingActions({id: 1}).includes('bill-edit-btn'));
console.log(JSON.stringify({pending: 'safe', posted: 'available'}));
""")
        self.assertEqual(result, {"pending": "safe", "posted": "available"})
        self.assertIn("b.offline ? '<span class=\"small muted\">Pending sync</span>'", SOURCE)

    def test_enrollment_ui_uses_supported_create_update_delete_contracts(self):
        block = section("$('#enroll-form').addEventListener('submit'", "/* ============ ADMISSION")
        self.assertIn("enrollmentCreatePayload", block)
        self.assertIn("enrollmentUpdatePayload", block)
        self.assertIn("'/api/enrollments/' + editId", block)
        self.assertIn("const method = editId ? 'PATCH' : 'POST'", block)
        self.assertIn("api('/api/enrollments/' + id, {method: 'DELETE'})", SOURCE)
        self.assertIn("course.value = String(r.course_id); course.disabled = false;", SOURCE)
        self.assertIn("enrollmentUpdatePayload", block)
        self.assertNotIn("fetch('/api/enrollments", SOURCE)

    def test_payment_and_billing_payloads_use_supported_fields(self):
        pay = section("$('#payment-form').addEventListener('submit'", "/* ---- period filters")
        self.assertIn("paymentTargetFields(target)", pay)
        self.assertIn("api('/api/payments', {method: 'POST'", pay)
        bill = section("$('#billing-form').addEventListener('submit'", "function billingActions")
        self.assertIn("additional: totals.additional", bill)
        self.assertIn("advance_amount: totals.paid", bill)
        self.assertIn("custom_bill_no:", bill)
        self.assertIn("totals.total > 0", bill)
        self.assertIn("api('/api/billing', {method: 'POST'", bill)

    def test_student_and_admission_payloads_include_editable_fields(self):
        edit = section("$('#sd-edit-form').addEventListener('submit'", "/* ============ NAV")
        for field in (
            "admission_no", "father_name", "mother_name", "admission_date",
            "instructor_id", "admission_amount", "discount_amount", "notes",
        ):
            self.assertIn(field + ":", edit)
        self.assertIn("studentEditUpdatePayload", edit)
        self.assertIn("selectedPkg ? selectedPkg.name : ''", edit)
        admission = section("$('#admission-form').addEventListener('submit'", "/* Photos are downscaled")
        for field in ("custom_bill_no", "instructor_id", "status", "notes", "advance_amount"):
            self.assertIn(field + ":", admission)
        self.assertNotRegex(edit, rf"(?m)^\s*advance_amount:")

    def test_server_models_match_editable_mobile_contracts(self):
        student = model_body("StudentUpdateRequest")
        for field in (
            "admission_no", "father_name", "mother_name", "admission_date",
            "instructor_id", "admission_amount", "discount_amount", "final_amount", "notes",
        ):
            self.assertIn(f"{field}:", student)
        enrollment = model_body("EnrollmentCreateRequest")
        for field in ("student_id", "course_id", "start_date", "end_date", "status", "fee", "discount", "deposit"):
            self.assertIn(f"{field}:", enrollment)
        payment = model_body("PaymentCreateRequest")
        for field in ("course_id", "enrollment_id", "custom_bill_no"):
            self.assertIn(f"{field}:", payment)
        billing = model_body("BillingCreateRequest")
        for field in ("additional", "discount", "paid", "advance_amount", "custom_bill_no"):
            self.assertIn(f"{field}:", billing)
        self.assertIn('return ("enrollments", "students")', SERVER_SOURCE)
        self.assertIn('return ("students", "admissions")', SERVER_SOURCE)


if __name__ == "__main__":
    unittest.main(verbosity=2)
