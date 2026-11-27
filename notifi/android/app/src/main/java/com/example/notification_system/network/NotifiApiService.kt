package com.example.notification_system.network

import com.example.notification_system.BuildConfig
import okhttp3.OkHttpClient
import retrofit2.Response
import retrofit2.Retrofit
import retrofit2.converter.gson.GsonConverterFactory
import retrofit2.http.Body
import retrofit2.http.DELETE
import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.Path
import retrofit2.http.Query
import java.util.concurrent.TimeUnit

interface NotifiApiService {
    @POST("devices/register")
    suspend fun registerDevice(@Body request: RegisterDeviceRequest): DeviceResponse

    @GET("devices/{id}")
    suspend fun getDevice(@Path("id") deviceId: String): Response<DeviceResponse>

    @GET("notifications")
    suspend fun getNotifications(
        @Query("device_id") deviceId: String,
    ): Response<NotificationListResponse>

    @GET("notifications/{id}")
    suspend fun getNotificationDetail(
        @Path("id") notificationId: String,
    ): Response<NotificationDetailDto>

    @DELETE("notifications/{id}")
    suspend fun deleteNotification(
        @Path("id") notificationId: String,
    ): Response<DeleteNotificationResponse>

    @DELETE("notifications")
    suspend fun deleteAllNotifications(
        @Query("device_id") deviceId: String,
    ): Response<DeleteAllNotificationsResponse>

    @POST("events")
    suspend fun postEvents(
        @Body request: EventBatchRequest,
    ): Response<EventBatchResponse>

    companion object {
        fun create(baseUrl: String = BuildConfig.BASE_URL): NotifiApiService {
            val client = OkHttpClient.Builder()
                .connectTimeout(10, TimeUnit.SECONDS)
                .readTimeout(10, TimeUnit.SECONDS)
                .writeTimeout(10, TimeUnit.SECONDS)
                .build()

            return Retrofit.Builder()
                .baseUrl(baseUrl)
                .client(client)
                .addConverterFactory(GsonConverterFactory.create())
                .build()
                .create(NotifiApiService::class.java)
        }
    }
}
