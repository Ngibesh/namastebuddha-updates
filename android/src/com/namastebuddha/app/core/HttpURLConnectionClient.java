package com.namastebuddha.app.core;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.LinkedHashMap;
import java.util.Map;

/** Bounded HttpURLConnection transport with redirects, caches, credentials and bodies kept out of logs. */
public final class HttpURLConnectionClient implements HttpClient {
    private final int connectTimeoutMs;
    private final int readTimeoutMs;
    private final int maxResponseBytes;

    public HttpURLConnectionClient() {
        this(10000, 15000, NativeResult.MAX_RESPONSE_BYTES);
    }

    public HttpURLConnectionClient(int connectTimeoutMs, int readTimeoutMs, int maxResponseBytes) {
        if (connectTimeoutMs < 1000 || connectTimeoutMs > 30000
                || readTimeoutMs < 1000 || readTimeoutMs > 30000
                || maxResponseBytes < 1 || maxResponseBytes > NativeResult.MAX_RESPONSE_BYTES) {
            throw new IllegalArgumentException("HTTP limits must be bounded");
        }
        this.connectTimeoutMs = connectTimeoutMs;
        this.readTimeoutMs = readTimeoutMs;
        this.maxResponseBytes = maxResponseBytes;
    }

    @Override
    public NativeResult execute(ServerBase base, NativeRequest request, String bearerToken) throws IOException {
        if (base == null || request == null) throw new NullPointerException("HTTP request");
        validateToken(bearerToken);
        HttpURLConnection connection = null;
        try {
            URL url = new URL(base.urlFor(request));
            connection = (HttpURLConnection) url.openConnection();
            connection.setConnectTimeout(connectTimeoutMs);
            connection.setReadTimeout(readTimeoutMs);
            connection.setInstanceFollowRedirects(false);
            connection.setUseCaches(false);
            connection.setRequestProperty("Accept", "application/json");
            connection.setRequestProperty("Authorization", "Bearer " + bearerToken);
            connection.setRequestProperty("Idempotency-Key", request.idempotencyKey());
            connection.setRequestMethod(request.method());
            byte[] body = request.jsonBody() == null ? null : request.jsonBody().getBytes(StandardCharsets.UTF_8);
            if (body != null) {
                connection.setDoOutput(true);
                connection.setRequestProperty("Content-Type", "application/json; charset=utf-8");
                connection.setFixedLengthStreamingMode(body.length);
                OutputStream output = connection.getOutputStream();
                try { output.write(body); }
                finally { output.close(); }
            }
            int status = connection.getResponseCode();
            long declared = connection.getHeaderFieldLong("Content-Length", -1L);
            if (declared > maxResponseBytes) throw new ResponseTooLargeException();
            InputStream input = status >= 400 ? connection.getErrorStream() : connection.getInputStream();
            String responseBody = readBounded(input);
            Map<String, String> headers = new LinkedHashMap<String, String>();
            copyHeader(headers, connection, "Idempotency-Replayed");
            copyHeader(headers, connection, "X-Idempotent-Replay");
            copyHeader(headers, connection, "Content-Type");
            copyHeader(headers, connection, "Retry-After");
            return new NativeResult(status, responseBody, headers);
        } finally {
            if (connection != null) connection.disconnect();
        }
    }

    private String readBounded(InputStream input) throws IOException {
        if (input == null) return "";
        ByteArrayOutputStream output = new ByteArrayOutputStream();
        try {
            byte[] buffer = new byte[8192];
            int count;
            while ((count = input.read(buffer)) != -1) {
                if (output.size() + count > maxResponseBytes) throw new ResponseTooLargeException();
                output.write(buffer, 0, count);
            }
        } finally {
            input.close();
        }
        return new String(output.toByteArray(), StandardCharsets.UTF_8);
    }

    private static void copyHeader(Map<String, String> target, HttpURLConnection connection, String name) {
        String value = connection.getHeaderField(name);
        if (value != null) target.put(name, value);
    }

    private static void validateToken(String token) {
        if (token == null || token.isEmpty() || token.length() > 16384) {
            throw new IllegalArgumentException("Missing bearer token");
        }
        for (int i = 0; i < token.length(); i++) {
            char c = token.charAt(i);
            if (c < 0x21 || c > 0x7E) throw new IllegalArgumentException("Invalid bearer token");
        }
    }
}
