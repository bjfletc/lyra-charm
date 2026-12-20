package com.lyracharm.companion.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.Palette
import androidx.compose.material.icons.rounded.Terminal
import androidx.compose.material.icons.rounded.Wifi
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.NavigationBarItemDefaults
import androidx.compose.material3.NavigationRail
import androidx.compose.material3.NavigationRailItem
import androidx.compose.material3.NavigationRailItemDefaults
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Snackbar
import androidx.compose.material3.SnackbarDuration
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.material3.VerticalDivider
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.lyracharm.companion.bluetooth.ConnectionState
import com.lyracharm.companion.theme.LyraPalette

private fun tabIcon(tab: LyraTab): ImageVector = when (tab) {
    LyraTab.HOME -> Icons.Rounded.AutoAwesome
    LyraTab.WIFI -> Icons.Rounded.Wifi
    LyraTab.STYLE -> Icons.Rounded.Palette
    LyraTab.LOGS -> Icons.Rounded.Terminal
}

@Composable
fun LyraApp(
    viewModel: LyraViewModel,
    onRequestBlePermissions: () -> Unit,
    onSyncBridgeService: (shouldRun: Boolean, isActiveRelay: Boolean, isConnected: Boolean, modeLabel: String) -> Unit,
    onRequestBatteryUnrestricted: () -> Unit = {}
) {
    val state by viewModel.uiState.collectAsStateWithLifecycle()
    val snackbarHostState = remember { SnackbarHostState() }
    val shouldRunService = state.bridgeActive || state.autoRelayEnabled
    val isConnected = state.connectionState == ConnectionState.CONNECTED

    LaunchedEffect(shouldRunService, state.bridgeActive, isConnected, state.status.activeMode) {
        val modeLabel = state.status.modeEnum.displayName
        onSyncBridgeService(shouldRunService, state.bridgeActive, isConnected, modeLabel)
    }

    LaunchedEffect(state.snackbarMessage) {
        val message = state.snackbarMessage
        if (!message.isNullOrBlank()) {
            snackbarHostState.showSnackbar(
                message = message,
                duration = SnackbarDuration.Short
            )
            viewModel.consumeSnackbar()
        }
    }

    val handleReconnect: () -> Unit = {
        onRequestBlePermissions()
        viewModel.reconnect()
    }

    val handleBridgeToggle: (Boolean) -> Unit = { enable ->
        viewModel.setBridgeActive(enable)
    }

    BoxWithConstraints(
        modifier = Modifier
            .fillMaxSize()
            .background(LyraPalette.BgDeep)
            .statusBarsPadding()
    ) {
        val isExpanded = maxWidth >= 600.dp

        Scaffold(
            containerColor = LyraPalette.BgDeep,
            topBar = {
                LyraTopBar(
                    state = state,
                    isExpanded = isExpanded
                )
            },
            snackbarHost = {
                SnackbarHost(hostState = snackbarHostState) { data ->
                    Snackbar(
                        snackbarData = data,
                        containerColor = LyraPalette.BgCardElevated,
                        contentColor = LyraPalette.TextPrimary
                    )
                }
            },
            bottomBar = {
                if (!isExpanded) {
                    NavigationBar(
                        containerColor = LyraPalette.BgSurface,
                        tonalElevation = 0.dp
                    ) {
                        LyraTab.entries.forEach { tab ->
                            NavigationBarItem(
                                selected = state.selectedTab == tab,
                                onClick = { viewModel.selectTab(tab) },
                                icon = { Icon(tabIcon(tab), contentDescription = tab.label) },
                                label = {
                                    Text(
                                        text = tab.label,
                                        style = MaterialTheme.typography.labelMedium
                                    )
                                },
                                colors = NavigationBarItemDefaults.colors(
                                    selectedIconColor = LyraPalette.LyraLavender,
                                    selectedTextColor = LyraPalette.LyraLavender,
                                    unselectedIconColor = LyraPalette.TextMuted,
                                    unselectedTextColor = LyraPalette.TextMuted,
                                    indicatorColor = LyraPalette.BgCardElevated
                                )
                            )
                        }
                    }
                }
            }
        ) { innerPadding ->
            if (isExpanded) {
                // Unfolded Pixel 11 Pro Fold Two-Pane Layout + NavigationRail
                Row(
                    modifier = Modifier
                        .fillMaxSize()
                        .padding(innerPadding)
                ) {
                    NavigationRail(
                        containerColor = LyraPalette.BgSurface,
                        modifier = Modifier.fillMaxHeight()
                    ) {
                        Spacer(Modifier.height(12.dp))
                        LyraTab.entries.forEach { tab ->
                            NavigationRailItem(
                                selected = state.selectedTab == tab,
                                onClick = { viewModel.selectTab(tab) },
                                icon = { Icon(tabIcon(tab), contentDescription = tab.label) },
                                label = {
                                    Text(
                                        text = tab.label,
                                        style = MaterialTheme.typography.labelMedium
                                    )
                                },
                                colors = NavigationRailItemDefaults.colors(
                                    selectedIconColor = LyraPalette.LyraLavender,
                                    selectedTextColor = LyraPalette.LyraLavender,
                                    unselectedIconColor = LyraPalette.TextMuted,
                                    unselectedTextColor = LyraPalette.TextMuted,
                                    indicatorColor = LyraPalette.BgCardElevated
                                )
                            )
                        }
                    }

                    VerticalDivider(color = LyraPalette.BorderSubtle.copy(alpha = 0.65f))

                    // Left Pane: Persistent Live Lyra Charm Hero Card
                    Column(
                        modifier = Modifier
                            .weight(0.45f)
                            .fillMaxHeight()
                            .verticalScroll(rememberScrollState())
                            .padding(16.dp),
                        verticalArrangement = Arrangement.spacedBy(14.dp)
                    ) {
                        LyraHeroCard(
                            state = state,
                            onSelectMode = viewModel::setMode,
                            onToggleSleepWake = viewModel::toggleSleepWake,
                            onReconnect = handleReconnect,
                            onReboot = viewModel::reboot,
                            onShutdown = viewModel::shutdown
                        )
                    }

                    // Right Pane: Active Workspace (Overview / Wi-Fi / Style / Logs)
                    Column(
                        modifier = Modifier
                            .weight(0.55f)
                            .fillMaxHeight()
                            .verticalScroll(rememberScrollState())
                            .padding(top = 16.dp, end = 16.dp, bottom = 16.dp),
                        verticalArrangement = Arrangement.spacedBy(14.dp)
                    ) {
                        WorkspacePaneContent(
                            state = state,
                            viewModel = viewModel,
                            onToggleBridge = handleBridgeToggle,
                            onRequestBatteryUnrestricted = onRequestBatteryUnrestricted
                        )
                    }
                }
            } else {
                // Folded Cover Screen: Single-column scrollable layout
                Column(
                    modifier = Modifier
                        .fillMaxSize()
                        .padding(innerPadding)
                        .verticalScroll(rememberScrollState())
                        .padding(14.dp),
                    verticalArrangement = Arrangement.spacedBy(14.dp)
                ) {
                    if (state.selectedTab == LyraTab.HOME) {
                        LyraHeroCard(
                            state = state,
                            onSelectMode = viewModel::setMode,
                            onToggleSleepWake = viewModel::toggleSleepWake,
                            onReconnect = handleReconnect,
                            onReboot = viewModel::reboot,
                            onShutdown = viewModel::shutdown
                        )
                    }
                    WorkspacePaneContent(
                        state = state,
                        viewModel = viewModel,
                        onToggleBridge = handleBridgeToggle,
                        onRequestBatteryUnrestricted = onRequestBatteryUnrestricted
                    )
                    Spacer(Modifier.height(8.dp))
                }
            }
        }
    }
}

@Composable
private fun WorkspacePaneContent(
    state: LyraUiState,
    viewModel: LyraViewModel,
    onToggleBridge: (Boolean) -> Unit,
    onRequestBatteryUnrestricted: () -> Unit
) {
    when (state.selectedTab) {
        LyraTab.HOME -> OverviewPane(
            state = state,
            onToggleBridge = onToggleBridge,
            onToggleAutoRelay = viewModel::setAutoRelayEnabled,
            onRequestBatteryUnrestricted = onRequestBatteryUnrestricted,
            onPushCard = viewModel::pushQuickCard,
            onDismissCard = viewModel::dismissCard,
            onRefreshBridgeStatus = viewModel::refreshBridgeStatus,
            onUpdateBridgeUrl = viewModel::updateBridgeUrl
        )
        LyraTab.WIFI -> WifiSyncPane(
            state = state,
            onAddWifi = viewModel::addWifiNetwork,
            onRemoveWifi = viewModel::removeWifiNetwork
        )
        LyraTab.STYLE -> StyleSettingsPane(
            state = state,
            onUpdateSettings = viewModel::updateSettings
        )
        LyraTab.LOGS -> LogsPane(
            state = state,
            onSelectFilter = viewModel::setLogFilter,
            onClearLogs = viewModel::clearLogs
        )
    }
}
