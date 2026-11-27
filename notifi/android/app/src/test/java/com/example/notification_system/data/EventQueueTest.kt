package com.example.notification_system.data

import com.example.notification_system.network.EventItemDto
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File
import java.util.UUID

class EventQueueTest {

    @get:Rule
    val tempFolder = TemporaryFolder()

    private fun makeEvent(
        notificationId: String = UUID.randomUUID().toString(),
        deviceId: String = "device-1",
        eventType: String = EventTracker.EVENT_DELIVERED,
        dedupKey: String = UUID.randomUUID().toString(),
        reason: String? = null,
    ): EventItemDto = EventItemDto(
        notificationId = notificationId,
        deviceId = deviceId,
        eventType = eventType,
        occurredAt = "2026-11-23T10:00:00Z",
        dedupKey = dedupKey,
        reason = reason,
        meta = mapOf("channel_id" to "notifi_default"),
    )

    @Test
    fun enqueue_persistsAcrossReloadsAndDeduplicatesByTuple() {
        val file = File(tempFolder.root, "event_queue.json")
        val queue1 = EventQueue(file)

        val jobId = "11111111-1111-4111-8111-111111111111"
        assertTrue(queue1.enqueue(makeEvent(notificationId = jobId, eventType = "DELIVERED")))
        // Trùng (notificationId, deviceId, eventType) -> từ chối
        assertFalse(queue1.enqueue(makeEvent(notificationId = jobId, eventType = "DELIVERED")))
        // Khác eventType cho cùng notification -> chấp nhận
        assertTrue(queue1.enqueue(makeEvent(notificationId = jobId, eventType = "DISPLAYED")))
        assertTrue(queue1.enqueue(makeEvent(notificationId = jobId, eventType = "OPENED")))

        // Mở instance mới từ cùng file (mô phỏng app khởi động lại sau khi bị kill)
        val queue2 = EventQueue(file)
        assertEquals(3, queue2.size())
        assertEquals(
            listOf("DELIVERED", "DISPLAYED", "OPENED"),
            queue2.all().map { it.eventType },
        )
    }

    @Test
    fun peekBatch_capsAt50AndRemoveAdvancesQueue() {
        val file = File(tempFolder.root, "batch_queue.json")
        val queue = EventQueue(file)

        val insertedKeys = mutableListOf<String>()
        for (i in 1..120) {
            val key = "dedup-$i"
            insertedKeys.add(key)
            assertTrue(
                queue.enqueue(
                    makeEvent(
                        notificationId = "notif-$i",
                        eventType = "DELIVERED",
                        dedupKey = key,
                    ),
                ),
            )
        }
        assertEquals(120, queue.size())

        // Lô 1: tối đa 50 ngay cả khi truyền maxSize > 50
        val batch1 = queue.peekBatch(maxSize = 80)
        assertEquals(50, batch1.size)
        assertEquals("dedup-1", batch1.first().dedupKey)
        assertEquals("dedup-50", batch1.last().dedupKey)
        assertEquals(50, queue.removeByDedupKeys(batch1.map { it.dedupKey }.toSet()))
        assertEquals(70, queue.size())

        // Lô 2: 50 tiếp theo
        val batch2 = queue.peekBatch()
        assertEquals(50, batch2.size)
        assertEquals("dedup-51", batch2.first().dedupKey)
        assertEquals(50, queue.removeByDedupKeys(batch2.map { it.dedupKey }.toSet()))
        assertEquals(20, queue.size())

        // Lô 3: 20 còn lại
        val batch3 = queue.peekBatch()
        assertEquals(20, batch3.size)
        assertEquals("dedup-120", batch3.last().dedupKey)
        queue.removeByDedupKeys(batch3.map { it.dedupKey }.toSet())
        assertEquals(0, queue.size())

        // Kiểm tra lại từ disk sau khi xóa hết
        assertEquals(0, EventQueue(file).size())
    }
}
