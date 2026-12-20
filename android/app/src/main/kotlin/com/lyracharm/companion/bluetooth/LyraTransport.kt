package com.lyracharm.companion.bluetooth

import android.Manifest
import android.annotation.SuppressLint
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothGatt
import android.bluetooth.BluetoothGattCallback
import android.bluetooth.BluetoothGattCharacteristic
import android.bluetooth.BluetoothGattDescriptor
import android.bluetooth.BluetoothManager
import android.bluetooth.BluetoothProfile
import android.bluetooth.BluetoothStatusCodes
import android.bluetooth.le.ScanCallback
import android.bluetooth.le.ScanResult
import android.bluetooth.le.ScanSettings
import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import android.os.PowerManager
import androidx.core.content.ContextCompat
import com.lyracharm.companion.logging.LyraLogger
import com.lyracharm.companion.network.BleVoiceRelayClient
import com.lyracharm.companion.network.BridgeBackendsSnapshot
import com.lyracharm.companion.protocol.CardType
import com.lyracharm.companion.protocol.LyraCommand
import com.lyracharm.companion.protocol.LyraMode
import com.lyracharm.companion.protocol.LyraProtocol
import com.lyracharm.companion.protocol.LyraResponse
import com.lyracharm.companion.protocol.LyraSettingsUpdate
import com.lyracharm.companion.protocol.LyraStatus
import com.lyracharm.companion.protocol.ModeColors
import com.lyracharm.companion.protocol.WifiNetworkEntry
import com.lyracharm.companion.service.LyraBridgeService
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withTimeoutOrNull
import java.io.ByteArrayOutputStream
import java.util.UUID
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.math.min
import kotlin.random.Random

enum class ConnectionState(val displayLabel: String) {
    DISCONNECTED("Disconnected"),
    SCANNING("Scanning BLE…"),
    CONNECTING("Connecting…"),
    CONNECTED("Connected"),
    REBOOTING("Rebooting…"),
    ERROR("Attention Needed")
}

enum class TransportMode(val label: String) {
    MOCK("Mock BLE"),
    REAL_BLE("Real BLE")
}

data class TransportResult(
    val ok: Boolean,
    val message: String = ""
)

interface LyraBleTransport {
    val mode: TransportMode
    val connectionState: StateFlow<ConnectionState>
    val status: StateFlow<LyraStatus>
    val wifiNetworks: StateFlow<List<WifiNetworkEntry>>
    val lastError: StateFlow<String?>
    val rebootCountdownSec: StateFlow<Int?>
    val activeCardPreview: StateFlow<String?>

    suspend fun connect(): TransportResult
    suspend fun disconnect()
    suspend fun reconnect(): TransportResult
    suspend fun refreshStatus(): TransportResult
    suspend fun setMode(mode: LyraMode): TransportResult
    suspend fun wake(): TransportResult
    suspend fun sleep(): TransportResult
    suspend fun reboot(reason: String = "user_requested"): TransportResult
    suspend fun shutdown(reason: String = "user_requested"): TransportResult
    suspend fun showCard(
        cardType: CardType,
        title: String,
        headline: String,
        subtitle: String
    ): TransportResult

    suspend fun dismissCard(): TransportResult
    suspend fun refreshWifiList(): TransportResult
    suspend fun addWifiNetwork(ssid: String, password: String): TransportResult
    suspend fun removeWifiNetwork(ssid: String): TransportResult
    suspend fun updateSettings(settings: LyraSettingsUpdate): TransportResult
    suspend fun syncAvailability(
        gemma: Boolean,
        gemini: Boolean,
        antigravity: Boolean,
        via: String = "5G BLE",
        primaryBridgeUrl: String = BridgeBackendsSnapshot.DEFAULT_BRIDGE_URL
    ): TransportResult = TransportResult(true, "No-op")
    fun close()
}

/**
 * Full stateful BLE Lyra Charm simulator used for pre-hardware development,
 * Pixel Fold UX verification, and deterministic unit tests.
 */
class MockLyraBleTransport(
    private val logger: LyraLogger = LyraLogger.shared,
    private val scope: CoroutineScope = CoroutineScope(SupervisorJob() + Dispatchers.Default),
    private val connectDelayMs: Long = 220L,
    private val rebootStepDelayMs: Long = 700L,
    private val enableTelemetryHeartbeat: Boolean = true
) : LyraBleTransport {

    override val mode: TransportMode = TransportMode.MOCK

    private val mutex = Mutex()
    private val savedCredentials = LinkedHashMap<String, String>().apply {
        put("Home-WiFi", "••••••••")
        put("Pixel-Hotspot", "••••••••")
    }

    private val _connectionState = MutableStateFlow(ConnectionState.DISCONNECTED)
    override val connectionState: StateFlow<ConnectionState> = _connectionState.asStateFlow()

    private val _status = MutableStateFlow(
        LyraStatus(
            deviceName = LyraProtocol.DEVICE_NAME,
            firmwareVersion = LyraProtocol.FIRMWARE_DEFAULT_VERSION,
            batteryPct = 94,
            charging = false,
            voltageMv = 4120,
            activeMode = LyraMode.GEMINI.wireValue,
            sleeping = false,
            idleSec = 0,
            sleepTimeoutSec = LyraProtocol.DEFAULT_SLEEP_TIMEOUT_SEC,
            cardTimeoutSec = LyraProtocol.DEFAULT_CARD_TIMEOUT_SEC,
            brightnessPct = LyraProtocol.DEFAULT_BRIGHTNESS_PCT,
            fontStyle = LyraProtocol.DEFAULT_FONT_STYLE,
            micReady = true,
            speakerReady = true,
            wifiConnected = true,
            activeSsid = "Home-WiFi",
            rssi = -54,
            savedWifiCount = 2,
            colors = ModeColors()
        )
    )
    override val status: StateFlow<LyraStatus> = _status.asStateFlow()

    private val _wifiNetworks = MutableStateFlow(buildWifiList("Home-WiFi"))
    override val wifiNetworks: StateFlow<List<WifiNetworkEntry>> = _wifiNetworks.asStateFlow()

    private val _lastError = MutableStateFlow<String?>(null)
    override val lastError: StateFlow<String?> = _lastError.asStateFlow()

    private val _rebootCountdownSec = MutableStateFlow<Int?>(null)
    override val rebootCountdownSec: StateFlow<Int?> = _rebootCountdownSec.asStateFlow()

    private val _activeCardPreview = MutableStateFlow<String?>(null)
    override val activeCardPreview: StateFlow<String?> = _activeCardPreview.asStateFlow()

    private var heartbeatJob: Job? = null
    var shutdownCount: Int = 0
        private set
    var lastShutdownReason: String? = null
        private set

    override suspend fun connect(): TransportResult = mutex.withLock {
        if (_connectionState.value == ConnectionState.CONNECTED) {
            return TransportResult(true, "Already connected to ${LyraProtocol.DEVICE_NAME}")
        }
        _lastError.value = null
        _connectionState.value = ConnectionState.SCANNING
        logger.i(TAG, "Scanning BLE for ${LyraProtocol.DEVICE_NAME} (${LyraProtocol.SERVICE_UUID_STRING})")
        if (connectDelayMs > 0) delay(connectDelayMs)

        _connectionState.value = ConnectionState.CONNECTING
        logger.i(TAG, "Negotiating GATT MTU 247 & enabling telemetry notify (${LyraProtocol.TELEMETRY_NOTIFY_UUID_STRING})")
        if (connectDelayMs > 0) delay(connectDelayMs)

        _connectionState.value = ConnectionState.CONNECTED
        emitProtocolTx(LyraCommand.GetStatus)
        val encodedStatus = LyraProtocol.encodeStatus(_status.value)
        val decoded = LyraProtocol.decodeResponse(encodedStatus)
        if (decoded is LyraResponse.Status) {
            _status.value = decoded.status
        }
        logger.i(TAG, "Connected (Mock BLE) · FW ${_status.value.firmwareVersion} · Battery ${_status.value.batteryPct}%")
        startHeartbeatIfEnabled()
        TransportResult(true, "Connected to ${LyraProtocol.DEVICE_NAME} (Mock BLE)")
    }

    override suspend fun disconnect() = mutex.withLock {
        heartbeatJob?.cancel()
        heartbeatJob = null
        _rebootCountdownSec.value = null
        _connectionState.value = ConnectionState.DISCONNECTED
        logger.i(TAG, "Disconnected from ${LyraProtocol.DEVICE_NAME} (Mock BLE)")
    }

    override suspend fun reconnect(): TransportResult {
        disconnect()
        logger.i(TAG, "Reconnecting to ${LyraProtocol.DEVICE_NAME}…")
        return connect()
    }

    override suspend fun refreshStatus(): TransportResult = mutex.withLock {
        ensureConnected()?.let { return it }
        emitProtocolTx(LyraCommand.GetStatus)
        val wire = LyraProtocol.encodeStatus(_status.value)
        when (val response = LyraProtocol.decodeResponse(wire)) {
            is LyraResponse.Status -> {
                _status.value = response.status
                logger.d(TAG, "Telemetry RX: bat=${response.status.batteryPct}% mode=${response.status.activeMode} rssi=${response.status.rssi}dBm")
                TransportResult(true, "Status refreshed")
            }
            else -> TransportResult(false, "Unexpected status decode")
        }
    }

    override suspend fun setMode(mode: LyraMode): TransportResult = mutex.withLock {
        ensureConnected()?.let { return it }
        emitProtocolTx(LyraCommand.SetMode(mode))
        _status.update {
            it.copy(
                activeMode = mode.wireValue,
                sleeping = false,
                idleSec = 0
            )
        }
        logger.i(TAG, "Switched active brain mode → ${mode.displayName} (${mode.wireValue})")
        TransportResult(true, "Active mode set to ${mode.displayName}")
    }

    override suspend fun wake(): TransportResult = mutex.withLock {
        ensureConnected()?.let { return it }
        emitProtocolTx(LyraCommand.Wake)
        _status.update { it.copy(sleeping = false, idleSec = 0) }
        logger.i(TAG, "Charm awakened over BLE")
        TransportResult(true, "Lyra Charm is awake")
    }

    override suspend fun sleep(): TransportResult = mutex.withLock {
        ensureConnected()?.let { return it }
        emitProtocolTx(LyraCommand.Sleep)
        _status.update { it.copy(sleeping = true) }
        logger.i(TAG, "Charm entered OLED sleep mode over BLE")
        TransportResult(true, "Lyra Charm sleeping")
    }

    override suspend fun reboot(reason: String): TransportResult = mutex.withLock {
        ensureConnected()?.let { return it }
        emitProtocolTx(LyraCommand.Reboot(reason))
        heartbeatJob?.cancel()
        heartbeatJob = null

        _connectionState.value = ConnectionState.REBOOTING
        logger.w(TAG, "Remote BLE reboot initiated (reason=$reason)")

        for (sec in 3 downTo 1) {
            _rebootCountdownSec.value = sec
            logger.i(TAG, "Rebooting ESP32-S3 charm… ${sec}s")
            if (rebootStepDelayMs > 0) delay(rebootStepDelayMs)
        }
        _rebootCountdownSec.value = null
        _connectionState.value = ConnectionState.DISCONNECTED
        logger.i(TAG, "BLE link dropped during reboot cycle; awaiting advertisement…")
        if (rebootStepDelayMs > 0) delay(rebootStepDelayMs)

        _connectionState.value = ConnectionState.CONNECTING
        if (connectDelayMs > 0) delay(connectDelayMs)

        _connectionState.value = ConnectionState.CONNECTED
        _status.update { it.copy(sleeping = false, idleSec = 0) }
        logger.i(TAG, "Reboot complete · auto-reconnected to ${LyraProtocol.DEVICE_NAME}")
        startHeartbeatIfEnabled()
        TransportResult(true, "Remote reboot complete · reconnected")
    }

    override suspend fun shutdown(reason: String): TransportResult = mutex.withLock {
        ensureConnected()?.let { return it }
        emitProtocolTx(LyraCommand.Shutdown(reason))
        heartbeatJob?.cancel()
        heartbeatJob = null
        shutdownCount++
        lastShutdownReason = reason
        _rebootCountdownSec.value = null
        _connectionState.value = ConnectionState.DISCONNECTED
        logger.w(TAG, "Remote BLE hardware shutdown sent (reason=$reason)")
        TransportResult(true, "Lyra Charm powered off · press PWR to wake")
    }

    override suspend fun showCard(
        cardType: CardType,
        title: String,
        headline: String,
        subtitle: String
    ): TransportResult = mutex.withLock {
        ensureConnected()?.let { return it }
        emitProtocolTx(LyraCommand.ShowCard(cardType, title, headline, subtitle))
        _status.update { it.copy(sleeping = false, idleSec = 0) }
        _activeCardPreview.value = "$title · $headline"
        logger.i(TAG, "Pushed AMOLED card [${cardType.wireValue}]: $title — $headline")
        TransportResult(true, "Card pushed to Lyra AMOLED")
    }

    override suspend fun dismissCard(): TransportResult = mutex.withLock {
        ensureConnected()?.let { return it }
        emitProtocolTx(LyraCommand.DismissCard)
        _activeCardPreview.value = null
        logger.i(TAG, "Dismissed AMOLED card")
        TransportResult(true, "Card dismissed")
    }

    override suspend fun refreshWifiList(): TransportResult = mutex.withLock {
        ensureConnected()?.let { return it }
        emitProtocolTx(LyraCommand.WifiList)
        _wifiNetworks.value = buildWifiList(_status.value.activeSsid)
        logger.d(TAG, "Synced ${_wifiNetworks.value.size} saved Wi-Fi networks from charm")
        TransportResult(true, "Wi-Fi list refreshed")
    }

    override suspend fun addWifiNetwork(ssid: String, password: String): TransportResult = mutex.withLock {
        ensureConnected()?.let { return it }
        val cleanSsid = ssid.trim()
        if (cleanSsid.isEmpty()) {
            return TransportResult(false, "Wi-Fi SSID cannot be empty")
        }
        if (!savedCredentials.containsKey(cleanSsid) && savedCredentials.size >= LyraProtocol.MAX_WIFI_NETWORKS) {
            val msg = "Device limit reached (${LyraProtocol.MAX_WIFI_NETWORKS} saved Wi-Fi networks)"
            logger.w(TAG, msg)
            return TransportResult(false, msg)
        }

        emitProtocolTx(LyraCommand.WifiAdd(cleanSsid, password), redactPassword = true)
        savedCredentials[cleanSsid] = password
        _status.update {
            it.copy(
                wifiConnected = true,
                activeSsid = cleanSsid,
                rssi = -48,
                savedWifiCount = savedCredentials.size
            )
        }
        _wifiNetworks.value = buildWifiList(cleanSsid)
        logger.i(TAG, "Synced Wi-Fi credentials for \"$cleanSsid\" to ${LyraProtocol.DEVICE_NAME} (${savedCredentials.size} saved)")
        TransportResult(true, "Synced \"$cleanSsid\" to Lyra Charm")
    }

    override suspend fun removeWifiNetwork(ssid: String): TransportResult = mutex.withLock {
        ensureConnected()?.let { return it }
        val cleanSsid = ssid.trim()
        if (!savedCredentials.containsKey(cleanSsid)) {
            return TransportResult(false, "Network \"$cleanSsid\" not found on charm")
        }

        emitProtocolTx(LyraCommand.WifiRemove(cleanSsid))
        savedCredentials.remove(cleanSsid)
        val remainingActive = if (_status.value.activeSsid == cleanSsid) {
            savedCredentials.keys.firstOrNull().orEmpty()
        } else {
            _status.value.activeSsid
        }
        _status.update {
            it.copy(
                wifiConnected = remainingActive.isNotEmpty(),
                activeSsid = remainingActive,
                rssi = if (remainingActive.isNotEmpty()) -57 else 0,
                savedWifiCount = savedCredentials.size
            )
        }
        _wifiNetworks.value = buildWifiList(remainingActive)
        logger.i(TAG, "Removed Wi-Fi network \"$cleanSsid\" (${savedCredentials.size} remaining)")
        TransportResult(true, "Removed \"$cleanSsid\"")
    }

    override suspend fun updateSettings(settings: LyraSettingsUpdate): TransportResult = mutex.withLock {
        ensureConnected()?.let { return it }
        emitProtocolTx(LyraCommand.SetSettings(settings))
        _status.update { cur ->
            cur.copy(
                sleepTimeoutSec = (settings.sleepTimeoutSec ?: cur.sleepTimeoutSec).coerceIn(15, 600),
                cardTimeoutSec = (settings.cardTimeoutSec ?: cur.cardTimeoutSec).coerceIn(3, 30),
                brightnessPct = (settings.brightnessPct ?: cur.brightnessPct).coerceIn(10, 100),
                fontStyle = settings.fontStyle?.wireValue ?: cur.fontStyle,
                colors = cur.colors.copy(
                    gemma = settings.colorGemma ?: cur.colors.gemma,
                    gemini = settings.colorGemini ?: cur.colors.gemini,
                    antigravity = settings.colorAntigravity ?: cur.colors.antigravity
                )
            )
        }
        logger.i(
            TAG,
            "Updated settings · sleep=${_status.value.sleepTimeoutSec}s bright=${_status.value.brightnessPct}% font=${_status.value.fontStyle}"
        )
        TransportResult(true, "Settings synced to Lyra Charm")
    }

    /** Utility for tests & diagnostics to simulate telemetry notification ticks. */
    fun simulateBatteryTelemetry(batteryPct: Int, charging: Boolean, voltageMv: Int) {
        _status.update {
            it.copy(
                batteryPct = batteryPct.coerceIn(0, 100),
                charging = charging,
                voltageMv = voltageMv
            )
        }
        logger.d(TAG, "Telemetry notify: battery=${batteryPct}% charging=$charging voltage=${voltageMv}mV")
    }

    /** Utility for tests to simulate the charm joining/leaving Wi-Fi or signaling relay_needed. */
    fun simulateWifiState(
        wifiConnected: Boolean,
        relayNeeded: Boolean = !wifiConnected,
        activeSsid: String = if (wifiConnected) "Home-WiFi" else ""
    ) {
        _status.update {
            it.copy(
                wifiConnected = wifiConnected,
                relayNeeded = relayNeeded,
                activeSsid = activeSsid
            )
        }
    }

    override fun close() {
        heartbeatJob?.cancel()
        heartbeatJob = null
    }

    private fun startHeartbeatIfEnabled() {
        if (!enableTelemetryHeartbeat) return
        heartbeatJob?.cancel()
        heartbeatJob = scope.launch {
            while (isActive && _connectionState.value == ConnectionState.CONNECTED) {
                delay(12_000L)
                _status.update { cur ->
                    val nextRssi = if (cur.wifiConnected) {
                        (-56 + Random.nextInt(-4, 5)).coerceIn(-85, -38)
                    } else 0
                    cur.copy(
                        idleSec = if (cur.sleeping) cur.idleSec + 12 else cur.idleSec + 12,
                        rssi = nextRssi
                    )
                }
            }
        }
    }

    private fun ensureConnected(): TransportResult? {
        return if (_connectionState.value != ConnectionState.CONNECTED) {
            TransportResult(false, "Lyra Charm is not connected")
        } else null
    }

    private fun emitProtocolTx(command: LyraCommand, redactPassword: Boolean = false) {
        val raw = LyraProtocol.encodeCommand(command).trim()
        val logged = if (redactPassword) {
            raw.replace(Regex("\"password\":\"[^\"]*\""), "\"password\":\"***\"")
        } else raw
        logger.d(TAG, "BLE TX → $logged")
    }

    private fun buildWifiList(activeSsid: String): List<WifiNetworkEntry> {
        return savedCredentials.keys.mapIndexed { idx, ssid ->
            val isActive = ssid == activeSsid && activeSsid.isNotEmpty()
            WifiNetworkEntry(
                ssid = ssid,
                connected = isActive,
                rssi = if (isActive) -49 else (-62 - idx * 4),
                secured = true
            )
        }
    }

    companion object {
        private const val TAG = "MockBLE"
    }
}

/**
 * Byte-buffered NDJSON frame reassembler for multi-chunk BLE notifications (<= 180B chunks
 * terminated by '\n'). Decodes complete lines as UTF-8 so split multi-byte characters never corrupt.
 */
class NdjsonLineReassembler(
    private val maxLineBytes: Int = 16 * 1024
) {
    private val lock = Any()
    private val buffer = ByteArrayOutputStream()

    fun append(bytes: ByteArray): List<String> {
        if (bytes.isEmpty()) return emptyList()
        synchronized(lock) {
            val completed = mutableListOf<String>()
            for (b in bytes) {
                if (b == '\n'.code.toByte()) {
                    val raw = buffer.toByteArray()
                    buffer.reset()
                    val line = raw.toString(Charsets.UTF_8).trimEnd('\r')
                    if (line.isNotEmpty()) {
                        completed.add(line)
                    }
                } else {
                    if (buffer.size() >= maxLineBytes) {
                        buffer.reset()
                    }
                    buffer.write(b.toInt())
                }
            }
            return completed
        }
    }

    fun clear() {
        synchronized(lock) {
            buffer.reset()
        }
    }
}

/**
 * Unfiltered BLE advertisement matcher so NimBLE scan-response advertisements are reliably discovered
 * regardless of Android hardware scan-filter quirks.
 */
object BleDeviceMatcher {
    fun matches(deviceName: String?, serviceUuids: Collection<UUID>): Boolean {
        if (serviceUuids.any { it == LyraProtocol.SERVICE_UUID }) return true
        val clean = deviceName?.trim().orEmpty()
        if (clean.isEmpty()) return false
        return clean.equals(LyraProtocol.DEVICE_NAME, ignoreCase = true) ||
            clean.contains("Lyra", ignoreCase = true)
    }
}

enum class ScanStartOutcome {
    STARTED,
    ALREADY_SCANNING,
    ALREADY_ACTIVE
}

enum class ScanFailureOutcome {
    RETRIED,
    FAILED
}

/**
 * Coroutine-safe BLE scan guard preventing duplicate startScan() calls (SCAN_FAILED_ALREADY_STARTED / code 1).
 * Always stops any prior scan + waits preScanDelayMs (150ms) before starting, and retries once after
 * stopScan() + retryDelayMs (250ms) if SCAN_FAILED_ALREADY_STARTED still occurs.
 */
class BleScanController(
    private val preScanDelayMs: Long = PRE_SCAN_DELAY_MS,
    private val retryDelayMs: Long = ALREADY_STARTED_RETRY_DELAY_MS
) {
    private val stateMutex = Mutex()
    private val _isScanning = AtomicBoolean(false)
    private val retryAttempted = AtomicBoolean(false)

    val isScanning: Boolean get() = _isScanning.get()

    suspend fun beginScan(
        currentState: () -> ConnectionState,
        onPrepareScanning: () -> Unit,
        onStopScan: () -> Unit,
        onStartScan: () -> Unit
    ): ScanStartOutcome = stateMutex.withLock {
        val state = currentState()
        if (state == ConnectionState.CONNECTED || state == ConnectionState.CONNECTING) {
            return@withLock ScanStartOutcome.ALREADY_ACTIVE
        }
        if (_isScanning.get() && state == ConnectionState.SCANNING) {
            return@withLock ScanStartOutcome.ALREADY_SCANNING
        }

        // Always stop any stale callback registration and wait 150ms before starting a fresh scan
        onStopScan()
        _isScanning.set(false)
        retryAttempted.set(false)
        onPrepareScanning()
        if (preScanDelayMs > 0L) {
            delay(preScanDelayMs)
        }
        _isScanning.set(true)
        onStartScan()
        ScanStartOutcome.STARTED
    }

    fun markFoundAndStop(onStopScan: () -> Unit): Boolean {
        if (!_isScanning.compareAndSet(true, false)) {
            return false
        }
        onStopScan()
        return true
    }

    suspend fun stopLocked(onStopScan: () -> Unit) = stateMutex.withLock {
        _isScanning.set(false)
        retryAttempted.set(false)
        onStopScan()
    }

    fun stopImmediate(onStopScan: () -> Unit) {
        _isScanning.set(false)
        onStopScan()
    }

    suspend fun handleScanFailed(
        errorCode: Int,
        onStopScan: () -> Unit,
        onStartScan: () -> Unit
    ): ScanFailureOutcome {
        _isScanning.set(false)
        if (errorCode == SCAN_FAILED_ALREADY_STARTED_CODE && retryAttempted.compareAndSet(false, true)) {
            return stateMutex.withLock {
                onStopScan()
                if (retryDelayMs > 0L) {
                    delay(retryDelayMs)
                }
                _isScanning.set(true)
                onStartScan()
                ScanFailureOutcome.RETRIED
            }
        }
        return ScanFailureOutcome.FAILED
    }

    companion object {
        const val SCAN_FAILED_ALREADY_STARTED_CODE = 1
        const val PRE_SCAN_DELAY_MS = 150L
        const val ALREADY_STARTED_RETRY_DELAY_MS = 250L
    }
}

/**
 * Serialized GATT write queue ensuring only one descriptor or characteristic write is in flight at
 * a time, awaiting onDescriptorWrite / onCharacteristicWrite callbacks before dispatching the next op.
 */
class GattWriteQueue(
    private val opTimeoutMs: Long = DEFAULT_TIMEOUT_MS
) {
    private val opMutex = Mutex()
    private val pendingLock = Any()
    private var pendingDescriptorWrite: CompletableDeferred<Int>? = null
    private var pendingCharacteristicWrite: CompletableDeferred<Int>? = null

    suspend fun enqueueDescriptorWrite(initiate: () -> Boolean): Boolean = opMutex.withLock {
        val deferred = CompletableDeferred<Int>()
        synchronized(pendingLock) {
            pendingDescriptorWrite?.complete(STATUS_CANCELLED)
            pendingDescriptorWrite = deferred
        }
        val started = runCatching { initiate() }.getOrDefault(false)
        if (!started) {
            synchronized(pendingLock) {
                if (pendingDescriptorWrite === deferred) pendingDescriptorWrite = null
            }
            return@withLock false
        }
        val status = withTimeoutOrNull(opTimeoutMs) { deferred.await() }
        synchronized(pendingLock) {
            if (pendingDescriptorWrite === deferred) pendingDescriptorWrite = null
        }
        status == GATT_SUCCESS_CODE
    }

    suspend fun enqueueCharacteristicWrite(initiate: () -> Boolean): Boolean = opMutex.withLock {
        val deferred = CompletableDeferred<Int>()
        synchronized(pendingLock) {
            pendingCharacteristicWrite?.complete(STATUS_CANCELLED)
            pendingCharacteristicWrite = deferred
        }
        val started = runCatching { initiate() }.getOrDefault(false)
        if (!started) {
            synchronized(pendingLock) {
                if (pendingCharacteristicWrite === deferred) pendingCharacteristicWrite = null
            }
            return@withLock false
        }
        val status = withTimeoutOrNull(opTimeoutMs) { deferred.await() }
        synchronized(pendingLock) {
            if (pendingCharacteristicWrite === deferred) pendingCharacteristicWrite = null
        }
        status == GATT_SUCCESS_CODE
    }

    fun onDescriptorWrite(status: Int) {
        synchronized(pendingLock) {
            pendingDescriptorWrite?.complete(status)
            pendingDescriptorWrite = null
        }
    }

    fun onCharacteristicWrite(status: Int) {
        synchronized(pendingLock) {
            pendingCharacteristicWrite?.complete(status)
            pendingCharacteristicWrite = null
        }
    }

    fun cancelAll() {
        synchronized(pendingLock) {
            pendingDescriptorWrite?.complete(STATUS_CANCELLED)
            pendingDescriptorWrite = null
            pendingCharacteristicWrite?.complete(STATUS_CANCELLED)
            pendingCharacteristicWrite = null
        }
    }

    companion object {
        const val GATT_SUCCESS_CODE = 0
        const val STATUS_CANCELLED = -1
        const val DEFAULT_TIMEOUT_MS = 3_000L
    }
}

/**
 * Lossless 6-byte sequence-framed BLE audio reassembler matching firmware `lyra_ble_audio.hpp`.
 * Header layout (little-endian uint16 fields):
 *   [req_id_lo, req_id_hi, seq_lo, seq_hi, len_lo, len_hi] + payload (<= chunkSize bytes)
 */
class BleFramedAudioReassembler(
    val reqId: Int,
    val expectedBytes: Int,
    val expectedChunks: Int,
    val chunkSize: Int = DEFAULT_CHUNK_SIZE
) {
    private val lock = Any()
    private val slots: Array<ByteArray?> = arrayOfNulls(expectedChunks.coerceAtLeast(0))

    fun acceptFrame(frame: ByteArray): Boolean {
        if (frame.size < HEADER_BYTES) return false
        val frameReqId = (frame[0].toInt() and 0xFF) or ((frame[1].toInt() and 0xFF) shl 8)
        val seq = (frame[2].toInt() and 0xFF) or ((frame[3].toInt() and 0xFF) shl 8)
        val payloadLen = (frame[4].toInt() and 0xFF) or ((frame[5].toInt() and 0xFF) shl 8)

        if (frameReqId != (reqId and 0xFFFF)) return false
        if (seq < 0 || seq >= slots.size) return false
        if (payloadLen < 0 || HEADER_BYTES + payloadLen > frame.size) return false

        val payload = frame.copyOfRange(HEADER_BYTES, HEADER_BYTES + payloadLen)
        synchronized(lock) {
            slots[seq] = payload
        }
        return true
    }

    fun missingInRange(endExclusive: Int): List<Int> {
        val clampedEnd = endExclusive.coerceIn(0, slots.size)
        synchronized(lock) {
            val missing = mutableListOf<Int>()
            for (i in 0 until clampedEnd) {
                if (slots[i] == null) {
                    missing.add(i)
                }
            }
            return missing
        }
    }

    fun contiguousNextSeq(): Int {
        synchronized(lock) {
            var next = 0
            while (next < slots.size && slots[next] != null) {
                next++
            }
            return next
        }
    }

    fun receivedChunkCount(): Int {
        synchronized(lock) {
            return slots.count { it != null }
        }
    }

    fun receivedBytesCount(): Int {
        synchronized(lock) {
            var sum = 0
            for (slot in slots) {
                if (slot != null) sum += slot.size
            }
            return sum
        }
    }

    fun assembleIfComplete(): ByteArray? {
        synchronized(lock) {
            if (expectedChunks <= 0) {
                return if (expectedBytes == 0) ByteArray(0) else null
            }
            var total = 0
            for (slot in slots) {
                if (slot == null) return null
                total += slot.size
            }
            if (total != expectedBytes) return null
            val out = ByteArray(total)
            var offset = 0
            for (slot in slots) {
                val part = slot!!
                System.arraycopy(part, 0, out, offset, part.size)
                offset += part.size
            }
            return out
        }
    }

    companion object {
        const val HEADER_BYTES = 6
        const val DEFAULT_CHUNK_SIZE = 440

        fun buildFrame(reqId: Int, seq: Int, payload: ByteArray): ByteArray {
            val out = ByteArray(HEADER_BYTES + payload.size)
            out[0] = (reqId and 0xFF).toByte()
            out[1] = ((reqId ushr 8) and 0xFF).toByte()
            out[2] = (seq and 0xFF).toByte()
            out[3] = ((seq ushr 8) and 0xFF).toByte()
            out[4] = (payload.size and 0xFF).toByte()
            out[5] = ((payload.size ushr 8) and 0xFF).toByte()
            System.arraycopy(payload, 0, out, HEADER_BYTES, payload.size)
            return out
        }
    }
}

/**
 * Real Android BLE GATT transport for Waveshare ESP32-S3-Touch-AMOLED-1.75-B (Lyra-Charm).
 * Uses exact GATT UUIDs from shared/protocol.json with guarded scanning, MTU 512 negotiation,
 * sequential GATT write queue, NDJSON chunk reassembly, and exponential backoff reconnect.
 */
class AndroidBleTransport(
    private val context: Context,
    private val logger: LyraLogger = LyraLogger.shared
) : LyraBleTransport {

    override val mode: TransportMode = TransportMode.REAL_BLE

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val bluetoothManager = context.getSystemService(Context.BLUETOOTH_SERVICE) as? BluetoothManager
    private val bluetoothAdapter: BluetoothAdapter? get() = bluetoothManager?.adapter
    private val powerManager = context.getSystemService(Context.POWER_SERVICE) as? PowerManager
    private val wakeLockGuard = Any()
    private var voiceWakeLock: PowerManager.WakeLock? = null

    private val lifecycleMutex = Mutex()
    private val scanController = BleScanController()
    private val gattWriteQueue = GattWriteQueue()
    private val notifyReassembler = NdjsonLineReassembler()

    private val _connectionState = MutableStateFlow(ConnectionState.DISCONNECTED)
    override val connectionState: StateFlow<ConnectionState> = _connectionState.asStateFlow()

    // Start neutral (wifiConnected = true, relayNeeded = false) until first real get_status arrives,
    // preventing a transient false auto-relay activation during the ~60ms before initial telemetry.
    private val _status = MutableStateFlow(LyraStatus(wifiConnected = true, activeSsid = "", savedWifiCount = 0))
    override val status: StateFlow<LyraStatus> = _status.asStateFlow()

    private val _wifiNetworks = MutableStateFlow<List<WifiNetworkEntry>>(emptyList())
    override val wifiNetworks: StateFlow<List<WifiNetworkEntry>> = _wifiNetworks.asStateFlow()

    private val _lastError = MutableStateFlow<String?>(null)
    override val lastError: StateFlow<String?> = _lastError.asStateFlow()

    private val _rebootCountdownSec = MutableStateFlow<Int?>(null)
    override val rebootCountdownSec: StateFlow<Int?> = _rebootCountdownSec.asStateFlow()

    private val _activeCardPreview = MutableStateFlow<String?>(null)
    override val activeCardPreview: StateFlow<String?> = _activeCardPreview.asStateFlow()

    @Volatile private var gatt: BluetoothGatt? = null
    @Volatile private var cmdCharacteristic: BluetoothGattCharacteristic? = null
    @Volatile private var audioCharacteristic: BluetoothGattCharacteristic? = null
    private val voiceRelayClient = BleVoiceRelayClient(
        isOnCellularOnly = { LyraBridgeService.isCellularOnly(context) },
        logger = logger
    )
    @Volatile private var relayPrimaryBridgeUrl: String = BridgeBackendsSnapshot.DEFAULT_BRIDGE_URL
    private val voiceRxLock = Any()
    private var activeVoiceReq: LyraResponse.VoiceRequest? = null
    private var activeVoiceReassembler: BleFramedAudioReassembler? = null
    private var voiceRxBuf = java.io.ByteArrayOutputStream()
    private var relayingReqId: Int = -1
    private var voiceRelayJob: Job? = null
    private var priorityRestoreJob: Job? = null
    @Volatile private var negotiatedMtu: Int = DEFAULT_MTU
    private val shutdownAckLock = Any()
    private var pendingShutdownAck: CompletableDeferred<Boolean>? = null
    private var scanJob: Job? = null
    private var reconnectJob: Job? = null
    private var serviceSetupJob: Job? = null
    private var reconnectAttempt = 0
    @Volatile private var userRequestedDisconnect = false

    private val scanCallback = object : ScanCallback() {
        @SuppressLint("MissingPermission")
        override fun onScanResult(callbackType: Int, result: ScanResult) {
            val device = result.device ?: return
            val name = result.scanRecord?.deviceName ?: device.name.orEmpty()
            val uuids = result.scanRecord?.serviceUuids?.map { it.uuid }.orEmpty()
            if (BleDeviceMatcher.matches(name, uuids)) {
                if (!scanController.markFoundAndStop(::stopScan)) {
                    return
                }
                scanJob?.cancel()
                logger.i(TAG, "Found Lyra Charm BLE device: ${name.ifBlank { LyraProtocol.DEVICE_NAME }} (${device.address}) RSSI=${result.rssi}")
                connectToDevice(device)
            }
        }

        @SuppressLint("MissingPermission")
        override fun onScanFailed(errorCode: Int) {
            logger.w(TAG, "BLE scan callback reported error code $errorCode")
            val scanner = bluetoothAdapter?.bluetoothLeScanner
            if (errorCode == ScanCallback.SCAN_FAILED_ALREADY_STARTED && scanner != null && hasBlePermissions()) {
                scope.launch {
                    val outcome = scanController.handleScanFailed(
                        errorCode = errorCode,
                        onStopScan = ::stopScan,
                        onStartScan = { startUnfilteredScan(scanner) }
                    )
                    if (outcome == ScanFailureOutcome.RETRIED) {
                        logger.i(TAG, "Recovered from SCAN_FAILED_ALREADY_STARTED after stopScan + 250ms retry")
                        _lastError.value = null
                        _connectionState.value = ConnectionState.SCANNING
                        scheduleScanTimeout()
                    } else {
                        logger.e(TAG, "BLE scan retry failed with code $errorCode")
                        _lastError.value = "BLE scan failed (code $errorCode)"
                        _connectionState.value = ConnectionState.ERROR
                    }
                }
            } else {
                scanController.stopImmediate(::stopScan)
                logger.e(TAG, "BLE scan failed with code $errorCode")
                _lastError.value = "BLE scan failed (code $errorCode)"
                _connectionState.value = ConnectionState.ERROR
            }
        }
    }

    private val gattCallback = object : BluetoothGattCallback() {
        @SuppressLint("MissingPermission")
        override fun onConnectionStateChange(gatt: BluetoothGatt, status: Int, newState: Int) {
            when (newState) {
                BluetoothProfile.STATE_CONNECTED -> {
                    reconnectAttempt = 0
                    negotiatedMtu = DEFAULT_MTU
                    notifyReassembler.clear()
                    gattWriteQueue.cancelAll()
                    logger.i(TAG, "GATT connected to ${gatt.device.address}; requesting MTU $REQUESTED_MTU")
                    val mtuRequested = runCatching { gatt.requestMtu(REQUESTED_MTU) }.getOrDefault(false)
                    if (!mtuRequested) {
                        logger.w(TAG, "requestMtu($REQUESTED_MTU) returned false; falling back to discoverServices()")
                        gatt.discoverServices()
                    }
                }
                BluetoothProfile.STATE_DISCONNECTED -> {
                    logger.w(TAG, "GATT disconnected (status=$status)")
                    serviceSetupJob?.cancel()
                    gattWriteQueue.cancelAll()
                    notifyReassembler.clear()
                    cmdCharacteristic = null
                    audioCharacteristic = null
                    voiceRelayJob?.cancel()
                    priorityRestoreJob?.cancel()
                    releaseVoiceWakeLock()
                    synchronized(voiceRxLock) {
                        activeVoiceReq = null
                        activeVoiceReassembler = null
                        relayingReqId = -1
                        voiceRxBuf = java.io.ByteArrayOutputStream()
                    }
                    runCatching { gatt.close() }
                    if (this@AndroidBleTransport.gatt === gatt) {
                        this@AndroidBleTransport.gatt = null
                    }
                    _connectionState.value = ConnectionState.DISCONNECTED
                    if (!userRequestedDisconnect) {
                        scheduleReconnect()
                    }
                }
            }
        }

        @SuppressLint("MissingPermission")
        override fun onMtuChanged(gatt: BluetoothGatt, mtu: Int, status: Int) {
            if (status == BluetoothGatt.GATT_SUCCESS && mtu >= DEFAULT_MTU) {
                negotiatedMtu = mtu
            }
            logger.i(TAG, "MTU updated to $mtu (status=$status, active=$negotiatedMtu); discovering services…")
            gatt.discoverServices()
        }

        @SuppressLint("MissingPermission")
        override fun onServicesDiscovered(gatt: BluetoothGatt, status: Int) {
            if (status != BluetoothGatt.GATT_SUCCESS) {
                logger.e(TAG, "Service discovery failed: status=$status")
                _lastError.value = "GATT service discovery failed ($status)"
                _connectionState.value = ConnectionState.ERROR
                return
            }
            val service = gatt.getService(LyraProtocol.SERVICE_UUID)
            if (service == null) {
                logger.e(TAG, "Lyra BLE service ${LyraProtocol.SERVICE_UUID_STRING} not found")
                _lastError.value = "Lyra BLE service missing on device"
                _connectionState.value = ConnectionState.ERROR
                return
            }
            cmdCharacteristic = service.getCharacteristic(LyraProtocol.CMD_WRITE_UUID)
            audioCharacteristic = service.getCharacteristic(LyraProtocol.AUDIO_STREAM_UUID)
            val notifyChar = service.getCharacteristic(LyraProtocol.TELEMETRY_NOTIFY_UUID)

            serviceSetupJob?.cancel()
            serviceSetupJob = scope.launch {
                if (notifyChar != null) {
                    gatt.setCharacteristicNotification(notifyChar, true)
                    val cccd = notifyChar.getDescriptor(LyraProtocol.CCCD_UUID)
                    if (cccd != null) {
                        val cccdOk = gattWriteQueue.enqueueDescriptorWrite {
                            writeDescriptorCompat(gatt, cccd, BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE)
                        }
                        if (cccdOk) {
                            logger.i(TAG, "Telemetry CCCD notifications enabled (awaiting onDescriptorWrite succeeded)")
                        } else {
                            logger.w(TAG, "Telemetry CCCD write did not confirm GATT_SUCCESS; continuing poll")
                        }
                    }
                }
                val audioChar = audioCharacteristic
                if (audioChar != null) {
                    gatt.setCharacteristicNotification(audioChar, true)
                    val audioCccd = audioChar.getDescriptor(LyraProtocol.CCCD_UUID)
                    if (audioCccd != null) {
                        val audioCccdOk = gattWriteQueue.enqueueDescriptorWrite {
                            writeDescriptorCompat(gatt, audioCccd, BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE)
                        }
                        if (audioCccdOk) {
                            logger.i(TAG, "BLE Audio Stream CCCD notifications enabled (5G <-> BLE Voice Relay ready)")
                        } else {
                            logger.w(TAG, "Audio CCCD write did not confirm GATT_SUCCESS")
                        }
                    }
                }
                if (this@AndroidBleTransport.gatt !== gatt) return@launch

                _connectionState.value = ConnectionState.CONNECTED
                _lastError.value = null
                logger.i(TAG, "Lyra GATT ready (MTU=$negotiatedMtu) · sequentially polling status & Wi-Fi list")

                writeCommand(LyraCommand.GetStatus)
                writeCommand(LyraCommand.WifiList)
            }
        }

        override fun onDescriptorWrite(
            gatt: BluetoothGatt,
            descriptor: BluetoothGattDescriptor,
            status: Int
        ) {
            logger.d(TAG, "onDescriptorWrite uuid=${descriptor.uuid} status=$status")
            gattWriteQueue.onDescriptorWrite(status)
        }

        override fun onCharacteristicWrite(
            gatt: BluetoothGatt,
            characteristic: BluetoothGattCharacteristic,
            status: Int
        ) {
            logger.d(TAG, "onCharacteristicWrite uuid=${characteristic.uuid} status=$status")
            gattWriteQueue.onCharacteristicWrite(status)
        }

        override fun onCharacteristicChanged(
            gatt: BluetoothGatt,
            characteristic: BluetoothGattCharacteristic,
            value: ByteArray
        ) {
            when (characteristic.uuid) {
                LyraProtocol.TELEMETRY_NOTIFY_UUID -> handleIncomingBytes(value)
                LyraProtocol.AUDIO_STREAM_UUID -> handleIncomingAudioChunk(value)
            }
        }

        @Suppress("DEPRECATION")
        @Deprecated("Required for API 31-32 BLE callbacks")
        override fun onCharacteristicChanged(
            gatt: BluetoothGatt,
            characteristic: BluetoothGattCharacteristic
        ) {
            if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) {
                val payload = characteristic.value ?: return
                when (characteristic.uuid) {
                    LyraProtocol.TELEMETRY_NOTIFY_UUID -> handleIncomingBytes(payload)
                    LyraProtocol.AUDIO_STREAM_UUID -> handleIncomingAudioChunk(payload)
                }
            }
        }
    }

    fun hasBlePermissions(): Boolean {
        val scanGranted = ContextCompat.checkSelfPermission(
            context,
            Manifest.permission.BLUETOOTH_SCAN
        ) == PackageManager.PERMISSION_GRANTED
        val connectGranted = ContextCompat.checkSelfPermission(
            context,
            Manifest.permission.BLUETOOTH_CONNECT
        ) == PackageManager.PERMISSION_GRANTED
        return scanGranted && connectGranted
    }

    @SuppressLint("MissingPermission")
    override suspend fun connect(): TransportResult = lifecycleMutex.withLock {
        connectInternal()
    }

    @SuppressLint("MissingPermission")
    private suspend fun connectInternal(): TransportResult {
        if (!hasBlePermissions()) {
            val msg = "Grant Bluetooth Scan & Connect permissions to connect to real Lyra Charm hardware"
            _lastError.value = msg
            _connectionState.value = ConnectionState.ERROR
            logger.w(TAG, msg)
            return TransportResult(false, msg)
        }
        val adapter = bluetoothAdapter
        if (adapter == null || !adapter.isEnabled) {
            val msg = "Bluetooth is turned off on this device"
            _lastError.value = msg
            _connectionState.value = ConnectionState.ERROR
            logger.w(TAG, msg)
            return TransportResult(false, msg)
        }
        val scanner = adapter.bluetoothLeScanner
            ?: return TransportResult(false, "BLE scanner unavailable")

        userRequestedDisconnect = false
        reconnectJob?.cancel()

        val outcome = scanController.beginScan(
            currentState = { _connectionState.value },
            onPrepareScanning = {
                _lastError.value = null
                _connectionState.value = ConnectionState.SCANNING
                logger.i(TAG, "Scanning unfiltered BLE for ${LyraProtocol.DEVICE_NAME} (${LyraProtocol.SERVICE_UUID_STRING})…")
            },
            onStopScan = ::stopScan,
            onStartScan = { startUnfilteredScan(scanner) }
        )

        return when (outcome) {
            ScanStartOutcome.ALREADY_ACTIVE -> {
                logger.d(TAG, "connect() ignored: already ${_connectionState.value.displayLabel}")
                TransportResult(true, "Already ${_connectionState.value.displayLabel}")
            }
            ScanStartOutcome.ALREADY_SCANNING -> {
                logger.d(TAG, "connect() ignored: BLE scan already active")
                TransportResult(true, "Scanning for ${LyraProtocol.DEVICE_NAME}…")
            }
            ScanStartOutcome.STARTED -> {
                scheduleScanTimeout()
                TransportResult(true, "Scanning for ${LyraProtocol.DEVICE_NAME}…")
            }
        }
    }

    @SuppressLint("MissingPermission")
    override suspend fun disconnect() = lifecycleMutex.withLock {
        disconnectInternal()
    }

    @SuppressLint("MissingPermission")
    private suspend fun disconnectInternal() {
        userRequestedDisconnect = true
        scanJob?.cancel()
        reconnectJob?.cancel()
        serviceSetupJob?.cancel()
        voiceRelayJob?.cancel()
        priorityRestoreJob?.cancel()
        releaseVoiceWakeLock()
        scanController.stopLocked(::stopScan)
        gattWriteQueue.cancelAll()
        notifyReassembler.clear()
        runCatching { gatt?.disconnect() }
        runCatching { gatt?.close() }
        gatt = null
        cmdCharacteristic = null
        negotiatedMtu = DEFAULT_MTU
        _connectionState.value = ConnectionState.DISCONNECTED
        logger.i(TAG, "Disconnected Real BLE transport")
    }

    override suspend fun reconnect(): TransportResult = lifecycleMutex.withLock {
        disconnectInternal()
        delay(BleScanController.PRE_SCAN_DELAY_MS)
        connectInternal()
    }

    override suspend fun refreshStatus(): TransportResult = writeCommand(LyraCommand.GetStatus)

    override suspend fun setMode(mode: LyraMode): TransportResult = writeCommand(LyraCommand.SetMode(mode))

    override suspend fun wake(): TransportResult = writeCommand(LyraCommand.Wake)

    override suspend fun sleep(): TransportResult = writeCommand(LyraCommand.Sleep)

    override suspend fun reboot(reason: String): TransportResult {
        val result = writeCommand(LyraCommand.Reboot(reason))
        if (result.ok) {
            _connectionState.value = ConnectionState.REBOOTING
            logger.w(TAG, "Sent remote reboot command to hardware; awaiting auto-reconnect")
        }
        return result
    }

    override suspend fun shutdown(reason: String): TransportResult {
        if (gatt == null || cmdCharacteristic == null || _connectionState.value != ConnectionState.CONNECTED) {
            return TransportResult(false, "Not connected to physical Lyra Charm")
        }
        val ackDeferred = CompletableDeferred<Boolean>()
        synchronized(shutdownAckLock) {
            pendingShutdownAck?.complete(false)
            pendingShutdownAck = ackDeferred
        }
        // Prevent auto-reconnect when the charm powers down immediately after ACK
        userRequestedDisconnect = true
        reconnectJob?.cancel()

        val writeRes = writeCommand(LyraCommand.Shutdown(reason))
        if (!writeRes.ok) {
            userRequestedDisconnect = false
            synchronized(shutdownAckLock) {
                if (pendingShutdownAck === ackDeferred) pendingShutdownAck = null
            }
            return writeRes
        }

        val ackOk = withTimeoutOrNull(SHUTDOWN_ACK_TIMEOUT_MS) { ackDeferred.await() }
        synchronized(shutdownAckLock) {
            if (pendingShutdownAck === ackDeferred) pendingShutdownAck = null
        }
        logger.w(TAG, "Hardware shutdown command sent (reason=$reason, ack=${ackOk ?: "timeout"}); disconnecting cleanly")
        disconnect()
        return TransportResult(true, "Lyra Charm powering off · press PWR to wake")
    }

    override suspend fun showCard(
        cardType: CardType,
        title: String,
        headline: String,
        subtitle: String
    ): TransportResult {
        val res = writeCommand(LyraCommand.ShowCard(cardType, title, headline, subtitle))
        if (res.ok) _activeCardPreview.value = "$title · $headline"
        return res
    }

    override suspend fun dismissCard(): TransportResult {
        val res = writeCommand(LyraCommand.DismissCard)
        if (res.ok) _activeCardPreview.value = null
        return res
    }

    override suspend fun refreshWifiList(): TransportResult = writeCommand(LyraCommand.WifiList)

    override suspend fun addWifiNetwork(ssid: String, password: String): TransportResult {
        val clean = ssid.trim()
        if (clean.isEmpty()) return TransportResult(false, "Wi-Fi SSID cannot be empty")
        val res = writeCommand(LyraCommand.WifiAdd(clean, password), redactPassword = true)
        if (res.ok) {
            delay(200)
            writeCommand(LyraCommand.WifiList)
        }
        return res
    }

    override suspend fun removeWifiNetwork(ssid: String): TransportResult {
        val res = writeCommand(LyraCommand.WifiRemove(ssid.trim()))
        if (res.ok) {
            delay(200)
            writeCommand(LyraCommand.WifiList)
        }
        return res
    }

    override suspend fun updateSettings(settings: LyraSettingsUpdate): TransportResult =
        writeCommand(LyraCommand.SetSettings(settings))

    override suspend fun syncAvailability(
        gemma: Boolean,
        gemini: Boolean,
        antigravity: Boolean,
        via: String,
        primaryBridgeUrl: String
    ): TransportResult {
        relayPrimaryBridgeUrl = primaryBridgeUrl
        if (_connectionState.value != ConnectionState.CONNECTED) {
            return TransportResult(false, "Not connected")
        }
        return writeCommand(
            LyraCommand.SetAvailability(
                gemma = gemma,
                gemini = gemini,
                antigravity = antigravity,
                via = via
            )
        )
    }

    @SuppressLint("MissingPermission")
    override fun close() {
        userRequestedDisconnect = true
        scanJob?.cancel()
        reconnectJob?.cancel()
        serviceSetupJob?.cancel()
        voiceRelayJob?.cancel()
        priorityRestoreJob?.cancel()
        releaseVoiceWakeLock()
        scanController.stopImmediate(::stopScan)
        gattWriteQueue.cancelAll()
        notifyReassembler.clear()
        runCatching { gatt?.close() }
        gatt = null
        cmdCharacteristic = null
        audioCharacteristic = null
        scope.cancel()
    }

    @SuppressLint("MissingPermission")
    private fun startUnfilteredScan(scanner: android.bluetooth.le.BluetoothLeScanner) {
        val settings = ScanSettings.Builder()
            .setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY)
            .build()
        scanner.startScan(null, settings, scanCallback)
    }

    private fun scheduleScanTimeout() {
        scanJob?.cancel()
        scanJob = scope.launch {
            delay(SCAN_TIMEOUT_MS)
            if (_connectionState.value == ConnectionState.SCANNING) {
                scanController.stopLocked(::stopScan)
                _connectionState.value = ConnectionState.DISCONNECTED
                _lastError.value = "No ${LyraProtocol.DEVICE_NAME} found nearby. Power on your Lyra Charm and tap Reconnect."
                logger.w(TAG, "BLE scan timed out after ${SCAN_TIMEOUT_MS / 1000}s — no Lyra-Charm found")
            }
        }
    }

    @SuppressLint("MissingPermission")
    private fun stopScan() {
        if (!hasBlePermissions()) return
        runCatching { bluetoothAdapter?.bluetoothLeScanner?.stopScan(scanCallback) }
    }

    @SuppressLint("MissingPermission")
    private fun connectToDevice(device: BluetoothDevice) {
        _connectionState.value = ConnectionState.CONNECTING
        gatt = device.connectGatt(context, false, gattCallback, BluetoothDevice.TRANSPORT_LE)
    }

    private fun scheduleReconnect() {
        reconnectJob?.cancel()
        reconnectJob = scope.launch {
            val backoffMs = min(15_000L, 1_000L shl min(reconnectAttempt, 4))
            reconnectAttempt++
            logger.i(TAG, "Auto-reconnect scheduled in ${backoffMs}ms (attempt #$reconnectAttempt)")
            delay(backoffMs)
            if (!userRequestedDisconnect) {
                connect()
            }
        }
    }

    @SuppressLint("MissingPermission")
    private suspend fun writeCommand(command: LyraCommand, redactPassword: Boolean = false): TransportResult {
        val activeGatt = gatt
        val char = cmdCharacteristic
        if (activeGatt == null || char == null || _connectionState.value != ConnectionState.CONNECTED) {
            return TransportResult(false, "Not connected to physical Lyra Charm")
        }
        val payload = LyraProtocol.encodeCommand(command)
        val logged = if (redactPassword) {
            payload.trim().replace(Regex("\"password\":\"[^\"]*\""), "\"password\":\"***\"")
        } else payload.trim()
        logger.d(TAG, "BLE TX → $logged")

        val bytes = payload.toByteArray(Charsets.UTF_8)
        val maxChunkSize = maxOf(20, negotiatedMtu - 3)
        var offset = 0
        while (offset < bytes.size) {
            val end = min(bytes.size, offset + maxChunkSize)
            val chunk = bytes.copyOfRange(offset, end)
            val ok = gattWriteQueue.enqueueCharacteristicWrite {
                writeCharacteristicCompat(activeGatt, char, chunk)
            }
            if (!ok) {
                return TransportResult(false, "Failed to write BLE GATT characteristic")
            }
            offset = end
        }
        return TransportResult(true, "Command sent")
    }

    @SuppressLint("MissingPermission")
    @Suppress("DEPRECATION")
    private fun writeCharacteristicCompat(
        gatt: BluetoothGatt,
        characteristic: BluetoothGattCharacteristic,
        bytes: ByteArray
    ): Boolean {
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            gatt.writeCharacteristic(
                characteristic,
                bytes,
                BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT
            ) == BluetoothStatusCodes.SUCCESS
        } else {
            characteristic.writeType = BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT
            characteristic.value = bytes
            gatt.writeCharacteristic(characteristic)
        }
    }

    @SuppressLint("MissingPermission")
    @Suppress("DEPRECATION")
    private fun writeDescriptorCompat(
        gatt: BluetoothGatt,
        descriptor: BluetoothGattDescriptor,
        value: ByteArray
    ): Boolean {
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            gatt.writeDescriptor(descriptor, value) == BluetoothStatusCodes.SUCCESS
        } else {
            descriptor.value = value
            gatt.writeDescriptor(descriptor)
        }
    }

    private fun handleIncomingAudioChunk(bytes: ByteArray) {
        if (bytes.isEmpty()) return
        synchronized(voiceRxLock) {
            val reassembler = activeVoiceReassembler
            if (reassembler != null) {
                reassembler.acceptFrame(bytes)
            } else if (activeVoiceReq != null) {
                voiceRxBuf.write(bytes)
            }
        }
    }

    @SuppressLint("MissingPermission")
    private fun acquireVoiceWakeLock() {
        synchronized(wakeLockGuard) {
            val pm = powerManager ?: return
            val wl = voiceWakeLock ?: pm.newWakeLock(
                PowerManager.PARTIAL_WAKE_LOCK,
                VOICE_WAKELOCK_TAG
            ).apply {
                setReferenceCounted(false)
                voiceWakeLock = this
            }
            runCatching {
                wl.acquire(VOICE_WAKELOCK_TIMEOUT_MS)
                logger.d(TAG, "Acquired bounded partial WakeLock (${VOICE_WAKELOCK_TIMEOUT_MS / 1000}s) for BLE voice turn")
            }.onFailure { err ->
                logger.w(TAG, "Voice WakeLock acquire skipped: ${err.message}")
            }
        }
    }

    private fun releaseVoiceWakeLock() {
        synchronized(wakeLockGuard) {
            val wl = voiceWakeLock ?: return
            if (wl.isHeld) {
                runCatching {
                    wl.release()
                    logger.d(TAG, "Released bounded partial WakeLock")
                }
            }
        }
    }

    @SuppressLint("MissingPermission")
    private fun requestBleConnectionPriorityHigh() {
        priorityRestoreJob?.cancel()
        runCatching {
            gatt?.requestConnectionPriority(BluetoothGatt.CONNECTION_PRIORITY_HIGH)
        }
    }

    @SuppressLint("MissingPermission")
    private fun scheduleConnectionPriorityRestore() {
        priorityRestoreJob?.cancel()
        priorityRestoreJob = scope.launch {
            delay(PRIORITY_RESTORE_DELAY_MS)
            if (_connectionState.value == ConnectionState.CONNECTED) {
                runCatching {
                    gatt?.requestConnectionPriority(BluetoothGatt.CONNECTION_PRIORITY_BALANCED)
                }
            }
        }
    }

    @SuppressLint("MissingPermission")
    @Suppress("DEPRECATION")
    private suspend fun streamReplyAdpcmOverBle(adpcm: ByteArray): Boolean {
        val activeGatt = gatt ?: return false
        val char = audioCharacteristic ?: return false
        val maxChunk = min(460, maxOf(20, negotiatedMtu - 3))
        var offset = 0
        while (offset < adpcm.size) {
            if (_connectionState.value != ConnectionState.CONNECTED) return false
            val end = min(adpcm.size, offset + maxChunk)
            val slice = adpcm.copyOfRange(offset, end)
            val wrote = gattWriteQueue.enqueueCharacteristicWrite {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                    activeGatt.writeCharacteristic(
                        char,
                        slice,
                        BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT
                    ) == BluetoothStatusCodes.SUCCESS
                } else {
                    char.writeType = BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT
                    char.value = slice
                    activeGatt.writeCharacteristic(char)
                }
            }
            if (!wrote) {
                logger.w(TAG, "BLE audio chunk write failed at offset=$offset/${adpcm.size}")
                return false
            }
            offset = end
        }
        return true
    }

    private fun dispatchBleVoiceRelay(req: LyraResponse.VoiceRequest, audioBytes: ByteArray) {
        voiceRelayJob?.cancel()
        voiceRelayJob = scope.launch {
            try {
                logger.i(
                    TAG,
                    "5G BLE Relay RX req=#${req.id} mode=${req.mode} rxBytes=${audioBytes.size}/${req.bytes} framed=${req.framed} simText=${req.simulatedText.isNotBlank()}"
                )
                val result = voiceRelayClient.relayVoice(
                    adpcmBytes = audioBytes,
                    currentMode = req.mode,
                    primaryBridgeUrl = relayPrimaryBridgeUrl,
                    simulatedText = req.simulatedText
                )
                if (!result.ok) {
                    writeCommand(
                        LyraCommand.VoiceReplyEnd(
                            id = req.id,
                            bytes = 0,
                            ok = false,
                            error = result.error
                        )
                    )
                    return@launch
                }
                writeCommand(
                    LyraCommand.VoiceReply(
                        id = req.id,
                        mode = result.mode,
                        kind = result.kind,
                        title = result.title,
                        headline = result.headline,
                        subtitle = result.subtitle,
                        bytes = result.replyAdpcm.size,
                        codec = "ima_adpcm",
                        timerSec = result.timerSec,
                        timerLabel = result.timerLabel
                    )
                )
                if (result.replyAdpcm.isNotEmpty()) {
                    streamReplyAdpcmOverBle(result.replyAdpcm)
                }
                writeCommand(
                    LyraCommand.VoiceReplyEnd(
                        id = req.id,
                        bytes = result.replyAdpcm.size,
                        ok = true
                    )
                )
            } finally {
                synchronized(voiceRxLock) {
                    if (relayingReqId == req.id) {
                        relayingReqId = -1
                    }
                }
                releaseVoiceWakeLock()
                scheduleConnectionPriorityRestore()
            }
        }
    }

    internal fun handleIncomingBytes(bytes: ByteArray) {
        val lines = notifyReassembler.append(bytes)
        lines.forEach(::processResponseLine)
    }

    private fun processResponseLine(line: String) {
        logger.d(TAG, "BLE RX ← ${line.trim()}")
        when (val response = LyraProtocol.decodeResponse(line)) {
            is LyraResponse.Status -> _status.value = response.status
            is LyraResponse.WifiList -> _wifiNetworks.value = response.networks
            is LyraResponse.VoiceRequest -> {
                acquireVoiceWakeLock()
                requestBleConnectionPriorityHigh()
                val isDuplicateRetry = synchronized(voiceRxLock) {
                    if (activeVoiceReq?.id == response.id) {
                        true
                    } else {
                        activeVoiceReq = response
                        relayingReqId = -1
                        if (response.framed && response.chunks > 0) {
                            activeVoiceReassembler = BleFramedAudioReassembler(
                                reqId = response.id,
                                expectedBytes = response.bytes,
                                expectedChunks = response.chunks,
                                chunkSize = response.chunkSize
                            )
                            voiceRxBuf = java.io.ByteArrayOutputStream()
                        } else {
                            activeVoiceReassembler = null
                            voiceRxBuf = java.io.ByteArrayOutputStream(maxOf(4096, response.bytes))
                        }
                        false
                    }
                }
                logger.i(
                    TAG,
                    "BLE voice_req #${response.id} ${if (isDuplicateRetry) "retried" else "started"} (${response.bytes}B, chunks=${response.chunks}, framed=${response.framed}, mode=${response.mode})"
                )
                scope.launch {
                    writeCommand(LyraCommand.VoiceAck(id = response.id, stage = "ready"))
                }
            }
            is LyraResponse.VoiceWindow -> {
                val ackData = synchronized(voiceRxLock) {
                    val req = activeVoiceReq
                    val reassembler = activeVoiceReassembler
                    if (req != null && req.id == response.id && reassembler != null) {
                        val missing = reassembler.missingInRange(response.winEnd)
                        val nextSeq = reassembler.contiguousNextSeq()
                        nextSeq to missing
                    } else {
                        null
                    }
                }
                if (ackData != null) {
                    val (nextSeq, missing) = ackData
                    logger.d(
                        TAG,
                        "BLE voice_win #${response.id} winEnd=${response.winEnd} -> nextSeq=$nextSeq missing=${missing.size}"
                    )
                    scope.launch {
                        writeCommand(
                            LyraCommand.AudioAck(
                                id = response.id,
                                nextSeq = nextSeq,
                                missing = missing
                            )
                        )
                    }
                }
            }
            is LyraResponse.VoiceRequestEnd -> {
                var alreadyRelaying = false
                var req: LyraResponse.VoiceRequest? = null
                var reassembler: BleFramedAudioReassembler? = null
                var legacyPayload = ByteArray(0)

                synchronized(voiceRxLock) {
                    if (relayingReqId == response.id) {
                        alreadyRelaying = true
                    } else if (activeVoiceReq?.id == response.id) {
                        req = activeVoiceReq
                        reassembler = activeVoiceReassembler
                        legacyPayload = voiceRxBuf.toByteArray()
                        relayingReqId = response.id
                        activeVoiceReq = null
                        activeVoiceReassembler = null
                        voiceRxBuf = java.io.ByteArrayOutputStream()
                    }
                }

                if (alreadyRelaying) {
                    logger.d(TAG, "BLE voice_req_end #${response.id} retry ignored (already relaying); re-sending ACK")
                    scope.launch {
                        writeCommand(LyraCommand.VoiceAck(id = response.id, stage = "relaying"))
                    }
                    return
                }

                val capturedReq = req ?: return
                scope.launch {
                    writeCommand(LyraCommand.VoiceAck(id = capturedReq.id, stage = "relaying"))
                    if (capturedReq.framed && capturedReq.simulatedText.isBlank()) {
                        val assembled = reassembler?.assembleIfComplete()
                        if (assembled == null) {
                            val rxChunks = reassembler?.receivedChunkCount() ?: 0
                            val rxBytes = reassembler?.receivedBytesCount() ?: 0
                            logger.w(
                                TAG,
                                "BLE voice_req_end #${capturedReq.id} incomplete framed audio: chunks=$rxChunks/${capturedReq.chunks} bytes=$rxBytes/${capturedReq.bytes}"
                            )
                            synchronized(voiceRxLock) {
                                if (relayingReqId == capturedReq.id) relayingReqId = -1
                            }
                            writeCommand(
                                LyraCommand.VoiceReplyEnd(
                                    id = capturedReq.id,
                                    bytes = 0,
                                    ok = false,
                                    error = "BLE audio incomplete"
                                )
                            )
                            releaseVoiceWakeLock()
                            scheduleConnectionPriorityRestore()
                        } else {
                            dispatchBleVoiceRelay(capturedReq, assembled)
                        }
                    } else {
                        dispatchBleVoiceRelay(capturedReq, legacyPayload)
                    }
                }
            }
            is LyraResponse.Ack -> {
                if (response.cmd.equals("shutdown", ignoreCase = true)) {
                    synchronized(shutdownAckLock) {
                        pendingShutdownAck?.complete(response.ok)
                        pendingShutdownAck = null
                    }
                }
                if (!response.ok) {
                    logger.w(TAG, "Device NACK (${response.cmd}): ${response.message}")
                    _lastError.value = response.message.ifEmpty { "Command rejected by charm" }
                }
            }
            is LyraResponse.Error -> logger.w(TAG, "Protocol parse error: ${response.reason}")
        }
    }

    companion object {
        private const val TAG = "AndroidBLE"
        private const val DEFAULT_MTU = 23
        private const val REQUESTED_MTU = 512
        private const val SCAN_TIMEOUT_MS = 12_000L
        private const val SHUTDOWN_ACK_TIMEOUT_MS = 1_500L
        private const val PRIORITY_RESTORE_DELAY_MS = 15_000L
        private const val VOICE_WAKELOCK_TAG = "LyraCharm:BleVoiceRelay"
        private const val VOICE_WAKELOCK_TIMEOUT_MS = 65_000L
    }
}

typealias RealLyraBleTransport = AndroidBleTransport
