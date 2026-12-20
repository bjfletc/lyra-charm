package com.lyracharm.companion.ui

import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.ViewModelStore
import com.lyracharm.companion.bluetooth.ConnectionState
import com.lyracharm.companion.bluetooth.LyraBleTransport
import com.lyracharm.companion.bluetooth.MockLyraBleTransport
import com.lyracharm.companion.bluetooth.TransportMode
import com.lyracharm.companion.logging.LogLevel
import com.lyracharm.companion.logging.LyraLogger
import com.lyracharm.companion.network.BridgeStatusFetcher
import com.lyracharm.companion.network.BridgeStatusParser
import com.lyracharm.companion.protocol.CardType
import com.lyracharm.companion.protocol.FontStyleOption
import com.lyracharm.companion.protocol.LyraMode
import com.lyracharm.companion.protocol.LyraSettingsUpdate
import com.lyracharm.companion.service.LyraRelayRuntime
import com.lyracharm.companion.service.PixelRelayReadiness
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class LyraViewModelTest {

    private val testDispatcher = StandardTestDispatcher()

    @Before
    fun setup() {
        Dispatchers.setMain(testDispatcher)
    }

    @After
    fun tearDown() {
        Dispatchers.resetMain()
    }

    private fun createViewModel(): LyraViewModel {
        val logger = LyraLogger(logcatSink = { _, _, _ -> })
        val mock = MockLyraBleTransport(
            logger = logger,
            connectDelayMs = 0L,
            rebootStepDelayMs = 0L,
            enableTelemetryHeartbeat = false
        )
        return LyraViewModel(
            transport = mock,
            logger = logger,
            autoConnectOnStart = true
        )
    }

    @Test
    fun autoConnectsAndUpdatesModeWifiSettingsAndReboot() = runTest(testDispatcher) {
        val vm = createViewModel()
        advanceUntilIdle()

        assertEquals(ConnectionState.CONNECTED, vm.uiState.value.connectionState)
        assertEquals(LyraMode.GEMINI, vm.uiState.value.status.modeEnum)

        // Switch mode
        vm.setMode(LyraMode.ANTIGRAVITY)
        advanceUntilIdle()
        assertEquals(LyraMode.ANTIGRAVITY, vm.uiState.value.status.modeEnum)

        // Add Wi-Fi network via ViewModel
        vm.addWifiNetwork("PixelFoldLab", "cosmic-pass")
        advanceUntilIdle()
        assertTrue(vm.uiState.value.wifiNetworks.any { it.ssid == "PixelFoldLab" })
        assertEquals("PixelFoldLab", vm.uiState.value.status.activeSsid)

        // Update style settings
        vm.updateSettings(
            LyraSettingsUpdate(
                fontStyle = FontStyleOption.MONO,
                sleepTimeoutSec = 180,
                brightnessPct = 95
            )
        )
        advanceUntilIdle()
        assertEquals(FontStyleOption.MONO, vm.uiState.value.status.fontStyleEnum)
        assertEquals(180, vm.uiState.value.status.sleepTimeoutSec)
        assertEquals(95, vm.uiState.value.status.brightnessPct)

        // Push & dismiss AMOLED card
        vm.pushQuickCard(CardType.CONSTELLATION, "Lyra", "Vega", "Brightest star")
        advanceUntilIdle()
        assertNotNull(vm.uiState.value.activeCardPreview)
        vm.dismissCard()
        advanceUntilIdle()
        assertNull(vm.uiState.value.activeCardPreview)

        // Sleep -> Reboot -> Awake & Connected
        vm.sleep()
        advanceUntilIdle()
        assertTrue(vm.uiState.value.status.sleeping)

        vm.reboot()
        advanceUntilIdle()
        assertEquals(ConnectionState.CONNECTED, vm.uiState.value.connectionState)
        assertFalse(vm.uiState.value.status.sleeping)
    }

    @Test
    fun logFilteringAndClearWorkCorrectly() = runTest(testDispatcher) {
        val vm = createViewModel()
        advanceUntilIdle()

        assertTrue(vm.uiState.value.logs.isNotEmpty())
        vm.setLogFilter(LogLevel.INFO)
        assertTrue(vm.uiState.value.filteredLogs.all { it.level == LogLevel.INFO })

        vm.setLogFilter(null)
        vm.clearLogs()
        advanceUntilIdle()
        assertEquals(1, vm.uiState.value.logs.size)
        assertTrue(vm.uiState.value.logs.first().message.contains("cleared"))
    }

    @Test
    fun relayReadinessUpdatesCleanlyInUiState() = runTest(testDispatcher) {
        val vm = createViewModel()
        advanceUntilIdle()

        val readiness = PixelRelayReadiness(
            bluetoothEnabled = true,
            internetAvailable = true,
            uplinkLabel = "Wi-Fi + 5G Ready",
            tetheringHint = "BLE 5.0 Bridge Ready"
        )
        vm.updateRelayReadiness(readiness)
        assertTrue(vm.uiState.value.relayReadiness.isReady)
        assertEquals("Wi-Fi + 5G Ready", vm.uiState.value.relayReadiness.uplinkLabel)

        val offline = PixelRelayReadiness(
            bluetoothEnabled = false,
            internetAvailable = false,
            uplinkLabel = "No Internet Uplink",
            tetheringHint = "Turn on Pixel Bluetooth"
        )
        vm.updateRelayReadiness(offline)
        assertFalse(vm.uiState.value.relayReadiness.isReady)
    }

    @Test
    fun uiStateDefaultsToRealBleAndShutdownDisconnectsCleanly() = runTest(testDispatcher) {
        // Default UI state uses Real BLE (no Mock toggle in production UI)
        assertEquals(TransportMode.REAL_BLE, LyraUiState().transportMode)

        val logger = LyraLogger(logcatSink = { _, _, _ -> })
        val mock = MockLyraBleTransport(
            logger = logger,
            connectDelayMs = 0L,
            rebootStepDelayMs = 0L,
            enableTelemetryHeartbeat = false
        )
        val vm = LyraViewModel(
            transport = mock,
            logger = logger,
            autoConnectOnStart = true
        )
        advanceUntilIdle()
        assertEquals(ConnectionState.CONNECTED, vm.uiState.value.connectionState)

        vm.shutdown("overnight_battery")
        advanceUntilIdle()

        assertEquals(1, mock.shutdownCount)
        assertEquals("overnight_battery", mock.lastShutdownReason)
        assertEquals(ConnectionState.DISCONNECTED, vm.uiState.value.connectionState)
        assertTrue(vm.uiState.value.snackbarMessage?.contains("powered off", ignoreCase = true) == true)
    }

    @Test
    fun autoRelayEnablesOffWifiDebouncesOnRejoinAndRespectsManualOverride() = runTest(testDispatcher) {
        val logger = LyraLogger(logcatSink = { _, _, _ -> })
        val mock = MockLyraBleTransport(
            logger = logger,
            connectDelayMs = 0L,
            rebootStepDelayMs = 0L,
            enableTelemetryHeartbeat = false
        )
        var bridgePollCount = 0
        var persistedAutoRelay: Boolean? = null
        val fakeFetcher = BridgeStatusFetcher { url ->
            bridgePollCount++
            BridgeStatusParser.parse("""{"ollama":{"online":true},"gemini":{"configured":true}}""", url)
        }
        val vm = LyraViewModel(
            transport = mock,
            logger = logger,
            bridgeFetcher = fakeFetcher,
            autoConnectOnStart = true,
            enableBridgePolling = false,
            initialAutoRelayEnabled = true,
            onAutoRelayEnabledChanged = { persistedAutoRelay = it },
            autoRelayPauseDebounceMs = 10_000L
        )
        advanceUntilIdle()
        assertFalse(vm.uiState.value.bridgeActive)
        assertTrue(vm.uiState.value.autoRelayEnabled)

        // 1. Charm leaves Wi-Fi -> auto-enables relay + refreshes bridge status immediately
        mock.simulateWifiState(wifiConnected = false, relayNeeded = true)
        advanceUntilIdle()
        assertTrue(vm.uiState.value.bridgeActive)
        assertTrue(vm.uiState.value.relayAutoActivated)
        assertEquals(1, bridgePollCount)

        // 2. Charm rejoins Wi-Fi -> stays active during 10s debounce, then auto-pauses
        mock.simulateWifiState(wifiConnected = true, relayNeeded = false)
        runCurrent()
        assertTrue(vm.uiState.value.bridgeActive)

        advanceTimeBy(9_500L)
        runCurrent()
        assertTrue(vm.uiState.value.bridgeActive)

        advanceTimeBy(600L)
        runCurrent()
        assertFalse(vm.uiState.value.bridgeActive)
        assertFalse(vm.uiState.value.relayAutoActivated)

        // 3. Charm loses Wi-Fi again -> auto-enables, then user manually pauses -> stays paused!
        mock.simulateWifiState(wifiConnected = false, relayNeeded = true)
        advanceUntilIdle()
        assertTrue(vm.uiState.value.bridgeActive)

        vm.setBridgeActive(false)
        advanceUntilIdle()
        assertFalse(vm.uiState.value.bridgeActive)
        assertTrue(vm.uiState.value.manualRelayPauseInOfflineSession)

        // Another offline telemetry tick must NOT override user's manual pause
        mock.simulateBatteryTelemetry(88, false, 4050)
        advanceUntilIdle()
        assertFalse(vm.uiState.value.bridgeActive)

        // 4. Rejoining Wi-Fi clears the session manual override so future offline transitions auto-enable again
        mock.simulateWifiState(wifiConnected = true, relayNeeded = false)
        advanceUntilIdle()
        assertFalse(vm.uiState.value.manualRelayPauseInOfflineSession)

        mock.simulateWifiState(wifiConnected = false, relayNeeded = true)
        advanceUntilIdle()
        assertTrue(vm.uiState.value.bridgeActive)
        assertTrue(vm.uiState.value.relayAutoActivated)

        // 5. Disabling auto-relay persists preference and stops auto-activated relay
        vm.setAutoRelayEnabled(false)
        advanceUntilIdle()
        assertEquals(false, persistedAutoRelay)
        assertFalse(vm.uiState.value.autoRelayEnabled)
        assertFalse(vm.uiState.value.bridgeActive)
        assertFalse(vm.uiState.value.relayAutoActivated)
    }

    @Test
    fun closeTransportOnClearFalsePreservesSharedTransportAndRuntimeRunsInBackground() = runTest(testDispatcher) {
        val logger = LyraLogger(logcatSink = { _, _, _ -> })
        var closeCalls = 0
        val baseMock = MockLyraBleTransport(
            logger = logger,
            connectDelayMs = 0L,
            rebootStepDelayMs = 0L,
            enableTelemetryHeartbeat = false
        )
        val trackedTransport = object : LyraBleTransport by baseMock {
            override fun close() {
                closeCalls++
                baseMock.close()
            }
        }

        // 1. Verify batteryUnrestricted readiness flag propagates into UI state
        val readiness = PixelRelayReadiness(
            bluetoothEnabled = true,
            internetAvailable = true,
            uplinkLabel = "5G Cellular Ready",
            tetheringHint = "BLE 5.0 Bridge Ready",
            isCellularOnly = true,
            batteryUnrestricted = true
        )
        assertTrue(readiness.batteryUnrestricted)
        assertTrue(readiness.isCellularOnly)

        // 2. Run process-wide LyraRelayRuntime with a ViewModel bound & then cleared (like swiping MainActivity)
        val serviceEvents = mutableListOf<Triple<Boolean, Boolean, Boolean>>()
        val runtimeScope = CoroutineScope(SupervisorJob() + testDispatcher)
        val runtime = LyraRelayRuntime(
            transport = trackedTransport,
            bridgeFetcher = BridgeStatusFetcher { url ->
                BridgeStatusParser.parse("""{"ollama":{"online":true},"gemini":{"configured":true}}""", url)
            },
            logger = logger,
            scope = runtimeScope,
            initialAutoRelayEnabled = true,
            onServiceStateChanged = { shouldRun, isActiveRelay, isConnected, _ ->
                serviceEvents.add(Triple(shouldRun, isActiveRelay, isConnected))
            },
            bridgePollIntervalMs = 60_000L,
            autoRelayPauseDebounceMs = 10_000L
        )

        val store = ViewModelStore()
        val vm = ViewModelProvider(
            store,
            LyraViewModel.factory(
                transport = trackedTransport,
                logger = logger,
                closeTransportOnClear = false,
                relayRuntime = runtime
            )
        )[LyraViewModel::class.java]
        runCurrent()
        vm.updateRelayReadiness(readiness)
        assertTrue(vm.uiState.value.relayReadiness.batteryUnrestricted)
        assertEquals(ConnectionState.CONNECTED, vm.uiState.value.connectionState)

        // Clear ViewModel (simulates Activity destroy / swipe away): transport MUST NOT be closed!
        store.clear()
        assertEquals(0, closeCalls)
        assertEquals(ConnectionState.CONNECTED, trackedTransport.connectionState.value)

        // While Activity/ViewModel is completely gone, Charm leaves Wi-Fi -> runtime STILL auto-activates 5G Relay!
        baseMock.simulateWifiState(wifiConnected = false, relayNeeded = true)
        runCurrent()
        assertTrue(runtime.bridgeActive.value)
        assertTrue(runtime.relayAutoActivated.value)
        assertTrue(serviceEvents.any { (shouldRun, isActiveRelay, isConnected) -> shouldRun && isActiveRelay && isConnected })

        // Charm rejoins Wi-Fi -> after 10s debounce runtime returns to Standby (shouldRun=true, isActiveRelay=false)
        baseMock.simulateWifiState(wifiConnected = true, relayNeeded = false)
        runCurrent()
        advanceTimeBy(10_500L)
        runCurrent()
        assertFalse(runtime.bridgeActive.value)
        assertTrue(runtime.shouldKeepServiceRunning)
        assertEquals(Triple(true, false, true), serviceEvents.last())

        // Contrast: default closeTransportOnClear = true closes transport on ViewModel clear
        val store2 = ViewModelStore()
        ViewModelProvider(
            store2,
            LyraViewModel.factory(
                transport = trackedTransport,
                logger = logger,
                closeTransportOnClear = true
            )
        )[LyraViewModel::class.java]
        store2.clear()
        assertEquals(1, closeCalls)

        runtime.shutdownRuntime()
        runtimeScope.cancel()
    }
}
