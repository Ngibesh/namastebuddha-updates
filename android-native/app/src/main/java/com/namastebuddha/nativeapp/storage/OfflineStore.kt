package com.namastebuddha.nativeapp.storage

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.UUID

data class OfflineSnapshot(val json: String, val updatedAt: Long)

data class QueuedMutation(
    val id: String,
    val method: String,
    val path: String,
    val body: String?,
    val idempotencyKey: String,
    val attempts: Int,
)

class OfflineStore(context: Context) {
    private val file = File(context.applicationContext.filesDir, "native_offline_v1.json")
    private val lock = Any()

    fun snapshot(fence: String, path: String): OfflineSnapshot? = synchronized(lock) {
        val state = readLocked()
        if (state.fence != fence) return null
        state.snapshots[path]
    }

    fun putSnapshot(fence: String, path: String, json: String) = synchronized(lock) {
        val state = readLocked()
        if (state.fence != fence) {
            state.fence = fence
            state.snapshots.clear()
            state.outbox.clear()
        }
        state.snapshots[path] = OfflineSnapshot(json, System.currentTimeMillis())
        writeLocked(state)
    }

    fun enqueue(fence: String, method: String, path: String, body: String?, idempotencyKey: String) =
        synchronized(lock) {
            val state = readLocked()
            if (state.fence != fence) {
                state.fence = fence
                state.snapshots.clear()
                state.outbox.clear()
            }
            state.outbox.add(
                QueuedMutation(
                    id = UUID.randomUUID().toString(),
                    method = method,
                    path = path,
                    body = body,
                    idempotencyKey = idempotencyKey,
                    attempts = 0,
                ),
            )
            writeLocked(state)
        }

    fun pending(fence: String): List<QueuedMutation> = synchronized(lock) {
        val state = readLocked()
        if (state.fence != fence) emptyList() else state.outbox.toList()
    }

    fun ack(fence: String, id: String) = synchronized(lock) {
        val state = readLocked()
        if (state.fence == fence && state.outbox.removeAll { it.id == id }) writeLocked(state)
    }

    fun clear(fence: String) = synchronized(lock) {
        val state = readLocked()
        if (state.fence == fence) {
            state.snapshots.clear()
            state.outbox.clear()
            writeLocked(state)
        }
    }

    private class State(
        var fence: String = "",
        val snapshots: MutableMap<String, OfflineSnapshot> = LinkedHashMap(),
        val outbox: MutableList<QueuedMutation> = ArrayList(),
    )

    private fun readLocked(): State {
        if (!file.exists()) return State()
        return try {
            val root = JSONObject(file.readText())
            val state = State(fence = root.optString("fence", ""))
            val snaps = root.optJSONObject("snapshots") ?: JSONObject()
            snaps.keys().forEach { key ->
                val o = snaps.getJSONObject(key)
                state.snapshots[key] = OfflineSnapshot(o.optString("json", ""), o.optLong("at", 0L))
            }
            val arr = root.optJSONArray("outbox") ?: JSONArray()
            for (i in 0 until arr.length()) {
                val o = arr.getJSONObject(i)
                state.outbox.add(
                    QueuedMutation(
                        id = o.optString("id", UUID.randomUUID().toString()),
                        method = o.optString("method", "POST"),
                        path = o.optString("path", ""),
                        body = o.optString("body", ""),
                        idempotencyKey = o.optString("key", UUID.randomUUID().toString()),
                        attempts = o.optInt("attempts", 0),
                    ),
                )
            }
            state
        } catch (_: Exception) {
            State()
        }
    }

    private fun writeLocked(state: State) {
        val root = JSONObject()
        root.put("fence", state.fence)
        val snaps = JSONObject()
        state.snapshots.forEach { (path, snap) ->
            snaps.put(path, JSONObject().put("json", snap.json).put("at", snap.updatedAt))
        }
        root.put("snapshots", snaps)
        val arr = JSONArray()
        state.outbox.forEach { q ->
            arr.put(
                JSONObject()
                    .put("id", q.id)
                    .put("method", q.method)
                    .put("path", q.path)
                    .put("body", q.body ?: "")
                    .put("key", q.idempotencyKey)
                    .put("attempts", q.attempts),
            )
        }
        root.put("outbox", arr)
        file.writeText(root.toString())
    }
}
