package com.namastebuddha.app.core.relay;

import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.util.Arrays;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;

/** SHA-256 content IDs and the relay's domain-separated HMAC-SHA256 construction. */
public final class RelayCrypto {
    public static final String ENVELOPE_DOMAIN = "onedrive-relay/envelope/v1\0";
    public static final String JOURNAL_DOMAIN = "onedrive-relay/journal/v1\0";
    public static final String ACK_DOMAIN = "onedrive-relay/acknowledgement/v1\0";
    public static final String DELTA_DOMAIN = "onedrive-relay/delta/v1\0";
    private static final char[] HEX = "0123456789abcdef".toCharArray();

    private RelayCrypto() { }

    public static byte[] sha256(byte[] value) {
        if (value == null) throw new IllegalArgumentException("Missing hash input");
        try {
            return MessageDigest.getInstance("SHA-256").digest(value);
        } catch (GeneralSecurityException exc) {
            throw new IllegalStateException("SHA-256 is unavailable", exc);
        }
    }

    public static String sha256Hex(byte[] value) {
        return hex(sha256(value));
    }

    public static String contentId(Object value) {
        return contentId(value, RelayLimits.MAX_MESSAGE_BYTES);
    }

    public static String contentId(Object value, int maxBytes) {
        return "sha256:" + sha256Hex(WireJson.encodeBytes(value, maxBytes));
    }

    /** Returns lowercase HMAC-SHA256 over domain UTF-8 bytes followed by canonical JSON bytes. */
    public static String hmacHex(byte[] secret, String domain, Object value, int maxBytes) {
        byte[] key = checkedSecret(secret, "secret");
        if (domain == null) throw new IllegalArgumentException("Missing HMAC domain");
        byte[] prefix = domain.getBytes(java.nio.charset.StandardCharsets.UTF_8);
        byte[] body = WireJson.encodeBytes(value, maxBytes);
        byte[] message = Arrays.copyOf(prefix, prefix.length + body.length);
        System.arraycopy(body, 0, message, prefix.length, body.length);
        return hex(hmac(key, message));
    }

    public static String sign(byte[] secret, String domain, Object signedValue, int maxBytes) {
        return hmacHex(secret, domain, signedValue, maxBytes);
    }

    public static boolean signatureMatches(String expected, String actual) {
        if (expected == null || actual == null) return false;
        return MessageDigest.isEqual(expected.getBytes(java.nio.charset.StandardCharsets.UTF_8),
                actual.getBytes(java.nio.charset.StandardCharsets.UTF_8));
    }

    public static boolean constantTimeEquals(byte[] left, byte[] right) {
        return left != null && right != null && MessageDigest.isEqual(left, right);
    }

    public static String hex(byte[] value) {
        if (value == null) throw new IllegalArgumentException("Missing hex input");
        char[] out = new char[value.length * 2];
        for (int i = 0; i < value.length; i++) {
            out[i * 2] = HEX[(value[i] >>> 4) & 15];
            out[i * 2 + 1] = HEX[value[i] & 15];
        }
        return new String(out);
    }

    public static byte[] fromHex(String value) {
        if (value == null || value.length() % 2 != 0) throw new IllegalArgumentException("Invalid hex");
        byte[] out = new byte[value.length() / 2];
        for (int i = 0; i < value.length(); i += 2) {
            int high = Character.digit(value.charAt(i), 16);
            int low = Character.digit(value.charAt(i + 1), 16);
            if (high < 0 || low < 0) throw new IllegalArgumentException("Invalid hex");
            out[i / 2] = (byte) (high << 4 | low);
        }
        return out;
    }

    private static byte[] hmac(byte[] key, byte[] message) {
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(key, "HmacSHA256"));
            return mac.doFinal(message);
        } catch (GeneralSecurityException exc) {
            throw new IllegalStateException("HMAC-SHA256 is unavailable", exc);
        }
    }

    private static byte[] checkedSecret(byte[] secret, String name) {
        if (secret == null || secret.length < RelayLimits.MIN_SECRET_BYTES
                || secret.length > RelayLimits.MAX_SECRET_BYTES) {
            throw RelayException.invalidSecret(name + " must be 32 to 256 bytes");
        }
        return secret.clone();
    }
}
