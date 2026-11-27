package com.example.notification_system.ui.screens

import android.widget.Toast
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.tween
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.example.notification_system.R
import com.example.notification_system.data.DeviceUiState
import com.example.notification_system.network.NotificationItemDto
import com.example.notification_system.ui.NotifiFormatters
import com.example.notification_system.ui.NotificationListUiState
import com.example.notification_system.ui.theme.AccentBlue
import com.example.notification_system.ui.theme.AccentBlueSoft
import com.example.notification_system.ui.theme.BgPrimary
import com.example.notification_system.ui.theme.BorderSubtle
import com.example.notification_system.ui.theme.StatusErrorBg
import com.example.notification_system.ui.theme.StatusErrorBorder
import com.example.notification_system.ui.theme.StatusErrorFg
import com.example.notification_system.ui.theme.StatusWarnBg
import com.example.notification_system.ui.theme.StatusWarnBorder
import com.example.notification_system.ui.theme.StatusWarnFg
import com.example.notification_system.ui.theme.TextMuted
import com.example.notification_system.ui.theme.TextPrimary
import com.example.notification_system.ui.theme.TextSecondary
import kotlinx.coroutines.launch

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun NotificationListScreen(
    deviceState: DeviceUiState,
    listState: NotificationListUiState,
    hasNotificationPermission: Boolean,
    onRefresh: () -> Unit,
    onPullToRefresh: () -> Unit,
    onOpenSettings: () -> Unit,
    onItemClick: (String) -> Unit,
    onDeleteItem: (String) -> Unit,
    onDeleteAll: () -> Unit,
    onDismissActionError: () -> Unit,
) {
    val context = LocalContext.current
    @Suppress("DEPRECATION")
    val clipboard = LocalClipboardManager.current
    var pendingDeleteItem by remember { mutableStateOf<NotificationItemDto?>(null) }
    var showDeleteAllConfirm by remember { mutableStateOf(false) }

    pendingDeleteItem?.let { target ->
        AlertDialog(
            onDismissRequest = { pendingDeleteItem = null },
            containerColor = BgPrimary,
            title = {
                Text(
                    text = "Xóa thông báo?",
                    color = TextPrimary,
                    fontSize = 18.sp,
                    fontWeight = FontWeight.Bold,
                )
            },
            text = {
                Text(
                    text = "Thông báo \"${target.title}\" và lịch sử các lần thử sẽ bị xóa khỏi danh sách.",
                    color = TextSecondary,
                    fontSize = 14.sp,
                )
            },
            confirmButton = {
                Button(
                    onClick = {
                        pendingDeleteItem = null
                        onDeleteItem(target.id)
                    },
                    colors = ButtonDefaults.buttonColors(
                        containerColor = StatusErrorFg,
                        contentColor = Color.White,
                    ),
                    shape = RoundedCornerShape(8.dp),
                ) {
                    Text("Xóa")
                }
            },
            dismissButton = {
                OutlinedButton(
                    onClick = { pendingDeleteItem = null },
                    border = BorderStroke(1.dp, BorderSubtle),
                    shape = RoundedCornerShape(8.dp),
                ) {
                    Text("Hủy", color = TextPrimary)
                }
            },
        )
    }

    if (showDeleteAllConfirm) {
        AlertDialog(
            onDismissRequest = { showDeleteAllConfirm = false },
            containerColor = BgPrimary,
            title = {
                Text(
                    text = "Xóa tất cả thông báo?",
                    color = TextPrimary,
                    fontSize = 18.sp,
                    fontWeight = FontWeight.Bold,
                )
            },
            text = {
                Text(
                    text = "Toàn bộ lịch sử thông báo của thiết bị này sẽ bị xóa.",
                    color = TextSecondary,
                    fontSize = 14.sp,
                )
            },
            confirmButton = {
                Button(
                    onClick = {
                        showDeleteAllConfirm = false
                        onDeleteAll()
                    },
                    colors = ButtonDefaults.buttonColors(
                        containerColor = StatusErrorFg,
                        contentColor = Color.White,
                    ),
                    shape = RoundedCornerShape(8.dp),
                ) {
                    Text("Xóa tất cả")
                }
            },
            dismissButton = {
                OutlinedButton(
                    onClick = { showDeleteAllConfirm = false },
                    border = BorderStroke(1.dp, BorderSubtle),
                    shape = RoundedCornerShape(8.dp),
                ) {
                    Text("Hủy", color = TextPrimary)
                }
            },
        )
    }

    Scaffold(
        containerColor = BgPrimary,
    ) { innerPadding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(innerPadding),
        ) {
            HeaderBar(
                isRefreshing = listState.isLoading || listState.isRefreshing || deviceState.isSyncing,
                onRefresh = onRefresh,
            )

            StatusBanner(
                deviceState = deviceState,
                listError = listState.errorMessage,
                hasNotificationPermission = hasNotificationPermission,
                onOpenSettings = onOpenSettings,
                onRetry = onRefresh,
                onCopyDeviceId = { deviceId ->
                    clipboard.setText(AnnotatedString(deviceId))
                    Toast.makeText(
                        context,
                        "Đã sao chép mã thiết bị: ${NotifiFormatters.shortId(deviceId)}",
                        Toast.LENGTH_SHORT,
                    ).show()
                },
                modifier = Modifier.padding(horizontal = 20.dp, vertical = 4.dp),
            )

            ListActionsBar(
                totalCount = listState.items.size,
                canDeleteAll = listState.items.isNotEmpty() && !listState.isDeleting,
                isDeleting = listState.isDeleting,
                onRequestDeleteAll = { showDeleteAllConfirm = true },
            )

            if (!listState.actionErrorMessage.isNullOrBlank()) {
                Surface(
                    color = StatusErrorBg,
                    border = BorderStroke(1.dp, StatusErrorBorder),
                    shape = RoundedCornerShape(10.dp),
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 20.dp, vertical = 4.dp),
                ) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 14.dp, vertical = 6.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.SpaceBetween,
                    ) {
                        Text(
                            text = listState.actionErrorMessage,
                            color = StatusErrorFg,
                            fontSize = 13.sp,
                            modifier = Modifier.weight(1f),
                        )
                        TextButton(onClick = onDismissActionError) {
                            Text("Đóng", color = StatusErrorFg, fontSize = 13.sp)
                        }
                    }
                }
            }

            Spacer(modifier = Modifier.height(8.dp))
            HorizontalDivider(color = BorderSubtle, thickness = 1.dp)

            PullToRefreshBox(
                isRefreshing = listState.isSwipeRefreshing,
                onRefresh = onPullToRefresh,
                modifier = Modifier
                    .fillMaxWidth()
                    .weight(1f),
            ) {
                when {
                    listState.isLoading && listState.items.isEmpty() -> {
                        Box(
                            modifier = Modifier.fillMaxSize(),
                            contentAlignment = Alignment.Center,
                        ) {
                            Column(
                                horizontalAlignment = Alignment.CenterHorizontally,
                                verticalArrangement = Arrangement.spacedBy(12.dp),
                            ) {
                                CircularProgressIndicator(
                                    color = AccentBlue,
                                    strokeWidth = 2.5.dp,
                                    modifier = Modifier.size(30.dp),
                                )
                                Text(
                                    text = "Đang tải thông báo…",
                                    color = TextSecondary,
                                    fontSize = 14.sp,
                                )
                            }
                        }
                    }

                    listState.items.isEmpty() && (listState.errorMessage != null || deviceState.errorMessage != null) -> {
                        Box(
                            modifier = Modifier
                                .fillMaxSize()
                                .padding(horizontal = 32.dp),
                            contentAlignment = Alignment.Center,
                        ) {
                            Column(
                                horizontalAlignment = Alignment.CenterHorizontally,
                                verticalArrangement = Arrangement.spacedBy(10.dp),
                            ) {
                                Text(
                                    text = "Không thể kết nối máy chủ",
                                    color = TextPrimary,
                                    fontSize = 16.sp,
                                    fontWeight = FontWeight.SemiBold,
                                    textAlign = TextAlign.Center,
                                )
                                Text(
                                    text = listState.errorMessage ?: deviceState.errorMessage ?: "",
                                    color = TextSecondary,
                                    fontSize = 13.5.sp,
                                    textAlign = TextAlign.Center,
                                )
                                Spacer(modifier = Modifier.height(4.dp))
                                Button(
                                    onClick = onRefresh,
                                    colors = ButtonDefaults.buttonColors(
                                        containerColor = AccentBlue,
                                        contentColor = Color.White,
                                    ),
                                    shape = RoundedCornerShape(8.dp),
                                ) {
                                    Text("Thử lại", fontWeight = FontWeight.SemiBold)
                                }
                            }
                        }
                    }

                    listState.items.isEmpty() -> {
                        Box(
                            modifier = Modifier
                                .fillMaxSize()
                                .padding(horizontal = 32.dp),
                            contentAlignment = Alignment.Center,
                        ) {
                            Column(
                                horizontalAlignment = Alignment.CenterHorizontally,
                                verticalArrangement = Arrangement.spacedBy(8.dp),
                            ) {
                                Icon(
                                    painter = painterResource(id = R.drawable.ic_clock),
                                    contentDescription = null,
                                    tint = TextMuted,
                                    modifier = Modifier.size(32.dp),
                                )
                                Text(
                                    text = "Chưa có thông báo",
                                    color = TextPrimary,
                                    fontSize = 16.sp,
                                    fontWeight = FontWeight.SemiBold,
                                )
                                Text(
                                    text = "Thông báo gửi từ trang điều khiển sẽ hiển thị tại đây.",
                                    color = TextSecondary,
                                    fontSize = 13.5.sp,
                                    textAlign = TextAlign.Center,
                                )
                            }
                        }
                    }

                    else -> {
                        LazyColumn(
                            modifier = Modifier.fillMaxSize(),
                            contentPadding = PaddingValues(bottom = 24.dp),
                        ) {
                            items(
                                items = listState.items,
                                key = { it.id },
                            ) { item ->
                                NotificationListItemRow(
                                    item = item,
                                    isDeleting = listState.isDeleting,
                                    onClick = { onItemClick(item.id) },
                                    onDeleteClick = { pendingDeleteItem = item },
                                )
                                HorizontalDivider(color = BorderSubtle, thickness = 1.dp)
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun HeaderBar(
    isRefreshing: Boolean,
    onRefresh: () -> Unit,
) {
    val rotation = remember { Animatable(0f) }
    val scope = rememberCoroutineScope()

    LaunchedEffect(isRefreshing) {
        if (isRefreshing) {
            rotation.snapTo(0f)
            rotation.animateTo(
                targetValue = 360f,
                animationSpec = tween(durationMillis = 550, easing = LinearEasing),
            )
        }
    }

    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(start = 20.dp, end = 20.dp, top = 16.dp, bottom = 12.dp),
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            text = "Notifi",
            fontSize = 26.sp,
            fontWeight = FontWeight.Bold,
            color = TextPrimary,
            letterSpacing = (-0.5).sp,
        )

        Surface(
            modifier = Modifier
                .size(40.dp)
                .clip(RoundedCornerShape(10.dp))
                .clickable(enabled = !isRefreshing) {
                    scope.launch {
                        rotation.snapTo(0f)
                        rotation.animateTo(
                            targetValue = 360f,
                            animationSpec = tween(durationMillis = 450, easing = LinearEasing),
                        )
                    }
                    onRefresh()
                },
            color = BgPrimary,
            shape = RoundedCornerShape(10.dp),
            border = BorderStroke(1.dp, BorderSubtle),
            shadowElevation = 0.dp,
        ) {
            Box(contentAlignment = Alignment.Center) {
                Icon(
                    painter = painterResource(id = R.drawable.ic_refresh),
                    contentDescription = "Làm mới",
                    tint = TextPrimary,
                    modifier = Modifier
                        .size(20.dp)
                        .rotate(rotation.value),
                )
            }
        }
    }
}

@Composable
private fun ListActionsBar(
    totalCount: Int,
    canDeleteAll: Boolean,
    isDeleting: Boolean,
    onRequestDeleteAll: () -> Unit,
) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(start = 20.dp, end = 20.dp, top = 8.dp, bottom = 2.dp),
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            text = "Thông báo ($totalCount)",
            color = TextSecondary,
            fontSize = 13.sp,
            fontWeight = FontWeight.SemiBold,
        )

        Surface(
            modifier = Modifier
                .clip(RoundedCornerShape(8.dp))
                .clickable(enabled = canDeleteAll, onClick = onRequestDeleteAll),
            color = if (canDeleteAll) StatusErrorBg else BgPrimary,
            shape = RoundedCornerShape(8.dp),
            border = BorderStroke(
                1.dp,
                if (canDeleteAll) StatusErrorBorder else BorderSubtle,
            ),
            shadowElevation = 0.dp,
        ) {
            Row(
                modifier = Modifier.padding(horizontal = 10.dp, vertical = 5.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(5.dp),
            ) {
                Icon(
                    painter = painterResource(id = R.drawable.ic_delete),
                    contentDescription = null,
                    tint = if (canDeleteAll) StatusErrorFg else TextMuted,
                    modifier = Modifier.size(14.dp),
                )
                Text(
                    text = if (isDeleting) "Đang xóa…" else "Xóa tất cả",
                    color = if (canDeleteAll) StatusErrorFg else TextMuted,
                    fontSize = 12.5.sp,
                    fontWeight = FontWeight.SemiBold,
                )
            }
        }
    }
}

@Composable
private fun StatusBanner(
    deviceState: DeviceUiState,
    listError: String?,
    hasNotificationPermission: Boolean,
    onOpenSettings: () -> Unit,
    onRetry: () -> Unit,
    onCopyDeviceId: (String) -> Unit,
    modifier: Modifier = Modifier,
) {
    val hasConnError = deviceState.errorMessage != null || listError != null
    val isSyncing = deviceState.isSyncing

    val bgColor: Color
    val fgColor: Color
    val borderColor: Color?
    val iconRes: Int
    val statusText: String

    when {
        !hasNotificationPermission -> {
            bgColor = StatusWarnBg
            fgColor = StatusWarnFg
            borderColor = StatusWarnBorder
            iconRes = R.drawable.ic_close
            statusText = when {
                hasConnError -> "Thông báo đang tắt · Lỗi kết nối"
                deviceState.isActive == true -> "Thông báo đang tắt · Đã kết nối"
                else -> "Thông báo đang tắt"
            }
        }
        hasConnError -> {
            bgColor = StatusErrorBg
            fgColor = StatusErrorFg
            borderColor = StatusErrorBorder
            iconRes = R.drawable.ic_close
            statusText = "Không thể kết nối máy chủ"
        }
        isSyncing -> {
            bgColor = AccentBlueSoft
            fgColor = AccentBlue
            borderColor = null
            iconRes = R.drawable.ic_retry_circle
            statusText = "Đang kết nối · Thông báo đang bật"
        }
        deviceState.isActive == true -> {
            bgColor = AccentBlueSoft
            fgColor = AccentBlue
            borderColor = null
            iconRes = R.drawable.ic_check
            statusText = "Đã kết nối · Thông báo đang bật"
        }
        deviceState.isActive == false -> {
            bgColor = StatusWarnBg
            fgColor = StatusWarnFg
            borderColor = StatusWarnBorder
            iconRes = R.drawable.ic_retry_circle
            statusText = "Thiết bị chưa kích hoạt · Thông báo đang bật"
        }
        else -> {
            bgColor = AccentBlueSoft
            fgColor = AccentBlue
            borderColor = null
            iconRes = R.drawable.ic_circle_outline
            statusText = "Đang chờ đăng ký · Thông báo đang bật"
        }
    }

    val clickableDeviceId = deviceState.deviceId?.takeIf {
        hasNotificationPermission && !hasConnError && !isSyncing && deviceState.isActive == true
    }

    Surface(
        modifier = modifier
            .fillMaxWidth()
            .then(
                if (clickableDeviceId != null) {
                    Modifier
                        .clip(RoundedCornerShape(10.dp))
                        .clickable { onCopyDeviceId(clickableDeviceId) }
                } else {
                    Modifier
                }
            ),
        color = bgColor,
        shape = RoundedCornerShape(10.dp),
        border = borderColor?.let { BorderStroke(1.dp, it) },
        shadowElevation = 0.dp,
    ) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 14.dp, vertical = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            Row(
                modifier = Modifier.weight(1f),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Icon(
                    painter = painterResource(id = iconRes),
                    contentDescription = null,
                    tint = fgColor,
                    modifier = Modifier.size(16.dp),
                )
                Text(
                    text = statusText,
                    color = fgColor,
                    fontSize = 13.5.sp,
                    fontWeight = FontWeight.Medium,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                )
            }

            if (!hasNotificationPermission) {
                TextButton(
                    onClick = onOpenSettings,
                    contentPadding = PaddingValues(horizontal = 8.dp, vertical = 2.dp),
                ) {
                    Text(
                        text = "Mở cài đặt",
                        color = AccentBlue,
                        fontSize = 13.sp,
                        fontWeight = FontWeight.SemiBold,
                    )
                }
            } else if (hasConnError) {
                TextButton(
                    onClick = onRetry,
                    contentPadding = PaddingValues(horizontal = 8.dp, vertical = 2.dp),
                ) {
                    Text(
                        text = "Thử lại",
                        color = AccentBlue,
                        fontSize = 13.sp,
                        fontWeight = FontWeight.SemiBold,
                    )
                }
            }
        }
    }
}

@Composable
private fun NotificationListItemRow(
    item: NotificationItemDto,
    isDeleting: Boolean,
    onClick: () -> Unit,
    onDeleteClick: () -> Unit,
) {
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .clickable(onClick = onClick)
            .padding(horizontal = 20.dp, vertical = 16.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.Top,
        ) {
            Text(
                text = item.title,
                color = TextPrimary,
                fontSize = 16.5.sp,
                fontWeight = FontWeight.Bold,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier
                    .weight(1f)
                    .padding(end = 12.dp),
            )
            Text(
                text = NotifiFormatters.formatListTime(item.createdAt),
                color = TextMuted,
                fontSize = 13.sp,
            )
        }

        Text(
            text = item.body,
            color = TextSecondary,
            fontSize = 14.5.sp,
            lineHeight = 20.sp,
            maxLines = 2,
            overflow = TextOverflow.Ellipsis,
        )

        Spacer(modifier = Modifier.height(2.dp))

        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.End,
        ) {
            Surface(
                modifier = Modifier
                    .clip(RoundedCornerShape(7.dp))
                    .clickable(enabled = !isDeleting, onClick = onDeleteClick),
                color = StatusErrorBg,
                shape = RoundedCornerShape(7.dp),
                border = BorderStroke(1.dp, StatusErrorBorder),
                shadowElevation = 0.dp,
            ) {
                Row(
                    modifier = Modifier.padding(horizontal = 9.dp, vertical = 5.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(4.dp),
                ) {
                    Icon(
                        painter = painterResource(id = R.drawable.ic_delete),
                        contentDescription = "Xóa thông báo",
                        tint = StatusErrorFg,
                        modifier = Modifier.size(14.dp),
                    )
                    Text(
                        text = "Xóa",
                        color = StatusErrorFg,
                        fontSize = 12.5.sp,
                        fontWeight = FontWeight.SemiBold,
                    )
                }
            }
        }
    }
}
