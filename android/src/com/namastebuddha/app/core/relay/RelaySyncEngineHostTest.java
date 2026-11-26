package com.namastebuddha.app.core.relay;

import com.namastebuddha.app.core.Clock;

import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** Deterministic host tests; no Android, network, production data, or real secrets. */
public final class RelaySyncEngineHostTest {
    private static final String SCOPE = "v1:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";
    private static final String DEVICE = "device-test-1";
    private static final String USER = "7";
    private static final long NOW = 1_800_000_000L;
    private static final long NOW_MS = NOW * 1000L;
    private static final byte[] UPLOAD_SECRET = repeated(11);
    private static final byte[] ACK_SECRET = repeated(22);
    private static int checks;

    public static void main(String[] args) {
        successPath();
        uploadedJournalWaitsForAckWithoutReupload();
        tamperedReceiptIsNotCommitted();
        wrongDeltaBindingIsRejected();
        cursorGapWaitsForBaseline();
        ambiguousBaselineIsRejected();
        expiredEnvelopeDoesNotUpload();
        revokedEnvelopeDoesNotUpload();
        System.out.println("RELAY_SYNC_ENGINE_HOST_CHECKS=" + checks);
    }

    private static void successPath() {
        Fixture fixture = new Fixture();
        fixture.state.add(fixture.wrapper, 1, "pending", 0, 0L);
        fixture.remote.put(fixture.baselinePath, fixture.baselineRaw(0, 1, true));
        fixture.remote.put(fixture.deltaPath(1, 2), fixture.deltaRaw(1, 2, "update"));
        RelaySyncEngine.Report uploaded = fixture.run();
        check(uploaded.stopReason() == null, "upload path stopped: " + uploaded);
        check(uploaded.uploaded() == 1 && uploaded.acknowledged() == 0 && uploaded.appliedChanges() == 2,
                "upload counters: " + uploaded);
        check(fixture.state.journals.size() == 1 && fixture.state.receipts.isEmpty(),
                "journal completed before acknowledgement");
        fixture.remote.put(RelayPaths.acknowledgement(DEVICE, fixture.journal.journalId()),
                fixture.receipt("applied"));
        RelaySyncEngine.Report acknowledged = fixture.run();
        check(acknowledged.stopReason() == null, "acknowledgement path stopped: " + acknowledged);
        check(acknowledged.uploaded() == 0 && acknowledged.acknowledged() == 1,
                "acknowledgement counters: " + acknowledged);
        check(fixture.transport.uploads == 1, "journal not uploaded exactly once");
        check("applied".equals(fixture.state.terminal), "terminal acknowledgement state missing");
        check(fixture.state.receipts.size() == 1, "receipt was not persisted");
        check(fixture.state.cursor == 2 && fixture.state.rows.size() == 2, "delta state was not applied");
    }

    private static void uploadedJournalWaitsForAckWithoutReupload() {
        Fixture fixture = new Fixture();
        fixture.state.add(fixture.wrapper, 1, "uploaded", 0, 0L);
        fixture.remote.put(RelayPaths.inbox(DEVICE, 1, fixture.journal.journalId()), fixture.wrapper);
        RelaySyncEngine.Report waiting = fixture.run();
        check(waiting.stopReason() == null && waiting.uploaded() == 0 && waiting.acknowledged() == 0,
                "uploaded journal was not retained safely: " + waiting);
        check(fixture.transport.uploads == 0 && fixture.state.journals.size() == 1,
                "uploaded journal was uploaded again or completed without an ACK");
        fixture.remote.put(RelayPaths.acknowledgement(DEVICE, fixture.journal.journalId()),
                fixture.receipt("applied"));
        RelaySyncEngine.Report acknowledged = fixture.run();
        check(acknowledged.stopReason() == null && acknowledged.uploaded() == 0
                && acknowledged.acknowledged() == 1, "restarted ACK path failed: " + acknowledged);
        check(fixture.transport.uploads == 0 && fixture.state.journals.isEmpty(),
                "restarted ACK path repeated the upload");
    }

    private static void tamperedReceiptIsNotCommitted() {
        Fixture fixture = new Fixture();
        fixture.state.add(fixture.wrapper, 1, "pending", 0, 0L);
        byte[] receipt = tamperedReceipt(fixture);
        fixture.remote.put(RelayPaths.acknowledgement(DEVICE, fixture.journal.journalId()), receipt);
        RelaySyncEngine.Report report = fixture.run();
        check("authentication_error".equals(report.stopReason()), "tampered ACK did not fail closed: " + report);
        check(fixture.state.terminal == null && fixture.state.receipts.isEmpty(), "tampered ACK was persisted");
    }

    private static void wrongDeltaBindingIsRejected() {
        Fixture fixture = new Fixture();
        fixture.state.ready(1);
        DeviceDeltaBatch wrong = new DeviceDeltaBatch("device-other", USER, "ack-key-1",
                NOW - 60, NOW + 600, false, false, 1, 2,
                Collections.singletonList(new DeltaChange(2L, "student", 1, "update", row(1, "changed"))),
                timestamp(NOW)).sign(ACK_SECRET);
        fixture.remote.put(RelayPaths.delta(DEVICE, 1, 2, false, wrong.contentId()), raw(wrong.toMap()));
        RelaySyncEngine.Report report = fixture.run();
        check("integrity_error".equals(report.stopReason()), "wrong delta device did not fail closed: " + report);
        check(fixture.state.cursor == 1 && fixture.state.rows.size() == 1, "wrong delta changed local state");
    }

    private static void cursorGapWaitsForBaseline() {
        Fixture fixture = new Fixture();
        fixture.state.ready(1);
        fixture.remote.put(fixture.deltaPath(2, 3), fixture.deltaRaw(2, 3, "update"));
        RelaySyncEngine.Report report = fixture.run();
        check(report.stopReason() == null && report.appliedChanges() == 0, "gap was not handled safely: " + report);
        check(fixture.state.cursor == 1, "gap advanced cursor");
    }

    private static void ambiguousBaselineIsRejected() {
        Fixture fixture = new Fixture();
        DeviceDeltaBatch first = new DeviceDeltaBatch(DEVICE, USER, "ack-key-1", NOW - 60, NOW + 600,
                true, true, 0, 3, Collections.singletonList(
                new DeltaChange(null, "student", 1, "snapshot", row(1, "First"))), timestamp(NOW)).sign(ACK_SECRET);
        DeviceDeltaBatch second = new DeviceDeltaBatch(DEVICE, USER, "ack-key-1", NOW - 60, NOW + 600,
                true, true, 0, 3, Collections.singletonList(
                new DeltaChange(null, "student", 2, "snapshot", row(2, "Second"))), timestamp(NOW)).sign(ACK_SECRET);
        fixture.remote.put(RelayPaths.delta(DEVICE, 0, 3, true, first.contentId()), raw(first.toMap()));
        fixture.remote.put(RelayPaths.delta(DEVICE, 0, 3, true, second.contentId()), raw(second.toMap()));
        RelaySyncEngine.Report report = fixture.run();
        check("baseline_ambiguous".equals(report.stopReason()), "ambiguous baseline was not rejected: " + report);
        check(fixture.state.cursor == 0 && fixture.state.rows.isEmpty(), "ambiguous baseline changed state");
    }

    private static void expiredEnvelopeDoesNotUpload() {
        Fixture fixture = new Fixture();
        fixture.now = NOW_MS + 601_000L;
        fixture.state.add(fixture.wrapper, 1, "pending", 0, 0L);
        RelaySyncEngine.Report report = fixture.run();
        check("authorization_error".equals(report.stopReason()), "expired envelope was accepted: " + report);
        check(fixture.transport.uploads == 0, "expired envelope uploaded a journal");
    }

    private static void revokedEnvelopeDoesNotUpload() {
        Fixture fixture = new Fixture();
        DeviceEnvelope revoked = new DeviceEnvelope(DEVICE, USER, NOW - 60, NOW + 600,
                "device-key-1", Collections.singletonList(new EntityPermission("student", "create")),
                true, 1).sign(UPLOAD_SECRET);
        fixture.state.credential = new RelayState.Credentials(DEVICE, USER, "device-key-1", NOW - 60, NOW + 600,
                UPLOAD_SECRET.clone(), "ack-key-1", NOW - 60, NOW + 600, ACK_SECRET.clone(),
                new String(raw(revoked.toMap()), StandardCharsets.UTF_8));
        fixture.state.add(fixture.wrapper, 1, "pending", 0, 0L);
        RelaySyncEngine.Report report = fixture.run();
        check("authorization_error".equals(report.stopReason()), "revoked envelope was accepted: " + report);
        check(fixture.transport.uploads == 0, "revoked envelope uploaded a journal");
    }

    private static byte[] tamperedReceipt(Fixture fixture) {
        Map<String, Object> receipt = WireSupport.mapping(WireJson.parse(fixture.receipt("applied")),
                RelayLimits.MAX_MESSAGE_BYTES);
        List<?> acknowledgements = (List<?>) receipt.get("acknowledgements");
        Map<String, Object> acknowledgement = WireSupport.mapping(acknowledgements.get(0),
                RelayLimits.MAX_ENVELOPE_BYTES);
        String signature = (String) acknowledgement.get("signature");
        acknowledgement.put("signature", (signature.charAt(0) == '0' ? "1" : "0") + signature.substring(1));
        return raw(receipt);
    }

    private static byte[] repeated(int value) {
        byte[] bytes = new byte[32];
        Arrays.fill(bytes, (byte) value);
        return bytes;
    }

    private static String timestamp(long seconds) {
        return java.time.Instant.ofEpochSecond(seconds).toString();
    }

    private static Map<String, Object> row(long id, String name) {
        Map<String, Object> row = new LinkedHashMap<String, Object>();
        row.put("id", id);
        row.put("name", name);
        return row;
    }

    private static byte[] raw(Object value) {
        return WireJson.encodeBytes(value, RelayLimits.MAX_MESSAGE_BYTES);
    }

    private static void check(boolean condition, String message) {
        checks++;
        if (!condition) throw new AssertionError(message);
    }

    private static final class Fixture {
        private final FakeState state = new FakeState();
        private final FakeTransport transport = new FakeTransport();
        private final Map<String, byte[]> remote = transport.files;
        private final RelayState.Credentials credentials;
        private final DeviceEnvelope envelope;
        private final JournalEntry entry;
        private final Journal journal;
        private final byte[] wrapper;
        private final String baselinePath;
        private long now = NOW_MS;

        private Fixture() {
            envelope = new DeviceEnvelope(DEVICE, USER, NOW - 60, NOW + 600, "device-key-1",
                    Collections.singletonList(new EntityPermission("student", "create")), false, 0).sign(UPLOAD_SECRET);
            Map<String, Object> payload = new LinkedHashMap<String, Object>();
            payload.put("admission_no", "HOST-1");
            payload.put("name", "Host Student");
            payload.put("admission_date", "2026-11-25");
            payload.put("phone", "9800000000");
            entry = new JournalEntry("entry-1", "student", "create", payload, "request-1", null);
            journal = new Journal(envelope, "journal-1", 1, timestamp(NOW), Collections.singletonList(entry))
                    .sign(UPLOAD_SECRET);
            Map<String, Object> map = new LinkedHashMap<String, Object>();
            map.put("schema_version", 1);
            map.put("envelope", envelope.toMap());
            map.put("journal", journal.toMap());
            wrapper = raw(map);
            String envelopeJson = new String(raw(envelope.toMap()), StandardCharsets.UTF_8);
            credentials = new RelayState.Credentials(DEVICE, USER, "device-key-1", NOW - 60, NOW + 600,
                    UPLOAD_SECRET.clone(), "ack-key-1", NOW - 60, NOW + 600, ACK_SECRET.clone(), envelopeJson);
            state.credential = credentials;
            DeviceDeltaBatch baseline = baseline(0, 1, true);
            baselinePath = RelayPaths.delta(DEVICE, 0, 1, true, baseline.contentId());
        }

        private RelaySyncEngine.Report run() {
            Clock clock = new Clock() { @Override public long now() { return now; } };
            return new RelaySyncEngine(state, transport, clock).synchronize(SCOPE, USER);
        }

        private byte[] receipt(String status) {
            Acknowledgement ack = new Acknowledgement(DEVICE, journal.journalId(), 1, entry.entryId(),
                    "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", status,
                    timestamp(NOW), "server-entry-1", entry.requestId(), null, null, "ack-key-1").sign(ACK_SECRET);
            Map<String, Object> receipt = new LinkedHashMap<String, Object>();
            receipt.put("schema_version", 1);
            receipt.put("device_id", DEVICE);
            receipt.put("journal_id", journal.journalId());
            receipt.put("sequence", 1L);
            receipt.put("acknowledgements", Collections.singletonList(ack.toMap()));
            return raw(receipt);
        }

        private DeviceDeltaBatch baseline(long from, long to, boolean complete) {
            return new DeviceDeltaBatch(DEVICE, USER, "ack-key-1", NOW - 60, NOW + 600,
                    true, complete, from, to, Collections.singletonList(
                    new DeltaChange(null, "student", 1, "snapshot", row(1, "Baseline"))), timestamp(NOW));
        }

        private byte[] baselineRaw(long from, long to, boolean complete) {
            return raw(baseline(from, to, complete).sign(ACK_SECRET).toMap());
        }

        private DeviceDeltaBatch delta(long from, long to, String name) {
            return new DeviceDeltaBatch(DEVICE, USER, "ack-key-1", NOW - 60, NOW + 600,
                    false, false, from, to, Collections.singletonList(
                    new DeltaChange(to, "student", 2, "update", row(2, name))), timestamp(NOW));
        }

        private byte[] deltaRaw(long from, long to, String name) {
            return raw(delta(from, to, name).sign(ACK_SECRET).toMap());
        }

        private String deltaPath(long from, long to) {
            return RelayPaths.delta(DEVICE, from, to, false, delta(from, to, "update").contentId());
        }
    }

    private static final class FakeState implements RelayState {
        private RelayState.Credentials credential;
        private final Map<String, RelayState.OutboundJournal> journals = new LinkedHashMap<String, RelayState.OutboundJournal>();
        private final Map<String, byte[]> receipts = new LinkedHashMap<String, byte[]>();
        private final Map<String, Map<String, Object>> rows = new LinkedHashMap<String, Map<String, Object>>();
        private long cursor;
        private String baseline = "";
        private String terminal;

        private void add(byte[] wrapper, long sequence, String status, int attempts, long nextAttempt) {
            Map<String, Object> map = WireSupport.mapping(WireJson.parse(wrapper), RelayLimits.MAX_MESSAGE_BYTES);
            Journal journal = Journal.fromMap(map.get("journal"));
            RelayState.OutboundJournal outbound = new RelayState.OutboundJournal(journal.journalId(), sequence,
                    journal.createdAt(), wrapper, status, attempts, nextAttempt, null, 0L);
            journals.put(journal.journalId(), outbound);
        }

        private void ready(long cursor) {
            this.cursor = cursor;
            baseline = "ready";
            rows.put("student:1", row(1, "Existing"));
        }

        @Override public RelayState.Credentials credentials(String scope) {
            if (credential == null) return null;
            return new RelayState.Credentials(credential.deviceId(), credential.userId(), credential.keyId(),
                    credential.issuedAt(), credential.expiresAt(), credential.uploadSecret(),
                    credential.ackKeyId(), credential.ackIssuedAt(), credential.ackExpiresAt(),
                    credential.ackSecret(), credential.envelopeJson());
        }
        @Override public List<RelayState.OutboundJournal> pendingJournals(String scope) {
            return new ArrayList<RelayState.OutboundJournal>(journals.values());
        }
        @Override public RelayState.OutboundJournal journal(String scope, String journalId) { return journals.get(journalId); }
        @Override public long nextJournalSequence(String scope) {
            long next = 0;
            for (RelayState.OutboundJournal journal : journals.values()) next = Math.max(next, journal.sequence());
            return next + 1;
        }
        @Override public boolean putJournal(String scope, RelayState.OutboundJournal journal) {
            return journals.putIfAbsent(journal.journalId(), journal) == null;
        }
        @Override public boolean markUploaded(String scope, String journalId, long uploadedAt) {
            RelayState.OutboundJournal current = journals.get(journalId);
            if (current == null) return false;
            journals.put(journalId, new RelayState.OutboundJournal(current.journalId(), current.sequence(),
                    current.createdAt(), current.signedJson(), current.state(), current.attempts(),
                    current.nextAttempt(), current.lastCode(), uploadedAt));
            return true;
        }
        @Override public boolean completeJournal(String scope, String journalId, String terminalStatus, long completedAt) {
            RelayState.OutboundJournal current = journals.remove(journalId);
            if (current == null) return false;
            terminal = terminalStatus;
            return true;
        }
        @Override public boolean failJournal(String scope, String journalId, int attempts, long nextAttempt, String safeCode) {
            RelayState.OutboundJournal current = journals.get(journalId);
            if (current == null) return false;
            journals.put(journalId, new RelayState.OutboundJournal(current.journalId(), current.sequence(),
                    current.createdAt(), current.signedJson(), current.state(), attempts, nextAttempt,
                    safeCode, current.uploadedAt()));
            return true;
        }
        @Override public boolean saveAcknowledgement(String scope, String journalId, byte[] rawJson, long receivedAt) {
            return receipts.put(journalId, rawJson.clone()) == null;
        }
        @Override public boolean hasAcknowledgement(String scope, String journalId) { return receipts.containsKey(journalId); }
        @Override public long cursor(String scope) { return cursor; }
        @Override public boolean saveCursor(String scope, long cursor) { this.cursor = cursor; return true; }
        @Override public String baselineState(String scope) { return baseline; }
        @Override public boolean saveBaselineState(String scope, String stateJson) { baseline = stateJson; return true; }
        @Override public boolean applyBatch(String scope, DeviceDeltaBatch batch, byte[] rawJson) {
            if (batch.baseline()) {
                if (!batch.baselineComplete() || batch.fromRevision() != 0 || cursor != 0) return false;
                rows.clear();
            } else if (batch.fromRevision() != cursor) return false;
            for (DeltaChange change : batch.changes()) {
                String key = change.entity() + ":" + change.entityId();
                if ("delete".equals(change.operation())) rows.remove(key);
                else rows.put(key, change.row());
            }
            return true;
        }
    }

    private static final class FakeTransport implements RelayTransport {
        private final Map<String, byte[]> files = new LinkedHashMap<String, byte[]>();
        private int uploads;
        @Override public void putImmutable(String path, byte[] payload) throws Exception {
            uploads++;
            byte[] previous = files.get(path);
            if (previous != null && !Arrays.equals(previous, payload)) {
                throw new RelayTransportException("conflict");
            }
            files.put(path, payload.clone());
        }
        @Override public byte[] get(String path) throws RelayTransportException {
            byte[] value = files.get(path);
            if (value == null) throw new RelayTransportException("not_found");
            return value.clone();
        }
        @Override public RemotePage list(String path, int pageSize, String cursor) {
            List<RemoteFile> items = new ArrayList<RemoteFile>();
            for (Map.Entry<String, byte[]> file : files.entrySet()) {
                if (file.getKey().startsWith(path + "/")) {
                    items.add(new RemoteFile(file.getKey(), file.getKey(), file.getKey(),
                            Long.valueOf(file.getValue().length), false, true));
                }
            }
            return new RemotePage(items, null);
        }
    }
}
