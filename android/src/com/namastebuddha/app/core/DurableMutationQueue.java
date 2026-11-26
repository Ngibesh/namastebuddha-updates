package com.namastebuddha.app.core;

import java.util.List;

/** Scoped durable FIFO. Every read-modify-write operation must be atomic in the backing store. */
public interface DurableMutationQueue {
    String scope();

    /** Native records in enqueue order. Call importLegacy before exposing a migrated snapshot. */
    List<QueuedMutation> snapshot();

    /** Atomically imports legacy/web requests once, preserving their original keys and creation times. */
    int importLegacy(List<NativeRequest> requests);

    /** Idempotent by request key; a reused key with different content is rejected. */
    QueuedMutation enqueue(NativeRequest request);

    /** Compare-and-remove: false means the expected record changed or was already acknowledged. */
    boolean acknowledge(QueuedMutation expected);

    /** Compare-and-update used for retry/backoff and durable validation/auth/permission failures. */
    boolean defer(QueuedMutation expected, QueuedMutation updated);

    default boolean hasReplayableItems() {
        for (QueuedMutation item : snapshot()) {
            if (item.status() != QueuedMutation.Status.BLOCKED) return true;
        }
        return false;
    }

    class QueueException extends RuntimeException {
        private static final long serialVersionUID = 1L;
        public QueueException(String message) { super(message); }
        public QueueException(String message, Throwable cause) { super(message, cause); }
    }

    final class QueueCapacityException extends QueueException {
        private static final long serialVersionUID = 1L;
        public QueueCapacityException(String message) { super(message); }
    }
}
