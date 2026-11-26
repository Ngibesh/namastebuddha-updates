package com.namastebuddha.app.core.relay;

import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.Map;

/** Immutable entity/operation permission from the v1 create-only allowlist. */
public final class EntityPermission {
    private final String entity;
    private final String operation;

    public EntityPermission(Object entity, Object operation) {
        if (!(entity instanceof String) || !WireSupport.DELTA_ENTITIES.contains(entity)) {
            throw RelayException.authorization("Entity is not on the create-only allowlist");
        }
        this.entity = (String) entity;
        this.operation = WireSupport.createOperation(this.entity, operation);
    }

    public static EntityPermission fromMap(Object value) {
        Map<String, Object> map = WireSupport.mapping(value, RelayLimits.MAX_ENVELOPE_BYTES);
        WireSupport.fields(map, set("entity", "operation"), Collections.<String>emptySet());
        return new EntityPermission(map.get("entity"), map.get("operation"));
    }

    public String entity() { return entity; }
    public String operation() { return operation; }

    public Map<String, Object> toMap() {
        Map<String, Object> result = new LinkedHashMap<String, Object>();
        result.put("entity", entity);
        result.put("operation", operation);
        return result;
    }

    @Override public boolean equals(Object other) {
        return other instanceof EntityPermission && entity.equals(((EntityPermission) other).entity)
                && operation.equals(((EntityPermission) other).operation);
    }

    @Override public int hashCode() {
        return 31 * entity.hashCode() + operation.hashCode();
    }

    private static java.util.Set<String> set(String... values) {
        return new java.util.HashSet<String>(java.util.Arrays.asList(values));
    }
}
