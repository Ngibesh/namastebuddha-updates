package com.namastebuddha.app;

import android.content.Context;
import android.content.SharedPreferences;

import com.namastebuddha.app.core.relay.OneDriveOAuth;

import java.util.HashSet;
import java.util.Locale;
import java.util.Set;

/** Encrypted, identity-fenced OneDrive public-client credentials with serialized rotation. */
public final class OneDriveTokenStore implements OneDriveRelayCoordinator.TokenStore {
    interface Vault {
        String load(String key);
        void save(String key, String value);
        void delete(String key);
    }

    interface Codec {
        String encrypt(String value) throws Exception;
        String decrypt(String value) throws Exception;
    }

    public static final class TokenRecord {
        private final String origin, userId, scope, clientId, accessToken, refreshToken, oauthScopes;
        private final long expiresAt;
        TokenRecord(String origin, String userId, String scope, String clientId, String accessToken,
                    String refreshToken, String oauthScopes, long expiresAt) {
            this.origin = origin; this.userId = userId; this.scope = scope; this.clientId = clientId;
            this.accessToken = accessToken; this.refreshToken = refreshToken;
            this.oauthScopes = oauthScopes; this.expiresAt = expiresAt;
        }
        public String origin() { return origin; }
        public String userId() { return userId; }
        public String scope() { return scope; }
        public String clientId() { return clientId; }
        public String accessToken() { return accessToken; }
        public long expiresAt() { return expiresAt; }
        @Override public String toString() { return "OneDriveTokenRecord{scope=" + scope + ", tokens=[redacted]}"; }
    }

    private static final String PREFIX = "onedrive_tokens:";
    private static final long EXPIRY_SKEW_MS = 60_000L;
    private final Vault vault;
    private final Codec codec;
    private final long nowProvider;

    public OneDriveTokenStore(Context context) {
        this(new AndroidVault(context, "namaste_onedrive_tokens_v1"), AndroidCodec.INSTANCE, System::currentTimeMillis);
    }

    OneDriveTokenStore(Vault vault, Codec codec, java.util.function.LongSupplier clock) {
        if (vault == null || codec == null || clock == null) throw new NullPointerException("token store dependency");
        this.vault = vault; this.codec = codec; this.nowProvider = clock.getAsLong();
    }

    public synchronized TokenRecord load(String origin, String userId, String erpScope) {
        return load(origin, userId, erpScope, nowProvider);
    }

    synchronized TokenRecord load(String origin, String userId, String erpScope, long now) {
        validateBinding(origin, userId, erpScope);
        String ciphertext = vault.load(PREFIX + erpScope);
        if (ciphertext == null) return null;
        TokenRecord record;
        try { record = TokenCipher.decode(ciphertext, codec); }
        catch (RuntimeException exc) { throw new SecurityException("OneDrive credential authentication failed", exc); }
        validateRecord(record, origin, userId, erpScope, now);
        return record;
    }

    public synchronized TokenRecord save(String origin, String userId, String erpScope, String clientId,
                                          OneDriveOAuth.OAuthTokens tokens, long now) {
        validateBinding(origin, userId, erpScope);
        if (clientId == null || tokens == null || tokens.refreshToken() == null) {
            throw new IllegalArgumentException("Incomplete OneDrive credentials");
        }
        TokenRecord record = record(origin, userId, erpScope, clientId, tokens, tokens.refreshToken(), now);
        validateRecord(record, origin, userId, erpScope, now);
        persist(record);
        return record;
    }

    public synchronized String accessToken(String origin, String userId, String erpScope, String clientId) {
        return accessToken(origin, userId, erpScope, clientId, nowProvider);
    }

    synchronized String accessToken(String origin, String userId, String erpScope, String clientId, long now) {
        TokenRecord current = load(origin, userId, erpScope, now);
        if (current == null) throw new SecurityException("OneDrive is not connected for this identity");
        if (!current.clientId.equals(clientId)) throw new SecurityException("OneDrive client binding changed");
        if (current.expiresAt > now + EXPIRY_SKEW_MS) return current.accessToken;
        OneDriveOAuth.OAuthTokens refreshed;
        try {
            refreshed = OneDriveOAuth.refreshAccessToken(clientId, current.refreshToken);
        } catch (Exception exc) {
            // The old refresh token remains durable; no credential or plaintext fallback is attempted.
            throw new SecurityException("OneDrive token refresh failed", exc);
        }
        TokenRecord rotated = record(origin, userId, erpScope, clientId, refreshed, current.refreshToken, now);
        validateRecord(rotated, origin, userId, erpScope, now);
        persist(rotated);
        return rotated.accessToken;
    }

    public synchronized void clear(String erpScope) {
        if (erpScope != null && erpScope.matches("v1:[0-9a-f]{64}")) vault.delete(PREFIX + erpScope);
    }

    private void persist(TokenRecord record) {
        String encoded = TokenCipher.encode(record, codec);
        vault.save(PREFIX + record.scope, encoded);
        TokenRecord verified = load(record.origin, record.userId, record.scope, nowProvider);
        if (verified == null || !TokenCipher.fingerprint(verified).equals(TokenCipher.fingerprint(record))) {
            throw new SecurityException("OneDrive credential verification failed");
        }
    }

    private static TokenRecord record(String origin, String userId, String scope, String clientId,
                                      OneDriveOAuth.OAuthTokens tokens, String oldRefresh, long now) {
        if (now < 0 || now > Long.MAX_VALUE - tokens.expiresInSeconds() * 1000L) {
            throw new IllegalArgumentException("Invalid OneDrive expiry");
        }
        String refresh = tokens.refreshToken() == null ? oldRefresh : tokens.refreshToken();
        if (refresh == null) throw new IllegalArgumentException("Missing refresh token");
        return new TokenRecord(origin, userId, scope, clientId, tokens.accessToken(), refresh,
                tokens.scope(), now + tokens.expiresInSeconds() * 1000L);
    }

    private static void validateBinding(String origin, String userId, String scope) {
        if (origin == null || !origin.matches("https://[A-Za-z0-9._:\\[\\]-]+")
                || userId == null || userId.isEmpty() || scope == null || !scope.matches("v1:[0-9a-f]{64}")) {
            throw new SecurityException("OneDrive identity binding is invalid");
        }
    }

    private static void validateRecord(TokenRecord record, String origin, String userId, String scope, long now) {
        if (record == null || !origin.equals(record.origin) || !userId.equals(record.userId)
                || !scope.equals(record.scope) || record.expiresAt <= 0 || record.clientId == null
                || record.accessToken == null || record.refreshToken == null || record.oauthScopes == null) {
            throw new SecurityException("OneDrive credential binding is invalid");
        }
        Set<String> granted = new HashSet<String>();
        for (String value : record.oauthScopes.split(" ")) if (!value.isEmpty()) granted.add(value.toLowerCase(Locale.ROOT));
        for (String required : OneDriveOAuth.SCOPES.split(" ")) {
            if (!granted.contains(required.toLowerCase(Locale.ROOT))) throw new SecurityException("OneDrive scope binding changed");
        }
    }

    private static final class AndroidCodec implements Codec {
        static final AndroidCodec INSTANCE = new AndroidCodec();
        @Override public String encrypt(String value) throws Exception {
            return MainActivity.AesGcmCodec.encrypt(value,
                    MainActivity.NativeSecurity.keyForAlias(MainActivity.NativeSecurity.ONEDRIVE_KEY_ALIAS));
        }
        @Override public String decrypt(String value) throws Exception {
            return MainActivity.AesGcmCodec.decrypt(value,
                    MainActivity.NativeSecurity.keyForAlias(MainActivity.NativeSecurity.ONEDRIVE_KEY_ALIAS));
        }
    }

    private static final class TokenCipher {
        static String encode(TokenRecord record, Codec codec) {
            StringBuilder text = new StringBuilder(record.origin.length() + record.userId.length()
                    + record.scope.length() + record.clientId.length() + record.oauthScopes.length() + 256);
            field(text, record.origin); field(text, record.userId); field(text, record.scope); field(text, record.clientId);
            field(text, record.accessToken); field(text, record.refreshToken); field(text, record.oauthScopes);
            field(text, Long.toString(record.expiresAt));
            try { return codec.encrypt(text.toString()); }
            catch (Exception exc) { throw new SecurityException("OneDrive encryption failed", exc); }
        }
        static TokenRecord decode(String ciphertext, Codec codec) {
            String plain;
            try { plain = codec.decrypt(ciphertext); }
            catch (Exception exc) { throw new SecurityException("OneDrive decryption failed", exc); }
            String[] parts = plain.split("\\u0000", -1);
            if (parts.length != 8 || parts[7].isEmpty()) throw new SecurityException("Invalid token record");
            for (int i = 0; i < 7; i++) if (parts[i].isEmpty()) throw new SecurityException("Invalid token record");
            try {
                return new TokenRecord(parts[0], parts[1], parts[2], parts[3], parts[4], parts[5], parts[6],
                        Long.parseLong(parts[7]));
            } catch (NumberFormatException exc) { throw new SecurityException("Invalid token record", exc); }
        }
        static String fingerprint(TokenRecord record) {
            return Integer.toHexString(java.util.Arrays.hashCode(new Object[]{record.origin, record.userId,
                    record.scope, record.clientId, record.accessToken, record.refreshToken,
                    record.oauthScopes, record.expiresAt}));
        }
        private static void field(StringBuilder out, String value) {
            if (value.indexOf('\0') >= 0) throw new IllegalArgumentException("Invalid credential field");
            out.append(value).append('\0');
        }
    }

    private static final class AndroidVault implements Vault {
        private final SharedPreferences prefs;
        AndroidVault(Context context, String name) {
            prefs = context.getApplicationContext().getSharedPreferences(name, Context.MODE_PRIVATE);
        }
        @Override public String load(String key) { return prefs.getString(key, null); }
        @Override public void save(String key, String value) {
            if (!value.startsWith("nb1:")) throw new SecurityException("Refusing plaintext credential write");
            if (!prefs.edit().putString(key, value).commit()) throw new SecurityException("Encrypted credential write failed");
            if (!value.equals(prefs.getString(key, null))) throw new SecurityException("Encrypted credential verification failed");
        }
        @Override public void delete(String key) {
            if (!prefs.edit().remove(key).commit()) throw new SecurityException("Encrypted credential cleanup failed");
        }
    }
}
