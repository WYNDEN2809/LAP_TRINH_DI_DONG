package com.example.notification_system.ui.screens

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.example.notification_system.R
import com.example.notification_system.network.AttemptDto
import com.example.notification_system.network.NotificationDetailDto
import com.example.notification_system.ui.NotifiFormatters
import com.example.notification_system.ui.NotificationDetailUiState
import com.example.notification_system.ui.theme.AccentBlue
import com.example.notification_system.ui.theme.AccentBlueBorder
import com.example.notification_system.ui.theme.AccentBlueSoft
import com.example.notification_system.ui.theme.BgPrimary
import com.example.notification_system.ui.theme.BgSecondary
import com.example.notification_system.ui.theme.BgSoftGray
import com.example.notification_system.ui.theme.BorderInput
import com.example.notification_system.ui.theme.BorderSubtle
import com.example.notification_system.ui.theme.StatusErrorBg
import com.example.notification_system.ui.theme.StatusErrorBorder
import com.example.notification_system.ui.theme.StatusErrorFg
import com.example.notification_system.ui.theme.TextMuted
import com.example.notification_system.ui.theme.TextPrimary
import com.example.notification_system.ui.theme.TextSecondary

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun NotificationDetailScreen(
    detailState: NotificationDetailUiState,
    onBack: () -> Unit,
    onRefresh: () -> Unit,
    onDelete: () -> Unit,
    onDismissActionError: () -> Unit,
) {
    BackHandler(onBack = onBack)
    var showDeleteConfirm by remember { mutableStateOf(false) }

    if (showDeleteConfirm && detailState.detail != null) {
        AlertDialog(
            onDismissRequest = { showDeleteConfirm = false },
            containerColor = BgPrimary,
            title = {
                Text(
                    text = "Xóa thông báo này?",
                    color = TextPrimary,
                    fontSize = 18.sp,
                    fontWeight = FontWeight.Bold,
                )
            },
            text = {
                Text(
                    text = "Thông báo \"${detailState.detail.title}\" và lịch sử các lần thử sẽ bị xóa.",
                    color = TextSecondary,
                    fontSize = 14.sp,
                )
            },
            confirmButton = {
                Button(
                    onClick = {
                        showDeleteConfirm = false
                        onDelete()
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
                    onClick = { showDeleteConfirm = false },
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
            DetailTopBar(
                onBack = onBack,
                showDelete = detailState.detail != null,
                isDeleting = detailState.isDeleting,
                onRequestDelete = { showDeleteConfirm = true },
            )
            HorizontalDivider(color = BorderSubtle, thickness = 1.dp)

            if (!detailState.actionErrorMessage.isNullOrBlank()) {
                Surface(
                    color = StatusErrorBg,
                    border = BorderStroke(1.dp, StatusErrorBorder),
                    shape = RoundedCornerShape(8.dp),
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 20.dp, vertical = 8.dp),
                ) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 12.dp, vertical = 6.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.SpaceBetween,
                    ) {
                        Text(
                            text = detailState.actionErrorMessage,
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

            PullToRefreshBox(
                isRefreshing = detailState.isSwipeRefreshing,
                onRefresh = onRefresh,
                modifier = Modifier
                    .fillMaxWidth()
                    .weight(1f),
            ) {
                when {
                    detailState.isLoading && detailState.detail == null -> {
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
                                    text = "Đang tải chi tiết…",
                                    color = TextSecondary,
                                    fontSize = 14.sp,
                                )
                            }
                        }
                    }

                    detailState.detail == null && detailState.errorMessage != null -> {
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
                                    text = detailState.errorMessage,
                                    color = TextPrimary,
                                    fontSize = 16.sp,
                                    fontWeight = FontWeight.SemiBold,
                                    textAlign = TextAlign.Center,
                                )
                                Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                                    OutlinedButton(
                                        onClick = onBack,
                                        border = BorderStroke(1.dp, BorderSubtle),
                                        shape = RoundedCornerShape(8.dp),
                                    ) {
                                        Text("Quay lại", color = TextPrimary)
                                    }
                                    Button(
                                        onClick = onRefresh,
                                        colors = ButtonDefaults.buttonColors(
                                            containerColor = AccentBlue,
                                            contentColor = Color.White,
                                        ),
                                        shape = RoundedCornerShape(8.dp),
                                    ) {
                                        Text("Thử lại")
                                    }
                                }
                            }
                        }
                    }

                    detailState.detail != null -> {
                        DetailContent(
                            detail = detailState.detail,
                            refreshError = detailState.errorMessage,
                        )
                    }
                }
            }
        }
    }
}

@Composable
private fun DetailTopBar(
    onBack: () -> Unit,
    showDelete: Boolean,
    isDeleting: Boolean,
    onRequestDelete: () -> Unit,
) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(horizontal = 8.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.SpaceBetween,
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onBack) {
                Icon(
                    painter = painterResource(id = R.drawable.ic_arrow_back),
                    contentDescription = "Quay lại",
                    tint = TextPrimary,
                    modifier = Modifier.size(22.dp),
                )
            }
            Spacer(modifier = Modifier.width(4.dp))
            Text(
                text = "Chi tiết lần gửi",
                color = TextPrimary,
                fontSize = 17.sp,
                fontWeight = FontWeight.SemiBold,
            )
        }

        if (showDelete) {
            TextButton(
                onClick = onRequestDelete,
                enabled = !isDeleting,
            ) {
                Icon(
                    painter = painterResource(id = R.drawable.ic_delete),
                    contentDescription = null,
                    tint = StatusErrorFg,
                    modifier = Modifier.size(16.dp),
                )
                Spacer(modifier = Modifier.width(4.dp))
                Text(
                    text = if (isDeleting) "Đang xóa…" else "Xóa",
                    color = StatusErrorFg,
                    fontSize = 14.sp,
                    fontWeight = FontWeight.SemiBold,
                )
            }
        }
    }
}

@Composable
private fun DetailContent(
    detail: NotificationDetailDto,
    refreshError: String?,
) {
    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState()),
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 20.dp, vertical = 20.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            if (!refreshError.isNullOrBlank()) {
                Surface(
                    color = StatusErrorBg,
                    border = BorderStroke(1.dp, StatusErrorBorder),
                    shape = RoundedCornerShape(8.dp),
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Text(
                        text = refreshError,
                        color = StatusErrorFg,
                        fontSize = 12.5.sp,
                        modifier = Modifier.padding(horizontal = 12.dp, vertical = 8.dp),
                    )
                }
            }

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.Top,
            ) {
                Text(
                    text = detail.title,
                    color = TextPrimary,
                    fontSize = 22.sp,
                    fontWeight = FontWeight.Bold,
                    lineHeight = 28.sp,
                    modifier = Modifier
                        .weight(1f)
                        .padding(end = 12.dp),
                )
                Text(
                    text = NotifiFormatters.formatDetailHeaderTime(detail.createdAt),
                    color = TextMuted,
                    fontSize = 14.sp,
                    modifier = Modifier.padding(top = 4.dp),
                )
            }

            Text(
                text = detail.body,
                color = TextSecondary,
                fontSize = 15.5.sp,
                lineHeight = 23.sp,
            )

            Text(
                text = NotifiFormatters.modeLabel(detail.mode),
                color = TextSecondary,
                fontSize = 13.5.sp,
            )
        }

        HorizontalDivider(color = BorderSubtle, thickness = 1.dp)

        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 20.dp, vertical = 20.dp),
        ) {
            Text(
                text = "Diễn biến các lần thử",
                color = TextPrimary,
                fontSize = 16.5.sp,
                fontWeight = FontWeight.Bold,
            )

            Spacer(modifier = Modifier.height(16.dp))

            if (detail.attempts.isEmpty()) {
                Text(
                    text = if (detail.status == "FAILED") {
                        "Chưa có lần thử nào được thực hiện do lỗi đưa vào hàng đợi."
                    } else {
                        "Chưa có lần thử nào được thực hiện."
                    },
                    color = TextSecondary,
                    fontSize = 14.sp,
                )
            } else {
                val showPendingTail = detail.status == "RETRY_WAIT" && !detail.nextRetryAt.isNullOrBlank()
                detail.attempts.forEachIndexed { idx, attempt ->
                    val hasNextAttempt = idx < detail.attempts.lastIndex
                    val hasConnectorBelow = hasNextAttempt || showPendingTail
                    val waitSeconds = when {
                        attempt.result == "FAILED_TEMP" && hasConnectorBelow ->
                            if (attempt.number == 1) 5 else 10
                        else -> null
                    }
                    AttemptTimelineRow(
                        attempt = attempt,
                        jobStatus = detail.status,
                        showConnectorBelow = hasConnectorBelow,
                        waitSeconds = waitSeconds,
                    )
                }

                if (showPendingTail) {
                    PendingRetryTimelineRow(
                        nextAttemptNumber = detail.attemptCount + 1,
                        nextRetryAt = detail.nextRetryAt!!,
                    )
                }
            }

            if (detail.status == "FAILED") {
                Spacer(modifier = Modifier.height(18.dp))
                FailedErrorCard(
                    errorCode = detail.errorCode,
                    technicalError = detail.error,
                )
            }

            Spacer(modifier = Modifier.height(24.dp))

            DisclaimerBox(detail = detail)
        }
    }
}

@Composable
private fun AttemptTimelineRow(
    attempt: AttemptDto,
    jobStatus: String,
    showConnectorBelow: Boolean,
    waitSeconds: Int?,
) {
    val isAccepted = attempt.result == "ACCEPTED"
    val isFailed = attempt.result == "FAILED_TEMP" || attempt.result == "FAILED_PERMANENT"

    val nodeBg: Color
    val nodeBorder: Color?
    val iconTint: Color
    val iconRes: Int
    val primaryLine: String

    when {
        isAccepted -> {
            nodeBg = AccentBlue
            nodeBorder = null
            iconTint = Color.White
            iconRes = R.drawable.ic_check
            primaryLine = "Lần ${attempt.number} FCM chấp nhận"
        }
        isFailed -> {
            nodeBg = TextPrimary
            nodeBorder = null
            iconTint = Color.White
            iconRes = R.drawable.ic_close
            primaryLine = "Lần ${attempt.number} lỗi"
        }
        else -> {
            val inProgress = jobStatus == "PROCESSING"
            nodeBg = if (inProgress) AccentBlueSoft else BgSoftGray
            nodeBorder = if (inProgress) AccentBlueBorder else BorderInput
            iconTint = if (inProgress) AccentBlue else TextSecondary
            iconRes = if (inProgress) R.drawable.ic_retry_circle else R.drawable.ic_help
            primaryLine = "Lần ${attempt.number} không rõ kết quả"
        }
    }

    val srcLabel = NotifiFormatters.errorSourceLabel(attempt.errorSource)
    val secondaryLine = if (!attempt.finishedAt.isNullOrBlank()) {
        val hms = NotifiFormatters.formatLocalHms(attempt.finishedAt)
        if (srcLabel.isNotBlank()) "$srcLabel · $hms" else hms
    } else {
        val startedHms = NotifiFormatters.formatLocalHms(attempt.startedAt)
        if (startedHms.isNotBlank()) "Bắt đầu $startedHms · không rõ kết quả" else "không rõ kết quả"
    }

    Row(
        modifier = Modifier
            .fillMaxWidth()
            .height(IntrinsicSize.Min),
    ) {
        Column(
            modifier = Modifier
                .width(28.dp)
                .fillMaxHeight(),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            Box(
                modifier = Modifier
                    .size(28.dp)
                    .clip(CircleShape)
                    .background(nodeBg)
                    .then(
                        if (nodeBorder != null) {
                            Modifier.border(1.5.dp, nodeBorder, CircleShape)
                        } else {
                            Modifier
                        }
                    ),
                contentAlignment = Alignment.Center,
            ) {
                Icon(
                    painter = painterResource(id = iconRes),
                    contentDescription = null,
                    tint = iconTint,
                    modifier = Modifier.size(14.dp),
                )
            }

            if (showConnectorBelow) {
                Canvas(
                    modifier = Modifier
                        .width(2.dp)
                        .weight(1f)
                        .padding(vertical = 3.dp),
                ) {
                    val x = size.width / 2f
                    drawLine(
                        color = AccentBlue,
                        start = Offset(x, 0f),
                        end = Offset(x, size.height),
                        strokeWidth = 1.5.dp.toPx(),
                        pathEffect = PathEffect.dashPathEffect(floatArrayOf(10f, 8f), 0f),
                    )
                }
            }
        }

        Column(
            modifier = Modifier
                .weight(1f)
                .padding(start = 14.dp, bottom = if (showConnectorBelow) 14.dp else 4.dp),
        ) {
            Text(
                text = primaryLine,
                color = TextPrimary,
                fontSize = 15.sp,
                fontWeight = FontWeight.SemiBold,
            )
            Spacer(modifier = Modifier.height(2.dp))
            Text(
                text = secondaryLine,
                color = TextSecondary,
                fontSize = 13.5.sp,
            )
            if (waitSeconds != null) {
                Spacer(modifier = Modifier.height(10.dp))
                Text(
                    text = "Chờ $waitSeconds giây",
                    color = AccentBlue,
                    fontSize = 13.5.sp,
                    fontWeight = FontWeight.Medium,
                )
            }
        }
    }
}

@Composable
private fun PendingRetryTimelineRow(
    nextAttemptNumber: Int,
    nextRetryAt: String,
) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        verticalAlignment = Alignment.Top,
    ) {
        Box(
            modifier = Modifier
                .size(28.dp)
                .clip(CircleShape)
                .background(AccentBlueSoft)
                .border(1.5.dp, AccentBlueBorder, CircleShape),
            contentAlignment = Alignment.Center,
        ) {
            Icon(
                painter = painterResource(id = R.drawable.ic_clock),
                contentDescription = null,
                tint = AccentBlue,
                modifier = Modifier.size(14.dp),
            )
        }

        Column(
            modifier = Modifier
                .weight(1f)
                .padding(start = 14.dp),
        ) {
            Text(
                text = "Chờ thử lại lần $nextAttemptNumber",
                color = TextPrimary,
                fontSize = 15.sp,
                fontWeight = FontWeight.SemiBold,
            )
            Spacer(modifier = Modifier.height(2.dp))
            Text(
                text = "Thử lại sớm nhất lúc ${NotifiFormatters.formatLocalHms(nextRetryAt)}",
                color = AccentBlue,
                fontSize = 13.5.sp,
                fontWeight = FontWeight.Medium,
            )
        }
    }
}

@Composable
private fun FailedErrorCard(
    errorCode: String?,
    technicalError: String?,
) {
    Surface(
        color = StatusErrorBg,
        border = BorderStroke(1.dp, StatusErrorBorder),
        shape = RoundedCornerShape(10.dp),
        shadowElevation = 0.dp,
        modifier = Modifier.fillMaxWidth(),
    ) {
        Column(
            modifier = Modifier.padding(14.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            Text(
                text = NotifiFormatters.errorCodeMessage(errorCode),
                color = StatusErrorFg,
                fontSize = 13.sp,
                fontWeight = FontWeight.SemiBold,
            )
            if (!technicalError.isNullOrBlank()) {
                Text(
                    text = technicalError,
                    color = TextSecondary,
                    fontSize = 12.sp,
                    fontFamily = FontFamily.Monospace,
                    lineHeight = 16.sp,
                )
            }
        }
    }
}

@Composable
private fun DisclaimerBox(detail: NotificationDetailDto) {
    val disclaimerCopy = if (detail.status == "ACCEPTED_BY_FCM") {
        "FCM đã chấp nhận yêu cầu gửi. Điều này chưa xác nhận điện thoại đã nhận thông báo."
    } else {
        "FCM chấp nhận nghĩa là yêu cầu đã gửi tới FCM, chưa chắc điện thoại đã nhận."
    }
    val errSummary = detail.errorCode?.let { "Mã lỗi $it" } ?: "Không có mã lỗi"

    Surface(
        color = BgSecondary,
        shape = RoundedCornerShape(12.dp),
        shadowElevation = 0.dp,
        modifier = Modifier.fillMaxWidth(),
    ) {
        Column(
            modifier = Modifier.padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            Text(
                text = disclaimerCopy,
                color = TextSecondary,
                fontSize = 13.5.sp,
                lineHeight = 20.sp,
            )
            Text(
                text = "Mã công việc ${NotifiFormatters.shortId(detail.id)} · $errSummary",
                color = TextMuted,
                fontSize = 12.5.sp,
            )
        }
    }
}
