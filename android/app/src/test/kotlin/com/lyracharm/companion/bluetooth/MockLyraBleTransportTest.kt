package com.lyracharm.companion.bluetooth

import com.lyracharm.companion.logging.LyraLogger
import com.lyracharm.companion.protocol.FontStyleOption
import com.lyracharm.companion.protocol.LyraMode
import com.lyracharm.companion.protocol.LyraProtocol
import com.lyracharm.companion.protocol.LyraSettingsUpdate
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class MockLyraBleTransportTest {

    private fun newTransport(logger: LyraLogger = LyraLogger(logcatSink = { _, _, _ -> })): MockLyraBleTransport {
        return MockLyraBleTransport(
            logger = logger,
            connectDelayMs = 0L,
            rebootStepDelayMs = 0L,
            enableTelemetryHeartbeat = false
        )
    }

    @Test
    fun connectDisconnectAndReconnectLifecycle() = runTest {
        val transport = newTransport()
        assertEquals(ConnectionState.DISCONNECTED, transport.connectionState.value)

        val connected = transport.connect()
        assertTrue(connected.ok)
        assertEquals(ConnectionState.CONNECTED, transport.connectionState.value)

        transport.disconnect()
        assertEquals(ConnectionState.DISCONNECTED, transport.connectionState.value)

        val reconnected = transport.reconnect()
        assertTrue(reconnected.ok)
        assertEquals(ConnectionState.CONNECTED, transport.connectionState.value)
        transport.close()
    }

    @Test
    fun batteryTelemetryAndModeSleepWakeTransitions() = runTest {
        val transport = newTransport()
        transport.connect()

        transport.simulateBatteryTelemetry(batteryPct = 67, charging = true, voltageMv = 4045)
        assertEquals(67, transport.status.value.batteryPct)
        assertTrue(transport.status.value.charging)
        assertEquals(4045, transport.status.value.voltageMv)

        assertTrue(transport.setMode(LyraMode.GEMMA).ok)
        assertEquals(LyraMode.GEMMA, transport.status.value.modeEnum)

        assertTrue(transport.sleep().ok)
        assertTrue(transport.status.value.sleeping)

        assertTrue(transport.wake().ok)
        assertFalse(transport.status.value.sleeping)
        transport.close()
    }

    @Test
    fun wifiCredentialAddRemoveAndCapacityLimit() = runTest {
        val logger = LyraLogger(logcatSink = { _, _, _ -> })
        val transport = newTransport(logger)
        transport.connect()

        // Default primary mock SSID is Home-WiFi
        assertEquals("Home-WiFi", transport.status.value.activeSsid)
        assertTrue(transport.wifiNetworks.value.any { it.ssid == "Home-WiFi" && it.connected })

        // Add new Wi-Fi network (including '&' and spaces in dummy test password)
        val addRes = transport.addWifiNetwork("PixelTestNet", "Dummy&Pass 2026!")
        assertTrue(addRes.ok)
        assertEquals("PixelTestNet", transport.status.value.activeSsid)
        assertEquals(3, transport.wifiNetworks.value.size)
        assertTrue(transport.wifiNetworks.value.any { it.ssid == "PixelTestNet" && it.connected })

        // Verify password was redacted in logs
        assertTrue(logger.entries.value.none { it.message.contains("Dummy&Pass") })

        // Empty SSID rejected
        assertFalse(transport.addWifiNetwork("   ", "1234").ok)

        // Remove newly added network
        val removeRes = transport.removeWifiNetwork("PixelTestNet")
        assertTrue(removeRes.ok)
        assertEquals(2, transport.wifiNetworks.value.size)
        assertFalse(transport.wifiNetworks.value.any { it.ssid == "PixelTestNet" })

        // Fill up to MAX_WIFI_NETWORKS (8)
        for (i in 1..6) {
            assertTrue(transport.addWifiNetwork("Net-$i", "pass-$i").ok)
        }
        assertEquals(LyraProtocol.MAX_WIFI_NETWORKS, transport.wifiNetworks.value.size)
        assertFalse(transport.addWifiNetwork("OverflowNet", "pass").ok)
        transport.close()
    }

    @Test
    fun settingsSyncAndRemoteBluetoothRebootCycle() = runTest {
        val transport = newTransport()
        transport.connect()

        val settingsRes = transport.updateSettings(
            LyraSettingsUpdate(
                sleepTimeoutSec = 95,
                cardTimeoutSec = 12,
                brightnessPct = 72,
                fontStyle = FontStyleOption.EDITORIAL,
                colorGemma = "#2DD4BF",
                colorGemini = "#A855F7",
                colorAntigravity = "#EC4899"
            )
        )
        assertTrue(settingsRes.ok)
        assertEquals(95, transport.status.value.sleepTimeoutSec)
        assertEquals(12, transport.status.value.cardTimeoutSec)
        assertEquals(72, transport.status.value.brightnessPct)
        assertEquals(FontStyleOption.EDITORIAL, transport.status.value.fontStyleEnum)
        assertEquals("#2DD4BF", transport.status.value.colors.gemma)
        assertEquals("#A855F7", transport.status.value.colors.gemini)
        assertEquals("#EC4899", transport.status.value.colors.antigravity)

        // Put charm to sleep, then run remote BLE reboot cycle
        transport.sleep()
        assertTrue(transport.status.value.sleeping)

        val rebootRes = transport.reboot("unit_test_reboot")
        assertTrue(rebootRes.ok)
        assertEquals(ConnectionState.CONNECTED, transport.connectionState.value)
        assertNull(transport.rebootCountdownSec.value)
        assertFalse(transport.status.value.sleeping)
        assertEquals(0, transport.status.value.idleSec)
        transport.close()
    }
}
