package com.namastebuddha.app;

import com.namastebuddha.app.core.relay.DeviceDeltaBatch;
import com.namastebuddha.app.core.relay.RelayState;

import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

/** Converts the encrypted Android store's immutable models to the host-testable relay contract. */
public final class RelayStateAdapter implements RelayState {
    private final RelayStateStore store;
    private EncryptedMutationQueue queue;

    public RelayStateAdapter(RelayStateStore store) {
        if (store == null) throw new NullPointerException("store");
        this.store = store;
    }

    public void setMutationQueue(EncryptedMutationQueue queue) {
        if (queue != null && !queue.scope().equals(queueScope)) throw new IllegalArgumentException("Queue scope mismatch");
        this.queue = queue;
        this.queueScope = queue == null ? null : queue.scope();
    }
    private String queueScope;

    public void saveCredentials(String scope, RelayStateStore.CredentialRecord credentials) {
        store.saveCredentials(scope, credentials);
    }

    public void clearCredentials(String scope) { store.clearCredentials(scope); }

    @Override public Credentials credentials(String scope) {
        RelayStateStore.CredentialRecord stored = store.loadCredentials(scope);
        if (stored == null) return null;
        return new Credentials(stored.getDeviceId(), stored.getUserId(), stored.getKeyId(),
                stored.getIssuedAt(), stored.getExpiresAt(), stored.getUploadSecret(), stored.getAckKeyId(),
                stored.getAckIssuedAt(), stored.getAckExpiresAt(), stored.getAckSecret(), stored.getEnvelopeJson());
    }

    @Override public List<OutboundJournal> pendingJournals(String scope) {
        List<RelayStateStore.OutboundJournal> stored = store.pendingJournals(scope);
        List<OutboundJournal> result = new ArrayList<OutboundJournal>(stored.size());
        for (RelayStateStore.OutboundJournal journal : stored) result.add(convert(journal));
        return Collections.unmodifiableList(result);
    }

    @Override public OutboundJournal journal(String scope, String journalId) {
        return convert(store.getJournal(scope, journalId));
    }

    @Override public boolean putJournal(String scope, OutboundJournal journal) {
        return journal != null && store.putJournal(scope, new RelayStateStore.OutboundJournal(
                journal.journalId(), journal.sequence(), journal.createdAt(), journal.signedJson(),
                journal.state(), journal.attempts(), journal.nextAttempt(), journal.lastCode(),
                journal.uploadedAt()));
    }

    @Override public boolean markUploaded(String scope, String journalId, long uploadedAt) {
        return store.markJournalUploaded(scope, journalId, uploadedAt);
    }

    @Override public boolean completeJournal(String scope, String journalId, String terminalStatus,
                                             long completedAt) {
        return store.completeJournal(scope, journalId, terminalStatus, completedAt);
    }

    @Override public boolean failJournal(String scope, String journalId, int attempts, long nextAttempt,
                                         String safeCode) {
        return store.markJournalFailure(scope, journalId, attempts, nextAttempt, safeCode);
    }

    @Override public boolean saveAcknowledgement(String scope, String journalId, byte[] rawJson,
                                                  long receivedAt) {
        return store.saveJournalReceipt(scope, journalId, rawJson, receivedAt);
    }

    @Override public long nextJournalSequence(String scope) {
        return store.nextJournalSequence(scope);
    }

    @Override public boolean completeJournalAtomically(String scope, String journalId, byte[] rawJson,
                                                       String terminalStatus, long receivedAt) {
        if (queue != null && scope.equals(queue.scope())) {
            return store.completeJournalWithQueue(scope, journalId, rawJson, terminalStatus, receivedAt, queue);
        }
        return RelayState.super.completeJournalAtomically(scope, journalId, rawJson, terminalStatus, receivedAt);
    }

    @Override public boolean hasAcknowledgement(String scope, String journalId) {
        return store.hasAcknowledgement(scope, journalId);
    }

    @Override public long cursor(String scope) {
        return store.deltaCursor(scope);
    }

    @Override public boolean saveCursor(String scope, long cursor) {
        return store.saveDeltaCursor(scope, cursor);
    }

    @Override public String baselineState(String scope) {
        return store.baselineState(scope);
    }

    @Override public boolean saveBaselineState(String scope, String stateJson) {
        return store.saveBaselineState(scope, stateJson);
    }

    @Override public boolean applyBatch(String scope, DeviceDeltaBatch batch, byte[] rawJson) {
        return rawJson != null && store.applyBatch(scope, batch,
                new String(rawJson, StandardCharsets.UTF_8));
    }

    @Override public boolean applyBaselineGeneration(String scope, List<byte[]> rawPages) {
        return rawPages != null && store.applyBaselineGeneration(scope, rawPages);
    }

    private static OutboundJournal convert(RelayStateStore.OutboundJournal stored) {
        if (stored == null) return null;
        return new OutboundJournal(stored.getJournalId(), stored.getSequence(), stored.getCreatedAt(),
                stored.getExactSignedJson(), stored.getState(), stored.getAttempts(),
                stored.getNextAttempt(), stored.getLastCode(), stored.getUploadedAt());
    }
}
