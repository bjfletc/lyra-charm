package com.lyracharm.companion.network

import com.lyracharm.companion.BuildConfig
import com.lyracharm.companion.audio.ImaAdpcmCodec
import com.lyracharm.companion.logging.LyraLogger
import com.lyracharm.companion.protocol.LyraProtocol
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import java.net.HttpURLConnection
import java.net.URL

data class BleVoiceRelayResult(
    val ok: Boolean,
    val mode: String = "gemini",
    val kind: String = "text",
    val title: String = "LYRA 5G BLE",
    val headline: String = "Done",
    val subtitle: String = "",
    val timerSec: Int = 0,
    val timerLabel: String = "",
    val transcript: String = "",
    val replyAdpcm: ByteArray = ByteArray(0),
    val error: String = ""
)

/**
 * Relays ESP32-S3 BLE voice turns over the Pixel's 5G / Wi-Fi uplink to `lyra-bridge`
 * (trying LAN first, then Tailscale Funnel HTTPS with X-Lyra-Token).
 */
class BleVoiceRelayClient(
    private val fallbackUrl: String = BuildConfig.LYRA_TAILSCALE_BRIDGE_URL,
    private val authToken: String = BuildConfig.LYRA_BRIDGE_AUTH_TOKEN,
    private val isOnCellularOnly: () -> Boolean = { false },
    private val logger: LyraLogger = LyraLogger.shared
) {
    internal fun candidateUrls(
        primaryUrl: String,
        cellularOnly: Boolean = isOnCellularOnly()
    ): List<String> {
        val urls = mutableListOf<String>()
        val p = BridgeBackendsSnapshot.normalizeBaseUrl(primaryUrl)
        if (p.isNotBlank()) urls.add(p)
        val fb = fallbackUrl.trim()
        if (fb.isNotBlank()) {
            val s = BridgeBackendsSnapshot.normalizeBaseUrl(fb)
            if (urls.none { it.equals(s, ignoreCase = true) }) {
                urls.add(s)
            }
        }
        if (cellularOnly) {
            val nonLan = urls.filterNot { BridgeBackendsSnapshot.isPrivateLanUrl(it) }
            if (nonLan.isNotEmpty()) {
                return nonLan
            }
        }
        return urls
    }

    suspend fun relayVoice(
        adpcmBytes: ByteArray,
        currentMode: String,
        primaryBridgeUrl: String,
        simulatedText: String = ""
    ): BleVoiceRelayResult = withContext(Dispatchers.IO) {
        if (simulatedText.isNotBlank()) {
            return@withContext relaySimulatedText(simulatedText, currentMode, primaryBridgeUrl)
        }
        if (adpcmBytes.size < ImaAdpcmCodec.HEADER_BYTES) {
            return@withContext BleVoiceRelayResult(ok = false, error = "Empty BLE audio")
        }

        val candidates = candidateUrls(primaryBridgeUrl)
        var lastErr = "Bridge unreachable"

        for (base in candidates) {
            val isHttps = base.startsWith("https://", ignoreCase = true)
            val endpoint = "$base/voice"
            var conn: HttpURLConnection? = null
            try {
                conn = (URL(endpoint).openConnection() as HttpURLConnection).apply {
                    requestMethod = "POST"
                    doOutput = true
                    connectTimeout = if (isHttps) 12_000 else 1_800
                    readTimeout = 60_000
                    setRequestProperty("Content-Type", "audio/x-ima-adpcm")
                    setRequestProperty("X-Lyra-Current-Mode", currentMode)
                    if (authToken.isNotBlank()) {
                        setRequestProperty("X-Lyra-Token", authToken)
                    }
                    setFixedLengthStreamingMode(adpcmBytes.size)
                }
                conn.outputStream.use { it.write(adpcmBytes) }

                val code = conn.responseCode
                if (code in 200..299) {
                    val mode = conn.getHeaderField("X-Lyra-Mode") ?: currentMode
                    val kind = conn.getHeaderField("X-Lyra-Card-Kind")?.takeIf { it.isNotBlank() } ?: "text"
                    val title = conn.getHeaderField("X-Lyra-Card-Title")?.takeIf { it.isNotBlank() } ?: "LYRA 5G BLE"
                    val headline = conn.getHeaderField("X-Lyra-Card-Value")?.takeIf { it.isNotBlank() }
                        ?: conn.getHeaderField("X-Lyra-Card-Headline")?.takeIf { it.isNotBlank() }
                        ?: "Done"
                    val subtitle = conn.getHeaderField("X-Lyra-Card-Sub")?.takeIf { it.isNotBlank() }
                        ?: conn.getHeaderField("X-Lyra-Card-Subtitle")
                        ?: ""
                    val timerSec = conn.getHeaderField("X-Lyra-Timer-Sec")?.trim()?.toIntOrNull() ?: 0
                    val timerLabel = conn.getHeaderField("X-Lyra-Timer-Label")?.trim() ?: ""
                    val transcript = conn.getHeaderField("X-Lyra-Transcript") ?: ""
                    val pcm16 = conn.inputStream.use { it.readBytes() }
                    val replyAdpcm = if (pcm16.size >= 4) ImaAdpcmCodec.encodePcm16Le(pcm16) else ByteArray(0)
                    logger.i(
                        TAG,
                        "5G BLE relay OK via $base: mode=$mode kind=$kind timerSec=$timerSec pcm=${pcm16.size}B -> adpcm=${replyAdpcm.size}B"
                    )
                    return@withContext BleVoiceRelayResult(
                        ok = true,
                        mode = mode,
                        kind = kind,
                        title = title,
                        headline = headline,
                        subtitle = subtitle,
                        timerSec = timerSec,
                        timerLabel = timerLabel,
                        transcript = transcript,
                        replyAdpcm = replyAdpcm
                    )
                } else {
                    lastErr = "HTTP $code"
                    logger.w(TAG, "Relay POST $endpoint returned HTTP $code")
                }
            } catch (ex: Exception) {
                lastErr = ex.message?.take(36) ?: "Network error"
                logger.w(TAG, "Relay POST $endpoint failed: $lastErr")
            } finally {
                conn?.disconnect()
            }
        }
        BleVoiceRelayResult(ok = false, error = lastErr)
    }

    private fun relaySimulatedText(
        prompt: String,
        currentMode: String,
        primaryBridgeUrl: String
    ): BleVoiceRelayResult {
        val candidates = candidateUrls(primaryBridgeUrl)
        var lastErr = "Bridge unreachable"

        for (base in candidates) {
            val isHttps = base.startsWith("https://", ignoreCase = true)
            var conn: HttpURLConnection? = null
            try {
                val payload = buildJsonObject {
                    put("prompt", prompt)
                    put("preferred_mode", currentMode)
                }.toString().toByteArray(Charsets.UTF_8)

                conn = (URL("$base/query").openConnection() as HttpURLConnection).apply {
                    requestMethod = "POST"
                    doOutput = true
                    connectTimeout = if (isHttps) 12_000 else 1_800
                    readTimeout = 45_000
                    setRequestProperty("Content-Type", "application/json")
                    if (authToken.isNotBlank()) {
                        setRequestProperty("X-Lyra-Token", authToken)
                    }
                    setFixedLengthStreamingMode(payload.size)
                }
                conn.outputStream.use { it.write(payload) }
                val code = conn.responseCode
                if (code !in 200..299) {
                    lastErr = "HTTP $code"
                    continue
                }
                val raw = conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
                conn.disconnect()
                conn = null

                val root = LyraProtocol.json.parseToJsonElement(raw).jsonObject
                val cardObj = root["card"] as? JsonObject
                val mode = root["target_mode"]?.jsonPrimitive?.contentOrNull ?: currentMode
                val kind = cardObj?.get("kind")?.jsonPrimitive?.contentOrNull?.takeIf { it.isNotBlank() }
                    ?: root["card_kind"]?.jsonPrimitive?.contentOrNull?.takeIf { it.isNotBlank() }
                    ?: "text"
                val title = cardObj?.get("title")?.jsonPrimitive?.contentOrNull?.takeIf { it.isNotBlank() }
                    ?: root["card_title"]?.jsonPrimitive?.contentOrNull?.takeIf { it.isNotBlank() }
                    ?: "LOCAL GEMMA"
                val headline = cardObj?.get("value")?.jsonPrimitive?.contentOrNull?.takeIf { it.isNotBlank() }
                    ?: cardObj?.get("headline")?.jsonPrimitive?.contentOrNull?.takeIf { it.isNotBlank() }
                    ?: root["card_value"]?.jsonPrimitive?.contentOrNull?.takeIf { it.isNotBlank() }
                    ?: root["card_headline"]?.jsonPrimitive?.contentOrNull?.takeIf { it.isNotBlank() }
                    ?: "Done"
                val subtitle = cardObj?.get("subtitle")?.jsonPrimitive?.contentOrNull?.takeIf { it.isNotBlank() }
                    ?: cardObj?.get("sub")?.jsonPrimitive?.contentOrNull?.takeIf { it.isNotBlank() }
                    ?: root["card_sub"]?.jsonPrimitive?.contentOrNull?.takeIf { it.isNotBlank() }
                    ?: root["card_subtitle"]?.jsonPrimitive?.contentOrNull
                    ?: ""
                val timerSec = root["timer_sec"]?.jsonPrimitive?.contentOrNull?.toIntOrNull() ?: 0
                val timerLabel = root["timer_label"]?.jsonPrimitive?.contentOrNull?.trim() ?: ""
                val replyText = root["response_text"]?.jsonPrimitive?.contentOrNull.orEmpty()

                val replyAdpcm = if (replyText.isNotBlank()) {
                    fetchTtsAdpcm(base, replyText, isHttps)
                } else {
                    ByteArray(0)
                }

                logger.i(
                    TAG,
                    "5G BLE text relay OK via $base: mode=$mode kind=$kind timerSec=$timerSec title=$title adpcm=${replyAdpcm.size}B"
                )
                return BleVoiceRelayResult(
                    ok = true,
                    mode = mode,
                    kind = kind,
                    title = title,
                    headline = headline,
                    subtitle = subtitle,
                    timerSec = timerSec,
                    timerLabel = timerLabel,
                    transcript = prompt,
                    replyAdpcm = replyAdpcm
                )
            } catch (ex: Exception) {
                lastErr = ex.message?.take(36) ?: "Network error"
                logger.w(TAG, "Relay POST $base/query failed: $lastErr")
            } finally {
                conn?.disconnect()
            }
        }
        return BleVoiceRelayResult(ok = false, error = lastErr)
    }

    private fun fetchTtsAdpcm(base: String, text: String, isHttps: Boolean): ByteArray {
        var conn: HttpURLConnection? = null
        return try {
            val payload = buildJsonObject { put("text", text) }.toString().toByteArray(Charsets.UTF_8)
            conn = (URL("$base/tts").openConnection() as HttpURLConnection).apply {
                requestMethod = "POST"
                doOutput = true
                connectTimeout = if (isHttps) 12_000 else 1_800
                readTimeout = 30_000
                setRequestProperty("Content-Type", "application/json")
                if (authToken.isNotBlank()) {
                    setRequestProperty("X-Lyra-Token", authToken)
                }
                setFixedLengthStreamingMode(payload.size)
            }
            conn.outputStream.use { it.write(payload) }
            if (conn.responseCode in 200..299) {
                val pcm = conn.inputStream.use { it.readBytes() }
                if (pcm.size >= 4) ImaAdpcmCodec.encodePcm16Le(pcm) else ByteArray(0)
            } else {
                ByteArray(0)
            }
        } catch (_: Exception) {
            ByteArray(0)
        } finally {
            conn?.disconnect()
        }
    }

    companion object {
        private const val TAG = "BleVoiceRelay"
    }
}
