package com.namastebuddha.app;

import android.content.Context;
import android.content.SharedPreferences;

import java.util.UUID;

/** Stable per-ERP-scope device identifier; only authenticated ciphertext is persisted. */
public final class RelayDeviceIdStore {
    private static final String PREFIX = "relay_device:";
    private final SharedPreferences prefs;

    public RelayDeviceIdStore(Context context) {
        prefs = context.getApplicationContext().getSharedPreferences("namaste_relay_device_v1", Context.MODE_PRIVATE);
    }

    public synchronized String deviceId(String scope) {
        if (scope == null || !scope.matches("v1:[0-9a-f]{64}")) throw new SecurityException("Invalid relay scope");
        String key = PREFIX + scope;
        String encrypted = prefs.getString(key, null);
        if (encrypted != null) {
            try {
                String value = MainActivity.AesGcmCodec.decrypt(encrypted,
                        MainActivity.NativeSecurity.keyForAlias(MainActivity.NativeSecurity.RELAY_DEVICE_KEY_ALIAS));
                UUID uuid = UUID.fromString(value);
                if (!uuid.toString().equals(value)) throw new SecurityException("Invalid relay device identifier");
                return value;
            } catch (Exception exc) {
                throw new SecurityException("Relay device identifier authentication failed", exc);
            }
        }
        String value = UUID.randomUUID().toString();
        try {
            String ciphertext = MainActivity.AesGcmCodec.encrypt(value,
                    MainActivity.NativeSecurity.keyForAlias(MainActivity.NativeSecurity.RELAY_DEVICE_KEY_ALIAS));
            if (!prefs.edit().putString(key, ciphertext).commit() || !ciphertext.equals(prefs.getString(key, null))) {
                throw new SecurityException("Relay device identifier write failed");
            }
        } catch (Exception exc) {
            throw new SecurityException("Relay device identifier write failed", exc);
        }
        return value;
    }
}
