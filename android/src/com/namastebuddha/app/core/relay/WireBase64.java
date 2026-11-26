package com.namastebuddha.app.core.relay;

import java.util.Arrays;

/** Dependency-free RFC 4648 base64 for host tests and Android API 24 compatibility. */
public final class WireBase64 {
    private static final char[] ALPHABET =
            "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/".toCharArray();
    private static final int[] INVERSE = new int[128];

    static {
        Arrays.fill(INVERSE, -1);
        for (int i = 0; i < ALPHABET.length; i++) INVERSE[ALPHABET[i]] = i;
    }

    private WireBase64() { }

    public static String encode(byte[] value) {
        if (value == null) throw new IllegalArgumentException("Missing base64 input");
        StringBuilder out = new StringBuilder((value.length + 2) / 3 * 4);
        int i = 0;
        while (i + 3 <= value.length) {
            int bits = (value[i++] & 0xff) << 16 | (value[i++] & 0xff) << 8 | value[i++] & 0xff;
            out.append(ALPHABET[bits >>> 18]).append(ALPHABET[(bits >>> 12) & 63])
                    .append(ALPHABET[(bits >>> 6) & 63]).append(ALPHABET[bits & 63]);
        }
        if (i < value.length) {
            int bits = (value[i++] & 0xff) << 16;
            if (i < value.length) bits |= (value[i] & 0xff) << 8;
            out.append(ALPHABET[bits >>> 18]).append(ALPHABET[(bits >>> 12) & 63])
                    .append(i < value.length ? ALPHABET[(bits >>> 6) & 63] : '=')
                    .append('=');
        }
        return out.toString();
    }

    public static byte[] decode(String value) {
        if (value == null) throw new IllegalArgumentException("Missing base64 input");
        int length = value.length();
        if (length % 4 != 0) throw new IllegalArgumentException("Invalid base64 length");
        int padding = 0;
        if (length > 0 && value.charAt(length - 1) == '=') padding++;
        if (length > 1 && value.charAt(length - 2) == '=') padding++;
        byte[] out = new byte[length / 4 * 3 - padding];
        int outIndex = 0;
        for (int i = 0; i < length; i += 4) {
            int a = digit(value.charAt(i));
            int b = digit(value.charAt(i + 1));
            int c = value.charAt(i + 2) == '=' ? 0 : digit(value.charAt(i + 2));
            int d = value.charAt(i + 3) == '=' ? 0 : digit(value.charAt(i + 3));
            boolean last = i + 4 == length;
            boolean thirdPadding = value.charAt(i + 2) == '=';
            boolean fourthPadding = value.charAt(i + 3) == '=';
            if (a < 0 || b < 0 || c < 0 || d < 0
                    || (thirdPadding && !fourthPadding)
                    || (!last && (thirdPadding || fourthPadding))
                    || (last && padding == 1 && (c & 3) != 0)
                    || (last && padding == 2 && (b & 15) != 0)) {
                throw new IllegalArgumentException("Invalid base64 encoding");
            }
            int bits = a << 18 | b << 12 | c << 6 | d;
            if (outIndex < out.length) out[outIndex++] = (byte) (bits >>> 16);
            if (outIndex < out.length) out[outIndex++] = (byte) (bits >>> 8);
            if (outIndex < out.length) out[outIndex++] = (byte) bits;
        }
        return out;
    }

    private static int digit(char value) {
        return value < INVERSE.length ? INVERSE[value] : -1;
    }
}
