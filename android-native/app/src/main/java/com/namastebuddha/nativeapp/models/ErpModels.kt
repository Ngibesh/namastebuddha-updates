package com.namastebuddha.nativeapp.models

import org.json.JSONObject

sealed class ApiResult<out T> {
    data class Success<T>(val data: T) : ApiResult<T>()
    data class Cached<T>(val data: T) : ApiResult<T>()
    data class Queued(val message: String) : ApiResult<Nothing>()
    data class Error(val message: String) : ApiResult<Nothing>()
}

inline fun <T, R> ApiResult<T>.map(transform: (T) -> R): ApiResult<R> = when (this) {
    is ApiResult.Success -> ApiResult.Success(transform(data))
    is ApiResult.Cached -> ApiResult.Cached(transform(data))
    is ApiResult.Queued -> ApiResult.Queued(message)
    is ApiResult.Error -> ApiResult.Error(message)
}

fun ApiResult<*>.messageText(): String = when (this) {
    is ApiResult.Queued -> message
    is ApiResult.Error -> message
    else -> ""
}

data class ErpUser(
    val id: Int,
    val username: String,
    val fullName: String,
    val role: String,
    val permissions: Map<String, Boolean>,
    val mustChangePassword: Boolean = false,
    val blurDashboard: Boolean = false,
) {
    fun can(key: String): Boolean = role.equals("admin", ignoreCase = true) || permissions[key] == true

    companion object {
        fun fromJson(o: JSONObject): ErpUser {
            val perms = HashMap<String, Boolean>()
            val po = o.optJSONObject("permissions")
            po?.keys()?.forEach { key -> perms[key] = po.optBoolean(key, false) }
            return ErpUser(
                id = o.optInt("id", 0),
                username = o.optString("username", ""),
                fullName = o.optString("full_name", o.optString("name", "")),
                role = o.optString("role", ""),
                permissions = perms,
                mustChangePassword = o.optBoolean("must_change_password", false),
                blurDashboard = o.optBoolean("blur_dashboard", false),
            )
        }
    }
}

data class SessionSnapshot(
    val token: String,
    val origin: String,
    val user: ErpUser,
    val savedAt: Long = System.currentTimeMillis(),
    val passwordVerifier: String = "",
) {
    val fence: String get() = "$origin|${user.id}|${user.username}"
}

data class DashboardData(
    val todayRevenue: Double,
    val monthRevenue: Double,
    val activeStudents: Int,
    val outstandingFees: Double,
    val pendingSync: Int,
    val raw: JSONObject,
) {
    companion object {
        fun fromJson(o: JSONObject): DashboardData = DashboardData(
            todayRevenue = o.optDouble("today_revenue", 0.0),
            monthRevenue = o.optDouble("month_revenue", 0.0),
            activeStudents = o.optInt("active_students", 0),
            outstandingFees = o.optDouble("outstanding_fees", 0.0),
            pendingSync = o.optInt("pending_sync", 0),
            raw = o,
        )
    }
}

data class Student(
    val id: Int,
    val admissionNo: String,
    val name: String,
    val phone: String,
    val finalAmount: Double,
    val dueAmount: Double,
    val status: String,
) {
    companion object {
        fun fromJson(o: JSONObject): Student = Student(
            id = o.optInt("id", 0),
            admissionNo = o.optString("admission_no", ""),
            name = o.optString("name", ""),
            phone = o.optString("phone", ""),
            finalAmount = o.optDouble("final_amount", 0.0),
            dueAmount = o.optDouble("due_amount", o.optDouble("due", 0.0)),
            status = o.optString("status", ""),
        )
    }
}
