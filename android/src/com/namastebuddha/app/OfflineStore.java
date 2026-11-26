package com.namastebuddha.app;

import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import android.database.sqlite.SQLiteOpenHelper;
import android.util.Log;

import com.namastebuddha.app.core.NativeRequest;
import com.namastebuddha.app.core.QueueCodec;
import com.namastebuddha.app.core.QueuedMutation;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.RandomAccessFile;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;

/** AES-GCM encrypted, WAL-backed offline cache/outbox with origin/token scopes. */
public final class OfflineStore extends SQLiteOpenHelper {
    private static final String TAG = "NamasteOffline";
    private static final String DB_NAME = "namaste_offline.db";
    // Migrated from DB_VERSION = 3; v4 adds the encrypted, scope-bound relay tables.
    private static final int DB_VERSION = 4;
    private static final long MAX_LEGACY_FILE_BYTES = 16L * 1024 * 1024;
    public static final String PUBLIC_SEED_SCOPE = "public:v1";
    private static final String LEGACY_SCOPE = "";
    private static final List<String> PRIVATE_KINDS = Arrays.asList("get", "queue", "snapshot", "overlay");
    private static OfflineStore instance;
    private final Context appContext;
    private boolean needsVacuum;

    private OfflineStore(Context context) {
        super(context.getApplicationContext(), DB_NAME, null, DB_VERSION);
        appContext = context.getApplicationContext();
    }

    public static synchronized OfflineStore get(Context context) {
        if (instance == null) {
            OfflineStore created = new OfflineStore(context);
            try {
                // Schema upgrade preserves old rows under an unusable scope. Plaintext
                // files are not touched until adoptLegacy() receives a verified identity.
                instance = created;
            } catch (RuntimeException exc) {
                created.close();
                throw exc;
            }
        }
        return instance;
    }

    public static boolean isPrivateScope(String scope) {
        return scope != null && scope.matches("v1:[0-9a-f]{64}");
    }

    private static boolean validScopeKind(String scope, String kind) {
        if (PUBLIC_SEED_SCOPE.equals(scope)) return "seed".equals(kind);
        return isPrivateScope(scope) && PRIVATE_KINDS.contains(kind);
    }

    @Override
    public void onCreate(SQLiteDatabase db) {
        createScopedSchema(db);
    }

    private static void createScopedSchema(SQLiteDatabase db) {
        db.execSQL("CREATE TABLE offline_records ("
                + "kind TEXT NOT NULL, item_key TEXT NOT NULL, value TEXT NOT NULL, "
                + "encrypted INTEGER NOT NULL DEFAULT 0, updated_at INTEGER NOT NULL, "
                + "scope TEXT NOT NULL, PRIMARY KEY(kind,item_key,scope))");
        db.execSQL("CREATE INDEX offline_records_scope_kind_time ON offline_records(scope,kind,updated_at)");
        db.execSQL("CREATE TABLE offline_legacy_adoptions ("
                + "origin TEXT NOT NULL, user_id TEXT NOT NULL, adopted_at INTEGER NOT NULL, "
                + "PRIMARY KEY(origin,user_id))");
        RelayStateStore.createSchema(db);
    }

    @Override
    public void onUpgrade(SQLiteDatabase db, int oldVersion, int newVersion) {
        if (oldVersion < 2) {
            needsVacuum = true;
            // SQLiteOpenHelper wraps onUpgrade in a transaction. A failed encryption or
            // read-back rolls the whole migration back to the original plaintext rows.
            db.execSQL("ALTER TABLE offline_records ADD COLUMN encrypted INTEGER NOT NULL DEFAULT 0");
            List<LegacyRow> rows = new ArrayList<LegacyRow>();
            Cursor cursor = db.query("offline_records",
                    new String[]{"kind", "item_key", "value"}, null, null, null, null, null);
            try {
                while (cursor.moveToNext()) {
                    rows.add(new LegacyRow(cursor.getString(0), cursor.getString(1), cursor.getString(2)));
                }
            } finally {
                cursor.close();
            }
            for (LegacyRow row : rows) {
                String encrypted = encrypt(row.value);
                ContentValues values = new ContentValues();
                values.put("value", encrypted);
                values.put("encrypted", 1);
                db.update("offline_records", values, "kind=? AND item_key=?",
                        new String[]{row.kind, row.key});
                String verified = readLegacyValueLocked(db, row.kind, row.key);
                if (!row.value.equals(verified)) throw new IllegalStateException("Offline row verification failed");
            }
        }
        if (oldVersion < 3) {
            // Existing records have no trustworthy account/origin binding. Preserve every
            // row under an explicitly unusable scope; normal reads never fall back to it.
            db.execSQL("CREATE TABLE offline_records_v3 ("
                    + "kind TEXT NOT NULL, item_key TEXT NOT NULL, value TEXT NOT NULL, "
                    + "encrypted INTEGER NOT NULL DEFAULT 0, updated_at INTEGER NOT NULL, "
                    + "scope TEXT NOT NULL, PRIMARY KEY(kind,item_key,scope))");
            db.execSQL("INSERT INTO offline_records_v3(kind,item_key,value,encrypted,updated_at,scope) "
                    + "SELECT kind,item_key,value,encrypted,updated_at,? FROM offline_records",
                    new Object[]{LEGACY_SCOPE});
            db.execSQL("DROP TABLE offline_records");
            db.execSQL("ALTER TABLE offline_records_v3 RENAME TO offline_records");
            db.execSQL("CREATE INDEX offline_records_scope_kind_time ON offline_records(scope,kind,updated_at)");
            db.execSQL("CREATE TABLE IF NOT EXISTS offline_legacy_adoptions ("
                    + "origin TEXT NOT NULL, user_id TEXT NOT NULL, adopted_at INTEGER NOT NULL, "
                    + "PRIMARY KEY(origin,user_id))");
        }
        if (oldVersion < 4) {
            // SQLiteOpenHelper owns the surrounding transaction. Relay payload columns are
            // encrypted at rest and every relay key includes the verified token scope.
            RelayStateStore.createSchema(db);
        }
    }

    @Override
    public void onOpen(SQLiteDatabase db) {
        super.onOpen(db);
        db.execSQL("PRAGMA journal_mode=WAL");
        if (needsVacuum) {
            db.execSQL("PRAGMA wal_checkpoint(TRUNCATE)");
            db.execSQL("VACUUM");
            needsVacuum = false;
        }
    }

    public synchronized void put(String scope, String kind, String key, String value) {
        if (!validScopeKind(scope, kind) || key == null || key.isEmpty() || key.length() > 4096 || value == null) return;
        putLocked(getWritableDatabase(), scope, kind, key, value, System.currentTimeMillis(), SQLiteDatabase.CONFLICT_REPLACE);
    }

    private void putLocked(SQLiteDatabase db, String scope, String kind, String key, String value,
                           long updatedAt, int conflictPolicy) {
        ContentValues values = new ContentValues();
        values.put("kind", kind);
        values.put("item_key", key);
        values.put("value", encrypt(value));
        values.put("encrypted", 1);
        values.put("updated_at", updatedAt);
        values.put("scope", scope);
        db.insertWithOnConflict("offline_records", null, values, conflictPolicy);
    }

    public synchronized String get(String scope, String kind, String key) {
        if (!validScopeKind(scope, kind) || key == null) return "";
        return readLocked(getReadableDatabase(), scope, kind, key);
    }

    private String readLocked(SQLiteDatabase db, String scope, String kind, String key) {
        Cursor cursor = db.query("offline_records", new String[]{"value", "encrypted"},
                "scope=? AND kind=? AND item_key=?", new String[]{scope, kind, key}, null, null, null, "1");
        try {
            if (!cursor.moveToFirst()) return "";
            if (cursor.getInt(1) != 1) throw new IllegalStateException("Refusing plaintext offline row");
            return decrypt(cursor.getString(0));
        } finally {
            cursor.close();
        }
    }

    private static String readLegacyValueLocked(SQLiteDatabase db, String kind, String key) {
        Cursor cursor = db.query("offline_records", new String[]{"value", "encrypted"},
                "kind=? AND item_key=?", new String[]{kind, key}, null, null, null, "1");
        try {
            if (!cursor.moveToFirst() || cursor.getInt(1) != 1) {
                throw new IllegalStateException("Refusing plaintext offline row");
            }
            return decrypt(cursor.getString(0));
        } finally {
            cursor.close();
        }
    }

    public synchronized void putCache(String scope, String path, String json) {
        if (!isPrivateScope(scope) || path == null || json == null) return;
        SQLiteDatabase db = getWritableDatabase();
        db.beginTransaction();
        try {
            putLocked(db, scope, "get", path, json, System.currentTimeMillis(), SQLiteDatabase.CONFLICT_REPLACE);
            db.execSQL("DELETE FROM offline_records WHERE scope=? AND kind='get' AND item_key NOT IN ("
                    + "SELECT item_key FROM offline_records WHERE scope=? AND kind='get' "
                    + "ORDER BY updated_at DESC LIMIT 60)", new Object[]{scope, scope});
            db.setTransactionSuccessful();
        } finally {
            db.endTransaction();
        }
    }

    /** Caller owns the transaction; used to commit verified relay projections with relay rows. */
    synchronized void putCacheLocked(SQLiteDatabase db, String scope, String path, String json, long updatedAt) {
        putLocked(db, scope, "get", path, json, updatedAt, SQLiteDatabase.CONFLICT_REPLACE);
    }

    static void deleteCacheLocked(SQLiteDatabase db, String scope, String path) {
        db.delete("offline_records", "scope=? AND kind='get' AND item_key=?", new String[]{scope, path});
    }

    static void invalidateRelayCachesLocked(SQLiteDatabase db, String scope, String entity) {
        String collection = collectionPath(entity);
        if (collection == null) return;
        Cursor cursor = db.query("offline_records", new String[]{"item_key"}, "scope=? AND kind='get'",
                new String[]{scope}, null, null, null);
        List<String> invalid = new ArrayList<String>();
        try {
            while (cursor.moveToNext()) {
                String path = cursor.getString(0);
                if (path.equals(collection) || path.startsWith(collection + "?") || path.startsWith(collection + "/")) {
                    invalid.add(path);
                }
            }
        } finally { cursor.close(); }
        for (String path : invalid) deleteCacheLocked(db, scope, path);
    }

    static String collectionPath(String entity) {
        if ("student".equals(entity)) return "/api/students";
        if ("enrollment".equals(entity)) return "/api/enrollments";
        if ("payment".equals(entity)) return "/api/payments";
        if ("billing".equals(entity)) return "/api/billing";
        return null;
    }

    private static String encrypt(String value) {
        try {
            return MainActivity.AesGcmCodec.encrypt(value,
                    MainActivity.NativeSecurity.keyForAlias(MainActivity.NativeSecurity.OFFLINE_KEY_ALIAS));
        } catch (Exception exc) {
            throw new IllegalStateException("Keystore encryption unavailable; plaintext write refused", exc);
        }
    }

    private static String decrypt(String value) {
        try {
            return MainActivity.AesGcmCodec.decrypt(value,
                    MainActivity.NativeSecurity.keyForAlias(MainActivity.NativeSecurity.OFFLINE_KEY_ALIAS));
        } catch (Exception exc) {
            throw new IllegalStateException("Encrypted offline value failed authentication", exc);
        }
    }

    /**
     * Copies legacy private rows/files into this token scope only after MainActivity has
     * authenticated the token and supplied the matching /api/auth/me user id. Legacy rows
     * remain intact, newer scoped rows win, and an origin/user adoption marker prevents replay.
     */
    public synchronized boolean adoptLegacy(String scope, String origin, String userId) {
        if (!isPrivateScope(scope) || origin == null || userId == null || userId.isEmpty()) return false;
        SQLiteDatabase db = getWritableDatabase();
        List<LegacyFile> cleanup = new ArrayList<LegacyFile>();
        boolean adopted = false;
        db.beginTransaction();
        try {
            if (hasLegacyAdoption(db, origin, userId)) {
                cleanup.addAll(verifyMigratedFilesLocked(db));
                adopted = true;
            } else {
                File dir = new File(appContext.getFilesDir(), "offline");
                File snapshotFile = new File(dir, "snapshot.json");
                String snapshot = readLocked(db, LEGACY_SCOPE, "snapshot", "singleton");
                String fileSnapshot = snapshotFile.isFile() ? readLegacyFile(snapshotFile) : "";
                if (legacyIdentityMatches(snapshot, origin, userId)
                        && (fileSnapshot.isEmpty() || legacyIdentityMatches(fileSnapshot, origin, userId))) {
                    cleanup.add(migrateFileLocked(db, dir, "outbox.json", "queue", "singleton"));
                    cleanup.add(migrateFileLocked(db, dir, "snapshot.json", "snapshot", "singleton"));
                    cleanup.add(migrateFileLocked(db, dir, "overlay.json", "overlay", "singleton"));
                    snapshot = readLocked(db, LEGACY_SCOPE, "snapshot", "singleton");
                    if (legacyIdentityMatches(snapshot, origin, userId)) {
                        copyLegacyRowsLocked(db, scope);
                        ContentValues values = new ContentValues();
                        values.put("origin", origin);
                        values.put("user_id", userId);
                        values.put("adopted_at", System.currentTimeMillis());
                        db.insertWithOnConflict("offline_legacy_adoptions", null, values, SQLiteDatabase.CONFLICT_IGNORE);
                        adopted = true;
                    }
                }
            }
            if (adopted) db.setTransactionSuccessful();
        } finally {
            db.endTransaction();
        }
        // Plaintext is removed only after the transaction committed and encrypted rows
        // were read back. The preserved legacy database rows are never deleted.
        for (LegacyFile file : cleanup) {
            if (file != null && file.verified) secureDelete(file.source);
        }
        return adopted;
    }

    private static boolean legacyIdentityMatches(String raw, String origin, String userId) {
        if (raw == null || raw.isEmpty()) return false;
        try {
            JSONObject snapshot = new JSONObject(raw);
            String server = MainActivity.NativeSecurity.normalizeServerBase(snapshot.optString("server", ""));
            String id = snapshot.getJSONObject("user").optString("id", "");
            return origin.equals(MainActivity.NativeSecurity.canonicalOrigin(server)) && userId.equals(id);
        } catch (Exception exc) {
            return false;
        }
    }

    private static boolean hasLegacyAdoption(SQLiteDatabase db, String origin, String userId) {
        Cursor cursor = db.query("offline_legacy_adoptions", new String[]{"user_id"},
                "origin=? AND user_id=?", new String[]{origin, userId}, null, null, null, "1");
        try {
            return cursor.moveToFirst() && userId.equals(cursor.getString(0));
        } finally {
            cursor.close();
        }
    }

    private void copyLegacyRowsLocked(SQLiteDatabase db, String scope) {
        Cursor cursor = db.query("offline_records", new String[]{"kind", "item_key", "value", "encrypted"},
                "scope=? AND kind IN ('get','queue','snapshot','overlay')", new String[]{LEGACY_SCOPE},
                null, null, "updated_at");
        try {
            while (cursor.moveToNext()) {
                if (cursor.getInt(3) != 1) throw new IllegalStateException("Refusing plaintext legacy row");
                String kind = cursor.getString(0), key = cursor.getString(1);
                String value = sanitizeLegacyValue(kind, decrypt(cursor.getString(2)));
                putLocked(db, scope, kind, key, value, System.currentTimeMillis(), SQLiteDatabase.CONFLICT_IGNORE);
                String verified = readLocked(db, scope, kind, key);
                if (verified.isEmpty()) throw new IllegalStateException("Legacy scoped copy verification failed");
            }
        } finally {
            cursor.close();
        }
    }

    private static String sanitizeLegacyValue(String kind, String value) {
        if ("get".equals(kind)) return value;
        try {
            Object node;
            try { node = new JSONObject(value); }
            catch (Exception objectError) { node = new JSONArray(value); }
            stripCredentials(node, "snapshot".equals(kind));
            return node.toString();
        } catch (Exception exc) {
            throw new IllegalStateException("Legacy offline value could not be sanitized", exc);
        }
    }

    private List<LegacyFile> verifyMigratedFilesLocked(SQLiteDatabase db) {
        List<LegacyFile> files = new ArrayList<LegacyFile>();
        File dir = new File(appContext.getFilesDir(), "offline");
        String[] names = {"outbox.json", "snapshot.json", "overlay.json"};
        String[] kinds = {"queue", "snapshot", "overlay"};
        for (int i = 0; i < names.length; i++) {
            File source = new File(dir, names[i]);
            if (source.isFile() && hasEncryptedRow(db, LEGACY_SCOPE, kinds[i], "singleton")) {
                readLocked(db, LEGACY_SCOPE, kinds[i], "singleton");
                files.add(new LegacyFile(source, true));
            }
        }
        return files;
    }

    private LegacyFile migrateFileLocked(SQLiteDatabase db, File dir, String name, String kind, String key) {
        File source = new File(dir, name);
        if (!source.isFile()) return null;
        String value = readLegacyFile(source);
        if (hasEncryptedRow(db, LEGACY_SCOPE, kind, key)) {
            readLocked(db, LEGACY_SCOPE, kind, key);
            return new LegacyFile(source, true);
        }
        if (!value.isEmpty()) {
            putLocked(db, LEGACY_SCOPE, kind, key, value, source.lastModified(), SQLiteDatabase.CONFLICT_IGNORE);
            if (!value.equals(readLocked(db, LEGACY_SCOPE, kind, key))) {
                throw new IllegalStateException("Legacy offline file verification failed");
            }
        }
        return new LegacyFile(source, true);
    }

    private static boolean hasEncryptedRow(SQLiteDatabase db, String scope, String kind, String key) {
        Cursor cursor = db.query("offline_records", new String[]{"encrypted"},
                "scope=? AND kind=? AND item_key=?", new String[]{scope, kind, key}, null, null, null, "1");
        try {
            return cursor.moveToFirst() && cursor.getInt(0) == 1;
        } finally {
            cursor.close();
        }
    }

    private static String readLegacyFile(File source) {
        FileInputStream input = null;
        try {
            if (source.length() > MAX_LEGACY_FILE_BYTES) throw new IllegalStateException("Legacy file is too large");
            input = new FileInputStream(source);
            ByteArrayOutputStream output = new ByteArrayOutputStream();
            byte[] buffer = new byte[8192];
            int count;
            while ((count = input.read(buffer)) > 0) {
                if (output.size() + count > MAX_LEGACY_FILE_BYTES) throw new IllegalStateException("Legacy file is too large");
                output.write(buffer, 0, count);
            }
            return new String(output.toByteArray(), StandardCharsets.UTF_8);
        } catch (Exception exc) {
            throw new IllegalStateException("Could not read legacy offline file", exc);
        } finally {
            if (input != null) try { input.close(); } catch (Exception ignored) { }
        }
    }

    /**
     * Re-scopes verified same-user data without deleting the source. Destination rows win ordinary
     * conflicts; queue documents merge by immutable request content so writes made during a token
     * rotation cannot be lost. The caller must prove the same origin and /api/auth/me user first.
     */
    public synchronized boolean copyScope(String sourceScope, String destinationScope) {
        if (!isPrivateScope(sourceScope) || !isPrivateScope(destinationScope)
                || sourceScope.equals(destinationScope)) return false;
        SQLiteDatabase db = getWritableDatabase();
        db.beginTransaction();
        try {
            copyOrdinaryRowsLocked(db, sourceScope, destinationScope);
            mergeQueueRowsLocked(db, sourceScope, destinationScope);
            RelayStateStore.copyScopeLocked(db, sourceScope, destinationScope);
            db.execSQL("DELETE FROM offline_records WHERE scope=? AND kind='get' AND item_key NOT IN ("
                    + "SELECT item_key FROM offline_records WHERE scope=? AND kind='get' "
                    + "ORDER BY updated_at DESC LIMIT 60)", new Object[]{destinationScope, destinationScope});
            StoredRow snapshot = readStoredRowLocked(db, destinationScope, "snapshot", "singleton");
            if (snapshot != null) decrypt(snapshot.value);
            StoredRow overlay = readStoredRowLocked(db, destinationScope, "overlay", "singleton");
            if (overlay != null) decrypt(overlay.value);
            db.setTransactionSuccessful();
            return true;
        } finally {
            db.endTransaction();
        }
    }

    private void copyOrdinaryRowsLocked(SQLiteDatabase db, String sourceScope, String destinationScope) {
        Cursor cursor = db.query("offline_records",
                new String[]{"kind", "item_key", "value", "encrypted", "updated_at"},
                "scope=? AND kind IN ('get','snapshot','overlay')", new String[]{sourceScope}, null, null, "updated_at");
        try {
            while (cursor.moveToNext()) {
                if (cursor.getInt(3) != 1) throw new IllegalStateException("Refusing plaintext scope row");
                String kind = cursor.getString(0), key = cursor.getString(1);
                String plaintext = decrypt(cursor.getString(2));
                StoredRow destination = readStoredRowLocked(db, destinationScope, kind, key);
                if (destination != null) {
                    decrypt(destination.value);
                    continue;
                }
                ContentValues values = new ContentValues();
                values.put("kind", kind);
                values.put("item_key", key);
                values.put("value", cursor.getString(2));
                values.put("encrypted", 1);
                values.put("updated_at", cursor.getLong(4));
                values.put("scope", destinationScope);
                if (db.insertWithOnConflict("offline_records", null, values, SQLiteDatabase.CONFLICT_IGNORE) < 0) {
                    throw new IllegalStateException("Could not copy verified scope row");
                }
                if (!plaintext.equals(readLocked(db, destinationScope, kind, key))) {
                    throw new IllegalStateException("Scope row verification failed");
                }
            }
        } finally {
            cursor.close();
        }
    }

    private void mergeQueueRowsLocked(SQLiteDatabase db, String sourceScope, String destinationScope) {
        StoredRow source = readStoredRowLocked(db, sourceScope, "queue", "singleton");
        StoredRow destination = readStoredRowLocked(db, destinationScope, "queue", "singleton");
        if (source == null && destination == null) return;
        if (source == null) {
            decrypt(destination.value);
            return;
        }
        String sourceRaw = decrypt(source.value);
        if (destination == null) {
            putLocked(db, destinationScope, "queue", "singleton", sourceRaw,
                    source.updatedAt, SQLiteDatabase.CONFLICT_REPLACE);
            if (!sourceRaw.equals(readLocked(db, destinationScope, "queue", "singleton"))) {
                throw new IllegalStateException("Scope queue copy verification failed");
            }
            return;
        }
        String destinationRaw = decrypt(destination.value);
        String encoded = QueueCodec.merge(destinationRaw, sourceRaw);
        putLocked(db, destinationScope, "queue", "singleton", encoded,
                Math.max(source.updatedAt, destination.updatedAt), SQLiteDatabase.CONFLICT_REPLACE);
        if (!encoded.equals(readLocked(db, destinationScope, "queue", "singleton"))) {
            throw new IllegalStateException("Merged scope queue verification failed");
        }
    }

    private static StoredRow readStoredRowLocked(SQLiteDatabase db, String scope, String kind, String key) {
        Cursor cursor = db.query("offline_records", new String[]{"value", "encrypted", "updated_at"},
                "scope=? AND kind=? AND item_key=?", new String[]{scope, kind, key}, null, null, null, "1");
        try {
            if (!cursor.moveToFirst()) return null;
            if (cursor.getInt(1) != 1) throw new IllegalStateException("Refusing plaintext scope row");
            return new StoredRow(cursor.getString(0), cursor.getLong(2));
        } finally {
            cursor.close();
        }
    }

    /** Logout removes only the current token scope, never another account or legacy rows. */
    public static synchronized void clearForLogout(Context context, String scope) {
        if (!isPrivateScope(scope)) return;
        get(context.getApplicationContext()).clearScope(scope);
    }

    public synchronized void clearScope(String scope) {
        if (!isPrivateScope(scope)) return;
        SQLiteDatabase db = getWritableDatabase();
        db.beginTransaction();
        try {
            db.delete("offline_records", "scope=?", new String[]{scope});
            RelayStateStore.clearScopeLocked(db, scope);
            db.setTransactionSuccessful();
        } finally {
            db.endTransaction();
        }
    }

    private static void stripCredentials(Object node, boolean sensitive) throws Exception {
        if (node instanceof JSONObject) {
            JSONObject object = (JSONObject) node;
            List<String> keys = new ArrayList<String>();
            java.util.Iterator<String> iterator = object.keys();
            while (iterator.hasNext()) keys.add(iterator.next());
            for (String key : keys) {
                String lower = key.toLowerCase(java.util.Locale.ROOT);
                boolean credential = lower.equals("authorization") || lower.equals("proxy-authorization")
                        || (sensitive && (lower.equals("token") || lower.equals("access_token")
                        || lower.equals("refresh_token") || lower.equals("password") || lower.equals("secret")));
                if (credential) object.remove(key);
                else stripCredentials(object.get(key), sensitive);
            }
        } else if (node instanceof JSONArray) {
            JSONArray array = (JSONArray) node;
            for (int i = 0; i < array.length(); i++) stripCredentials(array.get(i), sensitive);
        }
    }

    private static void secureDelete(File file) {
        if (!file.isFile()) return;
        RandomAccessFile random = null;
        try {
            random = new RandomAccessFile(file, "rw");
            byte[] zeros = new byte[8192];
            long remaining = file.length();
            while (remaining > 0) {
                int count = (int) Math.min(zeros.length, remaining);
                random.write(zeros, 0, count);
                remaining -= count;
            }
            random.getFD().sync();
            random.close();
            random = null;
            if (!file.delete()) Log.e(TAG, "Could not delete migrated plaintext file: " + file.getName());
        } catch (Exception exc) {
            Log.e(TAG, "Could not securely remove legacy file: " + file.getName(), exc);
        } finally {
            if (random != null) try { random.close(); } catch (Exception ignored) { }
        }
    }

    private static final class LegacyRow {
        final String kind, key, value;
        LegacyRow(String kind, String key, String value) { this.kind = kind; this.key = key; this.value = value; }
    }

    private static final class StoredRow {
        final String value;
        final long updatedAt;
        StoredRow(String value, long updatedAt) {
            this.value = value;
            this.updatedAt = updatedAt;
        }
    }

    private static final class LegacyFile {
        final File source;
        final boolean verified;
        LegacyFile(File source, boolean verified) { this.source = source; this.verified = verified; }
    }
}
