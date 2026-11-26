package com.namastebuddha.app.core.relay;

import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Set;

/** Immutable acknowledgement with legacy/global-key and per-device-key signed forms. */
public final class Acknowledgement {
    private final int schemaVersion;
    private final String deviceId;
    private final String journalId;
    private final long sequence;
    private final String entryId;
    private final String serverEntryId;
    private final String status;
    private final String timestamp;
    private final String resultReference;
    private final String requestId;
    private final String reasonCode;
    private final String reasonDetail;
    private final String signature;
    private final String ackKeyId;

    public Acknowledgement(String deviceId, String journalId, long sequence, String entryId,
                           String serverEntryId, String status, String timestamp, String resultReference,
                           String requestId, String reasonCode, String reasonDetail, String ackKeyId) {
        this(RelayLimits.SCHEMA_VERSION, deviceId, journalId, sequence, entryId, serverEntryId, status,
                timestamp, resultReference, requestId, reasonCode, reasonDetail, "", ackKeyId);
    }

    private Acknowledgement(int schemaVersion, String deviceId, String journalId, long sequence, String entryId,
                            String serverEntryId, String status, String timestamp, String resultReference,
                            String requestId, String reasonCode, String reasonDetail, String signature,
                            String ackKeyId) {
        if (schemaVersion != RelayLimits.SCHEMA_VERSION) throw RelayException.validation("Unsupported schema version");
        this.schemaVersion = schemaVersion;
        this.deviceId = WireSupport.identifier(deviceId, "device_id");
        this.journalId = WireSupport.identifier(journalId, "journal_id");
        this.sequence = WireSupport.integer(sequence, "sequence", 1, RelayLimits.MAX_SEQUENCE);
        this.entryId = WireSupport.identifier(entryId, "entry_id");
        this.serverEntryId = WireSupport.hash(serverEntryId, "server_entry_id");
        if (status == null || !WireSupport.ACK_STATUSES.contains(status)) {
            throw RelayException.validation("Unknown acknowledgement status");
        }
        this.status = status;
        this.timestamp = WireSupport.timestamp(timestamp, "timestamp");
        this.resultReference = WireSupport.text(resultReference, "result_reference", RelayLimits.MAX_TEXT_LENGTH);
        this.requestId = WireSupport.hash(requestId, "request_id");
        this.reasonCode = reasonCode == null ? null : WireSupport.identifier(reasonCode, "reason_code");
        this.reasonDetail = reasonDetail == null ? null
                : WireSupport.text(reasonDetail, "reason_detail", 512);
        this.ackKeyId = ackKeyId == null ? null : WireSupport.identifier(ackKeyId, "ack_key_id");
        if (signature != null && !signature.isEmpty()) WireSupport.signature(signature, "signature");
        this.signature = signature;
    }

    public static Acknowledgement fromMap(Object value) {
        Map<String, Object> map = WireSupport.mapping(value, RelayLimits.MAX_ENVELOPE_BYTES);
        WireSupport.fields(map, set("schema_version", "device_id", "journal_id", "sequence", "entry_id",
                "server_entry_id", "status", "timestamp", "result_reference", "request_id"),
                set("reason_code", "reason_detail", "signature", "ack_key_id"));
        return new Acknowledgement(
                (int) WireSupport.integer(map.get("schema_version"), "schema_version", 1, 1),
                WireSupport.identifier(map.get("device_id"), "device_id"),
                WireSupport.identifier(map.get("journal_id"), "journal_id"),
                WireSupport.integer(map.get("sequence"), "sequence", 1, RelayLimits.MAX_SEQUENCE),
                WireSupport.identifier(map.get("entry_id"), "entry_id"),
                WireSupport.hash(map.get("server_entry_id"), "server_entry_id"),
                optionalString(map.get("status"), "status"),
                WireSupport.timestamp(map.get("timestamp"), "timestamp"),
                WireSupport.text(map.get("result_reference"), "result_reference", RelayLimits.MAX_TEXT_LENGTH),
                WireSupport.hash(map.get("request_id"), "request_id"),
                optionalIdentifier(map.get("reason_code"), "reason_code"),
                optionalText(map.get("reason_detail"), "reason_detail", 512),
                optionalString(WireSupport.signatureValue(map), "signature"),
                optionalIdentifier(map.get("ack_key_id"), "ack_key_id"));
    }

    public int schemaVersion() { return schemaVersion; }
    public String deviceId() { return deviceId; }
    public String journalId() { return journalId; }
    public long sequence() { return sequence; }
    public String entryId() { return entryId; }
    public String serverEntryId() { return serverEntryId; }
    public String status() { return status; }
    public String timestamp() { return timestamp; }
    public String resultReference() { return resultReference; }
    public String requestId() { return requestId; }
    public String reasonCode() { return reasonCode; }
    public String reasonDetail() { return reasonDetail; }
    public String signature() { return signature; }
    public String ackKeyId() { return ackKeyId; }

    Map<String, Object> signedMap() {
        Map<String, Object> result = new LinkedHashMap<String, Object>();
        result.put("schema_version", schemaVersion);
        result.put("device_id", deviceId);
        result.put("journal_id", journalId);
        result.put("sequence", sequence);
        result.put("entry_id", entryId);
        result.put("server_entry_id", serverEntryId);
        result.put("status", status);
        result.put("timestamp", timestamp);
        result.put("result_reference", resultReference);
        result.put("request_id", requestId);
        result.put("reason_code", reasonCode);
        result.put("reason_detail", reasonDetail);
        if (ackKeyId != null) result.put("ack_key_id", ackKeyId);
        return result;
    }

    public Map<String, Object> toMap() {
        Map<String, Object> result = signedMap();
        result.put("signature", signature);
        return result;
    }

    public Acknowledgement sign(byte[] secret) {
        String signature = RelayCrypto.sign(secret, RelayCrypto.ACK_DOMAIN, signedMap(),
                RelayLimits.MAX_ENVELOPE_BYTES);
        return new Acknowledgement(schemaVersion, deviceId, journalId, sequence, entryId, serverEntryId,
                status, timestamp, resultReference, requestId, reasonCode, reasonDetail, signature, ackKeyId);
    }

    public Acknowledgement verify(byte[] secret) {
        if (signature == null || signature.isEmpty()) {
            throw RelayException.authentication("Acknowledgement is unsigned");
        }
        String expected = RelayCrypto.sign(secret, RelayCrypto.ACK_DOMAIN, signedMap(),
                RelayLimits.MAX_ENVELOPE_BYTES);
        if (!RelayCrypto.signatureMatches(expected, signature)) {
            throw RelayException.authentication("Acknowledgement signature is invalid");
        }
        return this;
    }

    private static String optionalString(Object value, String name) {
        if (value != null && !(value instanceof String)) throw RelayException.validation(name + " must be text");
        return (String) value;
    }

    private static String optionalIdentifier(Object value, String name) {
        return value == null ? null : WireSupport.identifier(value, name);
    }

    private static String optionalText(Object value, String name, int maximum) {
        return value == null ? null : WireSupport.text(value, name, maximum);
    }

    private static Set<String> set(String... values) {
        return new java.util.HashSet<String>(java.util.Arrays.asList(values));
    }
}
