package com.namastebuddha.app;

import android.content.Context;
import android.content.SharedPreferences;

import com.namastebuddha.app.core.NativeIdentity;
import com.namastebuddha.app.core.ServerBase;

import java.security.GeneralSecurityException;

/** Adapts the existing confirmed-origin and encrypted-token policy to the pure replay core. */
public final class NativeCredentialSupplier implements NativeErp.VerifiedCredentialSupplier {
    private static final String PREFS = "namaste_buddha";
    private static final String KEY_SERVER = "server_url";
    private final SharedPreferences prefs;

    public NativeCredentialSupplier(Context context) {
        if (context == null) throw new NullPointerException("context");
        prefs = context.getApplicationContext().getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    @Override public String verifiedUserId() {
        try {
            synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
                String origin = MainActivity.NativeSecurity.confirmedOrigin(prefs);
                if (origin == null) return null;
                String token = MainActivity.NativeSecurity.readTokenForOrigin(prefs, origin);
                return MainActivity.NativeSecurity.verifiedUserId(prefs, origin, token);
            }
        } catch (GeneralSecurityException | RuntimeException unavailable) { return null; }
    }

    @Override public NativeIdentity current() {
        try {
            synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
                String origin = MainActivity.NativeSecurity.confirmedOrigin(prefs);
                String saved = prefs.getString(KEY_SERVER, null);
                ServerBase base = ServerBase.parse(MainActivity.NativeSecurity.normalizeServerBase(saved));
                if (origin == null || !origin.equals(base.origin())) return null;
                String token = MainActivity.NativeSecurity.readTokenForOrigin(prefs, origin);
                if (token == null) return null;
                String scope = MainActivity.NativeSecurity.offlineScope(origin, token);
                return new NativeIdentity(scope, origin, base, token);
            }
        } catch (GeneralSecurityException | RuntimeException unavailable) {
            // Fail closed: no alternate origin, plaintext-token fallback, or credential logging.
            return null;
        }
    }
}
