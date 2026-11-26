"""Focused checks for the trusted Android shell, CORS and authenticated offline boot.

Run from the repository root:
    apk/devtools/python/python.exe ops/test_trusted_offline_boot.py

The Java check uses the existing JDK/SDK in a temporary directory and stops at
DEX compilation. It never builds, signs, installs or reads credentials from an APK.
"""
from __future__ import annotations

import gc
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
MAIN = (ROOT / "android/src/com/namastebuddha/app/MainActivity.java").read_text(encoding="utf-8-sig")
OFFLINE = (ROOT / "android/src/com/namastebuddha/app/OfflineStore.java").read_text(encoding="utf-8-sig")
MOBILE = (ROOT / "mobile.html").read_text(encoding="utf-8-sig")
SERVER = (ROOT / "server.py").read_text(encoding="utf-8-sig")
ORIGIN = "https://appassets.androidplatform.net"


class TrustedShellSourceTests(unittest.TestCase):
    def test_fixed_origin_asset_interceptor_and_no_universal_access(self):
        self.assertIn(f'BUNDLED_ORIGIN = "{ORIGIN}"', MAIN)
        self.assertIn('BUNDLED_URL = BUNDLED_ORIGIN + "/mobile.html"', MAIN)
        self.assertIn("setAllowUniversalAccessFromFileURLs(false)", MAIN)
        self.assertIn("setAllowFileAccess(false)", MAIN)
        self.assertIn("bundledAssetPath(url)", MAIN)
        self.assertIn("bundledAssetResponse(assetPath)", MAIN)
        self.assertNotIn("file:///android_asset/mobile.html", MAIN)

    def test_restore_bridge_is_document_scoped_and_fail_closed(self):
        self.assertIn("'restoreSession'", MAIN)
        self.assertIn("NativeSecurity.canRestoreBundledSession(callerUrl)", MAIN)
        self.assertIn("NativeSecurity.sameDocument(callerUrl, activePageUrl)", MAIN)
        self.assertIn("bridgeNonce.equals(request.optString", MAIN)
        self.assertIn("NativeSecurity.readTokenForOrigin(prefs, origin)", MAIN)
        self.assertIn('session.put("token", token)', MAIN)
        restore = MAIN[MAIN.index('if ("restoreSession"'):MAIN.index('if ("setSession"')]
        self.assertNotIn("Log", restore)
        snapshot = MAIN[MAIN.index("private String sanitizeSnapshot"):MAIN.index("private static boolean isPrivateCachePath")]
        self.assertIn("removeSensitiveFields(snapshot)", snapshot)
        self.assertIn('object.remove(key)', MAIN)

    def test_native_queue_bridge_is_async_scoped_and_credential_free(self):
        for needle in ("'enqueueMutation'", "'pendingMutations'", "'replayNow'", "'retryMutation'",
                       "'dropMutation'", "'importLegacyMutations'", "nativeQueueVersion", "__namasteResolve",
                       "nativeExecutor.submit", "nativeExecutor.execute", "call.expectedScope.equals(currentOfflineScope())",
                       "Unexpected native request field", "NativeErp.get(MainActivity.this)"):
            self.assertIn(needle, MAIN)
        self.assertNotIn("'saveQueue'", MAIN)
        self.assertNotIn("'readQueue'", MAIN)
        self.assertNotIn(".addJavascriptInterface(", MAIN)
        enqueue = MAIN[MAIN.index('if ("enqueueMutation".equals(method)'):MAIN.index('if ("pendingMutations".equals(method)')]
        self.assertIn("requestFromBridge(args.getJSONObject(0), false)", enqueue)
        self.assertIn("nativeErp.enqueue(request, expectedScope)", enqueue)

    def test_offline_boot_restores_native_token_and_cached_user(self):
        self.assertIn("function restoreNativeSnapshot()", MOBILE)
        self.assertIn("const restored = n.restoreSession ? n.restoreSession() : null;", MOBILE)
        self.assertNotIn("snap.token", MOBILE)
        boot = MOBILE[MOBILE.index("async function nbLocalBoot()"):MOBILE.index("window.addEventListener('online'")]
        self.assertLess(boot.index("restoreNativeSnapshot()"), boot.index("nbSeedLoad()"))
        self.assertIn("nbLocalBoot().then(() => {", MOBILE)
        self.assertIn("if (!signedIn())", MOBILE[MOBILE.index("function startApp()"):])
        self.assertIn("const cached = nbCacheGet(path)", MOBILE)
        self.assertIn("MUTATING[method] && state.token", MOBILE)
        self.assertIn("if (!nbScopeReady() || nbNativeQueue()) return", MOBILE)
        self.assertNotIn("n.readQueue", MOBILE)
        self.assertIn("'Idempotency-Key': item.key", MOBILE)
        self.assertIn("await n.importLegacyMutations(requests)", MOBILE)
        self.assertIn("await n.enqueueMutation(candidate)", MOBILE)
        self.assertIn("const report = await n.replayNow()", MOBILE)
        self.assertIn("crypto.randomUUID", MOBILE)

    def test_post_replay_refresh_preserves_forms_and_serializes(self):
        self.assertIn("const nbFormBaselines = new WeakMap();", MOBILE)
        self.assertIn("document.addEventListener('input', nbTrackFormEdit, true);", MOBILE)
        self.assertIn("if (form.id === 'enroll-form') state.enrollmentFormOpen = true;", MOBILE)
        self.assertIn("if (!signedIn() || nbLocalActive() || !nbScopeReady() || document.hidden || rtIsTyping()) return false;", MOBILE)
        self.assertIn("if (_nbRefreshBusy){ _nbRefreshAgain = true; return false; }", MOBILE)
        self.assertIn("if (protectForms) await refreshStudentLive();", MOBILE)
        self.assertIn("else await openStudent(Number(state.currentStudent), true);", MOBILE)
        self.assertIn("if (rtBusy || _nbDraining || rtPaused()) return;", MOBILE)
        self.assertIn("if (_nbDraining || rtBusy || !navigator.onLine || !state.token) return;", MOBILE)
        self.assertIn("const report = await nbQueueDrain();", MOBILE)
        self.assertNotIn("const enrolling = $('#enroll-form') && !$('#enroll-form').classList.contains('hidden');", MOBILE)
        debtors = MOBILE[MOBILE.index("const debtorList = $('#debtor-list');"):MOBILE.index("async function loadDebtors")]
        self.assertIn("debtorList.addEventListener('click'", debtors)
        self.assertIn("event.target.closest('[data-debtor-id]')", debtors)

    def test_live_refresh_and_relay_reports_are_fenced(self):
        reset = MOBILE[MOBILE.index("HTMLFormElement.prototype.reset ="):MOBILE.index("function nbFormIsActive")]
        self.assertLess(reset.index("focused.blur()"), reset.index("nbFormBaselines.delete(this)"))
        self.assertIn("if (this.id === 'enroll-form') state.enrollmentFormOpen = false;", reset)
        typing = MOBILE[MOBILE.index("function rtIsTyping"):MOBILE.index("function rtPaused")]
        self.assertIn("nbControlIsActive(a)", typing)
        refresh = MOBILE[MOBILE.index("async function refreshStudentLive"):MOBILE.index("$('#student-back')")]
        self.assertIn("const studentRequest = state.studentRequestId || 0;", refresh)
        self.assertIn("state.studentFinancialRequest === request", refresh)
        self.assertIn("Number(state.currentStudent) === sid", refresh)
        self.assertLess(refresh.index("await api(`/api/students/${sid}/financials`)"),
                        refresh.index("if (!isCurrent()) return;"))
        self.assertLess(refresh.index("if (!isCurrent()) return;"), refresh.index("$('#sd-fee')"))
        opened = MOBILE[MOBILE.index("async function openStudent"):MOBILE.index("async function refreshStudentLive")]
        self.assertLess(opened.rindex("if (!isCurrent()) return;"), opened.index("$('#sd-fee')"))
        debtors = MOBILE[MOBILE.index("async function loadDebtors"):MOBILE.index("async function openStudent")]
        self.assertIn("state.debtorRequestId === request", debtors)
        self.assertIn("(state.debtorCourse || 'All') === course", debtors)
        self.assertIn("(state.debtorQuery || '') === q", debtors)
        self.assertEqual(debtors.count("if (!isCurrent()) return;"), 1)
        self.assertIn("if (isCurrent() && err.message !== 'unauthorized')", debtors)
        courses = MOBILE[MOBILE.index("async function fillCourseSelect"):MOBILE.index("const NB_PACKAGE_CACHE")]
        self.assertEqual(courses.count("if (enrollmentEditing()) return;"), 2)
        self.assertLess(courses.index("if (enrollmentEditing()) return;"), courses.index("await loadPackageCatalog()"))
        report = MOBILE[MOBILE.index("function nbRelaySyncReport"):MOBILE.index("function nbRelaySay")]
        for reason in ("BUSY", "BLOCKED", "RETRY_WAIT"):
            self.assertIn("reason === '" + reason + "'", report)
        self.assertIn("if (reason !== 'EMPTY') return nbRelayFailure();", report)
        handler = MOBILE[MOBILE.index("$('#onedrive-relay-sync').addEventListener"):MOBILE.index("$('#onedrive-relay-open').addEventListener")]
        self.assertIn("nbRelayMessage = nbRelaySyncReport(report);", handler)

    def test_cold_start_is_local_and_resolution_has_one_deadline(self):
        create = MAIN[MAIN.index("protected void onCreate"):MAIN.index("private void requestNotificationPermission")]
        self.assertLess(create.index("webView.loadUrl(BUNDLED_URL)"), create.index("resolveAndLoad()"))
        self.assertIn("RESOLVE_BUDGET_MS = 12000L", MAIN)
        self.assertIn("scanLocalSubnet(deadlineNanos)", MAIN)
        self.assertIn("scanPrefix(prefix, deadlineNanos)", MAIN)
        self.assertIn("completed.await(", MAIN)
        self.assertIn("future.cancel(true)", MAIN)
        self.assertIn("PROBE_TIMEOUT_MS = 700L", MAIN)
        probe = MAIN[MAIN.index("private ProbeResult probe"):MAIN.index("private String offlinePage")]
        self.assertIn("conn.connect()", probe)
        self.assertIn("afterConnect", probe)
        self.assertIn("afterHeaders", probe)
        self.assertIn("Math.min(PROBE_TIMEOUT_MS, afterHeaders)", probe)
        self.assertNotIn("future.get(3000", MAIN)
        self.assertNotIn("setConnectTimeout(2500)", MAIN)

    def test_first_bundled_login_requires_native_identity_verification(self):
        self.assertIn('PENDING_SESSION_PREFIX = "pending:"', MAIN)
        self.assertIn("return beginPendingSession(base, serverOrigin, token)", MAIN)
        self.assertIn("verifyLegacyIdentity(pending.base, pending.token", MAIN)
        self.assertIn("NativeSecurity.saveVerifiedToken(prefs, pending.origin, pending.token, userId)", MAIN)
        self.assertIn("pendingSessions.remove(pending.scope, pending)", MAIN)
        self.assertIn("established.indexOf('pending:') === 0", MOBILE)
        self.assertIn("No web fallback may create a different, non-durable scope", MOBILE)
        self.assertIn("The server session could not be verified and secured on this device.", MOBILE)

    def test_ssl_errors_are_cancelled_but_only_main_frame_clears_session(self):
        ssl = MAIN[MAIN.index("public void onReceivedSslError"):MAIN.index("webView.setWebChromeClient")]
        self.assertLess(ssl.index("handler.cancel()"), ssl.index("clearAuthenticationAndAlerts(true)"))
        self.assertIn("NativeSecurity.isMainFrameSslFailure(failing, activePageUrl)", ssl)
        self.assertIn("session retained", ssl)
        self.assertIn("return;", ssl)

    def test_nonce_refresh_and_scope_separation_contract(self):
        self.assertIn("api.__namasteRefreshNonce", MAIN)
        self.assertIn("__namasteRefreshNonce('", MAIN)
        self.assertIn("configurable:false", MAIN)
        self.assertIn("NativeSecurity.sameDocument(request.optString", MAIN)
        self.assertIn("NativeSecurity.offlineScope(origin, token)", MAIN)
        self.assertIn("OfflineStore.PUBLIC_SEED_SCOPE", MAIN)
        self.assertIn("scope TEXT NOT NULL", OFFLINE)
        self.assertIn("PRIMARY KEY(kind,item_key,scope)", OFFLINE)
        self.assertIn("adoptLegacy(scope, origin, userId)", MAIN)
        self.assertIn("offlineScopeForCaller(callerUrl)", MAIN)
        self.assertNotIn("OfflineStore.get(MainActivity.this).putCache(path, json)", MAIN)
        self.assertNotRegex(MAIN, r'OfflineStore\.get\(MainActivity\.this\)\.put\("(?:queue|snapshot|overlay)"')
        self.assertIn("nbScopedKey(NB_QUEUE_KEY)", MOBILE)
        self.assertIn("nbScopedKey(NB_CACHE_KEY)", MOBILE)
        self.assertIn("nbScopedKey('nb_local_overlay')", MOBILE)
        self.assertIn("await nbScopeInit()", MOBILE)
        self.assertIn("sanitizePublicSeed", MAIN)


class CorsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="namaste-cors-test-")
        cls.old_data_dir = os.environ.get("NAMASTE_BUDDHA_DATA_DIR")
        os.environ["NAMASTE_BUDDHA_DATA_DIR"] = cls.temp.name
        try:
            import server
            from fastapi.testclient import TestClient

            cls.server = server
            cls.client = TestClient(server.app, base_url="https://erp.example")
        except BaseException:
            cls.temp.cleanup()
            if cls.old_data_dir is None:
                os.environ.pop("NAMASTE_BUDDHA_DATA_DIR", None)
            else:
                os.environ["NAMASTE_BUDDHA_DATA_DIR"] = cls.old_data_dir
            raise

    @classmethod
    def tearDownClass(cls):
        cls.client.close()
        cls.client = None
        cls.server = None
        gc.collect()
        for attempt in range(20):
            try:
                cls.temp.cleanup()
                break
            except PermissionError:
                gc.collect()
                if attempt == 19:
                    raise
                time.sleep(0.05)
        if cls.old_data_dir is None:
            os.environ.pop("NAMASTE_BUDDHA_DATA_DIR", None)
        else:
            os.environ["NAMASTE_BUDDHA_DATA_DIR"] = cls.old_data_dir

    def test_bundled_origin_preflight_is_204_without_credentials(self):
        response = self.client.options(
            "/api/students",
            headers={
                "Origin": ORIGIN,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type, authorization, idempotency-key",
            },
        )
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.headers["access-control-allow-origin"], ORIGIN)
        self.assertIn("POST", response.headers["access-control-allow-methods"])
        self.assertIn("Idempotency-Key", response.headers["access-control-allow-headers"])
        self.assertNotIn("access-control-allow-credentials", response.headers)
        self.assertIn("Origin", response.headers["vary"])

    def test_same_origin_is_allowed_but_arbitrary_origins_are_not_reflected(self):
        same = self.client.get("/health", headers={"Origin": "https://erp.example"})
        self.assertEqual(same.headers["access-control-allow-origin"], "https://erp.example")
        for origin in ("https://evil.example", ORIGIN + ".evil.example", "null", "https://erp.example/path"):
            with self.subTest(origin=origin):
                response = self.client.get("/health", headers={"Origin": origin})
                self.assertNotIn("access-control-allow-origin", response.headers)
                preflight = self.client.options(
                    "/api/students",
                    headers={"Origin": origin, "Access-Control-Request-Method": "POST"},
                )
                self.assertEqual(preflight.status_code, 204)
                self.assertNotIn("access-control-allow-origin", preflight.headers)

    def test_ios_capacitor_origin_is_exact_and_arbitrary_origins_are_rejected(self):
        ios = "capacitor://localhost"
        actual = self.client.get("/health", headers={"Origin": ios})
        self.assertEqual(actual.headers["access-control-allow-origin"], ios)
        preflight = self.client.options(
            "/api/students",
            headers={"Origin": ios, "Access-Control-Request-Method": "POST"},
        )
        self.assertEqual(preflight.status_code, 204)
        self.assertEqual(preflight.headers["access-control-allow-origin"], ios)
        self.assertNotIn("access-control-allow-credentials", preflight.headers)
        for origin in (
            "capacitor://evil.example",
            "capacitor://localhost.evil.example",
            "capacitor://localhost:443",
            "https://localhost",
            "null",
        ):
            with self.subTest(origin=origin):
                response = self.client.get("/health", headers={"Origin": origin})
                self.assertNotIn("access-control-allow-origin", response.headers)
                rejected = self.client.options(
                    "/api/students",
                    headers={"Origin": origin, "Access-Control-Request-Method": "POST"},
                )
                self.assertNotIn("access-control-allow-origin", rejected.headers)

    def test_actual_and_error_responses_keep_the_narrow_header(self):
        allowed = self.client.get("/health", headers={"Origin": ORIGIN})
        self.assertEqual(allowed.headers["access-control-allow-origin"], ORIGIN)
        missing = self.client.get("/definitely-missing", headers={"Origin": ORIGIN})
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(missing.headers["access-control-allow-origin"], ORIGIN)
        plain = self.client.get("/health")
        self.assertNotIn("access-control-allow-origin", plain.headers)
        self.assertNotIn('"Access-Control-Allow-Origin": "*"', SERVER)


class MobileOfflineUnitTests(unittest.TestCase):
    def test_inline_mobile_javascript_syntax(self):
        node = os.environ.get("NODE_BIN", "node")
        script = r"""
const fs = require('fs');
const vm = require('vm');
const html = fs.readFileSync(process.argv[1], 'utf8');
const scripts = [...html.matchAll(/<script(?:[^>]*)>([\s\S]*?)<\/script>/gi)];
if (!scripts.length) throw new Error('No inline mobile scripts found');
for (const [index, match] of scripts.entries()) new vm.Script(match[1], {filename:'mobile-inline-' + index + '.js'});
console.log('PASS mobile inline JavaScript syntax: ' + scripts.length + ' script block(s)');
"""
        result = subprocess.run(
            [node, "-e", script, str(ROOT / "mobile.html")],
            cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        print(result.stdout.strip())

    def test_node_session_restore_cache_queue_and_replay(self):
        node = os.environ.get("NODE_BIN", "node")
        script = r"""
const assert = require('assert');
const fs = require('fs');
const mobile = fs.readFileSync(process.argv[1], 'utf8');
function extract(name){
  const at = mobile.indexOf('function ' + name + '(');
  if(at < 0) throw new Error('Missing function ' + name);
  const start = mobile.slice(Math.max(0, at - 6), at) === 'async ' ? at - 6 : at;
  let params = 0, body = -1;
  for(let i = mobile.indexOf('(', at); i < mobile.length; i++){
    if(mobile[i] === '(') params++;
    if(mobile[i] === ')' && --params === 0){ body = mobile.indexOf('{', i + 1); break; }
  }
  if(body < 0) throw new Error('Missing body ' + name);
  let depth = 0, quote = null, escape = false, line = false, block = false;
  for(let i = body; i < mobile.length; i++){
    const c = mobile[i], n = mobile[i + 1];
    if(line){ if(c === '\n') line = false; continue; }
    if(block){ if(c === '*' && n === '/'){ block = false; i++; } continue; }
    if(quote){ if(escape){ escape = false; continue; } if(c === '\\'){ escape = true; continue; }
      if(c === quote) quote = null; continue; }
    if(c === '/' && n === '/'){ line = true; i++; continue; }
    if(c === '/' && n === '*'){ block = true; i++; continue; }
    if(c === "'" || c === '"' || c === '`'){ quote = c; continue; }
    if(c === '{') depth++;
    if(c === '}' && --depth === 0) return mobile.slice(start, i + 1);
  }
  throw new Error('Unclosed function ' + name);
}
const values = new Map();
const localStorage = {
  getItem:k => values.has(k) ? values.get(k) : null,
  setItem:(k,v) => values.set(k,String(v)),
  removeItem:k => values.delete(k)
};
const location = {origin:'https://appassets.androidplatform.net', protocol:'https:'};
const navigator = {onLine:false};
const state = {server:location.origin, token:'', user:null, route:'dashboard'};
const NB_LOCAL_TOKEN = 'device-local';
const NB_QUEUE_KEY = 'nb_offline_queue';
const NB_CACHE_KEY = 'nb_read_cache';
const MUTATING = {POST:1, PUT:1, PATCH:1, DELETE:1};
const SCOPE_A = 'v1:' + 'a'.repeat(64), SCOPE_B = 'v1:' + 'b'.repeat(64);
let nativeScope = SCOPE_A, nativeQueue = [], nativeWrites = 0, replayRequest = null;
let pendingFirst = false, firstConfirmed = false;
const nativeQueues = {}, nativeOverlays = {}, nativeCaches = {};
nativeCaches[SCOPE_A] = {'/api/students?limit=500':JSON.stringify({students:[{id:1, name:'Cached QA'}]})};
function nativeCurrentScope(){
  if (pendingFirst) return firstConfirmed ? SCOPE_A : '';
  return state.token === 'restored-bearer' ? SCOPE_A : SCOPE_B;
}
const native = {
  readSnapshot:() => JSON.stringify({server:'https://erp.example', user:{id:7, username:'qa'}, theme:'dark', lang:'en'}),
  restoreSession:() => ({token:'restored-bearer', server:'https://erp.example', scope:nativeScope}),
  offlineScope:() => nativeCurrentScope(),
  setSession:(_server,token) => {
    if (pendingFirst){
      if (token === 'first-bearer'){
        setTimeout(() => { firstConfirmed = true; nativeScope = SCOPE_A; }, 20);
        return 'pending:' + SCOPE_A;
      }
      return '';
    }
    nativeScope = token === 'restored-bearer' ? SCOPE_A : SCOPE_B;
    return nativeScope;
  },
  nativeQueueVersion:() => 1,
  importLegacyMutations:async requests => {
    const scope = nativeCurrentScope(); const queue = nativeQueues[scope] || (nativeQueues[scope] = []);
    for (const request of requests){
      assert(!('headers' in request) && !('token' in request) && !('Authorization' in request), 'legacy import carries no credentials');
      if (!queue.some(i => i.key === request.key)) queue.push(Object.assign({}, request,
        {id:request.key, status:nbNativeReplayable(request) ? 'LOCAL_PENDING' : 'NEEDS_REVIEW', attempts:request.attempts || 0, nextAt:0, lastError:''}));
    }
    if (scope === SCOPE_A) nativeQueue = queue;
    nativeWrites++; return requests.length;
  },
  enqueueMutation:async request => {
    assert.deepEqual(Object.keys(request).sort(), ['body','createdAt','key','method','path'], 'native enqueue accepts only replay data');
    const scope = nativeCurrentScope(); const queue = nativeQueues[scope] || (nativeQueues[scope] = []);
    const item = Object.assign({}, request, {id:request.key, status:'LOCAL_PENDING', attempts:0, nextAt:0, lastError:''});
    queue.push(item); if (scope === SCOPE_A) nativeQueue = queue; nativeWrites++; return item;
  },
  pendingMutations:async () => (nativeQueues[nativeCurrentScope()] || []).map(i => Object.assign({}, i)),
  replayNow:async () => {
    const scope = nativeCurrentScope(); const queue = nativeQueues[scope] || [];
    replayRequest = queue[0] || null; nativeQueues[scope] = queue.filter(i => !nbNativeReplayable(i));
    if (scope === SCOPE_A) nativeQueue = nativeQueues[scope];
    return {attempted:queue.filter(i => nbNativeReplayable(i)).length, acknowledged:queue.filter(i => nbNativeReplayable(i)).length,
      retryScheduled:0, blocked:queue.filter(i => !nbNativeReplayable(i)).length, reason:queue.some(i => !nbNativeReplayable(i)) ? 'UNPROVEN_IDEMPOTENCY' : 'EMPTY'};
  },
  retryMutation:async key => { const queue = nativeQueues[nativeCurrentScope()] || []; const item = queue.find(i => i.key === key); if (!item) return false; item.status = 'LOCAL_PENDING'; item.nextAt = 0; return true; },
  dropMutation:async key => { const scope = nativeCurrentScope(); nativeQueues[scope] = (nativeQueues[scope] || []).filter(i => i.key !== key); return true; },
  noteAppUse:async () => null,
  readGet:path => (nativeCaches[nativeCurrentScope()] || {})[path] || '',
  recordGet:(path,text) => { const scope = nativeCurrentScope(); (nativeCaches[scope] || (nativeCaches[scope] = {}))[path] = text; },
  readOverlay:() => JSON.stringify(nativeOverlays[nativeCurrentScope()] || []),
  saveOverlay:text => { nativeOverlays[nativeCurrentScope()] = JSON.parse(text); }
};
global.window = {NamasteNative:native};
global.localStorage = localStorage;
global.location = location;
global.navigator = navigator;
global.state = state;
global.NB_LOCAL_TOKEN = NB_LOCAL_TOKEN;
global.NB_BUNDLED_ORIGIN = 'https://appassets.androidplatform.net';
global.NB_QUEUE_KEY = NB_QUEUE_KEY;
global.NB_CACHE_KEY = NB_CACHE_KEY;
global.MUTATING = MUTATING;
global.NB_SCOPE = '';
global.NB_SCOPE_ID = '';
global.NB_SCOPE_ORIGIN = '';
global._nbNativeItems = [];
global._nbNativeItemsScope = '';
global._nbNativeReadyPromise = null;
function normalizeErpBase(value){
  try { const u = new URL(String(value || '')); return /^https?:$/.test(u.protocol) && !u.search && !u.hash ? u.href.replace(/\/+$/, '') : ''; }
  catch(_) { return ''; }
}
global.normalizeErpBase = normalizeErpBase;
for(const name of ['restoreNativeSnapshot','nbLocalBoot','nbScopeOrigin','nbScopeIdentity','nbScopeReady',
  'nbScopedKey','nbSetScope','nbClearScopeStorage','nbScopeInit','_nbLoad','nbRequestUuid','nbNative','nbNativeQueue','nbNativeReplayable',
  'nbQueue','nbQueueSave','nbQueueAdd','nbRefreshNativeQueue','nbEnsureNativeQueue','api','nbQueueDrain',
  'nbCachePut','nbCacheGet','nbLocalOverlay','nbLocalOverlaySave']){
  eval(extract(name));
}
global.nbSeedLoad = async () => null;
global.nbSeedInstall = () => false;
global.nbSeedPrimeCache = () => {};
global.nbQueueBadge = () => {};
global.nbQueueMirror = () => {};
global.nbQueuePanel = () => {};
global.nbLocalActive = () => false;
global.nbLocalSeed = null;
global.nbLocalApplyOverlay = (_path,data) => data;
global.connectionLost = () => false;
global.toast = () => {};
global._nbDraining = false;
global.rtBusy = false;
global.nbRefreshVisibleAfterReplay = async () => {};
global.signedIn = () => !!state.token && !!state.user;
global.fetch = async () => { throw new Error('offline'); };
values.set('nb_offline_queue:' + SCOPE_A, JSON.stringify({v:1, items:[{id:'web', key:'nb-legacy',
  path:'/api/students', method:'POST', body:'{"name":"Legacy QA"}', createdAt:'2026-01-02T03:04:05.006Z',
  attempts:2, nextAt:0, status:'LOCAL_PENDING', headers:{Authorization:'must-not-copy'}}]}));
(async () => {
  await nbLocalBoot();
  assert(signedIn(), 'prior authenticated device must reach the app offline');
  assert.equal(state.server, 'https://erp.example');
  assert.equal(nativeQueue.length, 1, 'legacy pending row imports once');
  assert.equal(nativeQueue[0].key, 'nb-legacy', 'legacy key survives import exactly');
  assert.equal(nativeQueue[0].attempts, 2, 'legacy attempts survive import');
  assert(!values.has('nb_offline_queue:' + SCOPE_A), 'web outbox is retired only after native import succeeds');
  assert.equal(values.get('nb_native_queue_imported:' + SCOPE_A), '1');
  const cached = await api('/api/students?limit=500');
  assert.equal(cached.__fromDeviceCache, true);
  assert.equal(cached.students[0].name, 'Cached QA');
  let firstRequest = null;
  global.fetch = async (url,opts) => { firstRequest = opts; throw new Error('offline'); };
  let queued = null;
  try { await api('/api/students', {method:'POST', body:'{"name":"Offline QA"}'}); }
  catch(err){ queued = err; }
  assert(queued && queued.offlineQueued, 'offline mutation must be queued');
  assert(nativeWrites > 0 && nativeQueue.length === 2, 'native Promise bridge owns the durable queue');
  const saved = nativeQueue;
  assert(!('headers' in saved[1]) && !('token' in saved[1]), 'queue must not persist credentials or headers');
  assert(/^[0-9a-f-]{36}$/.test(saved[1].key), 'new native mutation uses a UUID');
  const originalKey = saved[1].key;
  assert.equal(firstRequest.headers['Idempotency-Key'], originalKey, 'first attempt and enqueue share one key');
  assert(!values.has('nb_offline_queue:' + SCOPE_A), 'native mode never mirrors the outbox to web storage');
  let webReplayCalls = 0;
  navigator.onLine = true;
  global.fetch = async () => { webReplayCalls++; throw new Error('web replay must not run'); };
  await nbQueueDrain();
  assert(replayRequest && replayRequest.key === 'nb-legacy', 'online drain delegates replay to native');
  assert.equal(webReplayCalls, 0, 'native mode disables independent web replay');
  assert.equal(nbQueue().items.length, 0, 'acknowledged native items are removed');
  assert(!values.has('nb_offline_queue'), 'legacy global outbox is never read or written');
  state.token = 'second-bearer';
  nbSetScope(SCOPE_B);
  assert.equal(nbQueue().items.length, 0, 'new token cannot read prior outbox');
  await nbEnsureNativeQueue();
  await nbQueueAdd('/api/students', {method:'POST', body:'{"name":"Scope B"}'}, {key:nbRequestUuid(), createdAt:Date.now()});
  nbCachePut('/api/private', {owner:'B'});
  nbLocalOverlaySave([{id:2, p:'/api/students', m:'POST'}]);
  assert(values.has('nb_read_cache:' + SCOPE_B), 'web cache mirror is token-scoped');
  assert(values.has('nb_local_overlay:' + SCOPE_B), 'web overlay is token-scoped');
  state.token = 'restored-bearer';
  nbSetScope(SCOPE_A);
  await nbEnsureNativeQueue();
  assert.equal(nbQueue().items.length, 0, 'scope A cannot replay scope B outbox');
  assert.equal(nbCacheGet('/api/private'), undefined, 'scope A cannot read scope B cache');
  assert.equal(nbLocalOverlay().length, 0, 'scope A cannot read scope B overlay');
  state.token = 'second-bearer'; nbSetScope(SCOPE_B); state.token = '';
  nbClearScopeStorage();
  assert(!values.has('nb_read_cache:' + SCOPE_B), 'logout cleanup removes current scoped cache');
  assert(!values.has('nb_local_overlay:' + SCOPE_B), 'logout cleanup removes current scoped overlay');
  assert.equal(values.get('nb_native_queue_imported:' + SCOPE_A), '1', 'logout cleanup preserves another token scope marker');
  pendingFirst = true; firstConfirmed = false;
  state.server = 'https://new-erp.example'; state.token = 'rejected-bearer';
  NB_SCOPE = ''; NB_SCOPE_ID = ''; NB_SCOPE_ORIGIN = '';
  assert.equal(await nbScopeInit(), false, 'native rejection must not fall back to a web-only scope');
  assert.equal(await nbQueueAdd('/api/students', {method:'POST'}), null, 'unverified session cannot create an outbox item');
  state.token = 'first-bearer';
  assert.equal(await nbScopeInit(), true, 'first bundled login waits for native identity verification');
  assert.equal(NB_SCOPE, SCOPE_A, 'verified first login receives the native durable scope');
  await nbQueueAdd('/api/students', {method:'POST', body:'{"name":"First login"}'}, {key:nbRequestUuid(), createdAt:Date.now()});
  assert(Array.isArray(nativeQueues[SCOPE_A]) && nativeQueues[SCOPE_A].length === 1, 'verified first login uses native storage');
  console.log('PASS mobile offline unit: native Promise outbox, legacy import, scoped cache, verified first login');
})().catch(err => { console.error(err); process.exit(1); });
"""
        result = subprocess.run(
            [node, "-e", script, str(ROOT / "mobile.html")],
            cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        print(result.stdout.strip())

    def test_browser_pwa_retains_web_outbox_and_web_replay(self):
        node = os.environ.get("NODE_BIN", "node")
        script = r"""
const assert = require('assert');
const fs = require('fs');
const mobile = fs.readFileSync(process.argv[1], 'utf8');
function extract(name){
  const at = mobile.indexOf('function ' + name + '(');
  if(at < 0) throw new Error('Missing function ' + name);
  const start = mobile.slice(Math.max(0, at - 6), at) === 'async ' ? at - 6 : at;
  let params = 0, body = -1;
  for(let i = mobile.indexOf('(', at); i < mobile.length; i++){
    if(mobile[i] === '(') params++;
    if(mobile[i] === ')' && --params === 0){ body = mobile.indexOf('{', i + 1); break; }
  }
  let depth = 0, quote = null, escape = false, line = false, block = false;
  for(let i = body; i < mobile.length; i++){
    const c = mobile[i], n = mobile[i + 1];
    if(line){ if(c === '\n') line = false; continue; }
    if(block){ if(c === '*' && n === '/'){ block = false; i++; } continue; }
    if(quote){ if(escape){ escape = false; continue; } if(c === '\\'){ escape = true; continue; }
      if(c === quote) quote = null; continue; }
    if(c === '/' && n === '/'){ line = true; i++; continue; }
    if(c === '/' && n === '*'){ block = true; i++; continue; }
    if(c === "'" || c === '"' || c === '`'){ quote = c; continue; }
    if(c === '{') depth++;
    if(c === '}' && --depth === 0) return mobile.slice(start, i + 1);
  }
  throw new Error('Unclosed function ' + name);
}
const values = new Map();
global.localStorage = {getItem:k => values.has(k) ? values.get(k) : null,
  setItem:(k,v) => values.set(k,String(v)), removeItem:k => values.delete(k)};
global.location = {origin:'https://erp.example', protocol:'https:'};
const navigator = {onLine:true};
global.navigator = navigator;
global.state = {server:'https://erp.example', token:'browser-bearer', user:{id:1}, route:'dashboard'};
global.window = {};
global.NB_LOCAL_TOKEN = 'device-local';
global.NB_BUNDLED_ORIGIN = 'https://appassets.androidplatform.net';
global.NB_QUEUE_KEY = 'nb_offline_queue';
global.NB_CACHE_KEY = 'nb_read_cache';
global.MUTATING = {POST:1, PUT:1, PATCH:1, DELETE:1};
global.NB_SCOPE = ''; global.NB_SCOPE_ID = ''; global.NB_SCOPE_ORIGIN = '';
global._nbDraining = false;
global.rtBusy = false;
global.nbRefreshVisibleAfterReplay = async () => {};
for(const name of ['nbScopeOrigin','nbScopeIdentity','nbScopeReady','nbScopedKey','nbSetScope','_nbLoad',
  'nbRequestUuid','nbNative','nbNativeQueue','nbNativeReplayable','nbQueue','nbQueueSave','nbQueueAdd','nbQueueDrain']) eval(extract(name));
global.nbLocalActive = () => false;
global.nbQueueBadge = () => {};
global.nbQueuePanel = () => {};
global.nbLocalOverlay = () => [];
global.nbLocalOverlaySave = () => {};
global.toast = () => {};
const SCOPE = 'v1:' + 'c'.repeat(64);
nbSetScope(SCOPE);
const key = nbRequestUuid();
(async () => {
  const item = await nbQueueAdd('/api/students', {method:'POST', body:'{"name":"PWA"}',
    headers:{Authorization:'Bearer browser-bearer', 'Idempotency-Key':key}});
  assert.equal(item.key, key);
  const saved = JSON.parse(values.get('nb_offline_queue:' + SCOPE));
  assert.equal(saved.items.length, 1);
  assert(!('Authorization' in saved.items[0].headers), 'browser queue strips credentials');
  assert(!('Idempotency-Key' in saved.items[0].headers), 'browser queue stores the key once');
  assert.equal(nbQueue().items.length, 1, 'browser queue remains readable before replay');
  assert(nbScopeReady(), 'browser test scope is ready');
  assert.equal(_nbDraining, false, 'browser drain is not already running');
  assert.equal(nbNativeQueue(), null, 'browser has no native queue capability');
  let replay = null;
  global.fetch = async (url,opts) => { replay = {url,opts}; return {ok:true}; };
  const drainResult = await nbQueueDrain();
  assert(replay, 'browser/PWA queue still replays through fetch: ' + JSON.stringify({drainResult, queue:nbQueue(), online:navigator.onLine, token:state.token, draining:_nbDraining}));
  assert.equal(replay.opts.headers['Idempotency-Key'], key);
  assert.equal(replay.opts.headers.Authorization, 'Bearer browser-bearer');
  assert.equal(nbQueue().items.length, 0);
  console.log('PASS browser/PWA offline unit: scoped web outbox and fetch replay retained');
})().catch(err => { console.error(err); process.exit(1); });
"""
        result = subprocess.run(
            [node, "-e", script, str(ROOT / "mobile.html")],
            cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        print(result.stdout.strip())


class JavaToolchainTests(unittest.TestCase):
    def test_compile_shell_helpers_and_dex_without_apk_output(self):
        jdk = Path(os.environ.get("ANDROID_JDK_HOME", str(ROOT / "apk/devtools/jdk17/jdk-17.0.21+9")))
        sdk = Path(os.environ.get("ANDROID_SDK_HOME", str(ROOT / "apk/devtools/android-sdk")))
        javac = jdk / "bin" / ("javac.exe" if os.name == "nt" else "javac")
        java = jdk / "bin" / ("java.exe" if os.name == "nt" else "java")
        jar = jdk / "bin" / ("jar.exe" if os.name == "nt" else "jar")
        android_jar = sdk / "platforms/android-34/android.jar"
        d8 = sdk / "build-tools/34.0.0" / ("d8.bat" if os.name == "nt" else "d8")
        if not all(path.exists() for path in (javac, java, jar, android_jar, d8)):
            self.skipTest("Existing JDK/SDK toolchain not found")
        sources = sorted((ROOT / "android/src").rglob("*.java"))
        self.assertGreaterEqual(len(sources), 24)
        sources.append(ROOT / "ops/TrustedOfflineSecurityHelpersTest.java")
        with tempfile.TemporaryDirectory(prefix="namaste-trusted-shell-") as temporary:
            temp = Path(temporary)
            classes = temp / "classes"
            classes.mkdir()
            generated = temp / "gen/com/namastebuddha/app/R.java"
            generated.parent.mkdir(parents=True)
            generated.write_text(
                "package com.namastebuddha.app; public final class R {"
                " public static final class drawable { public static final int ic_launcher=1; } }\n",
                encoding="utf-8",
            )
            sources.append(generated)
            env = dict(os.environ, JAVA_HOME=str(jdk))
            env["PATH"] = str(jdk / "bin") + os.pathsep + env.get("PATH", "")
            compiled = subprocess.run(
                [str(javac), "-encoding", "UTF-8", "-cp", str(android_jar), "-d", str(classes)]
                + [str(path) for path in sources],
                cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            )
            self.assertEqual(compiled.returncode, 0, compiled.stdout)
            ran = subprocess.run(
                [str(java), "-cp", str(classes) + os.pathsep + str(android_jar),
                 "com.namastebuddha.app.TrustedOfflineSecurityHelpersTest"],
                cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            )
            self.assertEqual(ran.returncode, 0, ran.stdout)
            classes_jar = temp / "classes.jar"
            packaged = subprocess.run(
                [str(jar), "cf", str(classes_jar), "-C", str(classes), "."],
                cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            )
            self.assertEqual(packaged.returncode, 0, packaged.stdout)
            dex = temp / "dex"
            dex.mkdir()
            dexed = subprocess.run(
                [str(d8), "--release", "--min-api", "24", "--lib", str(android_jar),
                 "--output", str(dex), str(classes_jar)],
                cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            )
            self.assertEqual(dexed.returncode, 0, dexed.stdout)
            self.assertTrue((dex / "classes.dex").exists())
            self.assertFalse((dex / "classes2.dex").exists())
            sys.path.insert(0, str(ROOT / "android"))
            import build_apk
            build_apk.CLASSES = str(classes)
            class_files = [str(path) for path in classes.rglob("*.class")]
            dexdump = sdk / "build-tools/34.0.0" / ("dexdump.exe" if os.name == "nt" else "dexdump")
            build_apk.verify_dex_coverage(class_files, str(dex / "classes.dex"), str(dexdump))
            print(ran.stdout.strip())
            print("PASS javac + d8: every compiled class verified in classes.dex")


if __name__ == "__main__":
    unittest.main(verbosity=2)
