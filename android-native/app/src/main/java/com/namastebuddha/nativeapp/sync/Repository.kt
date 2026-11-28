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
                return@withContext ApiResult.Error("Saved details do not match.")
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
                    if (result.message.startsWith("Connection unavailable")) {
                        val unlocked = sessions.verifyOffline(username, password)
                        if (unlocked != null) {
                            current = unlocked
                            ApiResult.Success(unlocked)
                        } else {
                            ApiResult.Error("Saved details do not match.")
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

    private fun issuedBy(): String {
        val user = current?.user ?: return ""
        return user.fullName.ifBlank { user.username }
    }

    fun issuedByLabel(): String = issuedBy()

    suspend fun addStudentOffline(
        name: String,
        admissionNo: String,
        customBillNo: String,
        phone: String,
        packageName: String,
        amount: String,
        discount: String,
    ): ApiResult<String> = withContext(Dispatchers.IO) {
        if (current == null) return@withContext ApiResult.Error("No saved session")
        val body = JSONObject()
            .put("name", name.trim())
            .put("admission_no", admissionNo.trim())
            .put("custom_bill_no", customBillNo.trim())
            .put("phone", phone.trim())
            .put("package_name", packageName.trim())
            .put("admission_amount", amount.toDoubleOrNull() ?: 0.0)
            .put("discount_amount", discount.toDoubleOrNull() ?: 0.0)
            .put("status", "Active")
            .put("issued_by", issuedBy())
            .toString()
        api.mutate("POST", "/api/students", body)
    }

    suspend fun addIncome(
        studentId: String,
        packageName: String,
        amount: String,
        paid: String,
        discount: String,
        tax: String,
        method: String,
        customBillNo: String,
    ): ApiResult<String> = withContext(Dispatchers.IO) {
        if (current == null) return@withContext ApiResult.Error("No saved session")
        val amountValue = amount.toDoubleOrNull() ?: 0.0
        val paidValue = paid.toDoubleOrNull() ?: 0.0
        val body = JSONObject()
            .put("student_id", studentId.toIntOrNull() ?: 0)
            .put("package_name", packageName.trim())
            .put("amount", amountValue)
            .put("paid", paidValue)
            .put("advance_amount", paidValue)
            .put("discount", discount.toDoubleOrNull() ?: 0.0)
            .put("additional", tax.toDoubleOrNull() ?: 0.0)
            .put("method", method.trim())
            .put("custom_bill_no", customBillNo.trim())
            .put("issued_by", issuedBy())
            .toString()
        api.mutate("POST", "/api/billing", body)
    }

    suspend fun markAttendance(
        studentId: String,
        date: String,
        status: String,
        checkIn: String,
        checkOut: String,
    ): ApiResult<String> = withContext(Dispatchers.IO) {
        if (current == null) return@withContext ApiResult.Error("No saved session")
        val body = JSONObject()
            .put("student_id", studentId.toIntOrNull() ?: 0)
            .put("date", date.trim())
            .put("status", status.trim())
            .put("check_in", checkIn.trim())
            .put("check_out", checkOut.trim())
            .put("issued_by", issuedBy())
            .toString()
        api.mutate("POST", "/api/attendance", body)
    }

    suspend fun checkUpdate(): ApiResult<String> = withContext(Dispatchers.IO) {
        val origin = ServerDiscovery.resolve(appContext)
            ?: return@withContext ApiResult.Error("Offline — no update information")
        when (val result = api.publicGet(origin, "/update_manifest.json")) {
            is ApiResult.Success -> {
                val meta = JSONObject(result.data)
                val code = meta.optInt("version_code", 0)
                if (code > 52) {
                    val url = meta.optString("android_apk", "")
                    if (url.startsWith("https://")) ApiResult.Success(url)
                    else ApiResult.Error("Update link is not ready")
                } else {
                    ApiResult.Error("No update available")
                }
            }
            else -> ApiResult.Error("Connection unavailable")
        }
    }

    suspend fun syncNow(): Int = withContext(Dispatchers.IO) { api.syncOutbox() }
}
