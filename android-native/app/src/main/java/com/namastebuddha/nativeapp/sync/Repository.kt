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

/** A package as advertised by the app's own data, including its current fee. */
data class BillingPackage(val name: String, val fee: Double)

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

    /** Live package names and fees, served from the same cached API data as the rest of the app. */
    suspend fun packages(): ApiResult<List<BillingPackage>> = withContext(Dispatchers.IO) {
        if (current == null) return@withContext ApiResult.Error("No session")
        api.get("/api/courses").map { raw ->
            val array = JSONObject(raw).optJSONArray("courses") ?: JSONArray()
            (0 until array.length()).mapNotNull { index ->
                val item = array.getJSONObject(index)
                val selectable = item.optBoolean("selectable", item.optInt("active", 0) == 1)
                val name = item.optString("name", "").trim()
                if (!selectable || name.isBlank()) null
                else BillingPackage(name, maxOf(0.0, item.optDouble("fee", 0.0)))
            }.distinctBy { it.name }
        }
    }

    /** Saved-but-not-yet-sent entries, so locally entered details stay visible in every section. */
    suspend fun localEntries(): List<JSONObject> = withContext(Dispatchers.IO) {
        val session = current ?: return@withContext emptyList()
        val sections = setOf("/api/students", "/api/billing", "/api/attendance")
        offline.pending(session.fence).mapNotNull { queued ->
            if (queued.path !in sections || queued.body.isNullOrBlank()) return@mapNotNull null
            try {
                JSONObject(queued.body)
            } catch (_: Exception) {
                null
            }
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
        address: String,
        admissionDate: String,
        admissionTime: String,
        packageName: String,
        amount: String,
        paid: String,
        discount: String,
        tax: String,
        method: String,
    ): ApiResult<String> = withContext(Dispatchers.IO) {
        if (current == null) return@withContext ApiResult.Error("No saved session")
        val amountValue = maxOf(0.0, amount.toDoubleOrNull() ?: 0.0)
        val paidValue = maxOf(0.0, paid.toDoubleOrNull() ?: 0.0)
        val discountValue = maxOf(0.0, discount.toDoubleOrNull() ?: 0.0)
        val taxValue = maxOf(0.0, tax.toDoubleOrNull() ?: 0.0)
        val body = JSONObject()
            .put("name", name.trim())
            .put("admission_no", admissionNo.trim())
            .put("custom_bill_no", customBillNo.trim())
            .put("phone", phone.trim())
            .put("address", address.trim())
            .put("admission_date", admissionDate.trim())
            .put("admission_time", admissionTime.trim())
            .put("time", admissionTime.trim())
            .put("package_name", packageName.trim())
            .put("admission_amount", amountValue)
            .put("discount_amount", discountValue)
            .put("final_amount", maxOf(0.0, amountValue + taxValue - discountValue))
            .put("advance_amount", paidValue)
            .put("method", method.trim())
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
            ?: return@withContext ApiResult.Error("Update information not available")
        when (val result = api.publicGet(origin, "/update_manifest.json")) {
            is ApiResult.Success -> {
                val meta = JSONObject(result.data)
                val candidate = meta.optInt("version_code", 0)
                val installed = try {
                    @Suppress("DEPRECATION")
                    appContext.packageManager.getPackageInfo(appContext.packageName, 0).versionCode
                } catch (_: Exception) {
                    0
                }
                if (candidate <= installed) {
                    return@withContext ApiResult.Error("No update available")
                }
                val url = meta.optString("apk_permanent_url", "")
                    .ifBlank { meta.optString("android_apk", "") }
                val sha = meta.optString("apk_sha256", "")
                val bytes = meta.optLong("apk_bytes", 0L)
                if (!url.startsWith("https://") || sha.length != 64 || bytes <= 0L) {
                    ApiResult.Error("Update link is not ready")
                } else {
                    ApiResult.Success(url)
                }
            }
            else -> ApiResult.Error("Update information not available")
        }
    }

    suspend fun syncNow(): Int = withContext(Dispatchers.IO) { api.syncOutbox() }
}
