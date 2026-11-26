package com.namastebuddha.app.core.relay;

import com.namastebuddha.app.core.relay.RelayTransport.RelayTransportException;

import java.io.IOException;
import java.net.URI;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.TimeUnit;

/**
 * Public-client Microsoft device-code OAuth. This class never stores credentials,
 * prints secrets, follows redirects, or includes response bodies in exceptions.
 * All network calls block on the caller thread.
 */
public final class OneDriveOAuth {
    public static final String AUTHORITY = "https://login.microsoftonline.com/common/oauth2/v2.0";
    public static final String SCOPES = "User.Read Files.ReadWrite offline_access";
    private static final int MAX_OAUTH_BYTES = 64 * 1024;
    private static final int MAX_FORM_BYTES = 128 * 1024;
    private static final GraphRelayTransport.Http HTTP = GraphRelayTransport.defaultHttpForOAuth();

    private OneDriveOAuth() { }

    public interface DeviceCodeCallback {
        void display(String verificationUri, String userCode);
    }

    public static final class DeviceCode {
        private final String deviceCode;
        private final String verificationUri;
        private final String userCode;
        private final int intervalSeconds;
        private final int expiresInSeconds;

        private DeviceCode(String deviceCode, String verificationUri, String userCode,
                           int intervalSeconds, int expiresInSeconds) {
            this.deviceCode = deviceCode;
            this.verificationUri = verificationUri;
            this.userCode = userCode;
            this.intervalSeconds = intervalSeconds;
            this.expiresInSeconds = expiresInSeconds;
        }

        public String deviceCode() { return deviceCode; }
        public String verificationUri() { return verificationUri; }
        public String userCode() { return userCode; }
        public int intervalSeconds() { return intervalSeconds; }
        public int expiresInSeconds() { return expiresInSeconds; }
    }

    public static final class OAuthTokens {
        private final String accessToken;
        private final String refreshToken;
        private final int expiresInSeconds;
        private final String scope;

        private OAuthTokens(String accessToken, String refreshToken, int expiresInSeconds, String scope) {
            this.accessToken = accessToken;
            this.refreshToken = refreshToken;
            this.expiresInSeconds = expiresInSeconds;
            this.scope = scope;
        }

        public String accessToken() { return accessToken; }
        public String refreshToken() { return refreshToken; }
        public int expiresInSeconds() { return expiresInSeconds; }
        public String scope() { return scope; }
    }

    public static DeviceCode requestDeviceCode(String clientId) throws Exception {
        return requestDeviceCode(clientId, HTTP);
    }

    static DeviceCode requestDeviceCode(String clientId, GraphRelayTransport.Http http)
            throws RelayTransportException {
        validateClientId(clientId);
        Map<String, String> form = new LinkedHashMap<String, String>();
        form.put("client_id", clientId);
        form.put("scope", SCOPES);
        OAuthResponse response = postForm(AUTHORITY + "/devicecode", form, http);
        if (response.status != 200) {
            throw new RelayTransportException("oauth_error", response.status);
        }
        Map<String, Object> body = response.body;
        String deviceCode = requiredToken(body.get("device_code"), 4096);
        String verificationUri = requiredText(body.get("verification_uri"), 2048);
        validateVerificationUri(verificationUri);
        String userCode = requiredText(body.get("user_code"), 64);
        for (int i = 0; i < userCode.length(); i++) {
            char ch = userCode.charAt(i);
            if (ch <= 0x20 || ch >= 0x7f) {
                throw new RelayTransportException("invalid_response");
            }
        }
        Long interval = optionalLong(body.get("interval"));
        Long expires = optionalLong(body.get("expires_in"));
        int intervalSeconds = interval == null || interval == 0 ? 5 : boundedInt(interval, 1, 60);
        int expiresInSeconds = expires == null ? 900 : boundedInt(expires, 1, 1800);
        return new DeviceCode(deviceCode, verificationUri, userCode, intervalSeconds, expiresInSeconds);
    }

    public static OAuthTokens pollForToken(String clientId, String deviceCode,
                                           int intervalSeconds, int expiresInSeconds) throws Exception {
        return pollForToken(clientId, deviceCode, intervalSeconds, expiresInSeconds, HTTP,
                DEFAULT_SLEEPER, DEFAULT_CLOCK);
    }

    static OAuthTokens pollForToken(String clientId, String deviceCode, int intervalSeconds,
                                    int expiresInSeconds, GraphRelayTransport.Http http,
                                    Sleeper sleeper, Clock clock) throws RelayTransportException {
        validateClientId(clientId);
        GraphRelayTransport.validateToken(deviceCode, 4096);
        if (intervalSeconds < 1 || intervalSeconds > 60 || expiresInSeconds < 1 || expiresInSeconds > 1800) {
            throw new RelayTransportException("invalid_argument");
        }
        if (http == null || sleeper == null || clock == null) {
            throw new RelayTransportException("invalid_argument");
        }
        long deadline = clock.nanoTime() + TimeUnit.SECONDS.toNanos(expiresInSeconds);
        int interval = intervalSeconds;
        while (clock.nanoTime() < deadline) {
            long remaining = deadline - clock.nanoTime();
            long sleepMillis = Math.min(TimeUnit.SECONDS.toMillis(interval), remaining);
            try {
                sleeper.sleep(sleepMillis);
            } catch (InterruptedException exc) {
                Thread.currentThread().interrupt();
                throw new RelayTransportException("interrupted");
            }
            Map<String, String> form = new LinkedHashMap<String, String>();
            form.put("client_id", clientId);
            form.put("grant_type", "urn:ietf:params:oauth:grant-type:device_code");
            form.put("device_code", deviceCode);
            OAuthResponse response = postForm(AUTHORITY + "/token", form, http);
            if (response.status == 200) {
                return parseTokens(response.body, null);
            }
            Object rawError = response.body.get("error");
            String error = rawError instanceof String ? (String) rawError : null;
            if (response.status == 400 && "authorization_pending".equals(error)) {
                continue;
            }
            if (response.status == 400 && "slow_down".equals(error)) {
                interval = Math.min(interval + 5, 30);
                continue;
            }
            throw new RelayTransportException("oauth_error", response.status);
        }
        throw new RelayTransportException("oauth_timeout");
    }

    public static OAuthTokens authorize(String clientId, DeviceCodeCallback callback) throws Exception {
        if (callback == null) {
            throw new RelayTransportException("invalid_argument");
        }
        return authorize(clientId, callback, HTTP, DEFAULT_SLEEPER, DEFAULT_CLOCK);
    }

    static OAuthTokens authorize(String clientId, DeviceCodeCallback callback,
                                 GraphRelayTransport.Http http, Sleeper sleeper, Clock clock)
            throws RelayTransportException {
        if (callback == null) {
            throw new RelayTransportException("invalid_argument");
        }
        DeviceCode challenge = requestDeviceCode(clientId, http);
        try {
            callback.display(challenge.verificationUri, challenge.userCode);
        } catch (RuntimeException exc) {
            throw new RelayTransportException("oauth_error");
        }
        return pollForToken(clientId, challenge.deviceCode, challenge.intervalSeconds,
                challenge.expiresInSeconds, http, sleeper, clock);
    }

    public static OAuthTokens refreshAccessToken(String clientId, String refreshToken) throws Exception {
        return refreshAccessToken(clientId, refreshToken, HTTP);
    }

    static OAuthTokens refreshAccessToken(String clientId, String refreshToken,
                                          GraphRelayTransport.Http http) throws RelayTransportException {
        validateClientId(clientId);
        GraphRelayTransport.validateToken(refreshToken, 65536);
        Map<String, String> form = new LinkedHashMap<String, String>();
        form.put("client_id", clientId);
        form.put("grant_type", "refresh_token");
        form.put("refresh_token", refreshToken);
        form.put("scope", SCOPES);
        OAuthResponse response = postForm(AUTHORITY + "/token", form, http);
        if (response.status != 200) {
            throw new RelayTransportException("oauth_error", response.status);
        }
        return parseTokens(response.body, refreshToken);
    }

    private static OAuthTokens parseTokens(Map<String, Object> body, String previousRefresh)
            throws RelayTransportException {
        String access = requiredToken(body.get("access_token"), 65536);
        String refresh = previousRefresh;
        Object rawRefresh = body.get("refresh_token");
        if (rawRefresh != null) {
            refresh = requiredToken(rawRefresh, 65536);
        }
        Long expires = optionalLong(body.get("expires_in"));
        int seconds = expires == null ? 3600 : boundedInt(expires, 1, 86400);
        String scope = optionalText(body.get("scope"), 4096);
        return new OAuthTokens(access, refresh, seconds, scope);
    }

    private static OAuthResponse postForm(String url, Map<String, String> form,
                                          GraphRelayTransport.Http http) throws RelayTransportException {
        if (http == null) {
            throw new RelayTransportException("invalid_argument");
        }
        StringBuilder encoded = new StringBuilder();
        for (Map.Entry<String, String> entry : form.entrySet()) {
            if (encoded.length() > 0) encoded.append('&');
            encoded.append(urlEncode(entry.getKey())).append('=').append(urlEncode(entry.getValue()));
        }
        byte[] bytes = encoded.toString().getBytes(StandardCharsets.UTF_8);
        if (bytes.length > MAX_FORM_BYTES) {
            throw new RelayTransportException("invalid_argument");
        }
        Map<String, String> headers = new LinkedHashMap<String, String>();
        headers.put("Content-Type", "application/x-www-form-urlencoded; charset=UTF-8");
        headers.put("Accept", "application/json");
        headers.put("Accept-Encoding", "identity");
        headers.put("Content-Length", Integer.toString(bytes.length));
        GraphRelayTransport.Request request = new GraphRelayTransport.Request("POST", url, headers, bytes);
        try (GraphRelayTransport.HttpResponse response = http.send(request)) {
            byte[] raw = GraphRelayTransport.readBounded(response, MAX_OAUTH_BYTES);
            int status = response.status();
            Map<String, Object> body;
            try {
                body = RelayJson.object(raw);
            } catch (RelayTransportException exc) {
                if (status == 200) {
                    throw new RelayTransportException("invalid_response", status);
                }
                throw new RelayTransportException("oauth_error", status);
            }
            return new OAuthResponse(status, body);
        } catch (InterruptedException exc) {
            Thread.currentThread().interrupt();
            throw new RelayTransportException("interrupted");
        } catch (IOException exc) {
            throw new RelayTransportException("network_error");
        } catch (RelayTransportException exc) {
            throw exc;
        } catch (RuntimeException exc) {
            throw new RelayTransportException("network_error");
        }
    }

    private static String urlEncode(String value) {
        try {
            return URLEncoder.encode(value, "UTF-8");
        } catch (java.io.UnsupportedEncodingException exc) {
            throw new IllegalStateException("UTF-8 is unavailable");
        }
    }

    private static void validateClientId(String clientId) throws RelayTransportException {
        if (clientId == null || !clientId.matches(
                "[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")) {
            throw new RelayTransportException("invalid_argument");
        }
    }

    private static void validateVerificationUri(String value) throws RelayTransportException {
        try {
            URI uri = new URI(value);
            String host = uri.getHost() == null ? "" : uri.getHost().toLowerCase(Locale.ROOT);
            if (!"https".equalsIgnoreCase(uri.getScheme()) || uri.getRawUserInfo() != null
                    || uri.getRawFragment() != null || (uri.getPort() != -1 && uri.getPort() != 443)
                    || uri.isOpaque() || !microsoftHost(host)) {
                throw new RelayTransportException("untrusted_redirect");
            }
        } catch (RelayTransportException exc) {
            throw exc;
        } catch (java.net.URISyntaxException exc) {
            throw new RelayTransportException("untrusted_redirect");
        } catch (RuntimeException exc) {
            throw new RelayTransportException("untrusted_redirect");
        }
    }

    private static boolean microsoftHost(String host) {
        if (!"microsoft.com".equals(host) && !host.endsWith(".microsoft.com")
                && !"microsoftonline.com".equals(host) && !host.endsWith(".microsoftonline.com")) {
            return false;
        }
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

    private static String requiredText(Object value, int maximum) throws RelayTransportException {
        if (!(value instanceof String) || ((String) value).length() == 0 || ((String) value).length() > maximum) {
            throw new RelayTransportException("invalid_response");
        }
        return (String) value;
    }

    private static String optionalText(Object value, int maximum) throws RelayTransportException {
        if (value == null) return null;
        return requiredText(value, maximum);
    }

    private static String requiredToken(Object value, int maximum) throws RelayTransportException {
        String token = requiredText(value, maximum);
        GraphRelayTransport.validateToken(token, maximum);
        return token;
    }

    private static Long optionalLong(Object value) throws RelayTransportException {
        if (value == null) return null;
        if (!(value instanceof RelayJson.Number)) {
            throw new RelayTransportException("invalid_response");
        }
        return Long.valueOf(((RelayJson.Number) value).exactLong());
    }

    private static int boundedInt(long value, int minimum, int maximum) throws RelayTransportException {
        if (value < minimum || value > maximum) {
            throw new RelayTransportException("invalid_response");
        }
        return (int) value;
    }

    interface Sleeper { void sleep(long milliseconds) throws InterruptedException; }
    interface Clock { long nanoTime(); }

    private static final Sleeper DEFAULT_SLEEPER = new Sleeper() {
        @Override public void sleep(long milliseconds) throws InterruptedException {
            Thread.sleep(milliseconds);
        }
    };

    private static final Clock DEFAULT_CLOCK = new Clock() {
        @Override public long nanoTime() { return System.nanoTime(); }
    };

    private static final class OAuthResponse {
        private final int status;
        private final Map<String, Object> body;

        private OAuthResponse(int status, Map<String, Object> body) {
            this.status = status;
            this.body = body;
        }
    }
}
