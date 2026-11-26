package com.namastebuddha.app.core.relay;

import com.namastebuddha.app.core.relay.RelayTransport.RelayTransportException;

import java.nio.ByteBuffer;
import java.nio.charset.CharacterCodingException;
import java.nio.charset.CodingErrorAction;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/** Caller-thread transport for immutable relay evidence. No Android dependencies. */
public interface RelayTransport {
    void putImmutable(String relativePath, byte[] payload) throws Exception;

    byte[] get(String relativePath) throws Exception;

    RemotePage list(String relativePath, int pageSize, String cursor) throws Exception;

    final class RemoteFile {
        private final String id;
        private final String name;
        private final String path;
        private final Long size;
        private final boolean folder;
        private final boolean file;

        public RemoteFile(String id, String name, String path, Long size,
                          boolean folder, boolean file) {
            this.id = id;
            this.name = name;
            this.path = path;
            this.size = size;
            this.folder = folder;
            this.file = file;
        }

        public String id() { return id; }
        public String name() { return name; }
        public String path() { return path; }
        public Long size() { return size; }
        public boolean folder() { return folder; }
        public boolean file() { return file; }
    }

    final class RemotePage {
        private final List<RemoteFile> items;
        private final String nextCursor;

        public RemotePage(List<RemoteFile> items, String nextCursor) {
            if (items == null) {
                throw new IllegalArgumentException("items are required");
            }
            this.items = Collections.unmodifiableList(new ArrayList<RemoteFile>(items));
            this.nextCursor = nextCursor;
        }

        public List<RemoteFile> items() { return items; }
        public String nextCursor() { return nextCursor; }
    }

    /** Checked, sanitized transport failure. Messages are selected only from safe constants. */
    final class RelayTransportException extends Exception {
        private static final long serialVersionUID = 1L;
        private final String code;
        private final Integer status;

        public RelayTransportException(String code) {
            this(code, null);
        }

        public RelayTransportException(String code, Integer status) {
            super(safeMessage(code, status));
            this.code = safeCode(code);
            this.status = status != null && status >= 100 && status <= 599 ? status : null;
        }

        public String code() { return code; }
        public Integer status() { return status; }

        private static String safeCode(String code) {
            if (code == null) {
                return "transport_error";
            }
            String value = code.toLowerCase(Locale.ROOT);
            if (value.matches("[a-z][a-z0-9_]{0,63}")) {
                return value;
            }
            return "transport_error";
        }

        private static String safeMessage(String code, Integer status) {
            String safe = safeCode(code);
            String message;
            switch (safe) {
                case "invalid_path": message = "OneDrive relay path is invalid."; break;
                case "invalid_cursor": message = "OneDrive listing cursor is invalid."; break;
                case "size_limit": message = "OneDrive response exceeds the byte limit."; break;
                case "invalid_response": message = "OneDrive returned an invalid response."; break;
                case "untrusted_redirect": message = "OneDrive returned an untrusted remote URL."; break;
                case "redirect_limit": message = "OneDrive redirect limit was exceeded."; break;
                case "invalid_token": message = "OneDrive authorization token is invalid."; break;
                case "network_error": message = "OneDrive network request failed."; break;
                case "interrupted": message = "OneDrive operation was interrupted."; break;
                case "unauthorized": message = "OneDrive authorization failed."; break;
                case "not_found": message = "OneDrive relay object was not found."; break;
                case "conflict": message = "OneDrive relay object already exists."; break;
                case "rate_limited": message = "OneDrive rate limit was reached."; break;
                case "server_error": message = "OneDrive service request failed."; break;
                case "http_error": message = "OneDrive HTTP request failed."; break;
                case "incomplete_upload": message = "OneDrive upload did not complete."; break;
                case "oauth_error": message = "OneDrive OAuth request failed."; break;
                case "oauth_timeout": message = "OneDrive device authorization timed out."; break;
                case "invalid_argument": message = "OneDrive transport argument is invalid."; break;
                default: message = "OneDrive transport operation failed."; break;
            }
            if (status != null && status >= 100 && status <= 599) {
                return message + " HTTP " + status + ".";
            }
            return message;
        }
    }
}

/** Small strict JSON reader shared by the Graph and OAuth sources. */
final class RelayJson {
    private static final int MAX_DEPTH = 32;
    private static final int MAX_STRING = 16384;

    private RelayJson() { }

    static Map<String, Object> object(byte[] bytes) throws RelayTransportException {
        try {
            String text = StandardCharsets.UTF_8.newDecoder()
                    .onMalformedInput(CodingErrorAction.REPORT)
                    .onUnmappableCharacter(CodingErrorAction.REPORT)
                    .decode(ByteBuffer.wrap(bytes)).toString();
            Object value = new Parser(text).parseDocument();
            if (!(value instanceof Map)) {
                throw new RelayTransportException("invalid_response");
            }
            return objectValue(value);
        } catch (RelayTransportException exc) {
            throw exc;
        } catch (CharacterCodingException exc) {
            throw new RelayTransportException("invalid_response");
        } catch (RuntimeException exc) {
            throw new RelayTransportException("invalid_response");
        }
    }

    @SuppressWarnings("unchecked")
    static Map<String, Object> objectValue(Object value) throws RelayTransportException {
        if (!(value instanceof Map)) {
            throw new RelayTransportException("invalid_response");
        }
        return (Map<String, Object>) value;
    }

    @SuppressWarnings("unchecked")
    static List<Object> arrayValue(Object value) throws RelayTransportException {
        if (!(value instanceof List)) {
            throw new RelayTransportException("invalid_response");
        }
        return (List<Object>) value;
    }

    static String quote(String value) {
        StringBuilder out = new StringBuilder(value.length() + 16);
        out.append('"');
        for (int i = 0; i < value.length(); i++) {
            char ch = value.charAt(i);
            switch (ch) {
                case '"': out.append("\\\""); break;
                case '\\': out.append("\\\\"); break;
                case '\b': out.append("\\b"); break;
                case '\f': out.append("\\f"); break;
                case '\n': out.append("\\n"); break;
                case '\r': out.append("\\r"); break;
                case '\t': out.append("\\t"); break;
                default:
                    if (ch < 0x20) {
                        out.append(String.format(Locale.ROOT, "\\u%04x", (int) ch));
                    } else {
                        out.append(ch);
                    }
            }
        }
        return out.append('"').toString();
    }

    static final class Number {
        private final String raw;

        private Number(String raw) { this.raw = raw; }

        long exactLong() throws RelayTransportException {
            try {
                return Long.parseLong(raw);
            } catch (NumberFormatException exc) {
                throw new RelayTransportException("invalid_response");
            }
        }
    }

    private static final class Parser {
        private final String text;
        private int position;

        private Parser(String text) { this.text = text; }

        Object parseDocument() throws RelayTransportException {
            Object value = parseValue(0);
            whitespace();
            if (position != text.length()) {
                throw new RelayTransportException("invalid_response");
            }
            return value;
        }

        private Object parseValue(int depth) throws RelayTransportException {
            if (depth > MAX_DEPTH) {
                throw new RelayTransportException("invalid_response");
            }
            whitespace();
            if (position >= text.length()) {
                throw new RelayTransportException("invalid_response");
            }
            char ch = text.charAt(position);
            if (ch == '{') return parseObject(depth + 1);
            if (ch == '[') return parseArray(depth + 1);
            if (ch == '"') return parseString();
            if (ch == 't') return parseLiteral("true", Boolean.TRUE);
            if (ch == 'f') return parseLiteral("false", Boolean.FALSE);
            if (ch == 'n') return parseLiteral("null", null);
            if (ch == '-' || (ch >= '0' && ch <= '9')) return parseNumber();
            throw new RelayTransportException("invalid_response");
        }

        private Map<String, Object> parseObject(int depth) throws RelayTransportException {
            position++;
            Map<String, Object> result = new LinkedHashMap<String, Object>();
            whitespace();
            if (take('}')) return result;
            while (true) {
                whitespace();
                if (position >= text.length() || text.charAt(position) != '"') {
                    throw new RelayTransportException("invalid_response");
                }
                String key = parseString();
                if (result.containsKey(key)) {
                    throw new RelayTransportException("invalid_response");
                }
                whitespace();
                expect(':');
                result.put(key, parseValue(depth));
                whitespace();
                if (take('}')) return result;
                expect(',');
            }
        }

        private List<Object> parseArray(int depth) throws RelayTransportException {
            position++;
            List<Object> result = new ArrayList<Object>();
            whitespace();
            if (take(']')) return result;
            while (true) {
                result.add(parseValue(depth));
                whitespace();
                if (take(']')) return result;
                expect(',');
            }
        }

        private String parseString() throws RelayTransportException {
            expect('"');
            StringBuilder out = new StringBuilder();
            while (position < text.length()) {
                char ch = text.charAt(position++);
                if (ch == '"') {
                    if (out.length() > MAX_STRING) {
                        throw new RelayTransportException("invalid_response");
                    }
                    return out.toString();
                }
                if (ch < 0x20) {
                    throw new RelayTransportException("invalid_response");
                }
                if (ch != '\\') {
                    if (Character.isHighSurrogate(ch)) {
                        if (position >= text.length() || !Character.isLowSurrogate(text.charAt(position))) {
                            throw new RelayTransportException("invalid_response");
                        }
                        out.append(ch).append(text.charAt(position++));
                    } else if (Character.isLowSurrogate(ch)) {
                        throw new RelayTransportException("invalid_response");
                    }
                    out.append(ch);
                    continue;
                }
                if (position >= text.length()) {
                    throw new RelayTransportException("invalid_response");
                }
                char escaped = text.charAt(position++);
                switch (escaped) {
                    case '"': out.append('"'); break;
                    case '\\': out.append('\\'); break;
                    case '/': out.append('/'); break;
                    case 'b': out.append('\b'); break;
                    case 'f': out.append('\f'); break;
                    case 'n': out.append('\n'); break;
                    case 'r': out.append('\r'); break;
                    case 't': out.append('\t'); break;
                    case 'u':
                        char first = hex4();
                        if (Character.isHighSurrogate(first)) {
                            if (position + 2 > text.length() || text.charAt(position) != '\\'
                                    || text.charAt(position + 1) != 'u') {
                                throw new RelayTransportException("invalid_response");
                            }
                            position += 2;
                            char second = hex4();
                            if (!Character.isLowSurrogate(second)) {
                                throw new RelayTransportException("invalid_response");
                            }
                            out.append(first).append(second);
                        } else if (Character.isLowSurrogate(first)) {
                            throw new RelayTransportException("invalid_response");
                        } else {
                            out.append(first);
                        }
                        break;
                    default: throw new RelayTransportException("invalid_response");
                }
            }
            throw new RelayTransportException("invalid_response");
        }

        private char hex4() throws RelayTransportException {
            if (position + 4 > text.length()) {
                throw new RelayTransportException("invalid_response");
            }
            int value = 0;
            for (int i = 0; i < 4; i++) {
                char ch = text.charAt(position++);
                int digit;
                if (ch >= '0' && ch <= '9') digit = ch - '0';
                else if (ch >= 'a' && ch <= 'f') digit = ch - 'a' + 10;
                else if (ch >= 'A' && ch <= 'F') digit = ch - 'A' + 10;
                else throw new RelayTransportException("invalid_response");
                value = (value << 4) | digit;
            }
            return (char) value;
        }

        private Number parseNumber() throws RelayTransportException {
            int start = position;
            take('-');
            if (take('0')) {
                if (position < text.length() && digit(text.charAt(position))) {
                    throw new RelayTransportException("invalid_response");
                }
            } else {
                if (position >= text.length() || text.charAt(position) < '1' || text.charAt(position) > '9') {
                    throw new RelayTransportException("invalid_response");
                }
                while (position < text.length() && digit(text.charAt(position))) position++;
            }
            if (take('.')) {
                int fraction = position;
                while (position < text.length() && digit(text.charAt(position))) position++;
                if (fraction == position) throw new RelayTransportException("invalid_response");
            }
            if (position < text.length() && (text.charAt(position) == 'e' || text.charAt(position) == 'E')) {
                position++;
                if (position < text.length() && (text.charAt(position) == '+' || text.charAt(position) == '-')) position++;
                int exponent = position;
                while (position < text.length() && digit(text.charAt(position))) position++;
                if (exponent == position) throw new RelayTransportException("invalid_response");
            }
            if (position - start > 128) {
                throw new RelayTransportException("invalid_response");
            }
            return new Number(text.substring(start, position));
        }

        private Object parseLiteral(String literal, Object value) throws RelayTransportException {
            if (!text.startsWith(literal, position)) {
                throw new RelayTransportException("invalid_response");
            }
            position += literal.length();
            return value;
        }

        private static boolean digit(char ch) {
            return ch >= '0' && ch <= '9';
        }

        private void whitespace() {
            while (position < text.length()) {
                char ch = text.charAt(position);
                if (ch == ' ' || ch == '\t' || ch == '\r' || ch == '\n') position++;
                else break;
            }
        }

        private boolean take(char expected) {
            if (position < text.length() && text.charAt(position) == expected) {
                position++;
                return true;
            }
            return false;
        }

        private void expect(char expected) throws RelayTransportException {
            if (!take(expected)) {
                throw new RelayTransportException("invalid_response");
            }
        }
    }
}
