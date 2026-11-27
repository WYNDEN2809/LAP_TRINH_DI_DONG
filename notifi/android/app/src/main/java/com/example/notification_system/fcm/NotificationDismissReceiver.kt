package com.example.notification_system.fcm

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log
import com.example.notification_system.NotifiApplication
import com.example.notification_system.data.EventTracker
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch

/**
 * Bắt sự kiện người dùng vuốt tắt thông báo hệ thống (deleteIntent) để ghi nhận DISMISSED.
 */
class NotificationDismissReceiver : BroadcastReceiver() {

    override fun onReceive(context: Context, intent: Intent?) {
        if (intent?.action != ACTION_NOTIFICATION_DISMISSED) return
        val jobId = intent.getStringExtra(NotificationHelper.EXTRA_JOB_ID)?.takeIf { it.isNotBlank() }
            ?: return
        val channelId = intent.getStringExtra(NotificationHelper.EXTRA_CHANNEL_ID)

        val app = context.applicationContext as? NotifiApplication ?: return
        val pendingResult = goAsync()
        scope.launch {
            try {
                val meta = channelId?.takeIf { it.isNotBlank() }?.let { mapOf("channel_id" to it) }
                app.container.eventTracker.trackSync(
                    notificationId = jobId,
                    eventType = EventTracker.EVENT_DISMISSED,
                    meta = meta,
                    immediate = true,
                )
            } catch (e: Exception) {
                Log.w(TAG, "Lỗi khi ghi nhận DISMISSED cho job=$jobId: ${e.message}")
            } finally {
                pendingResult.finish()
            }
        }
    }

    companion object {
        private const val TAG = "NotifiDismissReceiver"
        const val ACTION_NOTIFICATION_DISMISSED = "com.example.notification_system.ACTION_NOTIFICATION_DISMISSED"
        private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    }
}
