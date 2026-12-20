package com.lyracharm.companion.service

import com.lyracharm.companion.bluetooth.ConnectionState
import com.lyracharm.companion.bluetooth.LyraBleTransport
import com.lyracharm.companion.logging.LyraLogger
import com.lyracharm.companion.network.BridgeBackendsSnapshot
import com.lyracharm.companion.network.BridgeStatusFetcher
import com.lyracharm.companion.protocol.LyraMode
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

/**
 * Process-wide BLE + 5G Bridge runtime owned by [com.lyracharm.companion.LyraApplication] and kept
 * alive by [LyraBridgeService]. Decouples BLE GATT connection, 15s bridge availability polling,
 * and automatic off-Wi-Fi 5G relay activation from MainActivity / ViewModel lifecycle so locking
 * the screen or swiping MainActivity away never disconnects the Charm.
 */
class LyraRelayRuntime(
    val transport: LyraBleTransport,
    private val bridgeFetcher: BridgeStatusFetcher,
    private val logger: LyraLogger = LyraLogger.shared,
    private val scope: CoroutineScope = CoroutineScope(SupervisorJob() + Dispatchers.Default),
    initialAutoRelayEnabled: Boolean = true,
    private val onAutoRelayEnabledChanged: ((Boolean) -> Unit)? = null,
    private val onServiceStateChanged: ((shouldRun: Boolean, isActiveRelay: Boolean, isConnected: Boolean, modeLabel: String) -> Unit)? = null,
    private val bridgePollIntervalMs: Long = DEFAULT_BRIDGE_POLL_MS,
    private val autoRelayPauseDebounceMs: Long = DEFAULT_AUTO_RELAY_PAUSE_DEBOUNCE_MS
) {
    private val _bridgeUrl = MutableStateFlow(BridgeBackendsSnapshot.DEFAULT_BRIDGE_URL)
    val bridgeUrl: StateFlow<String> = _bridgeUrl.asStateFlow()

    private val _bridgeStatus = MutableStateFlow(BridgeBackendsSnapshot.offline())
    val bridgeStatus: StateFlow<BridgeBackendsSnapshot> = _bridgeStatus.asStateFlow()

    private val _isBridgeRefreshing = MutableStateFlow(false)
    val isBridgeRefreshing: StateFlow<Boolean> = _isBridgeRefreshing.asStateFlow()

    private val _bridgeActive = MutableStateFlow(false)
    val bridgeActive: StateFlow<Boolean> = _bridgeActive.asStateFlow()

    private val _autoRelayEnabled = MutableStateFlow(initialAutoRelayEnabled)
    val autoRelayEnabled: StateFlow<Boolean> = _autoRelayEnabled.asStateFlow()

    private val _relayAutoActivated = MutableStateFlow(false)
    val relayAutoActivated: StateFlow<Boolean> = _relayAutoActivated.asStateFlow()

    private val _manualRelayPauseInOfflineSession = MutableStateFlow(false)
    val manualRelayPauseInOfflineSession: StateFlow<Boolean> = _manualRelayPauseInOfflineSession.asStateFlow()

    private var started = false
    private var bridgePollJob: Job? = null
    private var autoRelayPauseJob: Job? = null
    private var observerJobs: List<Job> = emptyList()

    val shouldKeepServiceRunning: Boolean
        get() = _bridgeActive.value || _autoRelayEnabled.value

    @Synchronized
    fun ensureStarted(autoConnect: Boolean = true) {
        if (started) {
            if (autoConnect && transport.connectionState.value == ConnectionState.DISCONNECTED) {
                scope.launch { transport.connect() }
            }
            return
        }
        started = true
        observerJobs = listOf(
            scope.launch {
                transport.connectionState.collect {
                    evaluateAutoRelay()
                    notifyServiceState()
                }
            },
            scope.launch {
                transport.status.collect {
                    evaluateAutoRelay()
                    notifyServiceState()
                }
            }
        )
        startBridgePolling()
        if (autoConnect) {
            scope.launch { transport.connect() }
        }
        notifyServiceState()
    }

    fun updateBridgeUrl(url: String): String {
        val normalized = BridgeBackendsSnapshot.normalizeBaseUrl(url)
        _bridgeUrl.value = normalized
        refreshBridgeStatus()
        return normalized
    }

    fun refreshBridgeStatus() {
        scope.launch { fetchBridgeStatusOnce() }
    }

    fun setBridgeActive(active: Boolean) {
        autoRelayPauseJob?.cancel()
        autoRelayPauseJob = null
        val charmNeedsRelay = transport.connectionState.value == ConnectionState.CONNECTED &&
            (!transport.status.value.wifiConnected || transport.status.value.relayNeeded)
        _bridgeActive.value = active
        _relayAutoActivated.value = false
        _manualRelayPauseInOfflineSession.value = when {
            !active && charmNeedsRelay -> true
            active -> false
            else -> _manualRelayPauseInOfflineSession.value
        }
        logger.i(TAG, if (active) "Pixel 5G ↔ BLE bridge started" else "Pixel 5G ↔ BLE bridge stopped")
        notifyServiceState()
        if (active) {
            refreshBridgeStatus()
        }
    }

    fun setAutoRelayEnabled(enabled: Boolean) {
        onAutoRelayEnabledChanged?.invoke(enabled)
        if (!enabled) {
            autoRelayPauseJob?.cancel()
            autoRelayPauseJob = null
            val wasAuto = _relayAutoActivated.value
            _autoRelayEnabled.value = false
            if (wasAuto) {
                _bridgeActive.value = false
            }
            _relayAutoActivated.value = false
            _manualRelayPauseInOfflineSession.value = false
            logger.i(TAG, "Auto-relay disabled by user")
            notifyServiceState()
        } else {
            _autoRelayEnabled.value = true
            _manualRelayPauseInOfflineSession.value = false
            logger.i(TAG, "Auto-relay enabled by user")
            evaluateAutoRelay()
            notifyServiceState()
        }
    }

    private fun startBridgePolling() {
        bridgePollJob?.cancel()
        bridgePollJob = scope.launch {
            while (isActive) {
                fetchBridgeStatusOnce()
                delay(bridgePollIntervalMs)
            }
        }
    }

    private suspend fun fetchBridgeStatusOnce() {
        val url = _bridgeUrl.value
        _isBridgeRefreshing.value = true
        val snapshot = runCatching { bridgeFetcher.fetch(url) }
            .getOrElse { BridgeBackendsSnapshot.offline(url, it.message) }
        _bridgeStatus.value = snapshot
        _isBridgeRefreshing.value = false

        if (transport.connectionState.value == ConnectionState.CONNECTED) {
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

    private fun evaluateAutoRelay() {
        if (transport.connectionState.value != ConnectionState.CONNECTED) {
            autoRelayPauseJob?.cancel()
            autoRelayPauseJob = null
            return
        }
        val status = transport.status.value
        val needsRelay = !status.wifiConnected || status.relayNeeded
        if (needsRelay) {
            autoRelayPauseJob?.cancel()
            autoRelayPauseJob = null
            if (_autoRelayEnabled.value && !_manualRelayPauseInOfflineSession.value && !_bridgeActive.value) {
                _bridgeActive.value = true
                _relayAutoActivated.value = true
                logger.i(TAG, "Auto-enabled 5G ↔ BLE Relay (Charm off Wi-Fi)")
                notifyServiceState()
                refreshBridgeStatus()
            }
        } else {
            if (_manualRelayPauseInOfflineSession.value) {
                _manualRelayPauseInOfflineSession.value = false
            }
            if (_relayAutoActivated.value && _bridgeActive.value) {
                if (autoRelayPauseJob?.isActive != true) {
                    autoRelayPauseJob = scope.launch {
                        if (autoRelayPauseDebounceMs > 0L) {
                            delay(autoRelayPauseDebounceMs)
                        }
                        val stillConnected = transport.connectionState.value == ConnectionState.CONNECTED
                        val latestStatus = transport.status.value
                        val stillOnWifi = stillConnected && latestStatus.wifiConnected && !latestStatus.relayNeeded
                        if (stillOnWifi && _relayAutoActivated.value && _bridgeActive.value) {
                            _bridgeActive.value = false
                            _relayAutoActivated.value = false
                            logger.i(TAG, "Auto-paused 5G ↔ BLE Relay (Charm rejoined Wi-Fi)")
                            notifyServiceState()
                        }
                    }
                }
            }
        }
    }

    private fun notifyServiceState() {
        val status = transport.status.value
        val modeLabel = "${status.modeEnum.displayName} · ${status.modeEnum.subtitle}"
        onServiceStateChanged?.invoke(
            shouldKeepServiceRunning,
            _bridgeActive.value,
            transport.connectionState.value == ConnectionState.CONNECTED,
            modeLabel
        )
    }

    fun shutdownRuntime() {
        bridgePollJob?.cancel()
        autoRelayPauseJob?.cancel()
        observerJobs.forEach { it.cancel() }
        observerJobs = emptyList()
        started = false
    }

    companion object {
        private const val TAG = "LyraRuntime"
        const val DEFAULT_BRIDGE_POLL_MS = 15_000L
        const val DEFAULT_AUTO_RELAY_PAUSE_DEBOUNCE_MS = 10_000L
    }
}
