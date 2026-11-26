package com.namastebuddha.app.core;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** Small strict JSON codec used by the durable queue; deliberately has no Android or third-party dependency. */
final class JsonValues {
    private static final int MAX_DEPTH = 40;

    private JsonValues() { }

    static Object parse(String raw) {
        if (raw == null) throw new JsonException("Missing JSON");
        Parser parser = new Parser(raw);
        Object value = parser.value(0);
        parser.space();
        if (parser.index != raw.length()) parser.fail("Trailing JSON content");
        return value;
    }

    static String stringify(Object value) {
        StringBuilder out = new StringBuilder();
        write(value, out, 0);
        return out.toString();
    }

    static int utf8Size(String value) {
        int size = 0;
        for (int i = 0; i < value.length(); i++) {
            char c = value.charAt(i);
            if (c < 0x80) size++;
            else if (c < 0x800) size += 2;
            else if (Character.isHighSurrogate(c)) {
                if (i + 1 >= value.length() || !Character.isLowSurrogate(value.charAt(i + 1))) {
                    throw new JsonException("Unpaired Unicode surrogate");
                }
                size += 4;
                i++;
            } else if (Character.isLowSurrogate(c)) {
                throw new JsonException("Unpaired Unicode surrogate");
            } else size += 3;
        }
        return size;
    }

    private static void write(Object value, StringBuilder out, int depth) {
        if (depth > MAX_DEPTH) throw new JsonException("JSON nesting is too deep");
        if (value == null) out.append("null");
        else if (value instanceof String) writeString((String) value, out);
        else if (value instanceof Boolean) out.append(value.toString());
        else if (value instanceof Long || value instanceof Integer) out.append(value.toString());
        else if (value instanceof Double) {
            double number = (Double) value;
            if (Double.isNaN(number) || Double.isInfinite(number)) throw new JsonException("Non-finite JSON number");
            out.append(Double.toString(number));
        } else if (value instanceof Map) {
            out.append('{');
            boolean first = true;
            for (Map.Entry<?, ?> entry : ((Map<?, ?>) value).entrySet()) {
                if (!(entry.getKey() instanceof String)) throw new JsonException("JSON object key is not a string");
                if (!first) out.append(',');
                first = false;
                writeString((String) entry.getKey(), out);
                out.append(':');
                write(entry.getValue(), out, depth + 1);
            }
            out.append('}');
        } else if (value instanceof List) {
            out.append('[');
            boolean first = true;
            for (Object item : (List<?>) value) {
                if (!first) out.append(',');
                first = false;
                write(item, out, depth + 1);
            }
            out.append(']');
        } else throw new JsonException("Unsupported JSON value");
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

    static final class JsonException extends RuntimeException {
        private static final long serialVersionUID = 1L;
        JsonException(String message) { super(message); }
    }

    private static final class Parser {
        private final String raw;
        private int index;

        Parser(String raw) { this.raw = raw; }

        Object value(int depth) {
            if (depth > MAX_DEPTH) fail("JSON nesting is too deep");
            space();
            if (index >= raw.length()) fail("Missing JSON value");
            char c = raw.charAt(index);
            if (c == '{') return object(depth + 1);
            if (c == '[') return array(depth + 1);
            if (c == '"') return string();
            if (c == 't') { literal("true"); return Boolean.TRUE; }
            if (c == 'f') { literal("false"); return Boolean.FALSE; }
            if (c == 'n') { literal("null"); return null; }
            if (c == '-' || (c >= '0' && c <= '9')) return number();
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
                                if (index + 2 > raw.length() || raw.charAt(index) != '\\' || raw.charAt(index + 1) != 'u') {
                                    fail("Unpaired Unicode surrogate");
                                }
                                index += 2;
                                char second = unicodeEscape();
                                if (!Character.isLowSurrogate(second)) fail("Unpaired Unicode surrogate");
                                out.append(first);
                                out.append(second);
                            } else if (Character.isLowSurrogate(first)) {
                                fail("Unpaired Unicode surrogate");
                            } else out.append(first);
                            break;
                        default: fail("Invalid JSON escape");
                    }
                } else if (Character.isHighSurrogate(c)) {
                    if (index >= raw.length() || !Character.isLowSurrogate(raw.charAt(index))) fail("Unpaired Unicode surrogate");
                    out.append(c).append(raw.charAt(index++));
                } else if (Character.isLowSurrogate(c)) {
                    fail("Unpaired Unicode surrogate");
                } else out.append(c);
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
                value = (value << 4) | digit;
            }
            return (char) value;
        }

        private Number number() {
            int start = index;
            take('-');
            if (take('0')) {
                if (index < raw.length() && raw.charAt(index) >= '0' && raw.charAt(index) <= '9') fail("Leading zero in JSON number");
            } else {
                if (index >= raw.length() || raw.charAt(index) < '1' || raw.charAt(index) > '9') fail("Invalid JSON number");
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
                if (integral) return Long.valueOf(token);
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

        private void fail(String message) { throw new JsonException(message); }
    }
}
