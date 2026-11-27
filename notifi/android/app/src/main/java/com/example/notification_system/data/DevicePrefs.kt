package com.example.notification_system.data

import android.content.Context
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import java.util.UUID

private val Context.dataStore by preferencesDataStore(name = "notifi_prefs")

class DevicePrefs(private val context: Context) {
    private val installationIdKey = stringPreferencesKey("installation_id")
    private val deviceIdKey = stringPreferencesKey("device_id")
    private val mutex = Mutex()

    suspend fun getOrCreateInstallationId(): String = mutex.withLock {
        val current = context.dataStore.data.first()[installationIdKey]
        if (!current.isNullOrBlank()) {
            return@withLock current
        }
        val created = UUID.randomUUID().toString()
        context.dataStore.edit { prefs ->
            prefs[installationIdKey] = created
        }
        created
    }

    suspend fun getDeviceId(): String? = context.dataStore.data.first()[deviceIdKey]

    suspend fun saveDeviceId(deviceId: String) {
        context.dataStore.edit { prefs ->
            prefs[deviceIdKey] = deviceId
        }
    }
}
