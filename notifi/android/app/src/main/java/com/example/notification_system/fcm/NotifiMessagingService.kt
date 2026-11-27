package com.example.notification_system.fcm

import android.util.Log
import com.example.notification_system.BuildConfig
import com.example.notification_system.NotifiApplication
import com.example.notification_system.data.EventTracker
import com.google.firebase.messaging.FirebaseMessagingService
import com.google.firebase.messaging.RemoteMessage

class NotifiMessagingService : FirebaseMessagingService() {

    override fun onNewToken(token: String) {
        super.onNewToken(token)
        // TODO(M5-T62): xóa log token thô trước khi bàn giao cuối kỳ.
        if (BuildConfig.DEBUG) {
            Log.d(TAG, "onNewToken: $token")
        }
        (application as NotifiApplication).container.deviceRepository.handleNewTokenAsync(token)
    }

    override fun onMessageReceived(message: RemoteMessage) {
        super.onMessageReceived(message)
        val jobId = message.data["job_id"]?.takeIf { it.isNotBlank() }
        val channelId = message.data["channel_id"]?.takeIf { it.isNotBlank() }
            ?: NotificationHelper.CHANNEL_ID
        val title = message.data["title"] ?: message.notification?.title ?: "Notifi"
        val body = message.data["body"] ?: message.notification?.body ?: ""

        Log.i(
            TAG,
            "onMessageReceived: messageId=${message.messageId} jobId=$jobId channelId=$channelId title=$title",
        )

        // Ghi nhận DELIVERED xuống local queue ngay trong luồng nền trước khi hiển thị (US3).
        if (!jobId.isNullOrBlank()) {
            val container = (application as NotifiApplication).container
            container.eventTracker.trackSync(
                notificationId = jobId,
                eventType = EventTracker.EVENT_DELIVERED,
                meta = mapOf("channel_id" to channelId),
                immediate = false,
            )
        }

        // Chỉ dùng thông báo hệ thống tại một đường duy nhất để tránh trùng (spec §12.4).
        NotificationHelper.showNotification(
            context = this,
            jobId = jobId,
            title = title,
            body = body,
            channelId = channelId,
        )
    }

    companion object {
        private const val TAG = "NotifiFCM"
    }
}
