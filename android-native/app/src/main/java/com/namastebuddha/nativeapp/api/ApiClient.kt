package com.namastebuddha.nativeapp.api

import com.namastebuddha.nativeapp.models.ApiResult
import com.namastebuddha.nativeapp.models.SessionSnapshot
import com.namastebuddha.nativeapp.storage.OfflineStore
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.util.UUID

private data class Raw(val code: Int, val body: String)

class ApiClient(
    private val sessionProvider: () -> SessionSnapshot?,
    private val offline: OfflineStore,
) {
    fun login(origin: String, username: String, password: String): ApiResult<String> {
        val body = JSONObject()
            .put("username", username)
            .put("password", password)
            .put("device_name", "Namaste Buddha Native Android")
            .toString()
        val r = raw(origin, "POST", "/api/auth/login", body, null, null)
        return when {
            r.success() -> ApiResult.Success(r.body)
            r.code == 0 -> ApiResult.Error("Waiting to connect")
            else -> ApiResult.Error("Sign-in details were not accepted")
        }
    }

    fun get(path: String): ApiResult<String> {
        val session = sessionProvider() ?: return ApiResult.Error("No saved session")
        val fence = session.fence
        val r = raw(session.origin, "GET", path, null, session.token, null)
        if (r.success()) {
            offline.putSnapshot(fence, path, r.body)
            return ApiResult.Success(r.body)
        }
        if (r.code == 0) {
            val cached = offline.snapshot(fence, path)
            if (cached != null) return ApiResult.Cached(cached.json)
            return ApiResult.Error("Offline — no saved details yet for this section")
        }
        val cached = offline.snapshot(fence, path)
        if (cached != null) return ApiResult.Cached(cached.json)
        return ApiResult.Error("Could not update this section (${r.code})")
    }

    fun publicGet(origin: String, path: String): ApiResult<String> {
        val r = raw(origin, "GET", path, null, null, null)
        if (r.success()) return ApiResult.Success(r.body)
        return ApiResult.Error("Waiting to connect")
    }

    fun mutate(method: String, path: String, body: String): ApiResult<String> {
        val session = sessionProvider() ?: return ApiResult.Error("No saved session")
        val fence = session.fence
        val key = UUID.randomUUID().toString()
        val r = raw(session.origin, method, path, body, session.token, key)
        if (r.success()) return ApiResult.Success(r.body)
        // Keep every unaccepted mutation durable. A 401/403 is a temporary
        // identity problem, not permission to discard user-entered data.
        offline.enqueue(fence, method, path, body, key)
        return ApiResult.Queued("Saved on this device; it will send automatically")
    }

    fun syncOutbox(): Int {
        val session = sessionProvider() ?: return 0
        var sent = 0
        for (q in offline.pending(session.fence)) {
            val r = raw(
                session.origin,
                q.method,
                q.path,
                q.body,
                session.token,
                q.idempotencyKey,
            )
            when {
                r.success() || r.code == 409 -> {
                    // 409 means the idempotency key already committed this write.
                    offline.ack(session.fence, q.id)
                    sent++
                }
                r.code == 401 || r.code == 403 -> {
                    // Identity is stale: keep the journal intact and stop this pass.
                    break
                }
                else -> {
                    // Network failure or validation conflict: stay queued for a
                    // later pass instead of silently losing entered records.
                    continue
                }
            }
        }
        return sent
    }

    private fun raw(
        origin: String,
        method: String,
        path: String,
        body: String?,
        token: String?,
        idempotencyKey: String?,
    ): Raw {
        var conn: HttpURLConnection? = null
        return try {
            val url = URL(origin.trimEnd('/') + path)
            conn = url.openConnection() as HttpURLConnection
            conn.requestMethod = method
            conn.connectTimeout = 4000
            conn.readTimeout = 9000
            conn.instanceFollowRedirects = false
            conn.setRequestProperty("Accept", "application/json")
            if (!token.isNullOrBlank()) conn.setRequestProperty("Authorization", "Bearer $token")
            if (!idempotencyKey.isNullOrBlank()) conn.setRequestProperty("Idempotency-Key", idempotencyKey)
            if (body != null) {
                val bytes = body.toByteArray(Charsets.UTF_8)
                conn.doOutput = true
                conn.setRequestProperty("Content-Type", "application/json")
                conn.setFixedLengthStreamingMode(bytes.size)
                conn.outputStream.use { it.write(bytes) }
            }
            val code = conn.responseCode
            val stream = if (code in 200..299) conn.inputStream else conn.errorStream
            val text = stream?.bufferedReader()?.use { it.readText() } ?: ""
            Raw(code, text)
        } catch (e: Exception) {
            Raw(0, e.message ?: "network error")
        } finally {
            conn?.disconnect()
        }
    }
}

private fun Raw.success(): Boolean = code in 200..299
