package com.namastebuddha.app;

import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;

import com.namastebuddha.app.core.QueuedMutation;
import com.namastebuddha.app.core.relay.Acknowledgement;
import com.namastebuddha.app.core.relay.DeviceDeltaBatch;
import com.namastebuddha.app.core.relay.DeviceEnvelope;
import com.namastebuddha.app.core.relay.DeltaChange;
import com.namastebuddha.app.core.relay.Journal;
import com.namastebuddha.app.core.relay.JournalEntry;
import com.namastebuddha.app.core.relay.RelayLimits;
import com.namastebuddha.app.core.relay.WireBase64;
import com.namastebuddha.app.core.relay.WireJson;

import java.math.BigInteger;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.HashSet;

/**
 * Durable, encrypted relay facade over the existing WAL-backed OfflineStore database.
 * Every key and query is fenced by the verified v1 token scope; legacy rows are never read.
 */
public final class RelayStateStore {
    public static final String BASELINE_NONE = "none";
    public static final String BASELINE_STAGING = "staging";
    public static final String BASELINE_COMPLETE = "complete";
    public static final String BASELINE_READY = "ready";

    private static final String JOURNAL_PENDING = "pending";
    private static final String JOURNAL_UPLOADED = "uploaded";
    private static final Set<String> TERMINAL_STATUSES = Collections.unmodifiableSet(new HashSet<String>(
            Arrays.asList("applied", "duplicate", "conflict", "quarantined", "rejected")));
    private static final Set<String> JOURNAL_STATES = Collections.unmodifiableSet(new HashSet<String>(
            Arrays.asList(JOURNAL_PENDING, JOURNAL_UPLOADED, "applied", "duplicate", "conflict",
                    "quarantined", "rejected")));
    private static final Set<String> BASELINE_STATES = Collections.unmodifiableSet(new HashSet<String>(
            Arrays.asList(BASELINE_NONE, BASELINE_STAGING, BASELINE_COMPLETE, BASELINE_READY)));
    private static final Set<String> ENTITIES = Collections.unmodifiableSet(new HashSet<String>(
            Arrays.asList("student", "enrollment", "payment", "billing")));
    private static final String[] RELAY_TABLES = {
            "relay_credentials", "relay_journals", "relay_acknowledgements", "relay_batches",
            "relay_state", "relay_entities", "relay_baseline_rows"
    };

    private static RelayStateStore instance;
    private final OfflineStore offline;

    private RelayStateStore(Context context) {
        offline = OfflineStore.get(context.getApplicationContext());
    }

    public static synchronized RelayStateStore get(Context context) {
        if (instance == null) instance = new RelayStateStore(context);
        return instance;
    }

    /** Called by OfflineStore inside its create/upgrade transaction. */
    static void createSchema(SQLiteDatabase db) {
        db.execSQL("CREATE TABLE IF NOT EXISTS relay_credentials ("
                + "scope TEXT NOT NULL PRIMARY KEY, payload TEXT NOT NULL)");
        db.execSQL("CREATE TABLE IF NOT EXISTS relay_journals ("
                + "scope TEXT NOT NULL, journal_id TEXT NOT NULL, sequence INTEGER NOT NULL, "
                + "created_at TEXT NOT NULL, signed_json TEXT NOT NULL, state TEXT NOT NULL, "
                + "attempts INTEGER NOT NULL DEFAULT 0, next_attempt INTEGER NOT NULL DEFAULT 0, "
                + "last_code TEXT NOT NULL DEFAULT '', uploaded_at INTEGER NOT NULL DEFAULT 0, "
                + "completed_at INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(scope,journal_id), "
                + "UNIQUE(scope,sequence), CHECK(sequence > 0), "
                + "CHECK(state IN ('pending','uploaded','applied','duplicate','conflict','quarantined','rejected')))");
        db.execSQL("CREATE INDEX IF NOT EXISTS relay_journals_scope_state_time "
                + "ON relay_journals(scope,state,next_attempt,sequence)");
        db.execSQL("CREATE TABLE IF NOT EXISTS relay_acknowledgements ("
                + "scope TEXT NOT NULL, journal_id TEXT NOT NULL, ack_hash TEXT NOT NULL, "
                + "raw_json TEXT NOT NULL, received_at INTEGER NOT NULL, "
                + "PRIMARY KEY(scope,journal_id,ack_hash))");
        db.execSQL("CREATE INDEX IF NOT EXISTS relay_acknowledgements_scope_journal "
                + "ON relay_acknowledgements(scope,journal_id)");
        db.execSQL("CREATE TABLE IF NOT EXISTS relay_batches ("
                + "scope TEXT NOT NULL, batch_id TEXT NOT NULL, raw_json TEXT NOT NULL, "
                + "applied_at INTEGER NOT NULL, PRIMARY KEY(scope,batch_id))");
        db.execSQL("CREATE TABLE IF NOT EXISTS relay_state ("
                + "scope TEXT NOT NULL PRIMARY KEY, delta_cursor INTEGER NOT NULL DEFAULT 0, "
                + "baseline_state TEXT NOT NULL DEFAULT 'none', baseline_target INTEGER NOT NULL DEFAULT 0, "
                + "CHECK(delta_cursor >= 0), CHECK(baseline_target >= 0), "
                + "CHECK(baseline_state IN ('none','staging','complete')))");
        db.execSQL("CREATE TABLE IF NOT EXISTS relay_entities ("
                + "scope TEXT NOT NULL, entity TEXT NOT NULL, entity_id INTEGER NOT NULL, "
                + "deleted INTEGER NOT NULL DEFAULT 0, row_json TEXT NOT NULL, "
                + "PRIMARY KEY(scope,entity,entity_id), CHECK(entity_id > 0), "
                + "CHECK(entity IN ('student','enrollment','payment','billing')))");
        db.execSQL("CREATE INDEX IF NOT EXISTS relay_entities_scope_entity "
                + "ON relay_entities(scope,entity,entity_id)");
        db.execSQL("CREATE TABLE IF NOT EXISTS relay_baseline_rows ("
                + "scope TEXT NOT NULL, entity TEXT NOT NULL, entity_id INTEGER NOT NULL, "
                + "deleted INTEGER NOT NULL DEFAULT 0, row_json TEXT NOT NULL, "
                + "PRIMARY KEY(scope,entity,entity_id), CHECK(entity_id > 0), "
                + "CHECK(entity IN ('student','enrollment','payment','billing')))");
    }

    public CredentialRecord loadCredentials(String scope) {
        if (!validScope(scope)) return null;
        synchronized (offline) {
            return loadCredentialsLocked(offline.getReadableDatabase(), scope);
        }
    }

    public void saveCredentials(String scope, CredentialRecord credentials) {
        if (!validScope(scope) || credentials == null) return;
        synchronized (offline) {
            validateCredentials(credentials);
            SQLiteDatabase db = offline.getWritableDatabase();
            db.beginTransaction();
            try {
                ContentValues values = new ContentValues();
                values.put("scope", scope);
                values.put("payload", encrypt(WireJson.encode(credentialMap(credentials), 64 * 1024)));
                db.insertWithOnConflict("relay_credentials", null, values, SQLiteDatabase.CONFLICT_REPLACE);
                if (!credentialsEqual(credentials, loadCredentialsLocked(db, scope))) {
                    throw new IllegalStateException("Relay credential verification failed");
                }
                db.setTransactionSuccessful();
            } finally {
                db.endTransaction();
            }
        }
    }

    public void clearCredentials(String scope) {
        if (!validScope(scope)) return;
        synchronized (offline) {
            offline.getWritableDatabase().delete("relay_credentials", "scope=?", new String[]{scope});
        }
    }

    /** Allocates under the same monitor and write transaction used by journal persistence. */
    public long nextJournalSequence(String scope) {
        if (!validScope(scope)) return 0L;
        synchronized (offline) {
            SQLiteDatabase db = offline.getWritableDatabase();
            db.beginTransaction();
            try {
                Cursor cursor = db.rawQuery("SELECT COALESCE(MAX(sequence),0) FROM relay_journals WHERE scope=?",
                        new String[]{scope});
                long next;
                try {
                    if (!cursor.moveToFirst()) throw new IllegalStateException("Could not read relay sequence");
                    next = cursor.getLong(0);
                } finally { cursor.close(); }
                if (next >= RelayLimits.MAX_SEQUENCE) throw new IllegalStateException("Relay sequence exhausted");
                next++;
                db.setTransactionSuccessful();
                return next;
            } finally { db.endTransaction(); }
        }
    }

    public List<OutboundJournal> pendingJournals(String scope) {
        if (!validScope(scope)) return Collections.emptyList();
        synchronized (offline) {
            Cursor cursor = offline.getReadableDatabase().query("relay_journals", null,
                    "scope=? AND state IN ('pending','uploaded')", new String[]{scope}, null, null,
                    "sequence ASC,created_at ASC,journal_id ASC");
            List<OutboundJournal> result = new ArrayList<OutboundJournal>();
            try {
                while (cursor.moveToNext()) result.add(readJournal(cursor));
            } finally {
                cursor.close();
            }
            return Collections.unmodifiableList(result);
        }
    }

    public OutboundJournal getJournal(String scope, String journalId) {
        if (!validScope(scope) || !validIdentifier(journalId)) return null;
        synchronized (offline) {
            return getJournalLocked(offline.getReadableDatabase(), scope, journalId);
        }
    }

    /** Persists the exact signed bytes, and verifies their read-back, before any network call. */
    public boolean putJournal(String scope, OutboundJournal journal) {
        if (!validScope(scope) || journal == null) return false;
        try {
            parseSignedJournalBytes(journal.getExactSignedJson());
        } catch (IllegalArgumentException exc) {
            return false;
        }
        synchronized (offline) {
            CredentialRecord credentials = loadCredentialsLocked(offline.getReadableDatabase(), scope);
            if (credentials == null) return false;
            try {
                verifyJournalSignature(credentials, journal.getExactSignedJson());
            } catch (IllegalArgumentException exc) {
                return false;
            }
            SQLiteDatabase db = offline.getWritableDatabase();
            db.beginTransaction();
            try {
                Cursor existing = db.query("relay_journals", new String[]{"signed_json"},
                        "scope=? AND journal_id=?", new String[]{scope, journal.getJournalId()},
                        null, null, null, "1");
                try {
                    if (existing.moveToFirst()) {
                        byte[] prior = decryptBytes(existing.getString(0));
                        db.setTransactionSuccessful();
                        return Arrays.equals(prior, journal.getExactSignedJson());
                    }
                } finally {
                    existing.close();
                }
                Cursor sequence = db.query("relay_journals", new String[]{"journal_id"},
                        "scope=? AND sequence=? AND journal_id<>?",
                        new String[]{scope, Long.toString(journal.getSequence()), journal.getJournalId()},
                        null, null, null, "1");
                try {
                    if (sequence.moveToFirst()) return false;
                } finally {
                    sequence.close();
                }
                ContentValues values = new ContentValues();
                values.put("scope", scope);
                values.put("journal_id", journal.getJournalId());
                values.put("sequence", journal.getSequence());
                values.put("created_at", journal.getCreatedAt());
                values.put("signed_json", encryptBytes(journal.getExactSignedJson()));
                values.put("state", journal.getState());
                values.put("attempts", journal.getAttempts());
                values.put("next_attempt", journal.getNextAttempt());
                values.put("last_code", journal.getLastCode());
                values.put("uploaded_at", journal.getUploadedAt());
                values.put("completed_at", 0);
                if (db.insertWithOnConflict("relay_journals", null, values, SQLiteDatabase.CONFLICT_REPLACE) < 0) {
                    throw new IllegalStateException("Could not persist relay journal");
                }
                OutboundJournal saved = getJournalLocked(db, scope, journal.getJournalId());
                if (saved == null || !Arrays.equals(saved.getExactSignedJson(), journal.getExactSignedJson())) {
                    throw new IllegalStateException("Relay journal verification failed");
                }
                db.setTransactionSuccessful();
                return true;
            } finally {
                db.endTransaction();
            }
        }
    }

    public boolean markJournalUploaded(String scope, String journalId, long uploadedAt) {
        if (!validScope(scope) || !validIdentifier(journalId) || uploadedAt < 0) return false;
        synchronized (offline) {
            ContentValues values = new ContentValues();
            values.put("state", JOURNAL_UPLOADED);
            values.put("uploaded_at", uploadedAt);
            return offline.getWritableDatabase().update("relay_journals", values,
                    "scope=? AND journal_id=? AND state NOT IN ('applied','duplicate','conflict','quarantined','rejected')",
                    new String[]{scope, journalId}) > 0;
        }
    }

    public boolean completeJournal(String scope, String journalId, String terminalStatus, long completedAt) {
        if (!validScope(scope) || !validIdentifier(journalId) || !TERMINAL_STATUSES.contains(terminalStatus)
                || completedAt < 0) return false;
        synchronized (offline) {
            ContentValues values = new ContentValues();
            values.put("state", terminalStatus);
            values.put("completed_at", completedAt);
            return offline.getWritableDatabase().update("relay_journals", values,
                    "scope=? AND journal_id=? AND state NOT IN ('applied','duplicate','conflict','quarantined','rejected')",
                    new String[]{scope, journalId}) > 0;
        }
    }

    public boolean markJournalFailure(String scope, String journalId, int attempts, long nextAttempt,
                                      String safeCode) {
        if (!validScope(scope) || !validIdentifier(journalId) || attempts < 0 || attempts > 1_000_000
                || nextAttempt < 0 || !validSafeCode(safeCode)) return false;
        synchronized (offline) {
            ContentValues values = new ContentValues();
            values.put("state", JOURNAL_PENDING);
            values.put("attempts", attempts);
            values.put("next_attempt", nextAttempt);
            values.put("last_code", safeCode);
            return offline.getWritableDatabase().update("relay_journals", values,
                    "scope=? AND journal_id=? AND state NOT IN ('applied','duplicate','conflict','quarantined','rejected')",
                    new String[]{scope, journalId}) > 0;
        }
    }

    public boolean saveAcknowledgement(String scope, String journalId, String rawJson, long receivedAt) {
        if (!validScope(scope) || !validIdentifier(journalId) || rawJson == null || receivedAt < 0) return false;
        final Acknowledgement acknowledgement;
        try {
            acknowledgement = Acknowledgement.fromMap(rawJson);
        } catch (IllegalArgumentException exc) {
            return false;
        }
        synchronized (offline) {
            SQLiteDatabase db = offline.getWritableDatabase();
            db.beginTransaction();
            try {
                boolean saved = saveAcknowledgementLocked(db, scope, journalId, acknowledgement, rawJson, receivedAt);
                db.setTransactionSuccessful();
                return saved;
            } catch (IllegalArgumentException exc) {
                return false;
            } finally {
                db.endTransaction();
            }
        }
    }

    public boolean saveJournalReceipt(String scope, String journalId, byte[] rawJson, long receivedAt) {
        if (!validScope(scope) || !validIdentifier(journalId) || rawJson == null || receivedAt < 0) return false;
        try {
            Object parsed = WireJson.parse(rawJson, RelayLimits.MAX_MESSAGE_BYTES);
            if (!Arrays.equals(rawJson, WireJson.encodeBytes(parsed, RelayLimits.MAX_MESSAGE_BYTES))
                    || !(parsed instanceof Map)) return false;
            Map<?, ?> receipt = (Map<?, ?>) parsed;
            Set<String> fields = new HashSet<String>(Arrays.asList(
                    "schema_version", "device_id", "journal_id", "sequence", "acknowledgements"));
            if (!receipt.keySet().equals(fields)
                    || asLong(receipt.get("schema_version"), "schema_version") != RelayLimits.SCHEMA_VERSION
                    || !journalId.equals(receipt.get("journal_id"))
                    || !(receipt.get("acknowledgements") instanceof List)) return false;
            List<?> values = (List<?>) receipt.get("acknowledgements");
            String canonical = new String(rawJson, StandardCharsets.UTF_8);
            synchronized (offline) {
                CredentialRecord credentials = loadCredentialsLocked(offline.getReadableDatabase(), scope);
                OutboundJournal outbound = getJournalLocked(offline.getReadableDatabase(), scope, journalId);
                if (credentials == null || outbound == null
                        || !credentials.getDeviceId().equals(receipt.get("device_id"))
                        || outbound.getSequence() != asLong(receipt.get("sequence"), "sequence")) return false;
                Journal journal = parseSignedJournalBytes(outbound.getExactSignedJson());
                if (values.size() != journal.entries().size()) return false;
                List<Acknowledgement> acknowledgements = new ArrayList<Acknowledgement>();
                for (int i = 0; i < values.size(); i++) {
                    Acknowledgement acknowledgement = Acknowledgement.fromMap(values.get(i));
                    acknowledgement.verify(credentials.getAckSecret());
                    JournalEntry entry = journal.entries().get(i);
                    long timestamp = java.time.Instant.parse(acknowledgement.timestamp()).getEpochSecond();
                    if (!credentials.getDeviceId().equals(acknowledgement.deviceId())
                            || !journalId.equals(acknowledgement.journalId())
                            || acknowledgement.sequence() != journal.sequence()
                            || !entry.entryId().equals(acknowledgement.entryId())
                            || !entry.requestId().equals(acknowledgement.requestId())
                            || !credentials.getAckKeyId().equals(acknowledgement.ackKeyId())
                            || timestamp >= credentials.getAckExpiresAt()
                            || timestamp > System.currentTimeMillis() / 1000L + 300) return false;
                    acknowledgements.add(acknowledgement);
                }
                SQLiteDatabase db = offline.getWritableDatabase();
                db.beginTransaction();
                try {
                    for (Acknowledgement acknowledgement : acknowledgements) {
                        if (!saveAcknowledgementLocked(db, scope, journalId, acknowledgement,
                                WireJson.encode(acknowledgement.toMap()), receivedAt)) return false;
                    }
                    db.setTransactionSuccessful();
                    return true;
                } finally {
                    db.endTransaction();
                }
            }
        } catch (IllegalArgumentException exc) {
            return false;
        } catch (java.time.DateTimeException exc) {
            return false;
        }
    }

    /** Receipt evidence, journal completion and per-entry queue outcomes share one transaction. */
    public boolean completeJournalWithQueue(String scope, String journalId, byte[] rawJson,
                                            String terminalStatus, long receivedAt, EncryptedMutationQueue queue) {
        if (!validScope(scope) || !validIdentifier(journalId) || rawJson == null || receivedAt < 0
                || !TERMINAL_STATUSES.contains(terminalStatus) || queue == null || !scope.equals(queue.scope())) return false;
        try {
            Object parsed = WireJson.parse(rawJson, RelayLimits.MAX_MESSAGE_BYTES);
            if (!Arrays.equals(rawJson, WireJson.encodeBytes(parsed, RelayLimits.MAX_MESSAGE_BYTES))) return false;
            if (!(parsed instanceof Map)) return false;
            @SuppressWarnings("unchecked") Map<String, Object> receipt = (Map<String, Object>) parsed;
            if (!receipt.keySet().equals(new HashSet<String>(Arrays.asList("schema_version", "device_id",
                    "journal_id", "sequence", "acknowledgements")))) return false;
            synchronized (offline) {
                SQLiteDatabase db = offline.getWritableDatabase();
                db.beginTransaction();
                try {
                    CredentialRecord credentials = loadCredentialsLocked(db, scope);
                    OutboundJournal outbound = getJournalLocked(db, scope, journalId);
                    if (credentials == null || outbound == null
                            || !credentials.getDeviceId().equals(receipt.get("device_id"))
                            || !journalId.equals(receipt.get("journal_id"))
                            || outbound.getSequence() != asLong(receipt.get("sequence"), "sequence")) return false;
                    Journal journal = parseSignedJournalBytes(outbound.getExactSignedJson());
                    if (!(receipt.get("acknowledgements") instanceof List)) return false;
                    List<?> values = (List<?>) receipt.get("acknowledgements");
                    if (values.size() != journal.entries().size()) return false;
                    Map<String, QueuedMutation.Status> outcomes = new java.util.LinkedHashMap<String, QueuedMutation.Status>();
                    List<Acknowledgement> acknowledgements = new ArrayList<Acknowledgement>();
                    boolean allSuccess = true;
                    for (int i = 0; i < values.size(); i++) {
                        Acknowledgement ack = Acknowledgement.fromMap(values.get(i)).verify(credentials.getAckSecret());
                        JournalEntry entry = journal.entries().get(i);
                        long timestamp = java.time.Instant.parse(ack.timestamp()).getEpochSecond();
                        if (!credentials.getDeviceId().equals(ack.deviceId()) || !journalId.equals(ack.journalId())
                                || ack.sequence() != journal.sequence() || !entry.entryId().equals(ack.entryId())
                                || !entry.requestId().equals(ack.requestId()) || !credentials.getAckKeyId().equals(ack.ackKeyId())
                                || timestamp >= credentials.getAckExpiresAt()
                                || timestamp > System.currentTimeMillis() / 1000L + 300) return false;
                        QueuedMutation.Status status;
                        if ("applied".equals(ack.status()) || "duplicate".equals(ack.status())) status = QueuedMutation.Status.PENDING;
                        else if ("conflict".equals(ack.status()) || "quarantined".equals(ack.status())
                                || "rejected".equals(ack.status())) status = QueuedMutation.Status.BLOCKED;
                        else return false;
                        allSuccess &= status == QueuedMutation.Status.PENDING;
                        outcomes.put(entry.idempotencyKey(), status);
                        acknowledgements.add(ack);
                    }
                    String expectedTerminal = allSuccess ? "applied" : terminalStatus(acknowledgements);
                    if (!expectedTerminal.equals(terminalStatus)) return false;
                    for (Acknowledgement ack : acknowledgements) {
                        if (!saveAcknowledgementLocked(db, scope, journalId, ack, WireJson.encode(ack.toMap()), receivedAt)) return false;
                    }
                    queue.applyRelayAcknowledgement(db, outcomes);
                    ContentValues valuesToSave = new ContentValues();
                    valuesToSave.put("state", expectedTerminal);
                    valuesToSave.put("completed_at", receivedAt);
                    if (db.update("relay_journals", valuesToSave, "scope=? AND journal_id=?",
                            new String[]{scope, journalId}) != 1) return false;
                    db.setTransactionSuccessful();
                    return true;
                } finally { db.endTransaction(); }
            }
        } catch (IllegalArgumentException exc) { return false; }
        catch (java.time.DateTimeException exc) { return false; }
    }

    private static String terminalStatus(List<Acknowledgement> acknowledgements) {
        String failure = null;
        for (Acknowledgement ack : acknowledgements) {
            if (!"applied".equals(ack.status()) && !"duplicate".equals(ack.status())) {
                if (failure == null || statusPriority(ack.status()) > statusPriority(failure)) failure = ack.status();
            }
        }
        return failure == null ? "applied" : failure;
    }

    private static int statusPriority(String status) {
        if ("conflict".equals(status)) return 5;
        if ("quarantined".equals(status)) return 4;
        return 3;
    }

    private void projectChangeLocked(SQLiteDatabase db, String scope, DeltaChange change) {
        String path = OfflineStore.collectionPath(change.entity()) + "/" + change.entityId();
        offline.invalidateRelayCachesLocked(db, scope, change.entity());
        if ("delete".equals(change.operation())) offline.deleteCacheLocked(db, scope, path);
        else offline.putCacheLocked(db, scope, path, WireJson.encode(change.row()), System.currentTimeMillis());
    }

    private static boolean saveAcknowledgementLocked(SQLiteDatabase db, String scope, String journalId,
                                                     Acknowledgement acknowledgement, String rawJson,
                                                     long receivedAt) {
        CredentialRecord credentials = loadCredentialsLocked(db, scope);
        if (credentials == null || !journalId.equals(acknowledgement.journalId())
                || !credentials.getDeviceId().equals(acknowledgement.deviceId())
                || !credentials.getAckKeyId().equals(acknowledgement.ackKeyId())) return false;
        try {
            acknowledgement.verify(credentials.getAckSecret());
        } catch (IllegalArgumentException exc) {
            return false;
        }
        Cursor journal = db.query("relay_journals", new String[]{"sequence"},
                "scope=? AND journal_id=?", new String[]{scope, journalId}, null, null, null, "1");
        try {
            if (!journal.moveToFirst() || journal.getLong(0) != acknowledgement.sequence()) return false;
        } finally {
            journal.close();
        }
        String ackHash = sha256(WireJson.encodeBytes(acknowledgement.toMap(), RelayLimits.MAX_ENVELOPE_BYTES));
        ContentValues values = new ContentValues();
        values.put("scope", scope);
        values.put("journal_id", journalId);
        values.put("ack_hash", ackHash);
        values.put("raw_json", encrypt(rawJson));
        values.put("received_at", receivedAt);
        db.insertWithOnConflict("relay_acknowledgements", null, values, SQLiteDatabase.CONFLICT_IGNORE);
        Cursor saved = db.query("relay_acknowledgements", new String[]{"raw_json"},
                "scope=? AND journal_id=? AND ack_hash=?", new String[]{scope, journalId, ackHash},
                null, null, null, "1");
        try {
            if (!saved.moveToFirst()) throw new IllegalStateException("Relay acknowledgement verification failed");
            Acknowledgement stored = Acknowledgement.fromMap(decrypt(saved.getString(0)));
            if (!WireJson.encode(stored.toMap()).equals(WireJson.encode(acknowledgement.toMap()))) {
                throw new IllegalStateException("Relay acknowledgement verification failed");
            }
        } finally {
            saved.close();
        }
        return true;
    }

    public boolean hasAcknowledgement(String scope, String journalId) {
        if (!validScope(scope) || !validIdentifier(journalId)) return false;
        synchronized (offline) {
            Cursor cursor = offline.getReadableDatabase().query("relay_acknowledgements",
                    new String[]{"ack_hash"}, "scope=? AND journal_id=?", new String[]{scope, journalId},
                    null, null, null, "1");
            try {
                return cursor.moveToFirst();
            } finally {
                cursor.close();
            }
        }
    }

    public List<String> acknowledgementJournalIds(String scope) {
        if (!validScope(scope)) return Collections.emptyList();
        synchronized (offline) {
            Cursor cursor = offline.getReadableDatabase().query("relay_acknowledgements",
                    new String[]{"journal_id"}, "scope=?", new String[]{scope}, "journal_id", null,
                    "journal_id ASC", null);
            List<String> result = new ArrayList<String>();
            try {
                while (cursor.moveToNext()) result.add(cursor.getString(0));
            } finally {
                cursor.close();
            }
            return Collections.unmodifiableList(result);
        }
    }

    public long deltaCursor(String scope) {
        if (!validScope(scope)) return 0;
        synchronized (offline) {
            return readStateLocked(offline.getReadableDatabase(), scope).cursor;
        }
    }

    public boolean saveDeltaCursor(String scope, long cursor) {
        if (!validScope(scope) || cursor < 0 || cursor > RelayLimits.MAX_DATABASE_ID) return false;
        synchronized (offline) {
            SQLiteDatabase db = offline.getWritableDatabase();
            db.beginTransaction();
            try {
                RelayState state = readStateLocked(db, scope);
                if (cursor < state.cursor) return false;
                if (!BASELINE_COMPLETE.equals(state.baselineState) && cursor != state.cursor) return false;
                writeStateLocked(db, scope, cursor, state.baselineState, state.baselineTarget);
                db.setTransactionSuccessful();
                return true;
            } finally {
                db.endTransaction();
            }
        }
    }

    public String baselineState(String scope) {
        if (!validScope(scope)) return BASELINE_NONE;
        synchronized (offline) {
            return readStateLocked(offline.getReadableDatabase(), scope).baselineState;
        }
    }

    public boolean saveBaselineState(String scope, String state) {
        if (!validScope(scope) || !BASELINE_STATES.contains(state)) return false;
        String normalized = BASELINE_READY.equals(state) ? BASELINE_COMPLETE : state;
        synchronized (offline) {
            SQLiteDatabase db = offline.getWritableDatabase();
            db.beginTransaction();
            try {
                RelayState current = readStateLocked(db, scope);
                if (BASELINE_STAGING.equals(current.baselineState) && BASELINE_COMPLETE.equals(normalized)) return false;
                long target = BASELINE_NONE.equals(normalized) ? 0 : current.baselineTarget;
                if (BASELINE_NONE.equals(normalized)) {
                    db.delete("relay_baseline_rows", "scope=?", new String[]{scope});
                }
                writeStateLocked(db, scope, current.cursor, normalized, target);
                db.setTransactionSuccessful();
                return true;
            } finally {
                db.endTransaction();
            }
        }
    }

    /**
     * Verifies the signed bytes and device/user/key binding, then applies the whole batch in one
     * transaction. Incomplete baselines touch only the staging table; current rows change only on
     * the completing page. Ordered deltas require an exact cursor match and a completed baseline.
     */
    public boolean applyBatch(String scope, DeviceDeltaBatch batch, String rawJson) {
        if (!validScope(scope) || batch == null || rawJson == null) return false;
        synchronized (offline) {
            try {
                CredentialRecord credentials = loadCredentialsLocked(offline.getReadableDatabase(), scope);
                if (credentials == null) return false;
                DeviceDeltaBatch verified = DeviceDeltaBatch.fromMap(WireJson.parse(rawJson));
                verified.verify(credentials.getAckSecret());
                if (verified.baseline() && verified.schemaVersion() == RelayLimits.DELTA_SCHEMA_VERSION) return false;
                if (!credentials.getDeviceId().equals(verified.deviceId())
                        || !credentials.getUserId().equals(verified.userId())
                        || !credentials.getAckKeyId().equals(verified.ackKeyId())
                        || credentials.getAckIssuedAt() != verified.issuedAt()
                        || credentials.getAckExpiresAt() != verified.expiresAt()
                        || !WireJson.encode(verified.toMap()).equals(WireJson.encode(batch.toMap()))) return false;

                SQLiteDatabase db = offline.getWritableDatabase();
                db.beginTransaction();
                try {
                    String batchId = verified.contentId();
                    Cursor prior = db.query("relay_batches", new String[]{"raw_json"},
                            "scope=? AND batch_id=?", new String[]{scope, batchId}, null, null, null, "1");
                    try {
                        if (prior.moveToFirst()) {
                            DeviceDeltaBatch old = DeviceDeltaBatch.fromMap(WireJson.parse(decrypt(prior.getString(0))));
                            db.setTransactionSuccessful();
                            return WireJson.encode(old.toMap()).equals(WireJson.encode(verified.toMap()));
                        }
                    } finally {
                        prior.close();
                    }

                    RelayState state = readStateLocked(db, scope);
                    if (verified.baseline()) {
                        if (verified.toRevision() < state.cursor) return false;
                        if (BASELINE_STAGING.equals(state.baselineState)) {
                            if (verified.toRevision() != state.baselineTarget) return false;
                        } else {
                            db.delete("relay_baseline_rows", "scope=?", new String[]{scope});
                        }
                        for (DeltaChange change : verified.changes()) {
                            upsertChangeLocked(db, "relay_baseline_rows", scope, change);
                        }
                        if (verified.baselineComplete()) {
                            db.delete("relay_entities", "scope=?", new String[]{scope});
                            db.execSQL("INSERT INTO relay_entities(scope,entity,entity_id,deleted,row_json) "
                                    + "SELECT scope,entity,entity_id,deleted,row_json FROM relay_baseline_rows WHERE scope=?",
                                    new Object[]{scope});
                            db.delete("relay_baseline_rows", "scope=?", new String[]{scope});
                            for (String entity : ENTITIES) offline.invalidateRelayCachesLocked(db, scope, entity);
                            Cursor projected = db.query("relay_entities", new String[]{"entity", "entity_id", "row_json"},
                                    "scope=? AND deleted=0", new String[]{scope}, null, null, "entity ASC,entity_id ASC");
                            try {
                                while (projected.moveToNext()) offline.putCacheLocked(db, scope,
                                        OfflineStore.collectionPath(projected.getString(0)) + "/" + projected.getLong(1),
                                        projected.getString(2), System.currentTimeMillis());
                            } finally { projected.close(); }
                            writeStateLocked(db, scope, verified.toRevision(), BASELINE_COMPLETE, 0);
                        } else {
                            writeStateLocked(db, scope, state.cursor, BASELINE_STAGING, verified.toRevision());
                        }
                    } else {
                        if (!BASELINE_COMPLETE.equals(state.baselineState)
                                || verified.fromRevision() != state.cursor) return false;
                        for (DeltaChange change : verified.changes()) {
                            upsertChangeLocked(db, "relay_entities", scope, change);
                            projectChangeLocked(db, scope, change);
                        }
                        writeStateLocked(db, scope, verified.toRevision(), BASELINE_COMPLETE, 0);
                    }

                    ContentValues evidence = new ContentValues();
                    evidence.put("scope", scope);
                    evidence.put("batch_id", batchId);
                    evidence.put("raw_json", encrypt(rawJson));
                    evidence.put("applied_at", System.currentTimeMillis());
                    db.insertWithOnConflict("relay_batches", null, evidence, SQLiteDatabase.CONFLICT_REPLACE);
                    db.setTransactionSuccessful();
                    return true;
                } finally {
                    db.endTransaction();
                }
            } catch (IllegalArgumentException exc) {
                return false;
            }
        }
    }

    /**
     * Verify and replace a snapshot from one complete v2 generation in a single
     * transaction. Remote pages are immutable and re-listed on retry, so an
     * interrupted assembly has no partial local snapshot or cursor side effect.
     */
    public boolean applyBaselineGeneration(String scope, List<byte[]> rawPages) {
        if (!validScope(scope) || rawPages == null || rawPages.isEmpty()
                || rawPages.size() > RelayLimits.MAX_DELTA_PAGE_COUNT) return false;
        synchronized (offline) {
            try {
                CredentialRecord credentials = loadCredentialsLocked(offline.getReadableDatabase(), scope);
                if (credentials == null) return false;
                List<DeviceDeltaBatch> verifiedPages = new ArrayList<DeviceDeltaBatch>(rawPages.size());
                List<String> rawStrings = new ArrayList<String>(rawPages.size());
                DeviceDeltaBatch first = null;
                Set<Integer> indexes = new HashSet<Integer>();
                for (byte[] raw : rawPages) {
                    if (raw == null || raw.length == 0 || raw.length > RelayLimits.MAX_MESSAGE_BYTES) return false;
                    String rawJson = new String(raw, java.nio.charset.StandardCharsets.UTF_8);
                    Object parsed = WireJson.parse(rawJson);
                    if (!WireJson.encode(parsed).equals(rawJson)) return false;
                    DeviceDeltaBatch batch = DeviceDeltaBatch.fromMap(parsed).verify(credentials.getAckSecret());
                    if (batch.schemaVersion() != RelayLimits.DELTA_SCHEMA_VERSION || !batch.baseline()
                            || !credentials.getDeviceId().equals(batch.deviceId())
                            || !credentials.getUserId().equals(batch.userId())
                            || !credentials.getAckKeyId().equals(batch.ackKeyId())
                            || credentials.getAckIssuedAt() != batch.issuedAt()
                            || credentials.getAckExpiresAt() != batch.expiresAt()) return false;
                    if (first == null) first = batch;
                    if (!first.generationId().equals(batch.generationId())
                            || !first.pageCount().equals(batch.pageCount())
                            || first.fromRevision() != batch.fromRevision()
                            || first.toRevision() != batch.toRevision()
                            || !indexes.add(batch.pageIndex())) return false;
                    verifiedPages.add(batch);
                    rawStrings.add(rawJson);
                }
                if (first == null || indexes.size() != first.pageCount()) return false;

                SQLiteDatabase db = offline.getWritableDatabase();
                db.beginTransaction();
                try {
                    boolean anyPrior = false;
                    for (int index = 0; index < verifiedPages.size(); index++) {
                        DeviceDeltaBatch batch = verifiedPages.get(index);
                        Cursor prior = db.query("relay_batches", new String[]{"raw_json"},
                                "scope=? AND batch_id=?", new String[]{scope, batch.contentId()}, null, null, null, "1");
                        try {
                            if (prior.moveToFirst()) {
                                anyPrior = true;
                                DeviceDeltaBatch old = DeviceDeltaBatch.fromMap(WireJson.parse(decrypt(prior.getString(0))));
                                if (!WireJson.encode(old.toMap()).equals(WireJson.encode(batch.toMap()))) return false;
                            }
                        } finally { prior.close(); }
                    }
                    if (anyPrior) {
                        db.setTransactionSuccessful();
                        return true;
                    }
                    RelayState state = readStateLocked(db, scope);
                    if (first.toRevision() < state.cursor) return false;
                    db.delete("relay_baseline_rows", "scope=?", new String[]{scope});
                    for (DeviceDeltaBatch batch : verifiedPages) {
                        for (DeltaChange change : batch.changes()) {
                            upsertChangeLocked(db, "relay_baseline_rows", scope, change);
                        }
                    }
                    db.delete("relay_entities", "scope=?", new String[]{scope});
                    db.execSQL("INSERT INTO relay_entities(scope,entity,entity_id,deleted,row_json) "
                            + "SELECT scope,entity,entity_id,deleted,row_json FROM relay_baseline_rows WHERE scope=?",
                            new Object[]{scope});
                    db.delete("relay_baseline_rows", "scope=?", new String[]{scope});
                    for (String entity : ENTITIES) offline.invalidateRelayCachesLocked(db, scope, entity);
                    Cursor projected = db.query("relay_entities", new String[]{"entity", "entity_id", "row_json"},
                            "scope=? AND deleted=0", new String[]{scope}, null, null, "entity ASC,entity_id ASC");
                    try {
                        while (projected.moveToNext()) offline.putCacheLocked(db, scope,
                                OfflineStore.collectionPath(projected.getString(0)) + "/" + projected.getLong(1),
                                projected.getString(2), System.currentTimeMillis());
                    } finally { projected.close(); }
                    writeStateLocked(db, scope, first.toRevision(), BASELINE_COMPLETE, 0);
                    for (int index = 0; index < verifiedPages.size(); index++) {
                        ContentValues evidence = new ContentValues();
                        evidence.put("scope", scope);
                        evidence.put("batch_id", verifiedPages.get(index).contentId());
                        evidence.put("raw_json", encrypt(rawStrings.get(index)));
                        evidence.put("applied_at", System.currentTimeMillis());
                        db.insertWithOnConflict("relay_batches", null, evidence, SQLiteDatabase.CONFLICT_REPLACE);
                    }
                    db.setTransactionSuccessful();
                    return true;
                } finally { db.endTransaction(); }
            } catch (IllegalArgumentException exc) {
                return false;
            }
        }
    }

    public List<EntityRecord> entities(String scope, String entity) {
        if (!validScope(scope) || !ENTITIES.contains(entity)) return Collections.emptyList();
        synchronized (offline) {
            Cursor cursor = offline.getReadableDatabase().query("relay_entities",
                    new String[]{"entity", "entity_id", "deleted", "row_json"},
                    "scope=? AND entity=?", new String[]{scope, entity}, null, null, "entity_id ASC");
            List<EntityRecord> result = new ArrayList<EntityRecord>();
            try {
                while (cursor.moveToNext()) result.add(readEntity(cursor));
            } finally {
                cursor.close();
            }
            return Collections.unmodifiableList(result);
        }
    }

    public EntityRecord entity(String scope, String entity, long id) {
        if (!validScope(scope) || !ENTITIES.contains(entity) || id <= 0
                || id > RelayLimits.MAX_DATABASE_ID) return null;
        synchronized (offline) {
            Cursor cursor = offline.getReadableDatabase().query("relay_entities",
                    new String[]{"entity", "entity_id", "deleted", "row_json"},
                    "scope=? AND entity=? AND entity_id=?", new String[]{scope, entity, Long.toString(id)},
                    null, null, null, "1");
            try {
                return cursor.moveToFirst() ? readEntity(cursor) : null;
            } finally {
                cursor.close();
            }
        }
    }

    public boolean clearScope(String scope) {
        if (!validScope(scope)) return false;
        offline.clearScope(scope);
        return true;
    }

    /** Called inside OfflineStore.copyScope's transaction; the source scope is preserved. */
    static void copyScopeLocked(SQLiteDatabase db, String sourceScope, String destinationScope) {
        if (!validScope(sourceScope) || !validScope(destinationScope) || sourceScope.equals(destinationScope)) return;
        copyCredentialsLocked(db, sourceScope, destinationScope);
        copyJournalsLocked(db, sourceScope, destinationScope);
        copyAcknowledgementsLocked(db, sourceScope, destinationScope);
        copyBatchesLocked(db, sourceScope, destinationScope);
        if (!hasScopeRows(db, "relay_state", destinationScope)
                && !hasScopeRows(db, "relay_entities", destinationScope)
                && !hasScopeRows(db, "relay_baseline_rows", destinationScope)) {
            copyStateLocked(db, sourceScope, destinationScope);
            copyEntityRowsLocked(db, "relay_entities", sourceScope, destinationScope);
            copyEntityRowsLocked(db, "relay_baseline_rows", sourceScope, destinationScope);
        }
    }

    /** Called inside OfflineStore.clearScope's transaction. */
    static void clearScopeLocked(SQLiteDatabase db, String scope) {
        for (String table : RELAY_TABLES) db.delete(table, "scope=?", new String[]{scope});
    }

    private static CredentialRecord loadCredentialsLocked(SQLiteDatabase db, String scope) {
        Cursor cursor = db.query("relay_credentials", new String[]{"payload"}, "scope=?",
                new String[]{scope}, null, null, null, "1");
        try {
            if (!cursor.moveToFirst()) return null;
            String payload = cursor.getString(0);
            if (!payload.startsWith("nb1:")) throw new IllegalStateException("Refusing plaintext relay credential row");
            return decodeCredentials(decrypt(payload));
        } finally {
            cursor.close();
        }
    }

    private static CredentialRecord decodeCredentials(String raw) {
        Object parsed = WireJson.parse(raw, 64 * 1024);
        if (!(parsed instanceof Map)) throw new IllegalArgumentException("Invalid relay credential payload");
        @SuppressWarnings("unchecked") Map<String, Object> map = (Map<String, Object>) parsed;
        requireFields(map, "version", "device_id", "user_id", "key_id", "issued_at", "expires_at",
                "upload_secret", "ack_key_id", "ack_issued_at", "ack_expires_at", "ack_secret", "envelope_json");
        if (asLong(map.get("version"), "version") != 1) throw new IllegalArgumentException("Unsupported credential version");
        return new CredentialRecord(asText(map.get("device_id"), "device_id"),
                asText(map.get("user_id"), "user_id"), asText(map.get("key_id"), "key_id"),
                asLong(map.get("issued_at"), "issued_at"), asLong(map.get("expires_at"), "expires_at"),
                WireBase64.decode(asText(map.get("upload_secret"), "upload_secret")),
                asText(map.get("ack_key_id"), "ack_key_id"),
                asLong(map.get("ack_issued_at"), "ack_issued_at"),
                asLong(map.get("ack_expires_at"), "ack_expires_at"),
                WireBase64.decode(asText(map.get("ack_secret"), "ack_secret")),
                asText(map.get("envelope_json"), "envelope_json"));
    }

    private static Map<String, Object> credentialMap(CredentialRecord credentials) {
        Map<String, Object> map = new LinkedHashMap<String, Object>();
        map.put("version", 1);
        map.put("device_id", credentials.getDeviceId());
        map.put("user_id", credentials.getUserId());
        map.put("key_id", credentials.getKeyId());
        map.put("issued_at", credentials.getIssuedAt());
        map.put("expires_at", credentials.getExpiresAt());
        map.put("upload_secret", WireBase64.encode(credentials.getUploadSecret()));
        map.put("ack_key_id", credentials.getAckKeyId());
        map.put("ack_issued_at", credentials.getAckIssuedAt());
        map.put("ack_expires_at", credentials.getAckExpiresAt());
        map.put("ack_secret", WireBase64.encode(credentials.getAckSecret()));
        map.put("envelope_json", credentials.getEnvelopeJson());
        return map;
    }

    private static void validateCredentials(CredentialRecord credentials) {
        DeviceEnvelope envelope = DeviceEnvelope.fromMap(credentials.getEnvelopeJson());
        envelope.verify(credentials.getUploadSecret());
        if (envelope.revoked() || !credentials.getDeviceId().equals(envelope.deviceId())
                || !credentials.getUserId().equals(envelope.userId())
                || !credentials.getKeyId().equals(envelope.keyId())
                || credentials.getIssuedAt() != envelope.issuedAt()
                || credentials.getExpiresAt() != envelope.expiresAt()) {
            throw new IllegalArgumentException("Relay credentials do not match the signed envelope");
        }
    }

    private static boolean credentialsEqual(CredentialRecord left, CredentialRecord right) {
        return left != null && right != null && left.getDeviceId().equals(right.getDeviceId())
                && left.getUserId().equals(right.getUserId()) && left.getKeyId().equals(right.getKeyId())
                && left.getIssuedAt() == right.getIssuedAt() && left.getExpiresAt() == right.getExpiresAt()
                && Arrays.equals(left.getUploadSecret(), right.getUploadSecret())
                && left.getAckKeyId().equals(right.getAckKeyId())
                && left.getAckIssuedAt() == right.getAckIssuedAt()
                && left.getAckExpiresAt() == right.getAckExpiresAt()
                && Arrays.equals(left.getAckSecret(), right.getAckSecret())
                && left.getEnvelopeJson().equals(right.getEnvelopeJson());
    }

    private static OutboundJournal getJournalLocked(SQLiteDatabase db, String scope, String journalId) {
        Cursor cursor = db.query("relay_journals", null, "scope=? AND journal_id=?",
                new String[]{scope, journalId}, null, null, null, "1");
        try {
            return cursor.moveToFirst() ? readJournal(cursor) : null;
        } finally {
            cursor.close();
        }
    }

    private static OutboundJournal readJournal(Cursor cursor) {
        return new OutboundJournal(cursor.getString(1), cursor.getLong(2), cursor.getString(3),
                decryptBytes(cursor.getString(4)), cursor.getString(5), cursor.getInt(6),
                cursor.getLong(7), cursor.getString(8), cursor.getLong(9));
    }

    private static RelayState readStateLocked(SQLiteDatabase db, String scope) {
        Cursor cursor = db.query("relay_state", new String[]{"delta_cursor", "baseline_state", "baseline_target"},
                "scope=?", new String[]{scope}, null, null, null, "1");
        try {
            if (!cursor.moveToFirst()) return new RelayState(0, BASELINE_NONE, 0);
            String baseline = cursor.getString(1);
            if (!BASELINE_STATES.contains(baseline)) throw new IllegalStateException("Invalid relay baseline state");
            return new RelayState(cursor.getLong(0), baseline, cursor.getLong(2));
        } finally {
            cursor.close();
        }
    }

    private static void writeStateLocked(SQLiteDatabase db, String scope, long cursor, String baseline,
                                         long target) {
        ContentValues values = new ContentValues();
        values.put("delta_cursor", cursor);
        values.put("baseline_state", baseline);
        values.put("baseline_target", target);
        if (db.update("relay_state", values, "scope=?", new String[]{scope}) == 0) {
            values.put("scope", scope);
            db.insertWithOnConflict("relay_state", null, values, SQLiteDatabase.CONFLICT_REPLACE);
        }
    }

    private static void upsertChangeLocked(SQLiteDatabase db, String table, String scope, DeltaChange change) {
        boolean deleted = "delete".equals(change.operation());
        String rowJson = deleted ? "" : WireJson.encode(change.row(), RelayLimits.MAX_DELTA_CHANGE_BYTES);
        ContentValues values = new ContentValues();
        values.put("scope", scope);
        values.put("entity", change.entity());
        values.put("entity_id", change.entityId());
        values.put("deleted", deleted ? 1 : 0);
        values.put("row_json", encrypt(rowJson));
        db.insertWithOnConflict(table, null, values, SQLiteDatabase.CONFLICT_REPLACE);
    }

    private static EntityRecord readEntity(Cursor cursor) {
        return new EntityRecord(cursor.getString(0), cursor.getLong(1), cursor.getInt(2) != 0,
                decrypt(cursor.getString(3)));
    }

    private static void copyCredentialsLocked(SQLiteDatabase db, String source, String destination) {
        Cursor cursor = db.query("relay_credentials", new String[]{"payload"}, "scope=?",
                new String[]{source}, null, null, null, "1");
        try {
            if (!cursor.moveToFirst()) return;
            String payload = cursor.getString(0);
            CredentialRecord sourceCredentials = decodeCredentials(decrypt(payload));
            Cursor existing = db.query("relay_credentials", new String[]{"payload"}, "scope=?",
                    new String[]{destination}, null, null, null, "1");
            try {
                if (existing.moveToFirst()) {
                    CredentialRecord destinationCredentials = decodeCredentials(decrypt(existing.getString(0)));
                    if (!sourceCredentials.getUserId().equals(destinationCredentials.getUserId())) {
                        throw new IllegalStateException("Refusing cross-user relay credential copy");
                    }
                    return;
                }
            } finally {
                existing.close();
            }
            ContentValues values = new ContentValues();
            values.put("scope", destination);
            values.put("payload", payload);
            db.insertWithOnConflict("relay_credentials", null, values, SQLiteDatabase.CONFLICT_REPLACE);
            if (loadCredentialsLocked(db, destination) == null) throw new IllegalStateException("Relay credential copy failed");
        } finally {
            cursor.close();
        }
    }

    private static void copyJournalsLocked(SQLiteDatabase db, String source, String destination) {
        Cursor cursor = db.query("relay_journals", null, "scope=?", new String[]{source}, null, null,
                "sequence ASC,journal_id ASC");
        try {
            while (cursor.moveToNext()) {
                byte[] signed = decryptBytes(cursor.getString(4));
                new OutboundJournal(cursor.getString(1), cursor.getLong(2), cursor.getString(3), signed,
                        cursor.getString(5), cursor.getInt(6), cursor.getLong(7), cursor.getString(8),
                        cursor.getLong(9));
                Cursor existing = db.query("relay_journals", new String[]{"signed_json"},
                        "scope=? AND journal_id=?", new String[]{destination, cursor.getString(1)},
                        null, null, null, "1");
                try {
                    if (existing.moveToFirst()) {
                        decryptBytes(existing.getString(0));
                        continue;
                    }
                } finally {
                    existing.close();
                }
                Cursor sequence = db.query("relay_journals", new String[]{"journal_id"},
                        "scope=? AND sequence=?", new String[]{destination, Long.toString(cursor.getLong(2))},
                        null, null, null, "1");
                try {
                    if (sequence.moveToFirst()) throw new IllegalStateException("Relay journal sequence collision during scope copy");
                } finally {
                    sequence.close();
                }
                ContentValues values = new ContentValues();
                copyScopeRow(values, destination, cursor);
                db.insertWithOnConflict("relay_journals", null, values, SQLiteDatabase.CONFLICT_REPLACE);
                OutboundJournal saved = getJournalLocked(db, destination, cursor.getString(1));
                if (saved == null || !Arrays.equals(saved.getExactSignedJson(), signed)) {
                    throw new IllegalStateException("Relay journal copy verification failed");
                }
            }
        } finally {
            cursor.close();
        }
    }

    private static void copyAcknowledgementsLocked(SQLiteDatabase db, String source, String destination) {
        Cursor cursor = db.query("relay_acknowledgements", null, "scope=?", new String[]{source},
                null, null, "journal_id ASC,ack_hash ASC");
        try {
            while (cursor.moveToNext()) {
                String raw = decrypt(cursor.getString(3));
                Acknowledgement.fromMap(raw);
                ContentValues values = new ContentValues();
                values.put("scope", destination);
                values.put("journal_id", cursor.getString(1));
                values.put("ack_hash", cursor.getString(2));
                values.put("raw_json", cursor.getString(3));
                values.put("received_at", cursor.getLong(4));
                db.insertWithOnConflict("relay_acknowledgements", null, values, SQLiteDatabase.CONFLICT_IGNORE);
                Cursor saved = db.query("relay_acknowledgements", new String[]{"raw_json"},
                        "scope=? AND journal_id=? AND ack_hash=?",
                        new String[]{destination, cursor.getString(1), cursor.getString(2)}, null, null, null, "1");
                try {
                    if (!saved.moveToFirst() || !raw.equals(decrypt(saved.getString(0)))) {
                        throw new IllegalStateException("Relay acknowledgement copy verification failed");
                    }
                } finally {
                    saved.close();
                }
            }
        } finally {
            cursor.close();
        }
    }

    private static void copyBatchesLocked(SQLiteDatabase db, String source, String destination) {
        Cursor cursor = db.query("relay_batches", null, "scope=?", new String[]{source}, null, null,
                "applied_at ASC,batch_id ASC");
        try {
            while (cursor.moveToNext()) {
                String raw = decrypt(cursor.getString(2));
                DeviceDeltaBatch.fromMap(WireJson.parse(raw));
                ContentValues values = new ContentValues();
                values.put("scope", destination);
                values.put("batch_id", cursor.getString(1));
                values.put("raw_json", cursor.getString(2));
                values.put("applied_at", cursor.getLong(3));
                db.insertWithOnConflict("relay_batches", null, values, SQLiteDatabase.CONFLICT_IGNORE);
                Cursor saved = db.query("relay_batches", new String[]{"raw_json"},
                        "scope=? AND batch_id=?", new String[]{destination, cursor.getString(1)},
                        null, null, null, "1");
                try {
                    if (!saved.moveToFirst() || !raw.equals(decrypt(saved.getString(0)))) {
                        throw new IllegalStateException("Relay batch copy verification failed");
                    }
                } finally {
                    saved.close();
                }
            }
        } finally {
            cursor.close();
        }
    }

    private static void copyStateLocked(SQLiteDatabase db, String source, String destination) {
        Cursor cursor = db.query("relay_state", null, "scope=?", new String[]{source}, null, null, null, "1");
        try {
            if (!cursor.moveToFirst()) return;
            readStateRow(cursor);
            ContentValues values = new ContentValues();
            values.put("scope", destination);
            values.put("delta_cursor", cursor.getLong(1));
            values.put("baseline_state", cursor.getString(2));
            values.put("baseline_target", cursor.getLong(3));
            db.insertWithOnConflict("relay_state", null, values, SQLiteDatabase.CONFLICT_REPLACE);
        } finally {
            cursor.close();
        }
    }

    private static RelayState readStateRow(Cursor cursor) {
        String baseline = cursor.getString(2);
        if (!BASELINE_STATES.contains(baseline)) throw new IllegalStateException("Invalid relay baseline state");
        return new RelayState(cursor.getLong(1), baseline, cursor.getLong(3));
    }

    private static void copyEntityRowsLocked(SQLiteDatabase db, String table, String source, String destination) {
        Cursor cursor = db.query(table, null, "scope=?", new String[]{source}, null, null,
                "entity ASC,entity_id ASC");
        try {
            while (cursor.moveToNext()) {
                new EntityRecord(cursor.getString(1), cursor.getLong(2), cursor.getInt(3) != 0,
                        decrypt(cursor.getString(4)));
                ContentValues values = new ContentValues();
                values.put("scope", destination);
                values.put("entity", cursor.getString(1));
                values.put("entity_id", cursor.getLong(2));
                values.put("deleted", cursor.getInt(3));
                values.put("row_json", cursor.getString(4));
                if (db.insertWithOnConflict(table, null, values, SQLiteDatabase.CONFLICT_IGNORE) < 0) {
                    throw new IllegalStateException("Relay entity copy failed");
                }
            }
        } finally {
            cursor.close();
        }
    }

    private static void copyScopeRow(ContentValues values, String destination, Cursor cursor) {
        values.put("scope", destination);
        values.put("journal_id", cursor.getString(1));
        values.put("sequence", cursor.getLong(2));
        values.put("created_at", cursor.getString(3));
        values.put("signed_json", cursor.getString(4));
        values.put("state", cursor.getString(5));
        values.put("attempts", cursor.getInt(6));
        values.put("next_attempt", cursor.getLong(7));
        values.put("last_code", cursor.getString(8));
        values.put("uploaded_at", cursor.getLong(9));
        values.put("completed_at", cursor.getLong(10));
    }

    private static boolean hasScopeRows(SQLiteDatabase db, String table, String scope) {
        Cursor cursor = db.query(table, new String[]{"scope"}, "scope=?", new String[]{scope},
                null, null, null, "1");
        try {
            return cursor.moveToFirst();
        } finally {
            cursor.close();
        }
    }

    private static Journal parseSignedJournalBytes(byte[] raw) {
        Object parsed = WireJson.parse(raw, RelayLimits.MAX_MESSAGE_BYTES);
        if (!(parsed instanceof Map)) throw new IllegalArgumentException("Signed journal must be a JSON object");
        Map<?, ?> root = (Map<?, ?>) parsed;
        if (!root.containsKey("envelope") && !root.containsKey("journal")) return Journal.fromMap(parsed);
        requireWireFields(root, "schema_version", "envelope", "journal");
        if (asLong(root.get("schema_version"), "schema_version") != RelayLimits.SCHEMA_VERSION) {
            throw new IllegalArgumentException("Unsupported signed journal wrapper version");
        }
        DeviceEnvelope envelope = DeviceEnvelope.fromMap(root.get("envelope"));
        Journal journal = Journal.fromMap(root.get("journal"));
        if (!journal.deviceId().equals(envelope.deviceId())
                || !journal.envelopeId().equals(envelope.contentId())
                || journal.signature().isEmpty() || envelope.signature().isEmpty()) {
            throw new IllegalArgumentException("Signed journal wrapper binding is invalid");
        }
        return journal;
    }

    private static void verifyJournalSignature(CredentialRecord credentials, byte[] raw) {
        Journal journal = parseSignedJournalBytes(raw);
        Object parsed = WireJson.parse(raw, RelayLimits.MAX_MESSAGE_BYTES);
        Map<?, ?> root = (Map<?, ?>) parsed;
        DeviceEnvelope expected = DeviceEnvelope.fromMap(credentials.getEnvelopeJson());
        if (root.containsKey("envelope")) {
            DeviceEnvelope wrapped = DeviceEnvelope.fromMap(root.get("envelope"));
            wrapped.verify(credentials.getUploadSecret());
            if (!wrapped.contentId().equals(expected.contentId())) {
                throw new IllegalArgumentException("Queued journal envelope does not match current credentials");
            }
        }
        journal.verify(credentials.getUploadSecret(), expected);
    }

    private static void requireWireFields(Map<?, ?> value, String... names) {
        Set<String> fields = new HashSet<String>(Arrays.asList(names));
        if (!value.keySet().equals(fields)) throw new IllegalArgumentException("Invalid signed journal wrapper fields");
    }

    private static String encrypt(String value) {
        try {
            return MainActivity.AesGcmCodec.encrypt(value,
                    MainActivity.NativeSecurity.keyForAlias(MainActivity.NativeSecurity.OFFLINE_KEY_ALIAS));
        } catch (Exception exc) {
            throw new IllegalStateException("Keystore encryption unavailable; plaintext relay write refused", exc);
        }
    }

    private static String decrypt(String value) {
        try {
            return MainActivity.AesGcmCodec.decrypt(value,
                    MainActivity.NativeSecurity.keyForAlias(MainActivity.NativeSecurity.OFFLINE_KEY_ALIAS));
        } catch (Exception exc) {
            throw new IllegalStateException("Encrypted relay value failed authentication", exc);
        }
    }

    private static String encryptBytes(byte[] value) {
        return encrypt(new String(value, StandardCharsets.UTF_8));
    }

    private static byte[] decryptBytes(String value) {
        return decrypt(value).getBytes(StandardCharsets.UTF_8);
    }

    private static boolean validScope(String scope) {
        return OfflineStore.isPrivateScope(scope);
    }

    private static boolean validIdentifier(String value) {
        return value != null && value.matches("[A-Za-z0-9][A-Za-z0-9._:-]{0,127}");
    }

    private static boolean validSafeCode(String value) {
        return value != null && (value.isEmpty() || validIdentifier(value));
    }

    private static String asText(Object value, String name) {
        if (!(value instanceof String)) throw new IllegalArgumentException(name + " must be text");
        return (String) value;
    }

    private static long asLong(Object value, String name) {
        if (value instanceof Long) return (Long) value;
        if (value instanceof Integer) return ((Integer) value).longValue();
        if (value instanceof BigInteger) {
            try {
                return ((BigInteger) value).longValueExact();
            } catch (ArithmeticException exc) {
                throw new IllegalArgumentException(name + " is outside the supported range");
            }
        }
        throw new IllegalArgumentException(name + " must be an integer");
    }

    private static void requireFields(Map<String, Object> value, String... names) {
        Set<String> fields = new HashSet<String>(Arrays.asList(names));
        if (!value.keySet().equals(fields)) throw new IllegalArgumentException("Invalid relay credential fields");
    }

    private static String sha256(byte[] value) {
        try {
            byte[] digest = MessageDigest.getInstance("SHA-256").digest(value);
            StringBuilder out = new StringBuilder(digest.length * 2);
            for (byte item : digest) out.append(String.format(Locale.ROOT, "%02x", item & 0xff));
            return out.toString();
        } catch (Exception exc) {
            throw new IllegalStateException("SHA-256 unavailable", exc);
        }
    }

    private static final class RelayState {
        final long cursor;
        final String baselineState;
        final long baselineTarget;
        RelayState(long cursor, String baselineState, long baselineTarget) {
            this.cursor = cursor;
            this.baselineState = baselineState;
            this.baselineTarget = baselineTarget;
        }
    }

    /** Immutable credential material. Secret arrays are copied at both API boundaries. */
    public static final class CredentialRecord {
        private final String deviceId;
        private final String userId;
        private final String keyId;
        private final long issuedAt;
        private final long expiresAt;
        private final byte[] uploadSecret;
        private final String ackKeyId;
        private final long ackIssuedAt;
        private final long ackExpiresAt;
        private final byte[] ackSecret;
        private final String envelopeJson;

        public CredentialRecord(String deviceId, String userId, String keyId, long issuedAt, long expiresAt,
                                byte[] uploadSecret, String ackKeyId, long ackIssuedAt, long ackExpiresAt,
                                byte[] ackSecret, String envelopeJson) {
            if (!validIdentifier(deviceId) || !validText(userId) || !validIdentifier(keyId)
                    || !validIdentifier(ackKeyId) || !validSecret(uploadSecret) || !validSecret(ackSecret)
                    || !validTime(issuedAt, expiresAt) || !validTime(ackIssuedAt, ackExpiresAt)
                    || envelopeJson == null || envelopeJson.isEmpty()
                    || WireJson.utf8Size(envelopeJson) > RelayLimits.MAX_ENVELOPE_BYTES) {
                throw new IllegalArgumentException("Invalid relay credential record");
            }
            DeviceEnvelope envelope = DeviceEnvelope.fromMap(envelopeJson);
            if (!deviceId.equals(envelope.deviceId()) || !userId.equals(envelope.userId())
                    || !keyId.equals(envelope.keyId()) || issuedAt != envelope.issuedAt()
                    || expiresAt != envelope.expiresAt()) {
                throw new IllegalArgumentException("Relay credential metadata does not match its envelope");
            }
            this.deviceId = deviceId;
            this.userId = userId;
            this.keyId = keyId;
            this.issuedAt = issuedAt;
            this.expiresAt = expiresAt;
            this.uploadSecret = uploadSecret.clone();
            this.ackKeyId = ackKeyId;
            this.ackIssuedAt = ackIssuedAt;
            this.ackExpiresAt = ackExpiresAt;
            this.ackSecret = ackSecret.clone();
            this.envelopeJson = envelopeJson;
        }

        public String getDeviceId() { return deviceId; }
        public String getUserId() { return userId; }
        public String getKeyId() { return keyId; }
        public long getIssuedAt() { return issuedAt; }
        public long getExpiresAt() { return expiresAt; }
        public byte[] getUploadSecret() { return uploadSecret.clone(); }
        public String getAckKeyId() { return ackKeyId; }
        public long getAckIssuedAt() { return ackIssuedAt; }
        public long getAckExpiresAt() { return ackExpiresAt; }
        public byte[] getAckSecret() { return ackSecret.clone(); }
        public String getEnvelopeJson() { return envelopeJson; }

        @Override public String toString() {
            return "CredentialRecord{deviceId=" + deviceId + ",keyId=" + keyId + ",ackKeyId=" + ackKeyId
                    + ",secrets=[redacted],envelope=[redacted]}";
        }
    }

    /** Immutable outbound journal wrapper preserving the exact signed JSON byte sequence. */
    public static final class OutboundJournal {
        private final String journalId;
        private final long sequence;
        private final String createdAt;
        private final byte[] exactSignedJson;
        private final String state;
        private final int attempts;
        private final long nextAttempt;
        private final String lastCode;
        private final long uploadedAt;

        public OutboundJournal(String journalId, long sequence, String createdAt, byte[] exactSignedJson,
                               String state, int attempts, long nextAttempt, String lastCode, long uploadedAt) {
            if (!validIdentifier(journalId) || createdAt == null || exactSignedJson == null
                    || !JOURNAL_STATES.contains(state) || attempts < 0 || attempts > 1_000_000
                    || nextAttempt < 0 || uploadedAt < 0 || !validSafeCode(lastCode)) {
                throw new IllegalArgumentException("Invalid outbound journal");
            }
            Journal wire = parseSignedJournalBytes(exactSignedJson);
            if (!journalId.equals(wire.journalId()) || sequence != wire.sequence()
                    || !createdAt.equals(wire.createdAt()) || wire.signature().isEmpty()) {
                throw new IllegalArgumentException("Outbound journal metadata does not match signed bytes");
            }
            this.journalId = journalId;
            this.sequence = sequence;
            this.createdAt = createdAt;
            this.exactSignedJson = exactSignedJson.clone();
            this.state = state;
            this.attempts = attempts;
            this.nextAttempt = nextAttempt;
            this.lastCode = lastCode;
            this.uploadedAt = uploadedAt;
        }

        public String getJournalId() { return journalId; }
        public long getSequence() { return sequence; }
        public String getCreatedAt() { return createdAt; }
        public byte[] getExactSignedJson() { return exactSignedJson.clone(); }
        public String getState() { return state; }
        public int getAttempts() { return attempts; }
        public long getNextAttempt() { return nextAttempt; }
        public String getLastCode() { return lastCode; }
        public long getUploadedAt() { return uploadedAt; }

        @Override public String toString() {
            return "OutboundJournal{journalId=" + journalId + ",sequence=" + sequence + ",state=" + state
                    + ",attempts=" + attempts + ",signedJson=[redacted]}";
        }
    }

    /** Immutable current row or tombstone; deleted rows never retain a plaintext row body. */
    public static final class EntityRecord {
        private final String entity;
        private final long id;
        private final boolean deleted;
        private final String rowJson;

        public EntityRecord(String entity, long id, boolean deleted, String rowJson) {
            if (!ENTITIES.contains(entity) || id <= 0 || id > RelayLimits.MAX_DATABASE_ID || rowJson == null
                    || WireJson.utf8Size(rowJson) > RelayLimits.MAX_DELTA_CHANGE_BYTES
                    || deleted && !rowJson.isEmpty() || !deleted && rowJson.isEmpty()) {
                throw new IllegalArgumentException("Invalid relay entity record");
            }
            if (!deleted) {
                Object parsed = WireJson.parse(rowJson, RelayLimits.MAX_DELTA_CHANGE_BYTES);
                if (!(parsed instanceof Map) || !rowIdMatches(((Map<?, ?>) parsed).get("id"), id)) {
                    throw new IllegalArgumentException("Relay entity row ID does not match its identity");
                }
            }
            this.entity = entity;
            this.id = id;
            this.deleted = deleted;
            this.rowJson = rowJson;
        }

        public String getEntity() { return entity; }
        public long getId() { return id; }
        public boolean isDeleted() { return deleted; }
        public String getRowJson() { return rowJson; }

        @Override public String toString() {
            return "EntityRecord{entity=" + entity + ",id=" + id + ",deleted=" + deleted + ",rowJson=[redacted]}";
        }
    }

    private static boolean validText(String value) {
        return value != null && !value.isEmpty() && value.length() <= RelayLimits.MAX_ID_LENGTH
                && value.equals(value.trim());
    }

    private static boolean validTime(long issuedAt, long expiresAt) {
        return issuedAt >= 0 && expiresAt > issuedAt && expiresAt <= RelayLimits.MAX_UNIX_SECONDS;
    }

    private static boolean validSecret(byte[] secret) {
        return secret != null && secret.length >= RelayLimits.MIN_SECRET_BYTES
                && secret.length <= RelayLimits.MAX_SECRET_BYTES;
    }

    private static boolean rowIdMatches(Object value, long id) {
        if (value instanceof Long) return ((Long) value).longValue() == id;
        if (value instanceof Integer) return ((Integer) value).intValue() == id;
        if (value instanceof BigInteger) return ((BigInteger) value).equals(BigInteger.valueOf(id));
        if (value instanceof Double) {
            double number = (Double) value;
            return !Double.isNaN(number) && number == id;
        }
        return Boolean.TRUE.equals(value) && id == 1;
    }
}
