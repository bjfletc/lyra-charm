package com.lyracharm.companion.ui

import com.lyracharm.companion.bluetooth.ConnectionState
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
import com.lyracharm.companion.service.PixelRelayReadiness
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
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
}
