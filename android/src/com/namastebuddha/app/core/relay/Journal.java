package com.namastebuddha.app.core.relay;

import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/** Immutable journal with entries-digest integrity, envelope binding, and device signing. */
public final class Journal {
    private final int schemaVersion;
    private final String deviceId;
    private final String journalId;
    private final long sequence;
    private final String createdAt;
    private final String envelopeId;
    private final List<JournalEntry> entries;
    private final String entriesDigest;
    private final String signature;

    public Journal(DeviceEnvelope envelope, String journalId, long sequence, String createdAt,
                   List<JournalEntry> entries) {
        this(RelayLimits.SCHEMA_VERSION, requireEnvelope(envelope).deviceId(), journalId, sequence,
                createdAt, envelope.contentId(), entries, entriesDigest(entries), "");
    }

    private Journal(int schemaVersion, String deviceId, String journalId, long sequence, String createdAt,
                    String envelopeId, List<JournalEntry> entries, String entriesDigest, Object signature) {
        if (schemaVersion != RelayLimits.SCHEMA_VERSION) throw RelayException.validation("Unsupported schema version");
        this.schemaVersion = schemaVersion;
        this.deviceId = WireSupport.identifier(deviceId, "device_id");
        this.journalId = WireSupport.identifier(journalId, "journal_id");
        this.sequence = WireSupport.integer(sequence, "sequence", 1, RelayLimits.MAX_SEQUENCE);
        this.createdAt = WireSupport.timestamp(createdAt, "created_at");
        this.envelopeId = WireSupport.hash(envelopeId, "envelope_id");
        if (entries == null || entries.isEmpty() || entries.size() > RelayLimits.MAX_JOURNAL_ENTRIES) {
            throw RelayException.validation("Journal entry count is outside the supported range");
        }
        List<JournalEntry> copy = new ArrayList<JournalEntry>(entries);
        for (JournalEntry entry : copy) {
            if (entry == null) throw RelayException.validation("Invalid journal entry");
        }
        this.entries = Collections.unmodifiableList(copy);
        this.entriesDigest = WireSupport.hash(entriesDigest, "entries_digest");
        String expected = entriesDigest(this.entries);
        if (!RelayCrypto.signatureMatches(expected, this.entriesDigest)) {
            throw RelayException.integrity("Journal entries digest does not match");
        }
        if (signature != null && !(signature instanceof String)) {
            throw RelayException.validation("signature must be text");
        }
        if (signature != null && !((String) signature).isEmpty()) {
            WireSupport.signature(signature, "signature");
        }
        this.signature = (String) signature;
    }

    public static Journal fromMap(Object value) {
        Map<String, Object> map = WireSupport.mapping(value, RelayLimits.MAX_MESSAGE_BYTES);
        WireSupport.fields(map, set("schema_version", "device_id", "journal_id", "sequence", "created_at",
                "envelope_id", "entries", "entries_digest"), set("signature"));
        Object rawEntries = map.get("entries");
        if (!(rawEntries instanceof List)) throw RelayException.validation("entries must be a JSON array");
        List<?> rawList = (List<?>) rawEntries;
        if (rawList.isEmpty() || rawList.size() > RelayLimits.MAX_JOURNAL_ENTRIES) {
            throw RelayException.validation("Journal entry count is outside the supported range");
        }
        List<JournalEntry> entries = new ArrayList<JournalEntry>();
        for (Object raw : rawList) entries.add(JournalEntry.fromMap(raw));
        return new Journal(
                (int) WireSupport.integer(map.get("schema_version"), "schema_version", 1, 1),
                WireSupport.identifier(map.get("device_id"), "device_id"),
                WireSupport.identifier(map.get("journal_id"), "journal_id"),
                WireSupport.integer(map.get("sequence"), "sequence", 1, RelayLimits.MAX_SEQUENCE),
                WireSupport.timestamp(map.get("created_at"), "created_at"),
                WireSupport.hash(map.get("envelope_id"), "envelope_id"), entries,
                WireSupport.hash(map.get("entries_digest"), "entries_digest"),
                WireSupport.signatureValue(map));
    }

    public int schemaVersion() { return schemaVersion; }
    public String deviceId() { return deviceId; }
    public String journalId() { return journalId; }
    public long sequence() { return sequence; }
    public String createdAt() { return createdAt; }
    public String envelopeId() { return envelopeId; }
    public List<JournalEntry> entries() { return entries; }
    public String entriesDigest() { return entriesDigest; }
    public String signature() { return signature; }

    Map<String, Object> signedMap() {
        Map<String, Object> result = new LinkedHashMap<String, Object>();
        result.put("schema_version", schemaVersion);
        result.put("device_id", deviceId);
        result.put("journal_id", journalId);
        result.put("sequence", sequence);
        result.put("created_at", createdAt);
        result.put("envelope_id", envelopeId);
        result.put("entries_digest", entriesDigest);
        return result;
    }

    public Map<String, Object> toMap() {
        Map<String, Object> result = signedMap();
        List<Object> rawEntries = new ArrayList<Object>();
        for (JournalEntry entry : entries) rawEntries.add(entry.toMap());
        result.put("entries", rawEntries);
        result.put("signature", signature);
        return result;
    }

    public String contentId() {
        return RelayCrypto.contentId(signedMap());
    }

    public Journal sign(byte[] secret) {
        String signature = RelayCrypto.sign(secret, RelayCrypto.JOURNAL_DOMAIN, signedMap(),
                RelayLimits.MAX_MESSAGE_BYTES);
        return new Journal(schemaVersion, deviceId, journalId, sequence, createdAt, envelopeId,
                entries, entriesDigest, signature);
    }

    /** Verifies the device signature and binding; envelope authentication remains a separate step. */
    public Journal verify(byte[] secret, DeviceEnvelope envelope) {
        if (envelope == null) throw RelayException.validation("Missing envelope");
        if (!deviceId.equals(envelope.deviceId()) || !envelopeId.equals(envelope.contentId())) {
            throw RelayException.integrity("Journal is not bound to this device envelope");
        }
        if (signature == null || signature.isEmpty()) {
            throw RelayException.authentication("Journal signature is invalid");
        }
        String expected = RelayCrypto.sign(secret, RelayCrypto.JOURNAL_DOMAIN, signedMap(),
                RelayLimits.MAX_MESSAGE_BYTES);
        if (!RelayCrypto.signatureMatches(expected, signature)) {
            throw RelayException.authentication("Journal signature is invalid");
        }
        return this;
    }

    private static DeviceEnvelope requireEnvelope(DeviceEnvelope envelope) {
        if (envelope == null) throw RelayException.validation("Missing envelope");
        return envelope;
    }

    private static String entriesDigest(List<JournalEntry> entries) {
        if (entries == null) throw RelayException.validation("Missing journal entries");
        List<Object> raw = new ArrayList<Object>();
        for (JournalEntry entry : entries) {
            if (entry == null) throw RelayException.validation("Invalid journal entry");
            raw.add(entry.toMap());
        }
        return RelayCrypto.contentId(raw);
    }

    private static Set<String> set(String... values) {
        return new java.util.HashSet<String>(java.util.Arrays.asList(values));
    }
}
