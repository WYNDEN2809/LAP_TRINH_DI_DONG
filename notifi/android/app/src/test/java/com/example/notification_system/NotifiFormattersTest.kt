package com.example.notification_system.ui

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Test
import java.util.TimeZone

class NotifiFormattersTest {
    private val tzUtcPlus7: TimeZone = TimeZone.getTimeZone("GMT+07:00")

    @Test
    fun formatListTime_handlesTodayYesterdayAndOlderInLocalTimezone() {
        val now = NotifiFormatters.parseUtcMillis("2026-11-17T08:00:00Z")!!

        // 2026-11-17T07:32:00Z == 14:32 GMT+7 (hôm nay)
        assertEquals(
            "14:32",
            NotifiFormatters.formatListTime("2026-11-17T07:32:00Z", now, tzUtcPlus7),
        )
        // 2026-11-16T20:00:00Z == 2026-11-17 03:00 GMT+7 (vẫn là hôm nay ở GMT+7)
        assertEquals(
            "03:00",
            NotifiFormatters.formatListTime("2026-11-16T20:00:00Z", now, tzUtcPlus7),
        )
        // 2026-11-16T10:00:00Z == 2026-11-16 17:00 GMT+7 (hôm qua)
        assertEquals(
            "Hôm qua",
            NotifiFormatters.formatListTime("2026-11-16T10:00:00Z", now, tzUtcPlus7),
        )
        // 2026-11-14T10:00:00Z == 14/11 GMT+7
        assertEquals(
            "14/11",
            NotifiFormatters.formatListTime("2026-11-14T10:00:00Z", now, tzUtcPlus7),
        )
    }

    @Test
    fun formatLocalHms_handlesFractionalSecondsAndTimezone() {
        val parsed = NotifiFormatters.parseUtcMillis("2026-11-17T07:31:25.456789Z")
        assertNotNull(parsed)
        assertEquals(
            "14:31:25",
            NotifiFormatters.formatLocalHms("2026-11-17T07:31:25.456789Z", tzUtcPlus7),
        )
    }

    @Test
    fun labelsAndErrorDictionaryMatchSpec() {
        assertEquals("Kịch bản: lỗi 2 lần đầu", NotifiFormatters.modeLabel("FAIL_FIRST_TWO"))
        assertEquals("Giả lập (MOCK)", NotifiFormatters.errorSourceLabel("MOCK"))
        assertEquals(
            "Thử lại quá số lần cho phép (3 lần)",
            NotifiFormatters.errorCodeMessage("RETRIES_EXHAUSTED"),
        )
        assertEquals("a41f…09c2", NotifiFormatters.shortId("a41f0000-0000-4000-8000-0000000009c2"))
    }
}
