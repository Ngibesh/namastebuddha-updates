package com.namastebuddha.app.core;

import java.net.InetAddress;
import java.net.URI;
import java.net.URISyntaxException;
import java.util.Locale;

/** Immutable, strictly validated ERP base URL. No DNS lookup is performed for policy checks. */
public final class ServerBase {
    public static final int MAX_BASE_LENGTH = 4096;
    public static final int MAX_PATH_LENGTH = 2048;
    private static final int MAX_PORT = 65535;

    private final String origin;
    private final String baseUrl;
    private final String path;

    private ServerBase(String origin, String baseUrl, String path) {
        this.origin = origin;
        this.baseUrl = baseUrl;
        this.path = path;
    }

    public static ServerBase parse(String raw) {
        if (raw == null || raw.isEmpty() || raw.length() > MAX_BASE_LENGTH || !isVisibleAscii(raw)) {
            throw new IllegalArgumentException("Invalid ERP base URL");
        }
        try {
            URI uri = new URI(raw);
            String scheme = uri.getScheme();
            if (scheme == null || uri.isOpaque() || uri.getHost() == null
                    || uri.getRawUserInfo() != null || uri.getRawQuery() != null
                    || uri.getRawFragment() != null || uri.getPort() == 65536) {
                throw new IllegalArgumentException("Invalid ERP base URL");
            }
            scheme = scheme.toLowerCase(Locale.ROOT);
            if (!"http".equals(scheme) && !"https".equals(scheme)) {
                throw new IllegalArgumentException("Invalid ERP base scheme");
            }
            int port = uri.getPort();
            if (port != -1 && (port < 1 || port > MAX_PORT)) throw new IllegalArgumentException("Invalid ERP base port");
            String host = normalizeHost(uri.getHost());
            if ("http".equals(scheme) && !isPrivateHttpHost(host)) {
                throw new IllegalArgumentException("Public ERP origins require HTTPS");
            }
            String rawPath = uri.getRawPath() == null ? "" : uri.getRawPath();
            while (rawPath.endsWith("/")) rawPath = rawPath.substring(0, rawPath.length() - 1);
            validateRawPath(rawPath, true);
            boolean defaultPort = ("https".equals(scheme) && port == 443) || ("http".equals(scheme) && port == 80);
            String canonicalHost = host.indexOf(':') >= 0 ? "[" + host + "]" : host;
            String canonicalOrigin = scheme + "://" + canonicalHost + (!defaultPort && port >= 0 ? ":" + port : "");
            return new ServerBase(canonicalOrigin, canonicalOrigin + rawPath, rawPath);
        } catch (URISyntaxException exc) {
            throw new IllegalArgumentException("Invalid ERP base URL", exc);
        }
    }

    /** API paths are rooted at the configured base path and may not carry a query or fragment. */
    public static String validateApiPath(String raw) {
        if (raw == null || raw.isEmpty() || raw.length() > MAX_PATH_LENGTH || !isVisibleAscii(raw)) {
            throw new IllegalArgumentException("Invalid ERP API path");
        }
        validateRawPath(raw, false);
        String lower = raw.toLowerCase(Locale.ROOT);
        if (!lower.startsWith("/api/") || "/api/auth".equals(lower) || lower.startsWith("/api/auth/")
                || "/api/rt".equals(lower) || lower.startsWith("/api/rt/")) {
            throw new IllegalArgumentException("Only non-authentication ERP API paths are allowed");
        }
        return raw;
    }

    public String urlFor(NativeRequest request) {
        if (request == null) throw new NullPointerException("request");
        validateApiPath(request.path());
        return baseUrl + request.path();
    }

    public String origin() { return origin; }
    public String baseUrl() { return baseUrl; }
    public String path() { return path; }

    @Override public boolean equals(Object other) {
        return other instanceof ServerBase && baseUrl.equals(((ServerBase) other).baseUrl);
    }

    @Override public int hashCode() { return baseUrl.hashCode(); }

    @Override public String toString() { return baseUrl; }

    private static String normalizeHost(String host) {
        String value = host.toLowerCase(Locale.ROOT);
        if (value.startsWith("[")) {
            if (!value.endsWith("]")) throw new IllegalArgumentException("Invalid IPv6 host");
            String literal = value.substring(1, value.length() - 1);
            try {
                InetAddress.getByName(literal);
            } catch (Exception exc) {
                throw new IllegalArgumentException("Invalid IPv6 host", exc);
            }
            return literal;
        }
        if (value.indexOf(':') >= 0 || !validRegName(value)) {
            throw new IllegalArgumentException("Invalid ERP host");
        }
        return value;
    }

    private static boolean validRegName(String host) {
        if (host.length() > 253) return false;
        boolean trailingDot = host.endsWith(".");
        String body = trailingDot ? host.substring(0, host.length() - 1) : host;
        if (body.isEmpty()) return false;
        for (String label : body.split("\\.", -1)) {
            if (label.isEmpty() || label.length() > 63) return false;
            if (!Character.isLetterOrDigit(label.charAt(0)) || !Character.isLetterOrDigit(label.charAt(label.length() - 1))) {
                return false;
            }
            for (int i = 0; i < label.length(); i++) {
                char c = label.charAt(i);
                if (!Character.isLetterOrDigit(c) && c != '-') return false;
            }
        }
        return true;
    }

    private static boolean isPrivateHttpHost(String host) {
        if ("localhost".equals(host)) return true;
        try {
            if (host.indexOf(':') >= 0) {
                InetAddress address = InetAddress.getByName(host);
                if (address.isLoopbackAddress() || address.isLinkLocalAddress() || isUniqueLocal(address.getAddress())) return true;
                return address.getAddress().length == 4 && isPrivateIpv4(address.getAddress());
            }
            String[] parts = host.split("\\.", -1);
            if (parts.length != 4) return false;
            int[] octets = new int[4];
            for (int i = 0; i < 4; i++) {
                String part = parts[i];
                if (part.isEmpty() || part.length() > 3 || !digitsOnly(part)) return false;
                if (part.length() > 1 && part.charAt(0) == '0') return false;
                octets[i] = Integer.parseInt(part);
                if (octets[i] > 255) return false;
            }
            return isPrivateIpv4(octets);
        } catch (Exception exc) {
            return false;
        }
    }

    private static boolean isUniqueLocal(byte[] bytes) {
        return bytes.length == 16 && (bytes[0] & 0xFE) == 0xFC;
    }

    private static boolean isPrivateIpv4(byte[] bytes) {
        if (bytes.length != 4) return false;
        int[] octets = new int[4];
        for (int i = 0; i < 4; i++) octets[i] = bytes[i] & 0xFF;
        return isPrivateIpv4(octets);
    }

    private static boolean isPrivateIpv4(int[] octets) {
        return octets[0] == 127 || octets[0] == 10
                || (octets[0] == 172 && octets[1] >= 16 && octets[1] <= 31)
                || (octets[0] == 192 && octets[1] == 168)
                || (octets[0] == 169 && octets[1] == 254);
    }

    private static void validateRawPath(String path, boolean basePath) {
        if (path.isEmpty()) {
            if (!basePath) throw new IllegalArgumentException("Invalid ERP API path");
            return;
        }
        if (path.charAt(0) != '/') throw new IllegalArgumentException("ERP paths must be absolute");
        for (int i = 0; i < path.length(); i++) {
            char c = path.charAt(i);
            if (c < 0x21 || c > 0x7E || c == '\\' || c == '?' || c == '#') {
                throw new IllegalArgumentException("Invalid character in ERP path");
            }
            if (c == '%') {
                if (i + 2 >= path.length() || !hex(path.charAt(i + 1)) || !hex(path.charAt(i + 2))) {
                    throw new IllegalArgumentException("Invalid percent escape in ERP path");
                }
                int value = Integer.parseInt(path.substring(i + 1, i + 3), 16);
                if (value < 0x20 || value == 0x25 || value == 0x2E || value == 0x2F || value == 0x5C || value == 0x7F) {
                    throw new IllegalArgumentException("Unsafe percent escape in ERP path");
                }
                i += 2;
            } else if (!pathCharacter(c)) {
                throw new IllegalArgumentException("Invalid character in ERP path");
            }
        }
        for (String segment : path.substring(1).split("/", -1)) {
            if (segment.isEmpty() || ".".equals(segment) || "..".equals(segment)) {
                throw new IllegalArgumentException("Empty or traversing ERP path segment");
            }
        }
    }

    private static boolean isVisibleAscii(String value) {
        for (int i = 0; i < value.length(); i++) {
            char c = value.charAt(i);
            if (c < 0x21 || c > 0x7E) return false;
        }
        return true;
    }

    private static boolean pathCharacter(char c) {
        return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9')
                || "-._~!$&'()*+,;=:@/".indexOf(c) >= 0;
    }

    private static boolean digitsOnly(String value) {
        for (int i = 0; i < value.length(); i++) if (value.charAt(i) < '0' || value.charAt(i) > '9') return false;
        return true;
    }

    private static boolean hex(char c) {
        return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F');
    }
}
