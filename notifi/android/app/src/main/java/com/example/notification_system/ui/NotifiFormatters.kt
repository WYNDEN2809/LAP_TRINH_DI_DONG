package com.example.notification_system.ui

import java.text.SimpleDateFormat
import java.util.Calendar
import java.util.Date
import java.util.Locale
import java.util.TimeZone

object NotifiFormatters {
    private val UTC_TZ: TimeZone = TimeZone.getTimeZone("UTC")

    fun parseUtcMillis(isoUtc: String?): Long? {
        if (isoUtc.isNullOrBlank()) return null
        val normalized = normalizeIsoUtc(isoUtc.trim())
        val patterns = listOf(
            "yyyy-MM-dd'T'HH:mm:ss'Z'",
            "yyyy-MM-dd'T'HH:mm:ss.SSS'Z'",
        )
        for (pattern in patterns) {
            try {
                val parser = SimpleDateFormat(pattern, Locale.US).apply {
                    timeZone = UTC_TZ
                    isLenient = false
                }
                val parsed = parser.parse(normalized)
                if (parsed != null) return parsed.time
            } catch (_: Exception) {
                // Thử định dạng tiếp theo.
            }
        }
        return null
    }

    private fun normalizeIsoUtc(raw: String): String {
        val zNormalized = if (raw.endsWith("+00:00")) {
            raw.removeSuffix("+00:00") + "Z"
        } else {
            raw
        }
        val dotIdx = zNormalized.indexOf('.')
        if (dotIdx < 0 || !zNormalized.endsWith("Z")) return zNormalized
        val frac = zNormalized.substring(dotIdx + 1, zNormalized.length - 1)
        val millis = frac.padEnd(3, '0').take(3)
        return zNormalized.substring(0, dotIdx + 1) + millis + "Z"
    }

    fun formatListTime(
        isoUtc: String?,
        nowMillis: Long = System.currentTimeMillis(),
        timeZone: TimeZone = TimeZone.getDefault(),
    ): String {
        val millis = parseUtcMillis(isoUtc) ?: return ""
        val target = Calendar.getInstance(timeZone).apply { timeInMillis = millis }
        val today = Calendar.getInstance(timeZone).apply { timeInMillis = nowMillis }
        val yesterday = Calendar.getInstance(timeZone).apply {
            timeInMillis = nowMillis
            add(Calendar.DAY_OF_YEAR, -1)
        }

        return when {
            isSameDay(target, today) -> formatPattern(millis, "HH:mm", timeZone)
            isSameDay(target, yesterday) -> "Hôm qua"
            else -> formatPattern(millis, "dd/MM", timeZone)
        }
    }

    fun formatDetailHeaderTime(
        isoUtc: String?,
        nowMillis: Long = System.currentTimeMillis(),
        timeZone: TimeZone = TimeZone.getDefault(),
    ): String {
        val millis = parseUtcMillis(isoUtc) ?: return ""
        val target = Calendar.getInstance(timeZone).apply { timeInMillis = millis }
        val today = Calendar.getInstance(timeZone).apply { timeInMillis = nowMillis }
        val yesterday = Calendar.getInstance(timeZone).apply {
            timeInMillis = nowMillis
            add(Calendar.DAY_OF_YEAR, -1)
        }

        return when {
            isSameDay(target, today) -> formatPattern(millis, "HH:mm", timeZone)
            isSameDay(target, yesterday) -> "Hôm qua ${formatPattern(millis, "HH:mm", timeZone)}"
            else -> formatPattern(millis, "dd/MM HH:mm", timeZone)
        }
    }

    fun formatLocalHms(
        isoUtc: String?,
        timeZone: TimeZone = TimeZone.getDefault(),
    ): String {
        val millis = parseUtcMillis(isoUtc) ?: return ""
        return formatPattern(millis, "HH:mm:ss", timeZone)
    }

    private fun isSameDay(a: Calendar, b: Calendar): Boolean {
        return a.get(Calendar.YEAR) == b.get(Calendar.YEAR) &&
            a.get(Calendar.DAY_OF_YEAR) == b.get(Calendar.DAY_OF_YEAR)
    }

    private fun formatPattern(millis: Long, pattern: String, timeZone: TimeZone): String {
        val fmt = SimpleDateFormat(pattern, Locale.forLanguageTag("vi-VN")).apply {
            this.timeZone = timeZone
        }
        return fmt.format(Date(millis))
    }

    fun modeLabel(mode: String): String = when (mode) {
        "NORMAL" -> "Kịch bản: bình thường"
        "FAIL_FIRST_TWO" -> "Kịch bản: lỗi 2 lần đầu"
        "ALWAYS_FAIL" -> "Kịch bản: lỗi liên tục"
        else -> "Kịch bản: $mode"
    }

    fun errorSourceLabel(source: String?): String = when (source) {
        "MOCK" -> "Giả lập (MOCK)"
        "FCM" -> "FCM"
        "INTERNAL" -> "Nội bộ (INTERNAL)"
        "DEVICE" -> "Thiết bị (DEVICE)"
        null -> ""
        else -> source
    }

    fun errorCodeMessage(errorCode: String?): String = when (errorCode) {
        "RETRIES_EXHAUSTED" -> "Thử lại quá số lần cho phép (3 lần)"
        "PERMANENT_ERROR" -> "Lỗi vĩnh viễn từ FCM — không thử lại"
        "RATE_LIMITED" -> "FCM yêu cầu chờ lâu hơn — đã dừng, không thử lại tự động"
        "UNRECOGNIZED_ERROR" -> "Lỗi chưa nhận diện được — không thử lại"
        "ENQUEUE_FAILED" -> "Không đưa được vào hàng đợi"
        "JOB_LOST" -> "Mất công việc trong hàng đợi khi phục hồi sự cố"
        null -> "Không có mã lỗi"
        else -> "Lỗi gửi thông báo ($errorCode)"
    }

    fun shortId(uuid: String?): String {
        if (uuid.isNullOrBlank()) return "—"
        if (uuid.length <= 12) return uuid
        return "${uuid.take(4)}…${uuid.takeLast(4)}"
    }
}
