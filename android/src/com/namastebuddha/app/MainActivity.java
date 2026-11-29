package com.namastebuddha.app;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInstaller;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.content.pm.Signature;
import android.content.SharedPreferences;
import android.net.Uri;
import android.net.http.SslError;
import android.os.Build;
import android.os.Bundle;
import android.provider.Settings;
import android.util.Log;
import android.view.View;
import android.webkit.CookieManager;
import android.webkit.DownloadListener;
import android.webkit.JsPromptResult;
import android.webkit.PermissionRequest;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.ValueCallback;
import android.webkit.WebBackForwardList;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebStorage;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.webkit.WebViewDatabase;
import android.widget.FrameLayout;
import android.widget.ProgressBar;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import com.namastebuddha.app.core.NativeRequest;
import com.namastebuddha.app.core.QueueCodec;
import com.namastebuddha.app.core.QueuedMutation;
import com.namastebuddha.app.core.ReplayEngine;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.Inet4Address;
import java.net.Inet6Address;
import java.net.InetAddress;
import java.net.NetworkInterface;
import java.net.URI;
import java.net.URL;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.Key;
import java.security.KeyStore;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.Enumeration;
import java.util.HashSet;
import java.util.Iterator;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicReference;

import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.SecretKeySpec;

/**
 * Namaste Buddha mobile client.
 *
 * Method A is private LAN/loopback HTTP. Method B is public HTTPS. Only the
 * bundled asset origin and an explicitly confirmed ERP origin receive the JS
 * bridge or camera permission. Discovery results are candidates, never trust.
 */
public class MainActivity extends Activity {
    private static final String TAG = "NamasteApp";
    private static final String PREFS = "namaste_buddha";
    private static final String KEY_SERVER = "server_url";
    private static final String KEY_PUBLIC = "public_url";
    private static final String BUNDLED_ORIGIN = "https://appassets.androidplatform.net";
    private static final String BUNDLED_URL = BUNDLED_ORIGIN + "/mobile.html";
    private static final int REQ_FILE_CHOOSER = 1001;
    private static final int REQ_CAMERA = 2002;
    private static final long PUBLIC_TTL_MS = 10 * 60 * 1000;
    private static final long RESOLVE_BUDGET_MS = 12000L;
    private static final long PROBE_TIMEOUT_MS = 700L;
    private static final String PENDING_SESSION_PREFIX = "pending:";
    private static final long MAX_APK_BYTES = 64L * 1024 * 1024;
    private static final int MAX_BRIDGE_MESSAGE = 8 * 1024 * 1024;
    private static final String BRIDGE_PREFIX = "NamasteNative:v1:";
    private static final String ACTION_STOP_ALERTS = "com.namastebuddha.app.STOP_ALERTS";
    private static final String CLEAR_WEB_AUTH_JS =
            "(function(){try{localStorage.removeItem('nb_token');localStorage.removeItem('nb_user');"
                    + "sessionStorage.removeItem('nb_server_refreshed');"
                    + "if(typeof state!=='undefined'){state.token='';state.user=null;}"
                    + "history.replaceState(null,'',location.pathname+location.search);}catch(e){}})();";

    /** Fixed public HTTPS address books. Their unsigned messages require user confirmation. */
    private static final String[] DISCOVERY_URLS = {
            "https://ntfy.sh/nb-erp-c58a1d72f3/json?poll=1&since=12h",
            "https://ntfy.sh/nb-erp-b71d4e90a2/json?poll=1&since=12h"
    };

    private WebView webView;
    private SharedPreferences prefs;
    private ValueCallback<Uri[]> filePathCallback;
    private ProgressBar progressBar;
    private volatile boolean resolving = false;
    private volatile boolean showingOfflineApp = false;
    private volatile boolean logoutInProgress = false;
    private volatile boolean logoutPageRequested = false;
    private volatile String activePageUrl;
    private volatile String activeOrigin;
    private volatile String bridgeNonce;
    private volatile String nativeErrorPageUrl;
    private volatile String cachedPublic;
    private volatile long cachedPublicAt;
    private volatile String verifiedAdoptionScope;
    private volatile String adoptionInProgressScope;
    private final ConcurrentHashMap<String, PendingSession> pendingSessions = new ConcurrentHashMap<String, PendingSession>();
    private PermissionRequest pendingPermissionRequest;
    private String pendingPermissionOrigin;
    private int webClearRemaining;
    private final AtomicBoolean updateInProgress = new AtomicBoolean(false);
    private final android.os.Handler retryHandler = new android.os.Handler(android.os.Looper.getMainLooper());
    private final ConcurrentHashMap<String, PendingBridgeCall> pendingBridgeCalls =
            new ConcurrentHashMap<String, PendingBridgeCall>();
    private ExecutorService nativeExecutor;
    private volatile int retryAttempt = 0;

    /** Pure origin, token-binding and OTA policy shared with AlertService and tests. */
    static final class NativeSecurity {
        static final String KEY_TOKEN = "auth_token"; // legacy plaintext, migrated then removed
        static final String KEY_TOKEN_CIPHERTEXT = "auth_token_encrypted";
        static final String KEY_AUTH_ORIGIN = "auth_origin";
        static final String KEY_VERIFIED_USER_ID = "auth_verified_user_id";
        static final String KEY_VERIFIED_SCOPE = "auth_verified_scope";
        static final String KEY_MIGRATION_SOURCE_SCOPE = "auth_migration_source_scope";
        static final String KEY_MIGRATION_USER_ID = "auth_migration_user_id";
        static final String KEY_MIGRATION_ORIGIN = "auth_migration_origin";
        static final String KEY_CONFIRMED_ORIGIN = "confirmed_origin";
        static final Object CREDENTIAL_LOCK = new Object();
        static final String AUTH_KEY_ALIAS = "namaste_buddha_auth_v1";
        static final String OFFLINE_KEY_ALIAS = "namaste_buddha_offline_v1";
        static final String ONEDRIVE_KEY_ALIAS = "namaste_buddha_onedrive_v1";
        static final String RELAY_DEVICE_KEY_ALIAS = "namaste_buddha_relay_device_v1";
        static final String UPDATE_ORIGIN = "https://namaste-buddha-updates.pages.dev";
        static final String PERMANENT_RELEASE_ORIGIN = "https://github.com";
        static final String PERMANENT_RELEASE_PATH = "/Ngibesh/namastebuddha-updates/releases/download/";
        static final Set<String> REDIRECT_DOWNLOAD_HOSTS = Collections.unmodifiableSet(
                new HashSet<String>(Arrays.asList("github.com", "objects.githubusercontent.com",
                        "release-assets.githubusercontent.com")));
        private static final SecureRandom RANDOM = new SecureRandom();

        private static URI parseHttpUri(String raw) {
            if (raw == null) return null;
            try {
                URI uri = new URI(raw.trim());
                String scheme = uri.getScheme();
                if (scheme == null || !(scheme.equalsIgnoreCase("https") || scheme.equalsIgnoreCase("http"))) return null;
                if (uri.getHost() == null || uri.getRawUserInfo() != null || uri.isOpaque()) return null;
                if (uri.getPort() == 65536) return null;
                return uri;
            } catch (Exception exc) {
                return null;
            }
        }

        private static String hostForUri(URI uri) {
            String host = uri.getHost().toLowerCase(Locale.ROOT);
            return host.indexOf(':') >= 0 && !host.startsWith("[") ? "[" + host + "]" : host;
        }

        static String canonicalOrigin(String raw) {
            URI uri = parseHttpUri(raw);
            if (uri == null) return null;
            int port = uri.getPort();
            String scheme = uri.getScheme().toLowerCase(Locale.ROOT);
            boolean defaultPort = (scheme.equals("https") && port == 443) || (scheme.equals("http") && port == 80);
            return scheme + "://" + hostForUri(uri) + (port >= 0 && !defaultPort ? ":" + port : "");
        }

        static String normalizeServerBase(String raw) {
            URI uri = parseHttpUri(raw);
            if (uri == null || uri.getRawQuery() != null || uri.getRawFragment() != null) return null;
            String path = uri.getRawPath() == null ? "" : uri.getRawPath();
            String lowerPath = path.toLowerCase(Locale.ROOT);
            if (path.indexOf('\\') >= 0 || lowerPath.contains("%2e") || lowerPath.contains("%2f")
                    || lowerPath.contains("%5c") || path.contains("//")) return null;
            String decoded = uri.getPath() == null ? "" : uri.getPath();
            for (String part : decoded.split("/")) {
                if (".".equals(part) || "..".equals(part)) return null;
            }
            while (path.endsWith("/")) path = path.substring(0, path.length() - 1);
            return canonicalOrigin(uri.toString()) + path;
        }

        /** Only the two bundled files are served from the fixed, non-network origin. */
        static String bundledAssetPath(String raw) {
            if (raw == null || raw.indexOf('\\') >= 0) return null;
            try {
                URI uri = new URI(raw.trim());
                if (!"https".equalsIgnoreCase(uri.getScheme())
                        || !BUNDLED_ORIGIN.equalsIgnoreCase(uri.getScheme() + "://" + uri.getHost())
                        || (uri.getPort() != -1 && uri.getPort() != 443)
                        || uri.getRawUserInfo() != null || uri.getRawQuery() != null
                        || uri.isOpaque()) return null;
                String path = uri.getPath();
                if ("/mobile.html".equals(path)) return "mobile.html";
                if ("/seed.json".equals(path)) return "seed.json";
                return null;
            } catch (Exception exc) {
                return null;
            }
        }

        static boolean isBundledUrl(String raw) {
            return bundledAssetPath(raw) != null;
        }

        static boolean canRestoreBundledSession(String raw) {
            return raw != null && "mobile.html".equals(bundledAssetPath(raw));
        }

        private static boolean privateIpv4(String host) {
            String[] parts = host.split("\\.", -1);
            if (parts.length != 4) return false;
            int[] octets = new int[4];
            for (int i = 0; i < 4; i++) {
                if (!parts[i].matches("[0-9]{1,3}")) return false;
                octets[i] = Integer.parseInt(parts[i]);
                if (octets[i] > 255) return false;
            }
            if (octets[0] == 127 || octets[0] == 10) return true;
            if (octets[0] == 192 && octets[1] == 168) return true;
            if (octets[0] == 172 && octets[1] >= 16 && octets[1] <= 31) return true;
            return octets[0] == 169 && octets[1] == 254;
        }

        private static boolean privateIpv6(InetAddress address) {
            if (!(address instanceof Inet6Address)) return false;
            byte[] bytes = address.getAddress();
            if ((bytes[0] & 0xFE) == 0xFC) return true; // unique-local fc00::/7
            if (bytes[0] == 0xFE && (bytes[1] & 0xC0) == 0x80) return true; // link-local fe80::/10
            if (address.isLoopbackAddress() || address.isLinkLocalAddress()) return true;
            // Java represents mapped IPv4 as Inet4Address, but keep an explicit fallback.
            for (int i = 0; i < 10; i++) if (bytes[i] != 0) return false;
            if ((bytes[10] & 0xFF) != 0xFF || (bytes[11] & 0xFF) != 0xFF) return false;
            return privateIpv4((bytes[12] & 0xFF) + "." + (bytes[13] & 0xFF) + "."
                    + (bytes[14] & 0xFF) + "." + (bytes[15] & 0xFF));
        }

        static boolean isPrivateHttpHost(String host) {
            if (host == null) return false;
            String h = host.toLowerCase(Locale.ROOT);
            if ("localhost".equals(h)) return true;
            try {
                if (h.matches("[0-9.]+")) return privateIpv4(h);
                if (h.indexOf(':') >= 0) return privateIpv6(InetAddress.getByName(h));
            } catch (Exception ignored) {
            }
            return false;
        }

        static boolean isAllowedServerBase(String raw) {
            String base = normalizeServerBase(raw);
            URI uri = parseHttpUri(base);
            if (uri == null) return false;
            return "https".equalsIgnoreCase(uri.getScheme()) || isPrivateHttpHost(uri.getHost());
        }

        static boolean isAllowedNetworkUrl(String raw) {
            if (isBundledUrl(raw)) return true;
            URI uri = parseHttpUri(raw);
            if (uri == null) return false;
            return "https".equalsIgnoreCase(uri.getScheme()) || isPrivateHttpHost(uri.getHost());
        }

        static boolean sameOrigin(String first, String second) {
            String a = canonicalOrigin(first);
            return a != null && a.equals(canonicalOrigin(second));
        }

        /** Same-document identity deliberately ignores only the fragment. */
        static boolean sameDocument(String first, String second) {
            if (first == null || second == null) return false;
            try {
                URI a = new URI(first.trim()), b = new URI(second.trim());
                if (a.getScheme() == null || b.getScheme() == null || a.getHost() == null || b.getHost() == null
                        || !a.getScheme().equalsIgnoreCase(b.getScheme())
                        || !a.getHost().equalsIgnoreCase(b.getHost())) return false;
                int aPort = a.getPort() >= 0 ? a.getPort() : ("https".equalsIgnoreCase(a.getScheme()) ? 443 : 80);
                int bPort = b.getPort() >= 0 ? b.getPort() : ("https".equalsIgnoreCase(b.getScheme()) ? 443 : 80);
                String aPath = a.getRawPath() == null ? "" : a.getRawPath();
                String bPath = b.getRawPath() == null ? "" : b.getRawPath();
                return aPort == bPort && aPath.equals(bPath)
                        && (a.getRawQuery() == null ? "" : a.getRawQuery()).equals(
                                b.getRawQuery() == null ? "" : b.getRawQuery());
            } catch (Exception exc) {
                return false;
            }
        }

        static boolean isMainFrameSslFailure(String failingUrl, String activeUrl) {
            return sameDocument(failingUrl, activeUrl) && sameOrigin(failingUrl, activeUrl);
        }

        /** Domain-separated, length-delimited SHA-256; the bearer token is never stored in the scope. */
        static String offlineScope(String origin, String token) throws GeneralSecurityException {
            String canonical = canonicalOrigin(origin);
            if (canonical == null || token == null || token.isEmpty() || token.length() > 16384) {
                throw new GeneralSecurityException("Invalid offline scope identity");
            }
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            digest.update("NamasteBuddha/offline-scope/v1".getBytes(StandardCharsets.US_ASCII));
            digest.update(ByteBuffer.allocate(4).putInt(canonical.length()).array());
            digest.update(canonical.getBytes(StandardCharsets.UTF_8));
            byte[] tokenBytes = token.getBytes(StandardCharsets.UTF_8);
            digest.update(ByteBuffer.allocate(4).putInt(tokenBytes.length).array());
            digest.update(tokenBytes);
            return "v1:" + hex(digest.digest());
        }

        static String confirmedOrigin(SharedPreferences prefs) {
            if (prefs == null) return null;
            String saved = prefs.getString(KEY_SERVER, null);
            if (!isAllowedServerBase(saved)) return null;
            String confirmed = canonicalOrigin(prefs.getString(KEY_CONFIRMED_ORIGIN, null));
            return confirmed != null && confirmed.equals(canonicalOrigin(saved)) ? confirmed : null;
        }

        static boolean tokenBindingMatches(String authOrigin, String serverOrigin,
                                            String confirmedOrigin, String requestedOrigin) {
            String requested = canonicalOrigin(requestedOrigin);
            return requested != null && requested.equals(canonicalOrigin(authOrigin))
                    && requested.equals(canonicalOrigin(serverOrigin))
                    && requested.equals(canonicalOrigin(confirmedOrigin));
        }

        static boolean isTrustedOtaUrl(String raw, String erpOrigin) {
            URI uri = parseHttpUri(raw);
            if (uri == null || !"https".equalsIgnoreCase(uri.getScheme())
                    || uri.getRawFragment() != null || uri.getRawUserInfo() != null) return false;
            String path = uri.getPath() == null ? "" : uri.getPath();
            if (!path.endsWith("/NamasteBuddha.apk")) return false;
            String origin = canonicalOrigin(raw);
            return UPDATE_ORIGIN.equals(origin)
                    || (PERMANENT_RELEASE_ORIGIN.equals(origin)
                        && path.startsWith(PERMANENT_RELEASE_PATH))
                    || (erpOrigin != null && erpOrigin.equals(origin));
        }

        static boolean isTrustedDownloadUrl(URI uri) {
            if (uri == null || !"https".equalsIgnoreCase(uri.getScheme())
                    || uri.getRawFragment() != null || uri.getRawUserInfo() != null
                    || uri.getHost() == null) return false;
            String host = uri.getHost().toLowerCase(Locale.ROOT);
            return REDIRECT_DOWNLOAD_HOSTS.contains(host);
        }

        static SecretKey keyForAlias(String alias) throws GeneralSecurityException {
            synchronized (NativeSecurity.class) {
                KeyStore keyStore = KeyStore.getInstance("AndroidKeyStore");
                try {
                    keyStore.load(null);
                } catch (IOException exc) {
                    throw new GeneralSecurityException("Android Keystore is unavailable", exc);
                }
                Key key = keyStore.getKey(alias, null);
                if (key != null) {
                    if (!(key instanceof SecretKey)) throw new GeneralSecurityException("Unexpected Keystore key type");
                    return (SecretKey) key;
                }
                if (keyStore.containsAlias(alias)) throw new GeneralSecurityException("Keystore key is unavailable");
                KeyGenerator generator = KeyGenerator.getInstance("AES", "AndroidKeyStore");
                android.security.keystore.KeyGenParameterSpec spec =
                        new android.security.keystore.KeyGenParameterSpec.Builder(alias,
                                android.security.keystore.KeyProperties.PURPOSE_ENCRYPT | android.security.keystore.KeyProperties.PURPOSE_DECRYPT)
                                .setBlockModes(android.security.keystore.KeyProperties.BLOCK_MODE_GCM)
                                .setEncryptionPaddings(android.security.keystore.KeyProperties.ENCRYPTION_PADDING_NONE)
                                .setRandomizedEncryptionRequired(true)
                                .setKeySize(256)
                                .build();
                generator.init(spec);
                return generator.generateKey();
            }
        }

        static boolean clearAuthentication(SharedPreferences prefs) {
            if (prefs == null) return false;
            synchronized (CREDENTIAL_LOCK) {
                return prefs.edit().remove(KEY_TOKEN).remove(KEY_TOKEN_CIPHERTEXT).remove(KEY_AUTH_ORIGIN)
                        .remove(KEY_VERIFIED_USER_ID).remove(KEY_VERIFIED_SCOPE)
                        .remove(KEY_MIGRATION_SOURCE_SCOPE).remove(KEY_MIGRATION_USER_ID)
                        .remove(KEY_MIGRATION_ORIGIN).commit();
            }
        }

        static boolean savePendingMigration(SharedPreferences prefs, String sourceScope, String userId,
                                            String origin) {
            if (prefs == null || !OfflineStore.isPrivateScope(sourceScope)
                    || userId == null || userId.isEmpty() || userId.length() > 256
                    || canonicalOrigin(origin) == null) return false;
            synchronized (CREDENTIAL_LOCK) {
                return prefs.edit().putString(KEY_MIGRATION_SOURCE_SCOPE, sourceScope)
                        .putString(KEY_MIGRATION_USER_ID, userId)
                        .putString(KEY_MIGRATION_ORIGIN, canonicalOrigin(origin)).commit();
            }
        }

        static boolean clearPendingMigration(SharedPreferences prefs) {
            if (prefs == null) return false;
            synchronized (CREDENTIAL_LOCK) {
                return prefs.edit().remove(KEY_MIGRATION_SOURCE_SCOPE).remove(KEY_MIGRATION_USER_ID)
                        .remove(KEY_MIGRATION_ORIGIN).commit();
            }
        }

        private static boolean restoreTokenFields(SharedPreferences prefs, String oldCipher, String oldOrigin,
                                                  String oldUser, String oldScope) {
            SharedPreferences.Editor editor = prefs.edit();
            if (oldCipher == null) editor.remove(KEY_TOKEN_CIPHERTEXT).remove(KEY_AUTH_ORIGIN);
            else editor.putString(KEY_TOKEN_CIPHERTEXT, oldCipher).putString(KEY_AUTH_ORIGIN, oldOrigin);
            if (oldUser == null || oldScope == null) editor.remove(KEY_VERIFIED_USER_ID).remove(KEY_VERIFIED_SCOPE);
            else editor.putString(KEY_VERIFIED_USER_ID, oldUser).putString(KEY_VERIFIED_SCOPE, oldScope);
            return editor.commit();
        }

        private static void storeToken(SharedPreferences prefs, String origin, String token, String verifiedUserId)
                throws GeneralSecurityException {
            if (token == null || token.isEmpty() || token.length() > 16384 || origin == null
                    || (verifiedUserId != null && (verifiedUserId.isEmpty() || verifiedUserId.length() > 256))) {
                throw new GeneralSecurityException("Invalid token binding");
            }
            synchronized (CREDENTIAL_LOCK) {
                String oldCipher = prefs.getString(KEY_TOKEN_CIPHERTEXT, null);
                String oldOrigin = prefs.getString(KEY_AUTH_ORIGIN, null);
                String oldUser = prefs.getString(KEY_VERIFIED_USER_ID, null);
                String oldScope = prefs.getString(KEY_VERIFIED_SCOPE, null);
                String ciphertext = AesGcmCodec.encrypt(token, keyForAlias(AUTH_KEY_ALIAS));
                try {
                    SharedPreferences.Editor editor = prefs.edit().putString(KEY_TOKEN_CIPHERTEXT, ciphertext)
                            .putString(KEY_AUTH_ORIGIN, origin);
                    if (verifiedUserId == null) editor.remove(KEY_VERIFIED_USER_ID).remove(KEY_VERIFIED_SCOPE);
                    else editor.putString(KEY_VERIFIED_USER_ID, verifiedUserId)
                            .putString(KEY_VERIFIED_SCOPE, offlineScope(origin, token));
                    if (!editor.commit()) throw new GeneralSecurityException("Could not persist encrypted token");
                    String savedCipher = prefs.getString(KEY_TOKEN_CIPHERTEXT, null);
                    if (!origin.equals(prefs.getString(KEY_AUTH_ORIGIN, null)) || savedCipher == null
                            || !MessageDigest.isEqual(token.getBytes(StandardCharsets.UTF_8),
                            AesGcmCodec.decrypt(savedCipher, keyForAlias(AUTH_KEY_ALIAS)).getBytes(StandardCharsets.UTF_8))) {
                        throw new GeneralSecurityException("Encrypted token verification failed");
                    }
                    if (verifiedUserId != null && (!verifiedUserId.equals(prefs.getString(KEY_VERIFIED_USER_ID, null))
                            || !offlineScope(origin, token).equals(prefs.getString(KEY_VERIFIED_SCOPE, null)))) {
                        throw new GeneralSecurityException("Verified identity binding failed");
                    }
                    if (!prefs.edit().remove(KEY_TOKEN).commit()) {
                        throw new GeneralSecurityException("Could not remove legacy token");
                    }
                } catch (Exception exc) {
                    restoreTokenFields(prefs, oldCipher, oldOrigin, oldUser, oldScope);
                    if (exc instanceof GeneralSecurityException) throw (GeneralSecurityException) exc;
                    throw new GeneralSecurityException("Could not persist authenticated token", exc);
                }
            }
        }

        static void saveToken(SharedPreferences prefs, String origin, String token)
                throws GeneralSecurityException {
            if (token == null || token.isEmpty()) {
                clearAuthentication(prefs);
                return;
            }
            storeToken(prefs, canonicalOrigin(origin), token, null);
        }

        static void saveVerifiedToken(SharedPreferences prefs, String origin, String token, String userId)
                throws GeneralSecurityException {
            storeToken(prefs, canonicalOrigin(origin), token, userId);
        }

        static String verifiedUserId(SharedPreferences prefs, String origin, String token)
                throws GeneralSecurityException {
            if (prefs == null || token == null) return null;
            synchronized (CREDENTIAL_LOCK) {
                String scope = offlineScope(origin, token);
                String stored = prefs.getString(KEY_VERIFIED_SCOPE, null);
                if (!scope.equals(stored)) return null;
                String user = prefs.getString(KEY_VERIFIED_USER_ID, null);
                return user == null || user.isEmpty() || user.length() > 256 ? null : user;
            }
        }

        static void bindVerifiedIdentity(SharedPreferences prefs, String origin, String token, String userId)
                throws GeneralSecurityException {
            if (userId == null || userId.isEmpty() || userId.length() > 256) {
                throw new GeneralSecurityException("Invalid verified identity");
            }
            synchronized (CREDENTIAL_LOCK) {
                String current = readTokenForOrigin(prefs, origin);
                if (current == null || !MessageDigest.isEqual(current.getBytes(StandardCharsets.UTF_8),
                        token.getBytes(StandardCharsets.UTF_8))) {
                    throw new GeneralSecurityException("Verified identity no longer matches the current token");
                }
                String scope = offlineScope(origin, token);
                if (userId.equals(prefs.getString(KEY_VERIFIED_USER_ID, null))
                        && scope.equals(prefs.getString(KEY_VERIFIED_SCOPE, null))) return;
                if (!prefs.edit().putString(KEY_VERIFIED_USER_ID, userId).putString(KEY_VERIFIED_SCOPE, scope).commit()
                        || !userId.equals(prefs.getString(KEY_VERIFIED_USER_ID, null))
                        || !scope.equals(prefs.getString(KEY_VERIFIED_SCOPE, null))) {
                    throw new GeneralSecurityException("Could not persist verified identity");
                }
            }
        }

        static void migrateLegacyToken(SharedPreferences prefs) {
            String legacy = prefs.getString(KEY_TOKEN, null);
            if (legacy == null) return;
            if (legacy.isEmpty()) {
                clearAuthentication(prefs);
                return;
            }
            String saved = prefs.getString(KEY_SERVER, null);
            String origin = canonicalOrigin(saved);
            if (origin == null || !isAllowedServerBase(saved)) {
                clearAuthentication(prefs);
                return;
            }
            try {
                storeToken(prefs, origin, legacy, null);
            } catch (Exception exc) {
                // Fail closed: AlertService refuses legacy plaintext. Keep it so a later Keystore retry can migrate it.
                Log.e(TAG, "Legacy token migration deferred", exc);
            }
        }

        static String readTokenForOrigin(SharedPreferences prefs, String requestedOrigin)
                throws GeneralSecurityException {
            if (prefs == null || prefs.contains(KEY_TOKEN)) return null;
            synchronized (CREDENTIAL_LOCK) {
                String origin = confirmedOrigin(prefs);
                if (!tokenBindingMatches(prefs.getString(KEY_AUTH_ORIGIN, null), origin, origin, requestedOrigin)) return null;
                String ciphertext = prefs.getString(KEY_TOKEN_CIPHERTEXT, null);
                if (ciphertext == null || ciphertext.isEmpty()) return null;
                try {
                    String token = AesGcmCodec.decrypt(ciphertext, keyForAlias(AUTH_KEY_ALIAS));
                    return token.isEmpty() ? null : token;
                } catch (Exception exc) {
                    clearAuthentication(prefs);
                    throw new GeneralSecurityException("Stored token could not be authenticated", exc);
                }
            }
        }
    }

    /** Versioned AES-GCM envelope. Pure JCE code, independently testable on Windows. */
    static final class AesGcmCodec {
        private static final String PREFIX = "nb1:";
        private static final int VERSION = 1;
        private static final int IV_BYTES = 12;
        private static final int TAG_BITS = 128;
        private static final byte[] AAD = "NamasteBuddha/value/v1".getBytes(StandardCharsets.US_ASCII);
        private static final SecureRandom RANDOM = new SecureRandom();

        static String encrypt(String plaintext, SecretKey key) {
            if (plaintext == null || key == null) throw new IllegalArgumentException("Missing plaintext or key");
            try {
                byte[] iv = new byte[IV_BYTES];
                RANDOM.nextBytes(iv);
                Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
                cipher.init(Cipher.ENCRYPT_MODE, key, new GCMParameterSpec(TAG_BITS, iv));
                cipher.updateAAD(AAD);
                byte[] encrypted = cipher.doFinal(plaintext.getBytes(StandardCharsets.UTF_8));
                byte[] envelope = new byte[1 + IV_BYTES + encrypted.length];
                envelope[0] = VERSION;
                System.arraycopy(iv, 0, envelope, 1, IV_BYTES);
                System.arraycopy(encrypted, 0, envelope, 1 + IV_BYTES, encrypted.length);
                return PREFIX + hex(envelope);
            } catch (GeneralSecurityException exc) {
                throw new IllegalStateException("AES-GCM encryption failed", exc);
            }
        }

        static String decrypt(String encoded, SecretKey key) {
            if (encoded == null || key == null || !encoded.startsWith(PREFIX)) {
                throw new IllegalArgumentException("Invalid encrypted value");
            }
            try {
                byte[] envelope = hexBytes(encoded.substring(PREFIX.length()));
                if (envelope.length < 1 + IV_BYTES + 16 || envelope[0] != VERSION) {
                    throw new IllegalArgumentException("Invalid encrypted envelope");
                }
                byte[] iv = Arrays.copyOfRange(envelope, 1, 1 + IV_BYTES);
                byte[] encrypted = Arrays.copyOfRange(envelope, 1 + IV_BYTES, envelope.length);
                Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
                cipher.init(Cipher.DECRYPT_MODE, key, new GCMParameterSpec(TAG_BITS, iv));
                cipher.updateAAD(AAD);
                return new String(cipher.doFinal(encrypted), StandardCharsets.UTF_8);
            } catch (GeneralSecurityException | IllegalArgumentException exc) {
                throw new IllegalArgumentException("Encrypted value authentication failed", exc);
            }
        }

        private static String hex(byte[] bytes) {
            char[] digits = "0123456789abcdef".toCharArray();
            char[] out = new char[bytes.length * 2];
            for (int i = 0; i < bytes.length; i++) {
                out[i * 2] = digits[(bytes[i] >>> 4) & 0xF];
                out[i * 2 + 1] = digits[bytes[i] & 0xF];
            }
            return new String(out);
        }

        private static byte[] hexBytes(String hex) {
            if (hex == null || (hex.length() & 1) != 0 || !hex.matches("[0-9a-fA-F]+")) {
                throw new IllegalArgumentException("Invalid hex envelope");
            }
            byte[] out = new byte[hex.length() / 2];
            for (int i = 0; i < out.length; i++) {
                out[i] = (byte) Integer.parseInt(hex.substring(i * 2, i * 2 + 2), 16);
            }
            return out;
        }
    }

    private String savedServer() {
        String value = prefs.getString(KEY_SERVER, null);
        return clean(value);
    }

    private String discoverPublic(long deadlineNanos) {
        long now = System.currentTimeMillis();
        if (cachedPublic != null && now - cachedPublicAt < PUBLIC_TTL_MS) return cachedPublic;
        final AtomicReference<String> hit = new AtomicReference<String>();
        final CountDownLatch done = new CountDownLatch(DISCOVERY_URLS.length);
        ExecutorService pool = Executors.newFixedThreadPool(DISCOVERY_URLS.length);
        List<Future<?>> futures = new ArrayList<Future<?>>();
        try {
            for (final String feed : DISCOVERY_URLS) {
                futures.add(pool.submit(new Runnable() {
                    @Override public void run() {
                        try {
                            String found = readDiscovery(feed, deadlineNanos);
                            if (found != null && hit.compareAndSet(null, found)) done.countDown();
                        } finally {
                            done.countDown();
                        }
                    }
                }));
            }
            try { done.await(Math.min(4500L, Math.max(0L, remainingMillis(deadlineNanos))), TimeUnit.MILLISECONDS); }
            catch (InterruptedException exc) { Thread.currentThread().interrupt(); }
        } finally {
            for (Future<?> future : futures) future.cancel(true);
            pool.shutdownNow();
            try { pool.awaitTermination(200, TimeUnit.MILLISECONDS); } catch (InterruptedException ignored) { }
        }
        String found = hit.get();
        if (found == null) {
            String cached = prefs.getString(KEY_PUBLIC, null);
            if (cached != null && NativeSecurity.normalizeServerBase(cached) != null
                    && cached.startsWith("https://")) found = clean(cached);
        }
        if (found != null) {
            cachedPublic = found;
            cachedPublicAt = now;
        }
        return found;
    }

    private String readDiscovery(String feed, long deadlineNanos) {
        HttpURLConnection conn = null;
        try {
            long remaining = remainingMillis(deadlineNanos);
            if (remaining <= 0 || Thread.currentThread().isInterrupted()) return null;
            conn = (HttpURLConnection) new URL(feed).openConnection();
            conn.setConnectTimeout((int) Math.min(4000L, remaining));
            conn.setInstanceFollowRedirects(false);
            conn.connect();
            long afterConnect = remainingMillis(deadlineNanos);
            if (afterConnect <= 0) return null;
            conn.setReadTimeout((int) Math.min(4000L, afterConnect));
            if (conn.getResponseCode() != 200) return null;
            long afterHeaders = remainingMillis(deadlineNanos);
            if (afterHeaders <= 0) return null;
            conn.setReadTimeout((int) Math.min(4000L, afterHeaders));
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            InputStream in = conn.getInputStream();
            byte[] buf = new byte[8192];
            int n;
            while ((n = in.read(buf)) > 0 && out.size() < 65536) {
                if (remainingMillis(deadlineNanos) <= 0 || Thread.currentThread().isInterrupted()) return null;
                out.write(buf, 0, n);
            }
            in.close();
            String[] lines = out.toString("UTF-8").split("\n");
            for (int i = lines.length - 1; i >= 0; i--) {
                String line = lines[i].trim();
                if (line.isEmpty()) continue;
                try {
                    JSONObject item = new JSONObject(line);
                    if (!"message".equals(item.optString("event", ""))) continue;
                    long age = System.currentTimeMillis() / 1000L - item.optLong("time", 0L);
                    if (age < -60 || age > 900) continue;
                    String msg = item.optString("message", "").trim();
                    if (msg.length() < 200 && NativeSecurity.normalizeServerBase(msg) != null
                            && msg.startsWith("https://")) {
                        prefs.edit().putString(KEY_PUBLIC, msg).apply();
                        return clean(msg);
                    }
                } catch (Exception ignored) { }
            }
        } catch (Exception ignored) {
        } finally {
            if (conn != null) conn.disconnect();
        }
        return null;
    }

    private static String clean(String value) {
        if (value == null) return null;
        value = value.trim();
        while (value.endsWith("/")) value = value.substring(0, value.length() - 1);
        return value.isEmpty() ? null : value;
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        NativeSecurity.migrateLegacyToken(prefs);
        nativeExecutor = Executors.newFixedThreadPool(2);

        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(0xFF0B0B0F);
        webView = new WebView(this);
        FrameLayout.LayoutParams params = new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT);
        root.addView(webView, params);
        progressBar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        progressBar.setMax(100);
        progressBar.setVisibility(View.GONE);
        FrameLayout.LayoutParams progressParams = new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT, 6);
        progressParams.gravity = android.view.Gravity.TOP;
        root.addView(progressBar, progressParams);
        setContentView(root);

        WebSettings settings = webView.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setDatabaseEnabled(true);
        settings.setAllowFileAccess(false); // bundled files are served by the fixed-origin interceptor
        settings.setAllowFileAccessFromFileURLs(false);
        settings.setAllowUniversalAccessFromFileURLs(false);
        settings.setJavaScriptCanOpenWindowsAutomatically(false);
        settings.setMediaPlaybackRequiresUserGesture(false);
        settings.setLoadWithOverviewMode(true);
        settings.setUseWideViewPort(true);
        settings.setSupportZoom(false);
        settings.setBuiltInZoomControls(false);
        settings.setDisplayZoomControls(false);
        settings.setCacheMode(WebSettings.LOAD_DEFAULT);
        settings.setUserAgentString(settings.getUserAgentString() + " NamasteBuddha/13.41");
        settings.setSupportMultipleWindows(false);
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.LOLLIPOP) {
            settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.KITKAT) {
            WebView.setWebContentsDebuggingEnabled(false);
        }
        CookieManager.getInstance().setAcceptThirdPartyCookies(webView, false);

        webView.setWebViewClient(new WebViewClient() {
            @Override
            public void onPageStarted(WebView view, String url, android.graphics.Bitmap favicon) {
                if (isNativeErrorPage(url)) {
                    rejectPendingBridgeCalls("Native document changed");
                    activePageUrl = url;
                    activeOrigin = null;
                    bridgeNonce = null;
                    denyPendingPermission();
                    showingOfflineApp = true;
                    return;
                }
                if (!isTrustedPageUrl(url)) {
                    rejectUntrustedOrigin(view, url);
                    return;
                }
                activateTrustedPage(url);
            }

            @Override
            public void onPageCommitVisible(WebView view, String url) {
                if (isTrustedPageUrl(url) && NativeSecurity.sameDocument(url, activePageUrl)) injectBridge();
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                if (isNativeErrorPage(url)) {
                    showingOfflineApp = true;
                    return;
                }
                if (!isTrustedPageUrl(url) || !NativeSecurity.sameDocument(url, activePageUrl)) return;
                injectBridge();
                showingOfflineApp = NativeSecurity.isBundledUrl(url);
                // Do not turn an initially signed-out page into a logout/data wipe.
                view.evaluateJavascript("if(location.protocol!=='file:'&&localStorage.getItem('nb_token'))"
                        + "{if(typeof syncNativeSession==='function')syncNativeSession();}", null);
            }

            @Override
            public void onReceivedError(WebView view, int errorCode, String description, String failingUrl) {
                if (NativeSecurity.isBundledUrl(failingUrl)) {
                    showOfflineApp(view, description);
                    return;
                }
                Log.w(TAG, "WebView error " + errorCode + ": " + description);
                showOfflineApp(view, description);
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (request == null || !request.isForMainFrame()) return;
                String failing = request.getUrl() == null ? "" : request.getUrl().toString();
                if (NativeSecurity.isBundledUrl(failing)) {
                    showOfflineApp(view, String.valueOf(error));
                    return;
                }
                Log.w(TAG, "Main frame error: " + error);
                showOfflineApp(view, String.valueOf(error));
            }

            @Override
            public void onReceivedHttpError(WebView view, WebResourceRequest request, WebResourceResponse response) {
                if (request == null || !request.isForMainFrame() || response == null) return;
                int code = response.getStatusCode();
                if (code < 400) return;
                Log.w(TAG, "Configured server returned HTTP " + code);
                if (code == 401) clearAuthenticationAndAlerts(true);
                // Never erase the configured server on 403/5xx: it may be a temporary tunnel/server failure.
                showOfflineApp(view, "Server answered HTTP " + code);
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri uri = request == null ? null : request.getUrl();
                if (uri == null) return true;
                String url = uri.toString();
                if ("namaste".equalsIgnoreCase(uri.getScheme())) {
                    if (!request.isForMainFrame()) {
                        clearAuthenticationAndAlerts(true);
                        return true;
                    }
                    return handleSpecial(uri);
                }
                if (request.isForMainFrame()) {
                    if (isPermanentReleaseDownload(url)) {
                        openExternal(url);
                        return true;
                    }
                    if (isTrustedPageUrl(url)) return false;
                    rejectUntrustedOrigin(view, url);
                    return true;
                }
                // Subframes may stay only on the current trusted origin. Opaque URLs created by that page are local.
                if (isTrustedPageUrl(url) && sameTrustedOrigin(url, activeOrigin)) return false;
                if (("blob:".equalsIgnoreCase(uri.getScheme()) || "about:blank".equals(url))
                        && isCurrentCallerTrusted()) return false;
                Log.w(TAG, "Blocked untrusted frame navigation");
                clearAuthenticationAndAlerts(true);
                return true;
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView view, String url) {
                return handleSpecial(Uri.parse(url));
            }

            @Override
            public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
                if (request == null || request.getUrl() == null) return null;
                String url = request.getUrl().toString();
                if (isNativeErrorPage(url)) return null;
                String assetPath = NativeSecurity.bundledAssetPath(url);
                if (assetPath != null) return bundledAssetResponse(assetPath);
                if (BUNDLED_ORIGIN.equals(NativeSecurity.canonicalOrigin(url))) return notFoundResponse();
                if (!NativeSecurity.isAllowedNetworkUrl(url)) {
                    Log.w(TAG, "Blocked disallowed network URL");
                    clearAuthenticationAndAlerts(true);
                    return blockedResponse();
                }
                if (request.isForMainFrame() && !isTrustedPageUrl(url)) {
                    clearAuthenticationAndAlerts(true);
                    return blockedResponse();
                }
                String destination = request.getRequestHeaders().get("Sec-Fetch-Dest");
                if (!request.isForMainFrame() && ("iframe".equalsIgnoreCase(destination)
                        || "frame".equalsIgnoreCase(destination))
                        && !NativeSecurity.sameOrigin(url, activeOrigin)) {
                    clearAuthenticationAndAlerts(true);
                    return blockedResponse();
                }
                if (hasBearer(request.getRequestHeaders())) {
                    String targetOrigin = NativeSecurity.canonicalOrigin(url);
                    if (targetOrigin == null || !targetOrigin.equals(NativeSecurity.confirmedOrigin(prefs))) {
                        Log.w(TAG, "Blocked bearer token for an unconfirmed origin");
                        clearAuthenticationAndAlerts(true);
                        return blockedResponse();
                    }
                }
                return null;
            }

            @Override
            public boolean onRenderProcessGone(WebView view, RenderProcessGoneDetail detail) {
                Log.e(TAG, "WebView render process exited; no automatic restart");
                try { view.destroy(); } catch (Exception ignored) { }
                Toast.makeText(MainActivity.this, "The ERP view stopped. Reopen the app; your server settings were kept.",
                        Toast.LENGTH_LONG).show();
                finish();
                return true;
            }

            @Override
            public void onReceivedSslError(WebView view, android.webkit.SslErrorHandler handler, SslError error) {
                handler.cancel();
                String failing = error == null || error.getUrl() == null ? "" : error.getUrl();
                if (!NativeSecurity.isMainFrameSslFailure(failing, activePageUrl)) {
                    Log.w(TAG, "Cancelled TLS failure for a subresource; session retained");
                    return;
                }
                clearAuthenticationAndAlerts(true);
                showNativeErrorPage(view, "Certificate error",
                        "The server certificate could not be verified. Connection was cancelled for your security.");
            }
        });

        webView.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback,
                                             FileChooserParams params) {
                if (!isCurrentCallerTrusted()) {
                    callback.onReceiveValue(null);
                    return false;
                }
                if (filePathCallback != null) filePathCallback.onReceiveValue(null);
                filePathCallback = callback;
                try {
                    Intent picker = params != null ? params.createIntent() : new Intent(Intent.ACTION_GET_CONTENT);
                    picker.addCategory(Intent.CATEGORY_OPENABLE);
                    startActivityForResult(Intent.createChooser(picker, "Select student photo"), REQ_FILE_CHOOSER);
                    return true;
                } catch (Exception exc) {
                    filePathCallback = null;
                    return false;
                }
            }

            @Override
            public void onPermissionRequest(final PermissionRequest request) {
                String origin = request.getOrigin() == null ? "" : request.getOrigin().toString();
                String[] resources = request.getResources();
                boolean cameraOnly = resources != null && resources.length > 0;
                if (cameraOnly) {
                    for (String resource : resources) {
                        if (!PermissionRequest.RESOURCE_VIDEO_CAPTURE.equals(resource)) cameraOnly = false;
                    }
                }
                if (!isTrustedPageUrl(origin) || !sameTrustedOrigin(origin, activeOrigin) || !cameraOnly) {
                    request.deny();
                    return;
                }
                if (checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
                    try { request.grant(new String[]{PermissionRequest.RESOURCE_VIDEO_CAPTURE}); }
                    catch (Exception exc) { request.deny(); }
                    return;
                }
                denyPendingPermission();
                pendingPermissionRequest = request;
                pendingPermissionOrigin = activePageUrl;
                requestPermissions(new String[]{Manifest.permission.CAMERA}, REQ_CAMERA);
            }

            @Override
            public boolean onJsPrompt(WebView view, String url, String message, String defaultValue,
                                      JsPromptResult result) {
                if (message != null && message.startsWith(BRIDGE_PREFIX)) {
                    result.confirm(dispatchBridge(url, message));
                    return true;
                }
                return super.onJsPrompt(view, url, message, defaultValue, result);
            }

            @Override
            public void onProgressChanged(WebView view, int newProgress) {
                if (progressBar == null) return;
                if (newProgress >= 100) progressBar.setVisibility(View.GONE);
                else {
                    progressBar.setVisibility(View.VISIBLE);
                    progressBar.setProgress(newProgress);
                }
            }
        });

        webView.setDownloadListener(new DownloadListener() {
            @Override
            public void onDownloadStart(String url, String userAgent, String contentDisposition,
                                        String mimetype, long contentLength) {
                try {
                    boolean permitted = NativeSecurity.sameOrigin(url, activeOrigin)
                            || isPermanentReleaseDownload(url);
                    if (!isCurrentCallerTrusted() || !permitted
                            || !NativeSecurity.isAllowedNetworkUrl(url)) return;
                    Intent intent = new Intent(Intent.ACTION_VIEW, Uri.parse(url));
                    intent.setFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                    startActivity(intent);
                } catch (Exception ignored) { }
            }
        });

        // First paint is always the local offline-capable document. Network discovery,
        // reconnection and verified legacy adoption run only after this load is requested.
        showingOfflineApp = true;
        webView.loadUrl(BUNDLED_URL);
        Notifications.ensureChannel(this);
        requestNotificationPermission();
        startAlerts();
        beginVerifiedLegacyAdoption();
        resolveAndLoad();
    }

    private void requestNotificationPermission() {
        if (Build.VERSION.SDK_INT >= 33) {
            try {
                if (checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                        != android.content.pm.PackageManager.PERMISSION_GRANTED) {
                    requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, 2001);
                }
            } catch (Exception ignored) { }
        }
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        if (requestCode == REQ_CAMERA) {
            PermissionRequest request = pendingPermissionRequest;
            String origin = pendingPermissionOrigin;
            pendingPermissionRequest = null;
            pendingPermissionOrigin = null;
            if (request != null && grantResults.length > 0 && grantResults[0] == PackageManager.PERMISSION_GRANTED
                    && origin != null && NativeSecurity.sameDocument(origin, activePageUrl) && isTrustedPageUrl(origin)) {
                try { request.grant(new String[]{PermissionRequest.RESOURCE_VIDEO_CAPTURE}); }
                catch (Exception exc) { request.deny(); }
            } else if (request != null) {
                request.deny();
            }
            return;
        }
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
    }

    private void denyPendingPermission() {
        if (pendingPermissionRequest != null) {
            try { pendingPermissionRequest.deny(); } catch (Exception ignored) { }
        }
        pendingPermissionRequest = null;
        pendingPermissionOrigin = null;
    }

    private boolean isCurrentCallerTrusted() {
        return activePageUrl != null && isTrustedPageUrl(activePageUrl);
    }

    private static boolean sameTrustedOrigin(String first, String second) {
        if (NativeSecurity.isBundledUrl(first) && NativeSecurity.isBundledUrl(second)) return true;
        return NativeSecurity.sameOrigin(first, second);
    }

    private boolean isTrustedPageUrl(String url) {
        if (NativeSecurity.isBundledUrl(url)) return true;
        String origin = NativeSecurity.canonicalOrigin(url);
        return origin != null && origin.equals(NativeSecurity.confirmedOrigin(prefs));
    }

    private void activateTrustedPage(String url) {
        denyPendingPermission();
        rejectPendingBridgeCalls("Native document changed");
        nativeErrorPageUrl = null;
        activePageUrl = url;
        activeOrigin = NativeSecurity.isBundledUrl(url) ? BUNDLED_ORIGIN : NativeSecurity.canonicalOrigin(url);
        bridgeNonce = randomNonce();
        logoutInProgress = false;
        showingOfflineApp = NativeSecurity.isBundledUrl(url);
        injectBridge();
    }

    private void deactivateBridge() {
        rejectPendingBridgeCalls("Native bridge deactivated");
        activePageUrl = null;
        activeOrigin = null;
        bridgeNonce = null;
        denyPendingPermission();
    }

    private static String randomNonce() {
        byte[] bytes = new byte[32];
        new SecureRandom().nextBytes(bytes);
        StringBuilder out = new StringBuilder();
        for (byte b : bytes) out.append(String.format(Locale.ROOT, "%02x", b));
        return out.toString();
    }

    /** No addJavascriptInterface: Android exposes that object to every frame. A per-document
     * nonce plus onJsPrompt's frame URL keeps the synchronous API and scoped Promise queue API
     * out of cross-origin subframes. Prompt acceptance is immediate; disk/network work is async. */
    private void injectBridge() {
        if (bridgeNonce == null || activePageUrl == null || webView == null) return;
        if (webView != null) {
            webView.evaluateJavascript("if(window.NamasteNative&&window.NamasteNative.__namasteScoped){"
                    + "window.NamasteNative.__namasteRefreshNonce('" + bridgeNonce + "');}", null);
        }
        String methods = "['versionCode','versionName','restoreSession','setSession','offlineScope','setLang','clearSession','notifyNow',"
                + "'reconnect','recordGet','readGet','saveSnapshot','readSnapshot','nativeQueueVersion',"
                + "'readSeed','saveSeed','saveOverlay','readOverlay','openExternal','updateApp','updateAppVerified']";
        String asyncMethods = "['enqueueMutation','pendingMutations','replayNow','retryMutation','dropMutation',"
                + "'importLegacyMutations','noteAppUse','relayStatus','relayConnect','relayEnroll']";
        String script = "(function(){if(window.NamasteNative&&window.NamasteNative.__namasteScoped)return;"
                + "var nonce='" + bridgeNonce + "',nativePrompt=window.prompt.bind(window),api={},pending={};"
                + "function fail(id,message){var call=pending[id];if(!call)return;delete pending[id];call.reject(new Error(message||'Native request rejected'));}"
                + "api.__namasteResolve=function(id,reply){var call=pending[id];if(!call)return;delete pending[id];"
                + "if(reply&&reply.ok)call.resolve(reply.value===null?null:reply.value);else call.reject(new Error(reply&&reply.error?reply.error:'Native request rejected'));};"
                + "api.__namasteRejectAll=function(message){Object.keys(pending).forEach(function(id){fail(id,message);});};"
                + "var methods=" + methods + ";"
                + "methods.forEach(function(name){api[name]=function(){var args=Array.prototype.slice.call(arguments);"
                + "if(name==='setSession'&&location.origin!=='https://appassets.androidplatform.net'&&args.length>1){try{var target=new URL(args[0]);"
                + "if(target.origin!==location.origin){localStorage.removeItem('nb_token');localStorage.removeItem('nb_user');"
                + "if(typeof state!=='undefined'){state.token='';state.user=null;}args[1]='';"
                + "history.replaceState(null,'',location.pathname+location.search);}}catch(e){}}"
                + "var payload=JSON.stringify({nonce:nonce,method:name,args:args,href:location.href});"
                + "var raw=nativePrompt('" + BRIDGE_PREFIX + "'+payload);"
                + "if(raw===null)return name.indexOf('read')===0?'':undefined;"
                + "try{var reply=JSON.parse(raw);if(!reply.ok){console.warn('Native bridge:',reply.error);"
                + "return name.indexOf('read')===0?'':undefined;}return reply.value===null?null:reply.value;}"
                + "catch(e){console.warn('Native bridge reply failed',e);return name.indexOf('read')===0?'':undefined;}};});"
                + "var asyncMethods=" + asyncMethods + ";"
                + "asyncMethods.forEach(function(name){api[name]=function(){var args=Array.prototype.slice.call(arguments);"
                + "return new Promise(function(resolve,reject){var id;"
                + "try{id=window.crypto&&crypto.randomUUID?crypto.randomUUID():nonce+'-'+Date.now()+'-'+Math.random().toString(36).slice(2);}catch(e){id=nonce+'-'+Date.now()+'-'+Math.random().toString(36).slice(2);}"
                + "pending[id]={resolve:resolve,reject:reject};"
                + "var raw=nativePrompt('" + BRIDGE_PREFIX + "'+JSON.stringify({nonce:nonce,method:name,args:[id].concat(args),href:location.href}));"
                + "if(raw===null){fail(id,'Native request rejected');return;}"
                + "try{var reply=JSON.parse(raw);if(!reply.ok||reply.requestId!==id)fail(id,'Native request rejected');}"
                + "catch(e){fail(id,'Native request rejected');}});};});"
                + "api.__namasteScoped=true;api.__namasteRefreshNonce=function(next){"
                + "if(typeof next==='string'&&/^[0-9a-f]{64}$/.test(next)){nonce=next;return true;}return false;};"
                + "Object.defineProperty(window,'NamasteNative',{value:api,writable:false,configurable:false});})();";
        webView.evaluateJavascript(script, null);
    }

    private String dispatchBridge(String callerUrl, String message) {
        JSONObject reply = new JSONObject();
        try {
            if (logoutInProgress || callerUrl == null || !NativeSecurity.sameDocument(callerUrl, activePageUrl)
                    || !isTrustedPageUrl(callerUrl) || bridgeNonce == null
                    || message.length() > MAX_BRIDGE_MESSAGE) {
                throw new SecurityException("Bridge caller is not the trusted document");
            }
            JSONObject request = new JSONObject(message.substring(BRIDGE_PREFIX.length()));
            if (!bridgeNonce.equals(request.optString("nonce", ""))) {
                throw new SecurityException("Bridge nonce mismatch");
            }
            if (!NativeSecurity.sameDocument(request.optString("href", ""), callerUrl)) {
                throw new SecurityException("Bridge document identity mismatch");
            }
            String method = request.optString("method", "");
            JSONArray args = request.optJSONArray("args");
            if (args == null) args = new JSONArray();
            if (isAsyncQueueMethod(method)) {
                String requestId = acceptAsyncQueueCall(method, args, callerUrl);
                reply.put("ok", true).put("requestId", requestId).put("value", JSONObject.NULL);
            } else {
                Object value = invokeBridge(method, args, callerUrl);
                reply.put("ok", true).put("value", value == null ? JSONObject.NULL : value);
            }
        } catch (Exception exc) {
            Log.w(TAG, "Bridge request rejected", exc);
            try { reply.put("ok", false).put("error", "Native request rejected"); }
            catch (Exception ignored) { }
        }
        return reply.toString();
    }

    private static boolean isAsyncQueueMethod(String method) {
        return "enqueueMutation".equals(method) || "pendingMutations".equals(method)
                || "replayNow".equals(method) || "retryMutation".equals(method)
                || "dropMutation".equals(method) || "importLegacyMutations".equals(method)
                || "noteAppUse".equals(method) || "relayStatus".equals(method)
                || "relayConnect".equals(method) || "relayEnroll".equals(method);
    }

    private String acceptAsyncQueueCall(String method, JSONArray args, final String callerUrl) throws Exception {
        if (args.length() < 1 || nativeExecutor == null || nativeExecutor.isShutdown()) {
            throw new SecurityException("Native queue is unavailable");
        }
        final String requestId = args.getString(0);
        if (requestId == null || !requestId.matches("[A-Za-z0-9._-]{1,120}")) {
            throw new SecurityException("Invalid native request id");
        }
        final String expectedScope = offlineScopeForCaller(callerUrl);
        if (expectedScope == null) throw new SecurityException("No authenticated offline scope");
        JSONArray actualArgs = new JSONArray();
        for (int index = 1; index < args.length(); index++) actualArgs.put(args.get(index));
        final PendingBridgeCall call = new PendingBridgeCall(method, actualArgs, callerUrl,
                expectedScope, bridgeNonce);
        if (pendingBridgeCalls.size() >= 64) throw new SecurityException("Too many pending native calls");
        if (pendingBridgeCalls.putIfAbsent(requestId, call) != null) {
            throw new SecurityException("Duplicate native request id");
        }
        try {
            Future<?> future = nativeExecutor.submit(new Runnable() {
                @Override public void run() {
                    Object value = null;
                    String failure = null;
                    try {
                        value = invokeNativeQueue(call.method, call.args, call.expectedScope);
                    } catch (Exception rejected) {
                        failure = NativeErp.DROP_JOURNALED.equals(rejected.getMessage())
                                ? NativeErp.DROP_JOURNALED : "Native queue request rejected";
                    }
                    completeAsyncQueueCall(requestId, call, value, failure);
                }
            });
            call.future = future;
            if (call.rejected && !call.durable) future.cancel(true);
        } catch (RuntimeException rejected) {
            pendingBridgeCalls.remove(requestId, call);
            throw new SecurityException("Native queue is unavailable");
        }
        return requestId;
    }

    private void completeAsyncQueueCall(final String requestId, final PendingBridgeCall call,
                                        final Object value, final String failure) {
        runOnUiThread(new Runnable() {
            @Override public void run() {
                if (!pendingBridgeCalls.remove(requestId, call)) return;
                if (webView == null || call == null) return;
                boolean valid = !logoutInProgress && call.nonce.equals(bridgeNonce)
                        && NativeSecurity.sameDocument(call.callerUrl, activePageUrl)
                        && call.expectedScope.equals(currentOfflineScope());
                String script;
                if (!valid) {
                    script = "if(window.NamasteNative&&window.NamasteNative.__namasteRejectAll)"
                            + "window.NamasteNative.__namasteRejectAll('Native document scope changed');";
                } else if (failure != null) {
                    script = "if(window.NamasteNative&&window.NamasteNative.__namasteResolve)"
                            + "window.NamasteNative.__namasteResolve(" + quoteJson(requestId)
                            + ",{ok:false,error:" + quoteJson(failure) + "});";
                } else {
                    script = "if(window.NamasteNative&&window.NamasteNative.__namasteResolve)"
                            + "window.NamasteNative.__namasteResolve(" + quoteJson(requestId) + ",{ok:true,value:"
                            + bridgeValueJson(value) + "});";
                }
                webView.evaluateJavascript(script, null);
            }
        });
    }

    private void rejectPendingBridgeCalls(final String message) {
        if (pendingBridgeCalls.isEmpty()) return;
        for (PendingBridgeCall call : pendingBridgeCalls.values()) {
            call.rejected = true;
            if (!call.durable && call.future != null) call.future.cancel(true);
        }
        pendingBridgeCalls.clear();
        if (webView == null) return;
        webView.evaluateJavascript("if(window.NamasteNative&&window.NamasteNative.__namasteRejectAll)"
                + "window.NamasteNative.__namasteRejectAll(" + quoteJson(message) + ");", null);
    }

    private static String bridgeValueJson(Object value) {
        if (value == null) return "null";
        if (value instanceof Map) return new JSONObject((Map<?, ?>) value).toString();
        if (value instanceof List) return new JSONArray((List<?>) value).toString();
        return quoteJson(value.toString());
    }

    private static String quoteJson(String value) {
        return JSONObject.quote(value == null ? "" : value);
    }

    private Object invokeNativeQueue(String method, JSONArray args, String expectedScope) throws Exception {
        NativeErp nativeErp = NativeErp.get(MainActivity.this);
        if ("enqueueMutation".equals(method) && args.length() == 1) {
            NativeRequest request = requestFromBridge(args.getJSONObject(0), false);
            return mutationJson(nativeErp.enqueue(request, expectedScope));
        }
        if ("pendingMutations".equals(method) && args.length() == 0) {
            JSONArray entries = new JSONArray();
            for (QueuedMutation entry : nativeErp.pending(expectedScope)) entries.put(mutationJson(entry));
            return entries;
        }
        if ("replayNow".equals(method) && args.length() == 0) {
            return replayJson(nativeErp.replay(expectedScope));
        }
        if ("retryMutation".equals(method) && args.length() == 1) {
            return nativeErp.retry(validQueueKey(args.getString(0)), expectedScope);
        }
        if ("dropMutation".equals(method) && args.length() == 1) {
            return nativeErp.drop(validQueueKey(args.getString(0)), expectedScope);
        }
        if ("importLegacyMutations".equals(method) && args.length() == 1) {
            JSONArray source = args.getJSONArray(0);
            if (source.length() > QueueCodec.MAX_ITEMS) throw new IllegalArgumentException("Legacy queue is too large");
            List<NativeRequest> requests = new ArrayList<NativeRequest>();
            for (int index = 0; index < source.length(); index++) {
                requests.add(requestFromBridge(source.getJSONObject(index), true));
            }
            return nativeErp.importLegacy(requests, expectedScope);
        }
        if ("noteAppUse".equals(method) && args.length() == 0) {
            nativeErp.pending(expectedScope);
            return null;
        }
        if ("relayStatus".equals(method) && args.length() == 0) return nativeErp.relayStatus(expectedScope);
        if ("relayConnect".equals(method) && args.length() == 0) return nativeErp.relayConnect(expectedScope);
        if ("relayEnroll".equals(method) && args.length() == 0) return nativeErp.relayEnroll(expectedScope);
        throw new SecurityException("Invalid native queue method");
    }

    private static NativeRequest requestFromBridge(JSONObject input, boolean legacy) throws Exception {
        if (input == null) throw new IllegalArgumentException("Missing native request");
        Set<String> allowed = new HashSet<String>(Arrays.asList("method", "path", "body", "key", "createdAt"));
        if (legacy) allowed.add("attempts");
        Iterator<String> keys = input.keys();
        while (keys.hasNext()) {
            if (!allowed.contains(keys.next())) throw new IllegalArgumentException("Unexpected native request field");
        }
        if (!input.has("method") || !input.has("path") || !input.has("key") || !input.has("createdAt")) {
            throw new IllegalArgumentException("Missing native request field");
        }
        Object body = input.opt("body");
        if (body != null && body != JSONObject.NULL && !(body instanceof String)) {
            throw new IllegalArgumentException("Invalid native request body");
        }
        Object created = input.get("createdAt");
        if (!(created instanceof Long) && !(created instanceof Integer)) {
            throw new IllegalArgumentException("Invalid native request creation time");
        }
        int attempts = legacy ? input.optInt("attempts", 0) : 0;
        return legacy
                ? NativeRequest.persisted(input.getString("key"), body == JSONObject.NULL ? null : (String) body,
                        input.getString("method"), input.getString("path"), ((Number) created).longValue(), attempts)
                : new NativeRequest(input.getString("key"), body == JSONObject.NULL ? null : (String) body,
                        input.getString("method"), input.getString("path"), ((Number) created).longValue(), 0);
    }

    private static String validQueueKey(String key) {
        if (key == null || !key.matches("(?:[0-9a-fA-F-]{36}|nb-[A-Za-z0-9][A-Za-z0-9._-]{0,116})")) {
            throw new IllegalArgumentException("Invalid queue key");
        }
        return key;
    }

    private static JSONObject mutationJson(QueuedMutation entry) {
        JSONObject value = new JSONObject();
        try {
            NativeRequest request = entry.request();
            value.put("method", request.method()).put("path", request.path())
                    .put("key", request.idempotencyKey()).put("createdAt", request.createdAtEpochMs())
                    .put("status", entry.status().wireName()).put("attempts", request.attemptCount())
                    .put("nextAt", entry.nextAttemptAtEpochMs()).put("lastError", entry.lastError());
            if (request.jsonBody() != null) value.put("body", request.jsonBody());
        } catch (Exception ignored) { }
        return value;
    }

    private static JSONObject replayJson(ReplayEngine.ReplayReport report) {
        JSONObject value = new JSONObject();
        try {
            value.put("attempted", report.attempted()).put("acknowledged", report.acknowledged())
                    .put("retryScheduled", report.retryScheduled()).put("blocked", report.blocked())
                    .put("reason", report.reason().name());
        } catch (Exception ignored) { }
        return value;
    }

    private String offlineScopeForCaller(String callerUrl) throws Exception {
        if (!isTrustedPageUrl(callerUrl)) throw new SecurityException("Untrusted offline caller");
        synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
            String origin = NativeSecurity.confirmedOrigin(prefs);
            if (origin == null) return null;
            if (!NativeSecurity.isBundledUrl(callerUrl) && !NativeSecurity.sameOrigin(callerUrl, origin)) {
                throw new SecurityException("Offline origin does not match the confirmed ERP");
            }
            String token = NativeSecurity.readTokenForOrigin(prefs, origin);
            return token == null ? null : NativeSecurity.offlineScope(origin, token);
        }
    }

    private String currentOfflineScope() {
        try {
            synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
                String origin = NativeSecurity.confirmedOrigin(prefs);
                if (origin == null) return null;
                String token = NativeSecurity.readTokenForOrigin(prefs, origin);
                return token == null ? null : NativeSecurity.offlineScope(origin, token);
            }
        } catch (Exception exc) {
            return null;
        }
    }

    private Object invokeBridge(String method, JSONArray args, String callerUrl) throws Exception {
        if ("versionCode".equals(method) && args.length() == 0) {
            try { return getPackageManager().getPackageInfo(getPackageName(), 0).versionCode; }
            catch (Exception exc) { return 0; }
        }
        if ("versionName".equals(method) && args.length() == 0) {
            try { return getPackageManager().getPackageInfo(getPackageName(), 0).versionName; }
            catch (Exception exc) { return ""; }
        }
        if ("restoreSession".equals(method) && args.length() == 0) {
            if (!NativeSecurity.canRestoreBundledSession(callerUrl)) {
                throw new SecurityException("Session restore is restricted to the bundled document");
            }
            synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
                String origin = NativeSecurity.confirmedOrigin(prefs);
                if (origin == null) return null;
                String token = NativeSecurity.readTokenForOrigin(prefs, origin);
                if (token == null || token.isEmpty()) return null;
                JSONObject session = new JSONObject();
                session.put("token", token);
                session.put("server", prefs.getString(KEY_SERVER, ""));
                session.put("scope", NativeSecurity.offlineScope(origin, token));
                return session;
            }
        }
        if ("setSession".equals(method) && args.length() >= 1) {
            return setSession(args.getString(0), args.length() > 1 ? args.getString(1) : "", callerUrl);
        }
        if ("offlineScope".equals(method) && args.length() == 0) {
            String scope = offlineScopeForCaller(callerUrl);
            return scope == null ? "" : scope;
        }
        if ("setLang".equals(method) && args.length() == 1) {
            prefs.edit().putString("lang", "ne".equals(args.getString(0)) ? "ne" : "en").apply();
            return null;
        }
        if ("clearSession".equals(method)) {
            clearSession();
            return null;
        }
        if ("notifyNow".equals(method) && args.length() >= 1) {
            String title = args.getString(0);
            String body = args.length() > 1 ? args.getString(1) : "";
            Notifications.post(MainActivity.this,
                    title == null ? "Namaste Buddha" : title.substring(0, Math.min(120, title.length())),
                    body == null ? "" : body.substring(0, Math.min(2000, body.length())));
            return null;
        }
        if ("reconnect".equals(method)) {
            resolveAndLoad(true);
            return null;
        }
        if ("recordGet".equals(method) && args.length() == 2) {
            String path = args.getString(0), json = args.getString(1);
            synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
                String scope = offlineScopeForCaller(callerUrl);
                if (scope != null && isPrivateCachePath(path) && json != null && json.length() <= 400000) {
                    OfflineStore.get(MainActivity.this).putCache(scope, path, json);
                }
            }
            return null;
        }
        if ("readGet".equals(method) && args.length() == 1) {
            String path = args.getString(0);
            synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
                String scope = offlineScopeForCaller(callerUrl);
                return scope != null && isPrivateCachePath(path)
                        ? OfflineStore.get(MainActivity.this).get(scope, "get", path) : "";
            }
        }
        if ("nativeQueueVersion".equals(method) && args.length() == 0) {
            return 1;
        }
        if ("saveSnapshot".equals(method) && args.length() == 1) {
            String json = sanitizeSnapshot(args.getString(0), callerUrl);
            synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
                String scope = offlineScopeForCaller(callerUrl);
                if (scope != null && json != null) OfflineStore.get(MainActivity.this).put(scope, "snapshot", "singleton", json);
            }
            return null;
        }
        if ("readSnapshot".equals(method)) {
            String raw;
            synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
                String scope = offlineScopeForCaller(callerUrl);
                if (scope == null) return "";
                raw = OfflineStore.get(MainActivity.this).get(scope, "snapshot", "singleton");
            }
            try {
                JSONObject snapshot = new JSONObject(raw);
                removeSensitiveFields(snapshot);
                return snapshot.toString();
            } catch (Exception exc) { return ""; }
        }
        if ("readSeed".equals(method)) {
            String saved = OfflineStore.get(MainActivity.this).get(
                    OfflineStore.PUBLIC_SEED_SCOPE, "seed", "singleton");
            if (saved.length() > 100) return saved;
            try {
                InputStream in = getAssets().open("seed.json");
                ByteArrayOutputStream out = new ByteArrayOutputStream();
                byte[] buf = new byte[8192];
                int n;
                while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
                in.close();
                return sanitizePublicSeed(out.toString("UTF-8"));
            } catch (Exception exc) { return ""; }
        }
        if ("saveSeed".equals(method) && args.length() == 1) {
            String json = sanitizePublicSeed(args.getString(0));
            if (json != null) OfflineStore.get(MainActivity.this).put(
                    OfflineStore.PUBLIC_SEED_SCOPE, "seed", "singleton", json);
            return null;
        }
        if ("saveOverlay".equals(method) && args.length() == 1) {
            String json = stripCredentialHeadersValue(args.getString(0));
            synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
                String scope = offlineScopeForCaller(callerUrl);
                if (scope != null && json != null && json.length() <= 4 * 1024 * 1024) {
                    OfflineStore.get(MainActivity.this).put(scope, "overlay", "singleton", json);
                }
            }
            return null;
        }
        if ("readOverlay".equals(method)) {
            synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
                String scope = offlineScopeForCaller(callerUrl);
                return scope == null ? "" : OfflineStore.get(MainActivity.this).get(scope, "overlay", "singleton");
            }
        }
        if ("openExternal".equals(method) && args.length() == 1) {
            openExternal(args.getString(0));
            return null;
        }
        if ("updateApp".equals(method) && args.length() == 1) {
            startUpdate(args.getString(0), null);
            return null;
        }
        if ("updateAppVerified".equals(method) && args.length() == 2) {
            startUpdate(args.getString(0), args.getString(1));
            return null;
        }
        throw new SecurityException("Unknown bridge method");
    }

    private static final class PendingBridgeCall {
        final String method;
        final JSONArray args;
        final String callerUrl;
        final String expectedScope;
        final String nonce;
        final boolean durable;
        volatile Future<?> future;
        volatile boolean rejected;

        PendingBridgeCall(String method, JSONArray args, String callerUrl, String expectedScope, String nonce) {
            this.method = method;
            this.args = args;
            this.callerUrl = callerUrl;
            this.expectedScope = expectedScope;
            this.nonce = nonce;
            this.durable = "enqueueMutation".equals(method) || "retryMutation".equals(method)
                    || "dropMutation".equals(method) || "importLegacyMutations".equals(method);
        }
    }

    private static final class PendingSession {
        final String base, origin, token, scope;
        final long createdNanos;
        PendingSession(String base, String origin, String token, String scope) {
            this.base = base;
            this.origin = origin;
            this.token = token;
            this.scope = scope;
            this.createdNanos = System.nanoTime();
        }
    }

    private String setSession(String server, String token, String callerUrl) throws Exception {
        boolean bundled = NativeSecurity.isBundledUrl(callerUrl);
        String callerOrigin = bundled ? NativeSecurity.confirmedOrigin(prefs)
                : NativeSecurity.canonicalOrigin(callerUrl);
        String base = NativeSecurity.normalizeServerBase(server);
        String serverOrigin = NativeSecurity.canonicalOrigin(base);
        if (serverOrigin == null || !NativeSecurity.isAllowedServerBase(base)) {
            if (callerOrigin == null) return null;
            Log.w(TAG, "Rejected invalid session origin; clearing bearer credentials");
            clearAuthenticationAndAlerts(true);
            throw new SecurityException("Session origin is not allowed");
        }
        if (callerOrigin != null && !callerOrigin.equals(serverOrigin)) {
            Log.w(TAG, "Rejected cross-origin session; clearing bearer credentials");
            clearAuthenticationAndAlerts(true);
            throw new SecurityException("Session origin does not match the calling document");
        }
        if (token == null || token.isEmpty() || "device-local".equals(token)) {
            clearAuthenticationAndAlerts(false);
            return null;
        }
        if (bundled && callerOrigin == null) return beginPendingSession(base, serverOrigin, token);
        if (callerOrigin == null) return null;
        String scope;
        synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
            String previousOrigin = NativeSecurity.confirmedOrigin(prefs);
            String previousToken = previousOrigin == null ? null
                    : NativeSecurity.readTokenForOrigin(prefs, previousOrigin);
            String previousScope = previousToken == null ? null
                    : NativeSecurity.offlineScope(previousOrigin, previousToken);
            String previousUser = previousScope == null ? null
                    : NativeSecurity.verifiedUserId(prefs, previousOrigin, previousToken);
            String oldServer = prefs.getString(KEY_SERVER, null);
            String oldConfirmed = prefs.getString(NativeSecurity.KEY_CONFIRMED_ORIGIN, null);
            String oldMigrationSource = prefs.getString(NativeSecurity.KEY_MIGRATION_SOURCE_SCOPE, null);
            String oldMigrationUser = prefs.getString(NativeSecurity.KEY_MIGRATION_USER_ID, null);
            String oldMigrationOrigin = prefs.getString(NativeSecurity.KEY_MIGRATION_ORIGIN, null);
            if (!prefs.edit().putString(KEY_SERVER, base)
                    .putString(NativeSecurity.KEY_CONFIRMED_ORIGIN, callerOrigin).commit()) {
                throw new IllegalStateException("Could not confirm ERP origin");
            }
            try {
                boolean sameIdentity = previousToken != null && callerOrigin.equals(previousOrigin)
                        && MessageDigest.isEqual(previousToken.getBytes(StandardCharsets.UTF_8),
                        token.getBytes(StandardCharsets.UTF_8));
                if (!sameIdentity) {
                    if (!NativeSecurity.clearPendingMigration(prefs)) {
                        throw new IllegalStateException("Could not reset scope migration");
                    }
                    if (previousToken != null && callerOrigin.equals(previousOrigin) && previousUser != null
                            && !NativeSecurity.savePendingMigration(prefs, previousScope, previousUser, previousOrigin)) {
                        throw new IllegalStateException("Could not preserve verified scope migration");
                    }
                    NativeSecurity.saveToken(prefs, callerOrigin, token);
                }
                scope = NativeSecurity.offlineScope(callerOrigin, token);
                if (sameIdentity && previousUser != null) {
                    NativeSecurity.bindVerifiedIdentity(prefs, callerOrigin, token, previousUser);
                }
            } catch (Exception exc) {
                SharedPreferences.Editor restore = prefs.edit();
                if (oldServer == null) restore.remove(KEY_SERVER); else restore.putString(KEY_SERVER, oldServer);
                if (oldConfirmed == null) restore.remove(NativeSecurity.KEY_CONFIRMED_ORIGIN);
                else restore.putString(NativeSecurity.KEY_CONFIRMED_ORIGIN, oldConfirmed);
                if (oldMigrationSource == null) restore.remove(NativeSecurity.KEY_MIGRATION_SOURCE_SCOPE)
                        .remove(NativeSecurity.KEY_MIGRATION_USER_ID).remove(NativeSecurity.KEY_MIGRATION_ORIGIN);
                else restore.putString(NativeSecurity.KEY_MIGRATION_SOURCE_SCOPE, oldMigrationSource)
                        .putString(NativeSecurity.KEY_MIGRATION_USER_ID, oldMigrationUser)
                        .putString(NativeSecurity.KEY_MIGRATION_ORIGIN, oldMigrationOrigin);
                restore.commit();
                throw exc;
            }
        }
        startAlerts();
        beginVerifiedLegacyAdoption();
        return scope;
    }

    private String beginPendingSession(String base, String origin, String token) throws Exception {
        String scope = NativeSecurity.offlineScope(origin, token);
        long now = System.nanoTime();
        for (PendingSession pending : pendingSessions.values()) {
            if (now - pending.createdNanos > TimeUnit.SECONDS.toNanos(20)) pendingSessions.remove(pending.scope, pending);
        }
        PendingSession existing = pendingSessions.get(scope);
        if (existing != null) return PENDING_SESSION_PREFIX + scope;
        if (pendingSessions.size() >= 4) return null;
        final PendingSession pending = new PendingSession(base, origin, token, scope);
        pendingSessions.put(pending.scope, pending);
        new Thread(new Runnable() {
            @Override public void run() { commitPendingSession(pending); }
        }, "bundled-session-verify").start();
        return PENDING_SESSION_PREFIX + scope;
    }

    private void commitPendingSession(final PendingSession pending) {
        try {
            if (pendingSessions.get(pending.scope) != pending) return;
            String userId = verifyLegacyIdentity(pending.base, pending.token, System.nanoTime() + 5000000000L);
            if (userId == null || pendingSessions.get(pending.scope) != pending) return;
            synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
                if (pendingSessions.get(pending.scope) != pending) return;
                String confirmed = NativeSecurity.confirmedOrigin(prefs);
                if (confirmed != null && !confirmed.equals(pending.origin)) return;
                String currentToken = confirmed == null ? null : NativeSecurity.readTokenForOrigin(prefs, confirmed);
                if (currentToken != null && !MessageDigest.isEqual(currentToken.getBytes(StandardCharsets.UTF_8),
                        pending.token.getBytes(StandardCharsets.UTF_8))) {
                    String currentUser = NativeSecurity.verifiedUserId(prefs, confirmed, currentToken);
                    if (currentUser == null || !currentUser.equals(userId)) return;
                }
                String oldServer = prefs.getString(KEY_SERVER, null);
                String oldConfirmed = prefs.getString(NativeSecurity.KEY_CONFIRMED_ORIGIN, null);
                if (!prefs.edit().putString(KEY_SERVER, pending.base)
                        .putString(NativeSecurity.KEY_CONFIRMED_ORIGIN, pending.origin).commit()) return;
                try {
                    if (currentToken != null) {
                        String oldScope = NativeSecurity.offlineScope(confirmed, currentToken);
                        if (!oldScope.equals(pending.scope)
                                && !OfflineStore.get(MainActivity.this).copyScope(oldScope, pending.scope)) return;
                    }
                    NativeSecurity.saveVerifiedToken(prefs, pending.origin, pending.token, userId);
                    NativeSecurity.clearPendingMigration(prefs);
                    OfflineStore.get(MainActivity.this).adoptLegacy(pending.scope, pending.origin, userId);
                    verifiedAdoptionScope = pending.scope;
                } catch (Exception exc) {
                    SharedPreferences.Editor restore = prefs.edit();
                    if (oldServer == null) restore.remove(KEY_SERVER); else restore.putString(KEY_SERVER, oldServer);
                    if (oldConfirmed == null) restore.remove(NativeSecurity.KEY_CONFIRMED_ORIGIN);
                    else restore.putString(NativeSecurity.KEY_CONFIRMED_ORIGIN, oldConfirmed);
                    restore.commit();
                    Log.w(TAG, "Could not persist verified bundled session", exc);
                    return;
                }
            }
            pendingSessions.remove(pending.scope, pending);
            startAlerts();
            NativeErp.noteAppUse(MainActivity.this);
        } catch (Exception exc) {
            Log.w(TAG, "Bundled session verification failed", exc);
        } finally {
            pendingSessions.remove(pending.scope, pending);
        }
    }

    private String sanitizeSnapshot(String json, String callerUrl) throws Exception {
        if (json == null || json.length() > 4 * 1024 * 1024) return null;
        JSONObject snapshot = new JSONObject(json);
        removeSensitiveFields(snapshot);
        String server = NativeSecurity.normalizeServerBase(snapshot.optString("server", ""));
        if (server == null) snapshot.remove("server");
        else if (!NativeSecurity.isBundledUrl(callerUrl)
                && !NativeSecurity.sameOrigin(server, callerUrl)) snapshot.remove("server");
        else if (NativeSecurity.isBundledUrl(callerUrl)) {
            String confirmed = NativeSecurity.confirmedOrigin(prefs);
            if (confirmed == null || !confirmed.equals(NativeSecurity.canonicalOrigin(server))) snapshot.remove("server");
        }
        return snapshot.toString();
    }

    private static boolean isPrivateCachePath(String path) {
        return path != null && path.length() <= 4096 && path.startsWith("/api/")
                && path.indexOf('\\') < 0 && !path.contains("//")
                && !path.startsWith("/api/auth/") && !path.contains("/photo")
                && !path.contains("/pdf") && !path.contains("export");
    }

    private static void removeSensitiveFields(Object node) throws Exception {
        if (node instanceof JSONObject) {
            JSONObject object = (JSONObject) node;
            List<String> keys = new ArrayList<String>();
            java.util.Iterator<String> iterator = object.keys();
            while (iterator.hasNext()) keys.add(iterator.next());
            for (String key : keys) {
                String lower = key.toLowerCase(Locale.ROOT);
                if (lower.equals("token") || lower.equals("access_token") || lower.equals("refresh_token")
                        || lower.equals("password") || lower.equals("authorization")
                        || lower.equals("proxy-authorization") || lower.equals("cookie") || lower.equals("secret")) {
                    object.remove(key);
                } else {
                    object.put(key, stripCredentialHeaders(object.get(key)));
                }
            }
        } else if (node instanceof JSONArray) {
            JSONArray array = (JSONArray) node;
            for (int i = 0; i < array.length(); i++) array.put(i, stripCredentialHeaders(array.get(i)));
        }
    }

    private static Object stripCredentialHeaders(Object node) throws Exception {
        if (node instanceof JSONObject) {
            JSONObject object = (JSONObject) node;
            List<String> keys = new ArrayList<String>();
            java.util.Iterator<String> iterator = object.keys();
            while (iterator.hasNext()) keys.add(iterator.next());
            for (String key : keys) {
                String lower = key.toLowerCase(Locale.ROOT);
                if (lower.equals("authorization") || lower.equals("proxy-authorization")) object.remove(key);
                else object.put(key, stripCredentialHeaders(object.get(key)));
            }
            return object;
        }
        if (node instanceof JSONArray) {
            JSONArray array = (JSONArray) node;
            for (int i = 0; i < array.length(); i++) array.put(i, stripCredentialHeaders(array.get(i)));
        }
        return node;
    }

    private static String stripCredentialHeaders(String json) throws Exception {
        return json == null ? null : stripCredentialHeaders(new JSONObject(json)).toString();
    }

    private static String stripCredentialHeadersValue(String json) throws Exception {
        if (json == null) return null;
        try {
            return stripCredentialHeaders(new JSONObject(json)).toString();
        } catch (Exception objectError) {
            return stripCredentialHeaders(new JSONArray(json)).toString();
        }
    }

    /** Global seed storage accepts only the privacy-minimized public course bootstrap. */
    private static String sanitizePublicSeed(String json) throws Exception {
        if (json == null || json.length() < 100 || json.length() > 4 * 1024 * 1024) return null;
        JSONObject source = new JSONObject(json);
        if (source.optInt("format", 0) != 1 || !"public-bootstrap".equals(source.optString("kind", ""))) return null;
        String generated = source.optString("generated_at", "");
        String product = source.optString("product", "");
        if (!generated.matches("\\d{4}-\\d{2}-\\d{2}(?:T.{1,30})?") || product.isEmpty() || product.length() > 120) return null;
        JSONArray sources = source.optJSONArray("sources");
        JSONObject paths = source.optJSONObject("paths");
        if (sources == null || sources.length() < 1 || sources.length() > 20 || paths == null
                || paths.length() != 1 || !paths.has("/api/courses")) return null;
        JSONArray cleanSources = new JSONArray();
        for (int i = 0; i < sources.length(); i++) {
            String raw = sources.optString(i, "");
            String base = NativeSecurity.normalizeServerBase(raw);
            if (base == null || !NativeSecurity.isAllowedServerBase(base)) return null;
            cleanSources.put(base);
        }
        JSONObject courseResponse = paths.getJSONObject("/api/courses");
        JSONArray courses = courseResponse.optJSONArray("courses");
        if (courses == null || courses.length() > 500) return null;
        JSONArray cleanCourses = new JSONArray();
        for (int i = 0; i < courses.length(); i++) {
            JSONObject course = courses.getJSONObject(i);
            Object id = course.opt("id"), duration = course.opt("duration_days"), fee = course.opt("fee");
            Object active = course.opt("active"), deleted = course.opt("deleted");
            String name = course.optString("name", "").trim();
            if (!(id instanceof Number) || ((Number) id).longValue() <= 0
                    || !(duration instanceof Number) || ((Number) duration).doubleValue() < 0
                    || ((Number) duration).doubleValue() > 3650 || !(fee instanceof Number)
                    || !Double.isFinite(((Number) fee).doubleValue()) || ((Number) fee).doubleValue() < 0
                    || ((Number) fee).doubleValue() > 1000000000d || name.isEmpty() || name.length() > 120
                    || name.matches("(?i).*(https?://|www\\.|@|\\b\\d[\\d\\s().-]{6,}\\d\\b).*")) return null;
            JSONObject clean = new JSONObject();
            clean.put("id", ((Number) id).longValue());
            clean.put("name", name);
            clean.put("duration_days", ((Number) duration).intValue());
            clean.put("fee", ((Number) fee).doubleValue());
            clean.put("active", active instanceof Boolean ? ((Boolean) active ? 1 : 0) : ((Number) active).intValue());
            clean.put("deleted", deleted instanceof Boolean ? ((Boolean) deleted ? 1 : 0) : ((Number) deleted).intValue());
            if (clean.optInt("active") < 0 || clean.optInt("active") > 1
                    || clean.optInt("deleted") < 0 || clean.optInt("deleted") > 1) return null;
            cleanCourses.put(clean);
        }
        JSONObject result = new JSONObject();
        result.put("format", 1).put("kind", "public-bootstrap").put("generated_at", generated).put("product", product);
        result.put("sources", cleanSources);
        result.put("paths", new JSONObject().put("/api/courses", new JSONObject().put("courses", cleanCourses)));
        return result.toString();
    }

    private static boolean hasBearer(java.util.Map<String, String> headers) {
        if (headers == null) return false;
        for (java.util.Map.Entry<String, String> entry : headers.entrySet()) {
            if (entry.getKey() != null && entry.getKey().equalsIgnoreCase("Authorization")
                    && entry.getValue() != null
                    && entry.getValue().regionMatches(true, 0, "Bearer ", 0, 7)) return true;
        }
        return false;
    }

    /** Narrow handoff for the signed release APK; every other URL stays locked down. */
    private static boolean isPermanentReleaseDownload(String raw) {
        try {
            String target = clean(raw);
            URI uri = new URI(target);
            String path = uri.getPath();
            return "https".equalsIgnoreCase(uri.getScheme())
                    && "github.com".equalsIgnoreCase(uri.getHost())
                    && path != null
                    && path.startsWith("/Ngibesh/namastebuddha-updates/releases/")
                    && path.endsWith("/NamasteBuddha.apk");
        } catch (Exception ignored) {
            return false;
        }
    }

    private void openExternal(String url) {
        try {
            String target = clean(url);
            boolean permitted = NativeSecurity.sameOrigin(target, activeOrigin)
                    || isPermanentReleaseDownload(target);
            if (target == null || !isCurrentCallerTrusted() || !permitted
                    || !NativeSecurity.isAllowedNetworkUrl(target)) return;
            startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(target))
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
        } catch (Exception ignored) { }
    }

    private void startAlerts() {
        try {
            String origin = NativeSecurity.confirmedOrigin(prefs);
            if (origin == null || NativeSecurity.readTokenForOrigin(prefs, origin) == null) return;
            Intent intent = new Intent(this, AlertService.class);
            if (Build.VERSION.SDK_INT >= 26) startForegroundService(intent);
            else startService(intent);
        } catch (Exception exc) {
            Log.w(TAG, "Alerts not started", exc);
        }
    }

    private void stopAlerts() {
        try { startService(new Intent(this, AlertService.class).setAction(ACTION_STOP_ALERTS)); }
        catch (Exception exc) { Log.w(TAG, "Could not stop alerts", exc); }
    }

    /** Legacy/scoped data is adopted or migrated only after the bearer is bound to a verified user. */
    private void beginVerifiedLegacyAdoption() {
        final String scope;
        final String origin;
        final String server;
        final String token;
        final String knownUser;
        final String migrationSource;
        final String migrationUser;
        final String migrationOrigin;
        synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
            scope = currentOfflineScope();
            if (scope == null || scope.equals(verifiedAdoptionScope) || scope.equals(adoptionInProgressScope)) return;
            origin = NativeSecurity.confirmedOrigin(prefs);
            server = NativeSecurity.normalizeServerBase(prefs.getString(KEY_SERVER, ""));
            try {
                token = NativeSecurity.readTokenForOrigin(prefs, origin);
                knownUser = token == null ? null : NativeSecurity.verifiedUserId(prefs, origin, token);
            } catch (Exception exc) {
                return;
            }
            migrationSource = prefs.getString(NativeSecurity.KEY_MIGRATION_SOURCE_SCOPE, null);
            migrationUser = prefs.getString(NativeSecurity.KEY_MIGRATION_USER_ID, null);
            migrationOrigin = prefs.getString(NativeSecurity.KEY_MIGRATION_ORIGIN, null);
            if (origin == null || server == null || token == null) return;
            if ((migrationSource == null) != (migrationUser == null)
                    || (migrationSource == null) != (migrationOrigin == null)
                    || (migrationSource != null && !OfflineStore.isPrivateScope(migrationSource))) {
                NativeSecurity.clearPendingMigration(prefs);
                return;
            }
            adoptionInProgressScope = scope;
        }
        new Thread(new Runnable() {
            @Override public void run() {
                try {
                    String userId = knownUser;
                    if (migrationSource != null || userId == null) {
                        userId = verifyLegacyIdentity(server, token, System.nanoTime() + 5000000000L);
                    }
                    if (userId == null) return;
                    synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
                        if (!origin.equals(NativeSecurity.confirmedOrigin(prefs))) return;
                        String currentToken = NativeSecurity.readTokenForOrigin(prefs, origin);
                        if (currentToken == null || !MessageDigest.isEqual(token.getBytes(StandardCharsets.UTF_8),
                                currentToken.getBytes(StandardCharsets.UTF_8))) return;
                        if (migrationSource != null && origin.equals(migrationOrigin)) {
                            if (!migrationSource.equals(scope) && userId.equals(migrationUser)
                                    && !OfflineStore.get(MainActivity.this).copyScope(migrationSource, scope)) return;
                            if (!NativeSecurity.clearPendingMigration(prefs)) {
                                throw new IllegalStateException("Could not finish verified scope migration");
                            }
                        }
                        NativeSecurity.bindVerifiedIdentity(prefs, origin, token, userId);
                        OfflineStore.get(MainActivity.this).adoptLegacy(scope, origin, userId);
                        verifiedAdoptionScope = scope;
                    }
                    NativeErp.noteAppUse(MainActivity.this);
                } catch (Exception exc) {
                    Log.w(TAG, "Verified legacy adoption unavailable", exc);
                } finally {
                    synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
                        if (scope.equals(adoptionInProgressScope)) adoptionInProgressScope = null;
                    }
                }
            }
        }, "offline-legacy-verify").start();
    }

    private static String verifyLegacyIdentity(String server, String token, long deadlineNanos) {
        HttpURLConnection conn = null;
        try {
            if (!NativeSecurity.isAllowedServerBase(server) || remainingMillis(deadlineNanos) <= 0) return null;
            conn = (HttpURLConnection) new URL(server + "/api/auth/me").openConnection();
            conn.setRequestMethod("GET");
            conn.setConnectTimeout((int) Math.min(1200L, remainingMillis(deadlineNanos)));
            conn.setInstanceFollowRedirects(false);
            conn.setUseCaches(false);
            conn.setRequestProperty("Authorization", "Bearer " + token);
            conn.setRequestProperty("Accept", "application/json");
            conn.connect();
            long afterConnect = remainingMillis(deadlineNanos);
            if (afterConnect <= 0) return null;
            conn.setReadTimeout((int) Math.min(2000L, afterConnect));
            if (conn.getResponseCode() != 200) return null;
            long afterHeaders = remainingMillis(deadlineNanos);
            if (afterHeaders <= 0) return null;
            conn.setReadTimeout((int) Math.min(2000L, afterHeaders));
            InputStream in = conn.getInputStream();
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buffer = new byte[8192];
            int count;
            while ((count = in.read(buffer)) > 0 && out.size() < 65536) {
                if (remainingMillis(deadlineNanos) <= 0) return null;
                out.write(buffer, 0, count);
            }
            in.close();
            JSONObject response = new JSONObject(out.toString("UTF-8"));
            String id = response.getJSONObject("user").optString("id", "");
            return id.isEmpty() ? null : id;
        } catch (Exception exc) {
            return null;
        } finally {
            if (conn != null) conn.disconnect();
        }
    }

    private static long remainingMillis(long deadlineNanos) {
        return TimeUnit.NANOSECONDS.toMillis(deadlineNanos - System.nanoTime());
    }

    private void clearAuthenticationAndAlerts(boolean clearWebAuth) {
        synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
            pendingSessions.clear();
            NativeSecurity.clearAuthentication(prefs);
        }
        stopAlerts();
        if (!clearWebAuth || webView == null) return;
        if (android.os.Looper.myLooper() == getMainLooper()) {
            webView.evaluateJavascript(CLEAR_WEB_AUTH_JS, null);
        } else {
            runOnUiThread(new Runnable() {
                @Override public void run() {
                    if (webView != null) webView.evaluateJavascript(CLEAR_WEB_AUTH_JS, null);
                }
            });
        }
    }

    private void clearSession() {
        Log.i(TAG, "Logout: clearing only the current native and web credentials/data scope");
        synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
            String scope = currentOfflineScope();
            try { OneDriveRelayCoordinator.get(MainActivity.this).logout(scope); }
            catch (Exception exc) { Log.e(TAG, "OneDrive credential cleanup failed", exc); }
            clearAuthenticationAndAlerts(true);
            try {
                OfflineStore.clearForLogout(MainActivity.this, scope);
                ReplayJobService.cancel(MainActivity.this);
            } catch (Exception exc) {
                Log.e(TAG, "Offline data cleanup failed", exc);
                Toast.makeText(MainActivity.this, "Signed out; local data cleanup needs attention", Toast.LENGTH_LONG).show();
            }
        }
        prefs.edit().remove("last_payment").remove("last_student").remove("last_admission")
                .remove("last_schedule").remove("last_invoice").remove("last_expense")
                .remove("reminder_check").remove("reminder_sig").remove("reminder_notify").apply();
        logoutInProgress = true;
        logoutPageRequested = false;
        deactivateBridge();
        retryHandler.removeCallbacksAndMessages(null);
        try { webView.clearCache(true); } catch (Exception ignored) { }
        try {
            WebViewDatabase.getInstance(this).clearFormData();
            WebViewDatabase.getInstance(this).clearHttpAuthUsernamePassword();
        } catch (Exception ignored) { }
        deleteCachedUpdates();
        webClearRemaining = 2;
        CookieManager.getInstance().removeAllCookies(new ValueCallback<Boolean>() {
            @Override public void onReceiveValue(Boolean value) {
                CookieManager.getInstance().flush();
                runOnUiThread(new Runnable() {
                    @Override public void run() { webDataCleared(); }
                });
            }
        });
        WebStorage.getInstance().deleteAllData();
        webDataCleared();
        retryHandler.postDelayed(new Runnable() {
            @Override public void run() { finishLogoutPage(); }
        }, 5000);
    }

    private void webDataCleared() {
        if (--webClearRemaining <= 0) finishLogoutPage();
    }

    private void finishLogoutPage() {
        if (logoutPageRequested) return;
        logoutPageRequested = true;
        if (hasBundledApp()) webView.loadUrl(BUNDLED_URL);
        else showNativeErrorPage(webView, "Signed out", "Native and web session data were cleared.");
    }

    private boolean handleSpecial(Uri uri) {
        if (uri == null) return false;
        if (!"namaste".equalsIgnoreCase(uri.getScheme())) return false;
        if (!isCurrentCallerTrusted() && !isNativeErrorPage(activePageUrl)) {
            clearAuthenticationAndAlerts(true);
            return true;
        }
        String host = uri.getHost();
        if ("set-server".equals(host)) {
            // Only the bundled/native confirmation screen may choose a new ERP origin.
            if (!NativeSecurity.isBundledUrl(activePageUrl) && !isNativeErrorPage(activePageUrl)) return true;
            String candidate = NativeSecurity.normalizeServerBase(uri.getQueryParameter("url"));
            if (candidate != null && NativeSecurity.isAllowedServerBase(candidate)) confirmServer(candidate);
            else Toast.makeText(this, "Enter an HTTPS server or a private LAN/loopback HTTP address", Toast.LENGTH_LONG).show();
            return true;
        }
        resolveAndLoad(true);
        return true;
    }

    private void offerServerConfirmation(final String candidate) {
        runOnUiThread(new Runnable() {
            @Override public void run() {
                resolving = false;
                new AlertDialog.Builder(MainActivity.this)
                        .setTitle("Confirm ERP server")
                        .setMessage("Connect to this ERP server?\n\n" + candidate
                                + "\n\nOnly continue if you recognize this office server. Discovery links are not signed.")
                        .setPositiveButton("Connect", new android.content.DialogInterface.OnClickListener() {
                            @Override public void onClick(android.content.DialogInterface dialog, int which) {
                                confirmServer(candidate);
                            }
                        })
                        .setNegativeButton("Cancel", new android.content.DialogInterface.OnClickListener() {
                            @Override public void onClick(android.content.DialogInterface dialog, int which) {
                                showOfflineApp(webView, "Server connection was not confirmed.");
                            }
                        })
                        .setCancelable(false)
                        .show();
            }
        });
    }

    private void confirmServer(String candidate) {
        if (!NativeSecurity.isAllowedServerBase(candidate)) return;
        String origin = NativeSecurity.canonicalOrigin(candidate);
        synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
            String previous = NativeSecurity.confirmedOrigin(prefs);
            String authOrigin = prefs.getString(NativeSecurity.KEY_AUTH_ORIGIN, null);
            if ((previous != null && !previous.equals(origin)) || (authOrigin != null && !origin.equals(authOrigin))) {
                clearAuthenticationAndAlerts(true);
            }
            if (!prefs.edit().putString(KEY_SERVER, candidate)
                    .putString(NativeSecurity.KEY_CONFIRMED_ORIGIN, origin).commit()) {
                Toast.makeText(this, "Could not save the confirmed server", Toast.LENGTH_LONG).show();
                return;
            }
        }
        webView.loadUrl(candidate + "/mobile");
    }

    private void rejectUntrustedOrigin(WebView view, String url) {
        Log.w(TAG, "Rejected untrusted main-frame origin");
        clearAuthenticationAndAlerts(true);
        deactivateBridge();
        showOfflineApp(view, "An untrusted page address was blocked.");
    }

    private WebResourceResponse bundledAssetResponse(String assetPath) {
        try (InputStream in = getAssets().open(assetPath);
             ByteArrayOutputStream out = new ByteArrayOutputStream()) {
            byte[] buffer = new byte[8192];
            int count;
            while ((count = in.read(buffer)) > 0 && out.size() <= MAX_BRIDGE_MESSAGE) {
                out.write(buffer, 0, count);
            }
            if (out.size() > MAX_BRIDGE_MESSAGE) return blockedResponse();
            String mime = "seed.json".equals(assetPath) ? "application/json" : "text/html";
            java.util.Map<String, String> headers = new java.util.HashMap<String, String>();
            headers.put("Cache-Control", "no-store");
            headers.put("X-Content-Type-Options", "nosniff");
            return new WebResourceResponse(mime, "UTF-8", 200, "OK", headers,
                    new ByteArrayInputStream(out.toByteArray()));
        } catch (Exception exc) {
            return notFoundResponse();
        }
    }

    private static WebResourceResponse notFoundResponse() {
        java.util.Map<String, String> headers = new java.util.HashMap<String, String>();
        headers.put("Cache-Control", "no-store");
        return new WebResourceResponse("text/plain", "UTF-8", 404, "Not Found", headers,
                new ByteArrayInputStream("Bundled asset not found".getBytes(StandardCharsets.UTF_8)));
    }

    private static WebResourceResponse blockedResponse() {
        java.util.Map<String, String> headers = new java.util.HashMap<String, String>();
        headers.put("Cache-Control", "no-store");
        return new WebResourceResponse("text/plain", "UTF-8", 403, "Blocked by origin policy",
                headers, new ByteArrayInputStream("Blocked by Namaste Buddha origin policy".getBytes(StandardCharsets.UTF_8)));
    }

    private boolean isNativeErrorPage(String url) {
        return nativeErrorPageUrl != null && nativeErrorPageUrl.equals(url);
    }

    private void showNativeErrorPage(WebView view, String title, String message) {
        nativeErrorPageUrl = "data:text/html;charset=UTF-8," + android.util.Base64.encodeToString(
                errorPage(title, message).getBytes(StandardCharsets.UTF_8), android.util.Base64.NO_WRAP);
        view.loadUrl(nativeErrorPageUrl);
    }

    private void showOfflineApp(WebView view, String detail) {
        if (hasBundledApp()) {
            retryHandler.removeCallbacksAndMessages(null);
            showingOfflineApp = true;
            view.loadUrl(BUNDLED_URL);
        } else {
            showNativeErrorPage(view, "Namaste Buddha is unreachable", detail == null ? "" : detail);
            scheduleRetry();
        }
    }

    private boolean hasBundledApp() {
        InputStream in = null;
        try {
            in = getAssets().open("mobile.html");
            return in.available() > 1000;
        } catch (Exception exc) {
            return false;
        } finally {
            if (in != null) try { in.close(); } catch (Exception ignored) { }
        }
    }

    private static byte[] hexBytes(String hex) throws Exception {
        if (hex == null) throw new Exception("Update hash is missing or invalid");
        String value = hex.trim();
        if (value.length() != 64 || !value.matches("(?i)[0-9a-f]{64}")) {
            throw new Exception("Update hash is missing or invalid");
        }
        byte[] out = new byte[32];
        for (int i = 0; i < 64; i += 2) out[i / 2] = (byte) Integer.parseInt(value.substring(i, i + 2), 16);
        return out;
    }

    private void startUpdate(final String url, final String expectedSha256) {
        if (!isCurrentCallerTrusted()) return;
        final String requestOrigin = activeOrigin;
        if (expectedSha256 == null || expectedSha256.trim().isEmpty()) {
            Toast.makeText(this, "Update refused: a verified SHA-256 is required", Toast.LENGTH_LONG).show();
            return;
        }
        if (!updateInProgress.compareAndSet(false, true)) return;
        Toast.makeText(MainActivity.this, "Downloading update…", Toast.LENGTH_SHORT).show();
        new Thread(new Runnable() {
            @Override public void run() {
                HttpURLConnection conn = null;
                File temp = null;
                try {
                    if (!NativeSecurity.isTrustedOtaUrl(url, requestOrigin)) {
                        throw new Exception("Updates require HTTPS from the permanent host or this confirmed ERP origin");
                    }
                    byte[] wanted = hexBytes(expectedSha256);
                    conn = openUpdateConnection(new URL(url));
                    int redirects = 0;
                    int status;
                    while (true) {
                        status = conn.getResponseCode();
                        if (status != HttpURLConnection.HTTP_MOVED_PERM
                                && status != HttpURLConnection.HTTP_MOVED_TEMP
                                && status != 303 && status != 307 && status != 308) break;
                        if (++redirects > 5) throw new Exception("Too many update redirects");
                        URI next = NativeSecurity.parseHttpUri(conn.getHeaderField("Location"));
                        if (next == null || !NativeSecurity.isTrustedDownloadUrl(next))
                            throw new Exception("Update redirect is not trusted");
                        conn.disconnect();
                        conn = openUpdateConnection(next.toURL());
                    }
                    if (status != HttpURLConnection.HTTP_OK) throw new Exception("Update server returned HTTP " + status);
                    if (!NativeSecurity.isTrustedDownloadUrl(URI.create(conn.getURL().toString())))
                        throw new Exception("Final update link is not trusted");
                    long declared = conn.getContentLengthLong();
                    if (declared > MAX_APK_BYTES) throw new Exception("APK exceeds the 64 MiB limit");
                    String type = String.valueOf(conn.getContentType() == null ? "" : conn.getContentType()).toLowerCase(Locale.ROOT);
                    if (type.contains("text/html")) throw new Exception("Update link returned a webpage, not an APK");

                    temp = new File(getCacheDir(), "namaste-update-" + System.nanoTime() + ".part");
                    File apk = new File(getCacheDir(), "namaste-update-" + System.nanoTime() + ".apk");
                    MessageDigest digest = MessageDigest.getInstance("SHA-256");
                    InputStream in = conn.getInputStream();
                    FileOutputStream out = new FileOutputStream(temp);
                    byte[] buf = new byte[65536];
                    int n;
                    long total = 0;
                    while ((n = in.read(buf)) > 0) {
                        total += n;
                        if (total > MAX_APK_BYTES) throw new Exception("APK exceeds the 64 MiB limit");
                        out.write(buf, 0, n);
                        digest.update(buf, 0, n);
                    }
                    out.flush();
                    out.close();
                    in.close();
                    if (total < 100000) throw new Exception("Downloaded file looks incomplete");
                    byte[] magic = new byte[4];
                    FileInputStream check = new FileInputStream(temp);
                    int got = check.read(magic);
                    check.close();
                    if (got < 4 || magic[0] != 'P' || magic[1] != 'K' || magic[2] != '3' || magic[3] != 4) {
                        throw new Exception("Downloaded file is not a valid APK");
                    }
                    if (!MessageDigest.isEqual(digest.digest(), wanted)) throw new Exception("APK SHA-256 mismatch");
                    if (!requestOrigin.equals(activeOrigin) || !isCurrentCallerTrusted()) {
                        throw new Exception("Origin changed while the update was downloading");
                    }
                    if (!temp.renameTo(apk)) throw new Exception("Cannot finalize update file");
                    temp = null;
                    verifyInstalledSignerMatches(apk);
                    installApk(apk);
                    apk.delete();
                } catch (final Exception exc) {
                    if (temp != null) temp.delete();
                    Log.w(TAG, "OTA update failed", exc);
                    runOnUiThread(new Runnable() {
                        @Override public void run() {
                            Toast.makeText(MainActivity.this, "Update failed: " + exc.getMessage(), Toast.LENGTH_LONG).show();
                        }
                    });
                } finally {
                    if (conn != null) conn.disconnect();
                    updateInProgress.set(false);
                }
            }
        }, "apk-update").start();
    }

    private HttpURLConnection openUpdateConnection(URL target) throws IOException {
        HttpURLConnection connection = (HttpURLConnection) target.openConnection();
        connection.setConnectTimeout(15000);
        connection.setReadTimeout(90000);
        connection.setInstanceFollowRedirects(false);
        connection.setUseCaches(false);
        return connection;
    }

    private void verifyInstalledSignerMatches(File apk) throws Exception {
        PackageManager manager = getPackageManager();
        int flags = Build.VERSION.SDK_INT >= 28
                ? PackageManager.GET_SIGNING_CERTIFICATES : PackageManager.GET_SIGNATURES;
        PackageInfo current = manager.getPackageInfo(getPackageName(), flags);
        PackageInfo downloaded = manager.getPackageArchiveInfo(apk.getAbsolutePath(), flags);
        if (downloaded == null || !getPackageName().equals(downloaded.packageName)) {
            throw new Exception("Downloaded APK package does not match this app");
        }
        Signature[] installedSignatures;
        Signature[] downloadedSignatures;
        if (Build.VERSION.SDK_INT >= 28) {
            if (current.signingInfo == null || downloaded.signingInfo == null) throw new Exception("APK signer is missing");
            installedSignatures = current.signingInfo.getApkContentsSigners();
            downloadedSignatures = downloaded.signingInfo.getApkContentsSigners();
        } else {
            installedSignatures = current.signatures;
            downloadedSignatures = downloaded.signatures;
        }
        if (installedSignatures == null || downloadedSignatures == null
                || installedSignatures.length == 0 || downloadedSignatures.length == 0) {
            throw new Exception("APK signer is missing");
        }
        List<String> installed = signerDigests(installedSignatures);
        List<String> downloadedHashes = signerDigests(downloadedSignatures);
        if (installed.size() != downloadedHashes.size()) throw new Exception("APK signer does not match the installed app");
        for (String signer : downloadedHashes) {
            if (!installed.contains(signer)) throw new Exception("APK signer does not match the installed app");
        }
    }

    private static List<String> signerDigests(Signature[] signatures) throws Exception {
        List<String> hashes = new ArrayList<String>();
        for (Signature signature : signatures) {
            hashes.add(hex(MessageDigest.getInstance("SHA-256").digest(signature.toByteArray())));
        }
        Collections.sort(hashes);
        return hashes;
    }

    private static String hex(byte[] bytes) {
        StringBuilder out = new StringBuilder();
        for (byte b : bytes) out.append(String.format(Locale.ROOT, "%02x", b & 0xFF));
        return out.toString();
    }

    private void installApk(File apk) throws Exception {
        PackageInstaller installer = getPackageManager().getPackageInstaller();
        PackageInstaller.SessionParams params = new PackageInstaller.SessionParams(
                PackageInstaller.SessionParams.MODE_FULL_INSTALL);
        params.setInstallerPackageName(getPackageName());
        int sessionId = installer.createSession(params);
        PackageInstaller.Session session = installer.openSession(sessionId);
        try {
            InputStream in = new FileInputStream(apk);
            OutputStream out = session.openWrite("base.apk", 0, apk.length());
            byte[] buf = new byte[65536];
            int n;
            while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
            session.fsync(out);
            out.close();
            in.close();
            Intent callback = new Intent(this, InstallReceiver.class);
            int flags = PendingIntent.FLAG_UPDATE_CURRENT;
            if (Build.VERSION.SDK_INT >= 31) flags |= PendingIntent.FLAG_MUTABLE;
            PendingIntent pending = PendingIntent.getBroadcast(this, sessionId, callback, flags);
            session.commit(pending.getIntentSender());
            runOnUiThread(new Runnable() {
                @Override public void run() {
                    Toast.makeText(MainActivity.this, "Almost done — confirm Install", Toast.LENGTH_LONG).show();
                }
            });
        } catch (Exception exc) {
            try { installer.abandonSession(sessionId); } catch (Exception ignored) { }
            throw exc;
        } finally {
            session.close();
        }
    }

    public static class InstallReceiver extends BroadcastReceiver {
        @Override
        public void onReceive(Context context, Intent intent) {
            int status = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE);
            if (status == PackageInstaller.STATUS_PENDING_USER_ACTION) {
                Intent confirm = intent.getParcelableExtra(Intent.EXTRA_INTENT);
                if (confirm != null) {
                    confirm.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                    context.startActivity(confirm);
                }
            } else if (status == PackageInstaller.STATUS_SUCCESS) {
                Toast.makeText(context, "Namaste Buddha updated", Toast.LENGTH_LONG).show();
            } else {
                String reason = intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE);
                Toast.makeText(context, "Update not installed" + (reason == null ? "" : ": " + reason),
                        Toast.LENGTH_LONG).show();
                if (status == PackageInstaller.STATUS_FAILURE_BLOCKED) {
                    try {
                        Intent allow = new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                                Uri.parse("package:" + context.getPackageName()));
                        allow.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                        context.startActivity(allow);
                    } catch (Exception ignored) { }
                }
            }
        }
    }

    private void deleteCachedUpdates() {
        File[] files = getCacheDir().listFiles();
        if (files == null) return;
        for (File file : files) {
            if (file.getName().startsWith("namaste-update-") && file.isFile()) file.delete();
        }
    }

    /** Probes every candidate and loads the first that answers. A configured server
     * remains selected even on 403/5xx; unsigned candidates must be confirmed. */
    private void resolveAndLoad() { resolveAndLoad(false); }

    private void resolveAndLoad(final boolean force) {
        if (resolving) return;
        resolving = true;
        final String saved = savedServer();
        new Thread(new Runnable() {
            @Override public void run() {
                final long deadlineNanos = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(RESOLVE_BUDGET_MS);
                final boolean wifi = isOnWifi();
                List<String> primary = new ArrayList<String>();
                if (saved != null && NativeSecurity.isAllowedServerBase(saved)) primary.add(saved);
                String chosen = firstReachable(primary, deadlineNanos, false);
                if (chosen == null && remainingMillis(deadlineNanos) > 0) {
                    String shared = discoverPublic(deadlineNanos);
                    List<String> all = new ArrayList<String>(primary);
                    if (shared != null && NativeSecurity.isAllowedServerBase(shared) && !all.contains(shared)) all.add(shared);
                    chosen = firstReachable(all, deadlineNanos, true);
                    if (chosen == null && wifi && remainingMillis(deadlineNanos) > 0) {
                        chosen = firstReachable(scanLocalSubnet(deadlineNanos), deadlineNanos, true);
                    }
                }
                if (chosen == null) {
                    runOnUiThread(new Runnable() {
                        @Override public void run() {
                            resolving = false;
                            if (showingOfflineApp) return; // never reload over an already usable offline document
                            if (hasBundledApp()) {
                                retryHandler.removeCallbacksAndMessages(null);
                                showingOfflineApp = true;
                                webView.loadUrl(BUNDLED_URL);
                            } else {
                                showNativeErrorPage(webView, "No server answered", "No server answered just now.");
                                scheduleRetry();
                            }
                        }
                    });
                    return; // Keep the configured server for later reconnects.
                }
                final String candidate = chosen;
                String origin = NativeSecurity.canonicalOrigin(candidate);
                if (origin == null || !origin.equals(NativeSecurity.confirmedOrigin(prefs))) {
                    offerServerConfirmation(candidate);
                    return;
                }
                prefs.edit().putString(KEY_SERVER, candidate).apply();
                scheduleNativeReplayForAppUse();
                if (showingOfflineApp && !force) {
                    runOnUiThread(new Runnable() {
                        @Override public void run() { resolving = false; }
                    });
                    return;
                }
                runOnUiThread(new Runnable() {
                    @Override public void run() {
                        resolving = false;
                        webView.loadUrl(candidate + "/mobile");
                    }
                });
            }
        }, "server-resolve").start();
    }

    private boolean isOnWifi() {
        try {
            android.net.ConnectivityManager cm =
                    (android.net.ConnectivityManager) getSystemService(Context.CONNECTIVITY_SERVICE);
            android.net.NetworkInfo wifi = cm == null ? null : cm.getNetworkInfo(android.net.ConnectivityManager.TYPE_WIFI);
            return wifi != null && wifi.isConnected();
        } catch (Exception exc) {
            return false;
        }
    }

    private String firstReachable(List<String> candidates, long deadlineNanos, boolean requireHealthyBody) {
        if (candidates == null || candidates.isEmpty() || remainingMillis(deadlineNanos) <= 0) return null;
        final ConcurrentHashMap<String, ProbeResult> results = new ConcurrentHashMap<String, ProbeResult>();
        ExecutorService pool = Executors.newFixedThreadPool(Math.min(8, candidates.size()));
        List<Future<?>> futures = new ArrayList<Future<?>>();
        try {
            for (final String base : candidates) {
                if (!NativeSecurity.isAllowedServerBase(base) || remainingMillis(deadlineNanos) <= 0) continue;
                futures.add(pool.submit(new Runnable() {
                    @Override public void run() { results.put(base, probe(base, deadlineNanos)); }
                }));
            }
            while (remainingMillis(deadlineNanos) > 0) {
                String found = firstResult(candidates, results, requireHealthyBody);
                if (found != null) return found;
                try { Thread.sleep(Math.min(50L, remainingMillis(deadlineNanos))); }
                catch (InterruptedException exc) { Thread.currentThread().interrupt(); return null; }
            }
            return firstResult(candidates, results, requireHealthyBody);
        } finally {
            for (Future<?> future : futures) future.cancel(true);
            pool.shutdownNow();
            try { pool.awaitTermination(200, TimeUnit.MILLISECONDS); } catch (InterruptedException ignored) { }
        }
    }

    private String firstResult(List<String> candidates, ConcurrentHashMap<String, ProbeResult> results,
                               boolean requireHealthyBody) {
        for (String base : candidates) {
            ProbeResult result = results.get(base);
            if (result != null && result.answered && (!requireHealthyBody || result.healthy)) return base;
        }
        return null;
    }

    private static final class ProbeResult {
        final boolean answered;
        final boolean healthy;
        ProbeResult(boolean answered, boolean healthy) { this.answered = answered; this.healthy = healthy; }
    }

    /** Retries are bounded and visible on the native error screen; no process is killed or restarted. */
    private void scheduleRetry() {
        int attempt = ++retryAttempt;
        if (attempt > 5) return;
        long delay = Math.min(30000L, 4000L + 2000L * attempt);
        retryHandler.removeCallbacksAndMessages(null);
        retryHandler.postDelayed(new Runnable() {
            @Override public void run() { resolveAndLoad(); }
        }, delay);
    }

    private List<String> scanLocalSubnet(long deadlineNanos) {
        List<String> found = new ArrayList<String>();
        Set<String> prefixes = new HashSet<String>();
        try {
            android.net.ConnectivityManager cm =
                    (android.net.ConnectivityManager) getSystemService(Context.CONNECTIVITY_SERVICE);
            android.net.NetworkInfo wifi = cm == null ? null : cm.getNetworkInfo(android.net.ConnectivityManager.TYPE_WIFI);
            if (wifi == null || !wifi.isConnected() || remainingMillis(deadlineNanos) <= 0) return found;
            Enumeration<NetworkInterface> interfaces = NetworkInterface.getNetworkInterfaces();
            while (interfaces.hasMoreElements() && remainingMillis(deadlineNanos) > 0) {
                NetworkInterface ni = interfaces.nextElement();
                if (!ni.isUp() || ni.isLoopback()) continue;
                Enumeration<InetAddress> addrs = ni.getInetAddresses();
                while (addrs.hasMoreElements() && remainingMillis(deadlineNanos) > 0) {
                    InetAddress addr = addrs.nextElement();
                    if (!(addr instanceof Inet4Address) || addr.isLoopbackAddress() || addr.isLinkLocalAddress()) continue;
                    if (!NativeSecurity.isPrivateHttpHost(addr.getHostAddress())) continue;
                    byte[] ip = addr.getAddress();
                    prefixes.add((ip[0] & 0xFF) + "." + (ip[1] & 0xFF) + "." + (ip[2] & 0xFF) + ".");
                }
            }
        } catch (Exception exc) {
            return found;
        }
        for (String prefix : prefixes) {
            if (remainingMillis(deadlineNanos) <= 0) break;
            found.addAll(scanPrefix(prefix, deadlineNanos));
        }
        return found;
    }

    private List<String> scanPrefix(final String prefix, long deadlineNanos) {
        final List<String> hits = Collections.synchronizedList(new ArrayList<String>());
        final List<Future<?>> futures = new ArrayList<Future<?>>();
        final CountDownLatch completed = new CountDownLatch(254);
        ExecutorService pool = Executors.newFixedThreadPool(64);
        try {
            for (int host = 1; host < 255; host++) {
                if (remainingMillis(deadlineNanos) <= 0 || Thread.currentThread().isInterrupted()) break;
                final int h = host;
                futures.add(pool.submit(new Runnable() {
                    @Override public void run() {
                        try {
                            String base = "http://" + prefix + h;
                            if (remainingMillis(deadlineNanos) <= 0) return;
                            if (quickProbe(base + ":8789", deadlineNanos)) { hits.add(base + ":8789"); return; }
                            if (remainingMillis(deadlineNanos) > 0 && quickProbe(base + ":8787", deadlineNanos)) {
                                hits.add(base + ":8787");
                            }
                        } finally {
                            completed.countDown();
                        }
                    }
                }));
            }
            try {
                completed.await(Math.max(0L, remainingMillis(deadlineNanos)), TimeUnit.MILLISECONDS);
            } catch (InterruptedException exc) {
                Thread.currentThread().interrupt();
            }
        } finally {
            for (Future<?> future : futures) future.cancel(true);
            pool.shutdownNow();
            try { pool.awaitTermination(250, TimeUnit.MILLISECONDS); } catch (InterruptedException ignored) { }
        }
        List<String> ordered = new ArrayList<String>();
        for (String hit : hits) if (hit.endsWith(":8789")) ordered.add(hit);
        for (String hit : hits) if (!hit.endsWith(":8789")) ordered.add(hit);
        return ordered;
    }

    private boolean quickProbe(String base, long deadlineNanos) {
        ProbeResult result = probe(base, deadlineNanos);
        return result.healthy;
    }

    private ProbeResult probe(String base, long deadlineNanos) {
        HttpURLConnection conn = null;
        try {
            long remaining = remainingMillis(deadlineNanos);
            if (remaining <= 0 || !NativeSecurity.isAllowedServerBase(base)) return new ProbeResult(false, false);
            conn = (HttpURLConnection) new URL(base + "/health").openConnection();
            conn.setRequestMethod("GET");
            conn.setConnectTimeout((int) Math.min(PROBE_TIMEOUT_MS, remaining));
            conn.setInstanceFollowRedirects(false);
            conn.connect();
            long afterConnect = remainingMillis(deadlineNanos);
            if (afterConnect <= 0) return new ProbeResult(false, false);
            conn.setReadTimeout((int) Math.min(PROBE_TIMEOUT_MS, afterConnect));
            int status = conn.getResponseCode();
            long afterHeaders = remainingMillis(deadlineNanos);
            if (afterHeaders <= 0) return new ProbeResult(false, false);
            conn.setReadTimeout((int) Math.min(PROBE_TIMEOUT_MS, afterHeaders));
            if (status != 200) return new ProbeResult(true, false);
            InputStream in = conn.getInputStream();
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[2048];
            int n;
            while ((n = in.read(buf)) > 0 && out.size() < 4096) {
                if (remainingMillis(deadlineNanos) <= 0 || Thread.currentThread().isInterrupted()) {
                    return new ProbeResult(false, false);
                }
                out.write(buf, 0, n);
            }
            in.close();
            return new ProbeResult(true, out.toString("UTF-8").toLowerCase(Locale.ROOT).contains("namaste"));
        } catch (Exception exc) {
            return new ProbeResult(false, false);
        } finally {
            if (conn != null) conn.disconnect();
        }
    }

    private String offlinePage(String detail) {
        return errorPage("Namaste Buddha is unreachable",
                "Could not reach the ERP server. " + (detail == null ? "" : detail)
                        + " Turn on Wi-Fi (same network as the office PC) or mobile data, then tap Retry. "
                        + "The app reconnects automatically; no server address entry is needed.");
    }

    private String errorPage(String title, String message) {
        return "<!doctype html><html><head><meta name='viewport' content='width=device-width, initial-scale=1'>"
                + "<style>body{background:#0b0b0f;color:#f5f5f7;font-family:sans-serif;display:flex;flex-direction:column;justify-content:center;align-items:center;min-height:100vh;margin:0;text-align:center;padding:24px}"
                + "h1{color:#e11d48;font-size:22px;margin:0 0 12px}p{color:#a1a1aa;font-size:14px;line-height:1.5;max-width:380px}"
                + "button{width:100%;max-width:340px;margin-top:12px;background:#e11d48;color:#fff;border:0;border-radius:12px;padding:14px 28px;font-size:15px;font-weight:700}</style></head>"
                + "<body><h1>" + escapeHtml(title) + "</h1><p>" + escapeHtml(message) + "</p>"
                + "<button onclick=\"location.href='namaste://retry'\">Retry (Wi-Fi / data)</button>"
                + "<p>Automatic retries are limited to five attempts.</p></body></html>";
    }

    private static String escapeHtml(String value) {
        if (value == null) return "";
        return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                .replace("\"", "&quot;").replace("'", "&#39;");
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        if (requestCode == REQ_FILE_CHOOSER) {
            if (filePathCallback == null) {
                super.onActivityResult(requestCode, resultCode, data);
                return;
            }
            Uri[] results = null;
            if (resultCode == RESULT_OK && data != null) {
                android.content.ClipData clip = data.getClipData();
                if (clip != null && clip.getItemCount() > 0) {
                    results = new Uri[clip.getItemCount()];
                    for (int i = 0; i < clip.getItemCount(); i++) results[i] = clip.getItemAt(i).getUri();
                } else if (data.getData() != null) results = new Uri[]{data.getData()};
            }
            filePathCallback.onReceiveValue(results);
            filePathCallback = null;
            return;
        }
        super.onActivityResult(requestCode, resultCode, data);
    }

    @Override
    public void onBackPressed() {
        if (webView != null) {
            WebBackForwardList list = webView.copyBackForwardList();
            if (list != null && webView.canGoBack()) {
                webView.goBack();
                return;
            }
        }
        super.onBackPressed();
    }

    @Override
    protected void onStart() {
        super.onStart();
        scheduleNativeReplayForAppUse();
    }

    @Override
    protected void onResume() {
        super.onResume();
        scheduleNativeReplayForAppUse();
    }

    private void scheduleNativeReplayForAppUse() {
        if (nativeExecutor == null || nativeExecutor.isShutdown()) return;
        try {
            nativeExecutor.execute(new Runnable() {
                @Override public void run() { NativeErp.noteAppUse(MainActivity.this); }
            });
        } catch (RuntimeException ignored) { }
    }

    @Override
    protected void onDestroy() {
        retryHandler.removeCallbacksAndMessages(null);
        rejectPendingBridgeCalls("Native document closed");
        denyPendingPermission();
        ExecutorService executor = nativeExecutor;
        nativeExecutor = null;
        if (executor != null) executor.shutdown();
        if (webView != null) webView.destroy();
        super.onDestroy();
    }
}
