package com.namastebuddha.app.core;

/** Immutable queue snapshot. Status changes create a new value and retain the original request key/body/time. */
public final class QueuedMutation {
    public enum Status {
        PENDING("LOCAL_PENDING"), RETRY_WAIT("RETRYING"), BLOCKED("NEEDS_REVIEW");
        private final String wireName;
        Status(String wireName) { this.wireName = wireName; }
        public String wireName() { return wireName; }
        static Status fromWire(String raw) {
            for (Status status : values()) if (status.wireName.equals(raw)) return status;
            throw new IllegalArgumentException("Invalid queue status");
        }
    }

    private static final int MAX_ERROR_LENGTH = 160;
    private final NativeRequest request;
    private final Status status;
    private final long nextAttemptAtEpochMs;
    private final String lastError;

    public QueuedMutation(NativeRequest request, Status status, long nextAttemptAtEpochMs, String lastError) {
        if (request == null || status == null || nextAttemptAtEpochMs < 0) {
            throw new IllegalArgumentException("Invalid queued mutation");
        }
        this.request = request;
        this.status = status;
        this.nextAttemptAtEpochMs = nextAttemptAtEpochMs;
        this.lastError = safeError(lastError);
    }

    public static QueuedMutation pending(NativeRequest request) {
        return new QueuedMutation(request, Status.PENDING, 0L, "");
    }

    public QueuedMutation outcome(int attempts, Status status, long nextAttemptAtEpochMs, String error) {
        return new QueuedMutation(request.withAttempts(attempts), status, nextAttemptAtEpochMs, error);
    }

    public NativeRequest request() { return request; }
    public Status status() { return status; }
    public long nextAttemptAtEpochMs() { return nextAttemptAtEpochMs; }
    public String lastError() { return lastError; }
    public String idempotencyKey() { return request.idempotencyKey(); }

    @Override public String toString() {
        return "QueuedMutation{" + request.method() + " " + request.path() + ", key=" + idempotencyKey()
                + ", status=" + status + ", attempts=" + request.attemptCount() + '}';
    }

    @Override public boolean equals(Object other) {
        if (!(other instanceof QueuedMutation)) return false;
        QueuedMutation that = (QueuedMutation) other;
        return request.equals(that.request) && status == that.status
                && nextAttemptAtEpochMs == that.nextAttemptAtEpochMs && lastError.equals(that.lastError);
    }

    @Override public int hashCode() {
        return 31 * (31 * request.hashCode() + status.hashCode())
                + (int) (nextAttemptAtEpochMs ^ (nextAttemptAtEpochMs >>> 32)) + lastError.hashCode();
    }

    private static String safeError(String error) {
        if (error == null) return "";
        int end = Math.min(error.length(), MAX_ERROR_LENGTH);
        if (end > 0 && Character.isHighSurrogate(error.charAt(end - 1))
                && end < error.length() && Character.isLowSurrogate(error.charAt(end))) end--;
        StringBuilder safe = new StringBuilder();
        for (int i = 0; i < end; i++) {
            char c = error.charAt(i);
            if (Character.isHighSurrogate(c)) {
                if (i + 1 < end && Character.isLowSurrogate(error.charAt(i + 1))) {
                    safe.append(c).append(error.charAt(++i));
                } else safe.append(' ');
            } else if (Character.isLowSurrogate(c) || c < 0x20 || c == 0x7F) safe.append(' ');
            else safe.append(c);
        }
        return safe.toString();
    }
}
