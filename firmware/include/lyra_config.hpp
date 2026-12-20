#pragma once

#include <cstddef>
#include <cstdint>
#include <string>

namespace lyra {
namespace config {

// ---------------------------------------------------------------------------
// Protocol & Device Identity (verbatim from shared/protocol.json)
// ---------------------------------------------------------------------------
constexpr const char* SCHEMA_VERSION           = "1.0.0";
constexpr const char* DEVICE_NAME              = "Lyra-Charm";
constexpr const char* FIRMWARE_DEFAULT_VERSION = "0.1.0-lyra";
constexpr const char* HARDWARE_TARGET          = "Waveshare ESP32-S3-Touch-AMOLED-1.75-B";

// BLE GATT Service & Characteristic UUIDs (Nordic UART-inspired Lyra service)
constexpr const char* BLE_SERVICE_UUID          = "6E400001-B5A3-F393-E0A9-E50E24DCCA9E";
constexpr const char* BLE_CMD_WRITE_UUID        = "6E400002-B5A3-F393-E0A9-E50E24DCCA9E";
constexpr const char* BLE_TELEMETRY_NOTIFY_UUID = "6E400003-B5A3-F393-E0A9-E50E24DCCA9E";
constexpr const char* BLE_AUDIO_STREAM_UUID     = "6E400004-B5A3-F393-E0A9-E50E24DCCA9E";
constexpr const char* BLE_CCCD_UUID             = "00002902-0000-1000-8000-00805F9B34FB";

// USB-C Native Serial/JTAG CDC parameters
constexpr uint32_t USB_SERIAL_BAUD_RATE = 115200;

// Default local LAN bridge IP; override in lyra_local_secrets.hpp
constexpr const char* DEFAULT_BRIDGE_URL = "http://192.168.1.100:8765";

// Protocol Defaults & Bounds
constexpr const char* DEFAULT_ACTIVE_MODE       = "gemini";
constexpr uint32_t    DEFAULT_SLEEP_TIMEOUT_SEC = 150;  // 2.5 minutes
constexpr uint32_t    MIN_SLEEP_TIMEOUT_SEC     = 30;
constexpr uint32_t    MAX_SLEEP_TIMEOUT_SEC     = 600;
constexpr uint32_t    DIM_THRESHOLD_PCT         = 80;   // Dim display at 80% of sleep timeout

constexpr uint32_t    DEFAULT_CARD_TIMEOUT_SEC  = 8;    // Post-speech PiP auto-return
constexpr uint32_t    MIN_CARD_TIMEOUT_SEC      = 2;
constexpr uint32_t    MAX_CARD_TIMEOUT_SEC      = 60;

constexpr uint8_t     DEFAULT_BRIGHTNESS_PCT    = 85;
constexpr uint8_t     MIN_BRIGHTNESS_PCT        = 5;
constexpr uint8_t     MAX_BRIGHTNESS_PCT        = 100;

constexpr const char* DEFAULT_FONT_STYLE        = "rounded";
constexpr size_t      MAX_WIFI_NETWORKS         = 8;
constexpr size_t      MAX_WIFI_SSID_LEN         = 32;
constexpr size_t      MAX_WIFI_PASSWORD_LEN     = 63;

// Battery thresholds
constexpr uint8_t     DEFAULT_LOW_BATTERY_PCT      = 15;
constexpr uint8_t     DEFAULT_CRITICAL_BATTERY_PCT = 5;
constexpr uint16_t    VOLTAGE_DELTA_REPORT_MV      = 20;

// ---------------------------------------------------------------------------
// Cosmic Lyra Theme Palette (verbatim from shared/theme.json)
// ---------------------------------------------------------------------------
namespace theme {
constexpr const char* NAME                     = "Cosmic Lyra";
constexpr const char* VERSION                  = "1.0.0";

constexpr const char* BG_DEEP                  = "#090B14";
constexpr const char* BG_SURFACE               = "#111526";
constexpr const char* BG_CARD                  = "#171C33";
constexpr const char* BG_CARD_ELEVATED         = "#1F2644";
constexpr const char* BORDER_SUBTLE            = "#2A3256";
constexpr const char* BORDER_FOCUS             = "#6366F1";
constexpr const char* TEXT_PRIMARY             = "#F4F6FF";
constexpr const char* TEXT_SECONDARY           = "#A5B0D6";
constexpr const char* TEXT_MUTED               = "#6E79A3";
constexpr const char* LYRA_LAVENDER            = "#C4B5FD";
constexpr const char* LYRA_GOLD                = "#FDE047";

constexpr const char* MODE_GEMMA_PRIMARY       = "#10B981";
constexpr const char* MODE_GEMMA_SECONDARY     = "#2DD4BF";
constexpr const char* MODE_GEMINI_PRIMARY      = "#4285F4";
constexpr const char* MODE_GEMINI_SECONDARY    = "#A855F7";
constexpr const char* MODE_ANTIGRAVITY_PRIMARY = "#F59E0B";
constexpr const char* MODE_ANTIGRAVITY_SECONDARY = "#EC4899";

constexpr const char* STATUS_SUCCESS           = "#22C55E";
constexpr const char* STATUS_WARNING           = "#F59E0B";
constexpr const char* STATUS_DANGER            = "#EF4444";

constexpr uint16_t RADIUS_CARD   = 18;
constexpr uint16_t RADIUS_BUTTON = 12;
constexpr uint16_t RADIUS_PILL   = 999;
constexpr uint16_t RADIUS_INPUT  = 12;
}  // namespace theme

// ---------------------------------------------------------------------------
// Waveshare ESP32-S3-Touch-AMOLED-1.75-B Hardware Pinmap & Specs
// ---------------------------------------------------------------------------
namespace hw {
// Memory
constexpr uint32_t FLASH_SIZE_MB = 16;
constexpr uint32_t PSRAM_SIZE_MB = 8;

// 1.75" Circular AMOLED Display (CO5300 QSPI)
constexpr uint16_t LCD_WIDTH    = 466;
constexpr uint16_t LCD_HEIGHT   = 466;
constexpr int      PIN_LCD_CS   = 12;
constexpr int      PIN_LCD_SCLK = 38;
constexpr int      PIN_LCD_D0   = 4;
constexpr int      PIN_LCD_D1   = 5;
constexpr int      PIN_LCD_D2   = 6;
constexpr int      PIN_LCD_D3   = 7;
constexpr int      PIN_LCD_RST  = 39;

// Shared System I2C Bus (CST9217 Touch, AXP2101 PMU, QMI8658 IMU, ES8311, ES7210)
constexpr int      PIN_I2C_SDA        = 15;
constexpr int      PIN_I2C_SCL        = 14;
constexpr uint32_t I2C_FREQ_HZ        = 400000;
constexpr uint8_t  I2C_ADDR_CST9217   = 0x5A;
constexpr uint8_t  I2C_ADDR_AXP2101   = 0x34;
constexpr uint8_t  I2C_ADDR_QMI8658   = 0x6B;
constexpr uint8_t  I2C_ADDR_ES8311    = 0x18;
constexpr uint8_t  I2C_ADDR_ES7210    = 0x40;

// Capacitive Touch Interrupt & Reset (CST9217)
constexpr int PIN_TOUCH_INT = 11;
constexpr int PIN_TOUCH_RST = 40;

// Audio I2S Bus (ES7210 Dual-Mic ADC + ES8311 Speaker Codec — Waveshare 1.75 factory pin_config.h)
constexpr int      PIN_I2S_MCLK         = 42;
constexpr int      PIN_I2S_BCLK         = 9;
constexpr int      PIN_I2S_WS           = 45;
constexpr int      PIN_I2S_DOUT         = 8;   // ESP32 -> ES8311 DAC / speaker (DIPIN)
constexpr int      PIN_I2S_DIN          = 10;  // ES7210 dual-mic ADC -> ESP32 (DOPIN)
constexpr int      PIN_AUDIO_PA_ENABLE  = 46;  // NS4150B speaker power amp enable (active HIGH)
constexpr uint32_t AUDIO_SAMPLE_RATE_HZ = 16000;
constexpr uint32_t AUDIO_FRAME_MS       = 20;
constexpr size_t   AUDIO_FRAME_SAMPLES  = (AUDIO_SAMPLE_RATE_HZ * AUDIO_FRAME_MS) / 1000;  // 320
constexpr uint8_t  AUDIO_MIC_CHANNELS   = 2;   // ES7210 dual-mic
constexpr uint8_t  AUDIO_SPK_CHANNELS   = 1;   // ES8311 mono speaker

// Physical Buttons & IMU Wake
constexpr int   PIN_BTN_BOOT           = 0;
constexpr float IMU_WAKE_THRESHOLD_G   = 0.35f;
}  // namespace hw

// Utility: parse "#RRGGBB" into 24-bit RGB888; returns false on invalid format.
inline bool parseHexColor(const std::string& hex, uint32_t& out_rgb888) {
    if (hex.size() != 7 || hex[0] != '#') {
        return false;
    }
    uint32_t val = 0;
    for (size_t i = 1; i < 7; ++i) {
        char c = hex[i];
        uint32_t nibble = 0;
        if (c >= '0' && c <= '9') {
            nibble = static_cast<uint32_t>(c - '0');
        } else if (c >= 'a' && c <= 'f') {
            nibble = static_cast<uint32_t>(10 + (c - 'a'));
        } else if (c >= 'A' && c <= 'F') {
            nibble = static_cast<uint32_t>(10 + (c - 'A'));
        } else {
            return false;
        }
        val = (val << 4) | nibble;
    }
    out_rgb888 = val;
    return true;
}

inline uint16_t rgb888ToRgb565(uint32_t rgb888) {
    uint16_t r = static_cast<uint16_t>((rgb888 >> 16) & 0xFF);
    uint16_t g = static_cast<uint16_t>((rgb888 >> 8) & 0xFF);
    uint16_t b = static_cast<uint16_t>(rgb888 & 0xFF);
    return static_cast<uint16_t>(((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3));
}

}  // namespace config
}  // namespace lyra
