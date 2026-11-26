package com.namastebuddha.app.core.relay;

import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.Base64;
import java.util.Collections;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/** Strict parser for the authenticated self-enrollment response. Contains no Android dependencies. */
public final class RelayEnrollment {
    private final String deviceId, userId, keyId, ackKeyId, envelopeJson;
    private final long issuedAt, expiresAt, ackIssuedAt, ackExpiresAt;
    private final byte[] uploadSecret, ackSecret;

    private RelayEnrollment(String deviceId, String userId, String keyId, long issuedAt, long expiresAt,
                            byte[] uploadSecret, String ackKeyId, long ackIssuedAt, long ackExpiresAt,
                            byte[] ackSecret, String envelopeJson) {
        this.deviceId = deviceId;
        this.userId = userId;
        this.keyId = keyId;
        this.issuedAt = issuedAt;
        this.expiresAt = expiresAt;
        this.uploadSecret = uploadSecret.clone();
        this.ackKeyId = ackKeyId;
        this.ackIssuedAt = ackIssuedAt;
        this.ackExpiresAt = ackExpiresAt;
        this.ackSecret = ackSecret.clone();
        this.envelopeJson = envelopeJson;
    }

    public static RelayEnrollment parse(byte[] raw, String expectedDeviceId, String expectedUserId,
                                        List<EntityPermission> permissions, long now) {
        if (raw == null || raw.length == 0 || raw.length > 64 * 1024 || permissions == null
                || permissions.isEmpty() || now < 0) throw RelayException.validation("Invalid enrollment input");
        Object parsed = WireJson.parse(raw, 64 * 1024);
        if (!Arrays.equals(raw, WireJson.encodeBytes(parsed, 64 * 1024))) {
            throw RelayException.validation("Enrollment response is not canonical JSON");
        }
        Map<String, Object> map = WireSupport.mapping(parsed, 64 * 1024);
        Set<String> required = set("device_id", "user_id", "key_id", "issued_at", "expires_at", "secret",
                "secret_encoding", "secret_bytes", "ack_verification");
        WireSupport.fields(map, required, set("enrolled_at"));
        String deviceId = WireSupport.identifier(map.get("device_id"), "device_id");
        String userId = String.valueOf(WireSupport.userId(map.get("user_id")));
        if (!deviceId.equals(expectedDeviceId) || !userId.equals(expectedUserId)) {
            throw RelayException.integrity("Enrollment identity binding is invalid");
        }
        long issuedAt = WireSupport.integer(map.get("issued_at"), "issued_at", 1, RelayLimits.MAX_UNIX_SECONDS);
        long expiresAt = WireSupport.integer(map.get("expires_at"), "expires_at", 1, RelayLimits.MAX_UNIX_SECONDS);
        if (expiresAt <= issuedAt || now < issuedAt || now >= expiresAt) {
            throw RelayException.authorization("Enrollment key is outside its validity window");
        }
        String keyId = WireSupport.identifier(map.get("key_id"), "key_id");
        byte[] upload = secret(map.get("secret"), map.get("secret_encoding"), map.get("secret_bytes"));
        Map<String, Object> ack = WireSupport.mapping(map.get("ack_verification"), 16 * 1024);
        WireSupport.fields(ack, set("ack_key_id", "issued_at", "expires_at", "secret",
                "secret_encoding", "secret_bytes"), Collections.<String>emptySet());
        String ackKeyId = WireSupport.identifier(ack.get("ack_key_id"), "ack_key_id");
        long ackIssuedAt = WireSupport.integer(ack.get("issued_at"), "issued_at", 1, RelayLimits.MAX_UNIX_SECONDS);
        long ackExpiresAt = WireSupport.integer(ack.get("expires_at"), "expires_at", 1, RelayLimits.MAX_UNIX_SECONDS);
        if (ackExpiresAt <= ackIssuedAt || now < ackIssuedAt || now >= ackExpiresAt) {
            throw RelayException.authorization("ACK key is outside its validity window");
        }
        byte[] ackSecret = secret(ack.get("secret"), ack.get("secret_encoding"), ack.get("secret_bytes"));
        if (keyId.equals(ackKeyId) || Arrays.equals(upload, ackSecret)) {
            throw RelayException.integrity("Upload and ACK credentials must be distinct");
        }
        DeviceEnvelope envelope = new DeviceEnvelope(deviceId, userId, issuedAt, expiresAt, keyId,
                permissions, false, 0L).sign(upload).verify(upload);
        if (envelope.revoked()) throw RelayException.integrity("Enrollment envelope is revoked");
        return new RelayEnrollment(deviceId, userId, keyId, issuedAt, expiresAt, upload,
                ackKeyId, ackIssuedAt, ackExpiresAt, ackSecret, WireJson.encode(envelope.toMap()));
    }

    private static byte[] secret(Object raw, Object encoding, Object count) {
        if (!(raw instanceof String) || !(encoding instanceof String) || !"base64url".equals(encoding)) {
            throw RelayException.invalidSecret("Enrollment secret encoding is invalid");
        }
        String text = (String) raw;
        if (text.length() != 43 || !text.matches("[A-Za-z0-9_-]{43}")) {
            throw RelayException.invalidSecret("Enrollment secret encoding is invalid");
        }
        long expected = WireSupport.integer(count, "secret_bytes", 32, 32);
        byte[] value;
        try {
            value = Base64.getUrlDecoder().decode(text);
        } catch (IllegalArgumentException exc) {
            throw RelayException.invalidSecret("Enrollment secret encoding is invalid");
        }
        if (value.length != 32 || expected != value.length
                || !Base64.getUrlEncoder().withoutPadding().encodeToString(value).equals(text)) {
            throw RelayException.invalidSecret("Enrollment secret is invalid");
        }
        return value;
    }

    public static String userId(Object value) { return String.valueOf(WireSupport.userId(value)); }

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
    public void wipe() { Arrays.fill(uploadSecret, (byte) 0); Arrays.fill(ackSecret, (byte) 0); }

    private static Set<String> set(String... values) {
        return new HashSet<String>(Arrays.asList(values));
    }
}
