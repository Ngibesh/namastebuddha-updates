package com.namastebuddha.app.core.relay;

import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/** Immutable baseline/ordered delta batch with legacy v1 and generation-aware v2 signing. */
public final class DeviceDeltaBatch {
    private final int schemaVersion;
    private final String deviceId;
    private final String userId;
    private final String ackKeyId;
    private final long issuedAt;
    private final long expiresAt;
    private final boolean baseline;
    private final boolean baselineComplete;
    private final long fromRevision;
    private final long toRevision;
    private final List<DeltaChange> changes;
    private final String timestamp;
    private final String signature;
    private final String generationId;
    private final Integer pageIndex;
    private final Integer pageCount;

    public DeviceDeltaBatch(String deviceId, Object userId, String ackKeyId, long issuedAt, long expiresAt,
                            boolean baseline, boolean baselineComplete, long fromRevision, long toRevision,
                            List<DeltaChange> changes, String timestamp) {
        this(RelayLimits.SCHEMA_VERSION, deviceId, userId, ackKeyId, issuedAt, expiresAt, baseline,
                baselineComplete, fromRevision, toRevision, changes, timestamp, "", null, null, null);
    }

    public DeviceDeltaBatch(String deviceId, Object userId, String ackKeyId, long issuedAt, long expiresAt,
                            boolean baseline, boolean baselineComplete, long fromRevision, long toRevision,
                            List<DeltaChange> changes, String timestamp, String generationId,
                            int pageIndex, int pageCount) {
        this(RelayLimits.DELTA_SCHEMA_VERSION, deviceId, userId, ackKeyId, issuedAt, expiresAt, baseline,
                baselineComplete, fromRevision, toRevision, changes, timestamp, "", generationId,
                Integer.valueOf(pageIndex), Integer.valueOf(pageCount));
    }

    private DeviceDeltaBatch(int schemaVersion, String deviceId, Object userId, String ackKeyId,
                             long issuedAt, long expiresAt, boolean baseline, boolean baselineComplete,
                             long fromRevision, long toRevision, List<DeltaChange> changes, String timestamp,
                             String signature, String generationId, Integer pageIndex, Integer pageCount) {
        if (schemaVersion != RelayLimits.SCHEMA_VERSION && schemaVersion != RelayLimits.DELTA_SCHEMA_VERSION) {
            throw RelayException.validation("Unsupported schema version");
        }
        this.schemaVersion = schemaVersion;
        this.deviceId = WireSupport.identifier(deviceId, "device_id");
        this.userId = WireSupport.userId(userId);
        this.ackKeyId = WireSupport.identifier(ackKeyId, "ack_key_id");
        this.issuedAt = WireSupport.integer(issuedAt, "issued_at", 0, RelayLimits.MAX_UNIX_SECONDS);
        this.expiresAt = WireSupport.integer(expiresAt, "expires_at", 0, RelayLimits.MAX_UNIX_SECONDS);
        if (this.expiresAt <= this.issuedAt) throw RelayException.validation("expires_at must be later than issued_at");
        this.baseline = WireSupport.bool(baseline, "baseline");
        this.baselineComplete = WireSupport.bool(baselineComplete, "baseline_complete");
        if (schemaVersion == RelayLimits.DELTA_SCHEMA_VERSION) {
            this.generationId = WireSupport.identifier(generationId, "generation_id");
            int count = (int) WireSupport.integer(pageCount, "page_count", 1, RelayLimits.MAX_DELTA_PAGE_COUNT);
            int index = (int) WireSupport.integer(pageIndex, "page_index", 0, count - 1);
            if (!this.baseline && count != 1) throw RelayException.validation("Ordered delta must be a single page");
            if (this.baseline && this.baselineComplete != (index == count - 1)) {
                throw RelayException.validation("Only the final baseline page may be complete");
            }
            this.pageCount = Integer.valueOf(count);
            this.pageIndex = Integer.valueOf(index);
        } else {
            if (generationId != null || pageIndex != null || pageCount != null) {
                throw RelayException.validation("Legacy delta pages must not carry generation metadata");
            }
            this.generationId = null;
            this.pageIndex = null;
            this.pageCount = null;
        }
        this.fromRevision = WireSupport.integer(fromRevision, "from_revision", 0, RelayLimits.MAX_DATABASE_ID);
        this.toRevision = WireSupport.integer(toRevision, "to_revision", 0, RelayLimits.MAX_DATABASE_ID);
        if (this.toRevision < this.fromRevision) throw RelayException.validation("to_revision precedes from_revision");
        if (this.baseline && this.fromRevision != 0) throw RelayException.validation("Baseline must start at revision zero");
        if (!this.baseline && this.toRevision <= this.fromRevision) {
            throw RelayException.validation("Ordered delta must advance the revision");
        }
        if (changes == null || changes.size() > RelayLimits.MAX_DELTA_CHANGES) {
            throw RelayException.validation("Delta change count is outside the supported range");
        }
        List<DeltaChange> copy = new ArrayList<DeltaChange>(changes);
        Long firstRevision = null;
        Long previousRevision = null;
        for (DeltaChange change : copy) {
            if (change == null) throw RelayException.validation("Invalid delta change");
            if (this.baseline && !"snapshot".equals(change.operation())) {
                throw RelayException.validation("Baseline may contain only current-row snapshots");
            }
            if (!this.baseline && "snapshot".equals(change.operation())) {
                throw RelayException.validation("Ordered delta cannot contain baseline snapshots");
            }
            if (change.revision() != null) {
                if (firstRevision == null) firstRevision = change.revision();
                if (previousRevision != null && change.revision() <= previousRevision) {
                    throw RelayException.validation("Delta revisions must be strictly increasing");
                }
                previousRevision = change.revision();
            }
        }
        if (firstRevision != null && (firstRevision <= this.fromRevision || previousRevision > this.toRevision)) {
            throw RelayException.validation("Delta revisions fall outside the declared cursor range");
        }
        this.changes = Collections.unmodifiableList(copy);
        this.timestamp = WireSupport.timestamp(timestamp, "timestamp");
        if (signature != null && !signature.isEmpty()) WireSupport.signature(signature, "signature");
        this.signature = signature;
    }

    public static DeviceDeltaBatch fromMap(Object value) {
        Map<String, Object> map = WireSupport.mapping(value, RelayLimits.MAX_MESSAGE_BYTES);
        int schema = (int) WireSupport.integer(map.get("schema_version"), "schema_version", 1,
                RelayLimits.DELTA_SCHEMA_VERSION);
        java.util.Set<String> required = set("schema_version", "device_id", "user_id", "ack_key_id", "issued_at",
                "expires_at", "baseline", "baseline_complete", "from_revision", "to_revision", "changes",
                "timestamp");
        if (schema == RelayLimits.DELTA_SCHEMA_VERSION) required.addAll(set("generation_id", "page_index", "page_count"));
        WireSupport.fields(map, required, set("signature"));
        Object rawChanges = map.get("changes");
        if (!(rawChanges instanceof List)) throw RelayException.validation("Delta changes must be a JSON array");
        List<DeltaChange> changes = new ArrayList<DeltaChange>();
        for (Object raw : (List<?>) rawChanges) changes.add(DeltaChange.fromMap(raw));
        Integer pageIndex = map.get("page_index") == null ? null : Integer.valueOf(
                (int) WireSupport.integer(map.get("page_index"), "page_index", 0, RelayLimits.MAX_DELTA_PAGE_COUNT - 1));
        Integer pageCount = map.get("page_count") == null ? null : Integer.valueOf(
                (int) WireSupport.integer(map.get("page_count"), "page_count", 1, RelayLimits.MAX_DELTA_PAGE_COUNT));
        return new DeviceDeltaBatch(
                schema, WireSupport.identifier(map.get("device_id"), "device_id"), map.get("user_id"),
                WireSupport.identifier(map.get("ack_key_id"), "ack_key_id"),
                WireSupport.integer(map.get("issued_at"), "issued_at", 0, RelayLimits.MAX_UNIX_SECONDS),
                WireSupport.integer(map.get("expires_at"), "expires_at", 0, RelayLimits.MAX_UNIX_SECONDS),
                WireSupport.bool(map.get("baseline"), "baseline"),
                WireSupport.bool(map.get("baseline_complete"), "baseline_complete"),
                WireSupport.integer(map.get("from_revision"), "from_revision", 0, RelayLimits.MAX_DATABASE_ID),
                WireSupport.integer(map.get("to_revision"), "to_revision", 0, RelayLimits.MAX_DATABASE_ID),
                changes, WireSupport.timestamp(map.get("timestamp"), "timestamp"),
                optionalString(WireSupport.signatureValue(map), "signature"),
                optionalString(map.get("generation_id"), "generation_id"), pageIndex, pageCount);
    }

    public int schemaVersion() { return schemaVersion; }
    public String deviceId() { return deviceId; }
    public String userId() { return userId; }
    public String ackKeyId() { return ackKeyId; }
    public long issuedAt() { return issuedAt; }
    public long expiresAt() { return expiresAt; }
    public boolean baseline() { return baseline; }
    public boolean baselineComplete() { return baselineComplete; }
    public long fromRevision() { return fromRevision; }
    public long toRevision() { return toRevision; }
    public List<DeltaChange> changes() { return changes; }
    public String timestamp() { return timestamp; }
    public String signature() { return signature; }
    public String generationId() { return generationId; }
    public Integer pageIndex() { return pageIndex; }
    public Integer pageCount() { return pageCount; }

    Map<String, Object> signedMap() {
        Map<String, Object> result = new LinkedHashMap<String, Object>();
        result.put("schema_version", schemaVersion);
        result.put("device_id", deviceId);
        result.put("user_id", userId);
        result.put("ack_key_id", ackKeyId);
        result.put("issued_at", issuedAt);
        result.put("expires_at", expiresAt);
        result.put("baseline", baseline);
        result.put("baseline_complete", baselineComplete);
        result.put("from_revision", fromRevision);
        result.put("to_revision", toRevision);
        List<Object> rawChanges = new ArrayList<Object>();
        for (DeltaChange change : changes) rawChanges.add(change.toMap());
        result.put("changes", rawChanges);
        result.put("timestamp", timestamp);
        if (schemaVersion == RelayLimits.DELTA_SCHEMA_VERSION) {
            result.put("generation_id", generationId);
            result.put("page_index", pageIndex);
            result.put("page_count", pageCount);
        }
        return result;
    }

    public Map<String, Object> toMap() {
        Map<String, Object> result = signedMap();
        result.put("signature", signature);
        return result;
    }

    public String contentId() {
        return RelayCrypto.contentId(signedMap());
    }

    public DeviceDeltaBatch sign(byte[] secret) {
        String signature = RelayCrypto.sign(secret, RelayCrypto.DELTA_DOMAIN, signedMap(),
                RelayLimits.MAX_MESSAGE_BYTES);
        return new DeviceDeltaBatch(schemaVersion, deviceId, userId, ackKeyId, issuedAt, expiresAt,
                baseline, baselineComplete, fromRevision, toRevision, changes, timestamp, signature,
                generationId, pageIndex, pageCount);
    }

    /** Cryptographic verification only; device/key/expiry authorization remains with the caller. */
    public DeviceDeltaBatch verify(byte[] secret) {
        if (signature == null || signature.isEmpty()) {
            throw RelayException.authentication("Delta signature is invalid");
        }
        String expected = RelayCrypto.sign(secret, RelayCrypto.DELTA_DOMAIN, signedMap(),
                RelayLimits.MAX_MESSAGE_BYTES);
        if (!RelayCrypto.signatureMatches(expected, signature)) {
            throw RelayException.authentication("Delta signature is invalid");
        }
        return this;
    }

    private static String optionalString(Object value, String name) {
        if (value != null && !(value instanceof String)) throw RelayException.validation(name + " must be text");
        return (String) value;
    }

    private static Set<String> set(String... values) {
        return new java.util.HashSet<String>(java.util.Arrays.asList(values));
    }
}
