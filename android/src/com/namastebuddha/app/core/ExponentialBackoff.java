package com.namastebuddha.app.core;

/** Deterministic bounded exponential delay; attempt 1 receives the initial delay. */
public final class ExponentialBackoff {
    private final long initialDelayMs;
    private final long maxDelayMs;

    public ExponentialBackoff(long initialDelayMs, long maxDelayMs) {
        if (initialDelayMs < 100L || maxDelayMs < initialDelayMs || maxDelayMs > 15L * 60L * 1000L) {
            throw new IllegalArgumentException("Invalid backoff bounds");
        }
        this.initialDelayMs = initialDelayMs;
        this.maxDelayMs = maxDelayMs;
    }

    public long delayForAttempt(int attemptCount) {
        if (attemptCount < 1) attemptCount = 1;
        int exponent = Math.min(attemptCount - 1, 30);
        long delay = initialDelayMs;
        for (int i = 0; i < exponent && delay < maxDelayMs; i++) {
            if (delay > maxDelayMs / 2L) return maxDelayMs;
            delay *= 2L;
        }
        return Math.min(delay, maxDelayMs);
    }
}
