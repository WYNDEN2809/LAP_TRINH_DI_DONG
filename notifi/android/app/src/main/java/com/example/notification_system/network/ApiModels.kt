package com.example.notification_system.network

import com.google.gson.annotations.SerializedName

data class RegisterDeviceRequest(
    @SerializedName("installation_id") val installationId: String,
    @SerializedName("fcm_token") val fcmToken: String,
)

data class DeviceResponse(
    @SerializedName("id") val id: String,
    @SerializedName("is_active") val isActive: Boolean,
    @SerializedName("updated_at") val updatedAt: String,
)

data class NotificationItemDto(
    @SerializedName("id") val id: String,
    @SerializedName("title") val title: String,
    @SerializedName("body") val body: String,
    @SerializedName("mode") val mode: String,
    @SerializedName("status") val status: String,
    @SerializedName("attempt_count") val attemptCount: Int,
    @SerializedName("next_retry_at") val nextRetryAt: String?,
    @SerializedName("error_code") val errorCode: String?,
    @SerializedName("error") val error: String?,
    @SerializedName("created_at") val createdAt: String,
    @SerializedName("updated_at") val updatedAt: String,
    @SerializedName("accepted_at") val acceptedAt: String?,
)

data class NotificationListResponse(
    @SerializedName("items") val items: List<NotificationItemDto>,
)

data class AttemptDto(
    @SerializedName("number") val number: Int,
    @SerializedName("started_at") val startedAt: String,
    @SerializedName("finished_at") val finishedAt: String?,
    @SerializedName("result") val result: String?,
    @SerializedName("error_source") val errorSource: String?,
    @SerializedName("error_message") val errorMessage: String?,
)

data class NotificationDetailDto(
    @SerializedName("id") val id: String,
    @SerializedName("title") val title: String,
    @SerializedName("body") val body: String,
    @SerializedName("mode") val mode: String,
    @SerializedName("status") val status: String,
    @SerializedName("attempt_count") val attemptCount: Int,
    @SerializedName("next_retry_at") val nextRetryAt: String?,
    @SerializedName("error_code") val errorCode: String?,
    @SerializedName("error") val error: String?,
    @SerializedName("created_at") val createdAt: String,
    @SerializedName("updated_at") val updatedAt: String,
    @SerializedName("accepted_at") val acceptedAt: String?,
    @SerializedName("attempts") val attempts: List<AttemptDto>,
)

data class DeleteNotificationResponse(
    @SerializedName("deleted") val deleted: Boolean,
    @SerializedName("id") val id: String,
)

data class DeleteAllNotificationsResponse(
    @SerializedName("deleted_count") val deletedCount: Int,
)

data class EventItemDto(
    @SerializedName("notification_id") val notificationId: String,
    @SerializedName("device_id") val deviceId: String,
    @SerializedName("event_type") val eventType: String,
    @SerializedName("occurred_at") val occurredAt: String,
    @SerializedName("dedup_key") val dedupKey: String,
    @SerializedName("reason") val reason: String? = null,
    @SerializedName("meta") val meta: Map<String, String>? = null,
)

data class EventBatchRequest(
    @SerializedName("events") val events: List<EventItemDto>,
)

data class EventRejectedDto(
    @SerializedName("index") val index: Int,
    @SerializedName("reason") val reason: String,
)

data class EventBatchResponse(
    @SerializedName("accepted") val accepted: Int,
    @SerializedName("duplicates") val duplicates: Int,
    @SerializedName("rejected") val rejected: List<EventRejectedDto> = emptyList(),
)
