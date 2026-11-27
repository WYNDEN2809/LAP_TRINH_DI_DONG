package com.example.notification_system.data

import android.content.Context
import android.util.Log
import com.example.notification_system.network.EventItemDto
import com.google.gson.Gson
import com.google.gson.reflect.TypeToken
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.TimeZone
import java.util.UUID

/**
 * Hàng đợi sự kiện cục bộ lưu bền xuống file JSON (atomic write) để không mất event
 * khi app bị kill sau khi nhận FCM nền, đồng thời khử trùng theo (notificationId, deviceId, eventType).
 */
class EventQueue(
    private val file: File,
    private val maxQueueSize: Int = DEFAULT_MAX_QUEUE_SIZE,
) {
    private val lock = Any()
    private val gson = Gson()
    private val listType = object : TypeToken<List<EventItemDto>>() {}.type

    fun enqueue(event: EventItemDto): Boolean = synchronized(lock) {
        val current = readLocked().toMutableList()
        val duplicate = current.any {
            it.notificationId == event.notificationId &&
                it.deviceId == event.deviceId &&
                it.eventType == event.eventType
        }
        if (duplicate) {
            return@synchronized false
        }
        current.add(event)
        while (current.size > maxQueueSize) {
            current.removeAt(0)
        }
        writeLocked(current)
        true
    }

    fun peekBatch(maxSize: Int = MAX_BATCH_SIZE): List<EventItemDto> = synchronized(lock) {
        val limit = maxSize.coerceIn(1, MAX_BATCH_SIZE)
        readLocked().take(limit)
    }

    fun removeByDedupKeys(dedupKeys: Set<String>): Int = synchronized(lock) {
        if (dedupKeys.isEmpty()) return@synchronized 0
        val current = readLocked()
        val remaining = current.filterNot { it.dedupKey in dedupKeys }
        val removed = current.size - remaining.size
        if (removed > 0) {
            writeLocked(remaining)
        }
        removed
    }

    fun size(): Int = synchronized(lock) { readLocked().size }

    fun all(): List<EventItemDto> = synchronized(lock) { readLocked() }

    private fun readLocked(): List<EventItemDto> {
        if (!file.exists()) return emptyList()
        return try {
            val raw = file.readText(Charsets.UTF_8).trim()
            if (raw.isEmpty()) return emptyList()
            gson.fromJson<List<EventItemDto>>(raw, listType) ?: emptyList()
        } catch (_: Exception) {
            emptyList()
        }
    }

    private fun writeLocked(events: List<EventItemDto>) {
        file.parentFile?.mkdirs()
        val json = gson.toJson(events)
        val tmp = File(file.parentFile, "${file.name}.tmp")
        tmp.writeText(json, Charsets.UTF_8)
        if (!tmp.renameTo(file)) {
            file.writeText(json, Charsets.UTF_8)
            tmp.delete()
        }
    }

    companion object {
        const val MAX_BATCH_SIZE = 50
        const val DEFAULT_MAX_QUEUE_SIZE = 500

        fun create(context: Context): EventQueue {
            return EventQueue(File(context.filesDir, "notifi_event_queue.json"))
        }
    }
}

class EventTracker(
    private val context: Context,
    private val prefs: DevicePrefs,
    val queue: EventQueue,
) {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    fun trackSync(
        notificationId: String,
        eventType: String,
        reason: String? = null,
        meta: Map<String, String>? = null,
        immediate: Boolean = false,
    ) {
        val cleanNotificationId = notificationId.trim()
        if (cleanNotificationId.isEmpty()) return

        val deviceId = try {
            runBlocking(Dispatchers.IO) { prefs.getDeviceId() }
        } catch (e: Exception) {
            Log.w(TAG, "Không đọc được device_id để ghi event $eventType: ${e.message}")
            null
        }
        if (deviceId.isNullOrBlank()) {
            Log.w(TAG, "Bỏ qua event $eventType cho job=$cleanNotificationId vì chưa có device_id")
            return
        }

        val item = EventItemDto(
            notificationId = cleanNotificationId,
            deviceId = deviceId,
            eventType = eventType,
            occurredAt = nowUtcIso(),
            dedupKey = UUID.randomUUID().toString(),
            reason = reason,
            meta = meta?.takeIf { it.isNotEmpty() },
        )
        val added = queue.enqueue(item)
        if (added || immediate) {
            EventUploadWorker.schedule(context, immediate = immediate)
        }
        Log.i(
            TAG,
            "Queued event type=$eventType job=$cleanNotificationId added=$added immediate=$immediate queueSize=${queue.size()}",
        )
    }

    fun trackAsync(
        notificationId: String,
        eventType: String,
        reason: String? = null,
        meta: Map<String, String>? = null,
        immediate: Boolean = false,
    ) {
        scope.launch {
            trackSync(
                notificationId = notificationId,
                eventType = eventType,
                reason = reason,
                meta = meta,
                immediate = immediate,
            )
        }
    }

    companion object {
        private const val TAG = "NotifiEventTracker"

        const val EVENT_DELIVERED = "DELIVERED"
        const val EVENT_DISPLAYED = "DISPLAYED"
        const val EVENT_DISPLAY_BLOCKED = "DISPLAY_BLOCKED"
        const val EVENT_OPENED = "OPENED"
        const val EVENT_DISMISSED = "DISMISSED"

        fun nowUtcIso(): String {
            val formatter = SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss'Z'", Locale.US)
            formatter.timeZone = TimeZone.getTimeZone("UTC")
            return formatter.format(Date())
        }
    }
}
