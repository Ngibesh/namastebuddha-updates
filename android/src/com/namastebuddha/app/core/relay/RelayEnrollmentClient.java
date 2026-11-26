package com.namastebuddha.app.core.relay;

import com.namastebuddha.app.core.relay.RelayTransport.RelayTransportException;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URI;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.Map;

/** Authenticated, redirect-free HTTPS calls used by mobile relay enrollment. */
public final class RelayEnrollmentClient {
    public interface Http {
        Response post(String url, String token, byte[] body) throws Exception;
        Response get(String url, String token) throws Exception;
    }

    public static final class Response {
        private final int status;
        private final byte[] body;
        public Response(int status, byte[] body) { this.status = status; this.body = body == null ? new byte[0] : body.clone(); }
        public int status() { return status; }
        public byte[] body() { return body.clone(); }
    }

    private static final int MAX_BYTES = 64 * 1024;
    private final String origin;
    private final Http http;

    public RelayEnrollmentClient(String origin) { this(origin, new UrlHttp()); }

    RelayEnrollmentClient(String origin, Http http) {
        this.origin = validateOrigin(origin);
        if (http == null) throw new NullPointerException("http");
        this.http = http;
    }

    public String mobileClientId(String bearerToken) throws Exception {
        Map<String, Object> body = RelayJson.objectValue(request(http.get(url("/api/relay/mobile-config"), bearerToken), 200));
        if (body.size() != 1 || !(body.get("onedrive_client_id") instanceof String)) {
            throw RelayException.validation("Mobile relay configuration is invalid");
        }
        String clientId = (String) body.get("onedrive_client_id");
        if (!clientId.matches("[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")) {
            throw RelayException.validation("Mobile relay client ID is invalid");
        }
        return clientId;
    }

    public Map<String, Object> verifiedUser(String bearerToken) throws Exception {
        Map<String, Object> body = RelayJson.objectValue(request(http.get(url("/api/auth/me"), bearerToken), 200));
        if (body.size() != 1 || !(body.get("user") instanceof Map)) {
            throw RelayException.authorization("ERP identity could not be verified");
        }
        return RelayJson.objectValue(body.get("user"));
    }

    public byte[] enroll(String bearerToken, String deviceId) throws Exception {
        if (!WireSupport.identifier(deviceId, "device_id").matches("[0-9a-fA-F-]{36}")) {
            throw RelayException.validation("Relay device identifier is invalid");
        }
        Map<String, Object> body = new LinkedHashMap<String, Object>();
        body.put("device_id", deviceId);
        return request(http.post(url("/api/relay/devices/self-enroll"), bearerToken,
                WireJson.encodeBytes(body, 1024)), 201).body();
    }

    private Response request(Response response, int expected) throws Exception {
        if (response == null) throw RelayException.validation("Empty enrollment response");
        if (response.status != expected) {
            if (response.status == 401 || response.status == 403) throw RelayException.authorization("Relay enrollment denied");
            throw new RelayTransportException("invalid_response", response.status);
        }
        if (response.body.length == 0 || response.body.length > MAX_BYTES) {
            throw RelayException.validation("Enrollment response size is invalid");
        }
        return response;
    }

    private String url(String path) { return origin + path; }

    private static String validateOrigin(String origin) {
        if (origin == null) throw RelayException.validation("HTTPS origin is required");
        try {
            URI uri = new URI(origin);
            if (!"https".equalsIgnoreCase(uri.getScheme()) || uri.getHost() == null || uri.getRawUserInfo() != null
                    || uri.getRawQuery() != null || uri.getRawFragment() != null || uri.isOpaque()
                    || (uri.getPort() != -1 && uri.getPort() != 443)
                    || (uri.getRawPath() != null && !uri.getRawPath().isEmpty())) {
                throw RelayException.validation("Relay enrollment requires a public HTTPS origin");
            }
            return uri.getScheme().toLowerCase(java.util.Locale.ROOT) + "://" + uri.getHost().toLowerCase(java.util.Locale.ROOT);
        } catch (RelayException exc) { throw exc; }
        catch (Exception exc) { throw RelayException.validation("HTTPS origin is invalid"); }
    }

    private static final class UrlHttp implements Http {
        @Override public Response get(String url, String token) throws Exception { return send("GET", url, token, null); }
        @Override public Response post(String url, String token, byte[] body) throws Exception { return send("POST", url, token, body); }
        private static Response send(String method, String url, String token, byte[] body) throws Exception {
            if (token == null || token.isEmpty()) throw RelayException.authorization("Missing ERP bearer token");
            HttpURLConnection connection = (HttpURLConnection) new URL(url).openConnection();
            connection.setInstanceFollowRedirects(false);
            connection.setConnectTimeout(15_000); connection.setReadTimeout(30_000);
            connection.setRequestMethod(method);
            connection.setRequestProperty("Authorization", "Bearer " + token);
            connection.setRequestProperty("Accept", "application/json");
            connection.setRequestProperty("Accept-Encoding", "identity");
            if (body != null) {
                connection.setDoOutput(true);
                connection.setRequestProperty("Content-Type", "application/json");
                connection.setFixedLengthStreamingMode(body.length);
            }
            try {
                if (body != null) {
                    OutputStream output = connection.getOutputStream();
                    try { output.write(body); } finally { output.close(); }
                }
                int status = connection.getResponseCode();
                InputStream stream = status >= 400 ? connection.getErrorStream() : connection.getInputStream();
                byte[] raw = readBounded(stream);
                if (status < 200 || status >= 300) return new Response(status, new byte[0]);
                return new Response(status, raw);
            } catch (IOException exc) {
                throw new RelayTransportException("network_error");
            } finally { connection.disconnect(); }
        }
        private static byte[] readBounded(InputStream input) throws Exception {
            if (input == null) return new byte[0];
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            try {
                byte[] buffer = new byte[4096];
                int total = 0, count;
                while ((count = input.read(buffer)) != -1) {
                    total += count;
                    if (total > MAX_BYTES) throw new RelayTransportException("size_limit");
                    out.write(buffer, 0, count);
                }
            } finally { input.close(); }
            return out.toByteArray();
        }
    }
}
