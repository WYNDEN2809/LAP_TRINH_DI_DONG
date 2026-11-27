package com.example.notification_system.data

import android.content.Context
import android.util.Log
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import com.example.notification_system.NotifiApplication
import com.example.notification_system.network.EventBatchRequest
import java.util.concurrent.TimeUnit
import kotlin.random.Random

/**
 * WorkManager gửi batch <= 50 sự kiện về POST /events kèm random jitter 1-5s
 * (tránh dội tải khi 1.000 thiết bị nhận push cùng lúc) hoặc chạy ngay cho OPENED/DISMISSED.
 */
class EventUploadWorker(
    appContext: Context,
    params: WorkerParameters,
) : CoroutineWorker(appContext, params) {

    override suspend fun doWork(): Result {
        val container = (applicationContext as? NotifiApplication)?.container ?: return Result.failure()
        val queue = container.eventQueue
        val api = container.api

        while (true) {
            val batch = queue.peekBatch(EventQueue.MAX_BATCH_SIZE)
            if (batch.isEmpty()) {
                return Result.success()
            }

            try {
                val response = api.postEvents(EventBatchRequest(events = batch))
                if (response.isSuccessful) {
                    val body = response.body()
                    queue.removeByDedupKeys(batch.map { it.dedupKey }.toSet())
                    Log.i(
                        TAG,
                        "Uploaded ${batch.size} events: accepted=${body?.accepted} duplicates=${body?.duplicates} rejected=${body?.rejected?.size ?: 0}",
                    )
                    continue
                }

                val code = response.code()
                if (code in 400..499 && code != 408 && code != 429 && code != 413) {
                    Log.w(TAG, "POST /events rejected batch permanently HTTP $code — dropping batch")
                    queue.removeByDedupKeys(batch.map { it.dedupKey }.toSet())
                    continue
                }

                Log.w(TAG, "POST /events transient failure HTTP $code — scheduling retry")
                return Result.retry()
            } catch (e: Exception) {
                Log.w(TAG, "POST /events network error (${e.message}) — scheduling retry")
                return Result.retry()
            }
        }
    }

    companion object {
        private const val TAG = "NotifiEventWorker"
        private const val UNIQUE_WORK_NAME = "notifi_event_upload"

        fun schedule(context: Context, immediate: Boolean) {
            val constraints = Constraints.Builder()
                .setRequiredNetworkType(NetworkType.CONNECTED)
                .build()

            val delaySeconds = if (immediate) 0L else Random.nextLong(1L, 6L)
            val request = OneTimeWorkRequestBuilder<EventUploadWorker>()
                .setConstraints(constraints)
                .setInitialDelay(delaySeconds, TimeUnit.SECONDS)
                .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 10L, TimeUnit.SECONDS)
                .build()

            val policy = if (immediate) ExistingWorkPolicy.REPLACE else ExistingWorkPolicy.KEEP
            WorkManager.getInstance(context.applicationContext)
                .enqueueUniqueWork(UNIQUE_WORK_NAME, policy, request)
        }
    }
}
