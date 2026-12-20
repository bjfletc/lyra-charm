package com.lyracharm.companion.protocol

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.add
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.decodeFromJsonElement
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import java.util.UUID

enum class LyraMode(
    val wireValue: String,
    val displayName: String,
    val subtitle: String,
    val defaultHex: String
) {
    GEMMA(
        wireValue = "gemma",
        displayName = "Local Gemma",
        subtitle = "On-Device Privacy",
        defaultHex = "#10B981"
    ),
    GEMINI(
        wireValue = "gemini",
        displayName = "Gemini AI Pro",
        subtitle = "Live Cloud · Ursa",
        defaultHex = "#4285F4"
    ),
    ANTIGRAVITY(
        wireValue = "antigravity",
        displayName = "Antigravity",
        subtitle = "Agentic Remote Relay",
        defaultHex = "#F59E0B"
    );

    companion object {
        fun fromWire(value: String?): LyraMode =
            entries.firstOrNull { it.wireValue.equals(value, ignoreCase = true) } ?: GEMINI
    }
}

enum class FontStyleOption(val wireValue: String, val displayName: String) {
    ROUNDED("rounded", "Rounded"),
    GEOMETRIC("geometric", "Geometric"),
    MONO("mono", "Mono"),
    EDITORIAL("editorial", "Editorial");

    companion object {
        fun fromWire(value: String?): FontStyleOption =
            entries.firstOrNull { it.wireValue.equals(value, ignoreCase = true) } ?: ROUNDED
    }
}

enum class CardType(val wireValue: String, val displayName: String) {
    INCHES("inches", "Quick Metric"),
    WEATHER_MOON("weather_moon", "Lunar & Sky"),
    CONSTELLATION("constellation", "Lyra Star Map"),
    TEXT("text", "Note Card"),
    WEATHER("weather", "Weather Live"),
    TIMER("timer", "Voice Timer"),
    FACT("fact", "Quick Fact");

    companion object {
        fun fromWire(value: String?): CardType {
            val norm = value?.trim()?.lowercase() ?: return TEXT
            return entries.firstOrNull { it.wireValue == norm } ?: when (norm) {
                "gemma", "gemini", "antigravity", "calendar", "gmail", "drive", "tasks" -> FACT
                else -> TEXT
            }
        }
    }
}

@Serializable
data class ModeColors(
    val gemma: String = "#10B981",
    val gemini: String = "#4285F4",
    val antigravity: String = "#F59E0B"
) {
    fun colorFor(mode: LyraMode): String = when (mode) {
        LyraMode.GEMMA -> gemma
        LyraMode.GEMINI -> gemini
        LyraMode.ANTIGRAVITY -> antigravity
    }
}

@Serializable
data class LyraStatus(
    val type: String = "status",
    @SerialName("device_name") val deviceName: String = LyraProtocol.DEVICE_NAME,
    @SerialName("firmware_version") val firmwareVersion: String = LyraProtocol.FIRMWARE_DEFAULT_VERSION,
    @SerialName("battery_pct") val batteryPct: Int = 94,
    val charging: Boolean = false,
    @SerialName("voltage_mv") val voltageMv: Int = 4120,
    @SerialName("active_mode") val activeMode: String = LyraMode.GEMINI.wireValue,
    val sleeping: Boolean = false,
    @SerialName("idle_sec") val idleSec: Int = 0,
    @SerialName("sleep_timeout_sec") val sleepTimeoutSec: Int = LyraProtocol.DEFAULT_SLEEP_TIMEOUT_SEC,
    @SerialName("card_timeout_sec") val cardTimeoutSec: Int = LyraProtocol.DEFAULT_CARD_TIMEOUT_SEC,
    @SerialName("brightness_pct") val brightnessPct: Int = LyraProtocol.DEFAULT_BRIGHTNESS_PCT,
    @SerialName("font_style") val fontStyle: String = LyraProtocol.DEFAULT_FONT_STYLE,
    @SerialName("mic_ready") val micReady: Boolean = true,
    @SerialName("speaker_ready") val speakerReady: Boolean = true,
    @SerialName("wifi_connected") val wifiConnected: Boolean = true,
    @SerialName("active_ssid") val activeSsid: String = "Home-5G",
    val rssi: Int = -54,
    @SerialName("saved_wifi_count") val savedWifiCount: Int = 2,
    @SerialName("card_active") val cardActive: Boolean = false,
    @SerialName("card_kind") val cardKind: String = "none",
    @SerialName("card_title") val cardTitle: String = "",
    @SerialName("card_value") val cardValue: String = "",
    @SerialName("card_subtitle") val cardSubtitle: String = "",
    @SerialName("timer_active") val timerActive: Boolean = false,
    @SerialName("timer_ringing") val timerRinging: Boolean = false,
    @SerialName("timer_remaining_sec") val timerRemainingSec: Int = 0,
    @SerialName("timer_label") val timerLabel: String = "",
    @SerialName("relay_needed") val relayNeeded: Boolean = false,
    val colors: ModeColors = ModeColors()
) {
    val modeEnum: LyraMode get() = LyraMode.fromWire(activeMode)
    val fontStyleEnum: FontStyleOption get() = FontStyleOption.fromWire(fontStyle)
}

@Serializable
data class WifiNetworkEntry(
    val ssid: String,
    val connected: Boolean = false,
    val rssi: Int? = null,
    val secured: Boolean = true
)

data class LyraSettingsUpdate(
    val sleepTimeoutSec: Int? = null,
    val cardTimeoutSec: Int? = null,
    val brightnessPct: Int? = null,
    val fontStyle: FontStyleOption? = null,
    val colorGemma: String? = null,
    val colorGemini: String? = null,
    val colorAntigravity: String? = null
)

sealed interface LyraCommand {
    data object GetStatus : LyraCommand
    data class SetMode(val mode: LyraMode) : LyraCommand
    data class ShowCard(
        val cardType: CardType,
        val title: String,
        val headline: String,
        val subtitle: String
    ) : LyraCommand
    data object DismissCard : LyraCommand
    data object WifiList : LyraCommand
    data class WifiAdd(val ssid: String, val password: String) : LyraCommand
    data class WifiRemove(val ssid: String) : LyraCommand
    data class SetSettings(val settings: LyraSettingsUpdate) : LyraCommand
    data object Wake : LyraCommand
    data object Sleep : LyraCommand
    data class Reboot(val reason: String = "user_requested") : LyraCommand
    data class Shutdown(val reason: String = "user_requested") : LyraCommand
    data class SetAvailability(
        val gemma: Boolean,
        val gemini: Boolean,
        val antigravity: Boolean,
        val via: String = "5G BLE"
    ) : LyraCommand
    data class StartTimer(
        val seconds: Int,
        val label: String = "Timer"
    ) : LyraCommand
    data object CancelTimer : LyraCommand
    data class VoiceReply(
        val id: Int,
        val mode: String,
        val kind: String = "text",
        val title: String,
        val headline: String,
        val subtitle: String,
        val bytes: Int,
        val codec: String = "ima_adpcm",
        val timerSec: Int = 0,
        val timerLabel: String = ""
    ) : LyraCommand
    data class VoiceReplyEnd(
        val id: Int,
        val bytes: Int,
        val ok: Boolean = true,
        val error: String = ""
    ) : LyraCommand
    data class VoiceAck(
        val id: Int,
        val stage: String
    ) : LyraCommand
    data class AudioAck(
        val id: Int,
        val nextSeq: Int,
        val missing: List<Int> = emptyList()
    ) : LyraCommand
}

sealed interface LyraResponse {
    data class Status(val status: LyraStatus) : LyraResponse
    data class WifiList(val networks: List<WifiNetworkEntry>, val activeSsid: String? = null) : LyraResponse
    data class Ack(val cmd: String?, val ok: Boolean, val message: String = "") : LyraResponse
    data class VoiceRequest(
        val id: Int,
        val mode: String,
        val bytes: Int,
        val samples: Int,
        val chunks: Int = 0,
        val chunkSize: Int = 440,
        val framed: Boolean = false,
        val codec: String = "ima_adpcm",
        val simulatedText: String = ""
    ) : LyraResponse
    data class VoiceWindow(
        val id: Int,
        val winEnd: Int
    ) : LyraResponse
    data class VoiceRequestEnd(
        val id: Int,
        val bytes: Int,
        val chunks: Int = 0
    ) : LyraResponse
    data class Error(val raw: String, val reason: String) : LyraResponse
}

object LyraProtocol {
    const val SCHEMA_VERSION = "1.0.0"
    const val DEVICE_NAME = "Lyra-Charm"
    const val FIRMWARE_DEFAULT_VERSION = "0.1.0-lyra"
    const val HARDWARE_TARGET = "Waveshare ESP32-S3-Touch-AMOLED-1.75-B"

    const val SERVICE_UUID_STRING = "6E400001-B5A3-F393-E0A9-E50E24DCCA9E"
    const val CMD_WRITE_UUID_STRING = "6E400002-B5A3-F393-E0A9-E50E24DCCA9E"
    const val TELEMETRY_NOTIFY_UUID_STRING = "6E400003-B5A3-F393-E0A9-E50E24DCCA9E"
    const val AUDIO_STREAM_UUID_STRING = "6E400004-B5A3-F393-E0A9-E50E24DCCA9E"
    const val CCCD_UUID_STRING = "00002902-0000-1000-8000-00805F9B34FB"

    val SERVICE_UUID: UUID = UUID.fromString(SERVICE_UUID_STRING)
    val CMD_WRITE_UUID: UUID = UUID.fromString(CMD_WRITE_UUID_STRING)
    val TELEMETRY_NOTIFY_UUID: UUID = UUID.fromString(TELEMETRY_NOTIFY_UUID_STRING)
    val AUDIO_STREAM_UUID: UUID = UUID.fromString(AUDIO_STREAM_UUID_STRING)
    val CCCD_UUID: UUID = UUID.fromString(CCCD_UUID_STRING)

    const val DEFAULT_SLEEP_TIMEOUT_SEC = 150
    const val DEFAULT_CARD_TIMEOUT_SEC = 8
    const val DEFAULT_BRIGHTNESS_PCT = 85
    const val DEFAULT_FONT_STYLE = "rounded"
    const val MAX_WIFI_NETWORKS = 8

    val json: Json = Json {
        ignoreUnknownKeys = true
        encodeDefaults = true
        explicitNulls = false
    }

    fun encodeCommand(command: LyraCommand): String {
        val obj: JsonObject = when (command) {
            LyraCommand.GetStatus -> buildJsonObject {
                put("cmd", "get_status")
            }
            is LyraCommand.SetMode -> buildJsonObject {
                put("cmd", "set_mode")
                put("mode", command.mode.wireValue)
            }
            is LyraCommand.ShowCard -> buildJsonObject {
                put("cmd", "show_card")
                put("card_type", command.cardType.wireValue)
                put("kind", command.cardType.wireValue)
                put("title", command.title)
                put("headline", command.headline)
                put("subtitle", command.subtitle)
            }
            LyraCommand.DismissCard -> buildJsonObject {
                put("cmd", "dismiss_card")
            }
            LyraCommand.WifiList -> buildJsonObject {
                put("cmd", "wifi_list")
            }
            is LyraCommand.WifiAdd -> buildJsonObject {
                put("cmd", "wifi_add")
                put("ssid", command.ssid)
                put("password", command.password)
            }
            is LyraCommand.WifiRemove -> buildJsonObject {
                put("cmd", "wifi_remove")
                put("ssid", command.ssid)
            }
            is LyraCommand.SetSettings -> buildJsonObject {
                put("cmd", "set_settings")
                command.settings.sleepTimeoutSec?.let { put("sleep_timeout_sec", it) }
                command.settings.cardTimeoutSec?.let { put("card_timeout_sec", it) }
                command.settings.brightnessPct?.let { put("brightness_pct", it) }
                command.settings.fontStyle?.let { put("font_style", it.wireValue) }
                command.settings.colorGemma?.let { put("color_gemma", it) }
                command.settings.colorGemini?.let { put("color_gemini", it) }
                command.settings.colorAntigravity?.let { put("color_antigravity", it) }
            }
            LyraCommand.Wake -> buildJsonObject {
                put("cmd", "wake")
            }
            LyraCommand.Sleep -> buildJsonObject {
                put("cmd", "sleep")
            }
            is LyraCommand.Reboot -> buildJsonObject {
                put("cmd", "reboot")
                put("reason", command.reason)
            }
            is LyraCommand.Shutdown -> buildJsonObject {
                put("cmd", "shutdown")
                put("reason", command.reason)
            }
            is LyraCommand.SetAvailability -> buildJsonObject {
                put("cmd", "set_availability")
                put("gemma", command.gemma)
                put("gemini", command.gemini)
                put("antigravity", command.antigravity)
                put("via", command.via)
            }
            is LyraCommand.StartTimer -> buildJsonObject {
                put("cmd", "start_timer")
                put("seconds", command.seconds)
                if (command.label.isNotBlank()) {
                    put("label", command.label)
                }
            }
            LyraCommand.CancelTimer -> buildJsonObject {
                put("cmd", "cancel_timer")
            }
            is LyraCommand.VoiceReply -> buildJsonObject {
                put("cmd", "voice_reply")
                put("id", command.id)
                put("mode", command.mode)
                put("kind", command.kind)
                put("title", command.title)
                put("headline", command.headline)
                put("subtitle", command.subtitle)
                put("bytes", command.bytes)
                put("codec", command.codec)
                if (command.timerSec != 0) {
                    put("timer_sec", command.timerSec)
                    if (command.timerLabel.isNotBlank()) {
                        put("timer_label", command.timerLabel)
                    }
                }
            }
            is LyraCommand.VoiceReplyEnd -> buildJsonObject {
                put("cmd", "voice_reply_end")
                put("id", command.id)
                put("bytes", command.bytes)
                put("ok", command.ok)
                if (command.error.isNotBlank()) {
                    put("error", command.error)
                }
            }
            is LyraCommand.VoiceAck -> buildJsonObject {
                put("cmd", "voice_ack")
                put("id", command.id)
                put("stage", command.stage)
            }
            is LyraCommand.AudioAck -> buildJsonObject {
                put("cmd", "audio_ack")
                put("id", command.id)
                put("next_seq", command.nextSeq)
                put("missing", buildJsonArray {
                    command.missing.forEach { add(it) }
                })
            }
        }
        return json.encodeToString(JsonObject.serializer(), obj) + "\n"
    }

    fun shutdownCommand(reason: String = "user_requested"): String =
        encodeCommand(LyraCommand.Shutdown(reason))

    fun encodeStatus(status: LyraStatus): String =
        json.encodeToString(LyraStatus.serializer(), status) + "\n"

    fun decodeResponse(line: String): LyraResponse {
        val trimmed = line.trim()
        if (trimmed.isEmpty()) {
            return LyraResponse.Error(line, "Empty payload")
        }
        return try {
            val element = json.parseToJsonElement(trimmed).jsonObject
            when (val type = element["type"]?.jsonPrimitive?.contentOrNull) {
                "status" -> {
                    val status = json.decodeFromJsonElement<LyraStatus>(element)
                    LyraResponse.Status(status)
                }
                "wifi_list" -> {
                    val activeSsid = element["active_ssid"]?.jsonPrimitive?.contentOrNull
                    val networksElement = element["networks"]?.jsonArray
                    val networks = networksElement?.mapNotNull { item ->
                        when (item) {
                            is JsonPrimitive -> {
                                val ssid = item.contentOrNull ?: return@mapNotNull null
                                WifiNetworkEntry(
                                    ssid = ssid,
                                    connected = ssid == activeSsid
                                )
                            }
                            is JsonObject -> {
                                val ssid = item["ssid"]?.jsonPrimitive?.contentOrNull ?: return@mapNotNull null
                                WifiNetworkEntry(
                                    ssid = ssid,
                                    connected = item["connected"]?.jsonPrimitive?.booleanOrNull
                                        ?: (ssid == activeSsid),
                                    rssi = item["rssi"]?.jsonPrimitive?.contentOrNull?.toIntOrNull(),
                                    secured = item["secured"]?.jsonPrimitive?.booleanOrNull ?: true
                                )
                            }
                            else -> null
                        }
                    }.orEmpty()
                    LyraResponse.WifiList(networks = networks, activeSsid = activeSsid)
                }
                "ack" -> {
                    val cmd = element["cmd"]?.jsonPrimitive?.contentOrNull
                    val ok = element["ok"]?.jsonPrimitive?.booleanOrNull ?: true
                    val message = element["message"]?.jsonPrimitive?.contentOrNull
                        ?: element["error"]?.jsonPrimitive?.contentOrNull
                        ?: ""
                    LyraResponse.Ack(cmd = cmd, ok = ok, message = message)
                }
                "voice_req" -> {
                    LyraResponse.VoiceRequest(
                        id = element["id"]?.jsonPrimitive?.contentOrNull?.toIntOrNull() ?: 0,
                        mode = element["mode"]?.jsonPrimitive?.contentOrNull ?: "gemini",
                        bytes = element["bytes"]?.jsonPrimitive?.contentOrNull?.toIntOrNull() ?: 0,
                        samples = element["samples"]?.jsonPrimitive?.contentOrNull?.toIntOrNull() ?: 0,
                        chunks = element["chunks"]?.jsonPrimitive?.contentOrNull?.toIntOrNull() ?: 0,
                        chunkSize = element["chunk_size"]?.jsonPrimitive?.contentOrNull?.toIntOrNull() ?: 440,
                        framed = element["framed"]?.jsonPrimitive?.booleanOrNull ?: false,
                        codec = element["codec"]?.jsonPrimitive?.contentOrNull ?: "ima_adpcm",
                        simulatedText = element["text"]?.jsonPrimitive?.contentOrNull.orEmpty()
                    )
                }
                "voice_win" -> {
                    LyraResponse.VoiceWindow(
                        id = element["id"]?.jsonPrimitive?.contentOrNull?.toIntOrNull() ?: 0,
                        winEnd = element["win_end"]?.jsonPrimitive?.contentOrNull?.toIntOrNull() ?: 0
                    )
                }
                "voice_req_end" -> {
                    LyraResponse.VoiceRequestEnd(
                        id = element["id"]?.jsonPrimitive?.contentOrNull?.toIntOrNull() ?: 0,
                        bytes = element["bytes"]?.jsonPrimitive?.contentOrNull?.toIntOrNull() ?: 0,
                        chunks = element["chunks"]?.jsonPrimitive?.contentOrNull?.toIntOrNull() ?: 0
                    )
                }
                else -> LyraResponse.Error(trimmed, "Unknown response type: $type")
            }
        } catch (ex: Exception) {
            LyraResponse.Error(trimmed, ex.message ?: "Malformed JSON")
        }
    }
}
