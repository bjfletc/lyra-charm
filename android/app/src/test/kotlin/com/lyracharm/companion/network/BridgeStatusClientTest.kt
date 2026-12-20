package com.lyracharm.companion.network

import com.lyracharm.companion.bluetooth.MockLyraBleTransport
import com.lyracharm.companion.logging.LyraLogger
import com.lyracharm.companion.protocol.LyraMode
import com.lyracharm.companion.ui.LyraViewModel
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class BridgeStatusClientTest {

    private val testDispatcher = StandardTestDispatcher()

    @Before
    fun setUp() {
        Dispatchers.setMain(testDispatcher)
    }

    @After
    fun tearDown() {
        Dispatchers.resetMain()
    }

    @Test
    fun parsesAllSixAvailabilityTiersAndBudgetFromBackendsContract() {
        val payload = """
            {
              "ollama": {"online": true, "default_model": "gemma4:12b"},
              "gemini": {"configured": true, "default_model": "gemini-4-helium"},
              "antigravity": {"live_configured": true},
              "availability": {
                "gemini": {
                  "available": false,
                  "status": "cap_reached",
                  "label": "Gemini 4 Helium",
                  "cooldown_sec": 0,
                  "detail": "Monthly cap reached ($20.00)"
                },
                "tts_ursa": {
                  "available": false,
                  "status": "cooldown",
                  "label": "Ursa Voice (Gem 3)",
                  "cooldown_sec": 420,
                  "detail": "HTTP 429 cooldown"
                },
                "tts_aoede": {
                  "available": true,
                  "status": "ready",
                  "label": "Aoede Voice (Gem 2.5)",
                  "cooldown_sec": 0,
                  "detail": "Ready"
                },
                "tts_local": {
                  "available": true,
                  "status": "ready",
                  "label": "Local Neural Voice",
                  "cooldown_sec": 0,
                  "detail": "edge-tts fallback ready"
                },
                "gemma": {
                  "available": true,
                  "status": "ready",
                  "label": "Local Gemma 4 (12b)",
                  "cooldown_sec": 0,
                  "detail": "Ollama online"
                },
                "antigravity": {
                  "available": false,
                  "status": "offline",
                  "label": "Antigravity",
                  "cooldown_sec": 0,
                  "detail": "Sidebar heartbeat stale"
                }
              },
              "budget": {
                "monthly_cap_usd": 20.0,
                "estimated_month_usd": 20.0,
                "month_calls": 412,
                "cap_reached": true,
                "month_key": "2026-12"
              },
              "timers": [{"id": "t1", "label": "Tea"}]
            }
        """.trimIndent()

        val snapshot = BridgeStatusParser.parse(payload, "192.168.1.100:8765", nowMs = 1000L)
        assertTrue(snapshot.reachable)
        assertEquals("http://192.168.1.100:8765", snapshot.bridgeUrl)
        assertEquals(6, snapshot.orderedTiers().size)
        assertEquals(1, snapshot.activeTimerCount)

        // Gemini capped -> unavailable
        val gemini = snapshot.tierForKey("gemini")
        assertNotNull(gemini)
        assertFalse(gemini!!.available)
        assertEquals("Unavailable", gemini.badgeText)
        assertEquals("Spend Cap Hit", gemini.shortReason)
        assertTrue(snapshot.isModeUnavailable(LyraMode.GEMINI))

        // Ursa rate limited -> unavailable with cooldown seconds
        val ursa = snapshot.tierForKey("tts_ursa")
        assertNotNull(ursa)
        assertFalse(ursa!!.available)
        assertEquals("Unavailable", ursa.badgeText)
        assertEquals("Rate Limited (420s)", ursa.shortReason)

        // Gemma & Aoede & Local TTS ready
        assertTrue(snapshot.tierForKey("gemma")!!.available)
        assertFalse(snapshot.isModeUnavailable(LyraMode.GEMMA))
        assertTrue(snapshot.tierForKey("tts_aoede")!!.available)
        assertTrue(snapshot.tierForKey("tts_local")!!.available)

        // Antigravity offline -> unavailable
        assertTrue(snapshot.isModeUnavailable(LyraMode.ANTIGRAVITY))
        assertEquals("Offline", snapshot.tierForKey("antigravity")!!.shortReason)

        // Budget parsed cleanly
        val budget = snapshot.budget
        assertNotNull(budget)
        assertTrue(budget!!.capReached)
        assertEquals(20.0, budget.monthlyCapUsd, 0.001)
        assertEquals(1.0f, budget.usageFraction, 0.001f)
    }

    @Test
    fun gracefullyHandlesLegacyBackendsOfflineAndUrlNormalization() {
        // URL normalization
        assertEquals("http://192.168.1.100:8765/backends", BridgeBackendsSnapshot.backendsEndpoint("192.168.1.100:8765"))
        assertEquals("http://192.168.1.100:8765/backends", BridgeBackendsSnapshot.backendsEndpoint("http://192.168.1.100:8765/backends/"))
        assertEquals("${BridgeBackendsSnapshot.DEFAULT_BRIDGE_URL}/backends", BridgeBackendsSnapshot.backendsEndpoint("   "))

        // Legacy payload without "availability" still derives 3 mode tiers cleanly
        val legacyJson = """
            {
              "ollama": {"online": true, "detail": "Online"},
              "gemini": {"configured": false, "detail": "No key"},
              "antigravity": {"live_configured": true, "detail": "Live"}
            }
        """.trimIndent()
        val legacy = BridgeStatusParser.parse(legacyJson, BridgeBackendsSnapshot.DEFAULT_BRIDGE_URL)
        assertTrue(legacy.reachable)
        assertTrue(legacy.tierForKey("gemma")!!.available)
        assertFalse(legacy.tierForKey("gemini")!!.available)
        assertEquals("Not Configured", legacy.tierForKey("gemini")!!.shortReason)
        assertTrue(legacy.tierForKey("antigravity")!!.available)

        // Offline / unreachable Arch PC or Tailscale marks Local Gemma, Gemini & Antigravity Unavailable
        val broken = BridgeStatusParser.parse("{bad-json", BridgeBackendsSnapshot.DEFAULT_BRIDGE_URL)
        assertFalse(broken.reachable)
        assertEquals(6, broken.orderedTiers().size)
        assertTrue(broken.isModeUnavailable(LyraMode.GEMMA))
        assertTrue(broken.isModeUnavailable(LyraMode.GEMINI))
        assertTrue(broken.isModeUnavailable(LyraMode.ANTIGRAVITY))
        assertEquals("Unavailable", broken.tierForKey("gemma")!!.badgeText)
        assertEquals("Offline", broken.tierForKey("gemma")!!.shortReason)

        // Tailscale URL detection
        val tsSnap = BridgeStatusParser.parse(legacyJson, "https://my-host.tail00000.ts.net")
        assertTrue(tsSnap.reachable)
        assertTrue(tsSnap.isTailscaleLink)
    }

    @Test
    fun directCloudFallbackKeepsGeminiReadyWhenArchPcAndTailscaleAreOffline() = runTest(testDispatcher) {
        val attemptedUrls = mutableListOf<String>()
        val fetcher = HttpBridgeStatusFetcher(
            fallbackUrl = "https://my-host.tail00000.ts.net",
            authToken = "",
            geminiProbe = GeminiDirectProbe {
                DirectGeminiProbeResult(
                    outcome = DirectGeminiProbeOutcome.READY,
                    detail = "Direct Cloud (PC offline)"
                )
            },
            singleEndpointFetcher = { url, _ ->
                attemptedUrls.add(url)
                BridgeBackendsSnapshot.offline(url, "Connection refused")
            }
        )

        val snapshot = fetcher.fetch("http://192.168.1.100:8765")
        assertEquals(
            listOf("http://192.168.1.100:8765", "https://my-host.tail00000.ts.net"),
            attemptedUrls
        )
        assertFalse(snapshot.reachable)
        assertTrue(snapshot.isDirectCloudOnly)

        // PC-dependent tiers must be marked unavailable
        assertTrue(snapshot.isModeUnavailable(LyraMode.GEMMA))
        assertTrue(snapshot.isModeUnavailable(LyraMode.ANTIGRAVITY))
        assertFalse(snapshot.tierForKey("gemma")!!.available)
        assertEquals("Arch PC / Tailscale offline", snapshot.tierForKey("gemma")!!.detail)
        assertFalse(snapshot.tierForKey("antigravity")!!.available)
        assertFalse(snapshot.tierForKey("tts_local")!!.available)

        // Gemini + Cloud voices remain Ready via Direct Cloud
        assertFalse(snapshot.isModeUnavailable(LyraMode.GEMINI))
        assertTrue(snapshot.tierForKey("gemini")!!.available)
        assertEquals("Direct Cloud (PC offline)", snapshot.tierForKey("gemini")!!.detail)
        assertTrue(snapshot.tierForKey("tts_ursa")!!.available)
        assertTrue(snapshot.tierForKey("tts_aoede")!!.available)

        // Credits/quota failure marks Gemini & cloud voices cap_reached
        val quotaSnap = BridgeBackendsSnapshot.directCloudFallback(
            bridgeUrl = "https://my-host.tail00000.ts.net",
            probeResult = DirectGeminiProbeResult(
                outcome = DirectGeminiProbeOutcome.CREDITS_OR_QUOTA,
                detail = "API credits / quota unavailable"
            )
        )
        assertFalse(quotaSnap.isDirectCloudOnly)
        assertTrue(quotaSnap.isModeUnavailable(LyraMode.GEMINI))
        assertEquals("cap_reached", quotaSnap.tierForKey("gemini")!!.status)
        assertEquals("Credits / Quota", quotaSnap.tierForKey("gemini")!!.shortReason)
        assertFalse(quotaSnap.tierForKey("tts_ursa")!!.available)
        assertFalse(quotaSnap.tierForKey("tts_aoede")!!.available)

        // No internet marks all 6 tiers offline
        val noNetSnap = BridgeBackendsSnapshot.directCloudFallback(
            bridgeUrl = "https://my-host.tail00000.ts.net",
            probeResult = DirectGeminiProbeResult(
                outcome = DirectGeminiProbeOutcome.OFFLINE,
                detail = "No internet connection"
            )
        )
        assertFalse(noNetSnap.isDirectCloudOnly)
        assertTrue(noNetSnap.isModeUnavailable(LyraMode.GEMINI))
        assertEquals("offline", noNetSnap.tierForKey("gemini")!!.status)
        assertEquals("No internet connection", noNetSnap.tierForKey("gemini")!!.detail)
    }

    @Test
    fun viewModelRefreshesBridgeAvailabilityAndUpdatesHostCleanly() = runTest(testDispatcher) {
        val logger = LyraLogger(logcatSink = { _, _, _ -> })
        val mock = MockLyraBleTransport(
            logger = logger,
            connectDelayMs = 0L,
            rebootStepDelayMs = 0L,
            enableTelemetryHeartbeat = false
        )
        val fakeFetcher = BridgeStatusFetcher { url ->
            BridgeStatusParser.parse(
                """
                {
                  "availability": {
                    "gemini": {"available": false, "status": "cooldown", "label": "Gemini 4 Helium", "cooldown_sec": 90},
                    "gemma": {"available": true, "status": "ready", "label": "Local Gemma 4"}
                  }
                }
                """.trimIndent(),
                url
            )
        }
        val vm = LyraViewModel(
            transport = mock,
            logger = logger,
            bridgeFetcher = fakeFetcher,
            autoConnectOnStart = true,
            enableBridgePolling = false
        )
        advanceUntilIdle()

        vm.updateBridgeUrl("192.168.1.99:8765")
        advanceUntilIdle()

        assertEquals("http://192.168.1.99:8765", vm.uiState.value.bridgeUrl)
        assertTrue(vm.uiState.value.bridgeStatus.reachable)
        assertTrue(vm.uiState.value.bridgeStatus.isModeUnavailable(LyraMode.GEMINI))
        assertFalse(vm.uiState.value.bridgeStatus.isModeUnavailable(LyraMode.GEMMA))
    }

    @Test
    fun cellularDirectRoutingSkipsPrivateLanUrlsAndHitsTailscaleFunnelImmediately() = runTest(testDispatcher) {
        // RFC1918 & localhost detection
        assertTrue(BridgeBackendsSnapshot.isPrivateLanUrl("http://192.168.1.100:8765"))
        assertTrue(BridgeBackendsSnapshot.isPrivateLanUrl("http://10.0.0.15:8765"))
        assertTrue(BridgeBackendsSnapshot.isPrivateLanUrl("http://172.16.4.2:8765"))
        assertTrue(BridgeBackendsSnapshot.isPrivateLanUrl("http://172.31.255.1:8765"))
        assertTrue(BridgeBackendsSnapshot.isPrivateLanUrl("http://127.0.0.1:8765"))
        assertTrue(BridgeBackendsSnapshot.isPrivateLanUrl("http://localhost:8765"))
        assertFalse(BridgeBackendsSnapshot.isPrivateLanUrl("http://172.32.0.1:8765"))
        assertFalse(BridgeBackendsSnapshot.isPrivateLanUrl("https://my-host.tail00000.ts.net"))

        // BleVoiceRelayClient skips LAN IP when on cellular-only 5G
        val relayClient = BleVoiceRelayClient(
            fallbackUrl = "https://my-host.tail00000.ts.net",
            authToken = "dummy-token",
            isOnCellularOnly = { true },
            logger = LyraLogger(logcatSink = { _, _, _ -> })
        )
        assertEquals(
            listOf("https://my-host.tail00000.ts.net"),
            relayClient.candidateUrls("http://192.168.1.100:8765", cellularOnly = true)
        )
        assertEquals(
            listOf("http://192.168.1.100:8765", "https://my-host.tail00000.ts.net"),
            relayClient.candidateUrls("http://192.168.1.100:8765", cellularOnly = false)
        )

        // HttpBridgeStatusFetcher also skips LAN IP when on cellular-only 5G
        val attempted = mutableListOf<String>()
        val fetcher = HttpBridgeStatusFetcher(
            fallbackUrl = "https://my-host.tail00000.ts.net",
            authToken = "",
            isOnCellularOnly = { true },
            singleEndpointFetcher = { url, _ ->
                attempted.add(url)
                BridgeStatusParser.parse("""{"ollama":{"online":true},"gemini":{"configured":true}}""", url)
            }
        )
        val snap = fetcher.fetch("http://192.168.1.100:8765")
        assertTrue(snap.reachable)
        assertTrue(snap.isTailscaleLink)
        assertEquals(listOf("https://my-host.tail00000.ts.net"), attempted)
    }
}
