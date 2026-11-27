package com.example.notification_system.data

import com.example.notification_system.network.NotifiApiService
import com.example.notification_system.network.NotificationDetailDto
import com.example.notification_system.network.NotificationItemDto
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.IOException

class NotificationRepository(
    private val api: NotifiApiService,
) {
    suspend fun fetchNotifications(deviceId: String): Result<List<NotificationItemDto>> =
        withContext(Dispatchers.IO) {
            try {
                val res = api.getNotifications(deviceId)
                if (res.isSuccessful) {
                    val body = res.body()
                    if (body != null) {
                        Result.success(body.items)
                    } else {
                        Result.failure(IllegalStateException("Dữ liệu danh sách trống"))
                    }
                } else if (res.code() == 404) {
                    Result.failure(IllegalStateException("Thiết bị chưa được đăng ký trên máy chủ"))
                } else {
                    Result.failure(IllegalStateException("Máy chủ trả lỗi HTTP ${res.code()}"))
                }
            } catch (_: IOException) {
                Result.failure(IOException("Không thể kết nối máy chủ"))
            } catch (e: Exception) {
                Result.failure(IllegalStateException(e.message ?: "Không thể tải danh sách thông báo"))
            }
        }

    suspend fun fetchNotificationDetail(notificationId: String): Result<NotificationDetailDto> =
        withContext(Dispatchers.IO) {
            try {
                val res = api.getNotificationDetail(notificationId)
                if (res.isSuccessful) {
                    val body = res.body()
                    if (body != null) {
                        Result.success(body)
                    } else {
                        Result.failure(IllegalStateException("Không có dữ liệu chi tiết"))
                    }
                } else if (res.code() == 404) {
                    Result.failure(IllegalStateException("Không tìm thấy thông báo"))
                } else {
                    Result.failure(IllegalStateException("Máy chủ trả lỗi HTTP ${res.code()}"))
                }
            } catch (_: IOException) {
                Result.failure(IOException("Không thể kết nối máy chủ"))
            } catch (e: Exception) {
                Result.failure(IllegalStateException(e.message ?: "Không thể tải chi tiết thông báo"))
            }
        }

    suspend fun deleteNotification(notificationId: String): Result<Unit> =
        withContext(Dispatchers.IO) {
            try {
                val res = api.deleteNotification(notificationId)
                if (res.isSuccessful || res.code() == 404) {
                    Result.success(Unit)
                } else {
                    Result.failure(IllegalStateException("Máy chủ trả lỗi HTTP ${res.code()}"))
                }
            } catch (_: IOException) {
                Result.failure(IOException("Không thể kết nối máy chủ"))
            } catch (e: Exception) {
                Result.failure(IllegalStateException(e.message ?: "Không thể xóa thông báo"))
            }
        }

    suspend fun deleteAllNotifications(deviceId: String): Result<Int> =
        withContext(Dispatchers.IO) {
            try {
                val res = api.deleteAllNotifications(deviceId)
                if (res.isSuccessful) {
                    Result.success(res.body()?.deletedCount ?: 0)
                } else if (res.code() == 404) {
                    Result.failure(IllegalStateException("Thiết bị chưa được đăng ký trên máy chủ"))
                } else {
                    Result.failure(IllegalStateException("Máy chủ trả lỗi HTTP ${res.code()}"))
                }
            } catch (_: IOException) {
                Result.failure(IOException("Không thể kết nối máy chủ"))
            } catch (e: Exception) {
                Result.failure(IllegalStateException(e.message ?: "Không thể xóa danh sách thông báo"))
            }
        }
}
