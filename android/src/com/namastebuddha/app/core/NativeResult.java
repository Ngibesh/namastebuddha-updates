package com.namastebuddha.app.core;

import java.text.SimpleDateFormat;
import java.util.Collections;
import java.util.Date;
import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;
import java.util.TimeZone;

/** Immutable bounded HTTP result. Response bodies are never included in toString or logs. */
public final class NativeResult {
    public static final int MAX_RESPONSE_BYTES = 1024 * 1024;
    private final int statusCode;
    private final String body;
    private final Map<String, String> headers;
    private final boolean idempotentReplay;

    public NativeResult(int statusCode, String body, Map<String, String> headers) {
        if (statusCode < 100 || statusCode > 599) throw new IllegalArgumentException("Invalid HTTP status");
        if (body != null && JsonValues.utf8Size(body) > MAX_RESPONSE_BYTES) {
            throw new IllegalArgumentException("HTTP response is too large");
        }
        this.statusCode = statusCode;
        this.body = body;
        Map<String, String> copy = new LinkedHashMap<String, String>();
        if (headers != null) {
            for (Map.Entry<String, String> entry : headers.entrySet()) {
                if (entry.getKey() != null && entry.getValue() != null) copy.put(entry.getKey(), entry.getValue());
            }
        }
        this.headers = Collections.unmodifiableMap(copy);
        this.idempotentReplay = replayHeader() || replayBody();
    }

    public int statusCode() { return statusCode; }
    public String body() { return body; }
    public Map<String, String> headers() { return headers; }
    public boolean isAcknowledged() { return statusCode >= 200 && statusCode < 300; }
    public boolean isIdempotentReplay() { return idempotentReplay; }

    /**
     * A valid Retry-After delay in milliseconds, or -1 when absent/invalid/overflowing.
     * Both RFC delta-seconds and IMF-fixdate HTTP-date values are supported. Callers must cap this value.
     */
    public long retryAfterDelayMs(long nowEpochMs) {
        if (nowEpochMs < 0) throw new IllegalArgumentException("Invalid retry clock");
        String raw = header("retry-after");
        if (raw == null) return -1L;
        raw = raw.trim();
        if (raw.isEmpty()) return -1L;
        if (isAsciiDigits(raw)) {
            long seconds;
            try { seconds = Long.parseLong(raw); }
            catch (NumberFormatException overflow) { return -1L; }
            if (seconds > Long.MAX_VALUE / 1000L) return -1L;
            return seconds * 1000L;
        }
        SimpleDateFormat format = new SimpleDateFormat("EEE, dd MMM yyyy HH:mm:ss 'GMT'", Locale.US);
        format.setTimeZone(TimeZone.getTimeZone("GMT"));
        format.setLenient(false);
        try {
            java.text.ParsePosition position = new java.text.ParsePosition(0);
            Date date = format.parse(raw, position);
            if (date == null || position.getIndex() != raw.length()) return -1L;
            long target = date.getTime();
            if (target < 0 || target - nowEpochMs < 0) return -1L;
            return target - nowEpochMs;
        } catch (IllegalArgumentException | ArrayIndexOutOfBoundsException invalidDate) {
            return -1L;
        }
    }

    private String header(String lowerName) {
        String found = null;
        for (Map.Entry<String, String> entry : headers.entrySet()) {
            if (lowerName.equals(entry.getKey().toLowerCase(Locale.ROOT))) {
                if (found != null) return null; // Ambiguous repeated header: use exponential backoff.
                found = entry.getValue();
            }
        }
        return found;
    }

    private static boolean isAsciiDigits(String raw) {
        if (raw.isEmpty()) return false;
        for (int i = 0; i < raw.length(); i++) {
            if (raw.charAt(i) < '0' || raw.charAt(i) > '9') return false;
        }
        return true;
    }

    @Override public String toString() {
        return "NativeResult{HTTP " + statusCode + ", idempotentReplay=" + idempotentReplay + '}';
    }

    private boolean replayHeader() {
        for (Map.Entry<String, String> entry : headers.entrySet()) {
            String name = entry.getKey().toLowerCase(java.util.Locale.ROOT);
            if (("idempotency-replayed".equals(name) || "x-idempotent-replay".equals(name))
                    && "true".equalsIgnoreCase(entry.getValue().trim())) return true;
        }
        return false;
    }

    @SuppressWarnings("unchecked")
    private boolean replayBody() {
        if (body == null || body.isEmpty()) return false;
        try {
            Object parsed = JsonValues.parse(body);
            if (!(parsed instanceof Map)) return false;
            Map<String, Object> object = (Map<String, Object>) parsed;
            for (String key : new String[]{"idempotent_replay", "replayed", "duplicate"}) {
                if (Boolean.TRUE.equals(object.get(key))) return true;
            }
            return "duplicate".equalsIgnoreCase(String.valueOf(object.get("status")))
                    || "replay".equalsIgnoreCase(String.valueOf(object.get("status")));
        } catch (RuntimeException ignored) {
            return false;
        }
    }
}
