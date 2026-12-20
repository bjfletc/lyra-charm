package com.lyracharm.companion.protocol

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class LyraProtocolTest {

    @Test
    fun bleUuidsMatchSharedProtocolJson() {
        assertEquals("6E400001-B5A3-F393-E0A9-E50E24DCCA9E", LyraProtocol.SERVICE_UUID.toString().uppercase())
        assertEquals("6E400002-B5A3-F393-E0A9-E50E24DCCA9E", LyraProtocol.CMD_WRITE_UUID.toString().uppercase())
        assertEquals("6E400003-B5A3-F393-E0A9-E50E24DCCA9E", LyraProtocol.TELEMETRY_NOTIFY_UUID.toString().uppercase())
        assertEquals("6E400004-B5A3-F393-E0A9-E50E24DCCA9E", LyraProtocol.AUDIO_STREAM_UUID.toString().uppercase())
        assertEquals("00002902-0000-1000-8000-00805F9B34FB", LyraProtocol.CCCD_UUID.toString().uppercase())
        assertEquals("Lyra-Charm", LyraProtocol.DEVICE_NAME)
        assertEquals(8, LyraProtocol.MAX_WIFI_NETWORKS)
    }

    @Test
    fun encodeCommandsProducesNewlineDelimitedProtocolJson() {
        val setMode = LyraProtocol.encodeCommand(LyraCommand.SetMode(LyraMode.ANTIGRAVITY))
        assertTrue(setMode.endsWith("\n"))
        val setModeObj = Json.parseToJsonElement(setMode.trim()).jsonObject
        assertEquals("set_mode", setModeObj["cmd"]?.jsonPrimitive?.content)
        assertEquals("antigravity", setModeObj["mode"]?.jsonPrimitive?.content)

        val wifiAdd = LyraProtocol.encodeCommand(LyraCommand.WifiAdd("PixelTestNet", "secret123"))
        assertTrue(wifiAdd.endsWith("\n"))
        val wifiObj = Json.parseToJsonElement(wifiAdd.trim()).jsonObject
        assertEquals("wifi_add", wifiObj["cmd"]?.jsonPrimitive?.content)
        assertEquals("PixelTestNet", wifiObj["ssid"]?.jsonPrimitive?.content)
        assertEquals("secret123", wifiObj["password"]?.jsonPrimitive?.content)

        val reboot = LyraProtocol.encodeCommand(LyraCommand.Reboot("user_requested"))
        val rebootObj = Json.parseToJsonElement(reboot.trim()).jsonObject
        assertEquals("reboot", rebootObj["cmd"]?.jsonPrimitive?.content)
        assertEquals("user_requested", rebootObj["reason"]?.jsonPrimitive?.content)

        val shutdown = LyraProtocol.shutdownCommand("user_requested")
        assertTrue(shutdown.endsWith("\n"))
        val shutdownObj = Json.parseToJsonElement(shutdown.trim()).jsonObject
        assertEquals("shutdown", shutdownObj["cmd"]?.jsonPrimitive?.content)
        assertEquals("user_requested", shutdownObj["reason"]?.jsonPrimitive?.content)

        val customShutdown = LyraProtocol.encodeCommand(LyraCommand.Shutdown("overnight_battery"))
        val customShutdownObj = Json.parseToJsonElement(customShutdown.trim()).jsonObject
        assertEquals("shutdown", customShutdownObj["cmd"]?.jsonPrimitive?.content)
        assertEquals("overnight_battery", customShutdownObj["reason"]?.jsonPrimitive?.content)

        val settings = LyraProtocol.encodeCommand(
            LyraCommand.SetSettings(
                LyraSettingsUpdate(
                    sleepTimeoutSec = 90,
                    cardTimeoutSec = 10,
                    brightnessPct = 70,
                    fontStyle = FontStyleOption.MONO,
                    colorGemma = "#2DD4BF",
                    colorGemini = "#A855F7",
                    colorAntigravity = "#EC4899"
                )
            )
        )
        val settingsObj = Json.parseToJsonElement(settings.trim()).jsonObject
        assertEquals("set_settings", settingsObj["cmd"]?.jsonPrimitive?.content)
        assertEquals(90, settingsObj["sleep_timeout_sec"]?.jsonPrimitive?.int)
        assertEquals(10, settingsObj["card_timeout_sec"]?.jsonPrimitive?.int)
        assertEquals(70, settingsObj["brightness_pct"]?.jsonPrimitive?.int)
        assertEquals("mono", settingsObj["font_style"]?.jsonPrimitive?.content)
        assertEquals("#2DD4BF", settingsObj["color_gemma"]?.jsonPrimitive?.content)
        assertEquals("#A855F7", settingsObj["color_gemini"]?.jsonPrimitive?.content)
        assertEquals("#EC4899", settingsObj["color_antigravity"]?.jsonPrimitive?.content)
    }

    @Test
    fun decodeStatusResponseMatchesProtocolTelemetryFields() {
        val payload = """
            {
              "type": "status",
              "device_name": "Lyra-Charm",
              "firmware_version": "0.1.0-lyra",
              "battery_pct": 88,
              "charging": true,
              "voltage_mv": 4185,
              "active_mode": "gemma",
              "sleeping": false,
              "idle_sec": 12,
              "sleep_timeout_sec": 120,
              "card_timeout_sec": 6,
              "brightness_pct": 90,
              "font_style": "geometric",
              "mic_ready": true,
              "speaker_ready": true,
              "wifi_connected": true,
              "active_ssid": "Studio-5G",
              "rssi": -51,
              "saved_wifi_count": 3,
              "colors": {
                "gemma": "#10B981",
                "gemini": "#4285F4",
                "antigravity": "#F59E0B"
              }
            }
        """.trimIndent()

        val decoded = LyraProtocol.decodeResponse(payload)
        assertTrue(decoded is LyraResponse.Status)
        val status = (decoded as LyraResponse.Status).status
        assertEquals("Lyra-Charm", status.deviceName)
        assertEquals(88, status.batteryPct)
        assertTrue(status.charging)
        assertEquals(4185, status.voltageMv)
        assertEquals(LyraMode.GEMMA, status.modeEnum)
        assertEquals(FontStyleOption.GEOMETRIC, status.fontStyleEnum)
        assertEquals("Studio-5G", status.activeSsid)
        assertEquals(-51, status.rssi)
        assertEquals(3, status.savedWifiCount)
    }

    @Test
    fun decodeWifiListAckAndErrors() {
        val wifiJson = """{"type":"wifi_list","active_ssid":"Home-5G","networks":[{"ssid":"Home-5G","connected":true,"rssi":-52},{"ssid":"LabNet","connected":false,"rssi":-66}]}"""
        val wifiResp = LyraProtocol.decodeResponse(wifiJson)
        assertTrue(wifiResp is LyraResponse.WifiList)
        val networks = (wifiResp as LyraResponse.WifiList).networks
        assertEquals(2, networks.size)
        assertEquals("Home-5G", networks[0].ssid)
        assertTrue(networks[0].connected)
        assertEquals("LabNet", networks[1].ssid)
        assertFalse(networks[1].connected)

        val ackResp = LyraProtocol.decodeResponse("""{"type":"ack","cmd":"wifi_add","ok":true,"message":"saved"}""")
        assertTrue(ackResp is LyraResponse.Ack)
        assertTrue((ackResp as LyraResponse.Ack).ok)

        val errResp = LyraProtocol.decodeResponse("not-valid-json")
        assertTrue(errResp is LyraResponse.Error)
    }

    @Test
    fun encodeVoiceReplyIncludesCardKindAndDecodeStatusCardFields() {
        val voiceReply = LyraProtocol.encodeCommand(
            LyraCommand.VoiceReply(
                id = 7,
                mode = "gemini",
                kind = "weather",
                title = "Denver Weather",
                headline = "58F - Clear",
                subtitle = "Low 43F - Light south breeze",
                bytes = 1200
            )
        )
        assertTrue(voiceReply.endsWith("\n"))
        val vrObj = Json.parseToJsonElement(voiceReply.trim()).jsonObject
        assertEquals("voice_reply", vrObj["cmd"]?.jsonPrimitive?.content)
        assertEquals("weather", vrObj["kind"]?.jsonPrimitive?.content)
        assertEquals("Denver Weather", vrObj["title"]?.jsonPrimitive?.content)
        assertEquals("58F - Clear", vrObj["headline"]?.jsonPrimitive?.content)

        assertEquals(CardType.WEATHER, CardType.fromWire("weather"))
        assertEquals(CardType.TIMER, CardType.fromWire("timer"))
        assertEquals(CardType.FACT, CardType.fromWire("gemma"))
        assertEquals(CardType.FACT, CardType.fromWire("gemini"))

        val statusWithCard = """
            {
              "type": "status",
              "active_mode": "gemma",
              "card_active": true,
              "card_kind": "timer",
              "card_title": "Timer Set",
              "card_value": "2:00",
              "card_subtitle": "tea"
            }
        """.trimIndent()
        val decoded = LyraProtocol.decodeResponse(statusWithCard)
        assertTrue(decoded is LyraResponse.Status)
        val st = (decoded as LyraResponse.Status).status
        assertTrue(st.cardActive)
        assertEquals("timer", st.cardKind)
        assertEquals("Timer Set", st.cardTitle)
        assertEquals("2:00", st.cardValue)
        assertEquals("tea", st.cardSubtitle)
    }

    @Test
    fun encodeNativeTimerCommandsAndVoiceReplyTimerFields() {
        val voiceReplyTimer = LyraProtocol.encodeCommand(
            LyraCommand.VoiceReply(
                id = 9,
                mode = "gemma",
                kind = "timer",
                title = "Timer Set",
                headline = "0:30",
                subtitle = "tea",
                bytes = 640,
                timerSec = 30,
                timerLabel = "tea"
            )
        )
        val vrtObj = Json.parseToJsonElement(voiceReplyTimer.trim()).jsonObject
        assertEquals("voice_reply", vrtObj["cmd"]?.jsonPrimitive?.content)
        assertEquals(30, vrtObj["timer_sec"]?.jsonPrimitive?.int)
        assertEquals("tea", vrtObj["timer_label"]?.jsonPrimitive?.content)

        val startTimer = LyraProtocol.encodeCommand(LyraCommand.StartTimer(seconds = 45, label = "pasta"))
        val startObj = Json.parseToJsonElement(startTimer.trim()).jsonObject
        assertEquals("start_timer", startObj["cmd"]?.jsonPrimitive?.content)
        assertEquals(45, startObj["seconds"]?.jsonPrimitive?.int)
        assertEquals("pasta", startObj["label"]?.jsonPrimitive?.content)

        val cancelTimer = LyraProtocol.encodeCommand(LyraCommand.CancelTimer)
        val cancelObj = Json.parseToJsonElement(cancelTimer.trim()).jsonObject
        assertEquals("cancel_timer", cancelObj["cmd"]?.jsonPrimitive?.content)

        val timerStatusJson = """
            {
              "type": "status",
              "active_mode": "gemma",
              "timer_active": true,
              "timer_ringing": false,
              "timer_remaining_sec": 18,
              "timer_label": "tea"
            }
        """.trimIndent()
        val decoded = LyraProtocol.decodeResponse(timerStatusJson)
        assertTrue(decoded is LyraResponse.Status)
        val st = (decoded as LyraResponse.Status).status
        assertTrue(st.timerActive)
        assertFalse(st.timerRinging)
        assertEquals(18, st.timerRemainingSec)
        assertEquals("tea", st.timerLabel)
    }

    @Test
    fun encodeAndDecodeWindowedFramedBleAudioProtocolAndRelayNeededStatus() {
        val voiceAck = LyraProtocol.encodeCommand(LyraCommand.VoiceAck(id = 12, stage = "ready"))
        val voiceAckObj = Json.parseToJsonElement(voiceAck.trim()).jsonObject
        assertEquals("voice_ack", voiceAckObj["cmd"]?.jsonPrimitive?.content)
        assertEquals(12, voiceAckObj["id"]?.jsonPrimitive?.int)
        assertEquals("ready", voiceAckObj["stage"]?.jsonPrimitive?.content)

        val audioAck = LyraProtocol.encodeCommand(LyraCommand.AudioAck(id = 12, nextSeq = 4, missing = listOf(4, 5)))
        val audioAckObj = Json.parseToJsonElement(audioAck.trim()).jsonObject
        assertEquals("audio_ack", audioAckObj["cmd"]?.jsonPrimitive?.content)
        assertEquals(12, audioAckObj["id"]?.jsonPrimitive?.int)
        assertEquals(4, audioAckObj["next_seq"]?.jsonPrimitive?.int)
        assertEquals(listOf(4, 5), audioAckObj["missing"]?.jsonArray?.map { it.jsonPrimitive.int })

        val reqResp = LyraProtocol.decodeResponse(
            """{"type":"voice_req","id":12,"mode":"gemma","bytes":24000,"samples":48000,"chunks":55,"chunk_size":440,"codec":"ima_adpcm","framed":true}"""
        )
        assertTrue(reqResp is LyraResponse.VoiceRequest)
        val req = reqResp as LyraResponse.VoiceRequest
        assertEquals(12, req.id)
        assertEquals(55, req.chunks)
        assertEquals(440, req.chunkSize)
        assertTrue(req.framed)

        val winResp = LyraProtocol.decodeResponse("""{"type":"voice_win","id":12,"win_end":6}""")
        assertTrue(winResp is LyraResponse.VoiceWindow)
        assertEquals(12, (winResp as LyraResponse.VoiceWindow).id)
        assertEquals(6, winResp.winEnd)

        val endResp = LyraProtocol.decodeResponse("""{"type":"voice_req_end","id":12,"bytes":24000,"chunks":55}""")
        assertTrue(endResp is LyraResponse.VoiceRequestEnd)
        assertEquals(55, (endResp as LyraResponse.VoiceRequestEnd).chunks)

        val statusResp = LyraProtocol.decodeResponse("""{"type":"status","wifi_connected":false,"relay_needed":true}""")
        assertTrue(statusResp is LyraResponse.Status)
        val st = (statusResp as LyraResponse.Status).status
        assertFalse(st.wifiConnected)
        assertTrue(st.relayNeeded)
    }
}
