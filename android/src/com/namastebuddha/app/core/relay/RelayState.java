package com.namastebuddha.app.core.relay;

import java.util.Arrays;
import java.util.List;

/** Host-testable durable-state contract; Android implements it with encrypted SQLite. */
public interface RelayState {
    Credentials credentials(String scope);
    List<OutboundJournal> pendingJournals(String scope);
    OutboundJournal journal(String scope, String journalId);
    long nextJournalSequence(String scope);
    boolean putJournal(String scope, OutboundJournal journal);
    boolean markUploaded(String scope, String journalId, long uploadedAt);
    boolean completeJournal(String scope, String journalId, String terminalStatus, long completedAt);
    boolean failJournal(String scope, String journalId, int attempts, long nextAttempt, String safeCode);
    boolean saveAcknowledgement(String scope, String journalId, byte[] rawJson, long receivedAt);
    default boolean completeJournalAtomically(String scope, String journalId, byte[] rawJson,
                                               String terminalStatus, long receivedAt) {
        return saveAcknowledgement(scope, journalId, rawJson, receivedAt)
                && completeJournal(scope, journalId, terminalStatus, receivedAt);
    }
    boolean hasAcknowledgement(String scope, String journalId);
    long cursor(String scope);
    boolean saveCursor(String scope, long cursor);
    String baselineState(String scope);
    boolean saveBaselineState(String scope, String stateJson);
    boolean applyBatch(String scope, DeviceDeltaBatch batch, byte[] rawJson);

    /** Atomically apply one complete, signed v2 baseline generation. */
    default boolean applyBaselineGeneration(String scope, List<byte[]> rawPages) {
        return false;
    }

    final class Credentials {
        private final String deviceId, userId, keyId, envelopeJson;
        private final long issuedAt, expiresAt, ackIssuedAt, ackExpiresAt;
        private final String ackKeyId;
        private final byte[] uploadSecret, ackSecret;

        public Credentials(String deviceId, String userId, String keyId, long issuedAt, long expiresAt,
                           byte[] uploadSecret, String ackKeyId, long ackIssuedAt, long ackExpiresAt,
                           byte[] ackSecret, String envelopeJson) {
            this.deviceId = WireSupport.identifier(deviceId, "device_id");
            this.userId = String.valueOf(WireSupport.userId(userId));
            this.keyId = WireSupport.identifier(keyId, "key_id");
            this.issuedAt = issuedAt;
            this.expiresAt = expiresAt;
            if (expiresAt <= issuedAt) throw RelayException.validation("Credential expiry is invalid");
            this.uploadSecret = secret(uploadSecret);
            this.ackKeyId = WireSupport.identifier(ackKeyId, "ack_key_id");
            this.ackIssuedAt = ackIssuedAt;
            this.ackExpiresAt = ackExpiresAt;
            if (ackExpiresAt <= ackIssuedAt) throw RelayException.validation("ACK credential expiry is invalid");
            this.ackSecret = secret(ackSecret);
            if (envelopeJson == null || envelopeJson.isEmpty()) throw RelayException.validation("Envelope is missing");
            this.envelopeJson = envelopeJson;
        }

        private static byte[] secret(byte[] value) {
            if (value == null || value.length < RelayLimits.MIN_SECRET_BYTES
                    || value.length > RelayLimits.MAX_SECRET_BYTES) {
                throw RelayException.invalidSecret("Relay secret length is invalid");
            }
            return value.clone();
        }

        public String deviceId() { return deviceId; }
        public String userId() { return userId; }
        public String keyId() { return keyId; }
        public long issuedAt() { return issuedAt; }
        public long expiresAt() { return expiresAt; }
        public byte[] uploadSecret() { return uploadSecret.clone(); }
        public String ackKeyId() { return ackKeyId; }
        public long ackIssuedAt() { return ackIssuedAt; }
        public long ackExpiresAt() { return ackExpiresAt; }
        public byte[] ackSecret() { return ackSecret.clone(); }
        public String envelopeJson() { return envelopeJson; }

        public void wipe() {
            Arrays.fill(uploadSecret, (byte) 0);
            Arrays.fill(ackSecret, (byte) 0);
        }

        @Override public String toString() {
            return "Credentials{deviceId=" + deviceId + ", userId=" + userId + ", keyId=" + keyId
                    + ", ackKeyId=" + ackKeyId + ", secrets=[redacted]}";
        }
    }

    final class OutboundJournal {
        private final String journalId, createdAt, state, lastCode;
        private final long sequence, uploadedAt;
        private final int attempts;
        private final long nextAttempt;
        private final byte[] signedJson;

        public OutboundJournal(String journalId, long sequence, String createdAt, byte[] signedJson,
                               String state, int attempts, long nextAttempt, String lastCode, long uploadedAt) {
            this.journalId = WireSupport.identifier(journalId, "journal_id");
            this.sequence = WireSupport.integer(sequence, "sequence", 1, RelayLimits.MAX_SEQUENCE);
            this.createdAt = WireSupport.timestamp(createdAt, "created_at");
            if (signedJson == null || signedJson.length == 0 || signedJson.length > RelayLimits.MAX_MESSAGE_BYTES) {
                throw RelayException.validation("Signed journal size is invalid");
            }
            this.signedJson = signedJson.clone();
            if (state == null || state.isEmpty() || state.length() > 64) throw RelayException.validation("Journal state is invalid");
            this.state = state;
            if (attempts < 0 || attempts > 1_000_000) throw RelayException.validation("Attempt count is invalid");
            this.attempts = attempts;
            this.nextAttempt = nextAttempt;
            if (lastCode != null && (lastCode.isEmpty() || lastCode.length() > 64
                    || !lastCode.matches("[a-z0-9_]+"))) {
                throw RelayException.validation("Journal error code is invalid");
            }
            this.lastCode = lastCode;
            this.uploadedAt = uploadedAt;
        }

        public String journalId() { return journalId; }
        public long sequence() { return sequence; }
        public String createdAt() { return createdAt; }
        public byte[] signedJson() { return signedJson.clone(); }
        public String state() { return state; }
        public int attempts() { return attempts; }
        public long nextAttempt() { return nextAttempt; }
        public String lastCode() { return lastCode; }
        public long uploadedAt() { return uploadedAt; }
    }
}
