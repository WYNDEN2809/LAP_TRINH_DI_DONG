package com.example.notification_system.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.ViewModelProvider
import com.example.notification_system.data.DeviceRepository
import com.example.notification_system.data.DeviceUiState
import com.example.notification_system.data.NotificationRepository
import com.example.notification_system.network.NotificationDetailDto
import com.example.notification_system.network.NotificationItemDto
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch

data class NotificationListUiState(
    val items: List<NotificationItemDto> = emptyList(),
    val isLoading: Boolean = false,
    val isRefreshing: Boolean = false,
    val isSwipeRefreshing: Boolean = false,
    val isDeleting: Boolean = false,
    val hasLoadedOnce: Boolean = false,
    val errorMessage: String? = null,
    val actionErrorMessage: String? = null,
)

data class NotificationDetailUiState(
    val jobId: String? = null,
    val detail: NotificationDetailDto? = null,
    val isLoading: Boolean = false,
    val isRefreshing: Boolean = false,
    val isSwipeRefreshing: Boolean = false,
    val isDeleting: Boolean = false,
    val errorMessage: String? = null,
    val actionErrorMessage: String? = null,
)

class NotifiViewModel(
    private val deviceRepository: DeviceRepository,
    private val notificationRepository: NotificationRepository,
) : ViewModel() {
    private val vmScope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)

    val deviceState: StateFlow<DeviceUiState> = deviceRepository.state

    private val _listState = MutableStateFlow(NotificationListUiState(isLoading = true))
    val listState: StateFlow<NotificationListUiState> = _listState.asStateFlow()

    private val _detailState = MutableStateFlow(NotificationDetailUiState())
    val detailState: StateFlow<NotificationDetailUiState> = _detailState.asStateFlow()

    fun onAppStart(initialJobId: String?) {
        if (!initialJobId.isNullOrBlank()) {
            openDetail(initialJobId)
        }
        vmScope.launch {
            syncAndLoadList(forceRegister = true, isPullToRefresh = false)
        }
    }

    fun onScreenResume() {
        vmScope.launch {
            val activeDetailId = _detailState.value.jobId
            if (activeDetailId != null) {
                deviceRepository.ensureDeviceId(forceRegister = false)
                loadDetailInternal(activeDetailId, isPullToRefresh = false)
            } else {
                syncAndLoadList(forceRegister = false, isPullToRefresh = false)
            }
        }
    }

    fun onPermissionGrantedForLocalNetwork() {
        vmScope.launch {
            syncAndLoadList(forceRegister = true, isPullToRefresh = false)
        }
    }

    fun refreshList(isPullToRefresh: Boolean = false) {
        vmScope.launch {
            syncAndLoadList(forceRegister = false, isPullToRefresh = isPullToRefresh)
        }
    }

    fun openDetail(jobId: String) {
        _detailState.value = NotificationDetailUiState(
            jobId = jobId,
            detail = _detailState.value.detail?.takeIf { it.id == jobId },
            isLoading = true,
            isRefreshing = false,
            errorMessage = null,
        )
        vmScope.launch {
            loadDetailInternal(jobId, isPullToRefresh = false)
        }
    }

    fun refreshDetail(isPullToRefresh: Boolean = false) {
        val jobId = _detailState.value.jobId ?: return
        vmScope.launch {
            loadDetailInternal(jobId, isPullToRefresh = isPullToRefresh)
        }
    }

    fun closeDetail() {
        _detailState.value = NotificationDetailUiState()
        refreshList(isPullToRefresh = false)
    }

    fun clearListActionError() {
        _listState.value = _listState.value.copy(actionErrorMessage = null)
    }

    fun clearDetailActionError() {
        _detailState.value = _detailState.value.copy(actionErrorMessage = null)
    }

    fun deleteNotificationFromList(
        jobId: String,
        onDeleted: (String) -> Unit,
    ) {
        if (_listState.value.isDeleting) return
        vmScope.launch {
            _listState.value = _listState.value.copy(
                isDeleting = true,
                actionErrorMessage = null,
            )
            val result = notificationRepository.deleteNotification(jobId)
            result.fold(
                onSuccess = {
                    _listState.value = _listState.value.copy(
                        items = _listState.value.items.filterNot { it.id == jobId },
                        isDeleting = false,
                        actionErrorMessage = null,
                    )
                    onDeleted(jobId)
                },
                onFailure = { err ->
                    _listState.value = _listState.value.copy(
                        isDeleting = false,
                        actionErrorMessage = err.message ?: "Không thể xóa thông báo",
                    )
                },
            )
        }
    }

    fun deleteAllNotifications(onDeletedAll: () -> Unit) {
        if (_listState.value.isDeleting) return
        vmScope.launch {
            _listState.value = _listState.value.copy(
                isDeleting = true,
                actionErrorMessage = null,
            )
            val deviceId = deviceRepository.state.value.deviceId
                ?: deviceRepository.ensureDeviceId(forceRegister = false).getOrNull()
            if (deviceId.isNullOrBlank()) {
                _listState.value = _listState.value.copy(
                    isDeleting = false,
                    actionErrorMessage = "Chưa có mã thiết bị để xóa danh sách",
                )
                return@launch
            }
            val result = notificationRepository.deleteAllNotifications(deviceId)
            result.fold(
                onSuccess = {
                    _listState.value = _listState.value.copy(
                        items = emptyList(),
                        isDeleting = false,
                        hasLoadedOnce = true,
                        actionErrorMessage = null,
                    )
                    onDeletedAll()
                },
                onFailure = { err ->
                    _listState.value = _listState.value.copy(
                        isDeleting = false,
                        actionErrorMessage = err.message ?: "Không thể xóa danh sách thông báo",
                    )
                },
            )
        }
    }

    fun deleteCurrentDetailNotification(onDeleted: (String) -> Unit) {
        val jobId = _detailState.value.jobId ?: return
        if (_detailState.value.isDeleting) return
        vmScope.launch {
            _detailState.value = _detailState.value.copy(
                isDeleting = true,
                actionErrorMessage = null,
            )
            val result = notificationRepository.deleteNotification(jobId)
            result.fold(
                onSuccess = {
                    onDeleted(jobId)
                    _listState.value = _listState.value.copy(
                        items = _listState.value.items.filterNot { it.id == jobId },
                    )
                    _detailState.value = NotificationDetailUiState()
                    refreshList(isPullToRefresh = false)
                },
                onFailure = { err ->
                    _detailState.value = _detailState.value.copy(
                        isDeleting = false,
                        actionErrorMessage = err.message ?: "Không thể xóa thông báo",
                    )
                },
            )
        }
    }

    private suspend fun syncAndLoadList(
        forceRegister: Boolean,
        isPullToRefresh: Boolean,
    ) {
        val current = _listState.value
        _listState.value = current.copy(
            isLoading = !current.hasLoadedOnce && !isPullToRefresh,
            isRefreshing = isPullToRefresh || current.hasLoadedOnce,
            isSwipeRefreshing = isPullToRefresh,
            errorMessage = null,
        )

        val deviceResult = deviceRepository.ensureDeviceId(forceRegister = forceRegister)
        val deviceId = deviceResult.getOrElse { err ->
            val cachedDeviceId = deviceRepository.state.value.deviceId
            if (cachedDeviceId.isNullOrBlank()) {
                _listState.value = _listState.value.copy(
                    isLoading = false,
                    isRefreshing = false,
                    isSwipeRefreshing = false,
                    errorMessage = err.message ?: "Không thể kết nối máy chủ",
                )
                return
            }
            cachedDeviceId
        }

        val listResult = notificationRepository.fetchNotifications(deviceId)
        listResult.fold(
            onSuccess = { items ->
                _listState.value = NotificationListUiState(
                    items = items,
                    isLoading = false,
                    isRefreshing = false,
                    isSwipeRefreshing = false,
                    hasLoadedOnce = true,
                    errorMessage = null,
                )
            },
            onFailure = { err ->
                _listState.value = _listState.value.copy(
                    isLoading = false,
                    isRefreshing = false,
                    isSwipeRefreshing = false,
                    errorMessage = err.message ?: "Không thể kết nối máy chủ",
                )
            },
        )
    }

    private suspend fun loadDetailInternal(
        jobId: String,
        isPullToRefresh: Boolean,
    ) {
        val current = _detailState.value
        if (current.jobId != jobId) return
        _detailState.value = current.copy(
            isLoading = current.detail == null && !isPullToRefresh,
            isRefreshing = isPullToRefresh || current.detail != null,
            isSwipeRefreshing = isPullToRefresh,
            errorMessage = null,
        )

        val result = notificationRepository.fetchNotificationDetail(jobId)
        if (_detailState.value.jobId != jobId) return
        result.fold(
            onSuccess = { detail ->
                _detailState.value = NotificationDetailUiState(
                    jobId = jobId,
                    detail = detail,
                    isLoading = false,
                    isRefreshing = false,
                    isSwipeRefreshing = false,
                    errorMessage = null,
                )
            },
            onFailure = { err ->
                _detailState.value = _detailState.value.copy(
                    isLoading = false,
                    isRefreshing = false,
                    isSwipeRefreshing = false,
                    errorMessage = err.message ?: "Không thể tải chi tiết thông báo",
                )
            },
        )
    }

    override fun onCleared() {
        super.onCleared()
        vmScope.cancel()
    }

    class Factory(
        private val deviceRepository: DeviceRepository,
        private val notificationRepository: NotificationRepository,
    ) : ViewModelProvider.Factory {
        @Suppress("UNCHECKED_CAST")
        override fun <T : ViewModel> create(modelClass: Class<T>): T {
            if (modelClass.isAssignableFrom(NotifiViewModel::class.java)) {
                return NotifiViewModel(deviceRepository, notificationRepository) as T
            }
            throw IllegalArgumentException("Unknown ViewModel class: ${modelClass.name}")
        }
    }
}
