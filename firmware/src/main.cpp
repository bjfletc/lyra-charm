// Lyra Charm ESP32-S3 Firmware Main Entry
// Target: Waveshare ESP32-S3-Touch-AMOLED-1.75-B
//
// Wires together:
//   - AXP2101 Battery PMU telemetry
//   - Auto-sleep / dormant mode manager (2.5 min default, PWR/BOOT/IMU/BLE/USB wake)
//   - NVS-backed Wi-Fi credential store
//   - ES7210 dual-mic + ES8311 speaker 16kHz I2S audio pipeline with lip-sync visemes
//   - LVGL 9 circular 466x466 Lyra 3D Memoji UI + PiP visual cards
//   - NimBLE GATT service (6E400001-B5A3-F393-E0A9-E50E24DCCA9E)
//   - Native USB-C CDC Serial JSON-lines control

#ifdef ESP_PLATFORM

#include <Arduino.h>
#include <HTTPClient.h>
#include <TouchDrvCSTXXX.hpp>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <Wire.h>
#include <esp_heap_caps.h>
#include <mbedtls/base64.h>
#include <time.h>

#include <cstdio>
#include <cstring>

#include "lyra_adpcm.hpp"
#include "lyra_audio.hpp"
#include "lyra_battery.hpp"
#include "lyra_ble_audio.hpp"
#include "lyra_config.hpp"
#include "lyra_hal.hpp"
#include "lyra_logger.hpp"
#include "lyra_power.hpp"
#include "lyra_protocol.hpp"
#include "lyra_ui.hpp"
#include "lyra_wifi_store.hpp"

#if defined(__has_include)
#if __has_include("lyra_local_secrets.hpp")
#include "lyra_local_secrets.hpp"
#define LYRA_HAS_LOCAL_SECRETS 1
#endif
#endif

#ifndef LYRA_HAS_LAN_BRIDGE_URL
inline constexpr const char* LYRA_LAN_BRIDGE_URL = lyra::config::DEFAULT_BRIDGE_URL;
#endif

#ifndef LYRA_HAS_REMOTE_BRIDGE_SECRETS
inline constexpr const char* LYRA_TAILSCALE_BRIDGE_URL = "";
inline constexpr const char* LYRA_BRIDGE_AUTH_TOKEN    = "";
#endif

#ifndef LYRA_HAS_GEMINI_API_KEY
inline constexpr const char* LYRA_GEMINI_API_KEY = "";
#endif

#ifndef LYRA_HAS_HOME_CITY
inline constexpr const char* LYRA_HOME_CITY = "";
#endif

namespace {

lyra::Esp32BatteryHal        g_battery_hal;
lyra::Esp32DisplayHal        g_display_hal;
lyra::Esp32AudioHal          g_audio_hal;
lyra::Esp32StorageHal        g_storage_hal;
lyra::Esp32SystemHal         g_system_hal;
lyra::Esp32BleTransport      g_ble_transport;
lyra::Esp32UsbSerialTransport g_usb_transport;

lyra::LyraLogger    g_logger(&g_system_hal, 128);
lyra::LyraBattery   g_battery(g_battery_hal, &g_logger);
lyra::LyraPower     g_power(g_display_hal, g_system_hal, &g_logger);
lyra::LyraWifiStore g_wifi_store(g_storage_hal, &g_logger);
lyra::LyraAudio     g_audio(g_audio_hal, &g_logger);
lyra::LyraUi        g_ui(g_display_hal, &g_logger);
lyra::LyraProtocol  g_protocol(g_system_hal,
                               g_battery,
                               g_power,
                               g_wifi_store,
                               g_audio,
                               g_ui,
                               &g_logger);

uint64_t g_last_battery_poll_ms  = 0;
uint64_t g_last_bridge_probe_ms  = 0;
bool     g_bridge_online         = true;
bool     g_bridge_via_tailscale  = false;
bool     g_gemini_direct_mode    = false;
bool     g_last_wifi_connected   = false;
uint64_t g_gemini_direct_cooldown_until_ms = 0;

// Pixel 5G <-> BLE 5.0 Voice & Availability Relay state
bool        g_ble_relay_ready       = false;
bool        g_ble_relay_gemma       = false;
bool        g_ble_relay_gemini      = false;
bool        g_ble_relay_antigravity = false;
std::string g_ble_relay_via         = "5G BLE";
uint64_t    g_ble_relay_last_ms     = 0;
uint32_t    g_ble_voice_req_id      = 0;

bool                  g_ble_reply_active      = false;
bool                  g_ble_reply_done        = false;
bool                  g_ble_reply_ok          = false;
uint32_t              g_ble_reply_id          = 0;
bool                  g_ble_ack_ready         = false;
bool                  g_ble_ack_relaying      = false;
bool                  g_ble_audio_ack_rx      = false;
uint16_t              g_ble_audio_ack_next    = 0;
std::vector<uint16_t> g_ble_audio_ack_missing;
uint32_t              g_ble_last_tx_bytes     = 0;
uint32_t              g_ble_last_tx_chunks    = 0;
uint32_t              g_ble_last_tx_retries   = 0;
bool                  g_ble_last_ack_ok       = false;
std::string           g_ble_reply_mode;
std::string           g_ble_reply_kind;
std::string           g_ble_reply_title;
std::string           g_ble_reply_headline;
std::string           g_ble_reply_subtitle;
int                   g_ble_reply_timer_sec   = 0;
std::string           g_ble_reply_timer_label;
std::string           g_ble_reply_error;
uint8_t*              g_ble_reply_adpcm_buf   = nullptr;
size_t                g_ble_reply_adpcm_cap   = 0;
size_t                g_ble_reply_adpcm_len   = 0;
size_t                g_ble_reply_expected    = 0;

uint64_t g_last_touch_ms         = 0;
uint64_t g_last_boot_release_ms  = 0;
bool     g_boot_pressed          = false;
bool     g_boot_woke_from_sleep  = false;
bool     g_boot_voice_handled    = false;
uint64_t g_boot_press_ms         = 0;
bool     g_voice_recording       = false;
bool     g_voice_via_touch       = false;
uint64_t g_voice_record_start_ms = 0;
uint64_t g_voice_last_meter_ms   = 0;
uint32_t g_voice_last_sec_shown  = 0;
uint16_t g_voice_peak_accum      = 0;
uint8_t* g_voice_adpcm_buf       = nullptr;
size_t   g_voice_adpcm_cap       = 0;
lyra::ImaAdpcmStreamEncoder g_adpcm_encoder;
TouchDrvCST92xx g_touch;
bool     g_touch_ready           = false;
bool     g_touch_was_down        = false;
lyra::BrainMode g_last_mode      = lyra::BrainMode::Gemini;

constexpr uint64_t BATTERY_POLL_INTERVAL_MS      = 5000;
constexpr uint64_t BRIDGE_PROBE_INTERVAL_MS      = 45000;
constexpr uint64_t GEMINI_DIRECT_COOLDOWN_MS     = 15ULL * 60ULL * 1000ULL;
constexpr uint32_t WIFI_CONNECT_TIMEOUT_MS       = 6000;
constexpr int32_t  LAN_CONNECT_TIMEOUT_MS             = 1800;
constexpr int32_t  TAILSCALE_CONNECT_TIMEOUT_MS       = 5000;
constexpr int32_t  TAILSCALE_VOICE_CONNECT_TIMEOUT_MS = 15000;
constexpr int32_t  GEMINI_DIRECT_CONNECT_TIMEOUT_MS   = 10000;
constexpr uint64_t BLE_RELAY_STALE_MS                 = 120000;
constexpr uint64_t BLE_RELAY_VOICE_TIMEOUT_MS         = 50000;
constexpr size_t   BLE_REPLY_ADPCM_MAX_BYTES          = 128U * 1024U;  // <= 16s @ 16kHz IMA-ADPCM
constexpr size_t   GEMINI_DIRECT_MAX_WAV_SAMPLES = 960000U;     // 120s @ 8kHz = 1.92 MB
constexpr size_t   GEMINI_TTS_MAX_JSON_BYTES     = 1024U * 1024U;
constexpr size_t   GEMINI_TTS_MAX_OUT_SAMPLES    = 16000U * 12U;  // <= 12s @ 16kHz mono
constexpr uint64_t BOOT_HOLD_THRESHOLD_MS   = 250;
constexpr uint64_t VOICE_MIN_RECORD_MS      = 300;
constexpr uint32_t VOICE_MAX_REC_SEC        = 300;                                                          // 5 minutes
constexpr size_t   VOICE_MAX_REC_SAMPLES    = lyra::config::hw::AUDIO_SAMPLE_RATE_HZ * VOICE_MAX_REC_SEC;  // 4,800,000 samples
constexpr size_t   VOICE_ADPCM_BUF_BYTES    = 2460U * 1024U;                                               // ~2.40 MB in 8MB OPI PSRAM
constexpr size_t   VOICE_ADPCM_FALLBACK_BYTES = 256U * 1024U;                                              // 32s fallback
constexpr size_t   VOICE_MAX_REPLY_BYTES    = 384 * 1024;                                                  // <= 12s @ 16kHz mono

void* allocPsramOrHeap(size_t bytes) {
    void* ptr = heap_caps_malloc(bytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (ptr == nullptr) {
        ptr = malloc(bytes);
    }
    return ptr;
}

uint8_t* allocVoiceAdpcmBuffer(size_t& out_cap) {
    uint8_t* buf = static_cast<uint8_t*>(allocPsramOrHeap(VOICE_ADPCM_BUF_BYTES));
    if (buf != nullptr) {
        out_cap = VOICE_ADPCM_BUF_BYTES;
        return buf;
    }
    buf = static_cast<uint8_t*>(allocPsramOrHeap(VOICE_ADPCM_FALLBACK_BYTES));
    if (buf != nullptr) {
        out_cap = VOICE_ADPCM_FALLBACK_BYTES;
        return buf;
    }
    out_cap = 0;
    return nullptr;
}

bool isHttpsUrl(const std::string& url) {
    return url.rfind("https://", 0) == 0;
}

std::vector<std::string> buildBridgeCandidates() {
    std::vector<std::string> urls;
    std::string              lan_url(LYRA_LAN_BRIDGE_URL[0] != '\0' ? LYRA_LAN_BRIDGE_URL
                                                                    : lyra::config::DEFAULT_BRIDGE_URL);
    std::string              ts_url(LYRA_TAILSCALE_BRIDGE_URL);

    bool on_home_wifi = false;
#ifdef LYRA_HAS_LOCAL_SECRETS
    if (WiFi.status() == WL_CONNECTED) {
        on_home_wifi = (std::string(WiFi.SSID().c_str()) == std::string(LYRA_DEFAULT_WIFI_SSID));
    }
#endif

    if (on_home_wifi || ts_url.empty()) {
        if (!lan_url.empty()) urls.push_back(lan_url);
        if (!ts_url.empty()) urls.push_back(ts_url);
    } else {
        // Away from home Wi-Fi (e.g. Pixel Hotspot or travel Wi-Fi): go straight to Tailscale Funnel!
        urls.push_back(ts_url);
        if (!lan_url.empty()) urls.push_back(lan_url);
    }
    return urls;
}

bool parseAvailabilityFlag(const std::string& body, const char* tier_key, bool default_val) {
    size_t avail_pos = body.find("\"availability\"");
    if (avail_pos == std::string::npos) {
        return default_val;
    }
    std::string needle = std::string("\"") + tier_key + "\"";
    size_t      key_pos = body.find(needle, avail_pos);
    if (key_pos == std::string::npos) {
        return default_val;
    }
    size_t flag_pos = body.find("\"available\"", key_pos);
    if (flag_pos == std::string::npos || flag_pos > key_pos + 160) {
        return default_val;
    }
    size_t colon = body.find(':', flag_pos);
    if (colon == std::string::npos) {
        return default_val;
    }
    size_t val_pos = colon + 1;
    while (val_pos < body.size() && (body[val_pos] == ' ' || body[val_pos] == '\t')) {
        ++val_pos;
    }
    if (body.compare(val_pos, 4, "true") == 0) return true;
    if (body.compare(val_pos, 5, "false") == 0) return false;
    return default_val;
}

void setBridgeOnlineState(bool online) {
    bool changed    = (g_bridge_online != online);
    g_bridge_online = online;
    g_system_hal.setBridgeOnline(online);
    if (changed) {
        g_protocol.broadcastTelemetry();
    }
}

void markAllModesOffline(const char* reason) {
    setBridgeOnlineState(false);
    g_gemini_direct_mode = false;
    g_ui.setModeAvailable(lyra::BrainMode::Gemma, false, reason);
    g_ui.setModeAvailable(lyra::BrainMode::Gemini, false, reason);
    g_ui.setModeAvailable(lyra::BrainMode::Antigravity, false, reason);
}

void markPcModesOffline(const char* reason) {
    setBridgeOnlineState(false);
    g_ui.setModeAvailable(lyra::BrainMode::Gemma, false, reason);
    g_ui.setModeAvailable(lyra::BrainMode::Antigravity, false, reason);
}

std::string formatLocalDateTime() {
    struct tm timeinfo {};
    if (!getLocalTime(&timeinfo, 10)) {
        return "unknown local time (US/Central)";
    }
    char buf[64];
    std::strftime(buf, sizeof(buf), "%A, %B %d, %Y %I:%M %p CST", &timeinfo);
    return std::string(buf);
}

bool probeDirectGeminiAvailability(uint64_t now) {
    if (WiFi.status() != WL_CONNECTED) {
        g_gemini_direct_mode = false;
        g_ui.setModeAvailable(lyra::BrainMode::Gemini, false, "NO WI-FI");
        return false;
    }
    if (LYRA_GEMINI_API_KEY[0] == '\0') {
        g_gemini_direct_mode = false;
        g_ui.setModeAvailable(lyra::BrainMode::Gemini, false, "NO API KEY");
        return false;
    }
    if (g_gemini_direct_cooldown_until_ms > now) {
        g_gemini_direct_mode = false;
        g_ui.setModeAvailable(lyra::BrainMode::Gemini, false, "CREDITS / QUOTA");
        return false;
    }

    WiFiClientSecure secure_client;
    secure_client.setInsecure();
    HTTPClient http;
    http.setConnectTimeout(3500);
    std::string url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-4-helium";
    if (!http.begin(secure_client, url.c_str())) {
        g_gemini_direct_mode = false;
        g_ui.setModeAvailable(lyra::BrainMode::Gemini, false, "NO INTERNET");
        return false;
    }
    http.setTimeout(3500);
    http.addHeader("x-goog-api-key", LYRA_GEMINI_API_KEY);

    int code = http.GET();
    http.end();

    if (code == HTTP_CODE_OK) {
        g_gemini_direct_mode = true;
        g_ui.setModeAvailable(lyra::BrainMode::Gemini, true);
        return true;
    }
    if (code == 401 || code == 402 || code == 403 || code == 429) {
        g_gemini_direct_mode              = false;
        g_gemini_direct_cooldown_until_ms = now + GEMINI_DIRECT_COOLDOWN_MS;
        g_ui.setModeAvailable(lyra::BrainMode::Gemini, false, "CREDITS / QUOTA");
        return false;
    }
    g_gemini_direct_mode = false;
    g_ui.setModeAvailable(lyra::BrainMode::Gemini, false, "NO INTERNET");
    return false;
}

void applyBleRelayAvailability(uint64_t now) {
    if (!g_ble_transport.isConnected()) {
        g_ble_relay_ready = false;
        return;
    }
    if (g_ble_relay_ready && (now - g_ble_relay_last_ms) <= BLE_RELAY_STALE_MS) {
        g_ui.setModeAvailable(lyra::BrainMode::Gemma,
                              g_ble_relay_gemma,
                              g_ble_relay_gemma ? "" : "PC / TAILSCALE OFF");
        g_ui.setModeAvailable(lyra::BrainMode::Gemini,
                              g_ble_relay_gemini,
                              g_ble_relay_gemini ? "" : "GEMINI UNAVAIL");
        g_ui.setModeAvailable(lyra::BrainMode::Antigravity,
                              g_ble_relay_antigravity,
                              g_ble_relay_antigravity ? "" : "PC / TAILSCALE OFF");
    } else {
        // BLE connected to Pixel, waiting for first availability sync from companion app
        g_ui.setModeAvailable(lyra::BrainMode::Gemma, true);
        g_ui.setModeAvailable(lyra::BrainMode::Gemini, true);
        g_ui.setModeAvailable(lyra::BrainMode::Antigravity, true);
    }
    g_display_hal.setOverlayTelemetry(g_battery.state().percentage,
                                      g_battery.state().present,
                                      g_ble_relay_via.empty() ? "5G BLE" : g_ble_relay_via);
}

bool extractJsonBoolField(const std::string& json, const char* key, bool default_val) {
    std::string needle = std::string("\"") + key + "\"";
    size_t      pos    = json.find(needle);
    if (pos == std::string::npos) return default_val;
    size_t colon = json.find(':', pos + needle.size());
    if (colon == std::string::npos) return default_val;
    size_t val = colon + 1;
    while (val < json.size() && (json[val] == ' ' || json[val] == '\t')) ++val;
    if (json.compare(val, 4, "true") == 0) return true;
    if (json.compare(val, 5, "false") == 0) return false;
    return default_val;
}

uint32_t extractJsonUintField(const std::string& json, const char* key, uint32_t default_val) {
    std::string needle = std::string("\"") + key + "\"";
    size_t      pos    = json.find(needle);
    if (pos == std::string::npos) return default_val;
    size_t colon = json.find(':', pos + needle.size());
    if (colon == std::string::npos) return default_val;
    size_t val = colon + 1;
    while (val < json.size() && (json[val] == ' ' || json[val] == '\t')) ++val;
    if (val >= json.size() || json[val] < '0' || json[val] > '9') return default_val;
    uint32_t out = 0;
    while (val < json.size() && json[val] >= '0' && json[val] <= '9') {
        out = out * 10U + static_cast<uint32_t>(json[val] - '0');
        ++val;
    }
    return out;
}

int extractJsonIntField(const std::string& json, const char* key, int default_val) {
    std::string needle = std::string("\"") + key + "\"";
    size_t      pos    = json.find(needle);
    if (pos == std::string::npos) return default_val;
    size_t colon = json.find(':', pos + needle.size());
    if (colon == std::string::npos) return default_val;
    size_t val = colon + 1;
    while (val < json.size() && (json[val] == ' ' || json[val] == '\t')) ++val;
    if (val >= json.size()) return default_val;
    bool neg = false;
    if (json[val] == '-') {
        neg = true;
        ++val;
    }
    if (val >= json.size() || json[val] < '0' || json[val] > '9') return default_val;
    int out = 0;
    while (val < json.size() && json[val] >= '0' && json[val] <= '9') {
        out = out * 10 + static_cast<int>(json[val] - '0');
        ++val;
    }
    return neg ? -out : out;
}

int parseSignedIntHeader(const std::string& raw) {
    size_t i = 0;
    while (i < raw.size() && (raw[i] == ' ' || raw[i] == '\t')) ++i;
    if (i >= raw.size()) return 0;
    bool neg = false;
    if (raw[i] == '-') {
        neg = true;
        ++i;
    }
    if (i >= raw.size() || raw[i] < '0' || raw[i] > '9') return 0;
    int out = 0;
    while (i < raw.size() && raw[i] >= '0' && raw[i] <= '9') {
        out = out * 10 + static_cast<int>(raw[i] - '0');
        ++i;
    }
    return neg ? -out : out;
}

std::string extractJsonStringField(const std::string& json, const char* key) {
    std::string needle = std::string("\"") + key + "\"";
    size_t      pos    = json.find(needle);
    if (pos == std::string::npos) return "";
    size_t colon = json.find(':', pos + needle.size());
    if (colon == std::string::npos) return "";
    size_t q1 = json.find('"', colon + 1);
    if (q1 == std::string::npos) return "";
    std::string out;
    for (size_t i = q1 + 1; i < json.size(); ++i) {
        char c = json[i];
        if (c == '\\' && i + 1 < json.size()) {
            char next = json[++i];
            if (next == 'n') out.push_back(' ');
            else out.push_back(next);
            continue;
        }
        if (c == '"') break;
        out.push_back(c);
    }
    return out;
}

bool handleBleRelayCommand(const std::string& line) {
    if (line.find("\"set_availability\"") != std::string::npos) {
        uint64_t now            = g_system_hal.millis();
        g_ble_relay_ready       = true;
        g_ble_relay_last_ms     = now;
        g_ble_relay_gemma       = extractJsonBoolField(line, "gemma", true);
        g_ble_relay_gemini      = extractJsonBoolField(line, "gemini", true);
        g_ble_relay_antigravity = extractJsonBoolField(line, "antigravity", true);
        std::string via         = extractJsonStringField(line, "via");
        g_ble_relay_via         = via.empty() ? "5G BLE" : via.substr(0, 10);

        if (WiFi.status() != WL_CONNECTED || !g_bridge_online) {
            applyBleRelayAvailability(now);
        }
        g_ble_transport.sendTelemetry("{\"type\":\"ack\",\"cmd\":\"set_availability\",\"ok\":true}");
        return true;
    }

    if (line.find("\"voice_ack\"") != std::string::npos) {
        lyra::BleVoiceAck ack;
        if (lyra::parseBleVoiceAckJson(line, ack)
            && !lyra::isStaleBleReplyId(ack.req_id, g_ble_reply_id, g_ble_reply_active)) {
            if (ack.stage == "ready") {
                g_ble_ack_ready = true;
            } else if (ack.stage == "relaying") {
                g_ble_ack_relaying = true;
            }
        }
        return true;
    }

    if (line.find("\"audio_ack\"") != std::string::npos) {
        lyra::BleAudioAck ack;
        if (lyra::parseBleAudioAckJson(line, ack)
            && !lyra::isStaleBleReplyId(ack.req_id, g_ble_reply_id, g_ble_reply_active)) {
            g_ble_audio_ack_next    = ack.next_seq;
            g_ble_audio_ack_missing = ack.missing;
            g_ble_audio_ack_rx      = true;
        }
        return true;
    }

    if (line.find("\"voice_reply_end\"") != std::string::npos) {
        uint32_t rid = extractJsonUintField(line, "id", 0);
        if (!lyra::isStaleBleReplyId(rid, g_ble_reply_id, g_ble_reply_active)) {
            g_ble_reply_ok    = extractJsonBoolField(line, "ok", true);
            g_ble_reply_error = extractJsonStringField(line, "error");
            g_ble_reply_done  = true;
        }
        return true;
    }

    if (line.find("\"voice_reply\"") != std::string::npos) {
        uint32_t rid = extractJsonUintField(line, "id", 0);
        if (!lyra::isStaleBleReplyId(rid, g_ble_reply_id, g_ble_reply_active)) {
            g_ble_reply_mode      = extractJsonStringField(line, "mode");
            g_ble_reply_kind      = extractJsonStringField(line, "kind");
            g_ble_reply_title     = extractJsonStringField(line, "title");
            g_ble_reply_headline  = extractJsonStringField(line, "value");
            if (g_ble_reply_headline.empty()) {
                g_ble_reply_headline = extractJsonStringField(line, "headline");
            }
            g_ble_reply_subtitle  = extractJsonStringField(line, "sub");
            if (g_ble_reply_subtitle.empty()) {
                g_ble_reply_subtitle = extractJsonStringField(line, "subtitle");
            }
            g_ble_reply_timer_sec   = extractJsonIntField(line, "timer_sec", 0);
            g_ble_reply_timer_label = extractJsonStringField(line, "timer_label");
            g_ble_reply_expected    = extractJsonUintField(line, "bytes", 0);
            g_ble_reply_adpcm_len   = 0;
        }
        return true;
    }

    return false;
}

void handleBleRelayAudioChunk(const uint8_t* data, size_t len) {
    if (!g_ble_reply_active || g_ble_reply_adpcm_buf == nullptr || data == nullptr || len == 0) {
        return;
    }
    size_t remain = (g_ble_reply_adpcm_cap > g_ble_reply_adpcm_len)
                        ? (g_ble_reply_adpcm_cap - g_ble_reply_adpcm_len)
                        : 0;
    size_t copy_n = (len < remain) ? len : remain;
    if (copy_n > 0) {
        std::memcpy(g_ble_reply_adpcm_buf + g_ble_reply_adpcm_len, data, copy_n);
        g_ble_reply_adpcm_len += copy_n;
    }
}

void probeBridgeAvailability(uint64_t now) {
    g_last_bridge_probe_ms = now;
    if (WiFi.status() != WL_CONNECTED) {
        if (g_ble_transport.isConnected()) {
            setBridgeOnlineState(false);
            applyBleRelayAvailability(now);
            return;
        }
        markAllModesOffline("NO WI-FI");
        return;
    }

    auto candidates = buildBridgeCandidates();
    for (const auto& base_url : candidates) {
        std::string url = base_url + "/backends";
        bool        https = isHttpsUrl(base_url);
        HTTPClient  http;
        WiFiClient  plain_client;
        WiFiClientSecure secure_client;

        bool began = false;
        if (https) {
            secure_client.setInsecure();  // TLS encrypted + 256-bit X-Lyra-Token authenticated
            secure_client.setHandshakeTimeout(15);
            secure_client.setTimeout(60);
            // Note: Arduino-ESP32 sets ssl_client->socket_timeout = connectTimeout, so use 15s for HTTPS POST!
            http.setConnectTimeout(TAILSCALE_VOICE_CONNECT_TIMEOUT_MS);
            began = http.begin(secure_client, url.c_str());
        } else {
            http.setConnectTimeout(LAN_CONNECT_TIMEOUT_MS);
            began = http.begin(plain_client, url.c_str());
        }
        if (!began) {
            continue;
        }
        http.setTimeout(3500);
        if (LYRA_BRIDGE_AUTH_TOKEN[0] != '\0') {
            http.addHeader("X-Lyra-Token", LYRA_BRIDGE_AUTH_TOKEN);
        }

        int code = http.GET();
        if (code == HTTP_CODE_OK) {
            std::string body = http.getString().c_str();
            http.end();

            setBridgeOnlineState(true);
            g_bridge_via_tailscale = https;
            g_gemini_direct_mode   = false;

            bool gemma_ok = parseAvailabilityFlag(body, "gemma", true);
            bool gemini_ok = parseAvailabilityFlag(body, "gemini", true);
            bool agy_ok   = parseAvailabilityFlag(body, "antigravity", true);

            g_ui.setModeAvailable(lyra::BrainMode::Gemma, gemma_ok, gemma_ok ? "" : "OLLAMA OFFLINE");
            g_ui.setModeAvailable(lyra::BrainMode::Gemini, gemini_ok, gemini_ok ? "" : "GEMINI UNAVAIL");
            g_ui.setModeAvailable(lyra::BrainMode::Antigravity, agy_ok, agy_ok ? "" : "HARNESS OFFLINE");
            return;
        }
        http.end();
    }

    if (!g_ble_transport.isConnected()) {
        // Both LAN and Tailscale Funnel failed (Arch PC powered off or Tailscale down):
        // mark PC-dependent modes offline, and probe Gemini Cloud directly!
        markPcModesOffline("PC / TAILSCALE OFF");
        probeDirectGeminiAvailability(now);
        return;
    }
    // Wi-Fi connected, but LAN/Tailscale failed while Pixel BLE is connected -> let BLE 5G relay keep cards alive
    setBridgeOnlineState(false);
    if (g_ble_relay_ready && (now - g_ble_relay_last_ms) <= BLE_RELAY_STALE_MS) {
        applyBleRelayAvailability(now);
    } else {
        markPcModesOffline("PC / TAILSCALE OFF");
        probeDirectGeminiAvailability(now);
    }
}

uint8_t* buildWavFromImaAdpcmPsram(const uint8_t* adpcm,
                                   size_t adpcm_bytes,
                                   size_t& out_wav_len,
                                   uint32_t& out_sr) {
    out_wav_len = 0;
    out_sr      = lyra::config::hw::AUDIO_SAMPLE_RATE_HZ;
    if (adpcm == nullptr || adpcm_bytes < lyra::ImaAdpcmStreamEncoder::HEADER_BYTES) {
        return nullptr;
    }

    size_t   total_src_samples = 1U + (adpcm_bytes - lyra::ImaAdpcmStreamEncoder::HEADER_BYTES) * 2U;
    uint32_t downsample        = (total_src_samples > (lyra::config::hw::AUDIO_SAMPLE_RATE_HZ * 30U)) ? 2U : 1U;
    out_sr                     = lyra::config::hw::AUDIO_SAMPLE_RATE_HZ / downsample;

    size_t max_out_samples = total_src_samples / downsample;
    if (max_out_samples == 0) return nullptr;
    if (max_out_samples > GEMINI_DIRECT_MAX_WAV_SAMPLES) {
        max_out_samples = GEMINI_DIRECT_MAX_WAV_SAMPLES;
    }

    size_t   data_bytes = max_out_samples * sizeof(int16_t);
    size_t   wav_bytes  = 44U + data_bytes;
    uint8_t* wav        = static_cast<uint8_t*>(allocPsramOrHeap(wav_bytes));
    if (wav == nullptr) {
        return nullptr;
    }

    int16_t* pcm_out = reinterpret_cast<int16_t*>(wav + 44U);
    uint16_t raw_pred   = static_cast<uint16_t>(adpcm[0]) | (static_cast<uint16_t>(adpcm[1]) << 8);
    int32_t  predictor  = static_cast<int16_t>(raw_pred);
    int32_t  step_index = static_cast<int32_t>(adpcm[2]);
    if (step_index < 0) step_index = 0;
    if (step_index > 88) step_index = 88;

    size_t  out_idx  = 0;
    bool    has_prev = false;
    int32_t prev_s   = 0;

    auto emit_sample = [&](int16_t s) {
        if (out_idx >= max_out_samples) return;
        if (downsample == 1U) {
            pcm_out[out_idx++] = s;
        } else if (!has_prev) {
            prev_s   = s;
            has_prev = true;
        } else {
            pcm_out[out_idx++] = static_cast<int16_t>((prev_s + static_cast<int32_t>(s)) / 2);
            has_prev           = false;
        }
    };

    auto step_nibble = [&](uint8_t code) {
        int32_t step   = lyra::kImaStepTable[step_index];
        int32_t vpdiff = step >> 3;
        if (code & 4U) vpdiff += step;
        if (code & 2U) vpdiff += (step >> 1);
        if (code & 1U) vpdiff += (step >> 2);
        if (code & 8U) {
            predictor -= vpdiff;
        } else {
            predictor += vpdiff;
        }
        if (predictor > 32767) predictor = 32767;
        if (predictor < -32768) predictor = -32768;
        step_index += lyra::kImaIndexTable[code & 0x0FU];
        if (step_index < 0) step_index = 0;
        if (step_index > 88) step_index = 88;
        emit_sample(static_cast<int16_t>(predictor));
    };

    emit_sample(static_cast<int16_t>(predictor));
    for (size_t i = lyra::ImaAdpcmStreamEncoder::HEADER_BYTES; i < adpcm_bytes && out_idx < max_out_samples; ++i) {
        uint8_t packed = adpcm[i];
        step_nibble(static_cast<uint8_t>(packed & 0x0FU));
        step_nibble(static_cast<uint8_t>((packed >> 4) & 0x0FU));
    }

    uint32_t actual_data_bytes = static_cast<uint32_t>(out_idx * sizeof(int16_t));
    uint32_t riff_size         = 36U + actual_data_bytes;
    uint32_t byte_rate         = out_sr * 2U;

    auto write_u16_le = [](uint8_t* p, uint16_t v) {
        p[0] = static_cast<uint8_t>(v & 0xFFU);
        p[1] = static_cast<uint8_t>((v >> 8) & 0xFFU);
    };
    auto write_u32_le = [](uint8_t* p, uint32_t v) {
        p[0] = static_cast<uint8_t>(v & 0xFFU);
        p[1] = static_cast<uint8_t>((v >> 8) & 0xFFU);
        p[2] = static_cast<uint8_t>((v >> 16) & 0xFFU);
        p[3] = static_cast<uint8_t>((v >> 24) & 0xFFU);
    };

    std::memcpy(wav + 0, "RIFF", 4);
    write_u32_le(wav + 4, riff_size);
    std::memcpy(wav + 8, "WAVE", 4);
    std::memcpy(wav + 12, "fmt ", 4);
    write_u32_le(wav + 16, 16U);
    write_u16_le(wav + 20, 1U);  // PCM
    write_u16_le(wav + 22, 1U);  // Mono
    write_u32_le(wav + 24, out_sr);
    write_u32_le(wav + 28, byte_rate);
    write_u16_le(wav + 32, 2U);   // Block align
    write_u16_le(wav + 34, 16U);  // Bits per sample
    std::memcpy(wav + 36, "data", 4);
    write_u32_le(wav + 40, actual_data_bytes);

    out_wav_len = 44U + actual_data_bytes;
    return wav;
}

size_t readHttpStreamIntoPsram(HTTPClient& http, uint8_t* dst, size_t max_bytes, uint64_t idle_timeout_ms = 6000) {
    if (dst == nullptr || max_bytes == 0) return 0;
    int         content_len = http.getSize();
    WiFiClient* stream      = http.getStreamPtr();
    size_t      bytes_read  = 0;
    uint64_t    last_rx_ms  = g_system_hal.millis();

    while (bytes_read < max_bytes) {
        if (content_len >= 0 && bytes_read >= static_cast<size_t>(content_len)) {
            break;
        }
        int avail = stream->available();
        if (avail > 0) {
            size_t remain  = max_bytes - bytes_read;
            size_t to_read = static_cast<size_t>(avail);
            if (to_read > remain) to_read = remain;
            if (to_read > 2048U) to_read = 2048U;
            int n = stream->readBytes(dst + bytes_read, to_read);
            if (n > 0) {
                bytes_read += static_cast<size_t>(n);
                last_rx_ms = g_system_hal.millis();
            }
        } else {
            if (!http.connected()) {
                break;
            }
            if ((g_system_hal.millis() - last_rx_ms) > idle_timeout_ms) {
                break;
            }
            delay(2);
        }
    }
    return bytes_read;
}

std::string extractGeminiTextReply(const std::string& resp_json) {
    lyra::json::Value root;
    if (!lyra::json::parse(resp_json, root) || !root.isObject()) {
        return "";
    }
    const auto* cands = root.get("candidates");
    if (cands == nullptr || !cands->isArray() || cands->array_val.empty()) {
        return "";
    }
    const auto* content = cands->array_val[0].get("content");
    if (content == nullptr || !content->isObject()) {
        return "";
    }
    const auto* parts = content->get("parts");
    if (parts == nullptr || !parts->isArray()) {
        return "";
    }
    std::string out;
    for (const auto& part : parts->array_val) {
        std::string t;
        if (part.getString("text", t) && !t.empty()) {
            if (!out.empty()) out.push_back(' ');
            out += t;
        }
    }
    // Strip ASCII control chars / newlines into clean spoken text
    std::string clean;
    clean.reserve(out.size());
    bool prev_space = true;
    for (char c : out) {
        unsigned char uc = static_cast<unsigned char>(c);
        if (uc == '\r' || uc == '\n' || uc == '\t' || uc == ' ') {
            if (!prev_space) {
                clean.push_back(' ');
                prev_space = true;
            }
        } else if (uc >= 32 && uc < 127) {
            clean.push_back(c);
            prev_space = false;
        }
    }
    while (!clean.empty() && clean.back() == ' ') {
        clean.pop_back();
    }
    return clean;
}

void playDirectGeminiTts(const std::string& reply_text) {
    if (reply_text.empty() || LYRA_GEMINI_API_KEY[0] == '\0') return;

    struct TtsTier {
        const char* model;
        const char* voice;
    };
    static constexpr TtsTier kTiers[] = {
        {"gemini-3.8-flash-lite-tts", "Ursa"},
        {"gemini-2.5-flash-preview-tts", "Aoede"},
    };

    for (const auto& tier : kTiers) {
        std::string url = std::string("https://generativelanguage.googleapis.com/v1beta/models/")
                          + tier.model + ":generateContent";
        std::string req_body = std::string("{\"contents\":[{\"parts\":[{\"text\":")
                               + lyra::json::quote(reply_text)
                               + "}]}],\"generationConfig\":{\"responseModalities\":[\"AUDIO\"],"
                                 "\"speechConfig\":{\"voiceConfig\":{\"prebuiltVoiceConfig\":{\"voiceName\":\""
                               + tier.voice + "\"}}}}}";

        WiFiClientSecure secure_client;
        secure_client.setInsecure();
        HTTPClient http;
        http.setConnectTimeout(GEMINI_DIRECT_CONNECT_TIMEOUT_MS);
        if (!http.begin(secure_client, url.c_str())) {
            continue;
        }
        http.setTimeout(30000);
        http.addHeader("Content-Type", "application/json");
        http.addHeader("x-goog-api-key", LYRA_GEMINI_API_KEY);

        int code = http.POST(reinterpret_cast<uint8_t*>(const_cast<char*>(req_body.data())), req_body.size());
        if (code != HTTP_CODE_OK) {
            http.end();
            g_logger.warn("VOICE", std::string("Direct TTS ") + tier.model + " failed code=" + std::to_string(code));
            continue;
        }

        uint8_t* json_buf = static_cast<uint8_t*>(allocPsramOrHeap(GEMINI_TTS_MAX_JSON_BYTES + 1U));
        size_t   json_len = 0;
        if (json_buf != nullptr) {
            json_len            = readHttpStreamIntoPsram(http, json_buf, GEMINI_TTS_MAX_JSON_BYTES, 6000);
            json_buf[json_len]  = '\0';
        }
        http.end();
        if (json_buf == nullptr || json_len == 0) {
            free(json_buf);
            continue;
        }

        const char* base      = reinterpret_cast<const char*>(json_buf);
        const char* inline_at = std::strstr(base, "\"inlineData\"");
        const char* data_at   = (inline_at != nullptr) ? std::strstr(inline_at, "\"data\"") : std::strstr(base, "\"data\"");
        const char* b64_start = nullptr;
        size_t      b64_len   = 0;
        if (data_at != nullptr) {
            const char* colon = std::strchr(data_at + 6, ':');
            const char* q1    = (colon != nullptr) ? std::strchr(colon + 1, '"') : nullptr;
            const char* q2    = (q1 != nullptr) ? std::strchr(q1 + 1, '"') : nullptr;
            if (q1 != nullptr && q2 != nullptr && q2 > q1 + 1) {
                b64_start = q1 + 1;
                b64_len   = static_cast<size_t>(q2 - (q1 + 1));
            }
        }

        if (b64_start == nullptr || b64_len < 16) {
            free(json_buf);
            continue;
        }

        size_t   max_raw = (b64_len * 3U) / 4U + 16U;
        uint8_t* raw_buf = static_cast<uint8_t*>(allocPsramOrHeap(max_raw));
        size_t   raw_len = 0;
        int      dec_rc  = -1;
        if (raw_buf != nullptr) {
            dec_rc = mbedtls_base64_decode(raw_buf,
                                           max_raw,
                                           &raw_len,
                                           reinterpret_cast<const unsigned char*>(b64_start),
                                           b64_len);
        }
        free(json_buf);
        if (raw_buf == nullptr || dec_rc != 0 || raw_len < 32) {
            free(raw_buf);
            continue;
        }

        // Detect RIFF/WAVE header vs raw 24 kHz 16-bit LE mono PCM
        uint32_t       src_sr      = 24000U;
        const int16_t* src_pcm     = reinterpret_cast<const int16_t*>(raw_buf);
        size_t         src_samples = raw_len / sizeof(int16_t);

        if (raw_len >= 44 && std::memcmp(raw_buf, "RIFF", 4) == 0 && std::memcmp(raw_buf + 8, "WAVE", 4) == 0) {
            src_sr = static_cast<uint32_t>(raw_buf[24])
                     | (static_cast<uint32_t>(raw_buf[25]) << 8)
                     | (static_cast<uint32_t>(raw_buf[26]) << 16)
                     | (static_cast<uint32_t>(raw_buf[27]) << 24);
            if (src_sr < 8000U || src_sr > 48000U) src_sr = 24000U;
            size_t pos = 12U;
            while (pos + 8U <= raw_len) {
                uint32_t chunk_sz = static_cast<uint32_t>(raw_buf[pos + 4])
                                    | (static_cast<uint32_t>(raw_buf[pos + 5]) << 8)
                                    | (static_cast<uint32_t>(raw_buf[pos + 6]) << 16)
                                    | (static_cast<uint32_t>(raw_buf[pos + 7]) << 24);
                if (std::memcmp(raw_buf + pos, "data", 4) == 0) {
                    size_t avail_bytes = raw_len - (pos + 8U);
                    size_t pcm_bytes   = (chunk_sz < avail_bytes) ? chunk_sz : avail_bytes;
                    src_pcm            = reinterpret_cast<const int16_t*>(raw_buf + pos + 8U);
                    src_samples        = pcm_bytes / sizeof(int16_t);
                    break;
                }
                pos += 8U + chunk_sz + (chunk_sz & 1U);
            }
        }

        if (src_sr == lyra::config::hw::AUDIO_SAMPLE_RATE_HZ) {
            size_t play_n = (src_samples > GEMINI_TTS_MAX_OUT_SAMPLES) ? GEMINI_TTS_MAX_OUT_SAMPLES : src_samples;
            g_audio_hal.playMonoPcm16(src_pcm, play_n);
            free(raw_buf);
            return;
        }

        // Linear decimation from src_sr (e.g. 24 kHz) -> 16 kHz mono PCM16 in PSRAM
        size_t out_samples = static_cast<size_t>(
            (static_cast<uint64_t>(src_samples) * lyra::config::hw::AUDIO_SAMPLE_RATE_HZ) / src_sr);
        if (out_samples > GEMINI_TTS_MAX_OUT_SAMPLES) out_samples = GEMINI_TTS_MAX_OUT_SAMPLES;
        int16_t* out_pcm = static_cast<int16_t*>(allocPsramOrHeap(out_samples * sizeof(int16_t)));
        if (out_pcm != nullptr && out_samples > 0) {
            for (size_t i = 0; i < out_samples; ++i) {
                uint64_t num  = static_cast<uint64_t>(i) * src_sr;
                size_t   idx0 = static_cast<size_t>(num / lyra::config::hw::AUDIO_SAMPLE_RATE_HZ);
                uint32_t rem  = static_cast<uint32_t>(num % lyra::config::hw::AUDIO_SAMPLE_RATE_HZ);
                if (idx0 >= src_samples) idx0 = src_samples - 1U;
                size_t  idx1 = (idx0 + 1U < src_samples) ? (idx0 + 1U) : idx0;
                int32_t s0   = src_pcm[idx0];
                int32_t s1   = src_pcm[idx1];
                int32_t interp = s0 + static_cast<int32_t>(
                                          (static_cast<int64_t>(s1 - s0) * rem)
                                          / static_cast<int64_t>(lyra::config::hw::AUDIO_SAMPLE_RATE_HZ));
                out_pcm[i] = static_cast<int16_t>(interp);
            }
            g_audio_hal.playMonoPcm16(out_pcm, out_samples);
            free(out_pcm);
            free(raw_buf);
            return;
        }
        free(out_pcm);
        free(raw_buf);
    }
}

void processDirectGeminiVoiceTurn(const uint8_t* adpcm_data,
                                  size_t adpcm_bytes,
                                  size_t /*samples*/,
                                  uint64_t now) {
    if (LYRA_GEMINI_API_KEY[0] == '\0') {
        uint64_t t_err = g_system_hal.millis();
        g_ui.setModeAvailable(lyra::BrainMode::Gemini, false, "NO API KEY");
        g_ui.setSpeaking(false, t_err);
        g_ui.showCard(lyra::CardType::Text, "GEMINI DIRECT", "No API Key", "Set key in config", t_err);
        return;
    }
    if (g_gemini_direct_cooldown_until_ms > now) {
        uint64_t t_err = g_system_hal.millis();
        g_ui.setModeAvailable(lyra::BrainMode::Gemini, false, "CREDITS / QUOTA");
        g_ui.setSpeaking(false, t_err);
        g_ui.showCard(lyra::CardType::Text, "GEMINI QUOTA", "Unavailable", "Credits / Quota", t_err);
        return;
    }

    g_ui.setSpeaking(true, now);
    g_ui.showCard(lyra::CardType::Text, "GEMINI DIRECT", "Thinking...", "Direct Cloud AI", now);

    size_t   wav_len = 0;
    uint32_t wav_sr  = 16000U;
    uint8_t* wav_buf = buildWavFromImaAdpcmPsram(adpcm_data, adpcm_bytes, wav_len, wav_sr);
    if (wav_buf == nullptr || wav_len <= 44U) {
        free(wav_buf);
        uint64_t t_err = g_system_hal.millis();
        g_ui.setSpeaking(false, t_err);
        g_ui.showCard(lyra::CardType::Text, "GEMINI DIRECT", "Audio Error", "Buffer alloc failed", t_err);
        return;
    }

    size_t b64_cap = ((wav_len + 2U) / 3U) * 4U + 8U;
    char*  b64_buf = static_cast<char*>(allocPsramOrHeap(b64_cap));
    size_t b64_len = 0;
    int    enc_rc  = -1;
    if (b64_buf != nullptr) {
        enc_rc = mbedtls_base64_encode(reinterpret_cast<unsigned char*>(b64_buf),
                                       b64_cap,
                                       &b64_len,
                                       wav_buf,
                                       wav_len);
    }
    free(wav_buf);
    if (b64_buf == nullptr || enc_rc != 0 || b64_len == 0) {
        free(b64_buf);
        uint64_t t_err = g_system_hal.millis();
        g_ui.setSpeaking(false, t_err);
        g_ui.showCard(lyra::CardType::Text, "GEMINI DIRECT", "Encode Err", "Base64 failed", t_err);
        return;
    }
    b64_buf[b64_len] = '\0';

    std::string city_phrase;
    if (LYRA_HOME_CITY[0] != '\0') {
        city_phrase = std::string(" in ") + LYRA_HOME_CITY;
    }
    std::string sys_prompt =
        "You are Lyra, a warm, concise voice assistant on a circular AMOLED wearable" + city_phrase
        + ". Local time: "
        + formatLocalDateTime()
        + ". Answer the user's spoken audio in 1-2 short natural spoken sentences using plain ASCII text only (no markdown or bullets).";

    std::string prefix = std::string("{\"systemInstruction\":{\"parts\":[{\"text\":")
                         + lyra::json::quote(sys_prompt)
                         + "}]},\"contents\":[{\"role\":\"user\",\"parts\":[{\"inlineData\":{\"mimeType\":\"audio/wav\",\"data\":\"";
    std::string suffix_grounded =
        "\"}},{\"text\":\"Respond concisely to the spoken request.\"}]}],"
        "\"tools\":[{\"google_search\":{}}],\"generationConfig\":{\"maxOutputTokens\":160}}";
    std::string suffix_plain =
        "\"}},{\"text\":\"Respond concisely to the spoken request.\"}]}],"
        "\"generationConfig\":{\"maxOutputTokens\":160}}";

    size_t   req_cap = prefix.size() + b64_len + suffix_grounded.size() + 16U;
    uint8_t* req_buf = static_cast<uint8_t*>(allocPsramOrHeap(req_cap));
    if (req_buf == nullptr) {
        free(b64_buf);
        uint64_t t_err = g_system_hal.millis();
        g_ui.setSpeaking(false, t_err);
        g_ui.showCard(lyra::CardType::Text, "GEMINI DIRECT", "Memory Err", "PSRAM full", t_err);
        return;
    }

    std::memcpy(req_buf, prefix.data(), prefix.size());
    std::memcpy(req_buf + prefix.size(), b64_buf, b64_len);
    free(b64_buf);

    std::string url =
        "https://generativelanguage.googleapis.com/v1beta/models/gemini-4-helium:generateContent";
    int         final_code = -1;
    std::string resp_body;

    for (int attempt = 0; attempt < 2; ++attempt) {
        const std::string& sfx = (attempt == 0) ? suffix_grounded : suffix_plain;
        std::memcpy(req_buf + prefix.size() + b64_len, sfx.data(), sfx.size());
        size_t req_len = prefix.size() + b64_len + sfx.size();

        WiFiClientSecure secure_client;
        secure_client.setInsecure();
        HTTPClient http;
        http.setConnectTimeout(GEMINI_DIRECT_CONNECT_TIMEOUT_MS);
        if (!http.begin(secure_client, url.c_str())) {
            final_code = -1;
            break;
        }
        http.setTimeout(45000);
        http.addHeader("Content-Type", "application/json");
        http.addHeader("x-goog-api-key", LYRA_GEMINI_API_KEY);

        final_code = http.POST(req_buf, req_len);
        if (final_code == HTTP_CODE_OK) {
            resp_body = http.getString().c_str();
            http.end();
            break;
        }
        http.end();
        g_logger.warn("VOICE",
                      "Direct Gemini attempt " + std::to_string(attempt) + " failed code="
                          + std::to_string(final_code));
        // Retry once without google_search tools if grounding returned 400 or 429
        if (attempt == 0 && (final_code == 400 || final_code == 429)) {
            continue;
        }
        break;
    }
    free(req_buf);

    if (final_code == HTTP_CODE_OK) {
        std::string reply = extractGeminiTextReply(resp_body);
        if (reply.empty()) reply = "I heard you, please try again.";

        g_gemini_direct_mode = true;
        g_ui.setModeAvailable(lyra::BrainMode::Gemini, true);

        // Build a concise glanceable weather or fact card from Direct Gemini Cloud reply
        lyra::CardType card_type  = lyra::CardType::Fact;
        std::string    card_kind  = "gemini";
        std::string    card_title = "GEMINI DIRECT";
        std::string    hl;
        std::string    sub;

        std::string lower = reply;
        for (char& ch : lower) {
            if (ch >= 'A' && ch <= 'Z') ch = static_cast<char>(ch - 'A' + 'a');
        }
        bool looks_weather = (lower.find("weather") != std::string::npos
                              || lower.find("degrees") != std::string::npos
                              || lower.find("forecast") != std::string::npos
                              || lower.find("clear") != std::string::npos
                              || lower.find("cloudy") != std::string::npos
                              || lower.find("sunny") != std::string::npos
                              || lower.find("rain") != std::string::npos);
        if (looks_weather) {
            // Find first temperature number (1-3 digits) near weather text
            std::string temp_str;
            for (size_t i = 0; i < reply.size(); ++i) {
                if (reply[i] >= '0' && reply[i] <= '9') {
                    size_t j = i;
                    while (j < reply.size() && reply[j] >= '0' && reply[j] <= '9') ++j;
                    if ((j - i) >= 1 && (j - i) <= 3) {
                        std::string tail = lower.substr(j, 12);
                        if (tail.find("f") == 0 || tail.find(" f") == 0 || tail.find("deg") != std::string::npos
                            || tail.find("\xc2\xb0") == 0) {
                            temp_str = reply.substr(i, j - i) + "F";
                            break;
                        }
                    }
                    i = j;
                }
            }
            if (!temp_str.empty()) {
                card_type  = lyra::CardType::Weather;
                card_kind  = "weather";
                card_title = "GEMINI WEATHER";
                std::string cond;
                if (lower.find("sunny") != std::string::npos) cond = "Sunny";
                else if (lower.find("clear") != std::string::npos) cond = "Clear";
                else if (lower.find("partly cloudy") != std::string::npos) cond = "Partly Cloudy";
                else if (lower.find("cloudy") != std::string::npos) cond = "Cloudy";
                else if (lower.find("rain") != std::string::npos) cond = "Rain";
                else if (lower.find("storm") != std::string::npos) cond = "Storms";
                hl  = cond.empty() ? temp_str : (temp_str + " - " + cond);
                sub = reply.substr(0, 48);
            }
        }
        if (hl.empty()) {
            size_t cut = (reply.size() <= 16) ? reply.size() : reply.rfind(' ', 16);
            if (cut == std::string::npos || cut < 6) cut = std::min<size_t>(reply.size(), 16);
            hl = reply.substr(0, cut);
            if (reply.size() > cut) {
                sub = reply.substr(cut, 48);
                while (!sub.empty() && sub.front() == ' ') sub.erase(sub.begin());
            } else {
                sub = "Direct Cloud AI";
            }
        }

        uint64_t t_reply = g_system_hal.millis();
        g_ui.setSpeaking(true, t_reply);
        g_ui.showCard(card_type, card_title, hl, sub, t_reply, card_kind);
        g_power.recordActivity(t_reply, lyra::WakeReason::Voice);

        playDirectGeminiTts(reply);

        uint64_t t_done = g_system_hal.millis();
        g_ui.setSpeaking(false, t_done);
        g_ui.refreshCardTimeout(t_done);
        g_power.recordActivity(t_done, lyra::WakeReason::Voice);
        g_last_boot_release_ms = t_done;
        return;
    }

    uint64_t t_err = g_system_hal.millis();
    g_ui.setSpeaking(false, t_err);
    if (final_code == 401 || final_code == 402 || final_code == 403 || final_code == 429) {
        g_gemini_direct_mode              = false;
        g_gemini_direct_cooldown_until_ms = t_err + GEMINI_DIRECT_COOLDOWN_MS;
        g_ui.setModeAvailable(lyra::BrainMode::Gemini, false, "CREDITS / QUOTA");
        g_ui.showCard(lyra::CardType::Text, "GEMINI QUOTA", "Unavailable", "Credits / Quota", t_err);
    } else {
        g_gemini_direct_mode = false;
        g_ui.setModeAvailable(lyra::BrainMode::Gemini, false, "NO INTERNET");
        g_ui.showCard(lyra::CardType::Text, "CLOUD OFFLINE", "Unavailable", "Check Wi-Fi / Internet", t_err);
    }
}

bool processBleRelayVoiceTurn(const uint8_t* adpcm_data,
                              size_t adpcm_bytes,
                              size_t samples,
                              uint64_t now,
                              const std::string& simulated_text = "") {
    if (!g_ble_transport.isConnected()) {
        return false;
    }
    if (simulated_text.empty() && (adpcm_data == nullptr || adpcm_bytes < 4)) {
        return false;
    }

    const uint32_t req_id = ++g_ble_voice_req_id;
    g_ble_reply_adpcm_buf = static_cast<uint8_t*>(allocPsramOrHeap(BLE_REPLY_ADPCM_MAX_BYTES));
    g_ble_reply_adpcm_cap = (g_ble_reply_adpcm_buf != nullptr) ? BLE_REPLY_ADPCM_MAX_BYTES : 0;
    g_ble_reply_adpcm_len = 0;
    g_ble_reply_expected  = 0;
    g_ble_reply_id        = req_id;
    g_ble_reply_active    = true;
    g_ble_reply_done      = false;
    g_ble_reply_ok        = false;
    g_ble_ack_ready       = false;
    g_ble_ack_relaying    = false;
    g_ble_audio_ack_rx    = false;
    g_ble_audio_ack_next  = 0;
    g_ble_audio_ack_missing.clear();
    g_ble_last_tx_bytes   = 0;
    g_ble_last_tx_chunks  = 0;
    g_ble_last_tx_retries = 0;
    g_ble_last_ack_ok     = false;
    g_ble_reply_mode.clear();
    g_ble_reply_kind.clear();
    g_ble_reply_title.clear();
    g_ble_reply_headline.clear();
    g_ble_reply_subtitle.clear();
    g_ble_reply_timer_sec = 0;
    g_ble_reply_timer_label.clear();
    g_ble_reply_error.clear();

    const char* think_title = (g_ui.mode() == lyra::BrainMode::Gemma)
                                  ? "LOCAL GEMMA"
                                  : (g_ui.mode() == lyra::BrainMode::Antigravity)
                                        ? "ANTIGRAVITY"
                                        : "GEMINI 4 HELIUM";
    g_ui.showCard(lyra::CardType::Text, think_title, "Thinking...", "5G BLE Relay", now);

    const bool     framed       = simulated_text.empty();
    const size_t   tx_bytes     = framed ? adpcm_bytes : 0U;
    const uint16_t total_chunks = framed
                                      ? lyra::computeBleChunkCount(adpcm_bytes, lyra::kBleAudioDefaultChunkBytes)
                                      : 0U;
    g_ble_last_tx_bytes  = static_cast<uint32_t>(tx_bytes);
    g_ble_last_tx_chunks = static_cast<uint32_t>(total_chunks);

    // 1. Announce incoming BLE voice request & wait up to 2500ms (retry once at 1200ms) for ready ACK
    std::string req_hdr = std::string("{\"type\":\"voice_req\",\"id\":") + std::to_string(req_id)
                          + ",\"mode\":" + lyra::json::quote(lyra::brainModeToString(g_ui.mode()))
                          + ",\"bytes\":" + std::to_string(tx_bytes)
                          + ",\"samples\":" + std::to_string(samples)
                          + ",\"chunks\":" + std::to_string(total_chunks)
                          + ",\"chunk_size\":" + std::to_string(lyra::kBleAudioDefaultChunkBytes)
                          + ",\"codec\":\"ima_adpcm\",\"framed\":" + (framed ? "true" : "false");
    if (!simulated_text.empty()) {
        req_hdr += ",\"text\":" + lyra::json::quote(simulated_text);
    }
    req_hdr += "}";

    bool sent_ok = g_ble_transport.sendTelemetry(req_hdr);
    uint64_t ready_start = g_system_hal.millis();
    bool     retried_req = false;
    while (sent_ok && !g_ble_ack_ready && !g_ble_reply_done && g_ble_transport.isConnected()
           && (g_system_hal.millis() - ready_start) < 2500ULL) {
        if (!retried_req && (g_system_hal.millis() - ready_start) >= 1200ULL) {
            retried_req = true;
            ++g_ble_last_tx_retries;
            g_ble_transport.sendTelemetry(req_hdr);
        }
        g_ble_transport.poll();
        g_usb_transport.poll();
        delay(5);
    }

    if (!sent_ok || (!g_ble_ack_ready && !g_ble_reply_done)) {
        g_ble_reply_active = false;
        if (g_ble_reply_adpcm_buf != nullptr) {
            free(g_ble_reply_adpcm_buf);
            g_ble_reply_adpcm_buf = nullptr;
            g_ble_reply_adpcm_cap = 0;
        }
        uint64_t t_err = g_system_hal.millis();
        g_ble_reply_error = "Open Lyra App";
        g_ui.setSpeaking(false, t_err);
        g_ui.showCard(lyra::CardType::Text, "BLE RELAY ERR", "Open Lyra App", "No 5G Relay ACK", t_err);
        g_logger.warn("BLE_VOICE", "No voice_ack ready received (req=" + std::to_string(req_id) + ")");
        return false;
    }

    // 2. Windowed selective-repeat upload of 6-byte framed 440B IMA-ADPCM chunks (6 chunks/window)
    auto sendSeqFrame = [&](uint16_t seq) -> bool {
        size_t offset = static_cast<size_t>(seq) * lyra::kBleAudioDefaultChunkBytes;
        if (offset >= adpcm_bytes) return false;
        size_t payload_len = std::min<size_t>(lyra::kBleAudioDefaultChunkBytes, adpcm_bytes - offset);
        return g_ble_transport.sendAudioFrame(
            static_cast<uint16_t>(req_id & 0xFFFFU), seq, adpcm_data + offset, payload_len);
    };

    if (framed && total_chunks > 0) {
        for (uint16_t win_start = 0; win_start < total_chunks && sent_ok;
             win_start = static_cast<uint16_t>(win_start + lyra::kBleAudioWindowChunks)) {
            uint16_t win_end = std::min<uint16_t>(
                total_chunks, static_cast<uint16_t>(win_start + lyra::kBleAudioWindowChunks));

            // Initial transmission of window [win_start, win_end)
            for (uint16_t seq = win_start; seq < win_end; ++seq) {
                if (!g_ble_transport.isConnected()) {
                    sent_ok = false;
                    break;
                }
                if (!sendSeqFrame(seq)) {
                    ++g_ble_last_tx_retries;
                }
                g_ble_transport.poll();
                delay(12);
            }

            std::string win_msg = std::string("{\"type\":\"voice_win\",\"id\":") + std::to_string(req_id)
                                  + ",\"win_end\":" + std::to_string(win_end) + "}";

            bool win_acked = false;
            for (int attempt = 0; attempt <= 4 && sent_ok && g_ble_transport.isConnected(); ++attempt) {
                g_ble_audio_ack_rx = false;
                g_ble_audio_ack_missing.clear();
                g_ble_transport.sendTelemetry(win_msg);

                uint64_t ack_t0 = g_system_hal.millis();
                while (!g_ble_audio_ack_rx && !g_ble_reply_done && g_ble_transport.isConnected()
                       && (g_system_hal.millis() - ack_t0) < 2500ULL) {
                    g_ble_transport.poll();
                    g_usb_transport.poll();
                    delay(5);
                }

                if (g_ble_audio_ack_rx && g_ble_audio_ack_missing.empty()
                    && g_ble_audio_ack_next >= win_end) {
                    win_acked = true;
                    break;
                }

                if (attempt == 4) {
                    break;
                }

                // Retransmit ONLY the reported missing seqs (or whole window if ACK timed out)
                if (g_ble_audio_ack_rx && !g_ble_audio_ack_missing.empty()) {
                    auto missing_copy = g_ble_audio_ack_missing;
                    for (uint16_t mseq : missing_copy) {
                        if (mseq < total_chunks) {
                            ++g_ble_last_tx_retries;
                            sendSeqFrame(mseq);
                            g_ble_transport.poll();
                            delay(15);
                        }
                    }
                } else {
                    for (uint16_t seq = win_start; seq < win_end; ++seq) {
                        ++g_ble_last_tx_retries;
                        sendSeqFrame(seq);
                        g_ble_transport.poll();
                        delay(15);
                    }
                }
            }

            if (!win_acked) {
                sent_ok           = false;
                g_ble_reply_error = "BLE Upload Lost";
                break;
            }
        }
    }

    // 3. Signal end of upload and retry up to 3x every 1200ms until voice_ack(relaying)
    if (sent_ok) {
        std::string req_end = std::string("{\"type\":\"voice_req_end\",\"id\":") + std::to_string(req_id)
                              + ",\"bytes\":" + std::to_string(tx_bytes)
                              + ",\"chunks\":" + std::to_string(total_chunks) + "}";
        for (int attempt = 0; attempt < 3 && !g_ble_ack_relaying && !g_ble_reply_done
                              && g_ble_transport.isConnected();
             ++attempt) {
            if (attempt > 0) {
                ++g_ble_last_tx_retries;
            }
            g_ble_transport.sendTelemetry(req_end);
            uint64_t end_t0 = g_system_hal.millis();
            while (!g_ble_ack_relaying && !g_ble_reply_done && g_ble_transport.isConnected()
                   && (g_system_hal.millis() - end_t0) < 1200ULL) {
                g_ble_transport.poll();
                g_usb_transport.poll();
                delay(5);
            }
        }
        g_ble_last_ack_ok = (g_ble_ack_ready && (g_ble_ack_relaying || g_ble_reply_done));
    }

    g_logger.info("BLE_VOICE",
                  "Relayed " + std::to_string(tx_bytes) + " ADPCM bytes ("
                      + std::to_string(total_chunks) + " chunks, retries="
                      + std::to_string(g_ble_last_tx_retries) + ", ack_ok="
                      + (g_ble_last_ack_ok ? "true" : "false") + ", req=" + std::to_string(req_id)
                      + ", sent_ok=" + (sent_ok ? "true" : "false") + ")");

    // 4. Wait for Pixel 5G reply metadata + ADPCM audio chunks + voice_reply_end
    uint64_t wait_start = g_system_hal.millis();
    while (sent_ok && !g_ble_reply_done && g_ble_transport.isConnected()
           && (g_system_hal.millis() - wait_start) < BLE_RELAY_VOICE_TIMEOUT_MS) {
        g_ble_transport.poll();
        g_usb_transport.poll();
        delay(5);
    }

    g_ble_reply_active = false;

    if (!sent_ok || !g_ble_reply_done || !g_ble_reply_ok) {
        if (g_ble_reply_adpcm_buf != nullptr) {
            free(g_ble_reply_adpcm_buf);
            g_ble_reply_adpcm_buf = nullptr;
            g_ble_reply_adpcm_cap = 0;
        }
        uint64_t    t_err   = g_system_hal.millis();
        std::string err_sub = g_ble_reply_error.empty() ? "5G BLE Timeout" : g_ble_reply_error.substr(0, 22);
        g_ui.setSpeaking(false, t_err);
        g_ui.showCard(lyra::CardType::Text, "BLE RELAY ERR", "Unavailable", err_sub, t_err);
        g_logger.warn("BLE_VOICE", "BLE voice relay failed: " + err_sub);
        return false;
    }

    // 5. Decode IMA-ADPCM reply audio -> 16 kHz mono PCM16 and play on speaker!
    lyra::BrainMode prev_mode = g_ui.mode();
    lyra::BrainMode new_mode  = prev_mode;
    if (!g_ble_reply_mode.empty() && lyra::parseBrainMode(g_ble_reply_mode, new_mode)) {
        g_last_mode = new_mode;
        g_ui.setMode(new_mode);
        if (new_mode != prev_mode) {
            g_protocol.broadcastTelemetry();
        }
    }
    g_ui.setModeAvailable(g_ui.mode(), true);

    std::string    title     = g_ble_reply_title.empty() ? "LYRA 5G BLE" : g_ble_reply_title;
    std::string    headline  = g_ble_reply_headline.empty() ? "Done" : g_ble_reply_headline;
    std::string    subtitle  = g_ble_reply_subtitle;
    lyra::CardType card_type = lyra::CardType::Text;
    if (!g_ble_reply_kind.empty()) {
        lyra::parseCardType(g_ble_reply_kind, card_type);
    }

    uint64_t t_reply = g_system_hal.millis();
    g_ui.setSpeaking(true, t_reply);
    if (g_ble_reply_timer_sec > 0) {
        std::string tlabel = g_ble_reply_timer_label.empty() ? subtitle : g_ble_reply_timer_label;
        g_ui.startTimer(static_cast<uint32_t>(g_ble_reply_timer_sec), tlabel, t_reply, /*show_card=*/true);
    } else {
        if (g_ble_reply_timer_sec < 0) {
            g_ui.cancelTimer(t_reply);
        }
        g_ui.showCard(card_type, title, headline, subtitle, t_reply, g_ble_reply_kind);
    }
    g_power.recordActivity(t_reply, lyra::WakeReason::Voice);

    if (g_ble_reply_adpcm_buf != nullptr && g_ble_reply_adpcm_len >= 4) {
        auto pcm_vec = lyra::decodeImaAdpcm(g_ble_reply_adpcm_buf, g_ble_reply_adpcm_len);
        if (!pcm_vec.empty()) {
            g_audio_hal.playMonoPcm16(pcm_vec.data(), pcm_vec.size());
        }
    }
    if (g_ble_reply_adpcm_buf != nullptr) {
        free(g_ble_reply_adpcm_buf);
        g_ble_reply_adpcm_buf = nullptr;
        g_ble_reply_adpcm_cap = 0;
    }

    uint64_t t_done = g_system_hal.millis();
    g_ui.setSpeaking(false, t_done);
    g_ui.refreshCardTimeout(t_done);
    g_power.recordActivity(t_done, lyra::WakeReason::Voice);
    g_last_boot_release_ms = t_done;
    g_logger.info("BLE_VOICE",
                  "BLE 5G reply complete mode=" + g_ble_reply_mode + " rx_adpcm="
                      + std::to_string(g_ble_reply_adpcm_len));
    return true;
}

void processRecordedVoiceTurn(const uint8_t* adpcm_data, size_t adpcm_bytes, size_t samples, uint64_t now) {
    static constexpr float kThinkChime[] = {659.25f, 587.33f};
    g_audio_hal.playToneChime(kThinkChime, 2, 65);

    g_ui.setSpeaking(true, now);
    const bool wifi_up = (WiFi.status() == WL_CONNECTED);
    const char* think_title    = "GEMINI 4 HELIUM";
    const char* think_headline = "Thinking...";
    const char* think_subtitle = !wifi_up ? "5G BLE Relay" : (g_bridge_via_tailscale ? "Tailscale | Gemini" : "Gemini Cloud AI");
    if (g_ui.mode() == lyra::BrainMode::Gemma) {
        think_title    = "LOCAL GEMMA";
        think_headline = "Thinking...";
        think_subtitle = !wifi_up ? "5G BLE -> Arch" : (g_bridge_via_tailscale ? "Tailscale -> Arch" : "Arch PC | Gemma 4");
    } else if (g_ui.mode() == lyra::BrainMode::Antigravity) {
        think_title    = "ANTIGRAVITY";
        think_headline = "Handing Off...";
        think_subtitle = !wifi_up ? "5G BLE | Sidebar" : (g_bridge_via_tailscale ? "Tailscale | Sidebar" : "Desktop Sidebar");
    }
    g_ui.showCard(lyra::CardType::Text, think_title, think_headline, think_subtitle, now);

    if (!wifi_up) {
        if (g_ble_transport.isConnected()) {
            processBleRelayVoiceTurn(adpcm_data, adpcm_bytes, samples, now);
            return;
        }
        uint64_t t_now = g_system_hal.millis();
        markAllModesOffline("NO WI-FI");
        g_ui.setSpeaking(false, t_now);
        g_ui.showCard(lyra::CardType::Text, "WIFI OFFLINE", "No Wi-Fi", "Connect BLE or Wi-Fi", t_now);
        g_logger.warn("VOICE", "Cannot send voice turn: Wi-Fi and BLE not connected");
        return;
    }

    // Fast path: if Arch PC bridge is already known offline and Gemini Direct Cloud is active,
    // skip LAN/Tailscale timeouts and talk to Gemini Cloud directly!
    if (g_ui.mode() == lyra::BrainMode::Gemini && !g_bridge_online && g_gemini_direct_mode) {
        processDirectGeminiVoiceTurn(adpcm_data, adpcm_bytes, samples, now);
        return;
    }

    static const char* kCollectHeaders[] = {
        "X-Lyra-Mode",
        "X-Lyra-Card-Kind",
        "X-Lyra-Card-Title",
        "X-Lyra-Card-Value",
        "X-Lyra-Card-Sub",
        "X-Lyra-Card-Headline",
        "X-Lyra-Card-Subtitle",
        "X-Lyra-Timer-Sec",
        "X-Lyra-Timer-Label",
        "X-Lyra-Transcript",
        "X-Lyra-Reply",
    };

    auto candidates = buildBridgeCandidates();
    int  last_code  = -1;

    for (const auto& base_url : candidates) {
        std::string      url   = base_url + "/voice";
        bool             https = isHttpsUrl(base_url);
        WiFiClient       plain_client;
        WiFiClientSecure secure_client;
        HTTPClient       http;

        bool began = false;
        if (https) {
            secure_client.setInsecure();  // TLS encrypted + 256-bit X-Lyra-Token authenticated
            secure_client.setHandshakeTimeout(15);
            secure_client.setTimeout(60);
            // Note: Arduino-ESP32 sets ssl_client->socket_timeout = connectTimeout, so use 15s for HTTPS POST!
            http.setConnectTimeout(TAILSCALE_VOICE_CONNECT_TIMEOUT_MS);
            began = http.begin(secure_client, url.c_str());
        } else {
            http.setConnectTimeout(LAN_CONNECT_TIMEOUT_MS);
            began = http.begin(plain_client, url.c_str());
        }
        if (!began) {
            continue;
        }
        http.setTimeout(60000);
        http.addHeader("Content-Type", "audio/x-ima-adpcm");
        http.addHeader("X-Lyra-Current-Mode", lyra::brainModeToString(g_ui.mode()));
        if (LYRA_BRIDGE_AUTH_TOKEN[0] != '\0') {
            http.addHeader("X-Lyra-Token", LYRA_BRIDGE_AUTH_TOKEN);
        }
        http.collectHeaders(kCollectHeaders, 11);

        g_logger.info("VOICE",
                      "Posting " + std::to_string(adpcm_bytes) + " IMA-ADPCM bytes ("
                          + std::to_string(samples) + " samples, "
                          + std::to_string((samples * 1000U) / lyra::config::hw::AUDIO_SAMPLE_RATE_HZ)
                          + "ms) to " + url);

        int code = http.POST(const_cast<uint8_t*>(adpcm_data), adpcm_bytes);
        last_code = code;

        if (code == HTTP_CODE_OK) {
            setBridgeOnlineState(true);
            g_bridge_via_tailscale = https;

            std::string mode_str    = http.header("X-Lyra-Mode").c_str();
            std::string card_kind   = http.header("X-Lyra-Card-Kind").c_str();
            std::string card_title  = http.header("X-Lyra-Card-Title").c_str();
            std::string card_hl     = http.header("X-Lyra-Card-Value").c_str();
            std::string card_sub    = http.header("X-Lyra-Card-Sub").c_str();
            int         timer_sec   = parseSignedIntHeader(http.header("X-Lyra-Timer-Sec").c_str());
            std::string timer_label = http.header("X-Lyra-Timer-Label").c_str();
            if (card_hl.empty()) card_hl = http.header("X-Lyra-Card-Headline").c_str();
            if (card_sub.empty()) card_sub = http.header("X-Lyra-Card-Subtitle").c_str();
            std::string transcript = http.header("X-Lyra-Transcript").c_str();

            uint8_t* reply_buf  = static_cast<uint8_t*>(allocPsramOrHeap(VOICE_MAX_REPLY_BYTES));
            size_t   bytes_read = 0;

            if (reply_buf != nullptr) {
                int         content_len = http.getSize();
                WiFiClient* stream      = http.getStreamPtr();
                uint64_t    last_rx_ms  = g_system_hal.millis();

                while (bytes_read < VOICE_MAX_REPLY_BYTES) {
                    if (content_len >= 0 && bytes_read >= static_cast<size_t>(content_len)) {
                        break;
                    }
                    int avail = stream->available();
                    if (avail > 0) {
                        size_t remain  = VOICE_MAX_REPLY_BYTES - bytes_read;
                        size_t to_read = static_cast<size_t>(avail);
                        if (to_read > remain) to_read = remain;
                        if (to_read > 2048) to_read = 2048;
                        int n = stream->readBytes(reply_buf + bytes_read, to_read);
                        if (n > 0) {
                            bytes_read += static_cast<size_t>(n);
                            last_rx_ms = g_system_hal.millis();
                        }
                    } else {
                        if (!http.connected()) {
                            break;
                        }
                        if ((g_system_hal.millis() - last_rx_ms) > 5000) {
                            break;
                        }
                        delay(2);
                    }
                }
            }
            http.end();

            lyra::BrainMode prev_mode = g_ui.mode();
            lyra::BrainMode new_mode  = prev_mode;
            if (!mode_str.empty() && lyra::parseBrainMode(mode_str, new_mode)) {
                g_last_mode = new_mode;  // Suppress duplicate mode chime before Ursa TTS
                g_ui.setMode(new_mode);
                if (new_mode != prev_mode) {
                    g_protocol.broadcastTelemetry();
                }
            }

            // Refresh active mode availability on successful turn
            g_ui.setModeAvailable(g_ui.mode(), true);

            if (card_title.empty()) card_title = "LYRA LIVE";
            if (card_hl.empty()) card_hl = "Done";
            lyra::CardType card_type = lyra::CardType::Text;
            if (!card_kind.empty()) {
                lyra::parseCardType(card_kind, card_type);
            }

            uint64_t t_reply = g_system_hal.millis();
            g_ui.setSpeaking(true, t_reply);
            if (timer_sec > 0) {
                std::string tlabel = timer_label.empty() ? card_sub : timer_label;
                g_ui.startTimer(static_cast<uint32_t>(timer_sec), tlabel, t_reply, /*show_card=*/true);
            } else {
                if (timer_sec < 0) {
                    g_ui.cancelTimer(t_reply);
                }
                g_ui.showCard(card_type, card_title, card_hl, card_sub, t_reply, card_kind);
            }
            g_power.recordActivity(t_reply, lyra::WakeReason::Voice);

            g_logger.info("VOICE",
                          "Reply OK via " + std::string(https ? "Tailscale" : "LAN")
                              + " mode=" + mode_str + " kind=" + card_kind
                              + " timer_sec=" + std::to_string(timer_sec)
                              + " pcm_bytes=" + std::to_string(bytes_read)
                              + " transcript=\"" + transcript + "\"");

            if (reply_buf != nullptr) {
                size_t reply_samples = bytes_read / sizeof(int16_t);
                if (reply_samples > 0) {
                    g_audio_hal.playMonoPcm16(reinterpret_cast<const int16_t*>(reply_buf), reply_samples);
                }
                free(reply_buf);
            }

            uint64_t t_done = g_system_hal.millis();
            g_ui.setSpeaking(false, t_done);
            g_ui.refreshCardTimeout(t_done);
            g_power.recordActivity(t_done, lyra::WakeReason::Voice);
            g_last_boot_release_ms = t_done;
            return;
        }

        http.end();
        g_logger.warn("VOICE", "Bridge attempt failed (" + url + ", code=" + std::to_string(code) + ")");
        // If we got an HTTP error from a reachable server (e.g. 401/400/500), don't blindly retry another URL
        if (code > 0) {
            break;
        }
    }

    uint64_t t_err = g_system_hal.millis();
    if (last_code <= 0) {
        // If Pixel BLE 5G Relay is connected (e.g. restricted public Wi-Fi blocked HTTPS upload), fail over cleanly!
        if (g_ble_transport.isConnected()) {
            g_logger.info("VOICE", "Wi-Fi HTTPS failed; failing over to Pixel 5G BLE Relay");
            processBleRelayVoiceTurn(adpcm_data, adpcm_bytes, samples, t_err);
            return;
        }
        markPcModesOffline("PC / TAILSCALE OFF");
        if (g_ui.mode() == lyra::BrainMode::Gemini) {
            g_logger.info("VOICE", "Bridge unreachable; falling back to Gemini Direct Cloud");
            processDirectGeminiVoiceTurn(adpcm_data, adpcm_bytes, samples, t_err);
            return;
        }
        // Keep Gemini Cloud probed/available while notifying user that Arch PC is offline
        probeDirectGeminiAvailability(t_err);
        g_ui.setSpeaking(false, t_err);
        g_ui.showCard(lyra::CardType::Text, "ARCH PC OFFLINE", "Unavailable", "Use Gemini AI Pro", t_err);
        g_logger.warn("VOICE", "Arch PC offline for local/antigravity turn; prompted user to use Gemini AI Pro");
        return;
    }

    std::string err_sub = "HTTP " + std::to_string(last_code);
    g_ui.setSpeaking(false, t_err);
    g_ui.showCard(lyra::CardType::Text, "BRIDGE ERROR", "Unavailable", err_sub, t_err);
    g_logger.warn("VOICE", "Bridge returned error (last_code=" + std::to_string(last_code) + ")");
}

bool startVoiceRecording(uint64_t now, bool via_touch) {
    if (g_voice_recording) {
        return true;
    }
    g_voice_adpcm_buf = allocVoiceAdpcmBuffer(g_voice_adpcm_cap);
    if (g_voice_adpcm_buf == nullptr) {
        g_logger.error("VOICE", "Failed to allocate PSRAM ADPCM recording buffer");
        return false;
    }
    g_adpcm_encoder.reset(g_voice_adpcm_buf, g_voice_adpcm_cap);
    g_voice_recording       = true;
    g_voice_via_touch       = via_touch;
    g_voice_record_start_ms = now;
    g_voice_last_meter_ms   = now;
    g_voice_last_sec_shown  = 0;
    g_voice_peak_accum      = 0;
    g_power.onVoiceActivity(now);
    if (WiFi.status() != WL_CONNECTED) {
        g_protocol.broadcastTelemetry();
    }

    static constexpr float kListenChime[] = {523.25f, 783.99f};
    g_audio_hal.playToneChime(kListenChime, 2, 65);
    g_ui.setSpeaking(true, now);
    g_ui.setListening(true, 0, 12, now);
    g_audio_hal.flushMicRx();
    g_protocol.broadcastTelemetry();
    g_logger.info("VOICE", std::string("Started recording via ") + (via_touch ? "touchscreen" : "BOOT"));
    return true;
}

void cancelVoiceRecording(uint64_t now) {
    if (!g_voice_recording) {
        return;
    }
    g_voice_recording = false;
    g_voice_via_touch = false;
    if (g_voice_adpcm_buf != nullptr) {
        free(g_voice_adpcm_buf);
        g_voice_adpcm_buf = nullptr;
        g_voice_adpcm_cap = 0;
    }
    g_ui.setListening(false, 0, 0, now);
    g_ui.setSpeaking(false, now);
    static constexpr float kCancelChime[] = {523.25f, 392.0f};
    g_audio_hal.playToneChime(kCancelChime, 2, 60);
    g_power.recordActivity(now, lyra::WakeReason::Touch);
    g_protocol.broadcastTelemetry();
    g_logger.info("VOICE", "Canceled voice recording");
}

void finishVoiceRecordingAndSend(uint64_t now) {
    if (!g_voice_recording) {
        return;
    }
    g_voice_recording = false;
    g_voice_via_touch = false;
    uint64_t rec_ms   = (now >= g_voice_record_start_ms) ? (now - g_voice_record_start_ms) : 0ULL;
    g_ui.setListening(false, 0, 0, now);

    if (g_voice_adpcm_buf != nullptr) {
        size_t adpcm_bytes = g_adpcm_encoder.finish();
        size_t samples     = g_adpcm_encoder.samplesEncoded();
        if (rec_ms >= VOICE_MIN_RECORD_MS && samples >= 4800 && adpcm_bytes > 4) {
            processRecordedVoiceTurn(g_voice_adpcm_buf, adpcm_bytes, samples, now);
        } else {
            static constexpr float kShortDiscardChime[] = {440.0f, 349.23f};
            g_audio_hal.playToneChime(kShortDiscardChime, 2, 50);
            g_ui.setSpeaking(false, now);
            g_ui.dismissCard();
            g_protocol.broadcastTelemetry();
            g_logger.info("VOICE", "Discarded short voice clip (<300ms)");
        }
        free(g_voice_adpcm_buf);
        g_voice_adpcm_buf = nullptr;
        g_voice_adpcm_cap = 0;
    } else {
        g_ui.setSpeaking(false, now);
        g_protocol.broadcastTelemetry();
    }
}

void tickVoiceRecording(uint64_t now) {
    if (!g_voice_recording || g_voice_adpcm_buf == nullptr) {
        return;
    }
    g_power.onVoiceActivity(now);

    size_t samples_so_far = g_adpcm_encoder.samplesEncoded();
    if (samples_so_far < VOICE_MAX_REC_SAMPLES && !g_adpcm_encoder.isFull()) {
        int16_t pcm_chunk[256];
        size_t  remain = VOICE_MAX_REC_SAMPLES - samples_so_far;
        size_t  want   = (remain < 256U) ? remain : 256U;
        size_t  got    = g_audio_hal.readMonoMicPcm(pcm_chunk, want);
        if (got > 0) {
            g_adpcm_encoder.encodeChunk(pcm_chunk, got);
            for (size_t i = 0; i < got; ++i) {
                int32_t a = pcm_chunk[i] < 0 ? -static_cast<int32_t>(pcm_chunk[i]) : static_cast<int32_t>(pcm_chunk[i]);
                if (a > static_cast<int32_t>(g_voice_peak_accum)) {
                    g_voice_peak_accum = static_cast<uint16_t>(a > 32767 ? 32767 : a);
                }
            }
        }
    }

    uint64_t t_rec       = g_system_hal.millis();
    uint32_t elapsed_sec = static_cast<uint32_t>((t_rec - g_voice_record_start_ms) / 1000ULL);
    if (elapsed_sec > VOICE_MAX_REC_SEC) elapsed_sec = VOICE_MAX_REC_SEC;

    if (elapsed_sec != g_voice_last_sec_shown || (t_rec - g_voice_last_meter_ms) >= 150ULL) {
        g_voice_last_sec_shown = elapsed_sec;
        g_voice_last_meter_ms  = t_rec;
        uint32_t pct           = static_cast<uint32_t>(g_voice_peak_accum) / 85U;
        if (pct < 8U) pct = 8U;
        if (pct > 100U) pct = 100U;
        g_voice_peak_accum = 0;
        g_ui.updateListeningProgress(elapsed_sec, static_cast<uint8_t>(pct));
    }

    if (g_adpcm_encoder.samplesEncoded() >= VOICE_MAX_REC_SAMPLES || g_adpcm_encoder.isFull()) {
        g_boot_voice_handled = true;
        finishVoiceRecordingAndSend(g_system_hal.millis());
    }
}

lyra::TouchAction processTouchTapAt(int16_t x, int16_t y, uint64_t now, bool bypass_start_lockout) {
    int32_t dx            = static_cast<int32_t>(x) - 233;
    int32_t dy            = static_cast<int32_t>(y) - 233;
    bool    in_touch_zone = (dx * dx + dy * dy) <= (212 * 212);
    if (!in_touch_zone && !g_power.isSleeping() && !g_ui.timerState().ringing) {
        return lyra::TouchAction::None;
    }
    if (g_power.isSleeping()) {
        g_power.onButtonPress(false, now);
        return lyra::TouchAction::None;
    }
    if (g_voice_recording && !bypass_start_lockout && (now - g_voice_record_start_ms) <= 450ULL) {
        return lyra::TouchAction::None;
    }

    g_power.recordActivity(now, lyra::WakeReason::Touch);
    lyra::TouchAction action = g_ui.handleTouchTap(x, y, now);
    switch (action) {
        case lyra::TouchAction::VoiceStartRequested:
            startVoiceRecording(now, /*via_touch=*/true);
            break;
        case lyra::TouchAction::VoiceSendRequested:
            finishVoiceRecordingAndSend(now);
            break;
        case lyra::TouchAction::VoiceCancelRequested:
            cancelVoiceRecording(now);
            break;
        case lyra::TouchAction::TimerCanceled: {
            static constexpr float kCancelChime[] = {523.25f, 392.0f};
            g_audio_hal.playToneChime(kCancelChime, 2, 60);
            g_protocol.broadcastTelemetry();
            break;
        }
        case lyra::TouchAction::AlarmSilenced:
            g_protocol.broadcastTelemetry();
            break;
        default:
            break;
    }
    return action;
}

bool tryConnectSingleSsid(const std::string& ssid, const std::string& pass) {
    g_logger.info("WIFI",
                  "Attempting Wi-Fi station connect to '" + ssid + "'"
                      + (pass.empty() ? " (open)" : " (WPA/WPA2)"));
    if (pass.empty()) {
        WiFi.begin(ssid.c_str());
    } else {
        WiFi.begin(ssid.c_str(), pass.c_str());
    }

    uint64_t start_ms = g_system_hal.millis();
    while (WiFi.status() != WL_CONNECTED
           && (g_system_hal.millis() - start_ms) < WIFI_CONNECT_TIMEOUT_MS) {
        delay(100);
    }

    if (WiFi.status() == WL_CONNECTED) {
        g_logger.info("WIFI",
                      "Connected to Wi-Fi '" + ssid + "' (RSSI="
                          + std::to_string(WiFi.RSSI()) + " dBm)");
        return true;
    }
    WiFi.disconnect(false);
    return false;
}

bool connectToSavedWifiOrFallbackBle() {
    auto saved = g_wifi_store.list();
    if (saved.empty()) {
        g_logger.info("WIFI", "No saved Wi-Fi networks; using BLE 5.0 Companion Relay");
        return false;
    }

    WiFi.mode(WIFI_STA);

    // Fast passive/active scan first so we immediately pick the strongest visible
    // saved SSID (supporting both WPA/WPA2 and open guest networks) without wasting
    // 6s timeouts on out-of-range networks.
    int found = WiFi.scanNetworks(/*async=*/false, /*show_hidden=*/false);
    if (found > 0) {
        std::string best_ssid;
        int32_t     best_rssi = -1000;
        for (int i = 0; i < found; ++i) {
            std::string scanned_ssid = WiFi.SSID(i).c_str();
            int32_t     rssi         = WiFi.RSSI(i);
            if (g_wifi_store.contains(scanned_ssid) && rssi > best_rssi) {
                best_rssi = rssi;
                best_ssid = scanned_ssid;
            }
        }
        WiFi.scanDelete();

        if (!best_ssid.empty()) {
            std::string pass;
            if (g_wifi_store.getPasswordForStation(best_ssid, pass)
                && tryConnectSingleSsid(best_ssid, pass)) {
                return true;
            }
        }
    }

    // Fallback: attempt saved networks in priority order (handles hidden SSIDs).
    for (const auto& net : saved) {
        std::string pass;
        if (!g_wifi_store.getPasswordForStation(net.ssid, pass)) {
            continue;
        }
        if (tryConnectSingleSsid(net.ssid, pass)) {
            return true;
        }
    }

    g_logger.warn("WIFI",
                  "No saved Wi-Fi networks reachable; falling back cleanly to BLE 5.0 Companion Relay");
    return false;
}

}  // namespace

void setup() {
    pinMode(lyra::config::hw::PIN_BTN_BOOT, INPUT_PULLUP);

    g_usb_transport.init();
    g_storage_hal.init();
    g_battery.init();  // Initializes Wire (I2C SDA=15, SCL=14) & AXP2101 PMU first!
    bool display_ok = g_display_hal.init();

    // Initialize CST9217 capacitive touchscreen on shared I2C bus
    g_touch.setPins(lyra::config::hw::PIN_TOUCH_RST, lyra::config::hw::PIN_TOUCH_INT);
    g_touch_ready = g_touch.begin(
        Wire, lyra::config::hw::I2C_ADDR_CST9217, lyra::config::hw::PIN_I2C_SDA, lyra::config::hw::PIN_I2C_SCL);
    if (g_touch_ready) {
        g_touch.setMaxCoordinates(lyra::config::hw::LCD_WIDTH, lyra::config::hw::LCD_HEIGHT);
        g_touch.setMirrorXY(true, true);
    }

    g_logger.info("BOOT",
                  std::string("Starting ") + lyra::config::DEVICE_NAME + " v"
                      + lyra::config::FIRMWARE_DEFAULT_VERSION + " ("
                      + lyra::config::HARDWARE_TARGET + ")");
    g_logger.info("DISP",
                  std::string("CO5300 init=") + (display_ok ? "ok" : "fail")
                      + " display_canvas_ok=" + (g_display_hal.isCanvasReady() ? "true" : "false")
                      + " psram_kb=" + std::to_string(g_system_hal.getPsramKb())
                      + " free_psram_kb=" + std::to_string(ESP.getFreePsram() / 1024U));

    g_wifi_store.load();

#ifdef LYRA_HAS_LOCAL_SECRETS
    lyra::seed_default_wifis(
        g_wifi_store, LYRA_DEFAULT_WIFI_NETWORKS, LYRA_DEFAULT_WIFI_NETWORK_COUNT, &g_logger);
#endif

    // Always start BLE 5.0 Companion Relay & USB-C Serial before attempting Wi-Fi
    // so companion connectivity is guaranteed even when Wi-Fi is out of range.
    g_ble_transport.init();
    g_protocol.attachTransports(&g_ble_transport, &g_usb_transport);
    g_ble_transport.setCommandHandler([](const std::string& line) {
        if (handleBleRelayCommand(line)) {
            return;
        }
        g_protocol.handleCommandLine(
            line,
            lyra::CommandSource::BleGatt,
            [](const std::string& resp) {
                if (!resp.empty()) {
                    g_ble_transport.sendTelemetry(resp);
                }
            });
    });
    g_ble_transport.setAudioHandler([](const uint8_t* data, size_t len) {
        handleBleRelayAudioChunk(data, len);
    });
    g_usb_transport.setCommandHandler([](const std::string& line) {
        if (line.find("\"mic_probe\"") != std::string::npos) {
            g_usb_transport.writeLine(g_audio_hal.probeMicDetailed());
            return;
        }
        if (line.find("\"https_probe\"") != std::string::npos) {
            std::string url         = std::string(LYRA_TAILSCALE_BRIDGE_URL) + "/voice";
            uint32_t    heap_before = ESP.getFreeHeap();
            uint32_t    t0          = static_cast<uint32_t>(millis());
            constexpr size_t kProbeSamples = 16000;
            constexpr size_t kProbeAdpcm   = 4 + kProbeSamples / 2;
            uint8_t*         buf           = static_cast<uint8_t*>(allocPsramOrHeap(kProbeAdpcm));
            size_t           encoded_bytes = 0;
            if (buf != nullptr) {
                lyra::ImaAdpcmStreamEncoder enc;
                enc.reset(buf, kProbeAdpcm);
                int16_t chunk[320];
                for (size_t i = 0; i < kProbeSamples; i += 320) {
                    for (size_t j = 0; j < 320; ++j) {
                        chunk[j] = static_cast<int16_t>(4000.0f * sinf(2.0f * 3.14159265f * 440.0f * (i + j) / 16000.0f));
                    }
                    enc.encodeChunk(chunk, 320);
                }
                encoded_bytes = enc.finish();
            }
            WiFiClientSecure sc;
            sc.setInsecure();
            sc.setHandshakeTimeout(15);
            sc.setTimeout(60);
            HTTPClient http;
            http.setConnectTimeout(TAILSCALE_VOICE_CONNECT_TIMEOUT_MS);
            int code     = -999;
            int rx_bytes = 0;
            if (buf != nullptr && http.begin(sc, url.c_str())) {
                http.setTimeout(60000);
                http.addHeader("Content-Type", "audio/x-ima-adpcm");
                http.addHeader("X-Lyra-Current-Mode", "gemma");
                if (LYRA_BRIDGE_AUTH_TOKEN[0] != '\0') {
                    http.addHeader("X-Lyra-Token", LYRA_BRIDGE_AUTH_TOKEN);
                }
                code = http.POST(buf, encoded_bytes);
                if (code > 0) {
                    rx_bytes = http.getSize();
                }
                http.end();
            }
            if (buf != nullptr) free(buf);
            uint32_t elapsed    = static_cast<uint32_t>(millis()) - t0;
            uint32_t heap_after = ESP.getFreeHeap();
            char     out[256];
            std::snprintf(out,
                          sizeof(out),
                          "{\"type\":\"https_probe\",\"code\":%d,\"elapsed_ms\":%u,\"tx_bytes\":%u,\"rx_bytes\":%d,\"heap_before\":%u,\"heap_after\":%u}",
                          code,
                          static_cast<unsigned>(elapsed),
                          static_cast<unsigned>(encoded_bytes),
                          rx_bytes,
                          static_cast<unsigned>(heap_before),
                          static_cast<unsigned>(heap_after));
            g_usb_transport.writeLine(out);
            return;
        }
        if (line.find("\"ble_voice_probe\"") != std::string::npos) {
            std::string     mode_req    = extractJsonStringField(line, "mode");
            std::string     sim_text    = extractJsonStringField(line, "text");
            uint32_t        dur_ms      = extractJsonUintField(line, "duration_ms", 0);
            uint32_t        req_bytes   = extractJsonUintField(line, "bytes", 0);
            lyra::BrainMode m           = g_ui.mode();
            if (!mode_req.empty() && lyra::parseBrainMode(mode_req, m)) {
                g_ui.setMode(m);
            }
            bool ok = false;
            if (!sim_text.empty()) {
                ok = processBleRelayVoiceTurn(nullptr, 0, 16000, g_system_hal.millis(), sim_text);
            } else {
                size_t probe_samples = 16000;
                if (req_bytes >= 64U) {
                    if (req_bytes > 64000U) req_bytes = 64000U;
                    probe_samples = static_cast<size_t>(req_bytes - 4U) * 2U;
                } else if (dur_ms >= 250U) {
                    if (dur_ms > 8000U) dur_ms = 8000U;
                    probe_samples = (static_cast<size_t>(dur_ms) * 16000U) / 1000U;
                }
                size_t   probe_adpcm   = 4U + (probe_samples + 1U) / 2U;
                uint8_t* buf           = static_cast<uint8_t*>(allocPsramOrHeap(probe_adpcm));
                size_t   encoded_bytes = 0;
                if (buf != nullptr) {
                    lyra::ImaAdpcmStreamEncoder enc;
                    enc.reset(buf, probe_adpcm);
                    int16_t chunk[320];
                    for (size_t i = 0; i < probe_samples; i += 320U) {
                        size_t n = std::min<size_t>(320U, probe_samples - i);
                        for (size_t j = 0; j < n; ++j) {
                            chunk[j] = static_cast<int16_t>(
                                3000.0f * sinf(2.0f * 3.14159265f * 330.0f * (i + j) / 16000.0f));
                        }
                        enc.encodeChunk(chunk, n);
                    }
                    encoded_bytes = enc.finish();
                }
                if (buf != nullptr && encoded_bytes >= 4) {
                    ok = processBleRelayVoiceTurn(buf, encoded_bytes, probe_samples, g_system_hal.millis());
                    free(buf);
                }
            }
            std::string res = std::string("{\"type\":\"ble_voice_probe\",\"ok\":")
                              + (ok ? "true" : "false")
                              + ",\"mode\":" + lyra::json::quote(g_ble_reply_mode)
                              + ",\"kind\":" + lyra::json::quote(g_ble_reply_kind)
                              + ",\"title\":" + lyra::json::quote(g_ble_reply_title)
                              + ",\"headline\":" + lyra::json::quote(g_ble_reply_headline)
                              + ",\"subtitle\":" + lyra::json::quote(g_ble_reply_subtitle)
                              + ",\"tx_bytes\":" + std::to_string(g_ble_last_tx_bytes)
                              + ",\"tx_chunks\":" + std::to_string(g_ble_last_tx_chunks)
                              + ",\"retries\":" + std::to_string(g_ble_last_tx_retries)
                              + ",\"ack_ok\":" + (g_ble_last_ack_ok ? "true" : "false")
                              + ",\"rx_adpcm\":" + std::to_string(g_ble_reply_adpcm_len)
                              + ",\"error\":" + lyra::json::quote(g_ble_reply_error) + "}";
            g_usb_transport.writeLine(res);
            return;
        }
        if (line.find("\"voice_query\"") != std::string::npos) {
            std::string     mode_req    = extractJsonStringField(line, "mode");
            std::string     prompt_text = extractJsonStringField(line, "text");
            bool            silent      = extractJsonBoolField(line, "silent", true);
            lyra::BrainMode m           = g_ui.mode();
            if (!mode_req.empty() && lyra::parseBrainMode(mode_req, m)) {
                g_last_mode = m;
                g_ui.setMode(m);
            }
            if (prompt_text.empty()) {
                g_usb_transport.writeLine(
                    "{\"type\":\"voice_query\",\"ok\":false,\"error\":\"Missing 'text' field\"}");
                return;
            }
            if (WiFi.status() != WL_CONNECTED) {
                g_usb_transport.writeLine(
                    "{\"type\":\"voice_query\",\"ok\":false,\"error\":\"Wi-Fi not connected\"}");
                return;
            }

            constexpr size_t kQuerySamples = 4000;
            constexpr size_t kQueryAdpcm   = 4 + kQuerySamples / 2;
            uint8_t*         adpcm_buf     = static_cast<uint8_t*>(allocPsramOrHeap(kQueryAdpcm));
            size_t           encoded_bytes = 0;
            if (adpcm_buf != nullptr) {
                lyra::ImaAdpcmStreamEncoder enc;
                enc.reset(adpcm_buf, kQueryAdpcm);
                int16_t chunk[320];
                for (size_t i = 0; i < kQuerySamples; i += 320) {
                    size_t n = std::min<size_t>(320, kQuerySamples - i);
                    for (size_t j = 0; j < n; ++j) {
                        chunk[j] = static_cast<int16_t>(
                            2000.0f * sinf(2.0f * 3.14159265f * 440.0f * (i + j) / 16000.0f));
                    }
                    enc.encodeChunk(chunk, n);
                }
                encoded_bytes = enc.finish();
            }

            static const char* kQueryHeaders[] = {
                "X-Lyra-Mode",
                "X-Lyra-Card-Kind",
                "X-Lyra-Card-Title",
                "X-Lyra-Card-Value",
                "X-Lyra-Card-Sub",
                "X-Lyra-Card-Headline",
                "X-Lyra-Card-Subtitle",
                "X-Lyra-Timer-Sec",
                "X-Lyra-Timer-Label",
                "X-Lyra-Transcript",
                "X-Lyra-Reply",
            };

            auto        candidates = buildBridgeCandidates();
            int         final_code = -1;
            bool        ok         = false;
            std::string via        = "none";
            size_t      rx_bytes   = 0;

            for (const auto& base_url : candidates) {
                if (adpcm_buf == nullptr || encoded_bytes < 4) break;
                std::string      url   = base_url + "/voice";
                bool             https = isHttpsUrl(base_url);
                WiFiClient       plain_client;
                WiFiClientSecure secure_client;
                HTTPClient       http;
                bool             began = false;
                if (https) {
                    secure_client.setInsecure();
                    secure_client.setHandshakeTimeout(15);
                    secure_client.setTimeout(60);
                    http.setConnectTimeout(TAILSCALE_VOICE_CONNECT_TIMEOUT_MS);
                    began = http.begin(secure_client, url.c_str());
                } else {
                    http.setConnectTimeout(LAN_CONNECT_TIMEOUT_MS);
                    began = http.begin(plain_client, url.c_str());
                }
                if (!began) continue;

                http.setTimeout(60000);
                http.addHeader("Content-Type", "audio/x-ima-adpcm");
                http.addHeader("X-Lyra-Current-Mode", lyra::brainModeToString(g_ui.mode()));
                http.addHeader("X-Lyra-Test-Prompt", prompt_text.c_str());
                if (LYRA_BRIDGE_AUTH_TOKEN[0] != '\0') {
                    http.addHeader("X-Lyra-Token", LYRA_BRIDGE_AUTH_TOKEN);
                }
                http.collectHeaders(kQueryHeaders, 11);

                int code   = http.POST(adpcm_buf, encoded_bytes);
                final_code = code;
                if (code == HTTP_CODE_OK) {
                    setBridgeOnlineState(true);
                    g_bridge_via_tailscale = https;
                    via                    = https ? "tailscale" : "lan";

                    std::string mode_str    = http.header("X-Lyra-Mode").c_str();
                    std::string card_kind   = http.header("X-Lyra-Card-Kind").c_str();
                    std::string card_title  = http.header("X-Lyra-Card-Title").c_str();
                    std::string card_val    = http.header("X-Lyra-Card-Value").c_str();
                    std::string card_sub    = http.header("X-Lyra-Card-Sub").c_str();
                    int         timer_sec   = parseSignedIntHeader(http.header("X-Lyra-Timer-Sec").c_str());
                    std::string timer_label = http.header("X-Lyra-Timer-Label").c_str();
                    if (card_val.empty()) card_val = http.header("X-Lyra-Card-Headline").c_str();
                    if (card_sub.empty()) card_sub = http.header("X-Lyra-Card-Subtitle").c_str();

                    uint8_t* reply_buf = silent ? nullptr : static_cast<uint8_t*>(allocPsramOrHeap(VOICE_MAX_REPLY_BYTES));
                    uint8_t  drain_buf[512];
                    int      content_len = http.getSize();
                    WiFiClient* stream   = http.getStreamPtr();
                    uint64_t last_rx_ms  = g_system_hal.millis();
                    while (true) {
                        if (content_len >= 0 && rx_bytes >= static_cast<size_t>(content_len)) break;
                        int avail = stream->available();
                        if (avail > 0) {
                            size_t to_read = static_cast<size_t>(avail);
                            if (reply_buf != nullptr) {
                                size_t remain = (rx_bytes < VOICE_MAX_REPLY_BYTES) ? (VOICE_MAX_REPLY_BYTES - rx_bytes) : 0;
                                if (remain == 0) {
                                    to_read = std::min<size_t>(to_read, sizeof(drain_buf));
                                    int n   = stream->readBytes(drain_buf, to_read);
                                    if (n > 0) { rx_bytes += static_cast<size_t>(n); last_rx_ms = g_system_hal.millis(); }
                                } else {
                                    to_read = std::min<size_t>(to_read, std::min<size_t>(remain, 2048U));
                                    int n   = stream->readBytes(reply_buf + rx_bytes, to_read);
                                    if (n > 0) { rx_bytes += static_cast<size_t>(n); last_rx_ms = g_system_hal.millis(); }
                                }
                            } else {
                                to_read = std::min<size_t>(to_read, sizeof(drain_buf));
                                int n   = stream->readBytes(drain_buf, to_read);
                                if (n > 0) { rx_bytes += static_cast<size_t>(n); last_rx_ms = g_system_hal.millis(); }
                            }
                        } else {
                            if (!http.connected() || (g_system_hal.millis() - last_rx_ms) > 4000) break;
                            delay(2);
                        }
                    }
                    http.end();

                    lyra::BrainMode new_mode = g_ui.mode();
                    if (!mode_str.empty() && lyra::parseBrainMode(mode_str, new_mode)) {
                        g_last_mode = new_mode;
                        g_ui.setMode(new_mode);
                    }
                    g_ui.setModeAvailable(g_ui.mode(), true);
                    if (card_title.empty()) card_title = "LYRA LIVE";
                    if (card_val.empty()) card_val = "Done";
                    lyra::CardType ctype = lyra::CardType::Text;
                    if (!card_kind.empty()) {
                        lyra::parseCardType(card_kind, ctype);
                    }
                    uint64_t t_reply = g_system_hal.millis();
                    g_ui.setSpeaking(!silent, t_reply);
                    if (timer_sec > 0) {
                        std::string tlabel = timer_label.empty() ? card_sub : timer_label;
                        g_ui.startTimer(static_cast<uint32_t>(timer_sec), tlabel, t_reply, /*show_card=*/true);
                    } else {
                        if (timer_sec < 0) {
                            g_ui.cancelTimer(t_reply);
                        }
                        g_ui.showCard(ctype, card_title, card_val, card_sub, t_reply, card_kind);
                    }
                    g_power.recordActivity(t_reply, lyra::WakeReason::UsbCommand);

                    if (reply_buf != nullptr) {
                        size_t play_samples = std::min<size_t>(rx_bytes, VOICE_MAX_REPLY_BYTES) / sizeof(int16_t);
                        if (play_samples > 0) {
                            g_audio_hal.playMonoPcm16(reinterpret_cast<const int16_t*>(reply_buf), play_samples);
                        }
                        free(reply_buf);
                        uint64_t t_done = g_system_hal.millis();
                        g_ui.setSpeaking(false, t_done);
                        g_ui.refreshCardTimeout(t_done);
                        g_power.recordActivity(t_done, lyra::WakeReason::UsbCommand);
                    }
                    ok = true;
                    break;
                }
                http.end();
                if (code > 0) break;
            }
            if (adpcm_buf != nullptr) free(adpcm_buf);

            const lyra::VisualCard& vc  = g_ui.currentCard();
            const lyra::TimerState& tmr = g_ui.timerState();
            std::string out = std::string("{\"type\":\"voice_query\",\"ok\":")
                              + (ok ? "true" : "false")
                              + ",\"code\":" + std::to_string(final_code)
                              + ",\"via\":" + lyra::json::quote(via)
                              + ",\"active_mode\":" + lyra::json::quote(g_ui.modeString())
                              + ",\"card_active\":" + (vc.visible ? "true" : "false")
                              + ",\"card_kind\":" + lyra::json::quote(vc.visible ? vc.kind : std::string("none"))
                              + ",\"card_title\":" + lyra::json::quote(vc.visible ? vc.title : std::string())
                              + ",\"card_value\":" + lyra::json::quote(vc.visible ? vc.headline : std::string())
                              + ",\"card_subtitle\":" + lyra::json::quote(vc.visible ? vc.subtitle : std::string())
                              + ",\"timer_active\":" + (tmr.active ? "true" : "false")
                              + ",\"timer_ringing\":" + (tmr.ringing ? "true" : "false")
                              + ",\"timer_remaining_sec\":" + std::to_string(tmr.active ? tmr.remaining_sec : 0U)
                              + ",\"timer_label\":" + lyra::json::quote(tmr.active ? tmr.label : std::string())
                              + ",\"rx_bytes\":" + std::to_string(rx_bytes) + "}";
            g_usb_transport.writeLine(out);
            return;
        }
        if (line.find("\"sim_touch\"") != std::string::npos) {
            int               tx     = extractJsonIntField(line, "x", 233);
            int               ty     = extractJsonIntField(line, "y", 226);
            uint64_t          t_now  = g_system_hal.millis();
            lyra::TouchAction action = processTouchTapAt(
                static_cast<int16_t>(tx), static_cast<int16_t>(ty), t_now, /*bypass_start_lockout=*/true);
            const lyra::VisualCard& vc  = g_ui.currentCard();
            const lyra::TimerState& tmr = g_ui.timerState();
            std::string res = std::string("{\"type\":\"sim_touch\",\"ok\":true,\"x\":") + std::to_string(tx)
                              + ",\"y\":" + std::to_string(ty)
                              + ",\"action\":" + lyra::json::quote(lyra::touchActionToString(action))
                              + ",\"active_mode\":" + lyra::json::quote(g_ui.modeString())
                              + ",\"listening\":" + (g_ui.isListening() ? "true" : "false")
                              + ",\"card_active\":" + (vc.visible ? "true" : "false")
                              + ",\"card_kind\":" + lyra::json::quote(vc.visible ? vc.kind : std::string("none"))
                              + ",\"timer_active\":" + (tmr.active ? "true" : "false")
                              + ",\"timer_ringing\":" + (tmr.ringing ? "true" : "false")
                              + ",\"sleeping\":" + (g_power.isSleeping() ? "true" : "false") + "}";
            g_usb_transport.writeLine(res);
            return;
        }
        g_protocol.handleCommandLine(
            line,
            lyra::CommandSource::UsbSerial,
            [](const std::string& resp) {
                if (!resp.empty()) {
                    g_usb_transport.writeLine(resp);
                }
            });
    });

    // Wire AXP2101 hardware power-off for remote "shutdown" commands (USB-C & BLE)
    g_system_hal.setShutdownHandler([](const std::string& reason) {
        Serial.printf("{\"type\":\"event\",\"event\":\"shutting_down\",\"reason\":\"%s\"}\n",
                      reason.c_str());
        Serial.flush();

        uint64_t t_sd = g_system_hal.millis();
        g_ui.setSpeaking(true, t_sd);
        g_ui.showCard(lyra::CardType::Text, "POWERING OFF", "Goodnight", "Press PWR to wake", t_sd);

        static constexpr float kShutdownChime[] = {783.99f, 659.25f, 523.25f, 392.00f};
        g_audio_hal.playToneChime(kShutdownChime, 4, 75);

        Serial.flush();
        delay(350);

        g_audio_hal.setSpeakerEnabled(false);
        g_display_hal.setBrightness(0);
        g_display_hal.setDisplayPower(false);

        // Hardware AXP2101 power-off (cuts battery rail cleanly)
        g_battery_hal.shutdownPower();
        delay(200);

        // Fallback when USB-C VBUS keeps power present: enter deep sleep until BOOT/PWR wake
        esp_sleep_enable_ext0_wakeup(static_cast<gpio_num_t>(lyra::config::hw::PIN_BTN_BOOT), 0);
        esp_deep_sleep_start();
    });

    g_audio.init();
    delay(60);
    {
        int l_pk = 0, r_pk = 0, nz = 0, din_hi = 0, bclk_hi = 0, ws_hi = 0, btot = 0;
        g_audio_hal.probeMicLevels(l_pk, r_pk, nz, din_hi, bclk_hi, ws_hi, btot);
        g_logger.info("MIC",
                      "ES7210 probe l_peak=" + std::to_string(l_pk)
                          + " r_peak=" + std::to_string(r_pk)
                          + " non_zero=" + std::to_string(nz));
    }

    uint64_t now = g_system_hal.millis();
    g_power.init(now);
    g_ui.init();

    // Play Lyra's crystalline 4-note Gemini Live startup chime on the 8 Ohm 2W speaker!
    static constexpr float kStartupChime[] = {523.25f, 659.25f, 783.99f, 1046.50f};
    g_audio_hal.playToneChime(kStartupChime, 4, 90);

    if (connectToSavedWifiOrFallbackBle()) {
        // Sync local US/Central time (UTC-6) for direct Gemini Cloud prompts
        configTime(-6 * 3600, 0, "pool.ntp.org", "time.google.com");
    }

    // Update top screen status header with real Wi-Fi SSID & battery/USB power
    bool        wifi_ok = false;
    std::string ssid;
    int         rssi = 0;
    g_system_hal.getWifiStatus(wifi_ok, ssid, rssi);
    g_battery.poll(now);
    g_display_hal.setOverlayTelemetry(g_battery.state().percentage, g_battery.state().present, ssid);

    // Wire native on-device hardware timer hooks (sleep inhibit, wake on expiry, ES8311 alarm chime!)
    g_ui.setOnTimerActivityChanged([](bool busy) {
        g_power.setSleepInhibited(busy, g_system_hal.millis());
    });
    g_ui.setOnTimerExpired([]() {
        uint64_t t_exp = g_system_hal.millis();
        g_power.wake(t_exp, lyra::WakeReason::AntigravityPush);
        g_protocol.broadcastTelemetry();
    });
    g_ui.setOnTimerChime([]() {
        g_audio_hal.playTimerAlarmChime();
    });

    // Wire audio lip-sync visemes directly into Lyra Memoji UI
    g_audio.setOnVisemeChanged([](lyra::MouthViseme viseme, float /*rms*/) {
        g_ui.setMouthViseme(viseme);
    });

    // Broadcast updated telemetry whenever battery or power state changes
    g_battery.setOnTelemetryChanged([](const lyra::BatteryState& st) {
        bool        w = false;
        std::string s;
        int         r = 0;
        g_system_hal.getWifiStatus(w, s, r);
        g_display_hal.setOverlayTelemetry(st.percentage, st.present, s);
        g_protocol.broadcastTelemetry();
    });
    g_power.setOnStateChanged([](lyra::PowerState, lyra::WakeReason) {
        g_protocol.broadcastTelemetry();
    });

    g_last_battery_poll_ms = now;
    g_last_mode            = g_ui.mode();
    g_last_wifi_connected  = (WiFi.status() == WL_CONNECTED);

    // Probe Arch PC LAN / Tailscale Funnel availability right at boot so unavailable cards dim immediately
    probeBridgeAvailability(g_system_hal.millis());
}

void loop() {
    uint64_t now = g_system_hal.millis();

    // 1. Poll USB-C CDC Serial JSON-lines & queued BLE GATT commands on loop task
    g_usb_transport.poll();
    g_ble_transport.poll();

    // 1b. Immediate Wi-Fi connect/disconnect transition broadcast so Android auto-toggles 5G BLE Relay!
    bool wifi_now = (WiFi.status() == WL_CONNECTED);
    if (wifi_now != g_last_wifi_connected) {
        g_last_wifi_connected = wifi_now;
        if (!wifi_now) {
            g_bridge_online = false;
            g_system_hal.setBridgeOnline(false);
        }
        bool        w = false;
        std::string s;
        int         r = 0;
        g_system_hal.getWifiStatus(w, s, r);
        g_display_hal.setOverlayTelemetry(g_battery.state().percentage, g_battery.state().present, s);
        g_protocol.broadcastTelemetry();
        g_logger.info("WIFI", std::string("Wi-Fi state changed: ") + (wifi_now ? ("connected (" + s + ")") : "disconnected -> relay_needed=true"));
    }

    // 2. Poll physical BOOT button (GPIO 0, active-low — still works unchanged when uncased!):
    //    - Quick tap (< 250ms): wakes device, cancels touch recording, or dismisses active PiP card
    //    - Hold (>= 250ms): records 16kHz mono PCM via ES7210 into PSRAM, posts to /voice on release!
    bool boot_low = (digitalRead(lyra::config::hw::PIN_BTN_BOOT) == LOW);
    if (boot_low && !g_boot_pressed) {
        g_boot_pressed         = true;
        g_boot_press_ms        = now;
        g_boot_voice_handled   = false;
        g_boot_woke_from_sleep = g_power.isSleeping();
        if (g_boot_woke_from_sleep) {
            g_power.onButtonPress(/*is_boot_button=*/true, now);
        }
    } else if (boot_low && g_boot_pressed) {
        if (!g_voice_recording && !g_boot_voice_handled
            && (now - g_boot_press_ms) >= BOOT_HOLD_THRESHOLD_MS) {
            startVoiceRecording(now, /*via_touch=*/false);
        }
    } else if (!boot_low && g_boot_pressed) {
        g_boot_pressed         = false;
        g_last_boot_release_ms = now;
        if (g_voice_recording && !g_voice_via_touch) {
            g_boot_voice_handled = true;
            finishVoiceRecordingAndSend(now);
        } else if (g_voice_recording && g_voice_via_touch) {
            cancelVoiceRecording(now);
        } else if (!g_boot_voice_handled && !g_boot_woke_from_sleep) {
            g_power.onButtonPress(/*is_boot_button=*/true, now);
            g_ui.onSideButton();
        }
    }

    // 2b. Shared voice recording pump (runs for BOTH touchscreen tap-to-talk and BOOT hold-to-talk!)
    if (g_voice_recording) {
        tickVoiceRecording(now);
    }

    // 3. Periodic AXP2101 battery telemetry poll
    if (now - g_last_battery_poll_ms >= BATTERY_POLL_INTERVAL_MS) {
        g_battery.poll(now);
        g_last_battery_poll_ms = now;
    }

    // 3b. Periodic Arch PC LAN / Tailscale availability check (only while awake & idle)
    if (!g_power.isSleeping() && !g_boot_pressed && !g_voice_recording && !g_ui.isCardVisible()
        && (now - g_last_bridge_probe_ms) >= BRIDGE_PROBE_INTERVAL_MS) {
        probeBridgeAvailability(now);
    }

    // 4. Audio push-to-talk capture frame -> stream over BLE audio characteristic
    if (g_audio.isPushToTalkActive()) {
        std::vector<int16_t> pcm;
        size_t               n = g_audio.captureMicFrame(pcm);
        if (n > 0 && g_ble_transport.isConnected()) {
            g_ble_transport.sendAudioChunk(reinterpret_cast<const uint8_t*>(pcm.data()),
                                           n * sizeof(int16_t));
        }
        g_power.onVoiceActivity(now);
    }

    // 5. Capacitive touchscreen tap (100% buttonless operation — works idle AND while recording!):
    //    Edge-triggered (g_touch_was_down), 450ms start lockout during recording, expanded r<=212px
    //    so bottom Mode Pill and CANCEL/SEND action pills register reliably inside the 3D capsule.
    if (g_touch_ready && !g_boot_pressed && (now - g_last_boot_release_ms) > 650) {
        int16_t tx[2], ty[2];
        bool    touch_now = (g_touch.getPoint(tx, ty, 1) > 0);
        if (touch_now && !g_touch_was_down && (now - g_last_touch_ms) > 250) {
            g_touch_was_down = true;
            g_last_touch_ms  = now;
            processTouchTapAt(tx[0], ty[0], now, /*bypass_start_lockout=*/false);
        } else if (!touch_now) {
            g_touch_was_down = false;
        }
    }

    // Broadcast updated status & play a subtle mode-switch chime whenever mode changes
    // (via screen tap, USB-C set_mode, or BLE set_mode) so Desktop + Android stay synced live!
    if (g_ui.mode() != g_last_mode) {
        g_last_mode = g_ui.mode();
        g_protocol.broadcastTelemetry();
        if (g_last_mode == lyra::BrainMode::Gemma) {
            static constexpr float kGemma[] = {523.25f, 659.25f};
            g_audio_hal.playToneChime(kGemma, 2, 75);
        } else if (g_last_mode == lyra::BrainMode::Gemini) {
            static constexpr float kGemini[] = {587.33f, 880.0f};
            g_audio_hal.playToneChime(kGemini, 2, 75);
        } else {
            static constexpr float kAgy[] = {659.25f, 987.77f, 1174.66f};
            g_audio_hal.playToneChime(kAgy, 3, 70);
        }
    }

    // 6. Power auto-sleep & UI PiP / native hardware timer ticks (always use fresh wall time!)
    now = g_system_hal.millis();
    g_power.tick(now);
    g_ui.tick(now);

    if (!g_voice_recording) {
        delay(10);
    }
}

#endif  // ESP_PLATFORM
