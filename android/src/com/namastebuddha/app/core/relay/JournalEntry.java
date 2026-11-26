package com.namastebuddha.app.core.relay;

import java.util.LinkedHashMap;
import java.util.Map;

/** Immutable validated journal entry and its payload/request content identifiers. */
public final class JournalEntry {
    private final String entryId;
    private final String entity;
    private final String operation;
    private final Map<String, Object> payload;
    private final String idempotencyKey;
    private final Long baseRevision;

    public JournalEntry(String entryId, String entity, Object operation, Object payload,
                        String idempotencyKey, Long baseRevision) {
        this.entryId = WireSupport.identifier(entryId, "entry_id");
        if (entity == null || !WireSupport.DELTA_ENTITIES.contains(entity)) {
            throw RelayException.authorization("Unknown payload entity");
        }
        this.entity = entity;
        this.operation = WireSupport.createOperation(entity, operation);
        this.payload = Payloads.validate(entity, this.operation, payload);
        this.idempotencyKey = WireSupport.identifier(idempotencyKey, "idempotency_key");
        this.baseRevision = baseRevision == null ? null : Long.valueOf(WireSupport.integer(
                baseRevision, "base_revision", 0, RelayLimits.MAX_DATABASE_ID));
        if (!"create".equals(this.operation) && (this.baseRevision == null || this.baseRevision <= 0)) {
            throw RelayException.validation("Update/delete require a positive base_revision");
        }
    }

    public static JournalEntry fromMap(Object value) {
        Map<String, Object> map = WireSupport.mapping(value, RelayLimits.MAX_PAYLOAD_BYTES + 2048);
        WireSupport.fields(map, set("entry_id", "entity", "operation", "payload", "idempotency_key"),
                set("base_revision"));
        Object entity = map.get("entity");
        if (!(entity instanceof String) || !WireSupport.DELTA_ENTITIES.contains(entity)) {
            throw RelayException.authorization("Unknown payload entity");
        }
        Object revision = map.get("base_revision");
        return new JournalEntry(
                WireSupport.identifier(map.get("entry_id"), "entry_id"), (String) entity,
                map.get("operation"), map.get("payload"),
                WireSupport.identifier(map.get("idempotency_key"), "idempotency_key"),
                revision == null ? null : Long.valueOf(WireSupport.integer(revision, "base_revision", 0,
                        RelayLimits.MAX_DATABASE_ID)));
    }

    public String entryId() { return entryId; }
    public String entity() { return entity; }
    public String operation() { return operation; }
    public Map<String, Object> payload() { return payload; }
    public String idempotencyKey() { return idempotencyKey; }
    public Long baseRevision() { return baseRevision; }

    public Map<String, Object> toMap() {
        Map<String, Object> result = new LinkedHashMap<String, Object>();
        result.put("entry_id", entryId);
        result.put("entity", entity);
        result.put("operation", operation);
        result.put("payload", WireSupport.mutableMap(payload));
        result.put("idempotency_key", idempotencyKey);
        if (baseRevision != null) result.put("base_revision", baseRevision);
        return result;
    }

    public String payloadId() {
        return RelayCrypto.contentId(payload, RelayLimits.MAX_PAYLOAD_BYTES);
    }

    public String requestId() {
        Map<String, Object> request = new LinkedHashMap<String, Object>();
        request.put("schema_version", RelayLimits.SCHEMA_VERSION);
        request.put("entity", entity);
        request.put("operation", operation);
        request.put("payload", payload);
        request.put("idempotency_key", idempotencyKey);
        if (baseRevision != null) request.put("base_revision", baseRevision);
        return RelayCrypto.contentId(request, RelayLimits.MAX_PAYLOAD_BYTES + 2048);
    }

    private static java.util.Set<String> set(String... values) {
        return new java.util.HashSet<String>(java.util.Arrays.asList(values));
    }
}
