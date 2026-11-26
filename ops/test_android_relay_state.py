"""Host/source-contract tests for Android encrypted durable relay state.

Run with the repository's bundled Python/JDK:
    python ops/test_android_relay_state.py

This compiles the real RelayStateStore/OfflineStore and their dependencies against
android.jar, validates the migration schema with host SQLite, and runs the existing
pure JVM helpers. Android SQLite transactions, Keystore encryption, process-death
recovery, and scope-copy behavior are DEVICE-REQUIRED and are not claimed here.
"""

from __future__ import annotations

from contextlib import contextmanager
import gc
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parent.parent
ANDROID = ROOT / "android"
APP = ANDROID / "src" / "com" / "namastebuddha" / "app"
RELAY = APP / "core" / "relay"
OPS = ROOT / "ops"
OFFLINE = APP / "OfflineStore.java"
STORE = APP / "RelayStateStore.java"
JDK = Path(os.environ.get("ANDROID_JDK_HOME", str(ROOT / "apk" / "devtools" / "jdk17" / "jdk-17.0.21+9")))
SDK = Path(os.environ.get("ANDROID_SDK_HOME", str(ROOT / "apk" / "devtools" / "android-sdk")))
ANDROID_JAR = SDK / "platforms" / "android-34" / "android.jar"


@contextmanager
def temporary_directory(prefix):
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


def run(command, *, timeout=240, input_text=None):
    result = subprocess.run(
        command, cwd=ROOT, input=input_text, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace", timeout=timeout,
    )
    if result.returncode != 0:
        raise AssertionError(result.stdout)
    return result.stdout


def method_text(source, marker):
    start = source.index(marker)
    opening = source.index("{", start)
    depth = 0
    state = "code"
    index = opening
    while index < len(source):
        char = source[index]
        following = source[index + 1] if index + 1 < len(source) else ""
        if state == "line":
            if char == "\n":
                state = "code"
        elif state == "block":
            if char == "*" and following == "/":
                state = "code"
                index += 1
        elif state == "string":
            if char == "\\":
                index += 1
            elif char == '"':
                state = "code"
        elif state == "char":
            if char == "\\":
                index += 1
            elif char == "'":
                state = "code"
        else:
            if char == "/" and following == "/":
                state = "line"
                index += 1
            elif char == "/" and following == "*":
                state = "block"
                index += 1
            elif char == '"':
                state = "string"
            elif char == "'":
                state = "char"
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    return source[start:index + 1]
        index += 1
    raise AssertionError(f"Unclosed method: {marker}")


def schema_statements(source):
    body = method_text(source, "static void createSchema(SQLiteDatabase db)")
    statements = []
    for expression in re.findall(r"db\.execSQL\((.*?)\);", body, re.S):
        literals = re.findall(r'"((?:\\.|[^"\\])*)"', expression)
        if not literals:
            raise AssertionError("Schema statement is not a static SQL literal")
        statements.append("".join(json.loads('"' + item + '"') for item in literals))
    if len(statements) != 10:
        raise AssertionError(f"Expected 10 relay schema statements, found {len(statements)}")
    return statements


class RelayStateSourceContracts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.offline = OFFLINE.read_text(encoding="utf-8-sig")
        cls.store = STORE.read_text(encoding="utf-8-sig")

    def test_v4_transactional_migration_uses_existing_database(self):
        self.assertIn("private static final int DB_VERSION = 4;", self.offline)
        self.assertIn("if (oldVersion < 4)", self.offline)
        self.assertIn("RelayStateStore.createSchema(db);", self.offline)
        self.assertIn("SQLiteOpenHelper owns the surrounding transaction", self.offline)
        self.assertIn("RelayStateStore.copyScopeLocked(db, sourceScope, destinationScope);", self.offline)
        self.assertIn("RelayStateStore.clearScopeLocked(db, scope);", self.offline)
        self.assertIn("offline = OfflineStore.get(context.getApplicationContext());", self.store)
        self.assertNotIn("DB_NAME", self.store)
        self.assertNotIn("extends SQLiteOpenHelper", self.store)

    def test_normalized_schema_is_scope_keyed_and_has_no_secret_columns(self):
        statements = schema_statements(self.store)
        with sqlite3.connect(":memory:") as connection:
            connection.executescript(";\n".join(statements) + ";")
            tables = {row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'relay_%'")}
            self.assertEqual(tables, {
                "relay_credentials", "relay_journals", "relay_acknowledgements", "relay_batches",
                "relay_state", "relay_entities", "relay_baseline_rows",
            })
            for table in tables:
                columns = list(connection.execute(f"PRAGMA table_info({table})"))
                names = {row[1] for row in columns}
                self.assertIn("scope", names, table)
                self.assertTrue(any(row[1] == "scope" and row[5] for row in columns), table)
                self.assertFalse(names & {"upload_secret", "ack_secret", "secret", "token"}, table)
            credential_columns = {row[1] for row in connection.execute("PRAGMA table_info(relay_credentials)")}
            self.assertEqual(credential_columns, {"scope", "payload"})
            journal_sql = connection.execute(
                "SELECT sql FROM sqlite_master WHERE name='relay_journals'").fetchone()[0]
            self.assertIn("UNIQUE(scope,sequence)", journal_sql)
            self.assertIn("PRIMARY KEY(scope,journal_id)", journal_sql)
            entity_sql = connection.execute(
                "SELECT sql FROM sqlite_master WHERE name='relay_entities'").fetchone()[0]
            self.assertIn("PRIMARY KEY(scope,entity,entity_id)", entity_sql)
            self.assertIn("'student','enrollment','payment','billing'", entity_sql)

    def test_required_public_api_and_model_shapes(self):
        signatures = [
            "public CredentialRecord loadCredentials(String scope)",
            "public void saveCredentials(String scope, CredentialRecord credentials)",
            "public void clearCredentials(String scope)",
            "public List<OutboundJournal> pendingJournals(String scope)",
            "public OutboundJournal getJournal(String scope, String journalId)",
            "public boolean putJournal(String scope, OutboundJournal journal)",
            "public boolean markJournalUploaded(String scope, String journalId, long uploadedAt)",
            "public boolean completeJournal(String scope, String journalId, String terminalStatus, long completedAt)",
            "public boolean markJournalFailure(String scope, String journalId, int attempts, long nextAttempt,",
            "public boolean saveAcknowledgement(String scope, String journalId, String rawJson, long receivedAt)",
            "public boolean hasAcknowledgement(String scope, String journalId)",
            "public List<String> acknowledgementJournalIds(String scope)",
            "public long deltaCursor(String scope)",
            "public boolean saveDeltaCursor(String scope, long cursor)",
            "public String baselineState(String scope)",
            "public boolean saveBaselineState(String scope, String state)",
            "public boolean applyBatch(String scope, DeviceDeltaBatch batch, String rawJson)",
            "public List<EntityRecord> entities(String scope, String entity)",
            "public EntityRecord entity(String scope, String entity, long id)",
            "public boolean clearScope(String scope)",
        ]
        for signature in signatures:
            self.assertIn(signature, self.store)
        for model in ("CredentialRecord", "OutboundJournal", "EntityRecord"):
            self.assertIn(f"public static final class {model}", self.store)
        self.assertNotIn("org.json", self.store)
        self.assertNotIn("JSONObject", self.store)

    def test_every_public_scope_api_fails_closed(self):
        markers = [
            "public CredentialRecord loadCredentials", "public void saveCredentials", "public void clearCredentials",
            "public List<OutboundJournal> pendingJournals", "public OutboundJournal getJournal",
            "public boolean putJournal", "public boolean markJournalUploaded", "public boolean completeJournal",
            "public boolean markJournalFailure", "public boolean saveAcknowledgement",
            "public boolean hasAcknowledgement", "public List<String> acknowledgementJournalIds",
            "public long deltaCursor", "public boolean saveDeltaCursor", "public String baselineState",
            "public boolean saveBaselineState", "public boolean applyBatch", "public List<EntityRecord> entities",
            "public EntityRecord entity(", "public boolean clearScope",
        ]
        for marker in markers:
            body = method_text(self.store, marker)
            self.assertIn("validScope(scope)", body[:500], marker)
            self.assertTrue("return" in body[:700], marker)
        self.assertIn('scope.matches("v1:[0-9a-f]{64}")', self.offline)

    def test_all_private_payload_columns_are_encrypted_and_authenticated(self):
        for needle in (
            "MainActivity.AesGcmCodec.encrypt", "MainActivity.AesGcmCodec.decrypt",
            "MainActivity.NativeSecurity.OFFLINE_KEY_ALIAS", 'payload.startsWith("nb1:")',
            "plaintext relay write refused", "Encrypted relay value failed authentication",
            'values.put("payload", encrypt(', 'values.put("signed_json", encryptBytes(',
            'values.put("raw_json", encrypt(rawJson))', 'values.put("row_json", encrypt(rowJson))',
        ):
            self.assertIn(needle, self.store)
        for forbidden in (
            'values.put("upload_secret"', 'values.put("ack_secret"', 'values.put("secret"',
            'values.put("signed_json", journal', 'values.put("raw_json", rawJson)',
            'values.put("row_json", rowJson)', "SharedPreferences", "Log.",
        ):
            self.assertNotIn(forbidden, self.store)
        for match in re.finditer(r"\bdb\.(query|delete|update)\(", self.store):
            call = self.store[match.start():match.start() + 500]
            self.assertIn("scope=?", call, self.store[match.start():match.start() + 80])

    def test_journal_and_acknowledgement_are_verified_before_persistence(self):
        put = method_text(self.store, "public boolean putJournal")
        self.assertIn("verifyJournalSignature(credentials, journal.getExactSignedJson())", put)
        self.assertIn("encryptBytes(journal.getExactSignedJson())", put)
        self.assertIn("Arrays.equals(saved.getExactSignedJson(), journal.getExactSignedJson())", put)
        self.assertLess(put.index("db.insertWithOnConflict"), put.rindex("db.setTransactionSuccessful"))
        ack = (method_text(self.store, "public boolean saveAcknowledgement")
                + method_text(self.store, "private static boolean saveAcknowledgementLocked"))
        self.assertIn("acknowledgement.verify(credentials.getAckSecret())", ack)
        self.assertIn('values.put("raw_json", encrypt(rawJson))', ack)
        self.assertIn("credentials.getAckKeyId().equals(acknowledgement.ackKeyId())", ack)
        self.assertIn("journal.getLong(0) != acknowledgement.sequence()", ack)

    def test_delta_cursor_baseline_and_tombstone_invariants(self):
        body = method_text(self.store, "public boolean applyBatch")
        for needle in (
            "verified.verify(credentials.getAckSecret())",
            "!WireJson.encode(verified.toMap()).equals(WireJson.encode(batch.toMap()))",
            "credentials.getDeviceId().equals(verified.deviceId())",
            "credentials.getUserId().equals(verified.userId())",
            "credentials.getAckKeyId().equals(verified.ackKeyId())",
            "BASELINE_COMPLETE.equals(state.baselineState)",
            "verified.fromRevision() != state.cursor",
            'upsertChangeLocked(db, "relay_baseline_rows", scope, change)',
            'db.delete("relay_entities", "scope=?", new String[]{scope})',
            "INSERT INTO relay_entities(scope,entity,entity_id,deleted,row_json)",
            'evidence.put("raw_json", encrypt(rawJson))',
            "db.beginTransaction()", "db.setTransactionSuccessful()", "db.endTransaction()",
        ):
            self.assertIn(needle, body)
        entity_upsert = body.index('upsertChangeLocked(db, "relay_entities", scope, change)')
        self.assertLess(entity_upsert,
                        body.index('writeStateLocked(db, scope, verified.toRevision(), BASELINE_COMPLETE, 0);',
                                   entity_upsert))
        baseline_insert = body.index("INSERT INTO relay_entities")
        self.assertLess(baseline_insert,
                        body.index('writeStateLocked(db, scope, verified.toRevision(), BASELINE_COMPLETE, 0);',
                                   baseline_insert))
        self.assertIn('boolean deleted = "delete".equals(change.operation());', self.store)
        self.assertIn('rowJson = deleted ? "" : WireJson.encode(change.row()', self.store)
        cursor = method_text(self.store, "public boolean saveDeltaCursor")
        self.assertIn("cursor < state.cursor", cursor)
        self.assertIn("!BASELINE_COMPLETE.equals(state.baselineState) && cursor != state.cursor", cursor)

    def test_scope_copy_and_clear_do_not_touch_other_scopes_or_legacy_rows(self):
        copy = method_text(self.store, "static void copyScopeLocked")
        self.assertIn("sourceScope.equals(destinationScope)", copy)
        self.assertIn("Refusing cross-user relay credential copy", self.store)
        self.assertIn("Relay journal sequence collision during scope copy", self.store)
        self.assertNotIn("DELETE FROM", copy)
        clear = method_text(self.store, "static void clearScopeLocked")
        self.assertIn('db.delete(table, "scope=?", new String[]{scope})', clear)
        offline_clear = method_text(self.offline, "public synchronized void clearScope")
        self.assertIn('db.delete("offline_records", "scope=?", new String[]{scope})', offline_clear)
        self.assertIn("RelayStateStore.clearScopeLocked(db, scope)", offline_clear)
        self.assertNotIn("LEGACY_SCOPE", clear)

    def test_models_clone_secret_bytes_and_redact_sensitive_tostring(self):
        credential = self.store[self.store.index("public static final class CredentialRecord"):]
        self.assertIn("this.uploadSecret = uploadSecret.clone();", credential)
        self.assertIn("this.ackSecret = ackSecret.clone();", credential)
        self.assertIn("public byte[] getUploadSecret() { return uploadSecret.clone(); }", credential)
        self.assertIn("public byte[] getAckSecret() { return ackSecret.clone(); }", credential)
        self.assertIn("secrets=[redacted]", credential)
        self.assertNotIn("uploadSecret +", credential)
        journal = self.store[self.store.index("public static final class OutboundJournal"):]
        self.assertIn("this.exactSignedJson = exactSignedJson.clone();", journal)
        self.assertIn("public byte[] getExactSignedJson() { return exactSignedJson.clone(); }", journal)
        self.assertIn("signedJson=[redacted]", journal)
        self.assertIn("rowJson=[redacted]", self.store)
        self.assertIn('Arrays.asList("student", "enrollment", "payment", "billing")', self.store)

    @unittest.skip("Android SQLite/Keystore runtime behavior requires a device or emulator")
    def test_device_runtime_transactions_keystore_and_restart_recovery(self):
        pass


class AndroidCompileAndJvmTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not ANDROID_JAR.exists():
            raise unittest.SkipTest("Existing android-34.jar not found; set ANDROID_SDK_HOME")
        cls.temporary = temporary_directory("nb-android-relay-state-")
        cls.directory = cls.temporary.__enter__()
        cls.classes = cls.directory / "classes"
        cls.classes.mkdir()
        generated = cls.directory / "gen" / "com" / "namastebuddha" / "app" / "R.java"
        generated.parent.mkdir(parents=True)
        generated.write_text(
            "package com.namastebuddha.app; public final class R {"
            " public static final class drawable { public static final int ic_launcher=1; } }\n",
            encoding="utf-8",
        )
        relay_sources = [
            RELAY / name for name in (
                "RelayState.java", "RelayLimits.java", "Payloads.java", "DeltaChange.java", "RelayException.java",
                "JournalEntry.java", "WireSupport.java", "DeviceEnvelope.java", "Journal.java",
                "Acknowledgement.java", "DeviceDeltaBatch.java", "EntityPermission.java",
                "RelayCrypto.java", "WireBase64.java", "WireJson.java",
            )
        ]
        harness = cls.directory / "RelayStateModelHostTest.java"
        harness.write_text(MODEL_HARNESS, encoding="utf-8")
        sources = [STORE, ANDROID / "src/com/namastebuddha/app/RelayStateAdapter.java",
                   OFFLINE, generated, harness, OPS / "NativeCoreTest.java",
                   OPS / "AndroidSecurityHelpersTest.java", OPS / "TrustedOfflineSecurityHelpersTest.java",
                   OPS / "AndroidRelayWireTest.java", OPS / "AndroidRelayConnectivityTest.java",
                   RELAY / "RelaySyncEngineHostTest.java"]
        command = [
            tool("javac"), "-source", "8", "-target", "8", "-encoding", "UTF-8",
            "-cp", str(ANDROID_JAR), "-sourcepath", str(ANDROID / "src"),
            "-d", str(cls.classes),
        ] + [str(source) for source in relay_sources + sources]
        try:
            output = run(command, timeout=300)
            if output.strip():
                print(output.strip())
            print("PASS RelayStateStore Android API compile against android-34.jar")
        except Exception:
            cls.temporary.__exit__(None, None, None)
            raise

    @classmethod
    def tearDownClass(cls):
        cls.temporary.__exit__(None, None, None)

    def test_immutable_models_on_host_jvm(self):
        output = run([
            tool("java"), "-cp", str(self.classes) + os.pathsep + str(ANDROID_JAR),
            "com.namastebuddha.app.RelayStateModelHostTest",
        ])
        print(output.strip())
        self.assertRegex(output, r"PASS RelayStateModelHostTest: [1-9][0-9]* checks")

    def test_existing_android_jvm_helpers(self):
        for main, pattern in (
            ("com.namastebuddha.app.core.NativeCoreTest", r"PASS NativeCoreTest: [1-9][0-9]* checks"),
            ("com.namastebuddha.app.AndroidSecurityHelpersTest", r"PASS AndroidSecurityHelpersTest: [1-9][0-9]* checks"),
            ("com.namastebuddha.app.TrustedOfflineSecurityHelpersTest", r"PASS TrustedOfflineSecurityHelpersTest: [1-9][0-9]* checks"),
        ):
            output = run([tool("java"), "-cp", str(self.classes) + os.pathsep + str(ANDROID_JAR), main])
            print(output.strip())
            self.assertRegex(output, pattern)

    def test_native_relay_connectivity_on_host_jvm(self):
        output = run([
            tool("java"), "-cp", str(self.classes) + os.pathsep + str(ANDROID_JAR),
            "com.namastebuddha.app.AndroidRelayConnectivityTest",
        ])
        print(output.strip())
        self.assertRegex(output, r"PASS AndroidRelayConnectivityTest: [1-9][0-9]* checks")

    def test_relay_sync_engine_with_millisecond_clock_on_host_jvm(self):
        output = run([
            tool("java"), "-cp", str(self.classes) + os.pathsep + str(ANDROID_JAR),
            "com.namastebuddha.app.core.relay.RelaySyncEngineHostTest",
        ])
        print(output.strip())
        self.assertRegex(output, r"RELAY_SYNC_ENGINE_HOST_CHECKS=[1-9][0-9]*")

    def test_existing_android_relay_wire_jvm_suite(self):
        # Reuse the existing golden-vector tests against the real wire classes compiled
        # above. Its standalone setup globs concurrent engine/transport sources too;
        # those are outside this task and may not yet be host-compilable.
        spec = importlib.util.spec_from_file_location("android_relay_wire", OPS / "test_android_relay_wire.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        class ExistingWireTests(module.AndroidRelayWireTests):
            @classmethod
            def setUpClass(cls):
                cls.classes = AndroidCompileAndJvmTests.classes

            @classmethod
            def tearDownClass(cls):
                pass

        stream = io.StringIO()
        result = unittest.TextTestRunner(stream=stream, verbosity=2).run(
            unittest.defaultTestLoader.loadTestsFromTestCase(ExistingWireTests))
        print(stream.getvalue().strip())
        self.assertEqual(7, result.testsRun)
        self.assertTrue(result.wasSuccessful(), stream.getvalue())
        print("PASS existing AndroidRelayWireTest golden vectors (7 tests)")


MODEL_HARNESS = r'''package com.namastebuddha.app;

import com.namastebuddha.app.core.relay.DeviceEnvelope;
import com.namastebuddha.app.core.relay.EntityPermission;
import com.namastebuddha.app.core.relay.Journal;
import com.namastebuddha.app.core.relay.JournalEntry;
import com.namastebuddha.app.core.relay.RelayLimits;
import com.namastebuddha.app.core.relay.WireBase64;
import com.namastebuddha.app.core.relay.WireJson;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

public final class RelayStateModelHostTest {
    private static int checks;
    public static void main(String[] args) {
        testCredentials();
        testJournal();
        testEntities();
        System.out.println("PASS RelayStateModelHostTest: " + checks + " checks");
    }
    private static void testCredentials() {
        byte[] upload = new byte[32];
        byte[] ack = new byte[32];
        for (int i = 0; i < 32; i++) { upload[i] = (byte) i; ack[i] = (byte) (i + 32); }
        DeviceEnvelope envelope = envelope(upload);
        String raw = WireJson.encode(envelope.toMap());
        RelayStateStore.CredentialRecord record = new RelayStateStore.CredentialRecord(
                "device-1", "user-1", "key-1", 100, 200, upload, "ack-1", 100, 200, ack, raw);
        upload[0] = 99;
        ack[0] = 99;
        check(record.getUploadSecret()[0] == 0, "credential constructor clones upload secret");
        check(record.getAckSecret()[0] == 32, "credential constructor clones ACK secret");
        byte[] first = record.getUploadSecret();
        first[0] = 88;
        check(record.getUploadSecret()[0] == 0, "credential getter clones upload secret");
        byte[] second = record.getAckSecret();
        second[0] = 88;
        check(record.getAckSecret()[0] == 32, "credential getter clones ACK secret");
        String text = record.toString();
        check(!text.contains(WireBase64.encode(record.getUploadSecret())), "toString redacts upload secret");
        check(!text.contains(WireBase64.encode(record.getAckSecret())), "toString redacts ACK secret");
        check(!text.contains(raw), "toString redacts envelope");
    }
    private static void testJournal() {
        byte[] secret = new byte[32];
        for (int i = 0; i < secret.length; i++) secret[i] = (byte) i;
        DeviceEnvelope envelope = envelope(secret);
        Map<String, Object> payload = new LinkedHashMap<String, Object>();
        payload.put("student_id", 1L);
        payload.put("amount", "10.00");
        payload.put("date", "2026-11-17");
        payload.put("method", "Cash");
        JournalEntry entry = new JournalEntry("entry-1", "payment", "create", payload, "idem-1", null);
        Journal journal = new Journal(envelope, "journal-1", 1L, "2027-01-15T07:59:59Z",
                Collections.singletonList(entry)).sign(secret);
        Map<String, Object> wrapper = new LinkedHashMap<String, Object>();
        wrapper.put("schema_version", 1);
        wrapper.put("envelope", envelope.toMap());
        wrapper.put("journal", journal.toMap());
        byte[] raw = WireJson.encodeBytes(wrapper, RelayLimits.MAX_ENVELOPE_BYTES);
        RelayStateStore.OutboundJournal outbound = new RelayStateStore.OutboundJournal(
                "journal-1", 1L, "2027-01-15T07:59:59Z", raw, "pending", 0, 0L, "", 0L);
        raw[0] = 'x';
        check(outbound.getExactSignedJson()[0] == '{', "journal constructor clones exact bytes");
        byte[] copy = outbound.getExactSignedJson();
        copy[0] = 'x';
        check(outbound.getExactSignedJson()[0] == '{', "journal getter clones exact bytes");
        check(!outbound.toString().contains("signedJson=" + WireJson.encode(wrapper)), "journal toString redacts bytes");
        rejects(new Task() { public void run() {
            new RelayStateStore.OutboundJournal("journal-1", 1L, "2027-01-15T07:59:59Z",
                    outbound.getExactSignedJson(), "unknown", 0, 0L, "", 0L);
        }}, "invalid journal state");
    }
    private static void testEntities() {
        RelayStateStore.EntityRecord row = new RelayStateStore.EntityRecord(
                "student", 1L, false, "{\"id\":1,\"name\":\"Private Student\"}");
        Object parsed = WireJson.parse(row.getRowJson());
        check(parsed instanceof Map && "Private Student".equals(((Map<?, ?>) parsed).get("name")),
                "entity row is retained");
        check(!row.toString().contains("Private Student"), "entity toString redacts row");
        RelayStateStore.EntityRecord tombstone = new RelayStateStore.EntityRecord("payment", 2L, true, "");
        check(tombstone.isDeleted() && tombstone.getRowJson().isEmpty(), "tombstone has no row body");
        rejects(new Task() { public void run() {
            new RelayStateStore.EntityRecord("users", 1L, false, "{\"id\":1}");
        }}, "unknown entity");
        rejects(new Task() { public void run() {
            new RelayStateStore.EntityRecord("student", 2L, false, "{\"id\":1}");
        }}, "row ID mismatch");
        rejects(new Task() { public void run() {
            new RelayStateStore.EntityRecord("student", 1L, true, "{\"id\":1}");
        }}, "tombstone with row body");
    }
    private static DeviceEnvelope envelope(byte[] secret) {
        List<EntityPermission> permissions = new ArrayList<EntityPermission>();
        permissions.add(new EntityPermission("student", "create"));
        return new DeviceEnvelope("device-1", "user-1", 100L, 200L, "key-1", permissions,
                false, 0L).sign(secret);
    }
    private static void check(boolean value, String label) {
        if (!value) throw new AssertionError(label);
        checks++;
    }
    private static void rejects(Task task, String label) {
        try { task.run(); } catch (IllegalArgumentException expected) { checks++; return; }
        throw new AssertionError("Expected rejection: " + label);
    }
    private interface Task { void run(); }
}
'''


if __name__ == "__main__":
    unittest.main(verbosity=2)
