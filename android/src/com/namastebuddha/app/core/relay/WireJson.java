package com.namastebuddha.app.core.relay;

import java.math.BigDecimal;
import java.math.BigInteger;
import java.math.RoundingMode;
import java.nio.ByteBuffer;
import java.nio.charset.CharacterCodingException;
import java.nio.charset.CodingErrorAction;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** Strict canonical JSON compatible with onedrive_relay.canonical_json. */
public final class WireJson {
    private static final BigInteger MAX_LONG = BigInteger.valueOf(Long.MAX_VALUE);
    private static final BigInteger MIN_LONG = BigInteger.valueOf(Long.MIN_VALUE);
    private static final BigDecimal TWO = BigDecimal.valueOf(2);

    private WireJson() { }

    public static String encode(Object value) {
        return encode(value, RelayLimits.MAX_MESSAGE_BYTES);
    }

    public static String encode(Object value, int maxBytes) {
        if (maxBytes < 1) throw RelayException.validation("max_bytes must be a positive integer");
        StringBuilder out = new StringBuilder();
        write(value, out, 0);
        String text = out.toString();
        if (utf8Size(text) > maxBytes) throw RelayException.validation("Canonical JSON exceeds the size limit");
        return text;
    }

    public static byte[] encodeBytes(Object value, int maxBytes) {
        return encode(value, maxBytes).getBytes(StandardCharsets.UTF_8);
    }

    public static Object parse(String raw) {
        return parse(raw, RelayLimits.MAX_MESSAGE_BYTES);
    }

    public static Object parse(String raw, int maxBytes) {
        if (raw == null) throw RelayException.validation("Missing JSON");
        if (maxBytes < 1) throw RelayException.validation("max_bytes must be a positive integer");
        if (utf8Size(raw) > maxBytes) throw RelayException.validation("JSON message exceeds the size limit");
        Parser parser = new Parser(raw);
        Object value = parser.value(0);
        parser.space();
        if (parser.index != raw.length()) throw RelayException.validation("Trailing JSON content");
        return value;
    }

    public static Object parse(byte[] raw) {
        return parse(raw, RelayLimits.MAX_MESSAGE_BYTES);
    }

    public static Object parse(byte[] raw, int maxBytes) {
        if (raw == null) throw RelayException.validation("Missing JSON");
        if (maxBytes < 1) throw RelayException.validation("max_bytes must be a positive integer");
        if (raw.length > maxBytes) throw RelayException.validation("JSON message exceeds the size limit");
        try {
            String text = StandardCharsets.UTF_8.newDecoder()
                    .onMalformedInput(CodingErrorAction.REPORT)
                    .onUnmappableCharacter(CodingErrorAction.REPORT)
                    .decode(ByteBuffer.wrap(raw)).toString();
            return parse(text, maxBytes);
        } catch (CharacterCodingException exc) {
            throw RelayException.validation("JSON must be UTF-8");
        }
    }

    public static int utf8Size(String value) {
        if (value == null) throw RelayException.validation("Missing string");
        int size = 0;
        for (int i = 0; i < value.length(); i++) {
            char c = value.charAt(i);
            if (c < 0x80) size++;
            else if (c < 0x800) size += 2;
            else if (Character.isHighSurrogate(c)) {
                if (i + 1 >= value.length() || !Character.isLowSurrogate(value.charAt(i + 1))) {
                    throw RelayException.validation("Unpaired Unicode surrogate");
                }
                size += 4;
                i++;
            } else if (Character.isLowSurrogate(c)) {
                throw RelayException.validation("Unpaired Unicode surrogate");
            } else size += 3;
        }
        return size;
    }

    static int compareCodePoints(String left, String right) {
        int i = 0;
        int j = 0;
        while (i < left.length() && j < right.length()) {
            int a = left.codePointAt(i);
            int b = right.codePointAt(j);
            if (a != b) return Integer.compare(a, b);
            i += Character.charCount(a);
            j += Character.charCount(b);
        }
        return Integer.compare(left.length() - i, right.length() - j);
    }

    private static void write(Object value, StringBuilder out, int depth) {
        if (depth > RelayLimits.MAX_JSON_DEPTH) throw RelayException.validation("JSON nesting is too deep");
        if (value == null) out.append("null");
        else if (value instanceof String) writeString((String) value, out);
        else if (value instanceof Boolean) out.append(((Boolean) value) ? "true" : "false");
        else if (value instanceof BigInteger) out.append(value.toString());
        else if (value instanceof Long || value instanceof Integer || value instanceof Short || value instanceof Byte) {
            out.append(value.toString());
        } else if (value instanceof Double) writeDouble((Double) value, out);
        else if (value instanceof Float) writeDouble((double) (Float) value, out);
        else if (value instanceof Map) writeMap((Map<?, ?>) value, out, depth);
        else if (value instanceof List) writeList((List<?>) value, out, depth);
        else throw RelayException.validation("Unsupported JSON value type");
    }

    private static void writeMap(Map<?, ?> value, StringBuilder out, int depth) {
        List<String> keys = new ArrayList<String>();
        for (Object key : value.keySet()) {
            if (!(key instanceof String)) throw RelayException.validation("JSON object keys must be strings");
            keys.add((String) key);
        }
        Collections.sort(keys, new Comparator<String>() {
            @Override public int compare(String left, String right) {
                return compareCodePoints(left, right);
            }
        });
        out.append('{');
        boolean first = true;
        for (String key : keys) {
            if (!first) out.append(',');
            first = false;
            writeString(key, out);
            out.append(':');
            write(value.get(key), out, depth + 1);
        }
        out.append('}');
    }

    private static void writeList(List<?> value, StringBuilder out, int depth) {
        out.append('[');
        boolean first = true;
        for (Object item : value) {
            if (!first) out.append(',');
            first = false;
            write(item, out, depth + 1);
        }
        out.append(']');
    }

    private static void writeString(String value, StringBuilder out) {
        utf8Size(value);
        out.append('"');
        for (int i = 0; i < value.length(); i++) {
            char c = value.charAt(i);
            switch (c) {
                case '"': out.append("\\\""); break;
                case '\\': out.append("\\\\"); break;
                case '\b': out.append("\\b"); break;
                case '\f': out.append("\\f"); break;
                case '\n': out.append("\\n"); break;
                case '\r': out.append("\\r"); break;
                case '\t': out.append("\\t"); break;
                default:
                    if (c < 0x20) {
                        out.append("\\u");
                        String hex = Integer.toHexString(c);
                        for (int pad = hex.length(); pad < 4; pad++) out.append('0');
                        out.append(hex);
                    } else out.append(c);
            }
        }
        out.append('"');
    }

    private static void writeDouble(double value, StringBuilder out) {
        if (Double.isNaN(value) || Double.isInfinite(value)) {
            throw RelayException.validation("Non-finite JSON numbers are not allowed");
        }
        boolean negative = Double.doubleToRawLongBits(value) < 0;
        double absolute = Math.abs(value);
        BigDecimal decimal = absolute == 0.0 ? BigDecimal.ZERO : shortestDecimal(absolute);
        String formatted = formatDouble(decimal);
        out.append(negative ? "-" : "").append(formatted);
    }

    /** Find Python's shortest round-tripping decimal, including closest/even tie handling. */
    private static BigDecimal shortestDecimal(double value) {
        BigDecimal exact = new BigDecimal(value);
        double previousDouble = Math.nextDown(value);
        BigDecimal previous = previousDouble == 0.0 ? BigDecimal.ZERO : new BigDecimal(previousDouble);
        BigDecimal lower = exact.add(previous).divide(TWO);
        BigDecimal upper;
        if (value == Double.MAX_VALUE) {
            upper = exact.add(exact.subtract(previous).divide(TWO));
        } else {
            upper = exact.add(new BigDecimal(Math.nextUp(value))).divide(TWO);
        }
        boolean inclusive = (Double.doubleToRawLongBits(value) & 1L) == 0;
        int exponent = exact.precision() - exact.scale() - 1;
        for (int precision = 1; precision <= 17; precision++) {
            BigDecimal step = BigDecimal.ONE.scaleByPowerOfTen(exponent - precision + 1);
            BigDecimal floor = exact.divide(step, 0, RoundingMode.FLOOR).multiply(step);
            BigDecimal ceil = exact.subtract(floor).signum() == 0 ? floor : floor.add(step);
            BigDecimal candidate = null;
            for (BigDecimal item : new BigDecimal[]{floor, ceil}) {
                if (!within(item, lower, upper, inclusive)) continue;
                if (Double.parseDouble(item.toString()) != value) continue;
                if (candidate == null) candidate = item;
                else {
                    int distance = item.subtract(exact).abs().compareTo(candidate.subtract(exact).abs());
                    if (distance < 0 || distance == 0 && isEven(item) && !isEven(candidate)) candidate = item;
                }
            }
            if (candidate != null) return candidate;
        }
        throw RelayException.validation("Unable to encode finite JSON number");
    }

    private static boolean within(BigDecimal value, BigDecimal lower, BigDecimal upper, boolean inclusive) {
        int low = value.compareTo(lower);
        int high = value.compareTo(upper);
        return inclusive ? low >= 0 && high <= 0 : low > 0 && high < 0;
    }

    private static boolean isEven(BigDecimal value) {
        return !value.abs().stripTrailingZeros().unscaledValue().testBit(0);
    }

    private static String formatDouble(BigDecimal decimal) {
        BigDecimal value = decimal.stripTrailingZeros();
        if (value.signum() == 0) return "0.0";
        String digits = value.unscaledValue().abs().toString();
        int exponent = value.precision() - value.scale() - 1;
        if (exponent < -4 || exponent >= 16) {
            StringBuilder out = new StringBuilder();
            out.append(digits.charAt(0));
            if (digits.length() > 1) out.append('.').append(digits.substring(1));
            out.append('e').append(exponent >= 0 ? '+' : '-');
            String magnitude = Integer.toString(Math.abs(exponent));
            for (int i = magnitude.length(); i < 2; i++) out.append('0');
            out.append(magnitude);
            return out.toString();
        }
        int point = value.precision() - value.scale();
        if (point <= 0) {
            StringBuilder out = new StringBuilder("0.");
            for (int i = point; i < 0; i++) out.append('0');
            return out.append(digits).toString();
        }
        if (point >= digits.length()) {
            StringBuilder out = new StringBuilder(digits);
            for (int i = digits.length(); i < point; i++) out.append('0');
            return out.append(".0").toString();
        }
        return digits.substring(0, point) + "." + digits.substring(point);
    }

    private static final class Parser {
        private final String raw;
        private int index;

        Parser(String raw) { this.raw = raw; }

        Object value(int depth) {
            if (depth > RelayLimits.MAX_JSON_DEPTH) fail("JSON nesting is too deep");
            space();
            if (index >= raw.length()) fail("Missing JSON value");
            char c = raw.charAt(index);
            if (c == '{') return object(depth + 1);
            if (c == '[') return array(depth + 1);
            if (c == '"') return string();
            if (c == 't') { literal("true"); return Boolean.TRUE; }
            if (c == 'f') { literal("false"); return Boolean.FALSE; }
            if (c == 'n') { literal("null"); return null; }
            if (c == '-' || c >= '0' && c <= '9') return number();
            fail("Invalid JSON value");
            return null;
        }

        private Map<String, Object> object(int depth) {
            index++;
            Map<String, Object> result = new LinkedHashMap<String, Object>();
            space();
            if (take('}')) return result;
            while (true) {
                space();
                if (index >= raw.length() || raw.charAt(index) != '"') fail("Invalid JSON object key");
                String key = string();
                if (result.containsKey(key)) fail("Duplicate JSON object key");
                space();
                expect(':');
                result.put(key, value(depth));
                space();
                if (take('}')) return result;
                expect(',');
            }
        }

        private List<Object> array(int depth) {
            index++;
            List<Object> result = new ArrayList<Object>();
            space();
            if (take(']')) return result;
            while (true) {
                result.add(value(depth));
                space();
                if (take(']')) return result;
                expect(',');
            }
        }

        private String string() {
            expect('"');
            StringBuilder out = new StringBuilder();
            while (index < raw.length()) {
                char c = raw.charAt(index++);
                if (c == '"') return out.toString();
                if (c < 0x20) fail("Control character in JSON string");
                if (c == '\\') {
                    if (index >= raw.length()) fail("Truncated JSON escape");
                    char escape = raw.charAt(index++);
                    switch (escape) {
                        case '"': out.append('"'); break;
                        case '\\': out.append('\\'); break;
                        case '/': out.append('/'); break;
                        case 'b': out.append('\b'); break;
                        case 'f': out.append('\f'); break;
                        case 'n': out.append('\n'); break;
                        case 'r': out.append('\r'); break;
                        case 't': out.append('\t'); break;
                        case 'u':
                            char first = unicodeEscape();
                            if (Character.isHighSurrogate(first)) {
                                if (index + 2 > raw.length() || raw.charAt(index) != '\\'
                                        || raw.charAt(index + 1) != 'u') fail("Unpaired Unicode surrogate");
                                index += 2;
                                char second = unicodeEscape();
                                if (!Character.isLowSurrogate(second)) fail("Unpaired Unicode surrogate");
                                out.append(first).append(second);
                            } else if (Character.isLowSurrogate(first)) fail("Unpaired Unicode surrogate");
                            else out.append(first);
                            break;
                        default: fail("Invalid JSON escape");
                    }
                } else if (Character.isHighSurrogate(c)) {
                    if (index >= raw.length() || !Character.isLowSurrogate(raw.charAt(index))) {
                        fail("Unpaired Unicode surrogate");
                    }
                    out.append(c).append(raw.charAt(index++));
                } else if (Character.isLowSurrogate(c)) fail("Unpaired Unicode surrogate");
                else out.append(c);
            }
            fail("Unterminated JSON string");
            return null;
        }

        private char unicodeEscape() {
            if (index + 4 > raw.length()) fail("Truncated Unicode escape");
            int value = 0;
            for (int i = 0; i < 4; i++) {
                char c = raw.charAt(index++);
                int digit = c >= '0' && c <= '9' ? c - '0'
                        : c >= 'a' && c <= 'f' ? c - 'a' + 10
                        : c >= 'A' && c <= 'F' ? c - 'A' + 10 : -1;
                if (digit < 0) fail("Invalid Unicode escape");
                value = value << 4 | digit;
            }
            return (char) value;
        }

        private Object number() {
            int start = index;
            take('-');
            if (take('0')) {
                if (index < raw.length() && raw.charAt(index) >= '0' && raw.charAt(index) <= '9') {
                    fail("Leading zero in JSON number");
                }
            } else {
                if (index >= raw.length() || raw.charAt(index) < '1' || raw.charAt(index) > '9') {
                    fail("Invalid JSON number");
                }
                while (index < raw.length() && raw.charAt(index) >= '0' && raw.charAt(index) <= '9') index++;
            }
            boolean integral = true;
            if (take('.')) {
                integral = false;
                int digits = index;
                while (index < raw.length() && raw.charAt(index) >= '0' && raw.charAt(index) <= '9') index++;
                if (digits == index) fail("Missing JSON fraction");
            }
            if (index < raw.length() && (raw.charAt(index) == 'e' || raw.charAt(index) == 'E')) {
                integral = false;
                index++;
                if (index < raw.length() && (raw.charAt(index) == '+' || raw.charAt(index) == '-')) index++;
                int digits = index;
                while (index < raw.length() && raw.charAt(index) >= '0' && raw.charAt(index) <= '9') index++;
                if (digits == index) fail("Missing JSON exponent");
            }
            String token = raw.substring(start, index);
            try {
                if (integral) {
                    BigInteger integer = new BigInteger(token);
                    return integer.compareTo(MIN_LONG) >= 0 && integer.compareTo(MAX_LONG) <= 0
                            ? Long.valueOf(integer.longValue()) : integer;
                }
                double value = Double.parseDouble(token);
                if (Double.isNaN(value) || Double.isInfinite(value)) fail("Non-finite JSON number");
                return Double.valueOf(value);
            } catch (NumberFormatException exc) {
                fail("Invalid JSON number");
                return null;
            }
        }

        private void literal(String expected) {
            if (!raw.startsWith(expected, index)) fail("Invalid JSON literal");
            index += expected.length();
        }

        private void space() {
            while (index < raw.length()) {
                char c = raw.charAt(index);
                if (c != ' ' && c != '\t' && c != '\r' && c != '\n') break;
                index++;
            }
        }

        private boolean take(char expected) {
            if (index < raw.length() && raw.charAt(index) == expected) { index++; return true; }
            return false;
        }

        private void expect(char expected) {
            if (!take(expected)) fail("Expected JSON delimiter");
        }

        private void fail(String message) { throw RelayException.validation(message); }
    }
}
