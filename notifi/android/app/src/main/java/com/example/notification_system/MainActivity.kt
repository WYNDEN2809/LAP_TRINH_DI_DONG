package com.example.notification_system

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import androidx.core.content.ContextCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.compose.LocalLifecycleOwner
import com.example.notification_system.data.EventTracker
import com.example.notification_system.fcm.NotificationHelper
import com.example.notification_system.ui.NotifiViewModel
import com.example.notification_system.ui.screens.NotificationDetailScreen
import com.example.notification_system.ui.screens.NotificationListScreen
import com.example.notification_system.ui.theme.NotifiTheme

class MainActivity : ComponentActivity() {
    private lateinit var viewModel: NotifiViewModel
    private var skipFirstResume = true

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge(
            statusBarStyle = SystemBarStyle.light(Color.TRANSPARENT, Color.TRANSPARENT),
            navigationBarStyle = SystemBarStyle.light(Color.TRANSPARENT, Color.TRANSPARENT),
        )

        val container = (application as NotifiApplication).container
        viewModel = ViewModelProvider(
            this,
            NotifiViewModel.Factory(
                deviceRepository = container.deviceRepository,
                notificationRepository = container.notificationRepository,
            ),
        )[NotifiViewModel::class.java]

        val initialJobId = extractJobId(intent)
        if (savedInstanceState == null) {
            if (!initialJobId.isNullOrBlank()) {
                container.eventTracker.trackAsync(
                    notificationId = initialJobId,
                    eventType = EventTracker.EVENT_OPENED,
                    immediate = true,
                )
            }
            viewModel.onAppStart(initialJobId)
        } else if (!initialJobId.isNullOrBlank()) {
            viewModel.openDetail(initialJobId)
        }

        setContent {
            NotifiTheme {
                val context = LocalContext.current
                val lifecycleOwner = LocalLifecycleOwner.current

                val deviceState by viewModel.deviceState.collectAsState()
                val listState by viewModel.listState.collectAsState()
                val detailState by viewModel.detailState.collectAsState()

                var hasNotifPermission by remember {
                    mutableStateOf(NotificationHelper.hasNotificationPermission(context))
                }

                val permissionsToRequest = remember {
                    buildList {
                        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                            add(Manifest.permission.POST_NOTIFICATIONS)
                        }
                        if (Build.VERSION.SDK_INT >= 37) {
                            add("android.permission.ACCESS_LOCAL_NETWORK")
                        }
                    }
                }

                val permissionLauncher = rememberLauncherForActivityResult(
                    contract = ActivityResultContracts.RequestMultiplePermissions(),
                ) { results ->
                    hasNotifPermission = NotificationHelper.hasNotificationPermission(context)
                    if (results["android.permission.ACCESS_LOCAL_NETWORK"] == true) {
                        viewModel.onPermissionGrantedForLocalNetwork()
                    }
                }

                LaunchedEffect(Unit) {
                    val missing = permissionsToRequest.filter { perm ->
                        ContextCompat.checkSelfPermission(context, perm) != PackageManager.PERMISSION_GRANTED
                    }
                    if (missing.isNotEmpty()) {
                        permissionLauncher.launch(missing.toTypedArray())
                    }
                }

                DisposableEffect(lifecycleOwner) {
                    val observer = LifecycleEventObserver { _, event ->
                        if (event == Lifecycle.Event.ON_RESUME) {
                            hasNotifPermission = NotificationHelper.hasNotificationPermission(context)
                        }
                    }
                    lifecycleOwner.lifecycle.addObserver(observer)
                    onDispose { lifecycleOwner.lifecycle.removeObserver(observer) }
                }

                val openNotificationSettings = {
                    val settingsIntent = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                        Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).apply {
                            putExtra(Settings.EXTRA_APP_PACKAGE, context.packageName)
                        }
                    } else {
                        Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS).apply {
                            data = Uri.fromParts("package", context.packageName, null)
                        }
                    }
                    context.startActivity(settingsIntent)
                }

                if (detailState.jobId != null) {
                    NotificationDetailScreen(
                        detailState = detailState,
                        onBack = { viewModel.closeDetail() },
                        onRefresh = { viewModel.refreshDetail(isPullToRefresh = true) },
                        onDelete = {
                            viewModel.deleteCurrentDetailNotification { deletedId ->
                                NotificationHelper.cancelNotification(context, deletedId)
                            }
                        },
                        onDismissActionError = { viewModel.clearDetailActionError() },
                    )
                } else {
                    NotificationListScreen(
                        deviceState = deviceState,
                        listState = listState,
                        hasNotificationPermission = hasNotifPermission,
                        onRefresh = { viewModel.refreshList(isPullToRefresh = false) },
                        onPullToRefresh = { viewModel.refreshList(isPullToRefresh = true) },
                        onOpenSettings = openNotificationSettings,
                        onItemClick = { jobId -> viewModel.openDetail(jobId) },
                        onDeleteItem = { jobId ->
                            viewModel.deleteNotificationFromList(jobId) { deletedId ->
                                NotificationHelper.cancelNotification(context, deletedId)
                            }
                        },
                        onDeleteAll = {
                            viewModel.deleteAllNotifications {
                                NotificationHelper.cancelAllNotifications(context)
                            }
                        },
                        onDismissActionError = { viewModel.clearListActionError() },
                    )
                }
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        val jobId = extractJobId(intent)
        if (!jobId.isNullOrBlank()) {
            (application as NotifiApplication).container.eventTracker.trackAsync(
                notificationId = jobId,
                eventType = EventTracker.EVENT_OPENED,
                immediate = true,
            )
            viewModel.openDetail(jobId)
        }
    }

    override fun onResume() {
        super.onResume()
        if (skipFirstResume) {
            skipFirstResume = false
        } else {
            viewModel.onScreenResume()
        }
    }

    private fun extractJobId(intent: Intent?): String? {
        return intent?.getStringExtra(NotificationHelper.EXTRA_JOB_ID)?.takeIf { it.isNotBlank() }
            ?: intent?.getStringExtra("job_id")?.takeIf { it.isNotBlank() }
    }
}
