package com.lyracharm.companion.ui

import androidx.annotation.DrawableRes
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.BatteryChargingFull
import androidx.compose.material.icons.rounded.BatteryFull
import androidx.compose.material.icons.rounded.Bedtime
import androidx.compose.material.icons.rounded.Block
import androidx.compose.material.icons.rounded.Bluetooth
import androidx.compose.material.icons.rounded.BluetoothConnected
import androidx.compose.material.icons.rounded.BluetoothDisabled
import androidx.compose.material.icons.rounded.BrightnessHigh
import androidx.compose.material.icons.rounded.CellTower
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.CloudDone
import androidx.compose.material.icons.rounded.CloudOff
import androidx.compose.material.icons.rounded.DeleteOutline
import androidx.compose.material.icons.rounded.DeleteSweep
import androidx.compose.material.icons.rounded.GraphicEq
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material.icons.rounded.Memory
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.rounded.NightsStay
import androidx.compose.material.icons.rounded.Palette
import androidx.compose.material.icons.rounded.PowerSettingsNew
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.RestartAlt
import androidx.compose.material.icons.rounded.RocketLaunch
import androidx.compose.material.icons.rounded.SignalWifi4Bar
import androidx.compose.material.icons.rounded.SignalWifiOff
import androidx.compose.material.icons.rounded.Visibility
import androidx.compose.material.icons.rounded.VisibilityOff
import androidx.compose.material.icons.automirrored.rounded.VolumeUp
import androidx.compose.material.icons.rounded.WbSunny
import androidx.compose.material.icons.rounded.Wifi
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FilterChipDefaults
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Slider
import androidx.compose.material3.SliderDefaults
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.SwitchDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.lyracharm.companion.R
import com.lyracharm.companion.bluetooth.ConnectionState
import com.lyracharm.companion.logging.LogEntry
import com.lyracharm.companion.logging.LogLevel
import com.lyracharm.companion.network.TierAvailability
import com.lyracharm.companion.protocol.CardType
import com.lyracharm.companion.protocol.FontStyleOption
import com.lyracharm.companion.protocol.LyraMode
import com.lyracharm.companion.protocol.LyraProtocol
import com.lyracharm.companion.protocol.LyraSettingsUpdate
import com.lyracharm.companion.protocol.LyraStatus
import com.lyracharm.companion.protocol.WifiNetworkEntry
import com.lyracharm.companion.theme.LyraPalette
import kotlin.math.roundToInt

@DrawableRes
fun avatarDrawableForMode(mode: LyraMode): Int = when (mode) {
    LyraMode.GEMMA -> R.drawable.lyra_avatar_gemma
    LyraMode.GEMINI -> R.drawable.lyra_avatar_gemini
    LyraMode.ANTIGRAVITY -> R.drawable.lyra_avatar_antigravity
}

@Composable
fun LyraCardSurface(
    modifier: Modifier = Modifier,
    borderColor: Color = LyraPalette.BorderSubtle,
    containerColor: Color = LyraPalette.BgCard,
    content: @Composable () -> Unit
) {
    Surface(
        modifier = modifier.fillMaxWidth(),
        shape = RoundedCornerShape(18.dp),
        color = containerColor,
        border = BorderStroke(1.dp, borderColor),
        content = content
    )
}

@Composable
fun LyraTopBar(
    state: LyraUiState,
    isExpanded: Boolean
) {
    Surface(
        color = LyraPalette.BgSurface,
        tonalElevation = 0.dp
    ) {
        Column {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 16.dp, vertical = 12.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween
            ) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    modifier = Modifier.weight(1f)
                ) {
                    Image(
                        painter = painterResource(R.drawable.lyra_app_icon),
                        contentDescription = "Lyra Charm Manager Icon",
                        modifier = Modifier
                            .size(36.dp)
                            .clip(CircleShape)
                            .border(1.dp, LyraPalette.LyraLavender.copy(alpha = 0.55f), CircleShape),
                        contentScale = ContentScale.Crop
                    )
                    Spacer(Modifier.width(10.dp))
                    Column {
                        Text(
                            text = "Lyra Charm Manager",
                            style = MaterialTheme.typography.titleMedium,
                            color = LyraPalette.TextPrimary,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis
                        )
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            val dotColor = when (state.connectionState) {
                                ConnectionState.CONNECTED -> LyraPalette.StatusSuccess
                                ConnectionState.REBOOTING, ConnectionState.SCANNING, ConnectionState.CONNECTING ->
                                    LyraPalette.StatusWarning
                                ConnectionState.ERROR -> LyraPalette.StatusDanger
                                ConnectionState.DISCONNECTED -> LyraPalette.TextMuted
                            }
                            Box(
                                modifier = Modifier
                                    .size(7.dp)
                                    .clip(CircleShape)
                                    .background(dotColor)
                            )
                            Spacer(Modifier.width(6.dp))
                            Text(
                                text = buildString {
                                    append(state.connectionState.displayLabel)
                                    if (isExpanded) append(" · Pixel Fold Unfolded")
                                },
                                style = MaterialTheme.typography.labelMedium,
                                color = LyraPalette.TextSecondary,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis
                            )
                        }
                    }
                }

                Spacer(Modifier.width(8.dp))

                // Compact hardware BLE link pill (Real BLE only — no Mock toggle)
                val bleAccent = when (state.connectionState) {
                    ConnectionState.CONNECTED -> LyraPalette.StatusSuccess
                    ConnectionState.SCANNING, ConnectionState.CONNECTING, ConnectionState.REBOOTING ->
                        LyraPalette.StatusWarning
                    ConnectionState.ERROR -> LyraPalette.StatusDanger
                    ConnectionState.DISCONNECTED -> LyraPalette.TextMuted
                }
                Surface(
                    shape = RoundedCornerShape(999.dp),
                    color = LyraPalette.BgDeep,
                    border = BorderStroke(1.dp, bleAccent.copy(alpha = 0.45f))
                ) {
                    Row(
                        modifier = Modifier.padding(horizontal = 10.dp, vertical = 6.dp),
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Icon(
                            imageVector = if (state.connectionState == ConnectionState.CONNECTED) {
                                Icons.Rounded.BluetoothConnected
                            } else {
                                Icons.Rounded.Bluetooth
                            },
                            contentDescription = null,
                            tint = bleAccent,
                            modifier = Modifier.size(14.dp)
                        )
                        Spacer(Modifier.width(5.dp))
                        Text(
                            text = "BLE 5.0",
                            style = MaterialTheme.typography.labelMedium,
                            color = LyraPalette.TextPrimary,
                            fontWeight = FontWeight.SemiBold,
                            maxLines = 1
                        )
                    }
                }
            }
            HorizontalDivider(color = LyraPalette.BorderSubtle.copy(alpha = 0.7f))
        }
    }
}

@Composable
fun LyraHeroCard(
    state: LyraUiState,
    onSelectMode: (LyraMode) -> Unit,
    onToggleSleepWake: () -> Unit,
    onReconnect: () -> Unit,
    onReboot: () -> Unit,
    onShutdown: () -> Unit = {},
    modifier: Modifier = Modifier
) {
    val status = state.status
    val activeMode = status.modeEnum
    val primaryGlow = LyraPalette.modePrimaryColor(activeMode, status.colors)
    val secondaryGlow = LyraPalette.modeSecondaryColor(activeMode)
    val isConnected = state.connectionState == ConnectionState.CONNECTED
    val isRebooting = state.connectionState == ConnectionState.REBOOTING
    var showShutdownConfirm by rememberSaveable { mutableStateOf(false) }

    if (showShutdownConfirm) {
        AlertDialog(
            onDismissRequest = { showShutdownConfirm = false },
            containerColor = LyraPalette.BgCardElevated,
            titleContentColor = LyraPalette.TextPrimary,
            textContentColor = LyraPalette.TextSecondary,
            icon = {
                Icon(
                    imageVector = Icons.Rounded.PowerSettingsNew,
                    contentDescription = null,
                    tint = LyraPalette.StatusDanger
                )
            },
            title = {
                Text(
                    text = "Power Off Lyra Charm?",
                    style = MaterialTheme.typography.titleMedium
                )
            },
            text = {
                Text(
                    text = "Power off Lyra Charm to save battery overnight? Press the PWR button on the charm to turn it back on.",
                    style = MaterialTheme.typography.bodyMedium
                )
            },
            confirmButton = {
                Button(
                    onClick = {
                        showShutdownConfirm = false
                        onShutdown()
                    },
                    colors = ButtonDefaults.buttonColors(
                        containerColor = LyraPalette.StatusDanger,
                        contentColor = LyraPalette.TextPrimary
                    ),
                    shape = RoundedCornerShape(10.dp)
                ) {
                    Text("Shutdown")
                }
            },
            dismissButton = {
                TextButton(onClick = { showShutdownConfirm = false }) {
                    Text("Cancel", color = LyraPalette.TextSecondary)
                }
            }
        )
    }

    val infiniteTransition = rememberInfiniteTransition(label = "lyraAura")
    val ringRotation by infiniteTransition.animateFloat(
        initialValue = 0f,
        targetValue = 360f,
        animationSpec = infiniteRepeatable(
            animation = tween(durationMillis = 7000, easing = LinearEasing),
            repeatMode = RepeatMode.Restart
        ),
        label = "ringRotation"
    )
    val pulseAlpha by infiniteTransition.animateFloat(
        initialValue = 0.45f,
        targetValue = 0.95f,
        animationSpec = infiniteRepeatable(
            animation = tween(durationMillis = 2200, easing = LinearEasing),
            repeatMode = RepeatMode.Reverse
        ),
        label = "pulseAlpha"
    )

    LyraCardSurface(
        modifier = modifier,
        borderColor = primaryGlow.copy(alpha = if (isConnected) 0.45f else 0.2f),
        containerColor = LyraPalette.BgCard
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .background(
                    Brush.verticalGradient(
                        listOf(
                            primaryGlow.copy(alpha = 0.14f),
                            LyraPalette.BgCard,
                            LyraPalette.BgCard
                        )
                    )
                )
                .padding(18.dp),
            horizontalAlignment = Alignment.CenterHorizontally
        ) {
            // Header row: Device name + FW badge + Battery pill
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Column {
                    Text(
                        text = status.deviceName,
                        style = MaterialTheme.typography.titleLarge,
                        color = LyraPalette.TextPrimary
                    )
                    Text(
                        text = "FW ${status.firmwareVersion} · ${activeMode.displayName}",
                        style = MaterialTheme.typography.bodySmall,
                        color = LyraPalette.TextSecondary
                    )
                }

                // Battery pill
                val batteryColor = when {
                    status.charging -> LyraPalette.StatusSuccess
                    status.batteryPct <= 20 -> LyraPalette.StatusDanger
                    status.batteryPct <= 40 -> LyraPalette.StatusWarning
                    else -> LyraPalette.StatusSuccess
                }
                Surface(
                    shape = RoundedCornerShape(999.dp),
                    color = LyraPalette.BgDeep.copy(alpha = 0.85f),
                    border = BorderStroke(1.dp, batteryColor.copy(alpha = 0.45f))
                ) {
                    Row(
                        modifier = Modifier.padding(horizontal = 10.dp, vertical = 5.dp),
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Icon(
                            imageVector = if (status.charging) Icons.Rounded.BatteryChargingFull else Icons.Rounded.BatteryFull,
                            contentDescription = "Battery",
                            tint = batteryColor,
                            modifier = Modifier.size(16.dp)
                        )
                        Spacer(Modifier.width(4.dp))
                        Text(
                            text = "${status.batteryPct}%",
                            style = MaterialTheme.typography.labelLarge,
                            color = LyraPalette.TextPrimary
                        )
                    }
                }
            }

            Spacer(Modifier.height(16.dp))

            // Glowing Aura Ring + Nano Banana Lyra Avatar
            Box(
                contentAlignment = Alignment.Center,
                modifier = Modifier.size(176.dp)
            ) {
                // Soft cosmic outer halo
                Canvas(modifier = Modifier.fillMaxSize()) {
                    drawCircle(
                        brush = Brush.radialGradient(
                            colors = listOf(
                                primaryGlow.copy(alpha = if (status.sleeping) 0.12f else 0.30f * pulseAlpha),
                                secondaryGlow.copy(alpha = if (status.sleeping) 0.05f else 0.14f),
                                Color.Transparent
                            )
                        )
                    )
                }

                // Animated sweeping gradient ring
                Canvas(
                    modifier = Modifier
                        .size(152.dp)
                        .rotate(if (status.sleeping) 0f else ringRotation)
                ) {
                    drawCircle(
                        brush = Brush.sweepGradient(
                            colors = listOf(
                                primaryGlow,
                                secondaryGlow,
                                LyraPalette.LyraLavender,
                                primaryGlow
                            )
                        ),
                        style = Stroke(width = 5.dp.toPx(), cap = StrokeCap.Round),
                        alpha = if (status.sleeping) 0.35f else 1f
                    )
                }

                // Custom Nano Banana Lyra Avatar
                Image(
                    painter = painterResource(avatarDrawableForMode(activeMode)),
                    contentDescription = "Lyra Avatar (${activeMode.displayName})",
                    contentScale = ContentScale.Crop,
                    modifier = Modifier
                        .size(134.dp)
                        .clip(CircleShape)
                        .alpha(if (status.sleeping || isRebooting) 0.48f else 1f)
                )

                // Sleep or Reboot overlay badge
                if (isRebooting) {
                    Surface(
                        shape = RoundedCornerShape(999.dp),
                        color = LyraPalette.BgDeep.copy(alpha = 0.92f),
                        border = BorderStroke(1.dp, LyraPalette.StatusWarning)
                    ) {
                        val sec = state.rebootCountdownSec
                        Text(
                            text = if (sec != null) "Rebooting ${sec}s…" else "Reconnecting…",
                            style = MaterialTheme.typography.labelLarge,
                            color = LyraPalette.StatusWarning,
                            modifier = Modifier.padding(horizontal = 12.dp, vertical = 6.dp)
                        )
                    }
                } else if (status.sleeping) {
                    Surface(
                        shape = RoundedCornerShape(999.dp),
                        color = LyraPalette.BgDeep.copy(alpha = 0.88f),
                        border = BorderStroke(1.dp, LyraPalette.LyraLavender.copy(alpha = 0.6f))
                    ) {
                        Row(
                            modifier = Modifier.padding(horizontal = 12.dp, vertical = 5.dp),
                            verticalAlignment = Alignment.CenterVertically
                        ) {
                            Icon(
                                imageVector = Icons.Rounded.NightsStay,
                                contentDescription = null,
                                tint = LyraPalette.LyraLavender,
                                modifier = Modifier.size(14.dp)
                            )
                            Spacer(Modifier.width(5.dp))
                            Text(
                                text = "OLED Sleeping",
                                style = MaterialTheme.typography.labelMedium,
                                color = LyraPalette.LyraLavender
                            )
                        }
                    }
                }
            }

            Spacer(Modifier.height(12.dp))

            // Telemetry Metric Chips Row
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                TelemetryMiniChip(
                    icon = if (isConnected) Icons.Rounded.BluetoothConnected else Icons.Rounded.BluetoothDisabled,
                    label = "BLE",
                    value = state.connectionState.displayLabel,
                    accent = if (isConnected) LyraPalette.StatusSuccess else LyraPalette.StatusWarning,
                    modifier = Modifier.weight(1f)
                )
                TelemetryMiniChip(
                    icon = if (status.wifiConnected) Icons.Rounded.SignalWifi4Bar else Icons.Rounded.SignalWifiOff,
                    label = "Wi-Fi",
                    value = if (status.wifiConnected && status.activeSsid.isNotBlank()) status.activeSsid else "Offline",
                    accent = if (status.wifiConnected) LyraPalette.ModeGeminiPrimary else LyraPalette.TextMuted,
                    modifier = Modifier.weight(1f)
                )
                TelemetryMiniChip(
                    icon = Icons.Rounded.PowerSettingsNew,
                    label = "Cell",
                    value = String.format("%.2fV", status.voltageMv / 1000.0),
                    accent = LyraPalette.LyraLavender,
                    modifier = Modifier.weight(0.85f)
                )
            }

            Spacer(Modifier.height(14.dp))

            // Brain Mode Switcher (3 modes)
            Text(
                text = "ACTIVE BRAIN MODE",
                style = MaterialTheme.typography.labelMedium,
                color = LyraPalette.TextMuted,
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(bottom = 8.dp)
            )

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                LyraMode.entries.forEach { mode ->
                    val selected = activeMode == mode
                    val unavailable = state.bridgeStatus.isModeUnavailable(mode)
                    val modeColor = if (unavailable) {
                        LyraPalette.TextMuted
                    } else {
                        LyraPalette.modePrimaryColor(mode, status.colors)
                    }
                    val icon = when (mode) {
                        LyraMode.GEMMA -> Icons.Rounded.Memory
                        LyraMode.GEMINI -> Icons.Rounded.AutoAwesome
                        LyraMode.ANTIGRAVITY -> Icons.Rounded.RocketLaunch
                    }
                    Surface(
                        modifier = Modifier
                            .weight(1f)
                            .alpha(if (unavailable) 0.52f else 1f)
                            .clip(RoundedCornerShape(14.dp))
                            .clickable(enabled = isConnected && !isRebooting) { onSelectMode(mode) }
                            .semantics {
                                contentDescription = if (unavailable) {
                                    "${mode.displayName} mode unavailable"
                                } else {
                                    "Select ${mode.displayName} mode"
                                }
                            },
                        shape = RoundedCornerShape(14.dp),
                        color = when {
                            unavailable -> LyraPalette.BgDeep.copy(alpha = 0.55f)
                            selected -> modeColor.copy(alpha = 0.22f)
                            else -> LyraPalette.BgDeep.copy(alpha = 0.7f)
                        },
                        border = BorderStroke(
                            width = if (selected && !unavailable) 1.5.dp else 1.dp,
                            color = when {
                                unavailable -> LyraPalette.BorderSubtle.copy(alpha = 0.7f)
                                selected -> modeColor
                                else -> LyraPalette.BorderSubtle
                            }
                        )
                    ) {
                        Column(
                            modifier = Modifier.padding(vertical = 10.dp, horizontal = 6.dp),
                            horizontalAlignment = Alignment.CenterHorizontally
                        ) {
                            Icon(
                                imageVector = if (unavailable) Icons.Rounded.Block else icon,
                                contentDescription = null,
                                tint = when {
                                    unavailable -> LyraPalette.TextMuted
                                    selected -> modeColor
                                    else -> LyraPalette.TextSecondary
                                },
                                modifier = Modifier.size(18.dp)
                            )
                            Spacer(Modifier.height(4.dp))
                            Text(
                                text = when (mode) {
                                    LyraMode.GEMMA -> "Gemma"
                                    LyraMode.GEMINI -> "Gemini"
                                    LyraMode.ANTIGRAVITY -> "Antigravity"
                                },
                                style = MaterialTheme.typography.labelMedium,
                                color = when {
                                    unavailable -> LyraPalette.TextMuted
                                    selected -> LyraPalette.TextPrimary
                                    else -> LyraPalette.TextSecondary
                                },
                                fontWeight = if (selected && !unavailable) FontWeight.Bold else FontWeight.Medium,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis
                            )
                            if (unavailable) {
                                Spacer(Modifier.height(2.dp))
                                Text(
                                    text = "Unavailable",
                                    style = MaterialTheme.typography.labelSmall.copy(fontSize = 9.sp),
                                    color = LyraPalette.TextMuted,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis
                                )
                            }
                        }
                    }
                }
            }

            Spacer(Modifier.height(14.dp))

            // Quick Action Buttons: Row 1 (Sleep/Wake, Reconnect), Row 2 (Reboot, Shutdown)
            Column(
                modifier = Modifier.fillMaxWidth(),
                verticalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    OutlinedButton(
                        onClick = onToggleSleepWake,
                        enabled = isConnected && !isRebooting,
                        modifier = Modifier.weight(1f),
                        shape = RoundedCornerShape(12.dp),
                        border = BorderStroke(1.dp, LyraPalette.BorderSubtle),
                        contentPadding = PaddingValues(horizontal = 8.dp, vertical = 10.dp)
                    ) {
                        Icon(
                            imageVector = if (status.sleeping) Icons.Rounded.WbSunny else Icons.Rounded.Bedtime,
                            contentDescription = null,
                            tint = LyraPalette.LyraLavender,
                            modifier = Modifier.size(15.dp)
                        )
                        Spacer(Modifier.width(5.dp))
                        Text(
                            text = if (status.sleeping) "Wake" else "Sleep",
                            color = LyraPalette.TextPrimary,
                            style = MaterialTheme.typography.labelLarge.copy(fontSize = 12.sp),
                            maxLines = 1,
                            softWrap = false
                        )
                    }

                    OutlinedButton(
                        onClick = onReconnect,
                        enabled = !isRebooting,
                        modifier = Modifier.weight(1f),
                        shape = RoundedCornerShape(12.dp),
                        border = BorderStroke(1.dp, LyraPalette.BorderSubtle),
                        contentPadding = PaddingValues(horizontal = 8.dp, vertical = 10.dp)
                    ) {
                        Icon(
                            imageVector = Icons.Rounded.Refresh,
                            contentDescription = null,
                            tint = LyraPalette.ModeGeminiPrimary,
                            modifier = Modifier.size(15.dp)
                        )
                        Spacer(Modifier.width(5.dp))
                        Text(
                            text = "Reconnect",
                            color = LyraPalette.TextPrimary,
                            style = MaterialTheme.typography.labelLarge.copy(fontSize = 12.sp),
                            maxLines = 1,
                            softWrap = false
                        )
                    }
                }

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    Button(
                        onClick = onReboot,
                        enabled = isConnected && !isRebooting,
                        modifier = Modifier.weight(1f),
                        shape = RoundedCornerShape(12.dp),
                        colors = ButtonDefaults.buttonColors(
                            containerColor = LyraPalette.StatusWarning.copy(alpha = 0.18f),
                            contentColor = LyraPalette.StatusWarning,
                            disabledContainerColor = LyraPalette.BgDeep
                        ),
                        border = BorderStroke(1.dp, LyraPalette.StatusWarning.copy(alpha = 0.5f)),
                        contentPadding = PaddingValues(horizontal = 8.dp, vertical = 10.dp)
                    ) {
                        Icon(
                            imageVector = Icons.Rounded.RestartAlt,
                            contentDescription = null,
                            modifier = Modifier.size(15.dp)
                        )
                        Spacer(Modifier.width(5.dp))
                        Text(
                            text = "Reboot",
                            style = MaterialTheme.typography.labelLarge.copy(fontSize = 12.sp),
                            maxLines = 1,
                            softWrap = false
                        )
                    }

                    Button(
                        onClick = { showShutdownConfirm = true },
                        enabled = isConnected && !isRebooting,
                        modifier = Modifier
                            .weight(1f)
                            .semantics { contentDescription = "Shutdown Lyra Charm" },
                        shape = RoundedCornerShape(12.dp),
                        colors = ButtonDefaults.buttonColors(
                            containerColor = LyraPalette.StatusDanger.copy(alpha = 0.22f),
                            contentColor = LyraPalette.StatusDanger,
                            disabledContainerColor = LyraPalette.BgDeep
                        ),
                        border = BorderStroke(1.dp, LyraPalette.StatusDanger.copy(alpha = 0.55f)),
                        contentPadding = PaddingValues(horizontal = 8.dp, vertical = 10.dp)
                    ) {
                        Icon(
                            imageVector = Icons.Rounded.PowerSettingsNew,
                            contentDescription = null,
                            modifier = Modifier.size(15.dp)
                        )
                        Spacer(Modifier.width(5.dp))
                        Text(
                            text = "Shutdown",
                            style = MaterialTheme.typography.labelLarge.copy(fontSize = 12.sp),
                            maxLines = 1,
                            softWrap = false
                        )
                    }
                }
            }

            if (!state.lastError.isNullOrBlank()) {
                Spacer(Modifier.height(10.dp))
                Surface(
                    shape = RoundedCornerShape(10.dp),
                    color = LyraPalette.StatusDanger.copy(alpha = 0.14f),
                    border = BorderStroke(1.dp, LyraPalette.StatusDanger.copy(alpha = 0.4f)),
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Text(
                        text = state.lastError,
                        style = MaterialTheme.typography.bodySmall,
                        color = LyraPalette.StatusDanger,
                        modifier = Modifier.padding(10.dp)
                    )
                }
            }
        }
    }
}

@Composable
private fun TelemetryMiniChip(
    icon: ImageVector,
    label: String,
    value: String,
    accent: Color,
    modifier: Modifier = Modifier
) {
    Surface(
        modifier = modifier,
        shape = RoundedCornerShape(12.dp),
        color = LyraPalette.BgDeep.copy(alpha = 0.75f),
        border = BorderStroke(1.dp, LyraPalette.BorderSubtle.copy(alpha = 0.8f))
    ) {
        Column(modifier = Modifier.padding(horizontal = 9.dp, vertical = 8.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(
                    imageVector = icon,
                    contentDescription = null,
                    tint = accent,
                    modifier = Modifier.size(13.dp)
                )
                Spacer(Modifier.width(4.dp))
                Text(
                    text = label,
                    style = MaterialTheme.typography.labelMedium,
                    color = LyraPalette.TextMuted,
                    maxLines = 1
                )
            }
            Spacer(Modifier.height(2.dp))
            Text(
                text = value,
                style = MaterialTheme.typography.labelLarge,
                color = LyraPalette.TextPrimary,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis
            )
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun OverviewPane(
    state: LyraUiState,
    onToggleBridge: (Boolean) -> Unit,
    onPushCard: (CardType, String, String, String) -> Unit,
    onDismissCard: () -> Unit,
    onRefreshBridgeStatus: () -> Unit = {},
    onUpdateBridgeUrl: (String) -> Unit = {},
    onToggleAutoRelay: (Boolean) -> Unit = {},
    onRequestBatteryUnrestricted: () -> Unit = {},
    modifier: Modifier = Modifier
) {
    val status = state.status
    val isConnected = state.connectionState == ConnectionState.CONNECTED

    Column(
        modifier = modifier.fillMaxWidth(),
        verticalArrangement = Arrangement.spacedBy(14.dp)
    ) {
        // Live AI Model & Voice Availability Card (optional LAN Bridge poll; graceful offline BLE-only mode)
        BridgeAvailabilityCard(
            state = state,
            onRefresh = onRefreshBridgeStatus,
            onUpdateBridgeUrl = onUpdateBridgeUrl
        )

        // 5G <-> BLE Relay Bridge Card
        val readiness = state.relayReadiness
        LyraCardSurface(
            borderColor = if (state.bridgeActive) {
                LyraPalette.StatusSuccess.copy(alpha = 0.45f)
            } else {
                LyraPalette.BorderSubtle
            }
        ) {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(16.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp)
            ) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween
                ) {
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier.weight(1f)
                    ) {
                        Box(
                            modifier = Modifier
                                .size(40.dp)
                                .clip(RoundedCornerShape(12.dp))
                                .background(LyraPalette.ModeGeminiPrimary.copy(alpha = 0.18f)),
                            contentAlignment = Alignment.Center
                        ) {
                            Icon(
                                imageVector = Icons.Rounded.CellTower,
                                contentDescription = null,
                                tint = LyraPalette.ModeGeminiPrimary
                            )
                        }
                        Spacer(Modifier.width(12.dp))
                        Column {
                            Text(
                                text = "Pixel 5G ↔ BLE Relay",
                                style = MaterialTheme.typography.titleMedium,
                                color = LyraPalette.TextPrimary
                            )
                            Text(
                                text = when {
                                    state.bridgeActive && state.relayAutoActivated -> "Auto-active · Charm off Wi-Fi"
                                    state.bridgeActive -> "Bridging ${status.modeEnum.displayName} over BLE 5.0"
                                    state.manualRelayPauseInOfflineSession -> "Paused manually"
                                    state.autoRelayEnabled -> "Standby · Auto-enables off Wi-Fi"
                                    else -> "Standby · Manual BLE 5.0 internet relay"
                                },
                                style = MaterialTheme.typography.bodySmall,
                                color = if (state.bridgeActive && state.relayAutoActivated) {
                                    LyraPalette.StatusSuccess
                                } else {
                                    LyraPalette.TextSecondary
                                }
                            )
                        }
                    }
                    Spacer(Modifier.width(10.dp))
                    Switch(
                        checked = state.bridgeActive,
                        onCheckedChange = onToggleBridge,
                        colors = SwitchDefaults.colors(
                            checkedThumbColor = LyraPalette.TextPrimary,
                            checkedTrackColor = LyraPalette.ModeGeminiPrimary
                        )
                    )
                }

                // Auto-enable when Charm has no Wi-Fi toggle row
                Surface(
                    shape = RoundedCornerShape(10.dp),
                    color = LyraPalette.BgDeep.copy(alpha = 0.72f),
                    border = BorderStroke(1.dp, LyraPalette.BorderSubtle.copy(alpha = 0.7f)),
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 12.dp, vertical = 6.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.SpaceBetween
                    ) {
                        Text(
                            text = "Auto-enable when Charm has no Wi-Fi",
                            style = MaterialTheme.typography.bodySmall,
                            color = LyraPalette.TextPrimary,
                            modifier = Modifier.weight(1f)
                        )
                        Spacer(Modifier.width(8.dp))
                        Switch(
                            checked = state.autoRelayEnabled,
                            onCheckedChange = onToggleAutoRelay,
                            colors = SwitchDefaults.colors(
                                checkedThumbColor = LyraPalette.TextPrimary,
                                checkedTrackColor = LyraPalette.StatusSuccess
                            )
                        )
                    }
                }

                // Live Pixel Bluetooth + Network readiness pills
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    ReadinessPill(
                        icon = if (readiness.bluetoothEnabled) Icons.Rounded.BluetoothConnected else Icons.Rounded.BluetoothDisabled,
                        label = if (readiness.bluetoothEnabled) "Pixel BT · On" else "Pixel BT · Off",
                        ready = readiness.bluetoothEnabled,
                        showStatusSuffix = false,
                        modifier = Modifier.weight(1f)
                    )
                    ReadinessPill(
                        icon = if (readiness.internetAvailable) Icons.Rounded.CellTower else Icons.Rounded.SignalWifiOff,
                        label = readiness.uplinkLabel,
                        ready = readiness.internetAvailable,
                        showStatusSuffix = false,
                        modifier = Modifier.weight(1f)
                    )
                }

                // Unrestricted Battery / Doze Exemption pill for reliable locked-screen operation
                ReadinessPill(
                    icon = if (readiness.batteryUnrestricted) Icons.Rounded.CheckCircle else Icons.Rounded.BatteryChargingFull,
                    label = if (readiness.batteryUnrestricted) {
                        "Background · Unrestricted"
                    } else {
                        "Background · Tap to Exempt Doze"
                    },
                    ready = readiness.batteryUnrestricted,
                    showStatusSuffix = false,
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(12.dp))
                        .clickable(enabled = !readiness.batteryUnrestricted) {
                            onRequestBatteryUnrestricted()
                        }
                        .semantics {
                            contentDescription = if (readiness.batteryUnrestricted) {
                                "Background battery unrestricted"
                            } else {
                                "Tap to exempt app from Android Doze battery optimization"
                            }
                        }
                )

                Surface(
                    shape = RoundedCornerShape(10.dp),
                    color = LyraPalette.BgDeep.copy(alpha = 0.85f),
                    border = BorderStroke(1.dp, LyraPalette.BorderSubtle.copy(alpha = 0.8f)),
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Text(
                        text = "Runs in a persistent BLE 5.0 foreground service while locked (no hotspot or BT tethering needed). Keep Battery Unrestricted so Android Doze never pauses 5G voice relay.",
                        style = MaterialTheme.typography.bodySmall,
                        color = LyraPalette.TextSecondary,
                        modifier = Modifier.padding(horizontal = 10.dp, vertical = 8.dp)
                    )
                }
            }
        }

        // Quick AMOLED Companion Cards
        LyraCardSurface {
            Column(modifier = Modifier.padding(16.dp)) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Column {
                        Text(
                            text = "AMOLED Quick Cards",
                            style = MaterialTheme.typography.titleMedium,
                            color = LyraPalette.TextPrimary
                        )
                        Text(
                            text = "Push a glanceable card to the 1.75\" circular display",
                            style = MaterialTheme.typography.bodySmall,
                            color = LyraPalette.TextSecondary
                        )
                    }
                    if (state.activeCardPreview != null) {
                        OutlinedButton(
                            onClick = onDismissCard,
                            enabled = isConnected,
                            shape = RoundedCornerShape(10.dp),
                            contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp)
                        ) {
                            Text("Dismiss", style = MaterialTheme.typography.labelMedium)
                        }
                    }
                }

                Spacer(Modifier.height(12.dp))

                FlowRow(
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    QuickCardPill(
                        label = "Lunar & Sky",
                        accent = LyraPalette.LyraLavender,
                        enabled = isConnected,
                        onClick = {
                            onPushCard(
                                CardType.WEATHER_MOON,
                                "Tonight's Sky",
                                "Waxing Gibbous · 68°F",
                                "Clear stargazing · Vega zenith"
                            )
                        }
                    )
                    QuickCardPill(
                        label = "Lyra Star Map",
                        accent = LyraPalette.ModeGeminiPrimary,
                        enabled = isConnected,
                        onClick = {
                            onPushCard(
                                CardType.CONSTELLATION,
                                "Lyra Constellation",
                                "Vega · α Lyrae",
                                "Mag 0.03 · 25 light-years"
                            )
                        }
                    )
                    QuickCardPill(
                        label = "Antigravity Ping",
                        accent = LyraPalette.ModeAntigravityPrimary,
                        enabled = isConnected,
                        onClick = {
                            onPushCard(
                                CardType.TEXT,
                                "Antigravity Ready",
                                "All checks passing",
                                "Linked via Pixel 11 Pro Fold"
                            )
                        }
                    )
                }

                if (state.activeCardPreview != null) {
                    Spacer(Modifier.height(10.dp))
                    Surface(
                        shape = RoundedCornerShape(10.dp),
                        color = LyraPalette.BgDeep,
                        border = BorderStroke(1.dp, LyraPalette.LyraLavender.copy(alpha = 0.4f)),
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        Text(
                            text = "On Charm AMOLED: ${state.activeCardPreview}",
                            style = MaterialTheme.typography.bodySmall,
                            color = LyraPalette.LyraLavender,
                            modifier = Modifier.padding(10.dp)
                        )
                    }
                }
            }
        }

        // Hardware & BLE Telemetry Card
        LyraCardSurface {
            Column(modifier = Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text(
                    text = "Hardware Diagnostics",
                    style = MaterialTheme.typography.titleMedium,
                    color = LyraPalette.TextPrimary
                )
                HardwareStatRow(
                    icon = Icons.Rounded.Memory,
                    label = "Target Board",
                    value = "Waveshare ESP32-S3 AMOLED 1.75\""
                )
                HardwareStatRow(
                    icon = Icons.Rounded.Bluetooth,
                    label = "BLE GATT Service",
                    value = "6E400001-…-24DCCA9E"
                )
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(10.dp)
                ) {
                    ReadinessPill(
                        icon = Icons.Rounded.Mic,
                        label = "Mic Array",
                        ready = status.micReady,
                        modifier = Modifier.weight(1f)
                    )
                    ReadinessPill(
                        icon = Icons.AutoMirrored.Rounded.VolumeUp,
                        label = "Speaker",
                        ready = status.speakerReady,
                        modifier = Modifier.weight(1f)
                    )
                }
            }
        }
    }
}

@Composable
fun BridgeAvailabilityCard(
    state: LyraUiState,
    onRefresh: () -> Unit,
    onUpdateBridgeUrl: (String) -> Unit,
    modifier: Modifier = Modifier
) {
    val snapshot = state.bridgeStatus
    val tiers = snapshot.orderedTiers()
    var editingHost by rememberSaveable { mutableStateOf(false) }
    var hostDraft by remember(state.bridgeUrl) { mutableStateOf(state.bridgeUrl) }
    val focusManager = LocalFocusManager.current

    LyraCardSurface(
        modifier = modifier,
        borderColor = when {
            snapshot.reachable || snapshot.isDirectCloudOnly -> LyraPalette.ModeGeminiPrimary.copy(alpha = 0.42f)
            else -> LyraPalette.BorderSubtle
        }
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp)
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween
            ) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    modifier = Modifier.weight(1f)
                ) {
                    Box(
                        modifier = Modifier
                            .size(36.dp)
                            .clip(RoundedCornerShape(10.dp))
                            .background(
                                when {
                                    snapshot.reachable -> LyraPalette.StatusSuccess.copy(alpha = 0.16f)
                                    snapshot.isDirectCloudOnly -> LyraPalette.ModeGeminiPrimary.copy(alpha = 0.18f)
                                    else -> LyraPalette.BgDeep
                                }
                            ),
                        contentAlignment = Alignment.Center
                    ) {
                        Icon(
                            imageVector = if (snapshot.reachable || snapshot.isDirectCloudOnly) {
                                Icons.Rounded.CloudDone
                            } else {
                                Icons.Rounded.CloudOff
                            },
                            contentDescription = null,
                            tint = when {
                                snapshot.reachable -> LyraPalette.StatusSuccess
                                snapshot.isDirectCloudOnly -> LyraPalette.ModeGeminiPrimary
                                else -> LyraPalette.TextMuted
                            },
                            modifier = Modifier.size(19.dp)
                        )
                    }
                    Spacer(Modifier.width(10.dp))
                    Column {
                        Text(
                            text = "AI Models & Voice Bridge",
                            style = MaterialTheme.typography.titleMedium,
                            color = LyraPalette.TextPrimary
                        )
                        Text(
                            text = when {
                                snapshot.isTailscaleLink -> "Tailscale · ${snapshot.bridgeUrl.removePrefix("https://")}"
                                snapshot.reachable -> "LAN · ${snapshot.bridgeUrl.removePrefix("http://").removePrefix("https://")}"
                                snapshot.isDirectCloudOnly -> "Direct Cloud · Arch PC offline"
                                else -> "Arch PC / Tailscale offline · Unavailable"
                            },
                            style = MaterialTheme.typography.bodySmall,
                            color = when {
                                snapshot.reachable -> LyraPalette.StatusSuccess
                                snapshot.isDirectCloudOnly -> LyraPalette.ModeGeminiPrimary
                                else -> LyraPalette.TextMuted
                            },
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis
                        )
                    }
                }

                Row(verticalAlignment = Alignment.CenterVertically) {
                    OutlinedButton(
                        onClick = { editingHost = !editingHost },
                        shape = RoundedCornerShape(10.dp),
                        border = BorderStroke(1.dp, LyraPalette.BorderSubtle),
                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp)
                    ) {
                        Text(
                            text = if (editingHost) "Done" else "Host",
                            style = MaterialTheme.typography.labelMedium,
                            color = LyraPalette.TextSecondary
                        )
                    }
                    Spacer(Modifier.width(4.dp))
                    IconButton(
                        onClick = onRefresh,
                        enabled = !state.isBridgeRefreshing
                    ) {
                        Icon(
                            imageVector = Icons.Rounded.Refresh,
                            contentDescription = "Refresh Bridge Status",
                            tint = if (state.isBridgeRefreshing) LyraPalette.TextMuted else LyraPalette.LyraLavender
                        )
                    }
                }
            }

            if (editingHost) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    OutlinedTextField(
                        value = hostDraft,
                        onValueChange = { hostDraft = it },
                        label = { Text("Bridge URL") },
                        placeholder = { Text("http://192.168.1.100:8765") },
                        singleLine = true,
                        colors = lyraTextFieldColors(),
                        shape = RoundedCornerShape(12.dp),
                        modifier = Modifier.weight(1f)
                    )
                    Button(
                        onClick = {
                            focusManager.clearFocus()
                            onUpdateBridgeUrl(hostDraft)
                            editingHost = false
                        },
                        shape = RoundedCornerShape(12.dp),
                        colors = ButtonDefaults.buttonColors(
                            containerColor = LyraPalette.ModeGeminiPrimary,
                            contentColor = LyraPalette.TextPrimary
                        ),
                        contentPadding = PaddingValues(horizontal = 12.dp, vertical = 12.dp)
                    ) {
                        Text("Save", style = MaterialTheme.typography.labelLarge)
                    }
                }
            }

            if (tiers.isNotEmpty()) {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    tiers.chunked(2).forEach { rowTiers ->
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.spacedBy(8.dp)
                        ) {
                            rowTiers.forEach { tier ->
                                TierAvailabilityPill(
                                    tier = tier,
                                    modifier = Modifier.weight(1f)
                                )
                            }
                            if (rowTiers.size == 1) {
                                Spacer(Modifier.weight(1f))
                            }
                        }
                    }
                }

                snapshot.budget?.let { budget ->
                    Surface(
                        shape = RoundedCornerShape(12.dp),
                        color = LyraPalette.BgDeep.copy(alpha = 0.8f),
                        border = BorderStroke(
                            1.dp,
                            if (budget.capReached) {
                                LyraPalette.StatusWarning.copy(alpha = 0.55f)
                            } else {
                                LyraPalette.BorderSubtle
                            }
                        ),
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        Column(
                            modifier = Modifier.padding(horizontal = 10.dp, vertical = 8.dp),
                            verticalArrangement = Arrangement.spacedBy(6.dp)
                        ) {
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.SpaceBetween,
                                verticalAlignment = Alignment.CenterVertically
                            ) {
                                Text(
                                    text = "Monthly Spend Guard",
                                    style = MaterialTheme.typography.labelMedium,
                                    color = LyraPalette.TextSecondary
                                )
                                Text(
                                    text = String.format(
                                        "$%.2f / $%.2f%s",
                                        budget.estimatedMonthUsd,
                                        budget.monthlyCapUsd,
                                        if (budget.capReached) " · Cap Hit" else ""
                                    ),
                                    style = MaterialTheme.typography.labelMedium,
                                    color = if (budget.capReached) LyraPalette.StatusWarning else LyraPalette.LyraLavender,
                                    fontWeight = FontWeight.SemiBold
                                )
                            }
                            Box(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .height(5.dp)
                                    .clip(RoundedCornerShape(999.dp))
                                    .background(LyraPalette.BorderSubtle)
                            ) {
                                Box(
                                    modifier = Modifier
                                        .fillMaxWidth(budget.usageFraction)
                                        .height(5.dp)
                                        .clip(RoundedCornerShape(999.dp))
                                        .background(
                                            if (budget.capReached) LyraPalette.StatusWarning else LyraPalette.ModeGeminiPrimary
                                        )
                                )
                            }
                        }
                    }
                }
            } else {
                Surface(
                    shape = RoundedCornerShape(10.dp),
                    color = LyraPalette.BgDeep.copy(alpha = 0.78f),
                    border = BorderStroke(1.dp, LyraPalette.BorderSubtle.copy(alpha = 0.75f)),
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Text(
                        text = "Optional LAN bridge (${snapshot.bridgeUrl}) not reachable. Direct BLE charm controls continue working normally.",
                        style = MaterialTheme.typography.bodySmall,
                        color = LyraPalette.TextMuted,
                        modifier = Modifier.padding(horizontal = 10.dp, vertical = 8.dp)
                    )
                }
            }
        }
    }
}

@Composable
private fun TierAvailabilityPill(
    tier: TierAvailability,
    modifier: Modifier = Modifier
) {
    val available = tier.available
    val accent = when {
        !available -> LyraPalette.TextMuted
        tier.key == "gemma" -> LyraPalette.ModeGemmaPrimary
        tier.key == "antigravity" -> LyraPalette.ModeAntigravityPrimary
        tier.key.startsWith("tts_") -> LyraPalette.LyraLavender
        else -> LyraPalette.ModeGeminiPrimary
    }

    Surface(
        modifier = modifier
            .alpha(if (available) 1f else 0.52f)
            .semantics {
                contentDescription = "${tier.label}: ${if (available) "Ready" else "Unavailable (${tier.shortReason})"}"
            },
        shape = RoundedCornerShape(12.dp),
        color = if (available) LyraPalette.BgDeep.copy(alpha = 0.85f) else LyraPalette.BgDeep.copy(alpha = 0.5f),
        border = BorderStroke(
            1.dp,
            if (available) accent.copy(alpha = 0.45f) else LyraPalette.BorderSubtle.copy(alpha = 0.7f)
        )
    ) {
        Column(
            modifier = Modifier.padding(horizontal = 10.dp, vertical = 8.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp)
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween
            ) {
                Text(
                    text = tier.label,
                    style = MaterialTheme.typography.labelLarge.copy(fontSize = 12.sp),
                    color = if (available) LyraPalette.TextPrimary else LyraPalette.TextMuted,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f)
                )
                Spacer(Modifier.width(4.dp))
                Icon(
                    imageVector = if (available) Icons.Rounded.CheckCircle else Icons.Rounded.Block,
                    contentDescription = null,
                    tint = if (available) LyraPalette.StatusSuccess else LyraPalette.TextMuted,
                    modifier = Modifier.size(14.dp)
                )
            }
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(5.dp)
            ) {
                Surface(
                    shape = RoundedCornerShape(999.dp),
                    color = if (available) {
                        LyraPalette.StatusSuccess.copy(alpha = 0.18f)
                    } else {
                        LyraPalette.BorderSubtle.copy(alpha = 0.65f)
                    }
                ) {
                    Text(
                        text = tier.badgeText,
                        style = MaterialTheme.typography.labelSmall.copy(fontSize = 10.sp),
                        color = if (available) LyraPalette.StatusSuccess else LyraPalette.TextSecondary,
                        modifier = Modifier.padding(horizontal = 6.dp, vertical = 2.dp),
                        maxLines = 1
                    )
                }
                if (!available && tier.shortReason != "Unavailable") {
                    Text(
                        text = tier.shortReason,
                        style = MaterialTheme.typography.labelSmall.copy(fontSize = 10.sp),
                        color = LyraPalette.TextMuted,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis
                    )
                }
            }
        }
    }
}

@Composable
private fun QuickCardPill(
    label: String,
    accent: Color,
    enabled: Boolean,
    onClick: () -> Unit
) {
    Surface(
        shape = RoundedCornerShape(999.dp),
        color = accent.copy(alpha = 0.16f),
        border = BorderStroke(1.dp, accent.copy(alpha = 0.5f)),
        modifier = Modifier
            .clip(RoundedCornerShape(999.dp))
            .clickable(enabled = enabled, onClick = onClick)
    ) {
        Text(
            text = label,
            style = MaterialTheme.typography.labelLarge,
            color = LyraPalette.TextPrimary,
            modifier = Modifier.padding(horizontal = 14.dp, vertical = 8.dp)
        )
    }
}

@Composable
private fun HardwareStatRow(icon: ImageVector, label: String, value: String) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.SpaceBetween
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Icon(
                imageVector = icon,
                contentDescription = null,
                tint = LyraPalette.TextMuted,
                modifier = Modifier.size(16.dp)
            )
            Spacer(Modifier.width(8.dp))
            Text(
                text = label,
                style = MaterialTheme.typography.bodySmall,
                color = LyraPalette.TextSecondary
            )
        }
        Text(
            text = value,
            style = MaterialTheme.typography.labelSmall,
            color = LyraPalette.TextPrimary,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis
        )
    }
}

@Composable
private fun ReadinessPill(
    icon: ImageVector,
    label: String,
    ready: Boolean,
    showStatusSuffix: Boolean = true,
    modifier: Modifier = Modifier
) {
    val tint = if (ready) LyraPalette.StatusSuccess else LyraPalette.StatusWarning
    Surface(
        modifier = modifier,
        shape = RoundedCornerShape(12.dp),
        color = LyraPalette.BgDeep,
        border = BorderStroke(1.dp, tint.copy(alpha = 0.35f))
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 10.dp, vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically
        ) {
            Icon(icon, contentDescription = null, tint = tint, modifier = Modifier.size(16.dp))
            Spacer(Modifier.width(6.dp))
            Text(
                text = if (showStatusSuffix) "$label · ${if (ready) "Ready" else "Standby"}" else label,
                style = MaterialTheme.typography.labelMedium,
                color = LyraPalette.TextPrimary,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis
            )
        }
    }
}

@Composable
fun WifiSyncPane(
    state: LyraUiState,
    onAddWifi: (ssid: String, password: String) -> Unit,
    onRemoveWifi: (ssid: String) -> Unit,
    modifier: Modifier = Modifier
) {
    var ssid by rememberSaveable { mutableStateOf("") }
    var password by rememberSaveable { mutableStateOf("") }
    var showPassword by rememberSaveable { mutableStateOf(false) }
    val focusManager = LocalFocusManager.current
    val isConnected = state.connectionState == ConnectionState.CONNECTED

    Column(
        modifier = modifier.fillMaxWidth(),
        verticalArrangement = Arrangement.spacedBy(14.dp)
    ) {
        // Add Wi-Fi Credentials Card
        LyraCardSurface {
            Column(modifier = Modifier.padding(16.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Icon(
                        imageVector = Icons.Rounded.Wifi,
                        contentDescription = null,
                        tint = LyraPalette.ModeGeminiPrimary,
                        modifier = Modifier.size(20.dp)
                    )
                    Spacer(Modifier.width(8.dp))
                    Text(
                        text = "Add Wi-Fi Network to Charm",
                        style = MaterialTheme.typography.titleMedium,
                        color = LyraPalette.TextPrimary
                    )
                }
                Spacer(Modifier.height(4.dp))
                Text(
                    text = "Sync SSID & password securely over BLE GATT so your Lyra Charm connects autonomously.",
                    style = MaterialTheme.typography.bodySmall,
                    color = LyraPalette.TextSecondary
                )

                Spacer(Modifier.height(14.dp))

                OutlinedTextField(
                    value = ssid,
                    onValueChange = { ssid = it },
                    label = { Text("Network Name (SSID)") },
                    placeholder = { Text("e.g. PixelTestNet") },
                    singleLine = true,
                    leadingIcon = {
                        Icon(Icons.Rounded.Wifi, contentDescription = null, tint = LyraPalette.TextSecondary)
                    },
                    keyboardOptions = KeyboardOptions(imeAction = ImeAction.Next),
                    colors = lyraTextFieldColors(),
                    shape = RoundedCornerShape(12.dp),
                    modifier = Modifier
                        .fillMaxWidth()
                        .semantics { contentDescription = "Wi-Fi SSID Input" }
                )

                Spacer(Modifier.height(10.dp))

                OutlinedTextField(
                    value = password,
                    onValueChange = { password = it },
                    label = { Text("Wi-Fi Password") },
                    placeholder = { Text("WPA2 / WPA3 passphrase") },
                    singleLine = true,
                    leadingIcon = {
                        Icon(Icons.Rounded.Lock, contentDescription = null, tint = LyraPalette.TextSecondary)
                    },
                    trailingIcon = {
                        IconButton(onClick = { showPassword = !showPassword }) {
                            Icon(
                                imageVector = if (showPassword) Icons.Rounded.VisibilityOff else Icons.Rounded.Visibility,
                                contentDescription = if (showPassword) "Hide password" else "Show password",
                                tint = LyraPalette.TextSecondary
                            )
                        }
                    },
                    visualTransformation = if (showPassword) VisualTransformation.None else PasswordVisualTransformation(),
                    keyboardOptions = KeyboardOptions(
                        keyboardType = KeyboardType.Password,
                        imeAction = ImeAction.Done
                    ),
                    colors = lyraTextFieldColors(),
                    shape = RoundedCornerShape(12.dp),
                    modifier = Modifier
                        .fillMaxWidth()
                        .semantics { contentDescription = "Wi-Fi Password Input" }
                )

                Spacer(Modifier.height(14.dp))

                Button(
                    onClick = {
                        val targetSsid = ssid.trim()
                        if (targetSsid.isNotEmpty()) {
                            focusManager.clearFocus()
                            onAddWifi(targetSsid, password)
                            ssid = ""
                            password = ""
                        }
                    },
                    enabled = isConnected && ssid.isNotBlank() && !state.isBusy,
                    shape = RoundedCornerShape(12.dp),
                    colors = ButtonDefaults.buttonColors(
                        containerColor = LyraPalette.ModeGeminiPrimary,
                        contentColor = LyraPalette.TextPrimary
                    ),
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(48.dp)
                ) {
                    Text(
                        text = "Sync Wi-Fi to Lyra Charm",
                        style = MaterialTheme.typography.labelLarge
                    )
                }
            }
        }

        // Saved Wi-Fi Networks List
        LyraCardSurface {
            Column(modifier = Modifier.padding(16.dp)) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        text = "Saved on Lyra Charm",
                        style = MaterialTheme.typography.titleMedium,
                        color = LyraPalette.TextPrimary
                    )
                    Surface(
                        shape = RoundedCornerShape(999.dp),
                        color = LyraPalette.BgDeep,
                        border = BorderStroke(1.dp, LyraPalette.BorderSubtle)
                    ) {
                        Text(
                            text = "${state.wifiNetworks.size} / ${LyraProtocol.MAX_WIFI_NETWORKS}",
                            style = MaterialTheme.typography.labelMedium,
                            color = LyraPalette.LyraLavender,
                            modifier = Modifier.padding(horizontal = 10.dp, vertical = 4.dp)
                        )
                    }
                }

                Spacer(Modifier.height(12.dp))

                if (state.wifiNetworks.isEmpty()) {
                    Text(
                        text = "No Wi-Fi credentials stored on device yet.",
                        style = MaterialTheme.typography.bodySmall,
                        color = LyraPalette.TextMuted,
                        modifier = Modifier.padding(vertical = 8.dp)
                    )
                } else {
                    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        state.wifiNetworks.forEach { entry ->
                            WifiNetworkRow(
                                entry = entry,
                                enabled = isConnected,
                                onRemove = { onRemoveWifi(entry.ssid) }
                            )
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun WifiNetworkRow(
    entry: WifiNetworkEntry,
    enabled: Boolean,
    onRemove: () -> Unit
) {
    Surface(
        shape = RoundedCornerShape(14.dp),
        color = LyraPalette.BgDeep.copy(alpha = 0.78f),
        border = BorderStroke(
            1.dp,
            if (entry.connected) LyraPalette.StatusSuccess.copy(alpha = 0.45f) else LyraPalette.BorderSubtle
        )
    ) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 12.dp, vertical = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween
        ) {
            Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.weight(1f)) {
                Icon(
                    imageVector = Icons.Rounded.SignalWifi4Bar,
                    contentDescription = null,
                    tint = if (entry.connected) LyraPalette.StatusSuccess else LyraPalette.TextSecondary,
                    modifier = Modifier.size(20.dp)
                )
                Spacer(Modifier.width(10.dp))
                Column {
                    Text(
                        text = entry.ssid,
                        style = MaterialTheme.typography.titleMedium,
                        color = LyraPalette.TextPrimary,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis
                    )
                    val meta = buildString {
                        append(if (entry.connected) "Active on charm" else "Saved credential")
                        entry.rssi?.let { append(" · ${it} dBm") }
                    }
                    Text(
                        text = meta,
                        style = MaterialTheme.typography.bodySmall,
                        color = if (entry.connected) LyraPalette.StatusSuccess else LyraPalette.TextMuted
                    )
                }
            }

            IconButton(
                onClick = onRemove,
                enabled = enabled
            ) {
                Icon(
                    imageVector = Icons.Rounded.DeleteOutline,
                    contentDescription = "Remove ${entry.ssid}",
                    tint = LyraPalette.StatusDanger
                )
            }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun StyleSettingsPane(
    state: LyraUiState,
    onUpdateSettings: (LyraSettingsUpdate) -> Unit,
    modifier: Modifier = Modifier
) {
    val status = state.status
    val isConnected = state.connectionState == ConnectionState.CONNECTED

    var sleepTimeout by remember(status.sleepTimeoutSec) { mutableFloatStateOf(status.sleepTimeoutSec.toFloat()) }
    var cardTimeout by remember(status.cardTimeoutSec) { mutableFloatStateOf(status.cardTimeoutSec.toFloat()) }
    var brightness by remember(status.brightnessPct) { mutableFloatStateOf(status.brightnessPct.toFloat()) }

    val gemmaSwatches = listOf("#10B981", "#2DD4BF", "#22C55E", "#06B6D4")
    val geminiSwatches = listOf("#4285F4", "#A855F7", "#6366F1", "#38BDF8")
    val antigravitySwatches = listOf("#F59E0B", "#EC4899", "#FB7185", "#FDE047")

    Column(
        modifier = modifier.fillMaxWidth(),
        verticalArrangement = Arrangement.spacedBy(14.dp)
    ) {
        // Aura Ring Colors Card
        LyraCardSurface {
            Column(modifier = Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Icon(
                        imageVector = Icons.Rounded.Palette,
                        contentDescription = null,
                        tint = LyraPalette.LyraLavender,
                        modifier = Modifier.size(20.dp)
                    )
                    Spacer(Modifier.width(8.dp))
                    Text(
                        text = "Mode Aura Ring Colors",
                        style = MaterialTheme.typography.titleMedium,
                        color = LyraPalette.TextPrimary
                    )
                }

                ColorSwatchRow(
                    title = "Local Gemma",
                    currentHex = status.colors.gemma,
                    swatches = gemmaSwatches,
                    enabled = isConnected,
                    onPick = { hex -> onUpdateSettings(LyraSettingsUpdate(colorGemma = hex)) }
                )
                ColorSwatchRow(
                    title = "Gemini AI Pro",
                    currentHex = status.colors.gemini,
                    swatches = geminiSwatches,
                    enabled = isConnected,
                    onPick = { hex -> onUpdateSettings(LyraSettingsUpdate(colorGemini = hex)) }
                )
                ColorSwatchRow(
                    title = "Antigravity",
                    currentHex = status.colors.antigravity,
                    swatches = antigravitySwatches,
                    enabled = isConnected,
                    onPick = { hex -> onUpdateSettings(LyraSettingsUpdate(colorAntigravity = hex)) }
                )
            }
        }

        // Display Typography & Sliders Card
        LyraCardSurface {
            Column(modifier = Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Icon(
                        imageVector = Icons.Rounded.BrightnessHigh,
                        contentDescription = null,
                        tint = LyraPalette.LyraGold,
                        modifier = Modifier.size(20.dp)
                    )
                    Spacer(Modifier.width(8.dp))
                    Text(
                        text = "AMOLED Display & Sleep",
                        style = MaterialTheme.typography.titleMedium,
                        color = LyraPalette.TextPrimary
                    )
                }

                Text(
                    text = "Display Font Style",
                    style = MaterialTheme.typography.labelLarge,
                    color = LyraPalette.TextSecondary
                )

                FlowRow(
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalArrangement = Arrangement.spacedBy(6.dp)
                ) {
                    FontStyleOption.entries.forEach { font ->
                        val selected = status.fontStyleEnum == font
                        FilterChip(
                            selected = selected,
                            onClick = { onUpdateSettings(LyraSettingsUpdate(fontStyle = font)) },
                            enabled = isConnected,
                            label = { Text(font.displayName) },
                            colors = FilterChipDefaults.filterChipColors(
                                selectedContainerColor = LyraPalette.ModeGeminiPrimary.copy(alpha = 0.25f),
                                selectedLabelColor = LyraPalette.TextPrimary,
                                labelColor = LyraPalette.TextSecondary
                            )
                        )
                    }
                }

                SettingSliderRow(
                    label = "OLED Sleep Timeout",
                    valueText = "${sleepTimeout.roundToInt()} sec",
                    value = sleepTimeout,
                    valueRange = 30f..300f,
                    enabled = isConnected,
                    onValueChange = { sleepTimeout = it },
                    onValueChangeFinished = {
                        onUpdateSettings(LyraSettingsUpdate(sleepTimeoutSec = sleepTimeout.roundToInt()))
                    }
                )

                SettingSliderRow(
                    label = "Card Auto-Dismiss",
                    valueText = "${cardTimeout.roundToInt()} sec",
                    value = cardTimeout,
                    valueRange = 3f..20f,
                    enabled = isConnected,
                    onValueChange = { cardTimeout = it },
                    onValueChangeFinished = {
                        onUpdateSettings(LyraSettingsUpdate(cardTimeoutSec = cardTimeout.roundToInt()))
                    }
                )

                SettingSliderRow(
                    label = "AMOLED Brightness",
                    valueText = "${brightness.roundToInt()}%",
                    value = brightness,
                    valueRange = 15f..100f,
                    enabled = isConnected,
                    onValueChange = { brightness = it },
                    onValueChangeFinished = {
                        onUpdateSettings(LyraSettingsUpdate(brightnessPct = brightness.roundToInt()))
                    }
                )
            }
        }
    }
}

@Composable
private fun ColorSwatchRow(
    title: String,
    currentHex: String,
    swatches: List<String>,
    enabled: Boolean,
    onPick: (String) -> Unit
) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.SpaceBetween
    ) {
        Text(
            text = title,
            style = MaterialTheme.typography.bodyMedium,
            color = LyraPalette.TextSecondary
        )
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            swatches.forEach { hex ->
                val color = LyraPalette.parseHexColor(hex, LyraPalette.LyraLavender)
                val selected = currentHex.equals(hex, ignoreCase = true)
                Box(
                    modifier = Modifier
                        .size(28.dp)
                        .clip(CircleShape)
                        .background(color)
                        .border(
                            width = if (selected) 2.5.dp else 1.dp,
                            color = if (selected) LyraPalette.TextPrimary else LyraPalette.BorderSubtle,
                            shape = CircleShape
                        )
                        .clickable(enabled = enabled) { onPick(hex) }
                        .semantics { contentDescription = "$title color $hex" }
                )
            }
        }
    }
}

@Composable
private fun SettingSliderRow(
    label: String,
    valueText: String,
    value: Float,
    valueRange: ClosedFloatingPointRange<Float>,
    enabled: Boolean,
    onValueChange: (Float) -> Unit,
    onValueChangeFinished: () -> Unit
) {
    Column {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween
        ) {
            Text(
                text = label,
                style = MaterialTheme.typography.bodyMedium,
                color = LyraPalette.TextSecondary
            )
            Text(
                text = valueText,
                style = MaterialTheme.typography.labelLarge,
                color = LyraPalette.LyraLavender
            )
        }
        Slider(
            value = value,
            onValueChange = onValueChange,
            onValueChangeFinished = onValueChangeFinished,
            valueRange = valueRange,
            enabled = enabled,
            colors = SliderDefaults.colors(
                thumbColor = LyraPalette.LyraLavender,
                activeTrackColor = LyraPalette.ModeGeminiPrimary,
                inactiveTrackColor = LyraPalette.BorderSubtle
            )
        )
    }
}

@Composable
fun LogsPane(
    state: LyraUiState,
    onSelectFilter: (LogLevel?) -> Unit,
    onClearLogs: () -> Unit,
    modifier: Modifier = Modifier
) {
    Column(
        modifier = modifier.fillMaxWidth(),
        verticalArrangement = Arrangement.spacedBy(12.dp)
    ) {
        LyraCardSurface {
            Column(modifier = Modifier.padding(14.dp)) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Icon(
                            imageVector = Icons.Rounded.GraphicEq,
                            contentDescription = null,
                            tint = LyraPalette.LyraLavender,
                            modifier = Modifier.size(18.dp)
                        )
                        Spacer(Modifier.width(8.dp))
                        Text(
                            text = "BLE & Protocol Diagnostics",
                            style = MaterialTheme.typography.titleMedium,
                            color = LyraPalette.TextPrimary
                        )
                    }
                    IconButton(onClick = onClearLogs) {
                        Icon(
                            imageVector = Icons.Rounded.DeleteSweep,
                            contentDescription = "Clear Logs",
                            tint = LyraPalette.TextSecondary
                        )
                    }
                }

                Spacer(Modifier.height(8.dp))

                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .horizontalScroll(rememberScrollState()),
                    horizontalArrangement = Arrangement.spacedBy(6.dp)
                ) {
                    FilterChip(
                        selected = state.selectedLogLevel == null,
                        onClick = { onSelectFilter(null) },
                        label = { Text("All (${state.logs.size})") }
                    )
                    LogLevel.entries.forEach { level ->
                        FilterChip(
                            selected = state.selectedLogLevel == level,
                            onClick = { onSelectFilter(level) },
                            label = { Text(level.shortLabel) }
                        )
                    }
                }

                Spacer(Modifier.height(10.dp))

                Surface(
                    shape = RoundedCornerShape(12.dp),
                    color = LyraPalette.BgDeep,
                    border = BorderStroke(1.dp, LyraPalette.BorderSubtle),
                    modifier = Modifier.fillMaxWidth()
                ) {
                    val entries = state.filteredLogs
                    if (entries.isEmpty()) {
                        Text(
                            text = "No log events matching filter.",
                            style = MaterialTheme.typography.bodySmall,
                            color = LyraPalette.TextMuted,
                            modifier = Modifier.padding(14.dp)
                        )
                    } else {
                        Column(
                            modifier = Modifier.padding(10.dp),
                            verticalArrangement = Arrangement.spacedBy(6.dp)
                        ) {
                            entries.take(60).forEach { entry ->
                                LogLineRow(entry)
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun LogLineRow(entry: LogEntry) {
    val levelColor = when (entry.level) {
        LogLevel.DEBUG -> LyraPalette.TextMuted
        LogLevel.INFO -> LyraPalette.ModeGemmaSecondary
        LogLevel.WARN -> LyraPalette.StatusWarning
        LogLevel.ERROR -> LyraPalette.StatusDanger
    }
    Row(
        modifier = Modifier.fillMaxWidth(),
        verticalAlignment = Alignment.Top
    ) {
        Text(
            text = entry.formattedTime,
            fontFamily = FontFamily.Monospace,
            fontSize = 11.sp,
            color = LyraPalette.TextMuted
        )
        Spacer(Modifier.width(6.dp))
        Text(
            text = entry.level.shortLabel,
            fontFamily = FontFamily.Monospace,
            fontSize = 11.sp,
            fontWeight = FontWeight.Bold,
            color = levelColor
        )
        Spacer(Modifier.width(6.dp))
        Text(
            text = "[${entry.tag}] ${entry.message}",
            fontFamily = FontFamily.Monospace,
            fontSize = 11.sp,
            lineHeight = 15.sp,
            color = LyraPalette.TextPrimary,
            modifier = Modifier.weight(1f)
        )
    }
}

@Composable
private fun lyraTextFieldColors() = OutlinedTextFieldDefaults.colors(
    focusedTextColor = LyraPalette.TextPrimary,
    unfocusedTextColor = LyraPalette.TextPrimary,
    focusedBorderColor = LyraPalette.BorderFocus,
    unfocusedBorderColor = LyraPalette.BorderSubtle,
    focusedLabelColor = LyraPalette.LyraLavender,
    unfocusedLabelColor = LyraPalette.TextSecondary,
    cursorColor = LyraPalette.LyraLavender,
    focusedContainerColor = LyraPalette.BgDeep,
    unfocusedContainerColor = LyraPalette.BgDeep
)
