package com.example.notification_system.ui.theme

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

private val NotifiLightColorScheme = lightColorScheme(
    primary = AccentBlue,
    onPrimary = Color.White,
    primaryContainer = AccentBlueSoft,
    onPrimaryContainer = TextPrimary,
    secondary = TextSecondary,
    onSecondary = Color.White,
    secondaryContainer = BgSecondary,
    onSecondaryContainer = TextPrimary,
    background = BgPrimary,
    onBackground = TextPrimary,
    surface = BgPrimary,
    onSurface = TextPrimary,
    surfaceVariant = BgSecondary,
    onSurfaceVariant = TextSecondary,
    outline = BorderSubtle,
    outlineVariant = BorderSubtle,
)

@Composable
fun NotifiTheme(
    content: @Composable () -> Unit,
) {
    // Theo yêu cầu §6.1: không dùng dark mode hoặc dynamic color.
    MaterialTheme(
        colorScheme = NotifiLightColorScheme,
        typography = Typography,
        content = content,
    )
}
