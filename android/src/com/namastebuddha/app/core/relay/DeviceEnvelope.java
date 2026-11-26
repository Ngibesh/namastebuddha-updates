package com.namastebuddha.app.core.relay;

import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/** Immutable, validated device envelope with v1 content addressing and signing. */
public final class DeviceEnvelope {
    private final int schemaVersion;
    private final String deviceId;
    private final String userId;
    private final long issuedAt;
    private final long expiresAt;
    private final String keyId;
    private final List<EntityPermission> permissions;
    private final boolean revoked;
    private final long revocationVersion;
    private final String signature;

    public DeviceEnvelope(String deviceId, Object userId, long issuedAt, long expiresAt,
                          String keyId, List<EntityPermission> permissions, boolean revoked,
                          long revocationVersion) {
        this(RelayLimits.SCHEMA_VERSION, deviceId, userId, issuedAt, expiresAt, keyId,
                permissions, revoked, revocationVersion, "");
    }

    private DeviceEnvelope(int schemaVersion, Object deviceId, Object userId, long issuedAt,
                           long expiresAt, Object keyId, List<EntityPermission> permissions,
                           boolean revoked, long revocationVersion, Object signature) {
        if (schemaVersion != RelayLimits.SCHEMA_VERSION) throw RelayException.validation("Unsupported schema version");
        this.schemaVersion = schemaVersion;
        this.deviceId = WireSupport.identifier(deviceId, "device_id");
        this.userId = WireSupport.userId(userId);
        this.issuedAt = WireSupport.integer(issuedAt, "issued_at", 0, RelayLimits.MAX_UNIX_SECONDS);
        this.expiresAt = WireSupport.integer(expiresAt, "expires_at", 0, RelayLimits.MAX_UNIX_SECONDS);
        if (this.expiresAt <= this.issuedAt) throw RelayException.validation("expires_at must be later than issued_at");
        this.keyId = WireSupport.identifier(keyId, "key_id");
        if (permissions == null || permissions.isEmpty()) throw RelayException.validation("permissions must be non-empty");
        Set<EntityPermission> unique = new HashSet<EntityPermission>();
        for (EntityPermission permission : permissions) {
            if (permission == null) throw RelayException.validation("Invalid permission");
            unique.add(permission);
        }
        List<EntityPermission> sorted = new ArrayList<EntityPermission>(unique);
        Collections.sort(sorted, new Comparator<EntityPermission>() {
            @Override public int compare(EntityPermission left, EntityPermission right) {
                int entity = WireJson.compareCodePoints(left.entity(), right.entity());
                return entity != 0 ? entity : WireJson.compareCodePoints(left.operation(), right.operation());
            }
        });
        this.permissions = Collections.unmodifiableList(sorted);
        this.revoked = WireSupport.bool(revoked, "revoked");
        this.revocationVersion = WireSupport.integer(revocationVersion, "revocation_version", 0,
                RelayLimits.MAX_DATABASE_ID);
        if (signature != null && !(signature instanceof String)) {
            throw RelayException.validation("signature must be text");
        }
        if (signature != null && !((String) signature).isEmpty()) {
            WireSupport.signature(signature, "signature");
        }
        this.signature = (String) signature;
    }

    public static DeviceEnvelope fromMap(Object value) {
        Map<String, Object> map = WireSupport.mapping(value, RelayLimits.MAX_ENVELOPE_BYTES);
        WireSupport.fields(map, set("schema_version", "device_id", "user_id", "issued_at", "expires_at",
                "key_id", "permissions", "revoked", "revocation_version"), set("signature"));
        Object rawPermissions = map.get("permissions");
        if (!(rawPermissions instanceof List)) throw RelayException.validation("permissions must be a JSON array");
        List<?> rawList = (List<?>) rawPermissions;
        if (rawList.isEmpty()) throw RelayException.validation("permissions must be a non-empty JSON array");
        List<EntityPermission> permissions = new ArrayList<EntityPermission>();
        Set<EntityPermission> seen = new HashSet<EntityPermission>();
        for (Object raw : rawList) {
            EntityPermission permission = EntityPermission.fromMap(raw);
            if (!seen.add(permission)) throw RelayException.validation("Duplicate permission");
            permissions.add(permission);
        }
        return new DeviceEnvelope(
                (int) WireSupport.integer(map.get("schema_version"), "schema_version", 1, 1),
                map.get("device_id"), map.get("user_id"),
                WireSupport.integer(map.get("issued_at"), "issued_at", 0, RelayLimits.MAX_UNIX_SECONDS),
                WireSupport.integer(map.get("expires_at"), "expires_at", 0, RelayLimits.MAX_UNIX_SECONDS),
                map.get("key_id"), permissions,
                WireSupport.bool(map.get("revoked"), "revoked"),
                WireSupport.integer(map.get("revocation_version"), "revocation_version", 0,
                        RelayLimits.MAX_DATABASE_ID),
                WireSupport.signatureValue(map));
    }

    public int schemaVersion() { return schemaVersion; }
    public String deviceId() { return deviceId; }
    public String userId() { return userId; }
    public long issuedAt() { return issuedAt; }
    public long expiresAt() { return expiresAt; }
    public String keyId() { return keyId; }
    public List<EntityPermission> permissions() { return permissions; }
    public boolean revoked() { return revoked; }
    public long revocationVersion() { return revocationVersion; }
    public String signature() { return signature; }

    Map<String, Object> signedMap() {
        Map<String, Object> result = new LinkedHashMap<String, Object>();
        result.put("schema_version", schemaVersion);
        result.put("device_id", deviceId);
        result.put("user_id", userId);
        result.put("issued_at", issuedAt);
        result.put("expires_at", expiresAt);
        result.put("key_id", keyId);
        List<Object> rawPermissions = new ArrayList<Object>();
        for (EntityPermission permission : permissions) rawPermissions.add(permission.toMap());
        result.put("permissions", rawPermissions);
        result.put("revoked", revoked);
        result.put("revocation_version", revocationVersion);
        return result;
    }

    public Map<String, Object> toMap() {
        Map<String, Object> result = signedMap();
        result.put("signature", signature);
        return result;
    }

    public String contentId() {
        return RelayCrypto.contentId(signedMap(), RelayLimits.MAX_ENVELOPE_BYTES);
    }

    public DeviceEnvelope sign(byte[] secret) {
        String signature = RelayCrypto.sign(secret, RelayCrypto.ENVELOPE_DOMAIN, signedMap(),
                RelayLimits.MAX_ENVELOPE_BYTES);
        return new DeviceEnvelope(schemaVersion, deviceId, userId, issuedAt, expiresAt, keyId,
                permissions, revoked, revocationVersion, signature);
    }

    /** Cryptographic verification only; revocation and time policy belong to the caller. */
    public DeviceEnvelope verify(byte[] secret) {
        if (signature == null || signature.isEmpty()) {
            throw RelayException.authentication("Device envelope is unsigned");
        }
        String expected = RelayCrypto.sign(secret, RelayCrypto.ENVELOPE_DOMAIN, signedMap(),
                RelayLimits.MAX_ENVELOPE_BYTES);
        if (!RelayCrypto.signatureMatches(expected, signature)) {
            throw RelayException.authentication("Device envelope signature is invalid");
        }
        return this;
    }

    private static Set<String> set(String... values) {
        return new HashSet<String>(java.util.Arrays.asList(values));
    }
}
