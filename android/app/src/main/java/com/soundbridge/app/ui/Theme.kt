package com.soundbridge.app.ui

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Typography
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.sp

val Accent = Color(0xFF2F6BFF)
val AccentSoft = Color(0xFFEAF0FF)
val Ok = Color(0xFF12A150)
val OkSoft = Color(0xFFE7F6EE)
val Warn = Color(0xFFD97706)
val WarnSoft = Color(0xFFFEF3E2)
val Bad = Color(0xFFDC2626)
val BadSoft = Color(0xFFFDECEC)
val PageBg = Color(0xFFF4F5F7)
val CardBg = Color(0xFFFFFFFF)
val Border = Color(0xFFE4E7EB)
val Ink = Color(0xFF14171A)
val Muted = Color(0xFF6B7280)
val Faint = Color(0xFF9AA1A9)
val Track = Color(0xFFEDF0F3)

private val Scheme = lightColorScheme(
    primary = Accent,
    onPrimary = Color.White,
    primaryContainer = AccentSoft,
    onPrimaryContainer = Accent,
    background = PageBg,
    onBackground = Ink,
    surface = CardBg,
    onSurface = Ink,
    surfaceVariant = PageBg,
    onSurfaceVariant = Muted,
    outline = Border,
    outlineVariant = Border,
    error = Bad,
    onError = Color.White
)

private val Type = Typography(
    titleLarge = TextStyle(fontSize = 22.sp, fontWeight = FontWeight.SemiBold, color = Ink),
    titleMedium = TextStyle(fontSize = 17.sp, fontWeight = FontWeight.SemiBold, color = Ink),
    titleSmall = TextStyle(fontSize = 15.sp, fontWeight = FontWeight.SemiBold, color = Ink),
    bodyLarge = TextStyle(fontSize = 15.sp, color = Ink),
    bodyMedium = TextStyle(fontSize = 13.sp, color = Ink),
    bodySmall = TextStyle(fontSize = 12.sp, color = Muted),
    labelMedium = TextStyle(fontSize = 12.sp, fontWeight = FontWeight.SemiBold, color = Muted)
)

@Composable
fun SoundBridgeTheme(content: @Composable () -> Unit) {
    MaterialTheme(colorScheme = Scheme, typography = Type, content = content)
}
