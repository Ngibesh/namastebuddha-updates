package com.namastebuddha.app.core.relay;

import com.namastebuddha.app.core.Clock;

import java.lang.reflect.Method;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/** Durable upload/ACK/delta synchronization. Clock values are epoch milliseconds; wire validity times are seconds. */
public final class RelaySyncEngine {
    private static final int PAGE_SIZE = 200;
    private static final int MAX_LIST_PAGES = 100;
    private static final int MAX_DELTA_FILES = 20_000;
    private static final long BASE_BACKOFF_MS = 30_000L;
    private static final long MAX_BACKOFF_MS = 15L * 60L * 1000L;
    private final RelayState state;
    private final RelayTransport transport;
    private final Clock clock;

    public RelaySyncEngine(RelayState state, RelayTransport transport, Clock clock) {
        if (state == null || transport == null || clock == null) throw new NullPointerException("relay dependency");
        this.state = state;
        this.transport = transport;
        this.clock = clock;
    }

    public synchronized Report synchronize(String scope, String expectedUserId) {
        Report report = new Report();
        if (scope == null || !scope.matches("v1:[0-9a-f]{64}") || expectedUserId == null
                || expectedUserId.isEmpty()) {
            report.stop("invalid_scope");
            return report;
        }
        RelayState.Credentials credentials;
        try {
            credentials = state.credentials(scope);
        } catch (RuntimeException exc) {
            report.stop("local_store_failure");
            return report;
        }
        if (credentials == null) {
            report.stop("not_enrolled");
            return report;
        }
        try {
            if (!expectedUserId.equals(credentials.userId())) throw RelayException.authorization("User binding changed");
            long nowSeconds = clock.now() / 1000L;
            DeviceEnvelope envelope = verifiedEnvelope(credentials, expectedUserId, nowSeconds);
            if (nowSeconds >= credentials.ackExpiresAt() || credentials.ackIssuedAt() > nowSeconds) {
                report.stop("ack_key_expired");
                return report;
            }
            pollReceipts(scope, credentials, envelope, report);
            if (report.stopReason == null) uploadPending(scope, credentials, envelope, report);
            if (report.stopReason == null) pollReceipts(scope, credentials, envelope, report);
            if (report.stopReason == null) applyDeltas(scope, credentials, report);
            if (report.retryRequired && report.stopReason == null) report.stop("retry_wait");
            return report;
        } catch (RelayException exc) {
            report.stop(safeCode(exc));
            return report;
        } catch (Exception exc) {
            report.stop(safeCode(exc));
            return report;
        } finally {
            credentials.wipe();
        }
    }

    private DeviceEnvelope verifiedEnvelope(RelayState.Credentials credentials, String expectedUserId, long nowSeconds) {
        Object parsed = WireJson.parse(credentials.envelopeJson(), RelayLimits.MAX_ENVELOPE_BYTES);
        DeviceEnvelope envelope = DeviceEnvelope.fromMap(parsed);
        envelope.verify(credentials.uploadSecret());
        if (!credentials.deviceId().equals(envelope.deviceId()) || !expectedUserId.equals(envelope.userId())
                || !credentials.keyId().equals(envelope.keyId())
                || credentials.issuedAt() != envelope.issuedAt() || credentials.expiresAt() != envelope.expiresAt()) {
            throw RelayException.integrity("Stored envelope binding is invalid");
        }
        if (envelope.revoked()) throw RelayException.authorization("Device envelope is revoked");
        if (nowSeconds < envelope.issuedAt() || nowSeconds >= envelope.expiresAt()) {
            throw RelayException.authorization("Device envelope is outside its validity window");
        }
        return envelope;
    }

    private void uploadPending(String scope, RelayState.Credentials credentials,
                               DeviceEnvelope envelope, Report report) {
        List<RelayState.OutboundJournal> pending = state.pendingJournals(scope);
        long previousSequence = 0L;
        Set<String> seenIds = new HashSet<String>();
        for (RelayState.OutboundJournal outbound : pending) {
            if (outbound == null || !seenIds.add(outbound.journalId()) || outbound.sequence() <= previousSequence) {
                throw RelayException.integrity("Outbound journal sequence is invalid");
            }
            previousSequence = outbound.sequence();
            if ("uploaded".equals(outbound.state())) continue;
            if (outbound.nextAttempt() > clock.now()) {
                report.retryRequired = true;
                continue;
            }
            try {
                Wrapper wrapper = decodeWrapper(outbound.signedJson());
                wrapper.envelope.verify(credentials.uploadSecret());
                wrapper.journal.verify(credentials.uploadSecret(), wrapper.envelope);
                if (!wrapper.envelope.contentId().equals(envelope.contentId())
                        || !wrapper.envelope.deviceId().equals(credentials.deviceId())) {
                    throw RelayException.integrity("Queued journal envelope changed");
                }
                if (wrapper.journal.sequence() != outbound.sequence()
                        || !wrapper.journal.journalId().equals(outbound.journalId())) {
                    throw RelayException.integrity("Queued journal identity changed");
                }
                String path = RelayPaths.inbox(credentials.deviceId(), wrapper.journal.sequence(),
                        wrapper.journal.journalId());
                transport.putImmutable(path, outbound.signedJson());
                if (!state.markUploaded(scope, outbound.journalId(), clock.now())) {
                    throw RelayException.integrity("Uploaded journal could not be recorded");
                }
                report.uploaded++;
            } catch (RelayException exc) {
                failJournal(scope, outbound, safeCode(exc), report);
            } catch (Exception exc) {
                failJournal(scope, outbound, safeCode(exc), report);
            }
        }
    }

    private void failJournal(String scope, RelayState.OutboundJournal outbound, String code, Report report) {
        int attempts = Math.min(1_000_000, outbound.attempts() + 1);
        int exponent = Math.min(20, Math.max(0, attempts - 1));
        long delay = Math.min(MAX_BACKOFF_MS, BASE_BACKOFF_MS << exponent);
        long nextAttempt = saturatingAdd(clock.now(), delay);
        if (!state.failJournal(scope, outbound.journalId(), attempts, nextAttempt, code)) {
            throw RelayException.integrity("Journal failure could not be recorded");
        }
        report.retryRequired = true;
        report.errors++;
    }

    private void pollReceipts(String scope, RelayState.Credentials credentials,
                              DeviceEnvelope envelope, Report report) {
        for (RelayState.OutboundJournal outbound : state.pendingJournals(scope)) {
            if (outbound == null) continue;
            try {
                Wrapper wrapper = decodeWrapper(outbound.signedJson());
                wrapper.journal.verify(credentials.uploadSecret(), wrapper.envelope);
                String path = RelayPaths.acknowledgement(credentials.deviceId(), outbound.journalId());
                byte[] raw = transport.get(path);
                Receipt receipt = decodeReceipt(raw, wrapper, credentials, clock.now() / 1000L);
                String terminal = terminalStatus(receipt.acknowledgements);
                if (!state.completeJournalAtomically(scope, outbound.journalId(), raw, terminal, clock.now())) {
                    throw RelayException.integrity("Acknowledged journal and queue outcome could not be committed atomically");
                }
                report.acknowledged++;
            } catch (RelayException exc) {
                String code = exc.code();
                if (!"not_found".equals(code)) {
                    report.errors++;
                    if ("authentication_error".equals(code) || "integrity_error".equals(code)
                            || "authorization_error".equals(code)) report.stop(code);
                }
            } catch (Exception exc) {
                String code = safeCode(exc);
                if (!"not_found".equals(code)) {
                    report.errors++;
                    report.retryRequired = true;
                }
            }
            if (report.stopReason != null) return;
        }
    }

    private Receipt decodeReceipt(byte[] raw, Wrapper wrapper, RelayState.Credentials credentials, long nowSeconds) {
        Object parsed = WireJson.parse(raw, RelayLimits.MAX_MESSAGE_BYTES);
        if (!Arrays.equals(raw, WireJson.encodeBytes(parsed, RelayLimits.MAX_MESSAGE_BYTES))) {
            throw RelayException.validation("Receipt is not canonical JSON");
        }
        Map<String, Object> map = WireSupport.mapping(parsed, RelayLimits.MAX_MESSAGE_BYTES);
        WireSupport.fields(map, set("schema_version", "device_id", "journal_id", "sequence", "acknowledgements"),
                Collections.<String>emptySet());
        WireSupport.integer(map.get("schema_version"), "schema_version", RelayLimits.SCHEMA_VERSION,
                RelayLimits.SCHEMA_VERSION);
        if (!credentials.deviceId().equals(map.get("device_id"))
                || !wrapper.journal.journalId().equals(map.get("journal_id"))
                || ((Number) WireSupport.integer(map.get("sequence"), "sequence", 1,
                RelayLimits.MAX_SEQUENCE)).longValue() != wrapper.journal.sequence()) {
            throw RelayException.integrity("Receipt binding is invalid");
        }
        Object rawAcks = map.get("acknowledgements");
        if (!(rawAcks instanceof List)) throw RelayException.validation("Receipt acknowledgements are invalid");
        List<?> values = (List<?>) rawAcks;
        if (values.size() != wrapper.journal.entries().size()) {
            throw RelayException.integrity("Receipt acknowledgement count is invalid");
        }
        List<Acknowledgement> acknowledgements = new ArrayList<Acknowledgement>();
        for (int i = 0; i < values.size(); i++) {
            Acknowledgement ack = Acknowledgement.fromMap(values.get(i));
            ack.verify(credentials.ackSecret());
            JournalEntry entry = wrapper.journal.entries().get(i);
            if (!credentials.deviceId().equals(ack.deviceId()) || !wrapper.journal.journalId().equals(ack.journalId())
                    || ack.sequence() != wrapper.journal.sequence() || !entry.entryId().equals(ack.entryId())
                    || !entry.requestId().equals(ack.requestId())
                    || !credentials.ackKeyId().equals(ack.ackKeyId())
                    || epochSeconds(ack.timestamp()) >= credentials.ackExpiresAt()
                    || epochSeconds(ack.timestamp()) > nowSeconds + 300) {
                throw RelayException.integrity("Receipt entry binding is invalid");
            }
            acknowledgements.add(ack);
        }
        return new Receipt(acknowledgements);
    }

    private String terminalStatus(List<Acknowledgement> acknowledgements) {
        boolean success = true;
        String failure = null;
        for (Acknowledgement ack : acknowledgements) {
            if ("applied".equals(ack.status()) || "duplicate".equals(ack.status())) continue;
            success = false;
            if (failure == null || statusPriority(ack.status()) > statusPriority(failure)) failure = ack.status();
        }
        return success ? "applied" : failure;
    }

    private static int statusPriority(String status) {
        if ("conflict".equals(status)) return 5;
        if ("quarantined".equals(status)) return 4;
        if ("rejected".equals(status)) return 3;
        return 0;
    }

    private void applyDeltas(String scope, RelayState.Credentials credentials, Report report) throws Exception {
        List<RemoteDelta> deltas = listDeltas(credentials, report);
        if (report.stopReason != null) return;
        long cursor = state.cursor(scope);
        String baseline = state.baselineState(scope);
        if (cursor < 0 || cursor > RelayLimits.MAX_SEQUENCE) throw RelayException.integrity("Stored cursor is invalid");
        if (cursor == 0 && (baseline == null || baseline.isEmpty() || "staging".equals(baseline))) {
            Baseline candidate = selectBaseline(credentials, deltas);
            if (candidate == null) return;
            if (candidate.ambiguous) {
                report.stop("baseline_ambiguous");
                return;
            }
            if (!applyBaseline(scope, candidate)) {
                throw RelayException.integrity("Baseline could not be applied");
            }
            if (!state.saveBaselineState(scope, "ready") || !state.saveCursor(scope, candidate.batch.toRevision())) {
                throw RelayException.integrity("Baseline cursor could not be recorded");
            }
            cursor = candidate.batch.toRevision();
            report.appliedChanges += candidate.changeCount();
            deltas.removeAll(candidate.pages);
        }
        int guard = 0;
        while (guard++ < MAX_DELTA_FILES) {
            List<RemoteDelta> exact = new ArrayList<RemoteDelta>();
            for (RemoteDelta delta : deltas) {
                if (!delta.batch.baseline() && delta.batch.fromRevision() == cursor) exact.add(delta);
            }
            if (exact.isEmpty()) {
                if (cursor > 0) {
                    Baseline candidate = selectBaseline(credentials, deltas);
                    if (candidate != null && candidate.batch.toRevision() > cursor) {
                        if (candidate.ambiguous) {
                            report.stop("baseline_ambiguous");
                            return;
                        }
                        if (!applyBaseline(scope, candidate)) {
                            throw RelayException.integrity("Replacement baseline could not be applied");
                        }
                        cursor = candidate.batch.toRevision();
                        if (!state.saveCursor(scope, cursor) || !state.saveBaselineState(scope, "ready")) {
                            throw RelayException.integrity("Replacement cursor could not be recorded");
                        }
                        report.appliedChanges += candidate.changeCount();
                        deltas.removeAll(candidate.pages);
                        continue;
                    }
                }
                return;
            }
            Collections.sort(exact, new Comparator<RemoteDelta>() {
                @Override public int compare(RemoteDelta left, RemoteDelta right) {
                    int byEnd = Long.compare(left.batch.toRevision(), right.batch.toRevision());
                    return byEnd != 0 ? byEnd : left.path.compareTo(right.path);
                }
            });
            RemoteDelta selected = exact.get(0);
            for (RemoteDelta other : exact) {
                if (other.batch.toRevision() == selected.batch.toRevision()
                        && !Arrays.equals(other.raw, selected.raw)) {
                    throw RelayException.integrity("Conflicting delta publications");
                }
            }
            if (!selected.batch.verify(credentials.ackSecret()).deviceId().equals(credentials.deviceId())) {
                throw RelayException.integrity("Delta device binding is invalid");
            }
            if (!state.applyBatch(scope, selected.batch, selected.raw)) {
                report.stop("delta_cursor_gap");
                return;
            }
            if (!state.saveCursor(scope, selected.batch.toRevision())) {
                throw RelayException.integrity("Delta cursor could not be recorded");
            }
            cursor = selected.batch.toRevision();
            report.appliedChanges += selected.batch.changes().size();
            deltas.remove(selected);
        }
        report.stop("page_limit");
    }

    private List<RemoteDelta> listDeltas(RelayState.Credentials credentials, Report report) throws Exception {
        List<RemoteDelta> result = new ArrayList<RemoteDelta>();
        Set<String> seenPaths = new HashSet<String>();
        String cursor = null;
        int pages = 0;
        do {
            RelayTransport.RemotePage page = transport.list(RelayPaths.deltaFolder(credentials.deviceId()),
                    PAGE_SIZE, cursor);
            if (page == null || page.items() == null || page.items().size() > PAGE_SIZE) {
                throw RelayException.validation("Delta listing is invalid");
            }
            for (RelayTransport.RemoteFile file : page.items()) {
                if (file == null || file.folder()) continue;
                if (!seenPaths.add(file.path())) throw RelayException.integrity("Duplicate delta path");
                if (file.size() != null && (file.size() < 1 || file.size() > RelayLimits.MAX_MESSAGE_BYTES)) {
                    throw RelayException.validation("Delta file size is invalid");
                }
                try {
                    RelayPaths.DeltaLocation location = RelayPaths.parseDelta(file.path());
                    if (!credentials.deviceId().equals(location.deviceId())) continue;
                    byte[] raw = transport.get(file.path());
                    Object parsed = WireJson.parse(raw, RelayLimits.MAX_MESSAGE_BYTES);
                    if (!Arrays.equals(raw, WireJson.encodeBytes(parsed, RelayLimits.MAX_MESSAGE_BYTES))) {
                        throw RelayException.validation("Delta is not canonical JSON");
                    }
                    DeviceDeltaBatch batch = DeviceDeltaBatch.fromMap(parsed).verify(credentials.ackSecret());
                    if (!credentials.deviceId().equals(batch.deviceId()) || !credentials.userId().equals(batch.userId())
                            || !credentials.ackKeyId().equals(batch.ackKeyId())
                            || credentials.ackIssuedAt() != batch.issuedAt()
                            || credentials.ackExpiresAt() != batch.expiresAt()
                            || !batch.contentId().startsWith("sha256:" + location.digest())
                            || location.fromRevision() != batch.fromRevision()
                            || location.toRevision() != batch.toRevision()
                            || location.baseline() != batch.baseline()
                            || epochSeconds(batch.timestamp()) >= credentials.ackExpiresAt()) {
                        throw RelayException.integrity("Delta binding is invalid");
                    }
                    result.add(new RemoteDelta(file.path(), batch, raw));
                    if (result.size() > MAX_DELTA_FILES) throw RelayException.validation("Delta listing is too large");
                } catch (RelayException exc) {
                    if ("integrity_error".equals(exc.code()) || "authentication_error".equals(exc.code())
                            || "authorization_error".equals(exc.code())) {
                        report.stop(exc.code());
                        return result;
                    }
                    report.errors++;
                }
            }
            cursor = page.nextCursor();
            if (++pages >= MAX_LIST_PAGES && cursor != null) {
                report.stop("page_limit");
                return result;
            }
        } while (cursor != null);
        return result;
    }

    private Baseline selectBaseline(RelayState.Credentials credentials, List<RemoteDelta> deltas) {
        Map<String, List<RemoteDelta>> generations = new HashMap<String, List<RemoteDelta>>();
        Map<Long, List<RemoteDelta>> legacy = new HashMap<Long, List<RemoteDelta>>();
        for (RemoteDelta delta : deltas) {
            if (!delta.batch.baseline() || !credentials.ackKeyId().equals(delta.batch.ackKeyId())) continue;
            if (delta.batch.schemaVersion() == RelayLimits.DELTA_SCHEMA_VERSION) {
                List<RemoteDelta> pages = generations.get(delta.batch.generationId());
                if (pages == null) {
                    pages = new ArrayList<RemoteDelta>();
                    generations.put(delta.batch.generationId(), pages);
                }
                pages.add(delta);
            } else {
                List<RemoteDelta> pages = legacy.get(delta.batch.toRevision());
                if (pages == null) {
                    pages = new ArrayList<RemoteDelta>();
                    legacy.put(delta.batch.toRevision(), pages);
                }
                pages.add(delta);
            }
        }
        Set<Long> targets = new HashSet<Long>(legacy.keySet());
        for (List<RemoteDelta> pages : generations.values()) targets.add(pages.get(0).batch.toRevision());
        List<Long> ordered = new ArrayList<Long>(targets);
        Collections.sort(ordered, Collections.reverseOrder());
        for (Long target : ordered) {
            List<List<RemoteDelta>> candidates = new ArrayList<List<RemoteDelta>>();
            for (List<RemoteDelta> pages : generations.values()) {
                if (pages.get(0).batch.toRevision() == target) candidates.add(pages);
            }
            if (!candidates.isEmpty()) {
                // A v2 generation supersedes unordained legacy files. Two v2
                // generations for one target are never resolved by filename order.
                if (candidates.size() != 1) return Baseline.ambiguous(candidates.get(0).get(0).batch);
                List<RemoteDelta> pages = candidates.get(0);
                DeviceDeltaBatch first = pages.get(0).batch;
                Set<Integer> indexes = new HashSet<Integer>();
                boolean consistent = true;
                for (RemoteDelta page : pages) {
                    consistent &= first.pageCount().equals(page.batch.pageCount())
                            && first.fromRevision() == page.batch.fromRevision()
                            && first.toRevision() == page.batch.toRevision();
                    if (!indexes.add(page.batch.pageIndex())) consistent = false;
                }
                if (!consistent) return Baseline.ambiguous(first);
                if (indexes.size() != first.pageCount()) return null;
                Collections.sort(pages, new Comparator<RemoteDelta>() {
                    @Override public int compare(RemoteDelta left, RemoteDelta right) {
                        return Integer.compare(left.batch.pageIndex(), right.batch.pageIndex());
                    }
                });
                return new Baseline(pages);
            }
            List<RemoteDelta> pages = legacy.get(target);
            if (pages.size() == 1 && pages.get(0).batch.baselineComplete()) return new Baseline(pages);
            return Baseline.ambiguous(pages.get(0).batch);
        }
        return null;
    }

    private boolean applyBaseline(String scope, Baseline candidate) {
        if (candidate.ambiguous) return false;
        if (candidate.batch.schemaVersion() != RelayLimits.DELTA_SCHEMA_VERSION) {
            return state.applyBatch(scope, candidate.batch, candidate.pages.get(0).raw);
        }
        List<byte[]> pages = new ArrayList<byte[]>();
        for (RemoteDelta page : candidate.pages) pages.add(page.raw);
        return state.applyBaselineGeneration(scope, pages);
    }

    private Wrapper decodeWrapper(byte[] raw) {
        Object parsed = WireJson.parse(raw, RelayLimits.MAX_MESSAGE_BYTES);
        if (!Arrays.equals(raw, WireJson.encodeBytes(parsed, RelayLimits.MAX_MESSAGE_BYTES))) {
            throw RelayException.validation("Journal wrapper is not canonical JSON");
        }
        Map<String, Object> map = WireSupport.mapping(parsed, RelayLimits.MAX_MESSAGE_BYTES);
        WireSupport.fields(map, set("schema_version", "envelope", "journal"), Collections.<String>emptySet());
        WireSupport.integer(map.get("schema_version"), "schema_version", 1, 1);
        DeviceEnvelope envelope = DeviceEnvelope.fromMap(map.get("envelope"));
        Journal journal = Journal.fromMap(map.get("journal"));
        if (!journal.deviceId().equals(envelope.deviceId()) || !journal.envelopeId().equals(envelope.contentId())) {
            throw RelayException.integrity("Journal wrapper binding is invalid");
        }
        return new Wrapper(envelope, journal);
    }

    private static long epochSeconds(String timestamp) {
        try {
            return Instant.parse(timestamp).getEpochSecond();
        } catch (RuntimeException exc) {
            throw RelayException.validation("Timestamp is invalid");
        }
    }

    private static long saturatingAdd(long left, long right) {
        if (right > 0 && left > Long.MAX_VALUE - right) return Long.MAX_VALUE;
        return left + right;
    }

    private static String safeCode(Throwable error) {
        try {
            Method method = error.getClass().getMethod("code");
            Object value = method.invoke(error);
            if (value instanceof String && ((String) value).matches("[a-z0-9_]{1,64}")) return (String) value;
        } catch (Exception ignored) { }
        return error instanceof RelayException ? ((RelayException) error).code() : "network_error";
    }

    private static Set<String> set(String... values) {
        return new HashSet<String>(Arrays.asList(values));
    }

    private static final class Wrapper {
        private final DeviceEnvelope envelope;
        private final Journal journal;
        private Wrapper(DeviceEnvelope envelope, Journal journal) {
            this.envelope = envelope;
            this.journal = journal;
        }
    }

    private static final class Receipt {
        private final List<Acknowledgement> acknowledgements;
        private Receipt(List<Acknowledgement> acknowledgements) {
            this.acknowledgements = acknowledgements;
        }
    }

    private static final class RemoteDelta {
        private final String path;
        private final DeviceDeltaBatch batch;
        private final byte[] raw;
        private RemoteDelta(String path, DeviceDeltaBatch batch, byte[] raw) {
            this.path = path;
            this.batch = batch;
            this.raw = raw;
        }
    }

    private static final class Baseline {
        private final List<RemoteDelta> pages;
        private final DeviceDeltaBatch batch;
        private final boolean ambiguous;
        private Baseline(List<RemoteDelta> pages) {
            this.pages = pages;
            this.batch = pages.get(0).batch;
            this.ambiguous = false;
        }
        private Baseline(DeviceDeltaBatch batch, boolean ambiguous) {
            this.pages = Collections.emptyList();
            this.batch = batch;
            this.ambiguous = ambiguous;
        }
        private static Baseline ambiguous(DeviceDeltaBatch batch) {
            return new Baseline(batch, true);
        }
        private int changeCount() {
            int count = 0;
            for (RemoteDelta page : pages) count += page.batch.changes().size();
            return count;
        }
    }

    public static final class Report {
        private int uploaded, acknowledged, appliedChanges, errors;
        private boolean retryRequired;
        private String stopReason;
        public Report() { }
        public int uploaded() { return uploaded; }
        public int acknowledged() { return acknowledged; }
        public int appliedChanges() { return appliedChanges; }
        public int errors() { return errors; }
        public boolean retryRequired() { return retryRequired; }
        public String stopReason() { return stopReason; }
        public void stop(String reason) {
            if (stopReason == null) stopReason = reason;
        }
        @Override public String toString() {
            return "RelayReport{uploaded=" + uploaded + ", acknowledged=" + acknowledged
                    + ", appliedChanges=" + appliedChanges + ", errors=" + errors
                    + ", retryRequired=" + retryRequired + ", stopReason=" + stopReason + '}';
        }
    }
}
