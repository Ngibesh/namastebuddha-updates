package com.namastebuddha.app.core;

import java.util.HashSet;
import java.util.Locale;
import java.util.Set;
import java.util.UUID;

/** Immutable replayable ERP request. The UUID key and creation time survive every retry and restart. */
public final class NativeRequest {
    public static final int MAX_BODY_BYTES = 1024 * 1024;
    public static final int MAX_ATTEMPTS = 1000000;
    private static final Set<String> METHODS = new HashSet<String>();
    static {
        METHODS.add("GET"); METHODS.add("HEAD"); METHODS.add("OPTIONS");
        METHODS.add("POST"); METHODS.add("PUT"); METHODS.add("PATCH"); METHODS.add("DELETE");
    }

    private final String idempotencyKey;
    private final String jsonBody;
    private final String method;
    private final String path;
    private final long createdAtEpochMs;
    private final int attemptCount;
    private final boolean persistedKey;

    public NativeRequest(String idempotencyKey, String jsonBody, String method, String path,
                         long createdAtEpochMs, int attemptCount) {
        this(idempotencyKey, jsonBody, method, path, createdAtEpochMs, attemptCount, false);
    }

    private NativeRequest(String idempotencyKey, String jsonBody, String method, String path,
                          long createdAtEpochMs, int attemptCount, boolean persistedKey) {
        this.idempotencyKey = normalizeKey(idempotencyKey, persistedKey);
        this.method = normalizeMethod(method);
        this.path = ServerBase.validateApiPath(path);
        if (createdAtEpochMs < 0 || attemptCount < 0 || attemptCount > MAX_ATTEMPTS) {
            throw new IllegalArgumentException("Invalid request timing");
        }
        if (jsonBody != null) {
            if (jsonBody.isEmpty() || JsonValues.utf8Size(jsonBody) > MAX_BODY_BYTES) {
                throw new IllegalArgumentException("Invalid JSON body size");
            }
            JsonValues.parse(jsonBody);
        }
        this.jsonBody = jsonBody;
        this.createdAtEpochMs = createdAtEpochMs;
        this.attemptCount = attemptCount;
        this.persistedKey = persistedKey;
    }

    public static NativeRequest mutation(String method, String path, String jsonBody) {
        return new NativeRequest(UUID.randomUUID().toString(), jsonBody, method, path,
                System.currentTimeMillis(), 0);
    }

    /** Restores authenticated queue rows, including the exact nb-* keys used by older web outboxes. */
    public static NativeRequest persisted(String idempotencyKey, String jsonBody, String method, String path,
                                          long createdAtEpochMs, int attemptCount) {
        return new NativeRequest(idempotencyKey, jsonBody, method, path, createdAtEpochMs, attemptCount, true);
    }

    public NativeRequest withAttempts(int attemptCount) {
        return new NativeRequest(idempotencyKey, jsonBody, method, path, createdAtEpochMs, attemptCount, persistedKey);
    }

    public String idempotencyKey() { return idempotencyKey; }
    public String jsonBody() { return jsonBody; }
    public String method() { return method; }
    public String path() { return path; }
    public long createdAtEpochMs() { return createdAtEpochMs; }
    public int attemptCount() { return attemptCount; }
    public boolean isMutation() { return !"GET".equals(method) && !"HEAD".equals(method) && !"OPTIONS".equals(method); }

    @Override public boolean equals(Object other) {
        if (!(other instanceof NativeRequest)) return false;
        NativeRequest that = (NativeRequest) other;
        return idempotencyKey.equals(that.idempotencyKey) && method.equals(that.method)
                && path.equals(that.path) && createdAtEpochMs == that.createdAtEpochMs
                && attemptCount == that.attemptCount && (jsonBody == null ? that.jsonBody == null : jsonBody.equals(that.jsonBody));
    }

    @Override public int hashCode() {
        int result = idempotencyKey.hashCode();
        result = 31 * result + (jsonBody == null ? 0 : jsonBody.hashCode());
        result = 31 * result + method.hashCode();
        result = 31 * result + path.hashCode();
        result = 31 * result + (int) (createdAtEpochMs ^ (createdAtEpochMs >>> 32));
        return 31 * result + attemptCount;
    }

    /** Body is intentionally omitted: callers may safely log request metadata. */
    @Override public String toString() {
        return "NativeRequest{" + method + " " + path + ", key=" + idempotencyKey
                + ", attempts=" + attemptCount + ", bodyBytes=" + (jsonBody == null ? 0 : JsonValues.utf8Size(jsonBody)) + '}';
    }

    private static String normalizeMethod(String method) {
        if (method == null) throw new IllegalArgumentException("Missing HTTP method");
        String normalized = method.toUpperCase(Locale.ROOT);
        if (!METHODS.contains(normalized)) throw new IllegalArgumentException("Unsupported HTTP method");
        return normalized;
    }

    private static String normalizeKey(String raw, boolean allowLegacyWebKey) {
        if (raw == null) throw new IllegalArgumentException("Missing idempotency key");
        if (allowLegacyWebKey && raw.matches("nb-[A-Za-z0-9][A-Za-z0-9._-]{0,116}")) return raw;
        if (raw.length() != 36) throw new IllegalArgumentException("Missing idempotency key");
        try {
            UUID uuid = UUID.fromString(raw);
            String canonical = uuid.toString();
            if (!canonical.equalsIgnoreCase(raw)) throw new IllegalArgumentException("Non-canonical idempotency key");
            if (uuid.getMostSignificantBits() == 0 && uuid.getLeastSignificantBits() == 0) {
                throw new IllegalArgumentException("Nil idempotency key");
            }
            return allowLegacyWebKey ? raw : canonical;
        } catch (IllegalArgumentException exc) {
            throw new IllegalArgumentException("Idempotency key must be a stable UUID", exc);
        }
    }
}
