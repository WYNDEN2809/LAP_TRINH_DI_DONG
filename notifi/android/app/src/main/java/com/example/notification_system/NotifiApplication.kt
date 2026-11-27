package com.example.notification_system

import android.app.Application
import com.example.notification_system.data.DevicePrefs
import com.example.notification_system.data.DeviceRepository
import com.example.notification_system.data.EventQueue
import com.example.notification_system.data.EventTracker
import com.example.notification_system.data.EventUploadWorker
import com.example.notification_system.data.NotificationRepository
import com.example.notification_system.fcm.NotificationHelper
import com.example.notification_system.network.NotifiApiService

class AppContainer(application: Application) {
    val prefs = DevicePrefs(application)
    val api = NotifiApiService.create()
    val deviceRepository = DeviceRepository(prefs = prefs, api = api)
    val notificationRepository = NotificationRepository(api = api)
    val eventQueue = EventQueue.create(application)
    val eventTracker = EventTracker(
        context = application,
        prefs = prefs,
        queue = eventQueue,
    )
}

class NotifiApplication : Application() {
    lateinit var container: AppContainer
        private set

    override fun onCreate() {
        super.onCreate()
        NotificationHelper.ensureNotificationChannel(this, NotificationHelper.CHANNEL_ID)
        NotificationHelper.ensureNotificationChannel(this, NotificationHelper.CHANNEL_SYSTEM)
        container = AppContainer(this)

        if (container.eventQueue.size() > 0) {
            EventUploadWorker.schedule(this, immediate = false)
        }
    }
}
