package com.namastebuddha.nativeapp.storage

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import com.namastebuddha.nativeapp.models.ErpUser
import com.namastebuddha.nativeapp.models.SessionSnapshot
import org.json.JSONObject
import java.security.KeyPairGenerator
import java.security.KeyStore
import javax.crypto.Cipher

class SecureSessionStore(context: Context) {
    private val appContext = context.applicationContext
    private val prefs = appContext.getSharedPreferences("nb_native_session", Context.MODE_PRIVATE)

    private fun keyEntry(): KeyStore.PrivateKeyEntry {
        val ks = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        if (!ks.containsAlias(ALIAS)) {
            val spec = KeyGenParameterSpec.Builder(
                ALIAS,
                KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT,
            )
                .setBlockModes(KeyProperties.BLOCK_MODE_ECB)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_RSA_OAEP)
                .setDigests(KeyProperties.DIGEST_SHA256, KeyProperties.DIGEST_SHA1)
                .build()
            KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_RSA, "AndroidKeyStore").apply {
                initialize(spec)
                generateKeyPair()
            }
        }
        return ks.getEntry(ALIAS, null) as KeyStore.PrivateKeyEntry
    }

    private fun encrypt(plain: String): String {
        val cipher = Cipher.getInstance("RSA/ECB/OAEPWithSHA-256AndMGF1Padding")
        cipher.init(Cipher.ENCRYPT_MODE, keyEntry().certificate.publicKey)
        return Base64.encodeToString(cipher.doFinal(plain.toByteArray(Charsets.UTF_8)), Base64.NO_WRAP)
    }

    private fun decrypt(encoded: String): String {
        val cipher = Cipher.getInstance("RSA/ECB/OAEPWithSHA-256AndMGF1Padding")
        cipher.init(Cipher.DECRYPT_MODE, keyEntry().privateKey)
        return String(cipher.doFinal(Base64.decode(encoded, Base64.NO_WRAP)), Charsets.UTF_8)
    }

    private fun userJson(user: ErpUser): String {
        val o = JSONObject()
        o.put("id", user.id)
        o.put("username", user.username)
        o.put("full_name", user.fullName)
        o.put("role", user.role)
        o.put("must_change_password", user.mustChangePassword)
        o.put("blur_dashboard", user.blurDashboard)
        val p = JSONObject()
        user.permissions.forEach { (k, v) -> p.put(k, v) }
        o.put("permissions", p)
        return o.toString()
    }

    fun save(session: SessionSnapshot) {
        val verifier = session.passwordVerifier.ifBlank {
            try {
                prefs.getString(KEY_VERIFIER, null)?.let { decrypt(it) }.orEmpty()
            } catch (_: Exception) {
                ""
            }
        }
        val editor = prefs.edit()
            .putString(KEY_TOKEN, encrypt(session.token))
            .putString(KEY_ORIGIN, session.origin)
            .putString(KEY_USER, userJson(session.user))
            .putLong(KEY_SAVED_AT, session.savedAt)
        if (verifier.isNotBlank()) {
            editor.putString(KEY_VERIFIER, encrypt(verifier))
        }
        editor.apply()
    }

    fun load(): SessionSnapshot? {
        val encoded = prefs.getString(KEY_TOKEN, null) ?: return null
        val origin = prefs.getString(KEY_ORIGIN, null) ?: return null
        val userRaw = prefs.getString(KEY_USER, null) ?: return null
        val verifier = try {
            prefs.getString(KEY_VERIFIER, null)?.let { decrypt(it) }.orEmpty()
        } catch (_: Exception) {
            ""
        }
        return try {
            SessionSnapshot(
                token = decrypt(encoded),
                origin = origin,
                user = ErpUser.fromJson(JSONObject(userRaw)),
                savedAt = prefs.getLong(KEY_SAVED_AT, System.currentTimeMillis()),
                passwordVerifier = verifier,
            )
        } catch (_: Exception) {
            null
        }
    }

    /**
     * Unlock a previously authenticated device only when the saved username and
     * password verifier match. This path is used exclusively when server
     * discovery fails; it never accepts credentials rejected by a reachable server.
     */
    fun verifyOffline(username: String, password: String): SessionSnapshot? {
        val session = load() ?: return null
        if (!session.user.username.equals(username.trim(), ignoreCase = true)) return null
        if (session.passwordVerifier.isBlank()) return null
        if (!PasswordVerifier.verify(session.passwordVerifier, password)) return null
        return session
    }

    fun clear() {
        prefs.edit().clear().apply()
    }

    private companion object {
        const val ALIAS = "nb_native_session_rsa_v1"
        const val KEY_TOKEN = "token_enc"
        const val KEY_ORIGIN = "origin"
        const val KEY_USER = "user"
        const val KEY_VERIFIER = "password_verifier_enc"
        const val KEY_SAVED_AT = "saved_at"
    }
}
