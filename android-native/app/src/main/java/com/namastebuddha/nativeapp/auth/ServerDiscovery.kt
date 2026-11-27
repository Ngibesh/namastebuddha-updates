package com.namastebuddha.nativeapp.auth

import android.content.Context
import com.namastebuddha.nativeapp.storage.SecureSessionStore
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

object ServerDiscovery {
    private val FEEDS = listOf(
        "https://ntfy.sh/nb-erp-c58a1d72f3/json?poll=1&since=12h",
        "https://ntfy.sh/nb-erp-b71d4e90a2/json?poll=1&since=12h",
    )

    fun normalize(raw: String?): String? {
        var s = raw?.trim().orEmpty()
        if (s.isEmpty()) return null
        while (s.endsWith("/")) s = s.dropLast(1)
        if (!s.startsWith("http://") && !s.startsWith("https://")) return null
        return s
    }

    fun probe(base: String): Boolean {
        val origin = normalize(base) ?: return false
        var conn: HttpURLConnection? = null
        return try {
            conn = URL("$origin/health").openConnection() as HttpURLConnection
            conn.requestMethod = "GET"
            conn.connectTimeout = 1800
            conn.readTimeout = 2500
            conn.setRequestProperty("Accept", "application/json")
            val code = conn.responseCode
            if (code != HttpURLConnection.HTTP_OK) return false
            val body = conn.inputStream.bufferedReader().use { it.readText() }
            body.contains("namaste-buddha", ignoreCase = true)
        } catch (_: Exception) {
            false
        } finally {
            conn?.disconnect()
        }
    }

    fun discover(context: Context): List<String> {
        val result = LinkedHashSet<String>()
        SecureSessionStore(context).load()?.origin?.let { normalize(it)?.let(result::add) }
        for (feed in FEEDS) {
            var conn: HttpURLConnection? = null
            try {
                conn = URL(feed).openConnection() as HttpURLConnection
                conn.requestMethod = "GET"
                conn.connectTimeout = 3000
                conn.readTimeout = 5000
                conn.setRequestProperty("Accept", "application/json")
                if (conn.responseCode != HttpURLConnection.HTTP_OK) continue
                val text = conn.inputStream.bufferedReader().use { it.readText() }
                text.lines().asReversed().forEach { line ->
                    if (line.isBlank()) return@forEach
                    try {
                        val message = JSONObject(line).optString("message", "")
                        normalize(message)?.let(result::add)
                    } catch (_: Exception) {
                    }
                }
            } catch (_: Exception) {
            } finally {
                conn?.disconnect()
            }
        }
        return result.toList()
    }

    fun resolve(context: Context): String? = discover(context).firstOrNull { probe(it) }
}
