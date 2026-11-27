package com.example.notification_system.data

import android.util.Log
import com.example.notification_system.BuildConfig
import com.example.notification_system.network.NotifiApiService
import com.example.notification_system.network.RegisterDeviceRequest
import com.google.firebase.messaging.FirebaseMessaging
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException

data class DeviceUiState(
    val installationId: String? = null,
    val deviceId: String? = null,
    val isActive: Boolean? = null,
    val updatedAt: String? = null,
    val isSyncing: Boolean = false,
    val errorMessage: String? = null,
)

class DeviceRepository(
    private val prefs: DevicePrefs,
    private val api: NotifiApiService,
) {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val syncMutex = Mutex()
    private val _state = MutableStateFlow(DeviceUiState())
    val state: StateFlow<DeviceUiState> = _state.asStateFlow()

    fun handleNewTokenAsync(token: String) {
        scope.launch {
            registerWithToken(token)
        }
    }

    suspend fun ensureDeviceId(forceRegister: Boolean = false): Result<String> {
        return syncDevice(forceRegister = forceRegister)
    }

    suspend fun syncDevice(forceRegister: Boolean): Result<String> = syncMutex.withLock {
        val installationId = prefs.getOrCreateInstallationId()
        val existingDeviceId = prefs.getDeviceId()
        _state.value = _state.value.copy(
            installationId = installationId,
            deviceId = existingDeviceId,
            isSyncing = true,
            errorMessage = null,
        )

        try {
            if (!forceRegister && !existingDeviceId.isNullOrBlank()) {
                val getRes = api.getDevice(existingDeviceId)
                if (getRes.isSuccessful) {
                    val body = getRes.body()
                    if (body != null && body.isActive) {
                        Log.i(TAG, "Device verified active: device_id=${body.id}")
                        _state.value = _state.value.copy(
                            deviceId = body.id,
                            isActive = true,
                            updatedAt = body.updatedAt,
                            isSyncing = false,
                            errorMessage = null,
                        )
                        return@withLock Result.success(body.id)
                    }
                    Log.w(TAG, "Device inactive (is_active=false), re-registering...")
                } else if (getRes.code() == 404) {
                    Log.w(TAG, "Device not found (404), re-registering...")
                } else {
                    throw IllegalStateException("GET /devices/${existingDeviceId} lỗi HTTP ${getRes.code()}")
                }
            }

            val token = fetchFcmToken()
            // TODO(M5-T62): xóa log token thô trước khi bàn giao cuối kỳ.
            if (BuildConfig.DEBUG) {
                Log.d(TAG, "FCM token: $token")
            }
            val registered = api.registerDevice(
                RegisterDeviceRequest(
                    installationId = installationId,
                    fcmToken = token,
                )
            )
            prefs.saveDeviceId(registered.id)
            Log.i(TAG, "Device registered: device_id=${registered.id} is_active=${registered.isActive}")
            _state.value = _state.value.copy(
                installationId = installationId,
                deviceId = registered.id,
                isActive = registered.isActive,
                updatedAt = registered.updatedAt,
                isSyncing = false,
                errorMessage = null,
            )
            Result.success(registered.id)
        } catch (e: Exception) {
            Log.e(TAG, "Device sync failed: ${e.message}")
            _state.value = _state.value.copy(
                isSyncing = false,
                errorMessage = e.message ?: "Không thể kết nối máy chủ",
            )
            Result.failure(e)
        }
    }

    private suspend fun registerWithToken(token: String) = syncMutex.withLock {
        val installationId = prefs.getOrCreateInstallationId()
        _state.value = _state.value.copy(
            installationId = installationId,
            isSyncing = true,
            errorMessage = null,
        )
        try {
            val registered = api.registerDevice(
                RegisterDeviceRequest(
                    installationId = installationId,
                    fcmToken = token,
                )
            )
            prefs.saveDeviceId(registered.id)
            Log.i(TAG, "Token refreshed & registered: device_id=${registered.id}")

            // Kiểm tra lại bằng GET /devices/{id} theo M1/T17.
            val checkRes = api.getDevice(registered.id)
            val checked = checkRes.body()
            val finalState = if (checkRes.isSuccessful && checked != null && !checked.isActive) {
                val reregistered = api.registerDevice(
                    RegisterDeviceRequest(installationId = installationId, fcmToken = token)
                )
                prefs.saveDeviceId(reregistered.id)
                reregistered
            } else {
                checked ?: registered
            }

            _state.value = _state.value.copy(
                installationId = installationId,
                deviceId = finalState.id,
                isActive = finalState.isActive,
                updatedAt = finalState.updatedAt,
                isSyncing = false,
                errorMessage = null,
            )
        } catch (e: Exception) {
            Log.e(TAG, "onNewToken register failed: ${e.message}")
            _state.value = _state.value.copy(
                isSyncing = false,
                errorMessage = e.message ?: "Lỗi đăng ký token mới",
            )
        }
    }

    private suspend fun fetchFcmToken(): String = suspendCancellableCoroutine { cont ->
        FirebaseMessaging.getInstance().token.addOnCompleteListener { task ->
            if (task.isSuccessful) {
                val token = task.result
                if (!token.isNullOrBlank()) {
                    cont.resume(token)
                } else {
                    cont.resumeWithException(IllegalStateException("FCM token rỗng"))
                }
            } else {
                cont.resumeWithException(
                    task.exception ?: IllegalStateException("Không lấy được FCM token")
                )
            }
        }
    }

    companion object {
        private const val TAG = "NotifiDeviceRepo"
    }
}
