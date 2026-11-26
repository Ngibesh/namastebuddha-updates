package com.namastebuddha.app;

import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;

import com.namastebuddha.app.core.DurableMutationQueue;
import com.namastebuddha.app.core.NativeRequest;
import com.namastebuddha.app.core.QueueCodec;
import com.namastebuddha.app.core.QueuedMutation;
import com.namastebuddha.app.core.ReplayEngine;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

/** AES-GCM/WAL-backed native outbox. The shared OfflineStore monitor plus one SQLite transaction makes each RMW atomic. */
public final class EncryptedMutationQueue implements DurableMutationQueue {
    private static final String KIND = "queue";
    private static final String KEY = "singleton";
    private final OfflineStore store;
    private final String scope;

    public EncryptedMutationQueue(Context context, String scope) {
        if (context == null || !OfflineStore.isPrivateScope(scope)) throw new IllegalArgumentException("Invalid native queue scope");
        this.store = OfflineStore.get(context.getApplicationContext());
        this.scope = scope;
    }

    @Override public String scope() { return scope; }

    @Override public List<QueuedMutation> snapshot() {
        synchronized (store) {
            try {
                return Collections.unmodifiableList(QueueCodec.decodeNative(readRow(store.getReadableDatabase()).plaintext));
            } catch (RuntimeException exc) {
                throw new DurableMutationQueue.QueueException("Could not read encrypted native queue", exc);
            }
        }
    }

    @Override public QueuedMutation enqueue(final NativeRequest request) {
        if (request == null || !request.isMutation()) throw new IllegalArgumentException("Only mutations can be queued");
        return mutate(new Transaction<QueuedMutation>() {
            @Override public QueuedMutation run(List<QueuedMutation> entries) {
                for (QueuedMutation existing : entries) {
                    if (existing.idempotencyKey().equals(request.idempotencyKey())) {
                        if (!sameContent(existing.request(), request)) {
                            throw new DurableMutationQueue.QueueException("Idempotency key was reused for different content");
                        }
                        return existing;
                    }
                }
                if (entries.size() >= QueueCodec.MAX_ITEMS) {
                    throw new DurableMutationQueue.QueueCapacityException("Native queue is full");
                }
                QueuedMutation entry = QueuedMutation.pending(request);
                entries.add(entry);
                return entry;
            }
        });
    }

    @Override public int importLegacy(final List<NativeRequest> requests) {
        if (requests == null) throw new DurableMutationQueue.QueueException("Missing legacy requests");
        final int[] imported = new int[1];
        mutate(new Transaction<Void>() {
            @Override public Void run(List<QueuedMutation> entries) {
                for (NativeRequest request : requests) {
                    if (request == null) throw new DurableMutationQueue.QueueException("Missing legacy request");
                    if (mergeLegacy(entries, QueuedMutation.pending(request))) imported[0]++;
                }
                return null;
            }
        });
        return imported[0];
    }

    @Override public boolean acknowledge(final QueuedMutation expected) {
        Boolean changed = mutate(new Transaction<Boolean>() {
            @Override public Boolean run(List<QueuedMutation> entries) {
                int index = entries.indexOf(expected);
                if (index < 0) return Boolean.FALSE;
                entries.remove(index);
                return Boolean.TRUE;
            }
        });
        return changed.booleanValue();
    }

    @Override public boolean defer(final QueuedMutation expected, final QueuedMutation updated) {
        Boolean changed = mutate(new Transaction<Boolean>() {
            @Override public Boolean run(List<QueuedMutation> entries) {
                int index = entries.indexOf(expected);
                if (index < 0 || updated == null || !sameContent(expected.request(), updated.request())) return Boolean.FALSE;
                entries.set(index, updated);
                return Boolean.TRUE;
            }
        });
        return changed.booleanValue();
    }

    /** Applies per-entry relay outcomes inside RelayStateStore's SQLite transaction. */
    boolean applyRelayAcknowledgement(SQLiteDatabase db, java.util.Map<String, QueuedMutation.Status> outcomes) {
        if (outcomes == null || outcomes.isEmpty()) return false;
        Row row = readRow(db);
        List<QueuedMutation> entries = new ArrayList<QueuedMutation>(QueueCodec.decodeNative(row.plaintext));
        for (QueuedMutation legacy : QueueCodec.decodeLegacy(row.plaintext)) mergeLegacy(entries, legacy);
        boolean matched = false;
        for (java.util.Map.Entry<String, QueuedMutation.Status> outcome : outcomes.entrySet()) {
            for (int i = 0; i < entries.size(); i++) {
                QueuedMutation current = entries.get(i);
                if (!current.idempotencyKey().equals(outcome.getKey())) continue;
                matched = true;
                QueuedMutation.Status status = outcome.getValue();
                if (status == QueuedMutation.Status.PENDING) entries.remove(i);
                else if (status == QueuedMutation.Status.BLOCKED) {
                    entries.set(i, current.outcome(Math.min(com.namastebuddha.app.core.NativeRequest.MAX_ATTEMPTS,
                            current.request().attemptCount() + 1), status, 0L, "relay_ack_blocked"));
                } else throw new IllegalArgumentException("Invalid relay queue outcome");
                break;
            }
        }
        if (!matched) return false;
        String encoded = QueueCodec.encode(entries, row.plaintext);
        writeRow(db, encoded);
        if (!encoded.equals(readRow(db).plaintext)) throw new DurableMutationQueue.QueueException("Relay queue verification failed");
        return true;
    }

    private <T> T mutate(Transaction<T> transaction) {
        synchronized (store) {
            SQLiteDatabase db = store.getWritableDatabase();
            db.beginTransaction();
            try {
                Row row = readRow(db);
                List<QueuedMutation> entries = new ArrayList<QueuedMutation>(QueueCodec.decodeNative(row.plaintext));
                for (QueuedMutation legacy : QueueCodec.decodeLegacy(row.plaintext)) {
                    mergeLegacy(entries, legacy);
                }
                T result = transaction.run(entries);
                // Always re-encode so malformed individual records migrate into durable quarantine metadata.
                String encoded = QueueCodec.encode(entries, row.plaintext);
                writeRow(db, encoded);
                String verified = readRow(db).plaintext;
                if (!verified.equals(encoded)) {
                    throw new DurableMutationQueue.QueueException("Encrypted native queue verification failed");
                }
                db.setTransactionSuccessful();
                return result;
            } catch (RuntimeException exc) {
                if (exc instanceof DurableMutationQueue.QueueException) throw exc;
                throw new DurableMutationQueue.QueueException("Could not update encrypted native queue", exc);
            } finally {
                db.endTransaction();
            }
        }
    }

    private Row readRow(SQLiteDatabase db) {
        Cursor cursor = db.query("offline_records", new String[]{"value", "encrypted"},
                "scope=? AND kind=? AND item_key=?", new String[]{scope, KIND, KEY}, null, null, null, "1");
        try {
            if (!cursor.moveToFirst()) return new Row(QueueCodec.emptyDocument());
            if (cursor.getInt(1) != 1) throw new DurableMutationQueue.QueueException("Refusing plaintext native queue row");
            return new Row(decrypt(cursor.getString(0)));
        } finally {
            cursor.close();
        }
    }

    private void writeRow(SQLiteDatabase db, String plaintext) {
        ContentValues values = new ContentValues();
        values.put("scope", scope);
        values.put("kind", KIND);
        values.put("item_key", KEY);
        values.put("value", encrypt(plaintext));
        values.put("encrypted", 1);
        values.put("updated_at", System.currentTimeMillis());
        db.insertWithOnConflict("offline_records", null, values, SQLiteDatabase.CONFLICT_REPLACE);
    }

    private static String encrypt(String plaintext) {
        try {
            return MainActivity.AesGcmCodec.encrypt(plaintext,
                    MainActivity.NativeSecurity.keyForAlias(MainActivity.NativeSecurity.OFFLINE_KEY_ALIAS));
        } catch (Exception exc) {
            throw new DurableMutationQueue.QueueException("Keystore encryption unavailable; native queue write refused", exc);
        }
    }

    private static String decrypt(String ciphertext) {
        try {
            return MainActivity.AesGcmCodec.decrypt(ciphertext,
                    MainActivity.NativeSecurity.keyForAlias(MainActivity.NativeSecurity.OFFLINE_KEY_ALIAS));
        } catch (Exception exc) {
            throw new DurableMutationQueue.QueueException("Encrypted native queue failed authentication", exc);
        }
    }

    private static boolean sameContent(NativeRequest first, NativeRequest second) {
        return first.idempotencyKey().equals(second.idempotencyKey())
                && first.method().equals(second.method()) && first.path().equals(second.path())
                && first.createdAtEpochMs() == second.createdAtEpochMs()
                && (first.jsonBody() == null ? second.jsonBody() == null : first.jsonBody().equals(second.jsonBody()));
    }

    private boolean mergeLegacy(List<QueuedMutation> entries, QueuedMutation item) {
        for (QueuedMutation existing : entries) {
            if (existing.idempotencyKey().equals(item.idempotencyKey())) {
                if (!sameContent(existing.request(), item.request())) {
                    throw new DurableMutationQueue.QueueException(
                        "Idempotency key was reused for different content");
                }
                return false;
            }
        }
        if (!ReplayEngine.isServerIdempotent(item.request()) && item.status() != QueuedMutation.Status.BLOCKED) {
            item = item.outcome(item.request().attemptCount(), QueuedMutation.Status.BLOCKED,
                item.nextAttemptAtEpochMs(), item.lastError());
        }
        if (entries.size() >= QueueCodec.MAX_ITEMS) {
            throw new DurableMutationQueue.QueueCapacityException("Native queue is full");
        }
        entries.add(item);
        return true;
    }

    private interface Transaction<T> { T run(List<QueuedMutation> entries); }

    private static final class Row {
        final String plaintext;
        Row(String plaintext) { this.plaintext = plaintext; }
    }
}
