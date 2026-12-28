#pragma once

#include <cstddef>
#include <cstdint>
#include <functional>
#include <string>
#include <vector>

#include "lyra_config.hpp"

#ifdef ESP_PLATFORM
#include <Arduino.h>
#include <Arduino_GFX_Library.h>
#include <NimBLEDevice.h>
#include <Preferences.h>
#include <WiFi.h>
#include <Wire.h>
#include <XPowersLib.h>
#include <atomic>
#include <cmath>
#include <cstring>
#include <deque>
#include <driver/i2s.h>
#include <esp_sleep.h>
#include <esp_system.h>
#include <mutex>

#include "lyra_bitmaps.hpp"
#endif

namespace lyra {

// ---------------------------------------------------------------------------
// Hardware Abstraction Layer (HAL) Data Transfer Types
// ---------------------------------------------------------------------------
struct BatterySample {
    int      percentage = 100;
    bool     charging   = false;
    uint16_t voltage_mv = 4150;
    bool     present    = true;
};

struct DisplayFrameState {
    std::string active_mode       = config::DEFAULT_ACTIVE_MODE;
    std::string primary_color_hex = config::theme::MODE_GEMINI_PRIMARY;
    std::string secondary_color_hex = config::theme::MODE_GEMINI_SECONDARY;
    std::string font_style        = config::DEFAULT_FONT_STYLE;
    uint8_t     mouth_viseme      = 0;
    bool        card_visible      = false;
    std::string card_type;
    std::string card_title;
    std::string card_headline;
    std::string card_subtitle;
    uint8_t     brightness_pct    = config::DEFAULT_BRIGHTNESS_PCT;
    bool        display_on        = true;
    bool        mode_available      = true;
    std::string unavailable_label;
    bool        timer_active          = false;
    bool        timer_ringing         = false;
    uint32_t    timer_remaining_sec   = 0;
    std::string timer_label;
    bool        listening             = false;
    uint32_t    listening_elapsed_sec = 0;
    uint32_t    listening_max_sec     = 300;
    uint8_t     listening_level_pct   = 0;
};

// ---------------------------------------------------------------------------
// Virtual HAL Interfaces (mockable on native Linux host, implemented on ESP32)
// ---------------------------------------------------------------------------
class IBatteryHal {
public:
    virtual ~IBatteryHal() = default;
    virtual bool init() = 0;
    virtual bool readSample(BatterySample& out) = 0;
    virtual void shutdownPower() {}
};

class IDisplayHal {
public:
    virtual ~IDisplayHal() = default;
    virtual bool    init() = 0;
    virtual void    setBrightness(uint8_t pct) = 0;
    virtual uint8_t getBrightness() const = 0;
    virtual void    setDisplayPower(bool on) = 0;
    virtual bool    isDisplayOn() const = 0;
    virtual void    renderFrame(const DisplayFrameState& frame) = 0;
    virtual bool    isCanvasReady() const { return false; }
};

class IAudioHal {
public:
    virtual ~IAudioHal() = default;
    virtual bool   init() = 0;
    virtual bool   isMicReady() const = 0;
    virtual bool   isSpeakerReady() const = 0;
    virtual void   setMicEnabled(bool enabled) = 0;
    virtual void   setSpeakerEnabled(bool enabled) = 0;
    virtual void   setAecEnabled(bool enabled) = 0;
    virtual void   setVolume(uint8_t pct) = 0;
    virtual size_t readMicFrame(int16_t* dst, size_t max_samples) = 0;
    virtual size_t writeSpeakerFrame(const int16_t* src, size_t samples) = 0;
};

class IStorageHal {
public:
    virtual ~IStorageHal() = default;
    virtual bool init() = 0;
    virtual bool getString(const std::string& ns, const std::string& key, std::string& out) = 0;
    virtual bool setString(const std::string& ns, const std::string& key, const std::string& value) = 0;
    virtual bool removeKey(const std::string& ns, const std::string& key) = 0;
};

class ISystemHal {
public:
    virtual ~ISystemHal() = default;
    virtual uint64_t millis() const = 0;
    virtual void     enterLightSleep() = 0;
    virtual void     wakeFromSleep() = 0;
    virtual void     reboot(const std::string& reason) = 0;
    virtual void     shutdown(const std::string& reason) { (void)reason; }
    virtual void     getWifiStatus(bool& connected, std::string& active_ssid, int& rssi) const = 0;
    virtual void     printSerial(const std::string& line) = 0;
    virtual uint32_t getPsramKb() const { return 0; }
    virtual bool     isRelayNeeded() const { return false; }
};

class IBleTransport {
public:
    using CommandCallback = std::function<void(const std::string&)>;

    virtual ~IBleTransport() = default;
    virtual bool init() = 0;
    virtual bool isConnected() const = 0;
    virtual bool sendTelemetry(const std::string& json_line) = 0;
    virtual bool sendAudioChunk(const uint8_t* data, size_t len) = 0;
    virtual void setCommandHandler(CommandCallback cb) = 0;
};

// Frames a JSON line with a single trailing '\n' and splits it into <= max_chunk_bytes
// slices so ~480-byte status/wifi_list payloads never truncate over BLE MTU 247/512.
inline std::vector<std::string> chunkBleTelemetryFrame(const std::string& json_line,
                                                       size_t max_chunk_bytes = 180) {
    if (max_chunk_bytes == 0) max_chunk_bytes = 180;
    std::string framed = json_line;
    if (framed.empty() || framed.back() != '\n') {
        framed.push_back('\n');
    }
    std::vector<std::string> chunks;
    size_t                   offset = 0;
    while (offset < framed.size()) {
        size_t len = (framed.size() - offset > max_chunk_bytes) ? max_chunk_bytes
                                                                : (framed.size() - offset);
        chunks.emplace_back(framed.data() + offset, len);
        offset += len;
    }
    return chunks;
}

class IUsbSerialTransport {
public:
    using CommandCallback = std::function<void(const std::string&)>;

    virtual ~IUsbSerialTransport() = default;
    virtual bool init() = 0;
    virtual bool isConnected() const = 0;
    virtual bool writeLine(const std::string& json_line) = 0;
    virtual void setCommandHandler(CommandCallback cb) = 0;
};

// ---------------------------------------------------------------------------
// ESP32-S3 Hardware Implementations (Waveshare AMOLED 1.75-B)
// ---------------------------------------------------------------------------
#ifdef ESP_PLATFORM

class Esp32BatteryHal final : public IBatteryHal {
public:
    bool init() override {
        Wire.begin(config::hw::PIN_I2C_SDA, config::hw::PIN_I2C_SCL, config::hw::I2C_FREQ_HZ);
        ready_ = pmu_.begin(Wire, AXP2101_SLAVE_ADDRESS, config::hw::PIN_I2C_SDA, config::hw::PIN_I2C_SCL);
        if (ready_) {
            pmu_.enableBattDetection();
            pmu_.enableVbusVoltageMeasure();
            pmu_.enableBattVoltageMeasure();
            pmu_.enableSystemVoltageMeasure();
            pmu_.enableTemperatureMeasure();
        }
        return ready_;
    }

    bool readSample(BatterySample& out) override {
        if (!ready_) {
            return false;
        }
        bool batt_conn = pmu_.isBatteryConnect();
        if (!batt_conn) {
            out.present    = false;
            out.percentage = 100;
            out.charging   = pmu_.isVbusIn();
            out.voltage_mv = static_cast<uint16_t>(pmu_.getVbusVoltage());
            return true;
        }
        out.present    = true;
        int pct        = pmu_.getBatteryPercent();
        if (pct < 0) pct = 0;
        if (pct > 100) pct = 100;
        out.percentage = pct;
        out.charging   = pmu_.isCharging();
        out.voltage_mv = static_cast<uint16_t>(pmu_.getBattVoltage());
        return true;
    }

    void shutdownPower() override {
        if (ready_) {
            pmu_.shutdown();
        }
    }

private:
    bool       ready_ = false;
    XPowersPMU pmu_;
};

class Esp32DisplayHal final : public IDisplayHal {
public:
    bool init() override {
        bus_ = new Arduino_ESP32QSPI(config::hw::PIN_LCD_CS,
                                     config::hw::PIN_LCD_SCLK,
                                     config::hw::PIN_LCD_D0,
                                     config::hw::PIN_LCD_D1,
                                     config::hw::PIN_LCD_D2,
                                     config::hw::PIN_LCD_D3);
        gfx_ = new Arduino_CO5300(bus_,
                                  config::hw::PIN_LCD_RST,
                                  0 /* rotation */,
                                  false /* ips */,
                                  config::hw::LCD_WIDTH,
                                  config::hw::LCD_HEIGHT,
                                  6 /* col_offset1 */,
                                  0 /* row_offset1 */,
                                  0 /* col_offset2 */,
                                  0 /* row_offset2 */);
        if (!gfx_->begin()) {
            return false;
        }
        gfx_->invertDisplay(false);

        // Allocate full-frame 466x466 RGB565 canvas in 8MB OPI PSRAM so CO5300
        // always receives a single crisp, even-aligned (0,0)->(465,465) QSPI frame.
        canvas_ = new Arduino_Canvas(config::hw::LCD_WIDTH, config::hw::LCD_HEIGHT, gfx_);
        if (canvas_ != nullptr && canvas_->begin(GFX_SKIP_OUTPUT_BEGIN)) {
            canvas_ready_ = true;
            canvas_->fillScreen(RGB565_BLACK);
            canvas_->flush();
        } else {
            delete canvas_;
            canvas_       = nullptr;
            canvas_ready_ = false;
            gfx_->fillScreen(RGB565_BLACK);
        }

        setBrightness(config::DEFAULT_BRIGHTNESS_PCT);
        display_on_  = true;
        initialized_ = true;
        return true;
    }

    bool isCanvasReady() const override { return canvas_ready_; }

    void setBrightness(uint8_t pct) override {
        brightness_ = pct;
        if (gfx_ != nullptr) {
            uint8_t hw_val = static_cast<uint8_t>((static_cast<uint16_t>(pct) * 255) / 100);
            if (pct > 0 && hw_val < 12) hw_val = 12;
            gfx_->setBrightness(hw_val);
        }
    }

    uint8_t getBrightness() const override { return brightness_; }

    void setDisplayPower(bool on) override {
        display_on_ = on;
        if (gfx_ != nullptr) {
            if (on) {
                gfx_->displayOn();
                setBrightness(brightness_);
                if (canvas_ready_ && canvas_ != nullptr && has_rendered_) {
                    canvas_->flush();
                }
            } else {
                gfx_->displayOff();
            }
        }
    }

    bool isDisplayOn() const override { return display_on_; }

    void renderFrame(const DisplayFrameState& frame) override {
        if (!initialized_ || gfx_ == nullptr || !display_on_) {
            return;
        }
        bool structural_change = (!has_rendered_)
                                 || (frame.active_mode != last_frame_.active_mode)
                                 || (frame.primary_color_hex != last_frame_.primary_color_hex)
                                 || (frame.secondary_color_hex != last_frame_.secondary_color_hex)
                                 || (frame.card_visible != last_frame_.card_visible)
                                 || (frame.card_type != last_frame_.card_type)
                                 || (frame.card_headline != last_frame_.card_headline)
                                 || (frame.card_title != last_frame_.card_title)
                                 || (frame.card_subtitle != last_frame_.card_subtitle)
                                 || (frame.font_style != last_frame_.font_style)
                                 || (frame.mode_available != last_frame_.mode_available)
                                 || (frame.unavailable_label != last_frame_.unavailable_label)
                                 || (frame.timer_active != last_frame_.timer_active)
                                 || (frame.timer_ringing != last_frame_.timer_ringing)
                                 || (frame.timer_remaining_sec != last_frame_.timer_remaining_sec)
                                 || (frame.timer_label != last_frame_.timer_label)
                                 || (frame.listening != last_frame_.listening)
                                 || (frame.listening_elapsed_sec != last_frame_.listening_elapsed_sec)
                                 || (frame.listening_level_pct != last_frame_.listening_level_pct);
        if (!structural_change) {
            return;
        }
        last_frame_   = frame;
        has_rendered_ = true;
        drawLyraScreen(frame);
    }

    const DisplayFrameState& lastFrame() const { return last_frame_; }

    void setOverlayTelemetry(int battery_pct, bool battery_present, const std::string& ssid) {
        if (battery_pct == last_bat_pct_ && battery_present == last_bat_present_ && ssid == last_ssid_) {
            return;
        }
        last_bat_pct_     = battery_pct;
        last_bat_present_ = battery_present;
        last_ssid_        = ssid;
        if (initialized_ && display_on_ && has_rendered_ && !last_frame_.card_visible
            && !last_frame_.listening) {
            Arduino_GFX* target = drawTarget();
            drawHeaderStatus(target);
            if (canvas_ready_ && canvas_ != nullptr) {
                canvas_->flush();
            }
        }
    }

private:
    Arduino_GFX* drawTarget() const {
        return (canvas_ready_ && canvas_ != nullptr)
                   ? static_cast<Arduino_GFX*>(canvas_)
                   : static_cast<Arduino_GFX*>(gfx_);
    }

    static uint16_t hexTo565(const std::string& hex, uint16_t fallback) {
        uint32_t rgb = 0;
        if (!config::parseHexColor(hex, rgb)) return fallback;
        return config::rgb888ToRgb565(rgb);
    }

    void drawThickCircle(Arduino_GFX* target, int16_t cx, int16_t cy, int16_t r, int16_t thickness, uint16_t color) {
        for (int16_t t = 0; t < thickness; ++t) {
            target->drawCircle(cx, cy, r - t, color);
        }
    }

    void drawSparkle(Arduino_GFX* target, int16_t cx, int16_t cy, int16_t r, uint16_t color) {
        target->fillTriangle(cx, cy - r, cx - r / 3, cy, cx + r / 3, cy, color);
        target->fillTriangle(cx, cy + r, cx - r / 3, cy, cx + r / 3, cy, color);
        target->fillTriangle(cx - r, cy, cx, cy - r / 3, cx, cy + r / 3, color);
        target->fillTriangle(cx + r, cy, cx, cy - r / 3, cx, cy + r / 3, color);
    }

    static std::string sanitizeAsciiText(const std::string& raw, size_t max_len) {
        std::string out;
        out.reserve(raw.size());
        for (size_t i = 0; i < raw.size() && out.size() < max_len; ++i) {
            unsigned char c = static_cast<unsigned char>(raw[i]);
            if (c >= 0x20 && c <= 0x7E) {
                out.push_back(static_cast<char>(c));
            } else if (c == 0xC2 && (i + 1) < raw.size()) {
                unsigned char next = static_cast<unsigned char>(raw[i + 1]);
                if (next == 0xB0) {
                    // UTF-8 degree sign -> omit so "58°F" becomes clean "58F"
                    ++i;
                } else if (next == 0xB7) {
                    out.push_back('-');
                    ++i;
                } else {
                    ++i;
                }
            } else if (c == 0xE2 && (i + 2) < raw.size()) {
                unsigned char b1 = static_cast<unsigned char>(raw[i + 1]);
                unsigned char b2 = static_cast<unsigned char>(raw[i + 2]);
                if (b1 == 0x80 && (b2 == 0x93 || b2 == 0x94)) {
                    out.push_back('-');
                } else if (b1 == 0x80 && (b2 == 0x98 || b2 == 0x99)) {
                    out.push_back('\'');
                } else if (b1 == 0x80 && (b2 == 0x9C || b2 == 0x9D)) {
                    out.push_back('"');
                } else if (b1 == 0x80 && b2 == 0xA2) {
                    out.push_back('-');
                }
                i += 2;
            } else if (c == '\n' || c == '\r' || c == '\t') {
                if (!out.empty() && out.back() != ' ') out.push_back(' ');
            }
        }
        while (!out.empty() && out.front() == ' ') out.erase(out.begin());
        while (!out.empty() && out.back() == ' ') out.pop_back();
        return out;
    }

    static void wrapTwoLines(const std::string& text,
                             size_t max_chars_per_line,
                             std::string& line1,
                             std::string& line2) {
        line1.clear();
        line2.clear();
        if (text.empty()) return;
        if (text.size() <= max_chars_per_line) {
            line1 = text;
            return;
        }
        size_t split = text.rfind(' ', max_chars_per_line);
        if (split == std::string::npos || split < 6) {
            split = max_chars_per_line;
        }
        line1 = text.substr(0, split);
        while (!line1.empty() && line1.back() == ' ') line1.pop_back();

        size_t rest_start = split;
        while (rest_start < text.size() && text[rest_start] == ' ') ++rest_start;
        if (rest_start < text.size()) {
            line2 = text.substr(rest_start);
            if (line2.size() > max_chars_per_line) {
                if (max_chars_per_line > 3) {
                    line2 = line2.substr(0, max_chars_per_line - 3) + "...";
                } else {
                    line2 = line2.substr(0, max_chars_per_line);
                }
            }
        }
    }

    void drawWeatherIcon(Arduino_GFX* target, int16_t cx, int16_t cy, uint16_t sun_color) {
        target->fillCircle(cx - 2, cy - 2, 6, sun_color);
        target->fillRoundRect(cx - 8, cy + 1, 18, 8, 4, RGB565_WHITE);
        target->fillCircle(cx - 2, cy + 1, 4, RGB565_WHITE);
        target->fillCircle(cx + 4, cy + 2, 3, RGB565_WHITE);
    }

    void drawTimerIcon(Arduino_GFX* target, int16_t cx, int16_t cy, uint16_t accent) {
        target->drawCircle(cx, cy + 1, 9, accent);
        target->drawCircle(cx, cy + 1, 8, accent);
        target->fillRect(cx - 3, cy - 11, 6, 2, accent);
        target->drawLine(cx, cy + 1, cx, cy - 4, RGB565_WHITE);
        target->drawLine(cx, cy + 1, cx + 4, cy + 1, RGB565_WHITE);
    }

    void drawMicIcon(Arduino_GFX* target, int16_t cx, int16_t cy, uint16_t color) {
        // Capsule body
        target->fillRoundRect(cx - 4, cy - 10, 9, 13, 4, color);
        // U-cradle
        target->drawFastVLine(cx - 7, cy - 2, 6, color);
        target->drawFastVLine(cx + 7, cy - 2, 6, color);
        target->drawFastHLine(cx - 6, cy + 4, 13, color);
        target->drawFastHLine(cx - 6, cy + 5, 13, color);
        // Stem & base
        target->drawFastVLine(cx, cy + 6, 4, color);
        target->drawFastHLine(cx - 5, cy + 10, 11, color);
    }

    void drawHeaderStatus(Arduino_GFX* target) {
        // Clear both header bands inside the circular aura ring so long SSIDs never leave ghost pixels.
        target->fillRect(150, 52, 166, 30, RGB565_BLACK);
        target->fillRect(96, 82, 274, 24, RGB565_BLACK);
        target->setTextColor(RGB565_WHITE);
        target->setTextSize(3);
        target->setCursor(196, 56);
        target->print("Lyra");

        target->setTextSize(2);
        target->setTextColor(0xA59B);  // Soft lavender-slate
        std::string info;
        if (!last_bat_present_) {
            info = "USB PWR";
        } else {
            info = "BAT " + std::to_string(last_bat_pct_) + "%";
        }
        if (!last_ssid_.empty()) {
            std::string short_ssid = last_ssid_.substr(0, 10);
            info += " | " + short_ssid;
        }
        if (info.size() > 22) {
            info = info.substr(0, 22);
        }
        int16_t tx = static_cast<int16_t>(233 - (static_cast<int>(info.size()) * 6));
        if (tx < 100) tx = 100;
        target->setCursor(tx, 86);
        target->print(info.c_str());
    }

    void drawLyraScreen(const DisplayFrameState& frame) {
        Arduino_GFX*  target    = drawTarget();
        const int16_t cx        = 233;
        const int16_t cy        = 233;
        uint16_t      primary   = hexTo565(frame.primary_color_hex, 0x443E);
        uint16_t      secondary = hexTo565(frame.secondary_color_hex, 0xA2BF);
        if (!frame.mode_available) {
            primary   = 0x52AA;  // Muted slate gray when mode/PC/Tailscale is unavailable
            secondary = 0x39E7;
        }

        target->fillScreen(RGB565_BLACK);

        // Glowing dual-tone circular AMOLED aura ring
        drawThickCircle(target, cx, cy, 224, 6, primary);
        drawThickCircle(target, cx, cy, 216, 4, secondary);

        // Orbiting 4-point Gemini sparkles
        drawSparkle(target, 98, 152, 12, primary);
        drawSparkle(target, 368, 158, 14, secondary);
        drawSparkle(target, 104, 306, 9, RGB565_WHITE);
        drawSparkle(target, 362, 304, 11, primary);

        // Pick real embedded 200x200 RGB565 Nano Banana Lyra portrait
        const uint16_t* avatar = bitmaps::LYRA_GEMINI_RGB565;
        const char*     badge  = frame.mode_available ? "GEMINI AI PRO" : "GEMINI UNAVAIL";
        if (frame.active_mode == "gemma") {
            avatar = bitmaps::LYRA_GEMMA_RGB565;
            badge  = frame.mode_available ? "LOCAL GEMMA" : "GEMMA UNAVAIL";
        } else if (frame.active_mode == "antigravity") {
            avatar = bitmaps::LYRA_ANTIGRAVITY_RGB565;
            badge  = frame.mode_available ? "ANTIGRAVITY" : "ANTIGR UNAVAIL";
        }

        if (frame.listening) {
            // Dedicated 100% buttonless Listening Screen with live 12-bar mic meter & CANCEL / SEND pills
            const char* hdr = "LISTENING...";
            int16_t     hdr_w   = static_cast<int16_t>(strlen(hdr) * 12);
            int16_t     total_w = hdr_w + 26;
            int16_t     start_x = static_cast<int16_t>(233 - total_w / 2);
            drawMicIcon(target, start_x + 8, 69, primary);
            target->setTextColor(RGB565_WHITE);
            target->setTextSize(2);
            target->setCursor(start_x + 26, 62);
            target->print(hdr);

            // Frosted circular-safe listening card (corners well inside r=216 inner aura)
            target->fillRoundRect(66, 102, 334, 210, 24, 0x08A4);
            target->drawRoundRect(66, 102, 334, 210, 24, primary);
            target->drawRoundRect(67, 103, 332, 208, 23, primary);

            const char* mode_title = (frame.active_mode == "gemma")
                                         ? "LOCAL GEMMA"
                                         : (frame.active_mode == "antigravity" ? "ANTIGRAVITY" : "GEMINI 4 HELIUM");
            target->setTextColor(secondary);
            target->setTextSize(2);
            int16_t mtx = static_cast<int16_t>(233 - (static_cast<int>(strlen(mode_title)) * 6));
            target->setCursor(mtx < 82 ? 82 : mtx, 120);
            target->print(mode_title);

            // Big crisp m:ss / 5:00 recording timer
            uint32_t el  = frame.listening_elapsed_sec;
            uint32_t mx  = frame.listening_max_sec > 0 ? frame.listening_max_sec : 300U;
            char     tbuf[32];
            std::snprintf(tbuf,
                          sizeof(tbuf),
                          "%u:%02u / %u:%02u",
                          static_cast<unsigned>(el / 60U),
                          static_cast<unsigned>(el % 60U),
                          static_cast<unsigned>(mx / 60U),
                          static_cast<unsigned>(mx % 60U));
            target->setTextColor(RGB565_WHITE);
            target->setTextSize(3);
            int16_t tx = static_cast<int16_t>(233 - (static_cast<int>(strlen(tbuf)) * 9));
            target->setCursor(tx < 82 ? 82 : tx, 152);
            target->print(tbuf);

            // Live 12-bar vertical ES7210 mic level meter (x=117..349, y=206..266)
            static constexpr uint8_t kBarShape[12] = {38, 52, 68, 84, 96, 100, 100, 96, 84, 68, 52, 38};
            const uint8_t lvl = (frame.listening_level_pct > 100U) ? 100U : frame.listening_level_pct;
            const int     lit_bars = (lvl * 12 + 50) / 100;
            for (int b = 0; b < 12; ++b) {
                int16_t bx = static_cast<int16_t>(117 + b * 20);
                // Distance from center (0..5) lights outward symmetrically with voice amplitude
                int dist_from_center = (b < 6) ? (5 - b) : (b - 6);
                bool active_bar      = (dist_from_center * 2) < lit_bars || (lvl > 5 && dist_from_center == 0);
                int16_t max_h        = static_cast<int16_t>((54 * kBarShape[b]) / 100);
                int16_t bar_h        = active_bar
                                           ? static_cast<int16_t>(12 + ((max_h - 12) * std::max<int>(lvl, 20)) / 100)
                                           : 10;
                int16_t by           = static_cast<int16_t>(236 - bar_h / 2);
                uint16_t col         = active_bar
                                           ? ((lvl >= 82 && dist_from_center >= 4) ? 0xFFE0 : (b % 2 == 0 ? primary : secondary))
                                           : 0x18E3;
                target->fillRoundRect(bx, by, 12, bar_h, 5, col);
            }

            target->setTextColor(0x9CF3);
            target->setTextSize(1);
            const char* hint = "TAP SEND WHEN DONE";
            target->setCursor(static_cast<int16_t>(233 - (static_cast<int>(strlen(hint)) * 3)), 284);
            target->print(hint);

            // Left action button: CANCEL (coral/red #EF4444 -> 0xEA28, x=96..224, y=326..374)
            target->fillRoundRect(96, 326, 128, 48, 22, 0x3842);
            target->drawRoundRect(96, 326, 128, 48, 22, 0xEA28);
            target->drawRoundRect(97, 327, 126, 46, 21, 0xEA28);
            target->setTextColor(0xFD96);
            target->setTextSize(2);
            target->setCursor(124, 343);  // "CANCEL" = 72px centered in [96..224]
            target->print("CANCEL");

            // Right action button: SEND (emerald #10B981 -> 0x07E8, x=242..370, y=326..374)
            target->fillRoundRect(242, 326, 128, 48, 22, 0x0324);
            target->drawRoundRect(242, 326, 128, 48, 22, 0x07E8);
            target->drawRoundRect(243, 327, 126, 46, 21, 0x07E8);
            target->setTextColor(RGB565_WHITE);
            target->setTextSize(2);
            target->setCursor(282, 343);  // "SEND" = 48px centered in [242..370]
            target->print("SEND");

            // Compact mode caption below buttons inside bottom circular chord
            target->setTextColor(0x8430);
            target->setTextSize(1);
            int16_t mbx = static_cast<int16_t>(233 - (static_cast<int>(strlen(badge)) * 3));
            target->setCursor(mbx, 388);
            target->print(badge);
        } else if (!frame.card_visible) {
            drawHeaderStatus(target);
            target->draw16bitRGBBitmap(133, 126, const_cast<uint16_t*>(avatar), bitmaps::AVATAR_W, bitmaps::AVATAR_H);
            target->drawCircle(cx, 226, 102, primary);

            // Glowing floating Microphone badge (O44px at (306, 294)) showing tap-to-talk
            target->fillCircle(306, 294, 22, 0x0862);
            target->drawCircle(306, 294, 22, primary);
            target->drawCircle(306, 294, 21, primary);
            drawMicIcon(target, 306, 294, RGB565_WHITE);
            if (frame.timer_active && !frame.timer_ringing) {
                // Live background hardware countdown pill cleanly inside the 466x466 circle
                char tbuf[24];
                if (frame.timer_remaining_sec >= 3600U) {
                    uint32_t h = frame.timer_remaining_sec / 3600U;
                    uint32_t m = (frame.timer_remaining_sec % 3600U) / 60U;
                    uint32_t s = frame.timer_remaining_sec % 60U;
                    std::snprintf(tbuf, sizeof(tbuf), "%u:%02u:%02u",
                                  static_cast<unsigned>(h),
                                  static_cast<unsigned>(m),
                                  static_cast<unsigned>(s));
                } else {
                    uint32_t m = frame.timer_remaining_sec / 60U;
                    uint32_t s = frame.timer_remaining_sec % 60U;
                    std::snprintf(tbuf, sizeof(tbuf), "%u:%02u",
                                  static_cast<unsigned>(m),
                                  static_cast<unsigned>(s));
                }
                std::string pill = std::string("TIMER ") + tbuf;
                target->fillRoundRect(114, 326, 238, 28, 14, 0x0907);
                target->drawRoundRect(114, 326, 238, 28, 14, 0xFD20);
                target->setTextColor(0xFFE0);
                target->setTextSize(2);
                int16_t px = static_cast<int16_t>(233 - (static_cast<int>(pill.size()) * 6));
                if (px < 126) px = 126;
                target->setCursor(px, 333);
                target->print(pill.c_str());
            } else if (!frame.mode_available) {
                std::string reason = frame.unavailable_label.empty() ? "UNAVAILABLE" : frame.unavailable_label;
                if (reason.size() > 20) reason = reason.substr(0, 20);
                target->fillRoundRect(112, 330, 242, 24, 12, 0x18E3);
                target->drawRoundRect(112, 330, 242, 24, 12, 0x52AA);
                target->setTextColor(0xCE7F);
                target->setTextSize(1);
                int16_t rx = static_cast<int16_t>(233 - (static_cast<int>(reason.size()) * 3));
                if (rx < 120) rx = 120;
                target->setCursor(rx, 338);
                target->print(reason.c_str());
            }
        } else {
            // Glanceable Picture-in-Picture visual card tuned for the 466x466 circular AMOLED
            const bool is_weather = (frame.card_type == "weather" || frame.card_type == "weather_moon");
            const bool is_timer   = (frame.card_type == "timer");
            const bool is_ringing = is_timer && frame.timer_ringing;
            const bool is_fact    = (frame.card_type == "fact" || frame.card_type == "inches");

            uint16_t    card_border = primary;
            uint16_t    card_accent = secondary;
            uint16_t    card_bg     = 0x10E6;
            const char* card_header = "LYRA LIVE";

            if (is_weather) {
                card_border = 0x3DF;   // Sky-cyan weather glow
                card_accent = 0xFFE0;  // Warm solar gold
                card_bg     = 0x0908;  // Deep midnight sky
                card_header = "WEATHER LIVE";
            } else if (is_ringing) {
                card_border = 0xFFE0;  // Bold bright gold alert border
                card_accent = 0xFFE0;
                card_bg     = 0x3040;  // Deep warm amber-crimson glow
                card_header = "TIMER DONE!";
            } else if (is_timer) {
                card_border = 0x269D;  // Crisp cyan-aqua timer border
                card_accent = 0xFD20;  // Warm amber accent
                card_bg     = 0x0907;
                card_header = "VOICE TIMER";
            } else if (is_fact) {
                card_header = (frame.active_mode == "gemma")
                                  ? "LOCAL GEMMA"
                                  : (frame.active_mode == "antigravity" ? "ANTIGRAVITY" : "GEMINI AI PRO");
            }

            // Centered kind header + vector icon cleanly inside top circular chord (y=62..78)
            int16_t hdr_w   = static_cast<int16_t>(strlen(card_header) * 12);
            int16_t total_w = hdr_w + 24;
            int16_t start_x = static_cast<int16_t>(233 - total_w / 2);
            if (is_weather) {
                drawWeatherIcon(target, start_x + 8, 69, card_accent);
            } else if (is_timer) {
                drawTimerIcon(target, start_x + 8, 69, card_accent);
            } else {
                drawSparkle(target, start_x + 8, 69, 8, card_accent);
            }
            target->setTextColor(card_accent);
            target->setTextSize(2);
            target->setCursor(start_x + 24, 62);
            target->print(card_header);

            // Frosted circular-safe rounded card (corners ~208px from center < 216px inner aura)
            const bool is_running_timer = is_timer && frame.timer_active && !is_ringing;
            const int16_t card_y = is_running_timer ? 102 : 108;
            const int16_t card_h = is_running_timer ? 210 : 224;
            target->fillRoundRect(66, card_y, 334, card_h, 24, card_bg);
            target->drawRoundRect(66, card_y, 334, card_h, 24, card_border);
            target->drawRoundRect(67, card_y + 1, 332, card_h - 2, 23, card_border);

            std::string title = sanitizeAsciiText(frame.card_title, 24);
            if (title.empty()) title = "LYRA CARD";
            target->setTextColor(card_accent);
            target->setTextSize(2);
            int16_t title_x = static_cast<int16_t>(233 - (static_cast<int>(title.size()) * 6));
            target->setCursor(title_x < 82 ? 82 : title_x, card_y + 20);
            target->print(title.c_str());

            std::string headline = sanitizeAsciiText(frame.card_headline, 24);
            if (headline.empty()) headline = "Ready";
            target->setTextColor(RGB565_WHITE);
            if (headline.size() <= 8) {
                target->setTextSize(5);
                int16_t hx = static_cast<int16_t>(233 - (static_cast<int>(headline.size()) * 15));
                target->setCursor(hx < 82 ? 82 : hx, card_y + 60);
                target->print(headline.c_str());
            } else if (headline.size() <= 11) {
                target->setTextSize(4);
                int16_t hx = static_cast<int16_t>(233 - (static_cast<int>(headline.size()) * 12));
                target->setCursor(hx < 82 ? 82 : hx, card_y + 66);
                target->print(headline.c_str());
            } else if (headline.size() <= 16) {
                target->setTextSize(3);
                int16_t hx = static_cast<int16_t>(233 - (static_cast<int>(headline.size()) * 9));
                target->setCursor(hx < 82 ? 82 : hx, card_y + 70);
                target->print(headline.c_str());
            } else {
                target->setTextSize(2);
                int16_t hx = static_cast<int16_t>(233 - (static_cast<int>(headline.size()) * 6));
                target->setCursor(hx < 82 ? 82 : hx, card_y + 74);
                target->print(headline.c_str());
            }

            // Subtle divider between hero metric and 2-line detail subtitle
            target->drawFastHLine(104, card_y + 116, 258, card_border);

            std::string clean_sub = sanitizeAsciiText(frame.card_subtitle, 48);
            if (!clean_sub.empty()) {
                std::string sub_l1;
                std::string sub_l2;
                wrapTwoLines(clean_sub, 24, sub_l1, sub_l2);
                target->setTextColor(0xDEFB);
                target->setTextSize(2);
                if (sub_l2.empty()) {
                    int16_t sx = static_cast<int16_t>(233 - (static_cast<int>(sub_l1.size()) * 6));
                    target->setCursor(sx < 82 ? 82 : sx, card_y + 140);
                    target->print(sub_l1.c_str());
                } else {
                    int16_t sx1 = static_cast<int16_t>(233 - (static_cast<int>(sub_l1.size()) * 6));
                    target->setCursor(sx1 < 82 ? 82 : sx1, card_y + 130);
                    target->print(sub_l1.c_str());
                    int16_t sx2 = static_cast<int16_t>(233 - (static_cast<int>(sub_l2.size()) * 6));
                    target->setCursor(sx2 < 82 ? 82 : sx2, card_y + 156);
                    target->print(sub_l2.c_str());
                }
            }

            if (is_running_timer) {
                // Interactive touch HIDE / CANCEL pill buttons cleanly inside lower circular safe zone (y=326..374)
                // Left button: HIDE (muted slate/cyan, x=96..224)
                target->fillRoundRect(96, 326, 128, 48, 22, 0x1127);
                target->drawRoundRect(96, 326, 128, 48, 22, 0x269D);
                target->drawRoundRect(97, 327, 126, 46, 21, 0x269D);
                target->setTextColor(0xDEFB);
                target->setTextSize(2);
                target->setCursor(136, 343);  // "HIDE" = 4*12 = 48px centered in [96..224]
                target->print("HIDE");

                // Right button: CANCEL (coral/red #EF4444 -> RGB565 0xEA28, x=242..370)
                target->fillRoundRect(242, 326, 128, 48, 22, 0x3842);
                target->drawRoundRect(242, 326, 128, 48, 22, 0xEA28);
                target->drawRoundRect(243, 327, 126, 46, 21, 0xEA28);
                target->setTextColor(0xFD96);
                target->setTextSize(2);
                target->setCursor(270, 343);  // "CANCEL" = 6*12 = 72px centered in [242..370]
                target->print("CANCEL");

                // Compact mode label below the buttons inside bottom chord
                target->setTextColor(0x8430);
                target->setTextSize(1);
                int16_t mbx = static_cast<int16_t>(233 - (static_cast<int>(strlen(badge)) * 3));
                target->setCursor(mbx, 388);
                target->print(badge);
            } else {
                target->setTextColor(0x8430);
                target->setTextSize(1);
                const char* footer_hint = is_ringing
                                              ? "TAP SCREEN OR BOOT TO STOP"
                                              : "TAP SCREEN OR BOOT TO RETURN";
                int16_t fx = static_cast<int16_t>(233 - (static_cast<int>(strlen(footer_hint)) * 3));
                target->setCursor(fx < 90 ? 90 : fx, 308);
                target->print(footer_hint);
            }
        }

        // Bottom mode pill (replaced by action pills while Listening or running Timer card is visible)
        const bool hide_bottom_pill = frame.listening
                                      || (frame.card_visible && (frame.card_type == "timer")
                                          && frame.timer_active && !frame.timer_ringing);
        if (!hide_bottom_pill) {
            target->fillRoundRect(108, 360, 250, 44, 22, frame.mode_available ? 0x0862 : 0x10A2);
            target->drawRoundRect(108, 360, 250, 44, 22, primary);
            // Subtle < and > mode-switch chevrons inside the bottom pill
            target->setTextSize(2);
            target->setTextColor(frame.mode_available ? secondary : 0x52AA);
            target->setCursor(120, 375);
            target->print("<");
            target->setCursor(334, 375);
            target->print(">");

            target->setTextColor(frame.mode_available ? RGB565_WHITE : 0x9CF3);
            int16_t bx = static_cast<int16_t>(233 - (static_cast<int>(strlen(badge)) * 6));
            target->setCursor(bx, 375);
            target->print(badge);
        }

        if (canvas_ready_ && canvas_ != nullptr) {
            canvas_->flush();
        }
    }

    Arduino_DataBus*  bus_              = nullptr;
    Arduino_CO5300*   gfx_              = nullptr;
    Arduino_Canvas*   canvas_           = nullptr;
    bool              canvas_ready_     = false;
    bool              initialized_      = false;
    bool              has_rendered_     = false;
    uint8_t           brightness_       = config::DEFAULT_BRIGHTNESS_PCT;
    bool              display_on_       = true;
    int               last_bat_pct_     = 100;
    bool              last_bat_present_ = false;
    std::string       last_ssid_;
    DisplayFrameState last_frame_{};
};

class Esp32AudioHal final : public IAudioHal {
public:
    bool init() override {
        pinMode(config::hw::PIN_AUDIO_PA_ENABLE, OUTPUT);
        digitalWrite(config::hw::PIN_AUDIO_PA_ENABLE, HIGH);

        Wire.beginTransmission(config::hw::I2C_ADDR_ES7210);
        mic_ready_ = (Wire.endTransmission() == 0);
        Wire.beginTransmission(config::hw::I2C_ADDR_ES8311);
        spk_ready_ = (Wire.endTransmission() == 0);

        if (spk_ready_ || mic_ready_) {
            initI2sDriver();
            if (spk_ready_) {
                initEs8311Registers();
            }
            if (mic_ready_) {
                initEs7210Registers();
            }
        }
        return mic_ready_ || spk_ready_;
    }

    bool isMicReady() const override { return mic_ready_; }
    bool isSpeakerReady() const override { return spk_ready_; }
    void setMicEnabled(bool enabled) override { mic_enabled_ = enabled; }
    void setSpeakerEnabled(bool enabled) override {
        spk_enabled_ = enabled;
        digitalWrite(config::hw::PIN_AUDIO_PA_ENABLE, (enabled && spk_ready_) ? HIGH : LOW);
    }
    void setAecEnabled(bool enabled) override { aec_enabled_ = enabled; }
    void setVolume(uint8_t pct) override {
        if (pct > 100) pct = 100;
        volume_ = pct;
        if (spk_ready_) {
            uint8_t reg_vol = static_cast<uint8_t>((static_cast<uint16_t>(pct) * 210) / 100);
            writeEs8311Reg(0x32, reg_vol);
        }
    }

    size_t readMicFrame(int16_t* dst, size_t max_samples) override {
        if (!mic_ready_ || !mic_enabled_ || !i2s_ready_ || dst == nullptr || max_samples == 0) return 0;
        size_t want = (max_samples < config::hw::AUDIO_FRAME_SAMPLES)
                          ? max_samples
                          : config::hw::AUDIO_FRAME_SAMPLES;
        size_t total = 0;
        while (total < want) {
            size_t got = readMonoMicPcm(dst + total, want - total);
            if (got == 0) break;
            total += got;
        }
        return total;
    }

    size_t writeSpeakerFrame(const int16_t* src, size_t samples) override {
        if (!spk_ready_ || !spk_enabled_ || src == nullptr || !i2s_ready_ || samples == 0) return 0;
        constexpr size_t kChunk = 256;
        int16_t          stereo_buf[kChunk * 2];
        size_t           pos = 0;
        while (pos < samples) {
            size_t n = (samples - pos > kChunk) ? kChunk : (samples - pos);
            for (size_t i = 0; i < n; ++i) {
                stereo_buf[i * 2]     = src[pos + i];
                stereo_buf[i * 2 + 1] = src[pos + i];
            }
            size_t    written = 0;
            esp_err_t err = i2s_write(
                I2S_NUM_0, stereo_buf, n * 2 * sizeof(int16_t), &written, pdMS_TO_TICKS(50));
            size_t frames_written = written / (2 * sizeof(int16_t));
            pos += frames_written;
            if (err != ESP_OK || frames_written < n) break;
        }
        return pos;
    }

    // Drain any buffered I2S RX DMA audio (e.g., right after playing a start chime)
    void flushMicRx() {
        if (!mic_ready_ || !i2s_ready_) return;
        i2s_zero_dma_buffer(I2S_NUM_0);
        int16_t discard[256 * 2];
        size_t  bytes_read = 0;
        for (int i = 0; i < 8; ++i) {
            i2s_read(I2S_NUM_0, discard, sizeof(discard), &bytes_read, pdMS_TO_TICKS(5));
            if (bytes_read == 0) break;
        }
    }

    // Captures a chunk of 16kHz mono PCM from ES7210 dual-mic I2S stereo RX frames
    size_t readMonoMicPcm(int16_t* dst, size_t max_samples) {
        if (!mic_ready_ || !i2s_ready_ || dst == nullptr || max_samples == 0) return 0;
        constexpr size_t kChunkFrames = 256;
        size_t           want_frames  = (max_samples < kChunkFrames) ? max_samples : kChunkFrames;
        int16_t          stereo[kChunkFrames * 2];
        size_t           bytes_read = 0;
        esp_err_t        err = i2s_read(I2S_NUM_0,
                                 stereo,
                                 want_frames * 2 * sizeof(int16_t),
                                 &bytes_read,
                                 pdMS_TO_TICKS(30));
        if (err != ESP_OK || bytes_read < 4) return 0;
        size_t frames = bytes_read / (2 * sizeof(int16_t));
        for (size_t i = 0; i < frames; ++i) {
            int32_t l = stereo[i * 2];
            int32_t r = stereo[i * 2 + 1];
            dst[i]    = static_cast<int16_t>((l + r) / 2);
        }
        return frames;
    }

    // Plays 16kHz 16-bit LE mono PCM (e.g. Gemini Ursa TTS) on the ES8311 + 8 Ohm 2W speaker
    void playMonoPcm16(const int16_t* mono_pcm, size_t samples) {
        if (!spk_ready_ || !i2s_ready_ || mono_pcm == nullptr || samples == 0) return;
        digitalWrite(config::hw::PIN_AUDIO_PA_ENABLE, HIGH);

        constexpr size_t kChunk = 256;
        int16_t          stereo_buf[kChunk * 2];
        size_t           pos = 0;

        while (pos < samples) {
            size_t n = (samples - pos > kChunk) ? kChunk : (samples - pos);
            for (size_t i = 0; i < n; ++i) {
                // Gentle 1.15x boost with saturation clamp for clear 8 Ohm 2W speech
                int32_t v = (static_cast<int32_t>(mono_pcm[pos + i]) * 294) >> 8;
                if (v > 32767) v = 32767;
                if (v < -32768) v = -32768;
                int16_t s           = static_cast<int16_t>(v);
                stereo_buf[i * 2]     = s;
                stereo_buf[i * 2 + 1] = s;
            }
            size_t written = 0;
            i2s_write(I2S_NUM_0, stereo_buf, n * 2 * sizeof(int16_t), &written, pdMS_TO_TICKS(100));
            pos += n;
        }

        // Flush silence tail to avoid speaker click
        memset(stereo_buf, 0, sizeof(stereo_buf));
        size_t written = 0;
        i2s_write(I2S_NUM_0, stereo_buf, sizeof(stereo_buf), &written, pdMS_TO_TICKS(50));
    }

    // Plays a bright, unmistakable 4-note melodic timer alarm arpeggio directly on the ES8311 speaker
    void playTimerAlarmChime() {
        if (!spk_ready_ || !i2s_ready_) return;
        digitalWrite(config::hw::PIN_AUDIO_PA_ENABLE, HIGH);
        constexpr uint32_t sr         = config::hw::AUDIO_SAMPLE_RATE_HZ;
        static constexpr float kNotes[] = {587.33f, 739.99f, 880.00f, 1174.66f};  // D5-F#5-A5-D6 bright chime
        constexpr size_t   kNoteCount = sizeof(kNotes) / sizeof(kNotes[0]);
        constexpr size_t   kNoteSamples = (sr * 135U) / 1000U;  // 135ms per note (~540ms total)
        int16_t            stereo_buf[64 * 2];

        for (size_t n = 0; n < kNoteCount; ++n) {
            float  freq = kNotes[n];
            size_t pos  = 0;
            while (pos < kNoteSamples) {
                size_t chunk = (kNoteSamples - pos > 64U) ? 64U : (kNoteSamples - pos);
                for (size_t i = 0; i < chunk; ++i) {
                    size_t idx = pos + i;
                    float  t   = static_cast<float>(idx) / static_cast<float>(sr);
                    float  env = (idx < 80U) ? (static_cast<float>(idx) / 80.0f)
                                             : expf(-6.5f * t);
                    if (kNoteSamples > 160U && idx > kNoteSamples - 160U) {
                        env *= static_cast<float>(kNoteSamples - idx) / 160.0f;
                    }
                    float s = 0.78f * sinf(2.0f * 3.14159265f * freq * t)
                              + 0.22f * sinf(2.0f * 3.14159265f * (freq * 2.0f) * t);
                    int32_t val = static_cast<int32_t>(s * env * 15500.0f);
                    if (val > 32767) val = 32767;
                    if (val < -32768) val = -32768;
                    int16_t v           = static_cast<int16_t>(val);
                    stereo_buf[i * 2]     = v;
                    stereo_buf[i * 2 + 1] = v;
                }
                size_t written = 0;
                i2s_write(I2S_NUM_0, stereo_buf, chunk * 2 * sizeof(int16_t), &written, pdMS_TO_TICKS(50));
                pos += chunk;
            }
        }
        memset(stereo_buf, 0, sizeof(stereo_buf));
        size_t written = 0;
        i2s_write(I2S_NUM_0, stereo_buf, sizeof(stereo_buf), &written, pdMS_TO_TICKS(50));
    }

    int readI2cReg(uint8_t addr, uint8_t reg) {
        Wire.beginTransmission(addr);
        Wire.write(reg);
        if (Wire.endTransmission(false) != 0) return -1;
        if (Wire.requestFrom(addr, static_cast<uint8_t>(1)) != 1) return -1;
        return Wire.read();
    }

    // Read back a single ES7210 register for diagnostics
    int readEs7210Reg(uint8_t reg) { return readI2cReg(config::hw::I2C_ADDR_ES7210, reg); }

    // Inspect I2S0 hardware registers + all ES7210 regs 0x00..0x15 + test continuous read without zeros
    std::string probeMicDetailed() {
        if (!mic_ready_ || !i2s_ready_) return "{\"type\":\"mic_probe\",\"ready\":false}";
        int16_t stereo[256 * 2];
        size_t  br = 0;
        for (int f = 0; f < 3; ++f) i2s_read(I2S_NUM_0, stereo, sizeof(stereo), &br, pdMS_TO_TICKS(40));
        int nz = 0, pk = 0, tot = 0;
        std::string s32;
        for (int iter = 0; iter < 4; ++iter) {
            if (i2s_read(I2S_NUM_0, stereo, sizeof(stereo), &br, pdMS_TO_TICKS(50)) == ESP_OK && br >= 4) {
                size_t n = br / 4;
                tot += static_cast<int>(n);
                for (size_t i = 0; i < n; ++i) {
                    int lv = abs(static_cast<int>(stereo[i * 2]));
                    int rv = abs(static_cast<int>(stereo[i * 2 + 1]));
                    if (lv > pk) pk = lv;
                    if (rv > pk) pk = rv;
                    if (lv > 0 || rv > 0) ++nz;
                }
                if (iter == 3) {
                    for (size_t i = 0; i < 32 && i < n; ++i) {
                        if (i > 0) s32 += ",";
                        s32 += std::to_string(stereo[i * 2]) + "/" + std::to_string(stereo[i * 2 + 1]);
                    }
                }
            }
        }
        std::string regs;
        for (uint8_t r = 0x00; r <= 0x15; ++r) {
            if (r > 0) regs += ",";
            regs += std::to_string(readEs7210Reg(r));
        }
        return "{\"type\":\"mic_probe\",\"nz\":" + std::to_string(nz)
               + ",\"tot\":" + std::to_string(tot)
               + ",\"pk\":" + std::to_string(pk)
               + ",\"es_regs\":[" + regs + "]"
               + ",\"lr32\":\"" + s32 + "\"}";
    }

    void probeMicLevels(int& l_peak, int& r_peak, int& non_zero,
                        int& din_hi, int& bclk_hi, int& ws_hi, int& bytes_tot) {
        l_peak    = 0;
        r_peak    = 0;
        non_zero  = 0;
        din_hi    = 0;
        bclk_hi   = 0;
        ws_hi     = 0;
        bytes_tot = 0;
        if (!mic_ready_ || !i2s_ready_) return;

        // Feed a short silence buffer on TX so shared full-duplex clocks are guaranteed active
        int16_t zeros[256 * 2] = {0};
        size_t  written        = 0;
        i2s_write(I2S_NUM_0, zeros, sizeof(zeros), &written, pdMS_TO_TICKS(50));

        // Sample raw GPIO levels on DIN(10), BCLK(9), WS(45) to verify hardware signal activity
        for (int k = 0; k < 2000; ++k) {
            if (gpio_get_level(static_cast<gpio_num_t>(config::hw::PIN_I2S_DIN))) ++din_hi;
            if (gpio_get_level(static_cast<gpio_num_t>(config::hw::PIN_I2S_BCLK))) ++bclk_hi;
            if (gpio_get_level(static_cast<gpio_num_t>(config::hw::PIN_I2S_WS))) ++ws_hi;
            delayMicroseconds(2);
        }

        int16_t stereo[256 * 2];
        size_t  bytes_read = 0;
        for (int iter = 0; iter < 6; ++iter) {
            i2s_write(I2S_NUM_0, zeros, sizeof(zeros), &written, pdMS_TO_TICKS(20));
            esp_err_t err = i2s_read(I2S_NUM_0, stereo, sizeof(stereo), &bytes_read, pdMS_TO_TICKS(50));
            if (err != ESP_OK || bytes_read < 4) continue;
            bytes_tot += static_cast<int>(bytes_read);
            size_t frames = bytes_read / (2 * sizeof(int16_t));
            for (size_t i = 0; i < frames; ++i) {
                int lv = abs(static_cast<int>(stereo[i * 2]));
                int rv = abs(static_cast<int>(stereo[i * 2 + 1]));
                if (lv > l_peak) l_peak = lv;
                if (rv > r_peak) r_peak = rv;
                if (lv > 0 || rv > 0) ++non_zero;
            }
        }
    }

    // Plays a gentle crystalline Lyra chime on the attached 8 Ohm 2W speaker!
    void playToneChime(const float* freqs, size_t count, uint16_t note_ms = 95) {
        if (!spk_ready_ || !i2s_ready_) return;
        digitalWrite(config::hw::PIN_AUDIO_PA_ENABLE, HIGH);
        constexpr uint32_t sr = config::hw::AUDIO_SAMPLE_RATE_HZ;
        const size_t total_samples = (sr * note_ms) / 1000;
        int16_t stereo_buf[64 * 2];

        for (size_t n = 0; n < count; ++n) {
            float freq = freqs[n];
            size_t pos = 0;
            while (pos < total_samples) {
                size_t chunk = (total_samples - pos > 64) ? 64 : (total_samples - pos);
                for (size_t i = 0; i < chunk; ++i) {
                    size_t idx = pos + i;
                    float env = 1.0f;
                    if (idx < 120) env = static_cast<float>(idx) / 120.0f;
                    else if (total_samples > 320 && idx > total_samples - 320) env = static_cast<float>(total_samples - idx) / 320.0f;
                    float s = sinf(2.0f * 3.14159265f * freq * static_cast<float>(idx) / static_cast<float>(sr));
                    int16_t v = static_cast<int16_t>(s * env * 9000.0f);
                    stereo_buf[i * 2]     = v;
                    stereo_buf[i * 2 + 1] = v;
                }
                size_t written = 0;
                i2s_write(I2S_NUM_0, stereo_buf, chunk * 2 * sizeof(int16_t), &written, pdMS_TO_TICKS(50));
                pos += chunk;
            }
        }
        // Flush silence tail
        memset(stereo_buf, 0, sizeof(stereo_buf));
        size_t written = 0;
        i2s_write(I2S_NUM_0, stereo_buf, sizeof(stereo_buf), &written, pdMS_TO_TICKS(50));
    }

private:
    void writeEs8311Reg(uint8_t reg, uint8_t val) {
        Wire.beginTransmission(config::hw::I2C_ADDR_ES8311);
        Wire.write(reg);
        Wire.write(val);
        Wire.endTransmission();
    }

    void writeEs7210Reg(uint8_t reg, uint8_t val) {
        Wire.beginTransmission(config::hw::I2C_ADDR_ES7210);
        Wire.write(reg);
        Wire.write(val);
        Wire.endTransmission();
    }

    // Exact Espressif esp_codec_dev es7210.c open + set_fs(16kHz, 16-bit I2S) + start sequence
    void initEs7210Registers() {
        // 1. es7210_open()
        writeEs7210Reg(0x00, 0xFF);  // Software reset
        delay(10);
        writeEs7210Reg(0x00, 0x41);  // Wake digital core (NOT 0x32!)
        writeEs7210Reg(0x01, 0x3F);  // Gate clocks while configuring
        writeEs7210Reg(0x09, 0x30);  // Startup time control 0
        writeEs7210Reg(0x0A, 0x30);  // Startup time control 1
        writeEs7210Reg(0x23, 0x2A);  // ADC1/2 HPF2
        writeEs7210Reg(0x22, 0x0A);  // ADC1/2 HPF1
        writeEs7210Reg(0x20, 0x0A);  // ADC3/4 HPF2
        writeEs7210Reg(0x21, 0x2A);  // ADC3/4 HPF1
        writeEs7210Reg(0x08, 0x10);  // I2S Slave mode (bit 0=0) while preserving default LRCK_RATE_MODE=1 (2ch, NOT 0x00!)
        writeEs7210Reg(0x40, 0x43);  // Analog power & VMID 5k start
        writeEs7210Reg(0x41, 0x70);  // MIC1/2 bias 2.87V
        writeEs7210Reg(0x42, 0x70);  // MIC3/4 bias 2.87V
        writeEs7210Reg(0x07, 0x20);  // OSR = 32 (256*fs)
        writeEs7210Reg(0x02, 0xC1);  // MCLK=4.096MHz -> 16kHz (dll=1, doubler=1, adc_div=1)

        // 2. es7210_set_fs() — 16-bit Standard I2S, 2-channel non-TDM (MIC1=L, MIC2=R)
        writeEs7210Reg(0x11, 0x60);  // SDP1: 16-bit word length, standard I2S
        writeEs7210Reg(0x12, 0x00);  // SDP2: non-TDM 2-channel I2S

        // 3. es7210_start() + es7210_mic_select(MIC1 | MIC2)
        writeEs7210Reg(0x01, 0x34);  // Enable ADC1/2 + I2S clocks (clear 0x0B from 0x3F)
        writeEs7210Reg(0x06, 0x00);  // Power up digital/analog core
        writeEs7210Reg(0x40, 0x43);  // Analog normal operation
        writeEs7210Reg(0x47, 0x08);  // MIC1 power normal
        writeEs7210Reg(0x48, 0x08);  // MIC2 power normal
        writeEs7210Reg(0x49, 0x08);  // MIC3 power normal
        writeEs7210Reg(0x4A, 0x08);  // MIC4 power normal
        writeEs7210Reg(0x4B, 0x00);  // Power ON MIC1 & MIC2 ADC/PGA
        writeEs7210Reg(0x4C, 0xFF);  // Power DOWN unused MIC3 & MIC4
        writeEs7210Reg(0x43, 0x1C);  // MIC1 PGA enabled + 34.5dB gain
        writeEs7210Reg(0x44, 0x1C);  // MIC2 PGA enabled + 34.5dB gain
        writeEs7210Reg(0x45, 0x00);  // MIC3 gain off
        writeEs7210Reg(0x46, 0x00);  // MIC4 gain off
        writeEs7210Reg(0x13, 0x00);  // Disable ADC automute so quiet speech is never clipped
        writeEs7210Reg(0x14, 0x00);  // Unmute ADC3/4 (REG 0x14 is ADC3/4 mute)
        writeEs7210Reg(0x15, 0x00);  // Unmute ADC1/2 (REG 0x15 is ADC1/2 mute — MUST be 0x00!)
        writeEs7210Reg(0x40, 0x43);  // Confirm analog ON
        writeEs7210Reg(0x00, 0x71);  // Trigger state machine start
        writeEs7210Reg(0x00, 0x41);  // Normal active capture
    }

    void initI2sDriver() {
        i2s_config_t cfg = {};
        cfg.mode = static_cast<i2s_mode_t>(I2S_MODE_MASTER | I2S_MODE_TX | I2S_MODE_RX);
        cfg.sample_rate = config::hw::AUDIO_SAMPLE_RATE_HZ;
        cfg.bits_per_sample = I2S_BITS_PER_SAMPLE_16BIT;
        cfg.channel_format = I2S_CHANNEL_FMT_RIGHT_LEFT;
        cfg.communication_format = I2S_COMM_FORMAT_STAND_I2S;
        cfg.intr_alloc_flags = ESP_INTR_FLAG_LEVEL1;
        cfg.dma_buf_count = 6;
        cfg.dma_buf_len = 256;
        cfg.use_apll = false;
        cfg.tx_desc_auto_clear = true;
        cfg.fixed_mclk = 0;
        cfg.mclk_multiple = I2S_MCLK_MULTIPLE_256;

        i2s_pin_config_t pins = {};
        pins.mck_io_num = config::hw::PIN_I2S_MCLK;
        pins.bck_io_num = config::hw::PIN_I2S_BCLK;
        pins.ws_io_num = config::hw::PIN_I2S_WS;
        pins.data_out_num = config::hw::PIN_I2S_DOUT;
        pins.data_in_num = config::hw::PIN_I2S_DIN;

        if (i2s_driver_install(I2S_NUM_0, &cfg, 0, nullptr) == ESP_OK) {
            i2s_set_pin(I2S_NUM_0, &pins);
            i2s_ready_ = true;
        }
    }

    // Standard ES8311 16kHz MCLK=4.096MHz (256*fs) slave I2S 16-bit DAC init sequence
    void initEs8311Registers() {
        writeEs8311Reg(0x45, 0x00);
        writeEs8311Reg(0x01, 0x3F);  // Enable all clocks, MCLK from pin
        writeEs8311Reg(0x02, 0x00);  // Clock pre-divider = 1
        writeEs8311Reg(0x03, 0x10);  // ADC OSR
        writeEs8311Reg(0x04, 0x10);  // DAC OSR
        writeEs8311Reg(0x05, 0x00);  // Clock dividers
        writeEs8311Reg(0x06, 0x03);  // BCLK divider
        writeEs8311Reg(0x07, 0x00);
        writeEs8311Reg(0x08, 0xFF);  // LRCK divider for 256*fs
        writeEs8311Reg(0x09, 0x0C);  // SDP IN: 16-bit I2S
        writeEs8311Reg(0x0A, 0x4C);  // SDP OUT: tri-state ASDOUT (bit 6=1) so ES7210 owns GPIO 10!
        writeEs8311Reg(0x0D, 0x01);  // Power up analog
        writeEs8311Reg(0x0E, 0x6A);  // Power down unused ES8311 ADC/PGA (DAC-only mode)
        writeEs8311Reg(0x12, 0x00);  // Power up DAC
        writeEs8311Reg(0x13, 0x10);  // Enable output to HP/SPK driver
        writeEs8311Reg(0x1C, 0x6A);  // ADC EQ / DC offset
        writeEs8311Reg(0x37, 0x08);  // DAC EQ bypass
        writeEs8311Reg(0x32, 0xC8);  // DAC volume (~80%)
        writeEs8311Reg(0x00, 0x80);  // Power on chip (CSM_ON)
    }

    bool    mic_ready_   = false;
    bool    spk_ready_   = false;
    bool    i2s_ready_   = false;
    bool    mic_enabled_ = false;
    bool    spk_enabled_ = true;
    bool    aec_enabled_ = true;
    uint8_t volume_      = 80;
};

class Esp32StorageHal final : public IStorageHal {
public:
    bool init() override { return true; }

    bool getString(const std::string& ns, const std::string& key, std::string& out) override {
        Preferences prefs;
        // Open read-write so an uninitialized namespace is created silently
        // instead of emitting [E][Preferences.cpp:50] nvs_open failed: NOT_FOUND.
        if (!prefs.begin(ns.c_str(), false)) return false;
        if (!prefs.isKey(key.c_str())) {
            prefs.end();
            return false;
        }
        String v = prefs.getString(key.c_str(), "");
        prefs.end();
        out = v.c_str();
        return true;
    }

    bool setString(const std::string& ns, const std::string& key, const std::string& value) override {
        Preferences prefs;
        if (!prefs.begin(ns.c_str(), false)) return false;
        size_t written = prefs.putString(key.c_str(), value.c_str());
        prefs.end();
        return written > 0 || value.empty();
    }

    bool removeKey(const std::string& ns, const std::string& key) override {
        Preferences prefs;
        if (!prefs.begin(ns.c_str(), false)) return false;
        if (!prefs.isKey(key.c_str())) {
            prefs.end();
            return false;
        }
        bool ok = prefs.remove(key.c_str());
        prefs.end();
        return ok;
    }
};

class Esp32SystemHal final : public ISystemHal {
public:
    using ShutdownCallback = std::function<void(const std::string&)>;

    void setShutdownHandler(ShutdownCallback cb) { shutdown_handler_ = std::move(cb); }

    uint64_t millis() const override { return static_cast<uint64_t>(::millis()); }

    void enterLightSleep() override {
        // Keep USB-Serial/JTAG, BLE, Wi-Fi, and CST9217 touch alive while the AMOLED
        // panel is powered off in dormant mode so USB/BLE/touch wake commands and
        // esptool flashing never hit EPROTO from a gated USB PHY.
        // Use WIFI_PS_MAX_MODEM (not WIFI_PS_NONE) to preserve Wi-Fi + BLE coexistence.
        if (WiFi.getMode() != WIFI_MODE_NULL) {
            WiFi.setSleep(WIFI_PS_MAX_MODEM);
        }
    }

    void wakeFromSleep() override {
        // Restore minimum modem sleep (WIFI_PS_NONE aborts ESP-IDF when BLE is active).
        if (WiFi.getMode() != WIFI_MODE_NULL) {
            WiFi.setSleep(WIFI_PS_MIN_MODEM);
        }
    }

    void reboot(const std::string& reason) override {
        Serial.printf("{\"type\":\"event\",\"event\":\"rebooting\",\"reason\":\"%s\"}\n",
                      reason.c_str());
        Serial.flush();
        delay(50);
        esp_restart();
    }

    void shutdown(const std::string& reason) override {
        if (shutdown_handler_) {
            shutdown_handler_(reason);
            return;
        }
        Serial.printf("{\"type\":\"event\",\"event\":\"shutting_down\",\"reason\":\"%s\"}\n",
                      reason.c_str());
        Serial.flush();
        delay(50);
        esp_deep_sleep_start();
    }

    void getWifiStatus(bool& connected, std::string& active_ssid, int& rssi) const override {
        connected = (WiFi.status() == WL_CONNECTED);
        if (connected) {
            active_ssid = WiFi.SSID().c_str();
            rssi        = WiFi.RSSI();
        } else {
            active_ssid.clear();
            rssi = 0;
        }
    }

    void printSerial(const std::string& line) override { Serial.println(line.c_str()); }

    uint32_t getPsramKb() const override {
        return psramFound() ? static_cast<uint32_t>(ESP.getPsramSize() / 1024U) : 0U;
    }

    void setBridgeOnline(bool online) { bridge_online_.store(online); }

    bool isRelayNeeded() const override {
        return (WiFi.status() != WL_CONNECTED) || !bridge_online_.load();
    }

private:
    ShutdownCallback  shutdown_handler_;
    std::atomic<bool> bridge_online_{true};
};

class Esp32BleTransport final : public IBleTransport {
public:
    bool init() override {
        NimBLEDevice::init(config::DEVICE_NAME);
        NimBLEDevice::setMTU(512);
        server_ = NimBLEDevice::createServer();
        server_->setCallbacks(&server_cbs_);

        NimBLEService* svc = server_->createService(config::BLE_SERVICE_UUID);
        cmd_char_ = svc->createCharacteristic(
            config::BLE_CMD_WRITE_UUID, NIMBLE_PROPERTY::WRITE | NIMBLE_PROPERTY::WRITE_NR);
        cmd_char_->setCallbacks(&cmd_cbs_);

        telemetry_char_ = svc->createCharacteristic(
            config::BLE_TELEMETRY_NOTIFY_UUID, NIMBLE_PROPERTY::NOTIFY | NIMBLE_PROPERTY::READ);
        audio_char_ = svc->createCharacteristic(
            config::BLE_AUDIO_STREAM_UUID,
            NIMBLE_PROPERTY::NOTIFY | NIMBLE_PROPERTY::WRITE | NIMBLE_PROPERTY::WRITE_NR);
        audio_char_->setCallbacks(&audio_cbs_);

        svc->start();
        NimBLEAdvertising* adv = NimBLEDevice::getAdvertising();
        adv->setName(config::DEVICE_NAME);
        adv->addServiceUUID(config::BLE_SERVICE_UUID);
        adv->setScanResponse(true);
        adv->start();
        return true;
    }

    bool isConnected() const override { return connected_.load(); }

    bool notifyReliable(NimBLECharacteristic* ch,
                        const uint8_t* data,
                        size_t len,
                        uint8_t max_retries,
                        uint16_t backoff_ms) {
        if (!connected_.load() || ch == nullptr || server_ == nullptr || data == nullptr || len == 0) {
            return false;
        }
        if (ch->getSubscribedCount() == 0) {
            return false;
        }
        size_t peers = server_->getConnectedCount();
        if (peers == 0) {
            return false;
        }
        bool any_ok = false;
        for (size_t p = 0; p < peers; ++p) {
            NimBLEConnInfo peer = server_->getPeerInfo(p);
            uint16_t       conn = peer.getConnHandle();
            uint16_t       mtu  = server_->getPeerMTU(conn);
            size_t         max_payload = (mtu > 3U) ? static_cast<size_t>(mtu - 3U) : 20U;
            size_t         send_len    = (len > max_payload) ? max_payload : len;
            bool           peer_ok     = false;

            for (uint8_t attempt = 0; attempt <= max_retries; ++attempt) {
                if (!connected_.load()) {
                    return false;
                }
                os_mbuf* om = ble_hs_mbuf_from_flat(data, send_len);
                if (om == nullptr) {
                    if (attempt < max_retries) {
                        delay(backoff_ms);
                    }
                    continue;
                }
                int rc = ble_gatts_notify_custom(conn, ch->getHandle(), om);
                if (rc == 0) {
                    peer_ok = true;
                    break;
                }
                if (attempt < max_retries) {
                    delay(backoff_ms);
                }
            }
            if (peer_ok) {
                any_ok = true;
            }
        }
        return any_ok;
    }

    bool sendTelemetry(const std::string& json_line) override {
        if (!connected_.load() || telemetry_char_ == nullptr) return false;
        const auto chunks = chunkBleTelemetryFrame(json_line, 180);
        for (size_t i = 0; i < chunks.size(); ++i) {
            if (!notifyReliable(telemetry_char_,
                                reinterpret_cast<const uint8_t*>(chunks[i].data()),
                                chunks[i].size(),
                                /*max_retries=*/6,
                                /*backoff_ms=*/15)) {
                return false;
            }
            if (i + 1 < chunks.size()) {
                delay(8);
            }
        }
        return true;
    }

    bool sendAudioFrame(uint16_t req_id,
                        uint16_t seq,
                        const uint8_t* payload,
                        size_t payload_len) {
        if (!connected_.load() || audio_char_ == nullptr || payload_len > 440U) {
            return false;
        }
        if (payload_len > 0 && payload == nullptr) {
            return false;
        }
        uint8_t frame[6 + 440];
        frame[0] = static_cast<uint8_t>(req_id & 0xFFU);
        frame[1] = static_cast<uint8_t>((req_id >> 8) & 0xFFU);
        frame[2] = static_cast<uint8_t>(seq & 0xFFU);
        frame[3] = static_cast<uint8_t>((seq >> 8) & 0xFFU);
        frame[4] = static_cast<uint8_t>(payload_len & 0xFFU);
        frame[5] = static_cast<uint8_t>((payload_len >> 8) & 0xFFU);
        if (payload_len > 0) {
            std::memcpy(frame + 6, payload, payload_len);
        }
        return notifyReliable(audio_char_,
                              frame,
                              6U + payload_len,
                              /*max_retries=*/8,
                              /*backoff_ms=*/15);
    }

    bool sendAudioChunk(const uint8_t* data, size_t len) override {
        if (!connected_.load() || audio_char_ == nullptr || data == nullptr || len == 0) return false;
        constexpr size_t kMaxNotifyBytes = 440;
        size_t           offset          = 0;
        while (offset < len) {
            if (!connected_.load()) return false;
            size_t chunk = (len - offset > kMaxNotifyBytes) ? kMaxNotifyBytes : (len - offset);
            if (!notifyReliable(audio_char_, data + offset, chunk, /*max_retries=*/8, /*backoff_ms=*/15)) {
                return false;
            }
            offset += chunk;
            if (offset < len) {
                delay(12);
            }
        }
        return true;
    }

    using AudioCallback = std::function<void(const uint8_t*, size_t)>;

    void setCommandHandler(CommandCallback cb) override {
        std::lock_guard<std::mutex> lock(cmd_mutex_);
        handler_ = std::move(cb);
    }

    void setAudioHandler(AudioCallback cb) {
        std::lock_guard<std::mutex> lock(audio_mutex_);
        audio_handler_ = std::move(cb);
    }

    // Drain BLE writes queued from the NimBLE host task onto the Arduino loop task
    // so UI/display/NVS/Serial/protocol state is never mutated concurrently across tasks.
    void poll() {
        std::deque<std::string> pending;
        CommandCallback         cb;
        {
            std::lock_guard<std::mutex> lock(cmd_mutex_);
            if (!cmd_queue_.empty()) {
                pending.swap(cmd_queue_);
                cb = handler_;
            }
        }
        if (cb) {
            for (const auto& payload : pending) {
                cb(payload);
            }
        }

        std::deque<std::string> audio_pending;
        AudioCallback           acb;
        {
            std::lock_guard<std::mutex> lock(audio_mutex_);
            if (!audio_queue_.empty()) {
                audio_pending.swap(audio_queue_);
                acb = audio_handler_;
            }
        }
        if (acb) {
            for (const auto& pkt : audio_pending) {
                acb(reinterpret_cast<const uint8_t*>(pkt.data()), pkt.size());
            }
        }
    }

private:
    static constexpr size_t kMaxQueuedCommands    = 16;
    static constexpr size_t kMaxCommandBytes      = 4096;
    static constexpr size_t kMaxQueuedAudioChunks = 320;
    static constexpr size_t kMaxAudioChunkBytes   = 512;

    class ServerCallbacks : public NimBLEServerCallbacks {
    public:
        explicit ServerCallbacks(std::atomic<bool>& flag) : connected(flag) {}
        void onConnect(NimBLEServer*) override { connected.store(true); }
        void onDisconnect(NimBLEServer*) override {
            connected.store(false);
            NimBLEDevice::startAdvertising();
        }
        std::atomic<bool>& connected;
    };

    class CmdCallbacks : public NimBLECharacteristicCallbacks {
    public:
        CmdCallbacks(std::mutex& mtx, std::deque<std::string>& queue) : mutex(mtx), cmd_queue(queue) {}
        void onWrite(NimBLECharacteristic* ch) override {
            std::string val = ch->getValue();
            if (val.empty() || val.size() > kMaxCommandBytes) return;
            std::lock_guard<std::mutex> lock(mutex);
            if (cmd_queue.size() < kMaxQueuedCommands) {
                cmd_queue.push_back(std::move(val));
            }
        }
        std::mutex&              mutex;
        std::deque<std::string>& cmd_queue;
    };

    class AudioCallbacks : public NimBLECharacteristicCallbacks {
    public:
        AudioCallbacks(std::mutex& mtx, std::deque<std::string>& queue) : mutex(mtx), audio_queue(queue) {}
        void onWrite(NimBLECharacteristic* ch) override {
            std::string val = ch->getValue();
            if (val.empty() || val.size() > kMaxAudioChunkBytes) return;
            std::lock_guard<std::mutex> lock(mutex);
            if (audio_queue.size() < kMaxQueuedAudioChunks) {
                audio_queue.push_back(std::move(val));
            }
        }
        std::mutex&              mutex;
        std::deque<std::string>& audio_queue;
    };

    std::atomic<bool>       connected_{false};
    std::mutex              cmd_mutex_;
    std::deque<std::string> cmd_queue_;
    CommandCallback         handler_;
    std::mutex              audio_mutex_;
    std::deque<std::string> audio_queue_;
    AudioCallback           audio_handler_;
    ServerCallbacks         server_cbs_{connected_};
    CmdCallbacks            cmd_cbs_{cmd_mutex_, cmd_queue_};
    AudioCallbacks          audio_cbs_{audio_mutex_, audio_queue_};
    NimBLEServer*           server_         = nullptr;
    NimBLECharacteristic*   cmd_char_       = nullptr;
    NimBLECharacteristic*   telemetry_char_ = nullptr;
    NimBLECharacteristic*   audio_char_     = nullptr;
};

class Esp32UsbSerialTransport final : public IUsbSerialTransport {
public:
    bool init() override {
        Serial.begin(config::USB_SERIAL_BAUD_RATE);
        return true;
    }

    bool isConnected() const override { return static_cast<bool>(Serial); }

    bool writeLine(const std::string& json_line) override {
        Serial.println(json_line.c_str());
        return true;
    }

    void setCommandHandler(CommandCallback cb) override { handler_ = std::move(cb); }

    void poll() {
        while (Serial.available() > 0) {
            char c = static_cast<char>(Serial.read());
            if (c == '\r') continue;
            if (c == '\n') {
                if (!rx_buf_.empty() && handler_) {
                    handler_(rx_buf_);
                }
                rx_buf_.clear();
            } else if (rx_buf_.size() < 2048) {
                rx_buf_.push_back(c);
            }
        }
    }

private:
    CommandCallback handler_;
    std::string     rx_buf_;
};

#endif  // ESP_PLATFORM

}  // namespace lyra
