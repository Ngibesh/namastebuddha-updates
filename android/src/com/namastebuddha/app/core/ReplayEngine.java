package com.namastebuddha.app.core;

import java.io.IOException;
import java.util.List;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * Ordered, single-drain replay engine. Retry waits and real validation/auth failures block later work.
 * Strict mode skips unproven routes, retaining them as BLOCKED review items without blocking supported work.
 * Valid Retry-After values replace exponential delay and are capped at {@link #MAX_RETRY_AFTER_MS} (15 minutes).
 */
public final class ReplayEngine {
    public static final long MAX_RETRY_AFTER_MS = 15L * 60L * 1000L;
    public enum StopReason {
        EMPTY, BUSY, NO_IDENTITY, IDENTITY_CHANGED, SCOPE_MISMATCH, RETRY_WAIT, BLOCKED,
        UNPROVEN_IDEMPOTENCY, INTERRUPTED, QUEUE_FAILURE, QUEUE_CHANGED
    }

    public static final class ReplayReport {
        private final int attempted;
        private final int acknowledged;
        private final int retryScheduled;
        private final int blocked;
        private final StopReason reason;

        public ReplayReport(int attempted, int acknowledged, int retryScheduled, int blocked, StopReason reason) {
            if (attempted < 0 || acknowledged < 0 || retryScheduled < 0 || blocked < 0 || reason == null) {
                throw new IllegalArgumentException("Invalid replay report");
            }
            this.attempted = attempted;
            this.acknowledged = acknowledged;
            this.retryScheduled = retryScheduled;
            this.blocked = blocked;
            this.reason = reason;
        }

        public int attempted() { return attempted; }
        public int acknowledged() { return acknowledged; }
        public int retryScheduled() { return retryScheduled; }
        public int blocked() { return blocked; }
        public StopReason reason() { return reason; }

        @Override public String toString() {
            return "ReplayReport{attempted=" + attempted + ", acknowledged=" + acknowledged
                    + ", retryScheduled=" + retryScheduled + ", blocked=" + blocked + ", reason=" + reason + '}';
        }
    }

    private final DurableMutationQueue queue;
    private final CredentialSupplier credentials;
    private final HttpClient http;
    private final Clock clock;
    private final ExponentialBackoff backoff;
    private final boolean enforceServerIdempotency;
    private final AtomicBoolean draining = new AtomicBoolean(false);

    public ReplayEngine(DurableMutationQueue queue, CredentialSupplier credentials, HttpClient http) {
        this(queue, credentials, http, false);
    }

    public ReplayEngine(DurableMutationQueue queue, CredentialSupplier credentials, HttpClient http,
                        boolean enforceServerIdempotency) {
        this(queue, credentials, http, new SystemClock(), new ExponentialBackoff(1000L, 60000L), enforceServerIdempotency);
    }

    public ReplayEngine(DurableMutationQueue queue, CredentialSupplier credentials, HttpClient http,
                        Clock clock, ExponentialBackoff backoff) {
        this(queue, credentials, http, clock, backoff, false);
    }

    public ReplayEngine(DurableMutationQueue queue, CredentialSupplier credentials, HttpClient http,
                        Clock clock, ExponentialBackoff backoff, boolean enforceServerIdempotency) {
        if (queue == null || credentials == null || http == null || clock == null || backoff == null) {
            throw new NullPointerException("Replay dependency");
        }
        this.queue = queue;
        this.credentials = credentials;
        this.http = http;
        this.clock = clock;
        this.backoff = backoff;
        this.enforceServerIdempotency = enforceServerIdempotency;
    }

    /** Exact routes whose server implementation persists and returns the original idempotency key. */
    public static boolean isServerIdempotent(NativeRequest request) {
        if (request == null || !"POST".equals(request.method())) return false;
        String path = request.path();
        return "/api/students".equals(path) || "/api/enrollments".equals(path)
                || "/api/payments".equals(path) || "/api/billing".equals(path);
    }

    public ReplayReport drain() {
        if (!draining.compareAndSet(false, true)) return report(0, 0, 0, 0, StopReason.BUSY);
        try { return drainOrdered(); }
        finally { draining.set(false); }
    }

    private ReplayReport drainOrdered() {
        List<QueuedMutation> items;
        try { items = queue.snapshot(); }
        catch (RuntimeException ignored) { return report(0, 0, 0, 0, StopReason.QUEUE_FAILURE); }
        if (items.isEmpty()) return report(0, 0, 0, 0, StopReason.EMPTY);
        int attempted = 0, acknowledged = 0, retries = 0, blocked = 0;
        boolean skippedUnproven = false;
        NativeIdentity drainIdentity = null;
        for (QueuedMutation item : items) {
            if (Thread.currentThread().isInterrupted()) return report(attempted, acknowledged, retries, blocked, StopReason.INTERRUPTED);
            if (enforceServerIdempotency && !isServerIdempotent(item.request())) {
                QueuedMutation updated = blockUnproven(item);
                if (!updated.equals(item) && !defer(item, updated)) {
                    return report(attempted, acknowledged, retries, blocked, StopReason.QUEUE_CHANGED);
                }
                blocked++;
                skippedUnproven = true;
                continue;
            }
            if (item.status() == QueuedMutation.Status.BLOCKED) {
                return report(attempted, acknowledged, retries, blocked, StopReason.BLOCKED);
            }
            if (item.nextAttemptAtEpochMs() > clock.now()) {
                return report(attempted, acknowledged, retries, blocked, StopReason.RETRY_WAIT);
            }
            NativeIdentity current;
            try { current = credentials.current(); }
            catch (RuntimeException ignored) { return report(attempted, acknowledged, retries, blocked, StopReason.NO_IDENTITY); }
            if (current == null) return report(attempted, acknowledged, retries, blocked, StopReason.NO_IDENTITY);
            if (!queue.scope().equals(current.scope())) {
                return report(attempted, acknowledged, retries, blocked, StopReason.SCOPE_MISMATCH);
            }
            if (drainIdentity == null) drainIdentity = current;
            else if (!drainIdentity.sameIdentity(current)) {
                return report(attempted, acknowledged, retries, blocked, StopReason.IDENTITY_CHANGED);
            }
            attempted++;
            NativeResult result;
            try {
                result = http.execute(current.base(), item.request(), current.token());
            } catch (IOException failure) {
                if (!unchangedAfterSend(drainIdentity)) {
                    return report(attempted, acknowledged, retries, blocked,
                            currentIdentity() == null ? StopReason.NO_IDENTITY : StopReason.IDENTITY_CHANGED);
                }
                int nextAttempt = increment(item.request().attemptCount());
                QueuedMutation updated = item.outcome(nextAttempt, QueuedMutation.Status.RETRY_WAIT,
                        safeNextTime(backoff.delayForAttempt(nextAttempt)), "No connection or server failure");
                if (!defer(item, updated)) return report(attempted, acknowledged, retries, blocked, StopReason.QUEUE_CHANGED);
                retries++;
                return report(attempted, acknowledged, retries, blocked, StopReason.RETRY_WAIT);
            }
            if (!unchangedAfterSend(drainIdentity)) {
                return report(attempted, acknowledged, retries, blocked,
                        currentIdentity() == null ? StopReason.NO_IDENTITY : StopReason.IDENTITY_CHANGED);
            }
            if (result.isAcknowledged()) {
                if (!acknowledge(item)) return report(attempted, acknowledged, retries, blocked, StopReason.QUEUE_CHANGED);
                acknowledged++;
                continue;
            }
            int nextAttempt = increment(item.request().attemptCount());
            boolean transientFailure = result.statusCode() >= 500 || result.statusCode() == 408 || result.statusCode() == 429;
            QueuedMutation.Status status = transientFailure ? QueuedMutation.Status.RETRY_WAIT : QueuedMutation.Status.BLOCKED;
            long nextAt = transientFailure ? retryNextTime(result, nextAttempt) : 0L;
            QueuedMutation updated = item.outcome(nextAttempt, status, nextAt, "HTTP " + result.statusCode());
            if (!defer(item, updated)) return report(attempted, acknowledged, retries, blocked, StopReason.QUEUE_CHANGED);
            if (transientFailure) {
                retries++;
                return report(attempted, acknowledged, retries, blocked, StopReason.RETRY_WAIT);
            }
            blocked++;
            return report(attempted, acknowledged, retries, blocked, StopReason.BLOCKED);
        }
        return report(attempted, acknowledged, retries, blocked,
                skippedUnproven ? StopReason.UNPROVEN_IDEMPOTENCY : StopReason.EMPTY);
    }

    private static QueuedMutation blockUnproven(QueuedMutation item) {
        if (item.status() == QueuedMutation.Status.BLOCKED) return item;
        return item.outcome(item.request().attemptCount(), QueuedMutation.Status.BLOCKED,
                item.nextAttemptAtEpochMs(), item.lastError());
    }

    private long retryNextTime(NativeResult result, int nextAttempt) {
        long now = clock.now();
        long delay = backoff.delayForAttempt(nextAttempt);
        long serverDelay = result.retryAfterDelayMs(now);
        if (serverDelay >= 0) delay = Math.min(serverDelay, MAX_RETRY_AFTER_MS);
        return now > Long.MAX_VALUE - delay ? Long.MAX_VALUE : now + delay;
    }

    private boolean unchangedAfterSend(NativeIdentity expected) {
        NativeIdentity current = currentIdentity();
        return current != null && expected.sameIdentity(current);
    }

    private NativeIdentity currentIdentity() {
        try { return credentials.current(); }
        catch (RuntimeException ignored) { return null; }
    }

    private boolean acknowledge(QueuedMutation item) {
        try { return queue.acknowledge(item); }
        catch (RuntimeException ignored) { return false; }
    }

    private boolean defer(QueuedMutation expected, QueuedMutation updated) {
        try { return queue.defer(expected, updated); }
        catch (RuntimeException ignored) { return false; }
    }

    private long safeNextTime(long delay) {
        long now = clock.now();
        return now > Long.MAX_VALUE - delay ? Long.MAX_VALUE : now + delay;
    }

    private static int increment(int attempts) {
        return attempts == NativeRequest.MAX_ATTEMPTS ? attempts : attempts + 1;
    }

    private static ReplayReport report(int attempted, int acknowledged, int retries, int blocked, StopReason reason) {
        return new ReplayReport(attempted, acknowledged, retries, blocked, reason);
    }
}
