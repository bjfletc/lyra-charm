package com.lyracharm.companion.theme

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.sp
import com.lyracharm.companion.protocol.LyraMode
import com.lyracharm.companion.protocol.ModeColors

/**
 * Exact Cosmic Lyra palette synchronized with shared/theme.json.
 */
object LyraPalette {
    val BgDeep = Color(0xFF090B14)
    val BgSurface = Color(0xFF111526)
    val BgCard = Color(0xFF171C33)
    val BgCardElevated = Color(0xFF1F2644)
    val BorderSubtle = Color(0xFF2A3256)
    val BorderFocus = Color(0xFF6366F1)

    val TextPrimary = Color(0xFFF4F6FF)
    val TextSecondary = Color(0xFFA5B0D6)
    val TextMuted = Color(0xFF6E79A3)

    val LyraLavender = Color(0xFFC4B5FD)
    val LyraGold = Color(0xFFFDE047)

    val ModeGemmaPrimary = Color(0xFF10B981)
    val ModeGemmaSecondary = Color(0xFF2DD4BF)
    val ModeGeminiPrimary = Color(0xFF4285F4)
    val ModeGeminiSecondary = Color(0xFFA855F7)
    val ModeAntigravityPrimary = Color(0xFFF59E0B)
    val ModeAntigravitySecondary = Color(0xFFEC4899)

    val StatusSuccess = Color(0xFF22C55E)
    val StatusWarning = Color(0xFFF59E0B)
    val StatusDanger = Color(0xFFEF4444)

    fun parseHexColor(hex: String?, fallback: Color): Color {
        if (hex.isNullOrBlank()) return fallback
        val clean = hex.trim().removePrefix("#")
        return try {
            val value = clean.toLong(16)
            when (clean.length) {
                6 -> Color((0xFF000000L or value).toInt())
                8 -> Color(value.toInt())
                else -> fallback
            }
        } catch (_: Exception) {
            fallback
        }
    }

    fun modePrimaryColor(mode: LyraMode, colors: ModeColors): Color {
        val fallback = when (mode) {
            LyraMode.GEMMA -> ModeGemmaPrimary
            LyraMode.GEMINI -> ModeGeminiPrimary
            LyraMode.ANTIGRAVITY -> ModeAntigravityPrimary
        }
        return parseHexColor(colors.colorFor(mode), fallback)
    }

    fun modeSecondaryColor(mode: LyraMode): Color = when (mode) {
        LyraMode.GEMMA -> ModeGemmaSecondary
        LyraMode.GEMINI -> ModeGeminiSecondary
        LyraMode.ANTIGRAVITY -> ModeAntigravitySecondary
    }
}

private val CosmicLyraColorScheme = darkColorScheme(
    primary = LyraPalette.LyraLavender,
    onPrimary = LyraPalette.BgDeep,
    primaryContainer = LyraPalette.BgCardElevated,
    onPrimaryContainer = LyraPalette.TextPrimary,
    secondary = LyraPalette.ModeGeminiPrimary,
    onSecondary = LyraPalette.TextPrimary,
    secondaryContainer = LyraPalette.BgCard,
    onSecondaryContainer = LyraPalette.TextSecondary,
    tertiary = LyraPalette.ModeAntigravityPrimary,
    onTertiary = LyraPalette.BgDeep,
    background = LyraPalette.BgDeep,
    onBackground = LyraPalette.TextPrimary,
    surface = LyraPalette.BgSurface,
    onSurface = LyraPalette.TextPrimary,
    surfaceVariant = LyraPalette.BgCard,
    onSurfaceVariant = LyraPalette.TextSecondary,
    outline = LyraPalette.BorderSubtle,
    outlineVariant = LyraPalette.BorderSubtle,
    error = LyraPalette.StatusDanger,
    onError = LyraPalette.TextPrimary
)

private val CosmicLyraTypography = Typography(
    headlineSmall = TextStyle(
        fontFamily = FontFamily.SansSerif,
        fontWeight = FontWeight.Bold,
        fontSize = 22.sp,
        lineHeight = 28.sp,
        letterSpacing = (-0.2).sp
    ),
    titleLarge = TextStyle(
        fontFamily = FontFamily.SansSerif,
        fontWeight = FontWeight.SemiBold,
        fontSize = 18.sp,
        lineHeight = 24.sp
    ),
    titleMedium = TextStyle(
        fontFamily = FontFamily.SansSerif,
        fontWeight = FontWeight.SemiBold,
        fontSize = 15.sp,
        lineHeight = 21.sp
    ),
    bodyMedium = TextStyle(
        fontFamily = FontFamily.SansSerif,
        fontWeight = FontWeight.Normal,
        fontSize = 14.sp,
        lineHeight = 20.sp
    ),
    bodySmall = TextStyle(
        fontFamily = FontFamily.SansSerif,
        fontWeight = FontWeight.Normal,
        fontSize = 12.sp,
        lineHeight = 16.sp
    ),
    labelLarge = TextStyle(
        fontFamily = FontFamily.SansSerif,
        fontWeight = FontWeight.SemiBold,
        fontSize = 13.sp,
        lineHeight = 18.sp
    ),
    labelMedium = TextStyle(
        fontFamily = FontFamily.SansSerif,
        fontWeight = FontWeight.Medium,
        fontSize = 11.sp,
        lineHeight = 14.sp
    ),
    labelSmall = TextStyle(
        fontFamily = FontFamily.Monospace,
        fontWeight = FontWeight.Medium,
        fontSize = 11.sp,
        lineHeight = 15.sp
    )
)

@Composable
fun LyraTheme(content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = CosmicLyraColorScheme,
        typography = CosmicLyraTypography,
        content = content
    )
}
