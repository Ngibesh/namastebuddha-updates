"""Host JVM tests and compile/source contracts for the native Android ERP core.

Run with the repository's bundled Python/JDK:
    python ops/test_native_android_core.py

This never builds/signs an APK and never starts SQLite or JobScheduler. Android
adapter claims are limited to compilation and source contracts until a device
or emulator test is added.
"""

from contextlib import contextmanager
import gc
import importlib.util
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parent.parent
ANDROID = ROOT / "android"
APP = ANDROID / "src" / "com" / "namastebuddha" / "app"
CORE = APP / "core"
OPS = ROOT / "ops"
JDK = Path(os.environ.get("ANDROID_JDK_HOME", str(ROOT / "apk" / "devtools" / "jdk17" / "jdk-17.0.21+9")))
SDK = Path(os.environ.get("ANDROID_SDK_HOME", str(ROOT / "apk" / "devtools" / "android-sdk")))
ANDROID_JAR = SDK / "platforms" / "android-34" / "android.jar"


@contextmanager
def temporary_directory(prefix):
    """Close all child processes before retrying Windows-only transient cleanup errors."""
    temp = Path(tempfile.mkdtemp(prefix=prefix))
    try:
        yield temp
    finally:
        gc.collect()
        for attempt in range(10):
            try:
                shutil.rmtree(temp)
                break
            except PermissionError:
                if attempt == 9:
                    raise
                time.sleep(0.05)


def tool(name):
    executable = name + (".exe" if os.name == "nt" else "")
    path = JDK / "bin" / executable
    if not path.exists():
        raise unittest.SkipTest(f"Existing JDK tool not found: {path}")
    return str(path)


def run_java(command, timeout=180):
    """Run a JDK tool, retrying only a silent host-level process kill.

    A genuine compiler/test failure always writes diagnostics to stdout/stderr.
    An empty nonzero result on this Windows host means the process was killed
    before it could report anything; retrying that exact command is safe and
    does not weaken any assertion.
    """
    attempts = []
    for attempt in range(1, 4):
        result = subprocess.run(
            command, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", timeout=timeout,
        )
        attempts.append((result.returncode, result.stdout))
        if result.returncode == 0:
            return result.stdout
        if result.stdout.strip():
            break
        time.sleep(0.5)
    detail = "\n".join(
        f"attempt {index}: rc={code} output={output!r}"
        for index, (code, output) in enumerate(attempts, 1)
    )
    raise AssertionError(detail)


class NativeAndroidCoreTests(unittest.TestCase):
    def test_pure_core_and_loopback_jvm_suite(self):
        if not ANDROID_JAR.exists():
            self.skipTest("Existing android-34.jar not found; set ANDROID_SDK_HOME")
        sources = sorted(CORE.glob("*.java")) + [OPS / "NativeCoreTest.java"]
        with temporary_directory("nb-native-core-") as temporary:
            classes = temporary / "classes"
            classes.mkdir()
            output = run_java([
                tool("javac"), "--release", "8", "-encoding", "UTF-8", "-d", str(classes),
            ] + [str(source) for source in sources])
            if output.strip():
                print(output.strip())
            output = run_java([
                tool("java"), "-cp", str(classes),
                "com.namastebuddha.app.core.NativeCoreTest",
            ])
            print(output.strip())
            self.assertRegex(output, r"PASS NativeCoreTest: [1-9][0-9]* checks")

    def test_all_real_android_sources_compile(self):
        if not ANDROID_JAR.exists():
            self.skipTest("Existing android-34.jar not found; set ANDROID_SDK_HOME")
        sources = sorted((ANDROID / "src").rglob("*.java"))
        self.assertGreaterEqual(len(sources), 24)
        with temporary_directory("nb-native-android-") as temporary:
            classes = temporary / "classes"
            classes.mkdir()
            generated = temporary / "gen" / "com" / "namastebuddha" / "app" / "R.java"
            generated.parent.mkdir(parents=True)
            with generated.open("w", encoding="utf-8") as output:
                output.write(
                    "package com.namastebuddha.app; public final class R {"
                    " public static final class drawable { public static final int ic_launcher=1; } }\n"
                )
            output = run_java([
                tool("javac"), "-encoding", "UTF-8", "-cp", str(ANDROID_JAR), "-d", str(classes),
            ] + [str(source) for source in sources] + [str(generated)])
            if output.strip():
                print(output.strip())
            print(f"PASS Android compile: {len(sources)} real source files")

    def test_pure_core_has_no_android_dependency(self):
        for source in CORE.glob("*.java"):
            text = source.read_text(encoding="utf-8-sig")
            self.assertNotRegex(text, r"(?m)^\s*import\s+android\.", source.name)
            self.assertNotIn("android.util.Log", text)
            self.assertNotIn("org.json", text)
        client = (CORE / "HttpURLConnectionClient.java").read_text(encoding="utf-8-sig")
        self.assertIn("setInstanceFollowRedirects(false)", client)
        self.assertIn("setConnectTimeout(connectTimeoutMs)", client)
        self.assertIn("setReadTimeout(readTimeoutMs)", client)
        self.assertIn("output.size() + count > maxResponseBytes", client)
        self.assertIn('setRequestProperty("Idempotency-Key"', client)
        self.assertNotIn("setInstanceFollowRedirects(true)", client)

    def test_android_queue_and_identity_source_contracts(self):
        queue = (APP / "EncryptedMutationQueue.java").read_text(encoding="utf-8-sig")
        for needle in (
            "synchronized (store)", "db.beginTransaction()", "db.setTransactionSuccessful()",
            "db.endTransaction()", 'cursor.getInt(1) != 1', "Refusing plaintext native queue row",
            "MainActivity.AesGcmCodec.encrypt", "MainActivity.NativeSecurity.OFFLINE_KEY_ALIAS",
            "SQLiteDatabase.CONFLICT_REPLACE", "Encrypted native queue verification failed",
            "Always re-encode so malformed individual records migrate into durable quarantine metadata",
            'new String[]{scope, KIND, KEY}',
        ):
            self.assertIn(needle, queue)
        self.assertIn("QueueCodec.MAX_ITEMS", queue)
        self.assertIn("QueueCodec.encode", queue)
        self.assertNotIn("Log.", queue)
        codec = (CORE / "QueueCodec.java").read_text(encoding="utf-8-sig")
        for needle in (
            "MAX_QUARANTINE_ITEMS", "MAX_QUARANTINE_RECORD_BYTES", "MAX_QUARANTINE_BYTES",
            "nativeQuarantineV1", "collectMalformedRecords", "Refusing credentials in native queue record",
        ):
            self.assertIn(needle, codec)
        self.assertNotIn("Log.", codec)
        replay = (CORE / "ReplayEngine.java").read_text(encoding="utf-8-sig")
        self.assertIn("MAX_RETRY_AFTER_MS = 15L * 60L * 1000L", replay)
        self.assertIn("retryAfterDelayMs(now)", replay)
        result = (CORE / "NativeResult.java").read_text(encoding="utf-8-sig")
        self.assertIn("EEE, dd MMM yyyy HH:mm:ss 'GMT'", result)
        self.assertIn("Long.parseLong(raw)", result)
        supplier = (APP / "NativeCredentialSupplier.java").read_text(encoding="utf-8-sig")
        for needle in ("confirmedOrigin(prefs)", "readTokenForOrigin(prefs, origin)",
                       "offlineScope(origin, token)", "ServerBase.parse", "return null;"):
            self.assertIn(needle, supplier)
        self.assertNotIn("Log.", supplier)
        self.assertNotIn("KEY_TOKEN,", supplier)
        offline = (APP / "OfflineStore.java").read_text(encoding="utf-8-sig")
        self.assertIn("PRAGMA journal_mode=WAL", offline)
        self.assertIn("DB_VERSION = 3", offline)

    def test_job_manifest_and_no_autostart_contract(self):
        manifest = ET.fromstring((ANDROID / "AndroidManifest.xml").read_text(encoding="utf-8-sig"))
        ns = "{http://schemas.android.com/apk/res/android}"
        app = manifest.find("application")
        jobs = [item for item in app.findall("service") if item.get(ns + "name") == ".ReplayJobService"]
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].get(ns + "permission"), "android.permission.BIND_JOB_SERVICE")
        self.assertEqual(jobs[0].get(ns + "exported"), "true")
        permissions = {item.get(ns + "name") for item in manifest.findall("uses-permission")}
        self.assertNotIn("android.permission.RECEIVE_BOOT_COMPLETED", permissions)
        for receiver in app.findall("receiver"):
            self.assertNotEqual(receiver.get(ns + "name"), ".ReplayJobService")
        job = (APP / "ReplayJobService.java").read_text(encoding="utf-8-sig")
        self.assertIn("MIN_INTERVAL_MS = 15L * 60L * 1000L", job)
        self.assertIn("setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)", job)
        self.assertIn("setRequiresBatteryNotLow(true)", job)
        self.assertIn("setBackoffCriteria(JobInfo.BACKOFF_POLICY_EXPONENTIAL", job)
        self.assertIn("Log.i(TAG, report.toString())", job)
        for forbidden in ("BOOT_COMPLETED", "startForeground(", "setPersisted(true)"):
            self.assertNotIn(forbidden, job)
        facade = (APP / "NativeErp.java").read_text(encoding="utf-8-sig")
        self.assertIn("ReplayJobService.schedule(appContext)", facade)
        self.assertIn("public static void noteAppUse(Context context)", facade)
        self.assertIn("draining.compareAndSet(false, true)", facade)

    def test_native_promise_bridge_and_lifecycle_are_integrated(self):
        root = ET.fromstring((ANDROID / "AndroidManifest.xml").read_text(encoding="utf-8-sig"))
        ns = "{http://schemas.android.com/apk/res/android}"
        launchers = []
        for activity in root.find("application").findall("activity"):
            for intent_filter in activity.findall("intent-filter"):
                actions = {item.get(ns + "name") for item in intent_filter.findall("action")}
                categories = {item.get(ns + "name") for item in intent_filter.findall("category")}
                if "android.intent.action.MAIN" in actions and "android.intent.category.LAUNCHER" in categories:
                    launchers.append(activity.get(ns + "name"))
        self.assertEqual(launchers, [".MainActivity"])
        main = (APP / "MainActivity.java").read_text(encoding="utf-8-sig")
        self.assertIn("import android.webkit.WebView;", main)
        self.assertIn("private WebView webView;", main)
        self.assertIn("Executors.newFixedThreadPool(2)", main)
        self.assertIn("nativeExecutor.submit", main)
        app_use = main[main.index("private void scheduleNativeReplayForAppUse"):main.index("protected void onDestroy")]
        self.assertIn("nativeExecutor.execute", app_use)
        self.assertIn("NativeErp.get(MainActivity.this)", main)
        self.assertIn("NativeErp.noteAppUse(MainActivity.this)", main)
        self.assertIn("protected void onStart()", main)
        self.assertIn("protected void onResume()", main)
        self.assertIn("scheduleNativeReplayForAppUse();", main)
        for method in ("enqueueMutation", "pendingMutations", "replayNow", "retryMutation", "dropMutation",
                       "importLegacyMutations", "nativeQueueVersion"):
            self.assertIn(method, main)
        self.assertIn("__namasteResolve", main)
        self.assertIn("reply&&reply.error?reply.error:'Native request rejected'", main)
        self.assertIn("NativeErp.DROP_JOURNALED.equals(rejected.getMessage())", main)
        self.assertIn("__namasteRejectAll", main)
        self.assertIn("call.expectedScope.equals(currentOfflineScope())", main)
        self.assertIn("Unexpected native request field", main)
        self.assertNotIn("'saveQueue'", main)
        self.assertNotIn("'readQueue'", main)
        self.assertNotIn(".addJavascriptInterface(", main)

    def test_bridge_destruction_preserves_accepted_durable_writes(self):
        main = (APP / "MainActivity.java").read_text(encoding="utf-8-sig")
        accept = main[main.index("private String acceptAsyncQueueCall"):main.index("private void completeAsyncQueueCall")]
        reject = main[main.index("private void rejectPendingBridgeCalls"):main.index("private static String quoteJson")]
        pending = main[main.index("private static final class PendingBridgeCall"):]
        destroy = main[main.index("protected void onDestroy"):]
        for needle in (
            "Future<?> future = nativeExecutor.submit", "call.future = future",
            "if (call.rejected && !call.durable) future.cancel(true)",
            "pendingBridgeCalls.remove(requestId, call)",
        ):
            self.assertIn(needle, accept)
        for needle in (
            "call.rejected = true", "if (!call.durable && call.future != null) call.future.cancel(true)",
            "window.NamasteNative&&window.NamasteNative.__namasteRejectAll",
        ):
            self.assertIn(needle, reject)
        self.assertNotIn("window.__namasteRejectAll", main)
        self.assertIn('"enqueueMutation".equals(method) || "retryMutation".equals(method)', pending)
        self.assertIn('|| "dropMutation".equals(method) || "importLegacyMutations".equals(method);', pending)
        self.assertIn("volatile Future<?> future", pending)
        self.assertIn("volatile boolean rejected", pending)
        self.assertIn("executor.shutdown()", destroy)
        self.assertNotIn("shutdownNow()", destroy)

    def test_identity_and_private_cache_operations_share_credential_fence(self):
        main = (APP / "MainActivity.java").read_text(encoding="utf-8-sig")
        invoke = main[main.index("private Object invokeBridge"):main.index("private static final class PendingBridgeCall")]
        for method, following in (
            ('if ("restoreSession".equals(method)', 'if ("setSession".equals(method)'),
            ('if ("recordGet".equals(method)', 'if ("readGet".equals(method)'),
            ('if ("readGet".equals(method)', 'if ("nativeQueueVersion".equals(method)'),
            ('if ("saveSnapshot".equals(method)', 'if ("readSnapshot".equals(method)'),
            ('if ("readSnapshot".equals(method)', 'if ("readSeed".equals(method)'),
            ('if ("saveOverlay".equals(method)', 'if ("readOverlay".equals(method)'),
            ('if ("readOverlay".equals(method)', 'if ("openExternal".equals(method)'),
        ):
            start = invoke.index(method)
            section = invoke[start:invoke.index(following, start)]
            self.assertIn("synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK)", section, method)
        for needle in (
            "static boolean clearAuthentication", ".remove(KEY_VERIFIED_USER_ID).remove(KEY_VERIFIED_SCOPE)",
            ".remove(KEY_MIGRATION_SOURCE_SCOPE).remove(KEY_MIGRATION_USER_ID)",
            "static boolean savePendingMigration", "static void saveVerifiedToken",
            "static void bindVerifiedIdentity", "NativeSecurity.saveVerifiedToken(prefs, pending.origin, pending.token, userId)",
            "OfflineStore.get(MainActivity.this).copyScope(migrationSource, scope)",
            "userId.equals(migrationUser)", "previousUser != null",
        ):
            self.assertIn(needle, main)
        supplier = (APP / "NativeCredentialSupplier.java").read_text(encoding="utf-8-sig")
        current = supplier[supplier.index("public NativeIdentity current()"):]
        self.assertIn("synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK)", current[:current.index("return null;")])
        facade = (APP / "NativeErp.java").read_text(encoding="utf-8-sig")
        self.assertIn("ReplayJobService.scheduleImmediate(appContext)", facade)
        self.assertIn("current == null || !expectedScope.equals(current.scope()) || candidate != queue", facade)

    def test_scope_copy_uses_bounded_core_merge_and_preserves_source(self):
        offline = (APP / "OfflineStore.java").read_text(encoding="utf-8-sig")
        self.assertIn("QueueCodec.merge(destinationRaw, sourceRaw)", offline)
        self.assertIn("db.beginTransaction()", offline)
        self.assertIn("db.setTransactionSuccessful()", offline)
        self.assertIn("Math.max(source.updatedAt, destination.updatedAt)", offline)
        self.assertIn("public synchronized boolean copyScope", offline)
        copy = offline[offline.index("public synchronized boolean copyScope"):offline.index("private void copyOrdinaryRowsLocked")]
        self.assertIn("DELETE FROM offline_records WHERE scope=? AND kind='get'", copy)
        self.assertEqual(1, copy.count("DELETE FROM"), "scope copy only prunes destination GET cache")
        self.assertNotIn("mergeQueueItem", offline)
        codec = (CORE / "QueueCodec.java").read_text(encoding="utf-8-sig")
        for needle in (
            "public static String merge", "collectMalformedRecords(destination)", "collectMalformedRecords(source)",
            "mergeQueueItem(merged, item)", "sameQueueContent", "source.quarantine",
        ):
            self.assertIn(needle, codec)
        self.assertIn("throw new QueueException(\"Idempotency key was reused for different content during scope migration\")", codec)
        core_test = (OPS / "NativeCoreTest.java").read_text(encoding="utf-8-sig")
        self.assertIn("testQueueScopeMerge(supplier)", core_test)
        self.assertIn("scope merge fails closed rather than dropping overflow quarantine", core_test)

    def test_relay_drop_guard_precedes_queue_removal_and_shares_journal_lock(self):
        facade = (APP / "NativeErp.java").read_text(encoding="utf-8-sig")
        drop = facade[facade.index("public boolean drop("):facade.index("public int importLegacy(")]
        self.assertIn("static final String DROP_JOURNALED = \"relay_journal_locked\"", facade)
        self.assertLess(drop.index("relay.assertMutationDroppable"), drop.index("currentQueue.acknowledge(target)"))
        self.assertIn("synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK)", drop)
        coordinator = (APP / "OneDriveRelayCoordinator.java").read_text(encoding="utf-8-sig")
        guard = coordinator[coordinator.index("public void assertMutationDroppable"):coordinator.index("private void prepareJournals")]
        for needle in (
            "List<RelayState.OutboundJournal> journals = state.pendingJournals(identity.scope())",
            "if (!(parsed instanceof Map)) throw new IllegalStateException(\"relay_state_unavailable\")",
            "if (!(version instanceof Number) || !\"1\".equals(version.toString()))",
            "if (journals.isEmpty()) return",
            "if (credentials == null) throw new IllegalStateException(\"relay_state_unavailable\")",
            ".verify(credentials.uploadSecret())",
            "idempotencyKey.equals(entry.idempotencyKey())",
            "throw new IllegalStateException(NativeErp.DROP_JOURNALED)",
            "credentials.wipe()",
        ):
            self.assertIn(needle, guard)
        replay = coordinator[coordinator.index("public RelaySyncEngine.Report replay"):coordinator.index("private void revalidateErpIdentity")]
        preparation = replay.index("prepareJournals(identity.scope(), queue, stored);")
        preparation_lock = replay.rindex("synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK)", 0, preparation)
        self.assertLess(preparation_lock, preparation)
        self.assertGreater(replay.index("RelayTransport transport = transports.create"), preparation)

    def test_build_script_asserts_complete_single_dex_coverage(self):
        build = (ANDROID / "build_apk.py").read_text(encoding="utf-8-sig")
        self.assertIn("def expected_class_descriptors", build)
        self.assertIn("def verify_dex_coverage", build)
        self.assertIn("verify_dex_coverage(class_files, dex_path", build)
        self.assertIn('"Lcom/namastebuddha/app/R;"', build)
        self.assertIn("Class descriptor", build)
        self.assertIn("classes2.dex", build)
        self.assertIn("missing = sorted(expected - actual)", build)
        spec = importlib.util.spec_from_file_location("android_build_apk", ANDROID / "build_apk.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        production_sources = module.production_java_sources()
        self.assertIn(str(APP / "core" / "relay" / "RelaySyncEngine.java"), production_sources)
        self.assertFalse([
            source for source in production_sources if Path(source).name.endswith("HostTest.java")
        ])


if __name__ == "__main__":
    unittest.main(verbosity=2)
