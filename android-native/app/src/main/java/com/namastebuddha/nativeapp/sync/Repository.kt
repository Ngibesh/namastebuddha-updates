package com.namastebuddha.nativeapp.sync

import android.content.Context
import com.namastebuddha.nativeapp.api.ApiClient
import com.namastebuddha.nativeapp.auth.ServerDiscovery
import com.namastebuddha.nativeapp.models.ApiResult
import com.namastebuddha.nativeapp.models.DashboardData
import com.namastebuddha.nativeapp.models.SessionSnapshot
import com.namastebuddha.nativeapp.models.Student
import com.namastebuddha.nativeapp.models.map
import com.namastebuddha.nativeapp.storage.OfflineStore
import com.namastebuddha.nativeapp.storage.PasswordVerifier
import com.namastebuddha.nativeapp.storage.SecureSessionStore
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject

class Repository(context: Context) {
    private val appContext = context.applicationContext
    private val sessions = SecureSessionStore(appContext)
    private val offline = OfflineStore(appContext)
    private val api = ApiClient(sessionProvider = { current }, offline = offline)
    private var current: SessionSnapshot? = sessions.load()

    fun session(): SessionSnapshot? = current

    fun pendingCount(): Int {
        val s = current ?: return 0
        return offline.pending(s.fence).size
    }

    suspend fun login(username: String, password: String): ApiResult<SessionSnapshot> =
        withContext(Dispatchers.IO) {
            val origin = ServerDiscovery.resolve(appContext)
            if (origin == null) {
                val unlocked = sessions.verifyOffline(username, password)
                if (unlocked != null) {
                    current = unlocked
                    return@withContext ApiResult.Success(unlocked)
                }
                return@withContext ApiResult.Error("No ERP server found. Saved offline credentials do not match.")
            }
            when (val result = api.login(origin, username, password)) {
                is ApiResult.Success -> {
                    val json = JSONObject(result.data)
                    if (json.has("detail") && !json.has("access_token")) {
                        ApiResult.Error(json.optString("detail", "Login failed"))
                    } else {
                        val token = json.optString("access_token", "")
                        if (token.isBlank()) {
                            ApiResult.Error("Login response did not contain a token")
                        } else {
                            val user = com.namastebuddha.nativeapp.models.ErpUser.fromJson(
                                json.optJSONObject("user") ?: JSONObject(),
                            )
                            val session = SessionSnapshot(
                                token = token,
                                origin = origin,
                                user = user,
                                passwordVerifier = PasswordVerifier.create(password),
                            )
                            current = session
                            sessions.save(session)
                            ApiResult.Success(session)
                        }
                    }
                }
                is ApiResult.Error -> {
                    if (result.message.startsWith("Network unreachable")) {
                        val unlocked = sessions.verifyOffline(username, password)
                        if (unlocked != null) {
                            current = unlocked
                            ApiResult.Success(unlocked)
                        } else {
                            ApiResult.Error("No ERP server reachable. Saved offline credentials do not match.")
                        }
                    } else {
                        ApiResult.Error(result.message)
                    }
                }
                is ApiResult.Queued -> ApiResult.Error(result.message)
                is ApiResult.Cached -> ApiResult.Error("Unexpected cached login response")
            }
        }

    fun logout() {
        current?.let { offline.clear(it.fence) }
        current = null
        sessions.clear()
    }

    suspend fun dashboard(): ApiResult<DashboardData> = withContext(Dispatchers.IO) {
        if (current == null) return@withContext ApiResult.Error("No session")
        api.get("/api/dashboard").map { DashboardData.fromJson(JSONObject(it)) }
    }

    suspend fun students(): ApiResult<List<Student>> = withContext(Dispatchers.IO) {
        if (current == null) return@withContext ApiResult.Error("No session")
        api.get("/api/students?limit=500").map { raw ->
            val root = JSONObject(raw)
            val array: JSONArray = root.optJSONArray("students") ?: JSONArray()
            (0 until array.length()).map { Student.fromJson(array.getJSONObject(it)) }
        }
    }

    suspend fun syncNow(): Int = withContext(Dispatchers.IO) { api.syncOutbox() }
}
