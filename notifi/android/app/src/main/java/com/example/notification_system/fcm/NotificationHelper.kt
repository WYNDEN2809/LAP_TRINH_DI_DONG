package com.example.notification_system.fcm

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import com.example.notification_system.MainActivity
import com.example.notification_system.NotifiApplication
import com.example.notification_system.R
import com.example.notification_system.data.EventTracker

object NotificationHelper {
    private const val TAG = "NotifiNotification"
    const val CHANNEL_ID = "notifi_default"
    const val CHANNEL_SYSTEM = "system"
    const val CHANNEL_NAME = "Thông báo Notifi"
    const val EXTRA_JOB_ID = "EXTRA_JOB_ID"
    const val EXTRA_CHANNEL_ID = "EXTRA_CHANNEL_ID"

    fun ensureNotificationChannel(context: Context, channelId: String = CHANNEL_ID) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val manager = context.getSystemService(NotificationManager::class.java) ?: return
            val targetChannelId = channelId.takeIf { it.isNotBlank() } ?: CHANNEL_ID
            if (manager.getNotificationChannel(targetChannelId) == null) {
                val displayName = when (targetChannelId) {
                    CHANNEL_ID -> CHANNEL_NAME
                    CHANNEL_SYSTEM -> "Thông báo hệ thống"
                    else -> "Notifi ($targetChannelId)"
                }
                val channel = NotificationChannel(
                    targetChannelId,
                    displayName,
                    NotificationManager.IMPORTANCE_HIGH,
                ).apply {
                    description = "Kênh thông báo Notifi ($targetChannelId)"
                }
                manager.createNotificationChannel(channel)
            }
        }
    }

    fun hasNotificationPermission(context: Context): Boolean {
        val grantedOnTiramisu = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            ContextCompat.checkSelfPermission(
                context,
                Manifest.permission.POST_NOTIFICATIONS,
            ) == PackageManager.PERMISSION_GRANTED
        } else {
            true
        }
        return grantedOnTiramisu && NotificationManagerCompat.from(context).areNotificationsEnabled()
    }

    fun isChannelEnabled(context: Context, channelId: String): Boolean {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return true
        val manager = context.getSystemService(NotificationManager::class.java) ?: return true
        val channel = manager.getNotificationChannel(channelId) ?: return true
        return channel.importance != NotificationManager.IMPORTANCE_NONE
    }

    fun showNotification(
        context: Context,
        jobId: String?,
        title: String,
        body: String,
        channelId: String? = null,
    ) {
        val effectiveChannelId = channelId?.takeIf { it.isNotBlank() } ?: CHANNEL_ID
        ensureNotificationChannel(context, effectiveChannelId)

        val tracker = (context.applicationContext as? NotifiApplication)?.container?.eventTracker

        if (!hasNotificationPermission(context)) {
            Log.w(TAG, "Thiếu quyền POST_NOTIFICATIONS — bỏ qua hiển thị push job_id=$jobId")
            if (!jobId.isNullOrBlank()) {
                tracker?.trackSync(
                    notificationId = jobId,
                    eventType = EventTracker.EVENT_DISPLAY_BLOCKED,
                    reason = "PERMISSION_DENIED",
                    meta = mapOf("channel_id" to effectiveChannelId),
                    immediate = false,
                )
            }
            return
        }

        if (!isChannelEnabled(context, effectiveChannelId)) {
            Log.w(TAG, "Kênh thông báo bị tắt ($effectiveChannelId) — bỏ qua hiển thị push job_id=$jobId")
            if (!jobId.isNullOrBlank()) {
                tracker?.trackSync(
                    notificationId = jobId,
                    eventType = EventTracker.EVENT_DISPLAY_BLOCKED,
                    reason = "CHANNEL_BLOCKED",
                    meta = mapOf("channel_id" to effectiveChannelId),
                    immediate = false,
                )
            }
            return
        }

        val stableTag = jobId?.takeIf { it.isNotBlank() }
            ?: "notifi_fallback_${System.currentTimeMillis()}"
        val notificationId = stableTag.hashCode()

        val intent = Intent(context, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
            if (!jobId.isNullOrBlank()) {
                putExtra(EXTRA_JOB_ID, jobId)
            }
        }

        val pendingIntent = PendingIntent.getActivity(
            context,
            notificationId,
            intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )

        val builder = NotificationCompat.Builder(context, effectiveChannelId)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(title)
            .setContentText(body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(body))
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setAutoCancel(true)
            .setContentIntent(pendingIntent)

        if (!jobId.isNullOrBlank()) {
            val dismissIntent = Intent(context, NotificationDismissReceiver::class.java).apply {
                action = NotificationDismissReceiver.ACTION_NOTIFICATION_DISMISSED
                putExtra(EXTRA_JOB_ID, jobId)
                putExtra(EXTRA_CHANNEL_ID, effectiveChannelId)
            }
            val deletePendingIntent = PendingIntent.getBroadcast(
                context,
                notificationId xor 0x5A5A,
                dismissIntent,
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
            )
            builder.setDeleteIntent(deletePendingIntent)
        }

        val manager = context.getSystemService(NotificationManager::class.java) ?: return
        manager.notify(stableTag, notificationId, builder.build())
        Log.i(TAG, "Displayed system notification tag=$stableTag id=$notificationId channel=$effectiveChannelId")

        if (!jobId.isNullOrBlank()) {
            tracker?.trackSync(
                notificationId = jobId,
                eventType = EventTracker.EVENT_DISPLAYED,
                meta = mapOf("channel_id" to effectiveChannelId),
                immediate = false,
            )
        }
    }

    fun cancelNotification(context: Context, jobId: String) {
        if (jobId.isBlank()) return
        val manager = context.getSystemService(NotificationManager::class.java) ?: return
        manager.cancel(jobId, jobId.hashCode())
    }

    fun cancelAllNotifications(context: Context) {
        val manager = context.getSystemService(NotificationManager::class.java) ?: return
        manager.cancelAll()
    }
}
