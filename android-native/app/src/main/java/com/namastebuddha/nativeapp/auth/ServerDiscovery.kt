package com.namastebuddha.nativeapp.auth

import android.content.Context
import android.net.wifi.WifiManager
import com.namastebuddha.nativeapp.storage.SecureSessionStore
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.Callable
import java.util.concurrent.Executors
import java.util.concurrent.Future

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

    fun probe(base: String, quick: Boolean = false): Boolean {
        val origin = normalize(base) ?: return false
        var conn: HttpURLConnection? = null
        return try {
            conn = URL("$origin/health").openConnection() as HttpURLConnection
            conn.requestMethod = "GET"
            conn.connectTimeout = if (quick) 250 else 1800
            conn.readTimeout = if (quick) 400 else 2500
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

    private fun lanCandidates(context: Context): List<String> {
        val wifi = context.getSystemService(Context.WIFI_SERVICE) as? WifiManager ?: return emptyList()
        @Suppress("DEPRECATION")
        val address = wifi.connectionInfo.ipAddress
        if (address == 0) return emptyList()
        val a = address and 0xFF
        val b = (address shr 8) and 0xFF
        val c = (address shr 16) and 0xFF
        return (1..254).map { "http://$a.$b.$c.$it:8787" }
    }

    private fun reachableLanOrigins(context: Context): List<String> {
        val pool = Executors.newFixedThreadPool(16)
        try {
            val futures: Map<String, Future<Boolean>> = lanCandidates(context).associateWith { candidate ->
                pool.submit(Callable { probe(candidate, quick = true) })
            }
            return futures.filter { (_, future) ->
                try { future.get() } catch (_: Exception) { false }
            }.keys.toList()
        } finally {
            pool.shutdownNow()
        }
    }

    fun discover(context: Context): List<String> {
        val result = LinkedHashSet<String>()
        // Current-network candidates come first so a new Wi-Fi never depends on
        // a stale saved origin or an external announcement feed.
        reachableLanOrigins(context).forEach(result::add)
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
