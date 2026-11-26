package com.namastebuddha.app.core.relay;

import java.util.LinkedHashMap;
import java.util.Map;

/** Immutable delta tombstone, revisioned row change, or baseline snapshot. */
public final class DeltaChange {
    private final Long revision;
    private final String entity;
    private final long entityId;
    private final String operation;
    private final Map<String, Object> row;

    public DeltaChange(Long revision, String entity, long entityId, String operation, Object row) {
        if (entity == null || !WireSupport.DELTA_ENTITIES.contains(entity)) {
            throw RelayException.authorization("Unknown delta entity");
        }
        this.entity = entity;
        this.entityId = WireSupport.integer(entityId, "entity_id", 1, RelayLimits.MAX_DATABASE_ID);
        this.revision = revision == null ? null : Long.valueOf(WireSupport.integer(
                revision, "revision", 0, RelayLimits.MAX_DATABASE_ID));
        if (operation == null || !("create".equals(operation) || "update".equals(operation)
                || "delete".equals(operation) || "snapshot".equals(operation))) {
            throw RelayException.validation("Unknown delta operation");
        }
        this.operation = operation;
        if ("delete".equals(operation)) {
            if (row != null) throw RelayException.validation("Delete delta must contain only a tombstone");
        } else if ("snapshot".equals(operation)) {
            if (revision != null) throw RelayException.validation("Baseline snapshot must not claim a log revision");
            if (row == null) throw RelayException.validation("Baseline snapshot row is missing");
        } else if (revision == null || row == null) {
            throw RelayException.validation("Revisioned delta requires a revision and row snapshot");
        }
        if (row == null) this.row = null;
        else {
            Map<String, Object> rawRow = WireSupport.mapping(row, RelayLimits.MAX_DELTA_CHANGE_BYTES);
            if (!rawRow.containsKey("id") || !WireSupport.pythonRowIdEquals(rawRow.get("id"), entityId)) {
                throw RelayException.validation("Delta row ID does not match its identity");
            }
            this.row = WireSupport.immutableMap(rawRow);
        }
    }

    public static DeltaChange fromMap(Object value) {
        Map<String, Object> map = WireSupport.mapping(value, RelayLimits.MAX_DELTA_CHANGE_BYTES);
        WireSupport.fields(map, set("revision", "entity", "entity_id", "operation"), set("row"));
        Object entity = map.get("entity");
        if (!(entity instanceof String) || !WireSupport.DELTA_ENTITIES.contains(entity)) {
            throw RelayException.authorization("Unknown delta entity");
        }
        Object operation = map.get("operation");
        if (!(operation instanceof String)) throw RelayException.validation("Unknown delta operation");
        Object revision = map.get("revision");
        return new DeltaChange(
                revision == null ? null : Long.valueOf(WireSupport.integer(revision, "revision", 0,
                        RelayLimits.MAX_DATABASE_ID)),
                (String) entity,
                WireSupport.integer(map.get("entity_id"), "entity_id", 1, RelayLimits.MAX_DATABASE_ID),
                (String) operation, map.get("row"));
    }

    public Long revision() { return revision; }
    public String entity() { return entity; }
    public long entityId() { return entityId; }
    public String operation() { return operation; }
    public Map<String, Object> row() { return row; }

    public Map<String, Object> toMap() {
        Map<String, Object> result = new LinkedHashMap<String, Object>();
        result.put("revision", revision);
        result.put("entity", entity);
        result.put("entity_id", entityId);
        result.put("operation", operation);
        if (row != null) result.put("row", WireSupport.mutableMap(row));
        return result;
    }

    private static java.util.Set<String> set(String... values) {
        return new java.util.HashSet<String>(java.util.Arrays.asList(values));
    }
}
