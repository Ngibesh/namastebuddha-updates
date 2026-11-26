package com.namastebuddha.app.core.relay;

import com.namastebuddha.app.core.relay.RelayTransport.RelayTransportException;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URI;
import java.net.URL;
import java.nio.ByteBuffer;
import java.nio.charset.CharacterCodingException;
import java.nio.charset.CodingErrorAction;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * Immutable OneDrive Graph transport. Every operation blocks on the caller thread;
 * callers must integrate it off the Android main thread. The default HTTP adapter is
 * pure Java HttpURLConnection and accepts only the HTTPS URLs validated below.
 */
public final class GraphRelayTransport implements RelayTransport {
    public static final String GRAPH_BASE = "https://graph.microsoft.com/v1.0";
    public static final String RELAY_ROOT = "Namaste Buddha ERP/DEVICE_RELAY/v1";
    public static final int MAX_FILE_BYTES = 512 * 1024;
    public static final int MAX_PAGE_SIZE = 200;
    public static final int MAX_REDIRECTS = 5;
    static final int MAX_HEADERS = 100;
    static final int MAX_HEADER_BYTES = 32 * 1024;
    static final int MAX_HEADER_VALUE = 8192;
    static final int MAX_URL_LENGTH = 8192;
    private static final int CONNECT_TIMEOUT_MS = 15_000;
    private static final int READ_TIMEOUT_MS = 60_000;
    private static final String SELECT = "id,name,size,lastModifiedDateTime,file,folder";

    public interface TokenProvider {
        String getToken() throws Exception;
    }

    private final TokenProvider tokens;
    private final Http http;

    public GraphRelayTransport(TokenProvider tokens) {
        this(tokens, URL_CONNECTION_HTTP);
    }

    GraphRelayTransport(TokenProvider tokens, Http http) {
        if (tokens == null || http == null) {
            throw new IllegalArgumentException("transport dependencies are required");
        }
        this.tokens = tokens;
        this.http = http;
    }

    static Http defaultHttpForOAuth() {
        return URL_CONNECTION_HTTP;
    }

    @Override
    public void putImmutable(String relativePath, byte[] payload) throws Exception {
        String path = validateRelativePath(relativePath);
        if (payload == null || payload.length == 0 || payload.length > MAX_FILE_BYTES) {
            throw new RelayTransportException("size_limit");
        }
        final byte[] bytes = payload.clone();
        String name = path.substring(path.lastIndexOf('/') + 1);
        String sessionJson = "{\"item\":{\"@microsoft.graph.conflictBehavior\":\"fail\",\"name\":"
                + RelayJson.quote(name) + "}}";
        byte[] sessionBody = sessionJson.getBytes(StandardCharsets.UTF_8);
        try {
            Map<String, String> headers = authorizationHeaders();
            headers.put("Content-Type", "application/json");
            headers.put("Accept", "application/json");
            String uploadUrl;
            try (HttpResponse response = send("POST", driveUrl(path, "createUploadSession"), headers, sessionBody)) {
                requireHeaders(response);
                if (response.status() >= 400) {
                    throw httpFailure(response.status());
                }
                if (response.status() != 200 && response.status() != 201) {
                    throw new RelayTransportException("invalid_response", response.status());
                }
                Map<String, Object> body = RelayJson.object(readBounded(response, MAX_FILE_BYTES));
                Object value = body.get("uploadUrl");
                if (!(value instanceof String)) {
                    throw new RelayTransportException("invalid_response");
                }
                uploadUrl = validateUploadUrl((String) value).toString();
            }

            Map<String, String> uploadHeaders = new LinkedHashMap<String, String>();
            uploadHeaders.put("Content-Type", "application/octet-stream");
            uploadHeaders.put("Accept-Encoding", "identity");
            uploadHeaders.put("Content-Length", Integer.toString(bytes.length));
            uploadHeaders.put("Content-Range", "bytes 0-" + (bytes.length - 1) + "/" + bytes.length);
            try (HttpResponse response = uploadWithRedirects(uploadUrl, uploadHeaders, bytes)) {
                requireHeaders(response);
                if (response.status() >= 400) {
                    throw httpFailure(response.status());
                }
                if (response.status() != 200 && response.status() != 201) {
                    throw new RelayTransportException("incomplete_upload", response.status());
                }
                RelayJson.object(readBounded(response, MAX_FILE_BYTES));
            }
        } catch (RelayTransportException exc) {
            if ("conflict".equals(exc.code())) {
                try {
                    if (java.util.Arrays.equals(get(path), bytes)) {
                        return;
                    }
                } catch (Exception ignored) {
                    // Preserve the original sanitized conflict without exposing retry details.
                }
            }
            throw exc;
        }
    }

    @Override
    public byte[] get(String relativePath) throws Exception {
        String path = validateRelativePath(relativePath);
        String url = driveUrl(path, "content");
        validateGraphUrl(url);
        Map<String, String> headers = authorizationHeaders();
        for (int redirects = 0; redirects <= MAX_REDIRECTS; redirects++) {
            try (HttpResponse response = send("GET", url, headers, null)) {
                requireHeaders(response);
                int status = response.status();
                if (isRedirect(status)) {
                    if (redirects == MAX_REDIRECTS) {
                        throw new RelayTransportException("redirect_limit", status);
                    }
                    url = redirectLocation(response, false).toString();
                    headers = Collections.emptyMap();
                    continue;
                }
                if (status >= 400) {
                    throw httpFailure(status);
                }
                if (status < 200 || status >= 300) {
                    throw new RelayTransportException("invalid_response", status);
                }
                return readBounded(response, MAX_FILE_BYTES);
            }
        }
        throw new RelayTransportException("redirect_limit");
    }

    @Override
    public RemotePage list(String relativePath, int pageSize, String cursor) throws Exception {
        String path = validateRelativePath(relativePath);
        if (pageSize < 1 || pageSize > MAX_PAGE_SIZE) {
            throw new RelayTransportException("invalid_argument");
        }
        String url = cursor == null ? childrenUrl(path, pageSize)
                : validateListingCursor(cursor, path, pageSize);
        validateGraphUrl(url);
        try (HttpResponse response = send("GET", url, authorizationHeaders(), null)) {
            requireHeaders(response);
            int status = response.status();
            if (status == 404 && cursor == null) {
                return new RemotePage(Collections.<RemoteFile>emptyList(), null);
            }
            if (status >= 400) {
                throw httpFailure(status);
            }
            if (status < 200 || status >= 300) {
                throw new RelayTransportException("invalid_response", status);
            }
            Map<String, Object> body = RelayJson.object(readBounded(response, MAX_FILE_BYTES));
            List<Object> values = RelayJson.arrayValue(body.get("value"));
            if (values.size() > pageSize) {
                throw new RelayTransportException("invalid_response");
            }
            List<RemoteFile> items = new ArrayList<RemoteFile>();
            for (Object value : values) {
                Map<String, Object> item = RelayJson.objectValue(value);
                Object rawName = item.get("name");
                if (!(rawName instanceof String)) {
                    throw new RelayTransportException("invalid_response");
                }
                String name = (String) rawName;
                validateName(name);
                Object rawId = item.get("id");
                if (rawId != null && (!(rawId instanceof String) || ((String) rawId).length() > 1024)) {
                    throw new RelayTransportException("invalid_response");
                }
                Long size = null;
                Object rawSize = item.get("size");
                if (rawSize != null) {
                    if (!(rawSize instanceof RelayJson.Number)) {
                        throw new RelayTransportException("invalid_response");
                    }
                    long parsed = ((RelayJson.Number) rawSize).exactLong();
                    if (parsed < 0) {
                        throw new RelayTransportException("invalid_response");
                    }
                    size = Long.valueOf(parsed);
                }
                items.add(new RemoteFile(rawId == null ? null : (String) rawId, name,
                        path + "/" + name, size,
                        item.get("folder") instanceof Map<?, ?>,
                        item.get("file") instanceof Map<?, ?>));
            }
            Collections.sort(items, new Comparator<RemoteFile>() {
                @Override
                public int compare(RemoteFile left, RemoteFile right) {
                    return left.name().compareTo(right.name());
                }
            });
            Object next = body.get("@odata.nextLink");
            String nextCursor = null;
            if (next != null) {
                if (!(next instanceof String)) {
                    throw new RelayTransportException("invalid_response");
                }
                try {
                    nextCursor = validateListingCursor((String) next, path, pageSize);
                } catch (RelayTransportException exc) {
                    throw new RelayTransportException("untrusted_redirect");
                }
            }
            return new RemotePage(items, nextCursor);
        }
    }

    private HttpResponse uploadWithRedirects(String url, Map<String, String> headers, byte[] body)
            throws RelayTransportException {
        String method = "PUT";
        byte[] requestBody = body;
        Map<String, String> requestHeaders = headers;
        for (int redirects = 0; redirects <= MAX_REDIRECTS; redirects++) {
            validateUploadUrl(url);
            try (HttpResponse response = send(method, url, requestHeaders, requestBody)) {
                requireHeaders(response);
                int status = response.status();
                if (isRedirect(status)) {
                    if (redirects == MAX_REDIRECTS) {
                        throw new RelayTransportException("redirect_limit", status);
                    }
                    url = redirectLocation(response, false).toString();
                    if (status == 301 || status == 302 || status == 303) {
                        method = "GET";
                        requestBody = null;
                        requestHeaders = Collections.emptyMap();
                    } else {
                        requestHeaders = new LinkedHashMap<String, String>(requestHeaders);
                    }
                    continue;
                }
                return new DetachedResponse(response);
            }
        }
        throw new RelayTransportException("redirect_limit");
    }

    /** Copies response state because the originating connection is closed before return. */
    private static final class DetachedResponse implements HttpResponse {
        private final int status;
        private final Map<String, List<String>> headers;
        private final byte[] body;

        private DetachedResponse(HttpResponse response) throws RelayTransportException {
            status = response.status();
            headers = response.headers();
            body = readBounded(response, MAX_FILE_BYTES);
        }

        @Override public int status() { return status; }
        @Override public Map<String, List<String>> headers() { return headers; }
        @Override public InputStream body() { return new java.io.ByteArrayInputStream(body); }
        @Override public void close() { }
    }

    private Map<String, String> authorizationHeaders() throws RelayTransportException {
        String token;
        try {
            token = tokens.getToken();
        } catch (InterruptedException exc) {
            Thread.currentThread().interrupt();
            throw new RelayTransportException("interrupted");
        } catch (Exception exc) {
            throw new RelayTransportException("invalid_token");
        }
        validateToken(token, MAX_HEADER_VALUE);
        Map<String, String> headers = new LinkedHashMap<String, String>();
        headers.put("Authorization", "Bearer " + token);
        headers.put("Accept", "application/json");
        headers.put("Accept-Encoding", "identity");
        return headers;
    }

    private HttpResponse send(String method, String url, Map<String, String> headers, byte[] body)
            throws RelayTransportException {
        validateHttps(url);
        try {
            return http.send(new Request(method, url, headers, body));
        } catch (InterruptedException exc) {
            Thread.currentThread().interrupt();
            throw new RelayTransportException("interrupted");
        } catch (IOException exc) {
            throw new RelayTransportException("network_error");
        } catch (RuntimeException exc) {
            throw new RelayTransportException("network_error");
        }
    }

    static void validateToken(String token, int maximum) throws RelayTransportException {
        if (token == null || token.length() == 0 || token.length() > maximum) {
            throw new RelayTransportException("invalid_token");
        }
        for (int i = 0; i < token.length(); i++) {
            char ch = token.charAt(i);
            if (ch <= 0x20 || ch >= 0x7f) {
                throw new RelayTransportException("invalid_token");
            }
        }
    }

    static String validateRelativePath(String path) throws RelayTransportException {
        if (path == null || path.length() == 0 || path.length() > 1024 || path.startsWith("/")
                || path.indexOf('\\') >= 0) {
            throw new RelayTransportException("invalid_path");
        }
        String[] parts = path.split("/", -1);
        for (String part : parts) {
            if (part.length() == 0 || ".".equals(part) || "..".equals(part)) {
                throw new RelayTransportException("invalid_path");
            }
            for (int i = 0; i < part.length(); i++) {
                char ch = part.charAt(i);
                if (Character.isISOControl(ch) || Character.isSurrogate(ch)) {
                    throw new RelayTransportException("invalid_path");
                }
            }
        }
        return path;
    }

    private static void validateName(String name) throws RelayTransportException {
        if (name == null || name.length() == 0 || name.length() > 1024 || name.indexOf('/') >= 0
                || name.indexOf('\\') >= 0 || ".".equals(name) || "..".equals(name)) {
            throw new RelayTransportException("invalid_response");
        }
        for (int i = 0; i < name.length(); i++) {
            char ch = name.charAt(i);
            if (Character.isISOControl(ch) || Character.isSurrogate(ch)) {
                throw new RelayTransportException("invalid_response");
            }
        }
    }

    static String driveUrl(String relativePath, String operation) throws RelayTransportException {
        String path = validateRelativePath(relativePath);
        return GRAPH_BASE + "/me/drive/root:/" + encodePath(RELAY_ROOT + "/" + path)
                + ":/" + operation;
    }

    private static String childrenUrl(String path, int pageSize) throws RelayTransportException {
        return driveUrl(path, "children") + "?%24select=" + percent(SELECT)
                + "&%24orderby=" + percent("name asc") + "&%24top=" + pageSize;
    }

    private static String encodePath(String path) {
        String[] parts = path.split("/", -1);
        StringBuilder out = new StringBuilder();
        for (int i = 0; i < parts.length; i++) {
            if (i > 0) out.append('/');
            out.append(percent(parts[i]));
        }
        return out.toString();
    }

    private static String percent(String value) {
        byte[] bytes = value.getBytes(StandardCharsets.UTF_8);
        StringBuilder out = new StringBuilder(bytes.length * 3);
        for (byte raw : bytes) {
            int ch = raw & 0xff;
            if ((ch >= 'A' && ch <= 'Z') || (ch >= 'a' && ch <= 'z')
                    || (ch >= '0' && ch <= '9') || ch == '-' || ch == '.' || ch == '_' || ch == '~') {
                out.append((char) ch);
            } else {
                out.append('%');
                out.append("0123456789ABCDEF".charAt(ch >>> 4));
                out.append("0123456789ABCDEF".charAt(ch & 15));
            }
        }
        return out.toString();
    }

    static URI validateGraphUrl(String value) throws RelayTransportException {
        URI uri = validateHttps(value);
        if (!"graph.microsoft.com".equals(host(uri))) {
            throw new RelayTransportException("untrusted_redirect");
        }
        return uri;
    }

    static URI validateUploadUrl(String value) throws RelayTransportException {
        URI uri = validateHttps(value);
        String host = host(uri);
        if (!trustedSubdomain(host, ".1drv.com") && !trustedSubdomain(host, ".onedrive.com")
                && !trustedSubdomain(host, ".sharepoint.com")) {
            throw new RelayTransportException("untrusted_redirect");
        }
        return uri;
    }

    private static boolean trustedSubdomain(String host, String suffix) {
        return host.length() > suffix.length() && host.endsWith(suffix) && validHost(host);
    }

    private static boolean validHost(String host) {
        if (host.length() == 0 || host.length() > 253) return false;
        for (String label : host.split("\\.", -1)) {
            if (label.length() == 0 || label.length() > 63 || label.startsWith("-") || label.endsWith("-")) {
                return false;
            }
            for (int i = 0; i < label.length(); i++) {
                char ch = label.charAt(i);
                if (!((ch >= 'a' && ch <= 'z') || (ch >= '0' && ch <= '9') || ch == '-')) {
                    return false;
                }
            }
        }
        return true;
    }

    private static URI redirectLocation(HttpResponse response, boolean graphAllowed)
            throws RelayTransportException {
        String location = singleHeader(response, "Location");
        if (location == null || location.length() > MAX_URL_LENGTH) {
            throw new RelayTransportException("invalid_response");
        }
        URI uri = validateHttps(location);
        String host = host(uri);
        if (!trustedSubdomain(host, ".files.1drv.com")
                && !(graphAllowed && "graph.microsoft.com".equals(host))) {
            throw new RelayTransportException("untrusted_redirect");
        }
        return uri;
    }

    private static URI validateHttps(String value) throws RelayTransportException {
        if (value == null || value.length() == 0 || value.length() > MAX_URL_LENGTH) {
            throw new RelayTransportException("untrusted_redirect");
        }
        try {
            URI uri = new URI(value);
            if (!"https".equalsIgnoreCase(uri.getScheme()) || uri.getHost() == null
                    || uri.getRawUserInfo() != null || uri.getRawFragment() != null
                    || (uri.getPort() != -1 && uri.getPort() != 443)
                    || uri.getRawPath() == null || !uri.getRawPath().startsWith("/")
                    || uri.isOpaque()) {
                throw new RelayTransportException("untrusted_redirect");
            }
            return uri;
        } catch (RelayTransportException exc) {
            throw exc;
        } catch (java.net.URISyntaxException exc) {
            throw new RelayTransportException("untrusted_redirect");
        } catch (RuntimeException exc) {
            throw new RelayTransportException("untrusted_redirect");
        }
    }

    private static String host(URI uri) {
        return uri.getHost().toLowerCase(Locale.ROOT);
    }

    static String validateListingCursor(String cursor, String path, int pageSize)
            throws RelayTransportException {
        validateRelativePath(path);
        if (cursor == null || cursor.length() > MAX_URL_LENGTH) {
            throw new RelayTransportException("invalid_cursor");
        }
        URI uri;
        try {
            uri = validateGraphUrl(cursor);
        } catch (RelayTransportException exc) {
            throw new RelayTransportException("invalid_cursor");
        }
        String expectedPath = URI.create(driveUrl(path, "children")).getRawPath();
        if (!expectedPath.equals(uri.getRawPath()) || uri.getRawQuery() == null) {
            throw new RelayTransportException("invalid_cursor");
        }
        Map<String, String> query;
        try {
            query = decodeQuery(uri.getRawQuery());
        } catch (RelayTransportException exc) {
            throw new RelayTransportException("invalid_cursor");
        }
        if (query.size() > 4 || !SELECT.equals(query.get("$select"))
                || !"name asc".equals(query.get("$orderby"))
                || !Integer.toString(pageSize).equals(query.get("$top"))) {
            throw new RelayTransportException("invalid_cursor");
        }
        for (String key : query.keySet()) {
            if (!"$select".equals(key) && !"$orderby".equals(key) && !"$top".equals(key)
                    && !"$skiptoken".equals(key)) {
                throw new RelayTransportException("invalid_cursor");
            }
            if (query.get(key).length() == 0 || query.get(key).length() > 4096) {
                throw new RelayTransportException("invalid_cursor");
            }
        }
        return cursor;
    }

    private static Map<String, String> decodeQuery(String query) throws RelayTransportException {
        Map<String, String> result = new LinkedHashMap<String, String>();
        String[] fields = query.split("&", -1);
        if (fields.length > 32) {
            throw new RelayTransportException("invalid_response");
        }
        for (String field : fields) {
            int equals = field.indexOf('=');
            if (equals <= 0 || equals != field.lastIndexOf('=')) {
                throw new RelayTransportException("invalid_response");
            }
            String key = decodeComponent(field.substring(0, equals));
            String value = decodeComponent(field.substring(equals + 1));
            if (result.containsKey(key)) {
                throw new RelayTransportException("invalid_response");
            }
            result.put(key, value);
        }
        return result;
    }

    static String decodeComponent(String value) throws RelayTransportException {
        if (value.length() > 4096) {
            throw new RelayTransportException("invalid_response");
        }
        ByteArrayOutputStream bytes = new ByteArrayOutputStream();
        for (int i = 0; i < value.length(); i++) {
            char ch = value.charAt(i);
            if (ch == '+') {
                bytes.write(' ');
            } else if (ch == '%') {
                if (i + 2 >= value.length()) {
                    throw new RelayTransportException("invalid_response");
                }
                bytes.write(hex(value.charAt(i + 1)) * 16 + hex(value.charAt(i + 2)));
                i += 2;
            } else {
                if (ch > 0x7f) {
                    throw new RelayTransportException("invalid_response");
                }
                bytes.write(ch);
            }
        }
        try {
            return StandardCharsets.UTF_8.newDecoder()
                    .onMalformedInput(CodingErrorAction.REPORT)
                    .onUnmappableCharacter(CodingErrorAction.REPORT)
                    .decode(ByteBuffer.wrap(bytes.toByteArray())).toString();
        } catch (CharacterCodingException exc) {
            throw new RelayTransportException("invalid_response");
        }
    }

    private static int hex(char ch) throws RelayTransportException {
        if (ch >= '0' && ch <= '9') return ch - '0';
        if (ch >= 'a' && ch <= 'f') return ch - 'a' + 10;
        if (ch >= 'A' && ch <= 'F') return ch - 'A' + 10;
        throw new RelayTransportException("invalid_response");
    }

    private static boolean isRedirect(int status) {
        return status == 301 || status == 302 || status == 303 || status == 307 || status == 308;
    }

    private static RelayTransportException httpFailure(int status) {
        String code;
        if (status == 401 || status == 403) code = "unauthorized";
        else if (status == 404) code = "not_found";
        else if (status == 409 || status == 412) code = "conflict";
        else if (status == 429) code = "rate_limited";
        else if (status >= 500) code = "server_error";
        else code = "http_error";
        return new RelayTransportException(code, status);
    }

    private static void requireHeaders(HttpResponse response) throws RelayTransportException {
        Map<String, List<String>> headers = response.headers();
        if (headers == null || headers.size() > MAX_HEADERS + 1) {
            throw new RelayTransportException("invalid_response");
        }
        int total = 0;
        int count = 0;
        for (Map.Entry<String, List<String>> entry : headers.entrySet()) {
            if (entry.getKey() == null) continue;
            count++;
            String name = entry.getKey();
            if (name.length() == 0 || name.length() > 256 || entry.getValue() == null
                    || entry.getValue().isEmpty()) {
                throw new RelayTransportException("invalid_response");
            }
            for (int i = 0; i < name.length(); i++) {
                char ch = name.charAt(i);
                if (ch <= 0x20 || ch >= 0x7f) {
                    throw new RelayTransportException("invalid_response");
                }
            }
            total += name.getBytes(StandardCharsets.UTF_8).length;
            for (String value : entry.getValue()) {
                if (value == null || value.length() > MAX_HEADER_VALUE) {
                    throw new RelayTransportException("invalid_response");
                }
                for (int i = 0; i < value.length(); i++) {
                    char ch = value.charAt(i);
                    if ((ch < 0x20 && ch != '\t') || ch == 0x7f) {
                        throw new RelayTransportException("invalid_response");
                    }
                }
                total += value.getBytes(StandardCharsets.UTF_8).length;
            }
        }
        if (count > MAX_HEADERS || total > MAX_HEADER_BYTES) {
            throw new RelayTransportException("invalid_response");
        }
    }

    private static String singleHeader(HttpResponse response, String wanted) {
        String found = null;
        for (Map.Entry<String, List<String>> entry : response.headers().entrySet()) {
            if (wanted.equalsIgnoreCase(entry.getKey())) {
                if (entry.getValue().size() != 1 || found != null) return null;
                found = entry.getValue().get(0);
            }
        }
        return found;
    }

    static byte[] readBounded(HttpResponse response, int maximum) throws RelayTransportException {
        requireHeaders(response);
        long declared = -1;
        int lengthHeaders = 0;
        String length = null;
        for (Map.Entry<String, List<String>> entry : response.headers().entrySet()) {
            if ("Content-Length".equalsIgnoreCase(entry.getKey())) {
                lengthHeaders += entry.getValue().size();
                if (entry.getValue().size() == 1) length = entry.getValue().get(0);
            }
        }
        if (lengthHeaders > 1) {
            throw new RelayTransportException("invalid_response");
        }
        if (length != null) {
            String value = length.trim();
            if (!value.matches("[0-9]+")) {
                throw new RelayTransportException("invalid_response");
            }
            try {
                declared = Long.parseLong(value);
            } catch (NumberFormatException exc) {
                throw new RelayTransportException("invalid_response");
            }
            if (declared > maximum) {
                throw new RelayTransportException("size_limit");
            }
        }
        InputStream input = response.body();
        if (input == null) {
            throw new RelayTransportException("invalid_response");
        }
        ByteArrayOutputStream out = new ByteArrayOutputStream(declared >= 0 ? (int) declared : 8192);
        byte[] buffer = new byte[16 * 1024];
        long total = 0;
        try {
            while (true) {
                int count = input.read(buffer);
                if (count < 0) break;
                if (count == 0) continue;
                total += count;
                if (total > maximum) {
                    throw new RelayTransportException("size_limit");
                }
                out.write(buffer, 0, count);
            }
        } catch (RelayTransportException exc) {
            throw exc;
        } catch (IOException exc) {
            throw new RelayTransportException("network_error");
        } catch (RuntimeException exc) {
            throw new RelayTransportException("network_error");
        }
        return out.toByteArray();
    }

    interface Http {
        HttpResponse send(Request request) throws IOException, InterruptedException;
    }

    interface HttpResponse extends AutoCloseable {
        int status();
        Map<String, List<String>> headers();
        InputStream body();
        @Override void close();
    }

    static final class Request {
        private final String method;
        private final String url;
        private final Map<String, String> headers;
        private final byte[] body;

        Request(String method, String url, Map<String, String> headers, byte[] body) {
            this.method = method;
            this.url = url;
            this.headers = Collections.unmodifiableMap(new LinkedHashMap<String, String>(headers));
            this.body = body == null ? null : body.clone();
        }

        String method() { return method; }
        String url() { return url; }
        Map<String, String> headers() { return headers; }
        byte[] body() { return body == null ? null : body.clone(); }
    }

    private static final Http URL_CONNECTION_HTTP = new Http() {
        @Override
        public HttpResponse send(Request request) throws IOException {
            HttpURLConnection connection = (HttpURLConnection) new URL(request.url()).openConnection();
            connection.setInstanceFollowRedirects(false);
            connection.setConnectTimeout(CONNECT_TIMEOUT_MS);
            connection.setReadTimeout(READ_TIMEOUT_MS);
            connection.setRequestMethod(request.method());
            for (Map.Entry<String, String> header : request.headers().entrySet()) {
                if (!"Content-Length".equalsIgnoreCase(header.getKey())) {
                    connection.setRequestProperty(header.getKey(), header.getValue());
                }
            }
            if (request.body() != null) {
                connection.setFixedLengthStreamingMode(request.body().length);
            }
            try {
                if (request.body() != null) {
                    connection.setDoOutput(true);
                    OutputStream output = connection.getOutputStream();
                    try {
                        output.write(request.body());
                    } finally {
                        output.close();
                    }
                }
                final int status = connection.getResponseCode();
                final Map<String, List<String>> headers = new LinkedHashMap<String, List<String>>();
                Map<String, List<String>> received = connection.getHeaderFields();
                if (received != null) {
                    for (Map.Entry<String, List<String>> entry : received.entrySet()) {
                        if (entry.getValue() == null) {
                            headers.put(entry.getKey(), Collections.<String>emptyList());
                        } else {
                            headers.put(entry.getKey(), Collections.unmodifiableList(
                                    new ArrayList<String>(entry.getValue())));
                        }
                    }
                }
                final InputStream body = status >= 400 ? connection.getErrorStream() : connection.getInputStream();
                return new HttpResponse() {
                    @Override public int status() { return status; }
                    @Override public Map<String, List<String>> headers() { return headers; }
                    @Override public InputStream body() { return body; }
                    @Override public void close() {
                        try {
                            if (body != null) body.close();
                        } catch (IOException ignored) {
                            // Disconnect still releases the connection; no sensitive detail is logged.
                        } finally {
                            connection.disconnect();
                        }
                    }
                };
            } catch (IOException exc) {
                connection.disconnect();
                throw exc;
            }
        }
    };
}
