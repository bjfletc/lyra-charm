package com.lyracharm.companion.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.viewModelScope
import com.lyracharm.companion.bluetooth.ConnectionState
import com.lyracharm.companion.bluetooth.LyraBleTransport
import com.lyracharm.companion.bluetooth.TransportMode
import com.lyracharm.companion.logging.LogEntry
import com.lyracharm.companion.logging.LogLevel
import com.lyracharm.companion.logging.LyraLogger
import com.lyracharm.companion.network.BridgeBackendsSnapshot
import com.lyracharm.companion.network.BridgeStatusFetcher
import com.lyracharm.companion.protocol.CardType
import com.lyracharm.companion.protocol.LyraMode
import com.lyracharm.companion.protocol.LyraSettingsUpdate
import com.lyracharm.companion.protocol.LyraStatus
import com.lyracharm.companion.protocol.WifiNetworkEntry
import com.lyracharm.companion.service.LyraRelayRuntime
import com.lyracharm.companion.service.PixelRelayReadiness
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

enum class LyraTab(val label: String) {
    HOME("Home"),
    WIFI("Wi-Fi"),
    STYLE("Style"),
    LOGS("Logs")
}

data class LyraUiState(
    val selectedTab: LyraTab = LyraTab.HOME,
    val transportMode: TransportMode = TransportMode.REAL_BLE,
    val connectionState: ConnectionState = ConnectionState.DISCONNECTED,
    val status: LyraStatus = LyraStatus(),
    val wifiNetworks: List<WifiNetworkEntry> = emptyList(),
    val logs: List<LogEntry> = emptyList(),
    val selectedLogLevel: LogLevel? = null,
    val rebootCountdownSec: Int? = null,
    val activeCardPreview: String? = null,
    val lastError: String? = null,
    val snackbarMessage: String? = null,
    val bridgeActive: Boolean = false,
    val autoRelayEnabled: Boolean = true,
    val relayAutoActivated: Boolean = false,
    val manualRelayPauseInOfflineSession: Boolean = false,
    val relayReadiness: PixelRelayReadiness = PixelRelayReadiness(),
    val bridgeUrl: String = BridgeBackendsSnapshot.DEFAULT_BRIDGE_URL,
    val bridgeStatus: BridgeBackendsSnapshot = BridgeBackendsSnapshot.offline(),
    val isBridgeRefreshing: Boolean = false,
    val isBusy: Boolean = false
) {
    val filteredLogs: List<LogEntry>
        get() {
            val filtered = if (selectedLogLevel == null) logs else logs.filter { it.level == selectedLogLevel }
            return filtered.asReversed()
        }
}

class LyraViewModel(
    private val transport: LyraBleTransport,
    private val logger: LyraLogger = LyraLogger.shared,
    private val bridgeFetcher: BridgeStatusFetcher? = null,
    autoConnectOnStart: Boolean = true,
    enableBridgePolling: Boolean = false,
    private val bridgePollIntervalMs: Long = DEFAULT_BRIDGE_POLL_MS,
    initialAutoRelayEnabled: Boolean = true,
    private val onAutoRelayEnabledChanged: ((Boolean) -> Unit)? = null,
    private val autoRelayPauseDebounceMs: Long = DEFAULT_AUTO_RELAY_PAUSE_DEBOUNCE_MS,
    private val closeTransportOnClear: Boolean = true,
    private val relayRuntime: LyraRelayRuntime? = null
) : ViewModel() {

    private var activeTransport: LyraBleTransport = transport
    private var observerJobs: List<Job> = emptyList()
    private var runtimeObserverJobs: List<Job> = emptyList()
    private var bridgePollJob: Job? = null
    private var autoRelayPauseJob: Job? = null

    private val _uiState = MutableStateFlow(
        LyraUiState(
            transportMode = activeTransport.mode,
            autoRelayEnabled = relayRuntime?.autoRelayEnabled?.value ?: initialAutoRelayEnabled
        )
    )
    val uiState: StateFlow<LyraUiState> = _uiState.asStateFlow()

    init {
        viewModelScope.launch {
            logger.entries.collect { entries ->
                _uiState.update { it.copy(logs = entries) }
            }
        }
        bindTransport(activeTransport)
        if (relayRuntime != null) {
            bindRelayRuntime(relayRuntime)
            relayRuntime.ensureStarted(autoConnect = autoConnectOnStart)
        } else {
            if (autoConnectOnStart) {
                connect()
            }
            if (enableBridgePolling && bridgeFetcher != null) {
                startBridgePolling()
            }
        }
    }

    private fun bindRelayRuntime(runtime: LyraRelayRuntime) {
        runtimeObserverJobs.forEach { it.cancel() }
        _uiState.update {
            it.copy(
                bridgeUrl = runtime.bridgeUrl.value,
                bridgeStatus = runtime.bridgeStatus.value,
                isBridgeRefreshing = runtime.isBridgeRefreshing.value,
                bridgeActive = runtime.bridgeActive.value,
                autoRelayEnabled = runtime.autoRelayEnabled.value,
                relayAutoActivated = runtime.relayAutoActivated.value,
                manualRelayPauseInOfflineSession = runtime.manualRelayPauseInOfflineSession.value
            )
        }
        runtimeObserverJobs = listOf(
            viewModelScope.launch { runtime.bridgeUrl.collect { v -> _uiState.update { it.copy(bridgeUrl = v) } } },
            viewModelScope.launch { runtime.bridgeStatus.collect { v -> _uiState.update { it.copy(bridgeStatus = v) } } },
            viewModelScope.launch { runtime.isBridgeRefreshing.collect { v -> _uiState.update { it.copy(isBridgeRefreshing = v) } } },
            viewModelScope.launch { runtime.bridgeActive.collect { v -> _uiState.update { it.copy(bridgeActive = v) } } },
            viewModelScope.launch { runtime.autoRelayEnabled.collect { v -> _uiState.update { it.copy(autoRelayEnabled = v) } } },
            viewModelScope.launch { runtime.relayAutoActivated.collect { v -> _uiState.update { it.copy(relayAutoActivated = v) } } },
            viewModelScope.launch {
                runtime.manualRelayPauseInOfflineSession.collect { v ->
                    _uiState.update { it.copy(manualRelayPauseInOfflineSession = v) }
                }
            }
        )
    }

    private fun bindTransport(transport: LyraBleTransport) {
        observerJobs.forEach { it.cancel() }
        activeTransport = transport
        _uiState.update {
            it.copy(
                transportMode = transport.mode,
                connectionState = transport.connectionState.value,
                status = transport.status.value,
                wifiNetworks = transport.wifiNetworks.value,
                lastError = transport.lastError.value,
                rebootCountdownSec = transport.rebootCountdownSec.value,
                activeCardPreview = transport.activeCardPreview.value
            )
        }
        observerJobs = listOf(
            viewModelScope.launch {
                transport.connectionState.collect { state ->
                    _uiState.update { it.copy(connectionState = state) }
                    if (relayRuntime == null) evaluateAutoRelay()
                }
            },
            viewModelScope.launch {
                transport.status.collect { status ->
                    _uiState.update { it.copy(status = status) }
                    if (relayRuntime == null) evaluateAutoRelay()
                }
            },
            viewModelScope.launch {
                transport.wifiNetworks.collect { list ->
                    _uiState.update { it.copy(wifiNetworks = list) }
                }
            },
            viewModelScope.launch {
                transport.lastError.collect { err ->
                    _uiState.update { it.copy(lastError = err) }
                }
            },
            viewModelScope.launch {
                transport.rebootCountdownSec.collect { sec ->
                    _uiState.update { it.copy(rebootCountdownSec = sec) }
                }
            },
            viewModelScope.launch {
                transport.activeCardPreview.collect { card ->
                    _uiState.update { it.copy(activeCardPreview = card) }
                }
            }
        )
    }

    fun selectTab(tab: LyraTab) {
        _uiState.update { it.copy(selectedTab = tab) }
    }

    fun connect() {
        viewModelScope.launch {
            val res = activeTransport.connect()
            if (!res.ok && res.message.isNotEmpty()) {
                _uiState.update { it.copy(snackbarMessage = res.message) }
            }
        }
    }

    fun disconnect() {
        viewModelScope.launch {
            activeTransport.disconnect()
            _uiState.update { it.copy(snackbarMessage = "Disconnected from Lyra Charm") }
        }
    }

    fun reconnect() {
        viewModelScope.launch {
            _uiState.update { it.copy(isBusy = true) }
            val res = activeTransport.reconnect()
            _uiState.update {
                it.copy(
                    isBusy = false,
                    snackbarMessage = res.message.ifEmpty { null }
                )
            }
        }
    }

    fun refreshStatus() {
        viewModelScope.launch {
            activeTransport.refreshStatus()
            activeTransport.refreshWifiList()
        }
    }

    fun setMode(mode: LyraMode) {
        viewModelScope.launch {
            val res = activeTransport.setMode(mode)
            _uiState.update { it.copy(snackbarMessage = res.message.ifEmpty { null }) }
        }
    }

    fun toggleSleepWake() {
        viewModelScope.launch {
            val res = if (_uiState.value.status.sleeping) {
                activeTransport.wake()
            } else {
                activeTransport.sleep()
            }
            _uiState.update { it.copy(snackbarMessage = res.message.ifEmpty { null }) }
        }
    }

    fun wake() {
        viewModelScope.launch {
            val res = activeTransport.wake()
            _uiState.update { it.copy(snackbarMessage = res.message.ifEmpty { null }) }
        }
    }

    fun sleep() {
        viewModelScope.launch {
            val res = activeTransport.sleep()
            _uiState.update { it.copy(snackbarMessage = res.message.ifEmpty { null }) }
        }
    }

    fun reboot() {
        viewModelScope.launch {
            _uiState.update { it.copy(isBusy = true) }
            val res = activeTransport.reboot("user_requested")
            _uiState.update {
                it.copy(
                    isBusy = false,
                    snackbarMessage = res.message.ifEmpty { null }
                )
            }
        }
    }

    fun shutdown(reason: String = "user_requested") {
        viewModelScope.launch {
            _uiState.update { it.copy(isBusy = true) }
            val res = activeTransport.shutdown(reason)
            _uiState.update {
                it.copy(
                    isBusy = false,
                    snackbarMessage = res.message.ifEmpty { null }
                )
            }
        }
    }

    fun addWifiNetwork(ssid: String, password: String) {
        viewModelScope.launch {
            _uiState.update { it.copy(isBusy = true) }
            val res = activeTransport.addWifiNetwork(ssid, password)
            _uiState.update {
                it.copy(
                    isBusy = false,
                    snackbarMessage = res.message.ifEmpty { null }
                )
            }
        }
    }

    fun removeWifiNetwork(ssid: String) {
        viewModelScope.launch {
            val res = activeTransport.removeWifiNetwork(ssid)
            _uiState.update { it.copy(snackbarMessage = res.message.ifEmpty { null }) }
        }
    }

    fun updateSettings(settings: LyraSettingsUpdate) {
        viewModelScope.launch {
            val res = activeTransport.updateSettings(settings)
            _uiState.update { it.copy(snackbarMessage = res.message.ifEmpty { null }) }
        }
    }

    fun pushQuickCard(cardType: CardType, title: String, headline: String, subtitle: String) {
        viewModelScope.launch {
            val res = activeTransport.showCard(cardType, title, headline, subtitle)
            _uiState.update { it.copy(snackbarMessage = res.message.ifEmpty { null }) }
        }
    }

    fun dismissCard() {
        viewModelScope.launch {
            val res = activeTransport.dismissCard()
            _uiState.update { it.copy(snackbarMessage = res.message.ifEmpty { null }) }
        }
    }

    fun setLogFilter(level: LogLevel?) {
        _uiState.update { it.copy(selectedLogLevel = level) }
    }

    fun clearLogs() {
        logger.clear()
        logger.i(TAG, "Diagnostics log cleared")
    }

    fun setBridgeActive(active: Boolean) {
        if (relayRuntime != null) {
            relayRuntime.setBridgeActive(active)
            _uiState.update {
                it.copy(
                    snackbarMessage = if (active) {
                        "5G ↔ BLE Relay Bridge enabled"
                    } else {
                        "5G ↔ BLE Relay Bridge paused"
                    }
                )
            }
            return
        }
        autoRelayPauseJob?.cancel()
        autoRelayPauseJob = null
        val cur = _uiState.value
        val charmNeedsRelay = cur.connectionState == ConnectionState.CONNECTED &&
            (!cur.status.wifiConnected || cur.status.relayNeeded)
        _uiState.update {
            it.copy(
                bridgeActive = active,
                relayAutoActivated = false,
                manualRelayPauseInOfflineSession = if (!active && charmNeedsRelay) true else if (active) false else it.manualRelayPauseInOfflineSession,
                snackbarMessage = if (active) {
                    "5G ↔ BLE Relay Bridge enabled"
                } else {
                    "5G ↔ BLE Relay Bridge paused"
                }
            )
        }
        logger.i(TAG, if (active) "Pixel 5G ↔ BLE bridge started" else "Pixel 5G ↔ BLE bridge stopped")
        if (active) {
            refreshBridgeStatus()
        }
    }

    fun setAutoRelayEnabled(enabled: Boolean) {
        if (relayRuntime != null) {
            relayRuntime.setAutoRelayEnabled(enabled)
            return
        }
        onAutoRelayEnabledChanged?.invoke(enabled)
        if (!enabled) {
            autoRelayPauseJob?.cancel()
            autoRelayPauseJob = null
            val wasAuto = _uiState.value.relayAutoActivated
            _uiState.update {
                it.copy(
                    autoRelayEnabled = false,
                    bridgeActive = if (wasAuto) false else it.bridgeActive,
                    relayAutoActivated = false,
                    manualRelayPauseInOfflineSession = false
                )
            }
            logger.i(TAG, "Auto-relay disabled by user")
        } else {
            _uiState.update {
                it.copy(
                    autoRelayEnabled = true,
                    manualRelayPauseInOfflineSession = false
                )
            }
            logger.i(TAG, "Auto-relay enabled by user")
            evaluateAutoRelay()
        }
    }

    private fun evaluateAutoRelay() {
        val cur = _uiState.value
        if (cur.connectionState != ConnectionState.CONNECTED) {
            autoRelayPauseJob?.cancel()
            autoRelayPauseJob = null
            return
        }
        val needsRelay = !cur.status.wifiConnected || cur.status.relayNeeded
        if (needsRelay) {
            autoRelayPauseJob?.cancel()
            autoRelayPauseJob = null
            if (cur.autoRelayEnabled && !cur.manualRelayPauseInOfflineSession && !cur.bridgeActive) {
                _uiState.update {
                    it.copy(
                        bridgeActive = true,
                        relayAutoActivated = true
                    )
                }
                logger.i(TAG, "Auto-enabled 5G ↔ BLE Relay (Charm off Wi-Fi)")
                refreshBridgeStatus()
            }
        } else {
            if (cur.manualRelayPauseInOfflineSession) {
                _uiState.update { it.copy(manualRelayPauseInOfflineSession = false) }
            }
            if (cur.relayAutoActivated && cur.bridgeActive) {
                if (autoRelayPauseJob?.isActive != true) {
                    autoRelayPauseJob = viewModelScope.launch {
                        if (autoRelayPauseDebounceMs > 0L) {
                            delay(autoRelayPauseDebounceMs)
                        }
                        val latest = _uiState.value
                        val stillOnWifi = latest.connectionState == ConnectionState.CONNECTED &&
                            latest.status.wifiConnected && !latest.status.relayNeeded
                        if (stillOnWifi && latest.relayAutoActivated && latest.bridgeActive) {
                            _uiState.update {
                                it.copy(
                                    bridgeActive = false,
                                    relayAutoActivated = false
                                )
                            }
                            logger.i(TAG, "Auto-paused 5G ↔ BLE Relay (Charm rejoined Wi-Fi)")
                        }
                    }
                }
            }
        }
    }

    fun updateRelayReadiness(readiness: PixelRelayReadiness) {
        _uiState.update { it.copy(relayReadiness = readiness) }
    }

    fun updateBridgeUrl(url: String) {
        if (relayRuntime != null) {
            val normalized = relayRuntime.updateBridgeUrl(url)
            _uiState.update { it.copy(snackbarMessage = "Bridge host set to $normalized") }
            return
        }
        val normalized = BridgeBackendsSnapshot.normalizeBaseUrl(url)
        _uiState.update {
            it.copy(
                bridgeUrl = normalized,
                snackbarMessage = "Bridge host set to $normalized"
            )
        }
        refreshBridgeStatus()
    }

    fun refreshBridgeStatus() {
        if (relayRuntime != null) {
            relayRuntime.refreshBridgeStatus()
            return
        }
        val fetcher = bridgeFetcher ?: return
        viewModelScope.launch {
            fetchBridgeStatusOnce(fetcher)
        }
    }

    private fun startBridgePolling() {
        val fetcher = bridgeFetcher ?: return
        bridgePollJob?.cancel()
        bridgePollJob = viewModelScope.launch {
            while (isActive) {
                fetchBridgeStatusOnce(fetcher)
                delay(bridgePollIntervalMs)
            }
        }
    }

    private suspend fun fetchBridgeStatusOnce(fetcher: BridgeStatusFetcher) {
        val url = _uiState.value.bridgeUrl
        _uiState.update { it.copy(isBridgeRefreshing = true) }
        val snapshot = runCatching { fetcher.fetch(url) }
            .getOrElse { BridgeBackendsSnapshot.offline(url, it.message) }
        _uiState.update {
            it.copy(
                bridgeStatus = snapshot,
                isBridgeRefreshing = false
            )
        }
        // Push live availability (LAN / Tailscale 5G / Direct Cloud) straight to the charm over BLE
        if (_uiState.value.connectionState == ConnectionState.CONNECTED) {
            val viaLabel = when {
                snapshot.isTailscaleLink -> "5G BLE"
                snapshot.isDirectCloudOnly -> "CLOUD BLE"
                snapshot.reachable -> "LAN BLE"
                else -> "OFFLINE"
            }
            transport.syncAvailability(
                gemma = !snapshot.isModeUnavailable(LyraMode.GEMMA),
                gemini = !snapshot.isModeUnavailable(LyraMode.GEMINI),
                antigravity = !snapshot.isModeUnavailable(LyraMode.ANTIGRAVITY),
                via = viaLabel,
                primaryBridgeUrl = url
            )
        }
    }

    fun consumeSnackbar() {
        _uiState.update { it.copy(snackbarMessage = null) }
    }

    override fun onCleared() {
        bridgePollJob?.cancel()
        autoRelayPauseJob?.cancel()
        observerJobs.forEach { it.cancel() }
        runtimeObserverJobs.forEach { it.cancel() }
        if (closeTransportOnClear) {
            transport.close()
        }
        super.onCleared()
    }

    companion object {
        private const val TAG = "LyraVM"
        private const val DEFAULT_BRIDGE_POLL_MS = 15_000L
        private const val DEFAULT_AUTO_RELAY_PAUSE_DEBOUNCE_MS = 10_000L

        fun factory(
            transport: LyraBleTransport,
            logger: LyraLogger = LyraLogger.shared,
            bridgeFetcher: BridgeStatusFetcher? = null,
            enableBridgePolling: Boolean = false,
            initialAutoRelayEnabled: Boolean = true,
            onAutoRelayEnabledChanged: ((Boolean) -> Unit)? = null,
            closeTransportOnClear: Boolean = true,
            relayRuntime: LyraRelayRuntime? = null
        ): ViewModelProvider.Factory = object : ViewModelProvider.Factory {
            @Suppress("UNCHECKED_CAST")
            override fun <T : ViewModel> create(modelClass: Class<T>): T {
                return LyraViewModel(
                    transport = transport,
                    logger = logger,
                    bridgeFetcher = bridgeFetcher,
                    enableBridgePolling = enableBridgePolling,
                    initialAutoRelayEnabled = initialAutoRelayEnabled,
                    onAutoRelayEnabledChanged = onAutoRelayEnabledChanged,
                    closeTransportOnClear = closeTransportOnClear,
                    relayRuntime = relayRuntime
                ) as T
            }
        }
    }
}
