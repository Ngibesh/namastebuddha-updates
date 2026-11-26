package com.namastebuddha.app.core;

/** Immutable origin/token/scope snapshot. Its toString never exposes the bearer token. */
public final class NativeIdentity {
    private final String scope;
    private final String origin;
    private final ServerBase base;
    private final String token;

    public NativeIdentity(String scope, String origin, ServerBase base, String token) {
        if (scope == null || !scope.matches("v1:[0-9a-f]{64}") || origin == null || base == null
                || token == null || token.isEmpty() || token.length() > 16384
                || !origin.equals(base.origin())) {
            throw new IllegalArgumentException("Invalid native identity");
        }
        for (int i = 0; i < token.length(); i++) {
            char c = token.charAt(i);
            if (c < 0x21 || c > 0x7E) throw new IllegalArgumentException("Invalid native bearer token");
        }
        this.scope = scope;
        this.origin = origin;
        this.base = base;
        this.token = token;
    }

    public String scope() { return scope; }
    public String origin() { return origin; }
    public ServerBase base() { return base; }
    public String token() { return token; }

    public boolean sameIdentity(NativeIdentity other) {
        return other != null && scope.equals(other.scope) && origin.equals(other.origin)
                && base.equals(other.base) && token.equals(other.token);
    }

    @Override public String toString() { return "NativeIdentity{origin=" + origin + ", scope=" + scope + '}'; }
}
