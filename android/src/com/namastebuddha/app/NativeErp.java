package com.namastebuddha.app;

import android.content.Context;

import com.namastebuddha.app.core.DurableMutationQueue;
import com.namastebuddha.app.core.NativeIdentity;
import com.namastebuddha.app.core.NativeRequest;
import com.namastebuddha.app.core.QueuedMutation;
import com.namastebuddha.app.core.ReplayEngine;
import com.namastebuddha.app.core.relay.RelaySyncEngine;

import java.util.LinkedHashMap;
import java.util.Map;

import java.util.Collections;
import java.util.List;
import java.util.concurrent.atomic.AtomicBoolean;

/** Scope-checked native ERP outbox entry point. Call disk/network methods off the main thread. */
public final class NativeErp {
    static final String DROP_JOURNALED = "relay_journal_locked";
    private static NativeErp instance;
    private final Context appContext;
    private final VerifiedCredentialSupplier credentials;
    private final OneDriveRelayCoordinator relay;
    private final AtomicBoolean draining = new AtomicBoolean(false);
    private DurableMutationQueue queue;
    private String queueScope;
    private final Map<String, Object> relayStatus = new LinkedHashMap<String, Object>();

    private NativeErp(Context context) {
        this(new NativeCredentialSupplier(context), OneDriveRelayCoordinator.get(context),
                context.getApplicationContext());
    }

    NativeErp(VerifiedCredentialSupplier credentials, OneDriveRelayCoordinator relay, Context appContext) {
        if (credentials == null || relay == null) throw new NullPointerException("native relay dependency");
        this.appContext = appContext == null ? null : appContext.getApplicationContext();
        this.credentials = credentials;
        this.relay = relay;
    }

    interface VerifiedCredentialSupplier extends com.namastebuddha.app.core.CredentialSupplier {
        String verifiedUserId();
    }

    public static synchronized NativeErp get(Context context) {
        if (context == null) throw new NullPointerException("context");
        if (instance == null) instance = new NativeErp(context);
        return instance;
    }

    public QueuedMutation enqueue(NativeRequest request) {
        NativeIdentity identity = credentials.current();
        return enqueue(request, identity == null ? null : identity.scope());
    }

    public QueuedMutation enqueue(NativeRequest request, String expectedScope) {
        synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
            NativeIdentity identity = identityFor(expectedScope);
            if (request == null || !request.isMutation()) throw new IllegalArgumentException("Only mutations can be queued");
            if (!ReplayEngine.isServerIdempotent(request)) {
                throw new IllegalArgumentException("Route lacks proven server idempotency");
            }
            DurableMutationQueue currentQueue = queueFor(identity.scope());
            QueuedMutation entry = currentQueue.enqueue(request);
            scheduleAccordingToQueue(currentQueue, identity.scope());
            return entry;
        }
    }

    /** Current identity's durable items, including validation/auth/permission failures requiring review. */
    public List<QueuedMutation> pending() {
        NativeIdentity identity = credentials.current();
        return pending(identity == null ? null : identity.scope());
    }

    public List<QueuedMutation> pending(String expectedScope) {
        synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
            NativeIdentity identity = identityFor(expectedScope);
            DurableMutationQueue currentQueue = queueFor(identity.scope());
            currentQueue.importLegacy(Collections.<NativeRequest>emptyList());
            List<QueuedMutation> entries = currentQueue.snapshot();
            scheduleAccordingToQueue(currentQueue, identity.scope());
            return entries;
        }
    }

    public ReplayEngine.ReplayReport replay() throws Exception {
        NativeIdentity identity = credentials.current();
        if (identity == null) return report(ReplayEngine.StopReason.NO_IDENTITY);
        return replay(identity.scope());
    }

    public ReplayEngine.ReplayReport replay(String expectedScope) throws Exception {
        DurableMutationQueue currentQueue;
        NativeIdentity identity;
        String userId;
        synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
            identity = identityFor(expectedScope);
            userId = credentials.verifiedUserId();
            if (userId == null) return report(ReplayEngine.StopReason.NO_IDENTITY);
            currentQueue = queueFor(identity.scope());
            currentQueue.importLegacy(Collections.<NativeRequest>emptyList());
        }
        if (!draining.compareAndSet(false, true)) {
            return new ReplayEngine.ReplayReport(0, 0, 0, 0, ReplayEngine.StopReason.BUSY);
        }
        try {
            RelaySyncEngine.Report relay = this.relay.replay(identity, userId, currentQueue);
            relayStatus.clear();
            relayStatus.put("uploaded", relay.uploaded());
            relayStatus.put("acknowledged", relay.acknowledged());
            relayStatus.put("applied_changes", relay.appliedChanges());
            relayStatus.put("errors", relay.errors());
            relayStatus.put("stop_reason", relay.stopReason() == null ? "" : relay.stopReason());
            relayStatus.put("cache_projection", "detail_rows_atomic_list_caches_invalidated");
            synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
                scheduleAccordingToQueue(currentQueue, expectedScope);
            }
            int pending = 0, blocked = 0;
            for (QueuedMutation item : currentQueue.snapshot()) {
                if (item.status() == QueuedMutation.Status.BLOCKED) blocked++;
                else pending++;
            }
            ReplayEngine.StopReason reason = relay.stopReason() == null
                    ? (pending > 0 ? ReplayEngine.StopReason.RETRY_WAIT : ReplayEngine.StopReason.EMPTY)
                    : relayStopReason(relay.stopReason());
            return new ReplayEngine.ReplayReport(relay.uploaded(), relay.acknowledged(), pending, blocked, reason);
        } catch (RuntimeException unavailable) {
            relayStatus.clear();
            relayStatus.put("stop_reason", "local_store_or_network_failure");
            return report(ReplayEngine.StopReason.QUEUE_FAILURE);
        } finally {
            draining.set(false);
        }
    }

    public boolean retry(String key, String expectedScope) {
        synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
            NativeIdentity identity = identityFor(expectedScope);
            DurableMutationQueue currentQueue = queueFor(identity.scope());
            currentQueue.importLegacy(Collections.<NativeRequest>emptyList());
            QueuedMutation target = findByKey(currentQueue, key);
            if (target == null) return false;
            if (!ReplayEngine.isServerIdempotent(target.request())) {
                throw new IllegalStateException("Route lacks proven server idempotency");
            }
            QueuedMutation updated = target.outcome(target.request().attemptCount(), QueuedMutation.Status.PENDING, 0L, "");
            if (!currentQueue.defer(target, updated)) return false;
            scheduleAccordingToQueue(currentQueue, identity.scope());
            return true;
        }
    }

    public boolean drop(String key, String expectedScope) {
        synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
            NativeIdentity identity = identityFor(expectedScope);
            DurableMutationQueue currentQueue = queueFor(identity.scope());
            currentQueue.importLegacy(Collections.<NativeRequest>emptyList());
            QueuedMutation target = findByKey(currentQueue, key);
            if (target == null) return false;
            relay.assertMutationDroppable(identity, credentials.verifiedUserId(), target.idempotencyKey());
            if (!currentQueue.acknowledge(target)) return false;
            scheduleAccordingToQueue(currentQueue, identity.scope());
            return true;
        }
    }

    public int importLegacy(List<NativeRequest> requests, String expectedScope) {
        synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
            NativeIdentity identity = identityFor(expectedScope);
            DurableMutationQueue currentQueue = queueFor(identity.scope());
            int imported = currentQueue.importLegacy(requests);
            scheduleAccordingToQueue(currentQueue, identity.scope());
            return imported;
        }
    }

    private NativeIdentity identityFor(String expectedScope) {
        NativeIdentity identity = credentials.current();
        if (identity == null) throw new IllegalStateException("No confirmed authenticated ERP origin");
        if (expectedScope == null || !expectedScope.equals(identity.scope())) {
            throw new SecurityException("Native queue caller scope changed");
        }
        return identity;
    }

    private static QueuedMutation findByKey(DurableMutationQueue queue, String key) {
        if (key == null) return null;
        for (QueuedMutation entry : queue.snapshot()) {
            if (entry.idempotencyKey().equals(key)) return entry;
        }
        return null;
    }

    /** Call after authenticated app use; schedules only when the current scope has replayable work. */
    public static void noteAppUse(Context context) {
        try {
            NativeErp nativeErp = get(context);
            synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
                NativeIdentity identity = nativeErp.credentials.current();
                if (identity != null) {
                    DurableMutationQueue currentQueue = nativeErp.queueFor(identity.scope());
                    currentQueue.importLegacy(Collections.<NativeRequest>emptyList());
                    nativeErp.scheduleAccordingToQueue(currentQueue, identity.scope());
                }
            }
        } catch (RuntimeException ignored) {
            // No autostart or credential fallback; a later enqueue/app-use call can schedule again.
        }
    }

    private DurableMutationQueue queueFor(String scope) {
        synchronized (this) {
            if (queue == null || !scope.equals(queueScope)) {
                queue = new EncryptedMutationQueue(appContext, scope);
                queueScope = scope;
            }
            return queue;
        }
    }

    private void scheduleAccordingToQueue(DurableMutationQueue candidate, String expectedScope) {
        try {
            NativeIdentity current = credentials.current();
            if (current == null || !expectedScope.equals(current.scope()) || candidate != queue) return;
            boolean enrolled = RelayStateStore.get(appContext).loadCredentials(expectedScope) != null;
            if (candidate.hasReplayableItems() || enrolled) {
                ReplayJobService.schedule(appContext);
                ReplayJobService.scheduleImmediate(appContext);
            } else {
                ReplayJobService.cancel(appContext);
            }
        } catch (RuntimeException ignored) {
        }
    }

    public Map<String, Object> relayStatus(String expectedScope) {
        synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
            NativeIdentity identity = identityFor(expectedScope);
            Map<String, Object> result = relay.status(identity);
            result.putAll(relayStatus);
            return result;
        }
    }

    public Map<String, Object> relayConnect(String expectedScope) throws Exception {
        NativeIdentity identity;
        String userId;
        synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
            identity = identityFor(expectedScope);
            userId = credentials.verifiedUserId();
            if (userId == null) throw new SecurityException("No verified ERP identity");
        }
        // Device-code OAuth can wait for user interaction; never hold the credential lock across it.
        relay.connect(identity, userId);
        synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
            if (!identity.sameIdentity(identityFor(expectedScope))
                    || !userId.equals(credentials.verifiedUserId())) {
                throw new SecurityException("Relay identity changed before connect status");
            }
            return relayStatus(expectedScope);
        }
    }

    public Map<String, Object> relayEnroll(String expectedScope) throws Exception {
        synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
            NativeIdentity identity = identityFor(expectedScope);
            String userId = credentials.verifiedUserId();
            if (userId == null) throw new SecurityException("No verified ERP identity");
            relay.enroll(identity, userId);
            return relayStatus(expectedScope);
        }
    }

    private static ReplayEngine.StopReason relayStopReason(String code) {
        if ("not_enrolled".equals(code) || "baseline_ambiguous".equals(code)
                || "ack_key_expired".equals(code) || "authorization_error".equals(code)
                || "device_revoked".equals(code) || "envelope_expired".equals(code)) {
            return ReplayEngine.StopReason.BLOCKED;
        }
        if ("retry_wait".equals(code) || "network_error".equals(code) || "local_store_failure".equals(code)) {
            return ReplayEngine.StopReason.RETRY_WAIT;
        }
        return ReplayEngine.StopReason.QUEUE_FAILURE;
    }

    private ReplayEngine.ReplayReport report(ReplayEngine.StopReason reason) {
        return new ReplayEngine.ReplayReport(0, 0, 0, 0, reason);
    }
}
