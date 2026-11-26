package com.namastebuddha.app.core;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

/** Host-test queue with the same serialized restart contract as the encrypted Android adapter. */
public final class InMemoryMutationQueue implements DurableMutationQueue {
    private final String scope;
    private String existingRaw;
    private final List<QueuedMutation> entries;

    public InMemoryMutationQueue(String scope) {
        this(scope, QueueCodec.emptyDocument());
    }

    public InMemoryMutationQueue(String scope, String serialized) {
        if (scope == null || !scope.matches("v1:[0-9a-f]{64}")) throw new IllegalArgumentException("Invalid queue scope");
        this.scope = scope;
        this.existingRaw = serialized == null || serialized.isEmpty() ? QueueCodec.emptyDocument() : serialized;
        this.entries = new ArrayList<QueuedMutation>(QueueCodec.decodeNative(existingRaw));
    }

    @Override public synchronized String scope() { return scope; }

    @Override public synchronized List<QueuedMutation> snapshot() {
        return Collections.unmodifiableList(new ArrayList<QueuedMutation>(entries));
    }

    @Override public synchronized int importLegacy(List<NativeRequest> requests) {
        List<QueuedMutation> migrated = new ArrayList<QueuedMutation>(QueueCodec.decodeLegacy(existingRaw));
        for (NativeRequest request : requests) migrated.add(QueuedMutation.pending(request));
        int imported = 0;
        for (QueuedMutation item : migrated) {
            QueuedMutation existing = findByKey(item.idempotencyKey());
            if (existing != null) {
                if (!sameContent(existing.request(), item.request())) throw new DurableMutationQueue.QueueException("Idempotency key was reused for different content");
                continue;
            }
            if (!ReplayEngine.isServerIdempotent(item.request())) {
                item = item.outcome(item.request().attemptCount(), QueuedMutation.Status.BLOCKED, 0L,
                        "Route lacks proven server idempotency");
            }
            if (entries.size() >= QueueCodec.MAX_ITEMS) throw new DurableMutationQueue.QueueCapacityException("Native queue is full");
            entries.add(item);
            imported++;
        }
        existingRaw = QueueCodec.encode(entries, existingRaw);
        return imported;
    }

    @Override public synchronized QueuedMutation enqueue(NativeRequest request) {
        if (request == null || !request.isMutation()) throw new IllegalArgumentException("Only mutations can be queued");
        for (QueuedMutation existing : entries) {
            if (existing.idempotencyKey().equals(request.idempotencyKey())) {
                if (!sameContent(existing.request(), request)) {
                    throw new DurableMutationQueue.QueueException("Idempotency key was reused for different content");
                }
                return existing;
            }
        }
        if (entries.size() >= QueueCodec.MAX_ITEMS) throw new DurableMutationQueue.QueueCapacityException("Native queue is full");
        QueuedMutation entry = QueuedMutation.pending(request);
        entries.add(entry);
        try { QueueCodec.encode(entries, existingRaw); }
        catch (RuntimeException exc) { entries.remove(entry); throw exc; }
        return entry;
    }

    @Override public synchronized boolean acknowledge(QueuedMutation expected) {
        int index = entries.indexOf(expected);
        if (index < 0) return false;
        QueuedMutation removed = entries.remove(index);
        try { QueueCodec.encode(entries, existingRaw); }
        catch (RuntimeException exc) { entries.add(index, removed); throw exc; }
        return true;
    }

    @Override public synchronized boolean defer(QueuedMutation expected, QueuedMutation updated) {
        int index = entries.indexOf(expected);
        if (index < 0 || updated == null || !sameContent(expected.request(), updated.request())) return false;
        QueuedMutation previous = entries.set(index, updated);
        try { QueueCodec.encode(entries, existingRaw); }
        catch (RuntimeException exc) { entries.set(index, previous); throw exc; }
        return true;
    }

    /** Serialize all state needed to construct a new queue after a process restart. */
    public synchronized String serialize() {
        return QueueCodec.encode(entries, existingRaw);
    }

    private QueuedMutation findByKey(String key) {
        for (QueuedMutation entry : entries) if (entry.idempotencyKey().equals(key)) return entry;
        return null;
    }

    private static boolean sameContent(NativeRequest first, NativeRequest second) {
        return first.idempotencyKey().equals(second.idempotencyKey())
                && first.method().equals(second.method()) && first.path().equals(second.path())
                && first.createdAtEpochMs() == second.createdAtEpochMs()
                && (first.jsonBody() == null ? second.jsonBody() == null : first.jsonBody().equals(second.jsonBody()));
    }
}
