package com.lyracharm.companion.network

import com.lyracharm.companion.BuildConfig
import com.lyracharm.companion.protocol.LyraMode
import com.lyracharm.companion.protocol.LyraProtocol
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import java.net.HttpURLConnection
import java.net.URL

data class TierAvailability(
    val key: String,
    val available: Boolean,
    val status: String,
    val label: String,
    val cooldownSec: Int = 0,
    val detail: String = ""
) {
    val badgeText: String
        get() = if (available) "Ready" else "Unavailable"

    val shortReason: String
        get() = when (status.lowercase()) {
            "ready" -> "Ready"
            "cooldown" -> if (cooldownSec > 0) "Rate Limited (${cooldownSec}s)" else "Rate Limited"
            "cap_reached" -> if (detail.contains("credit", ignoreCase = true) || detail.contains("quota", ignoreCase = true)) {
                "Credits / Quota"
            } else {
                "Spend Cap Hit"
            }
            "offline" -> "Offline"
            "unconfigured" -> "Not Configured"
            else -> if (available) "Ready" else "Unavailable"
        }
}

data class BridgeBudget(
    val monthlyCapUsd: Double = 20.0,
    val estimatedMonthUsd: Double = 0.0,
    val monthCalls: Int = 0,
    val capReached: Boolean = false,
    val monthKey: String = ""
) {
    val usageFraction: Float
        get() = if (monthlyCapUsd <= 0.0) {
            if (capReached) 1f else 0f
        } else {
            (estimatedMonthUsd / monthlyCapUsd).toFloat().coerceIn(0f, 1f)
        }
}

enum class DirectGeminiProbeOutcome {
    READY,
    CREDITS_OR_QUOTA,
    OFFLINE
}

data class DirectGeminiProbeResult(
    val outcome: DirectGeminiProbeOutcome,
    val detail: String
)

fun interface GeminiDirectProbe {
    suspend fun probe(): DirectGeminiProbeResult
}

class HttpGeminiDirectProbe(
    private val apiKey: String = BuildConfig.LYRA_GEMINI_API_KEY,
    private val timeoutMs: Int = 3_000
) : GeminiDirectProbe {

    override suspend fun probe(): DirectGeminiProbeResult = withContext(Dispatchers.IO) {
        val trimmedKey = apiKey.trim()
        if (trimmedKey.isEmpty()) {
            return@withContext DirectGeminiProbeResult(
                outcome = DirectGeminiProbeOutcome.CREDITS_OR_QUOTA,
                detail = "API credits / quota unavailable"
            )
        }
        var connection: HttpURLConnection? = null
        try {
            val url = URL("https://generativelanguage.googleapis.com/v1beta/models/gemini-4-helium?key=$trimmedKey")
            connection = (url.openConnection() as HttpURLConnection).apply {
                requestMethod = "GET"
                connectTimeout = timeoutMs
                readTimeout = timeoutMs
                setRequestProperty("Accept", "application/json")
            }
            val code = connection.responseCode
            when {
                code == HttpURLConnection.HTTP_OK -> DirectGeminiProbeResult(
                    outcome = DirectGeminiProbeOutcome.READY,
                    detail = "Direct Cloud (PC offline)"
                )
                code == 401 || code == 402 || code == 403 || code == 429 -> DirectGeminiProbeResult(
                    outcome = DirectGeminiProbeOutcome.CREDITS_OR_QUOTA,
                    detail = "API credits / quota unavailable"
                )
                else -> DirectGeminiProbeResult(
                    outcome = DirectGeminiProbeOutcome.OFFLINE,
                    detail = "No internet connection"
                )
            }
        } catch (_: Exception) {
            DirectGeminiProbeResult(
                outcome = DirectGeminiProbeOutcome.OFFLINE,
                detail = "No internet connection"
            )
        } finally {
            connection?.disconnect()
        }
    }
}

data class BridgeBackendsSnapshot(
    val reachable: Boolean,
    val bridgeUrl: String,
    val tiers: Map<String, TierAvailability> = emptyMap(),
    val budget: BridgeBudget? = null,
    val activeTimerCount: Int = 0,
    val lastUpdatedMs: Long = 0L,
    val errorMessage: String? = null
) {
    fun tierForKey(key: String): TierAvailability? = tiers[key]

    fun tierForMode(mode: LyraMode): TierAvailability? = tiers[mode.wireValue]

    fun isModeUnavailable(mode: LyraMode): Boolean {
        val tier = tiers[mode.wireValue]
        return if (tier != null) !tier.available else !reachable
    }

    val isTailscaleLink: Boolean
        get() = reachable && bridgeUrl.startsWith("https://", ignoreCase = true) && bridgeUrl.contains(".ts.net", ignoreCase = true)

    val isDirectCloudOnly: Boolean
        get() = !reachable && (tiers["gemini"]?.available == true)

    fun orderedTiers(): List<TierAvailability> {
        val known = ORDERED_TIER_KEYS.mapNotNull { tiers[it] }
        val extras = tiers.entries
            .filter { it.key !in ORDERED_TIER_KEYS }
            .map { it.value }
        return known + extras
    }

    companion object {
        val DEFAULT_BRIDGE_URL: String =
            BuildConfig.LYRA_LAN_BRIDGE_URL.ifBlank { "http://192.168.1.100:8765" }

        val ORDERED_TIER_KEYS: List<String> = listOf(
            "gemini",
            "gemma",
            "antigravity",
            "tts_ursa",
            "tts_aoede",
            "tts_local"
        )

        val DEFAULT_TIER_LABELS: Map<String, String> = mapOf(
            "gemini" to "Gemini 4 Helium",
            "gemma" to "Local Gemma 4",
            "antigravity" to "Antigravity",
            "tts_ursa" to "Ursa Voice (Gem 3)",
            "tts_aoede" to "Aoede Voice (Gem 2.5)",
            "tts_local" to "Local Neural Voice"
        )

        private val PC_ONLY_TIER_KEYS = setOf("gemma", "antigravity", "tts_local")
        private val DIRECT_CLOUD_TIER_KEYS = setOf("gemini", "tts_ursa", "tts_aoede")

        fun offline(
            bridgeUrl: String = DEFAULT_BRIDGE_URL,
            errorMessage: String? = null
        ): BridgeBackendsSnapshot {
            val detail = errorMessage?.takeIf { it.isNotBlank() } ?: "Arch PC / Tailscale offline"
            val offlineTiers = LinkedHashMap<String, TierAvailability>()
            for (key in ORDERED_TIER_KEYS) {
                offlineTiers[key] = TierAvailability(
                    key = key,
                    available = false,
                    status = "offline",
                    label = DEFAULT_TIER_LABELS[key] ?: key,
                    cooldownSec = 0,
                    detail = detail
                )
            }
            return BridgeBackendsSnapshot(
                reachable = false,
                bridgeUrl = normalizeBaseUrl(bridgeUrl),
                tiers = offlineTiers,
                budget = null,
                activeTimerCount = 0,
                lastUpdatedMs = 0L,
                errorMessage = errorMessage
            )
        }

        fun directCloudFallback(
            bridgeUrl: String = DEFAULT_BRIDGE_URL,
            probeResult: DirectGeminiProbeResult,
            nowMs: Long = System.currentTimeMillis()
        ): BridgeBackendsSnapshot {
            val cloudAvailable = probeResult.outcome == DirectGeminiProbeOutcome.READY
            val cloudStatus = when (probeResult.outcome) {
                DirectGeminiProbeOutcome.READY -> "ready"
                DirectGeminiProbeOutcome.CREDITS_OR_QUOTA -> "cap_reached"
                DirectGeminiProbeOutcome.OFFLINE -> "offline"
            }
            val cloudDetail = probeResult.detail.ifBlank {
                when (probeResult.outcome) {
                    DirectGeminiProbeOutcome.READY -> "Direct Cloud (PC offline)"
                    DirectGeminiProbeOutcome.CREDITS_OR_QUOTA -> "API credits / quota unavailable"
                    DirectGeminiProbeOutcome.OFFLINE -> "No internet connection"
                }
            }

            val fallbackTiers = LinkedHashMap<String, TierAvailability>()
            for (key in ORDERED_TIER_KEYS) {
                val label = DEFAULT_TIER_LABELS[key] ?: key
                fallbackTiers[key] = when (key) {
                    in PC_ONLY_TIER_KEYS -> TierAvailability(
                        key = key,
                        available = false,
                        status = "offline",
                        label = label,
                        cooldownSec = 0,
                        detail = "Arch PC / Tailscale offline"
                    )
                    in DIRECT_CLOUD_TIER_KEYS -> TierAvailability(
                        key = key,
                        available = cloudAvailable,
                        status = cloudStatus,
                        label = label,
                        cooldownSec = 0,
                        detail = cloudDetail
                    )
                    else -> TierAvailability(
                        key = key,
                        available = false,
                        status = "offline",
                        label = label,
                        cooldownSec = 0,
                        detail = "Arch PC / Tailscale offline"
                    )
                }
            }
            return BridgeBackendsSnapshot(
                reachable = false,
                bridgeUrl = normalizeBaseUrl(bridgeUrl),
                tiers = fallbackTiers,
                budget = null,
                activeTimerCount = 0,
                lastUpdatedMs = nowMs,
                errorMessage = if (cloudAvailable) "Direct Cloud · Arch PC offline" else "Arch PC & Tailscale offline"
            )
        }

        fun normalizeBaseUrl(raw: String): String {
            val trimmed = raw.trim().trimEnd('/')
            if (trimmed.isEmpty()) return DEFAULT_BRIDGE_URL
            val withScheme = if (trimmed.startsWith("http://", ignoreCase = true) ||
                trimmed.startsWith("https://", ignoreCase = true)
            ) {
                trimmed
            } else {
                "http://$trimmed"
            }
            return if (withScheme.endsWith("/backends", ignoreCase = true)) {
                withScheme.removeSuffix("/backends").removeSuffix("/BACKENDS").trimEnd('/')
            } else {
                withScheme
            }
        }

        fun backendsEndpoint(raw: String): String = "${normalizeBaseUrl(raw)}/backends"

        fun isPrivateLanUrl(url: String): Boolean {
            val normalized = normalizeBaseUrl(url)
            val host = runCatching { URL(normalized).host.lowercase() }.getOrDefault("").trim()
            if (host.isEmpty()) return false
            if (host == "localhost" || host == "::1" || host.endsWith(".local")) return true
            val parts = host.split('.')
            if (parts.size == 4) {
                val a = parts[0].toIntOrNull() ?: return false
                val b = parts[1].toIntOrNull() ?: return false
                if (parts[2].toIntOrNull() == null || parts[3].toIntOrNull() == null) return false
                return when {
                    a == 127 -> true
                    a == 10 -> true
                    a == 192 && b == 168 -> true
                    a == 172 && b in 16..31 -> true
                    else -> false
                }
            }
            return false
        }
    }
}

object BridgeStatusParser {

    fun parse(
        rawJson: String,
        bridgeUrl: String,
        nowMs: Long = System.currentTimeMillis()
    ): BridgeBackendsSnapshot {
        val normalizedUrl = BridgeBackendsSnapshot.normalizeBaseUrl(bridgeUrl)
        val trimmed = rawJson.trim()
        if (trimmed.isEmpty()) {
            return BridgeBackendsSnapshot.offline(normalizedUrl, "Empty bridge response")
        }
        return try {
            val root = LyraProtocol.json.parseToJsonElement(trimmed).jsonObject
            val parsedTiers = LinkedHashMap<String, TierAvailability>()

            val availabilityObj = root["availability"] as? JsonObject
            if (availabilityObj != null) {
                for ((key, value) in availabilityObj) {
                    val item = value as? JsonObject ?: continue
                    val available = item["available"]?.jsonPrimitive?.booleanOrNull ?: false
                    val status = item["status"]?.jsonPrimitive?.contentOrNull
                        ?: if (available) "ready" else "offline"
                    val label = item["label"]?.jsonPrimitive?.contentOrNull
                        ?.takeIf { it.isNotBlank() }
                        ?: BridgeBackendsSnapshot.DEFAULT_TIER_LABELS[key]
                        ?: key
                    val cooldownSec = item["cooldown_sec"]?.jsonPrimitive?.intOrNull ?: 0
                    val detail = item["detail"]?.jsonPrimitive?.contentOrNull.orEmpty()
                    parsedTiers[key] = TierAvailability(
                        key = key,
                        available = available,
                        status = status,
                        label = label,
                        cooldownSec = cooldownSec.coerceAtLeast(0),
                        detail = detail
                    )
                }
            } else {
                // Backward-compatible fallback for older bridge responses without "availability"
                val geminiObj = root["gemini"] as? JsonObject
                if (geminiObj != null) {
                    val configured = geminiObj["configured"]?.jsonPrimitive?.booleanOrNull ?: false
                    parsedTiers["gemini"] = TierAvailability(
                        key = "gemini",
                        available = configured,
                        status = if (configured) "ready" else "unconfigured",
                        label = BridgeBackendsSnapshot.DEFAULT_TIER_LABELS.getValue("gemini"),
                        detail = geminiObj["detail"]?.jsonPrimitive?.contentOrNull.orEmpty()
                    )
                }
                val ollamaObj = root["ollama"] as? JsonObject
                if (ollamaObj != null) {
                    val online = ollamaObj["online"]?.jsonPrimitive?.booleanOrNull ?: false
                    parsedTiers["gemma"] = TierAvailability(
                        key = "gemma",
                        available = online,
                        status = if (online) "ready" else "offline",
                        label = BridgeBackendsSnapshot.DEFAULT_TIER_LABELS.getValue("gemma"),
                        detail = ollamaObj["detail"]?.jsonPrimitive?.contentOrNull.orEmpty()
                    )
                }
                val agyObj = root["antigravity"] as? JsonObject
                if (agyObj != null) {
                    val live = agyObj["live_configured"]?.jsonPrimitive?.booleanOrNull ?: false
                    parsedTiers["antigravity"] = TierAvailability(
                        key = "antigravity",
                        available = live,
                        status = if (live) "ready" else "offline",
                        label = BridgeBackendsSnapshot.DEFAULT_TIER_LABELS.getValue("antigravity"),
                        detail = agyObj["detail"]?.jsonPrimitive?.contentOrNull.orEmpty()
                    )
                }
            }

            val budgetObj = root["budget"] as? JsonObject
            val budget = budgetObj?.let { b ->
                BridgeBudget(
                    monthlyCapUsd = b["monthly_cap_usd"]?.jsonPrimitive?.doubleOrNull ?: 20.0,
                    estimatedMonthUsd = b["estimated_month_usd"]?.jsonPrimitive?.doubleOrNull ?: 0.0,
                    monthCalls = b["month_calls"]?.jsonPrimitive?.intOrNull ?: 0,
                    capReached = b["cap_reached"]?.jsonPrimitive?.booleanOrNull ?: false,
                    monthKey = b["month_key"]?.jsonPrimitive?.contentOrNull.orEmpty()
                )
            }

            val timersCount = runCatching { root["timers"]?.jsonArray?.size ?: 0 }.getOrDefault(0)

            BridgeBackendsSnapshot(
                reachable = true,
                bridgeUrl = normalizedUrl,
                tiers = parsedTiers,
                budget = budget,
                activeTimerCount = timersCount,
                lastUpdatedMs = nowMs,
                errorMessage = null
            )
        } catch (ex: Exception) {
            BridgeBackendsSnapshot.offline(
                bridgeUrl = normalizedUrl,
                errorMessage = "Bridge JSON parse error: ${ex.message ?: "malformed"}"
            )
        }
    }
}

fun interface BridgeStatusFetcher {
    suspend fun fetch(baseUrl: String): BridgeBackendsSnapshot
}

class HttpBridgeStatusFetcher(
    private val connectTimeoutMs: Int = 1_800,
    private val readTimeoutMs: Int = 3_000,
    private val fallbackUrl: String = BuildConfig.LYRA_TAILSCALE_BRIDGE_URL,
    private val authToken: String = BuildConfig.LYRA_BRIDGE_AUTH_TOKEN,
    private val geminiProbe: GeminiDirectProbe = HttpGeminiDirectProbe(),
    private val isOnCellularOnly: () -> Boolean = { false },
    private val singleEndpointFetcher: ((String, Int) -> BridgeBackendsSnapshot)? = null
) : BridgeStatusFetcher {

    private fun fetchSingle(normalized: String, connTimeout: Int): BridgeBackendsSnapshot {
        singleEndpointFetcher?.let { return it(normalized, connTimeout) }
        val endpoint = BridgeBackendsSnapshot.backendsEndpoint(normalized)
        var connection: HttpURLConnection? = null
        return try {
            val url = URL(endpoint)
            connection = (url.openConnection() as HttpURLConnection).apply {
                requestMethod = "GET"
                connectTimeout = connTimeout
                readTimeout = readTimeoutMs
                setRequestProperty("Accept", "application/json")
                if (authToken.isNotBlank()) {
                    setRequestProperty("X-Lyra-Token", authToken)
                }
            }
            val code = connection.responseCode
            if (code !in 200..299) {
                BridgeBackendsSnapshot.offline(normalized, "HTTP $code from bridge")
            } else {
                val body = connection.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
                BridgeStatusParser.parse(body, normalized)
            }
        } catch (ex: Exception) {
            BridgeBackendsSnapshot.offline(
                bridgeUrl = normalized,
                errorMessage = ex.message ?: "Arch PC / Tailscale offline"
            )
        } finally {
            connection?.disconnect()
        }
    }

    override suspend fun fetch(baseUrl: String): BridgeBackendsSnapshot = withContext(Dispatchers.IO) {
        val primary = BridgeBackendsSnapshot.normalizeBaseUrl(baseUrl)
        val fbRaw = fallbackUrl.trim()
        val secondary = if (fbRaw.isNotEmpty()) BridgeBackendsSnapshot.normalizeBaseUrl(fbRaw) else ""
        val hasDistinctSecondary = secondary.isNotEmpty() && !secondary.equals(primary, ignoreCase = true)

        val candidates = buildList {
            val skipPrimaryLan = isOnCellularOnly() &&
                BridgeBackendsSnapshot.isPrivateLanUrl(primary) &&
                hasDistinctSecondary &&
                !BridgeBackendsSnapshot.isPrivateLanUrl(secondary)
            if (!skipPrimaryLan) {
                add(primary to connectTimeoutMs)
            }
            if (hasDistinctSecondary) {
                add(secondary to maxOf(connectTimeoutMs, 3_500))
            }
        }

        var lastUrl = primary
        for ((candidateUrl, timeout) in candidates) {
            lastUrl = candidateUrl
            val snap = fetchSingle(candidateUrl, timeout)
            if (snap.reachable) {
                return@withContext snap
            }
        }
        // Both LAN & Tailscale bridge endpoints failed -> probe Gemini Direct Cloud
        val directResult = runCatching { geminiProbe.probe() }.getOrElse {
            DirectGeminiProbeResult(
                outcome = DirectGeminiProbeOutcome.OFFLINE,
                detail = "No internet connection"
            )
        }
        BridgeBackendsSnapshot.directCloudFallback(
            bridgeUrl = lastUrl,
            probeResult = directResult
        )
    }
}
