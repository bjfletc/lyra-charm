#include <cmath>
#include <cstdint>
#include <functional>
#include <iostream>
#include <map>
#include <sstream>
#include <stdexcept>
#include <string>
#include <type_traits>
#include <utility>
#include <vector>

#include "lyra_adpcm.hpp"
#include "lyra_assets.hpp"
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

using namespace lyra;

// ---------------------------------------------------------------------------
// Minimal Zero-Dependency Test Runner
// ---------------------------------------------------------------------------
namespace {

int g_tests_run    = 0;
int g_tests_passed = 0;
int g_tests_failed = 0;

struct AssertionFailure : public std::runtime_error {
    explicit AssertionFailure(const std::string& msg) : std::runtime_error(msg) {}
};

#define EXPECT_TRUE(cond)                                                                      \
    do {                                                                                       \
        if (!(cond)) {                                                                         \
            std::ostringstream _oss;                                                           \
            _oss << __FILE__ << ":" << __LINE__ << " EXPECT_TRUE failed: " << #cond;           \
            throw AssertionFailure(_oss.str());                                                \
        }                                                                                      \
    } while (0)

#define EXPECT_FALSE(cond) EXPECT_TRUE(!(cond))

template <typename T>
std::string toPrintable(const T& val) {
    std::ostringstream oss;
    if constexpr (std::is_enum_v<T>) {
        oss << static_cast<long long>(val);
    } else {
        oss << val;
    }
    return oss.str();
}

#define EXPECT_EQ(actual, expected)                                                            \
    do {                                                                                       \
        const auto& _a = (actual);                                                             \
        const auto& _e = (expected);                                                           \
        if (!(_a == _e)) {                                                                     \
            std::ostringstream _oss;                                                           \
            _oss << __FILE__ << ":" << __LINE__ << " EXPECT_EQ failed: " << #actual            \
                 << " (" << toPrintable(_a) << ") != " << #expected << " (" << toPrintable(_e) \
                 << ")";                                                                       \
            throw AssertionFailure(_oss.str());                                                \
        }                                                                                      \
    } while (0)

#define EXPECT_NEAR(actual, expected, eps)                                                     \
    do {                                                                                       \
        double _a = static_cast<double>(actual);                                               \
        double _e = static_cast<double>(expected);                                             \
        if (std::fabs(_a - _e) > (eps)) {                                                      \
            std::ostringstream _oss;                                                           \
            _oss << __FILE__ << ":" << __LINE__ << " EXPECT_NEAR failed: " << _a               \
                 << " != " << _e << " (tol=" << (eps) << ")";                                  \
            throw AssertionFailure(_oss.str());                                                \
        }                                                                                      \
    } while (0)

void runTest(const std::string& name, const std::function<void()>& fn) {
    ++g_tests_run;
    try {
        fn();
        ++g_tests_passed;
        std::cout << "  [PASS] " << name << "\n";
    } catch (const std::exception& ex) {
        ++g_tests_failed;
        std::cerr << "  [FAIL] " << name << " -> " << ex.what() << "\n";
    }
}

// ---------------------------------------------------------------------------
// Mock HAL Implementations for Native Host Testing
// ---------------------------------------------------------------------------
class MockBatteryHal : public IBatteryHal {
public:
    bool          init_ok        = true;
    bool          read_ok        = true;
    bool          shutdown_power = false;
    BatterySample next_sample{94, false, 4120, true};

    bool init() override { return init_ok; }
    bool readSample(BatterySample& out) override {
        if (!read_ok) return false;
        out = next_sample;
        return true;
    }
    void shutdownPower() override { shutdown_power = true; }
};

class MockDisplayHal : public IDisplayHal {
public:
    uint8_t           brightness    = config::DEFAULT_BRIGHTNESS_PCT;
    bool              display_on    = true;
    int               render_count  = 0;
    DisplayFrameState last_frame{};

    bool    init() override { return true; }
    void    setBrightness(uint8_t pct) override { brightness = pct; }
    uint8_t getBrightness() const override { return brightness; }
    void    setDisplayPower(bool on) override { display_on = on; }
    bool    isDisplayOn() const override { return display_on; }
    void    renderFrame(const DisplayFrameState& frame) override {
        ++render_count;
        last_frame = frame;
    }
};

class MockAudioHal : public IAudioHal {
public:
    bool                 mic_ready       = true;
    bool                 speaker_ready   = true;
    bool                 mic_enabled     = false;
    bool                 speaker_enabled = false;
    bool                 aec_enabled     = true;
    uint8_t              volume          = 80;
    std::vector<int16_t> mic_pattern;
    size_t               speaker_samples_written = 0;

    bool   init() override { return true; }
    bool   isMicReady() const override { return mic_ready; }
    bool   isSpeakerReady() const override { return speaker_ready; }
    void   setMicEnabled(bool enabled) override { mic_enabled = enabled; }
    void   setSpeakerEnabled(bool enabled) override { speaker_enabled = enabled; }
    void   setAecEnabled(bool enabled) override { aec_enabled = enabled; }
    void   setVolume(uint8_t pct) override { volume = pct; }

    size_t readMicFrame(int16_t* dst, size_t max_samples) override {
        if (!mic_ready || !mic_enabled || dst == nullptr) return 0;
        size_t n = std::min(max_samples, config::hw::AUDIO_FRAME_SAMPLES);
        for (size_t i = 0; i < n; ++i) {
            dst[i] = mic_pattern.empty() ? 0 : mic_pattern[i % mic_pattern.size()];
        }
        return n;
    }

    size_t writeSpeakerFrame(const int16_t* src, size_t samples) override {
        if (!speaker_ready || !speaker_enabled || src == nullptr) return 0;
        speaker_samples_written += samples;
        return samples;
    }
};

class MockStorageHal : public IStorageHal {
public:
    std::map<std::string, std::string> kv;

    bool init_ok = true;
    bool fail_writes = false;
    bool init() override { return init_ok; }
    bool getString(const std::string& ns, const std::string& key, std::string& out) override {
        auto it = kv.find(ns + ":" + key);
        if (it == kv.end()) return false;
        out = it->second;
        return true;
    }
    bool setString(const std::string& ns, const std::string& key, const std::string& value) override {
        if (fail_writes) return false;
        kv[ns + ":" + key] = value;
        return true;
    }
    bool removeKey(const std::string& ns, const std::string& key) override {
        if (fail_writes) return false;
        return kv.erase(ns + ":" + key) > 0;
    }
};

class MockSystemHal : public ISystemHal {
public:
    uint64_t                 now_ms             = 1000;
    int                      light_sleep_count  = 0;
    int                      wake_count         = 0;
    int                      reboot_count       = 0;
    std::string              last_reboot_reason;
    int                      shutdown_count     = 0;
    std::string              last_shutdown_reason;
    bool                     wifi_connected     = true;
    bool                     relay_needed       = false;
    std::string              active_ssid        = "Home-5G";
    int                      rssi               = -54;
    std::vector<std::string> serial_prints;
    std::function<void(const std::string&)> on_reboot_hook;
    std::function<void(const std::string&)> on_shutdown_hook;

    uint64_t millis() const override { return now_ms; }
    void     enterLightSleep() override { ++light_sleep_count; }
    void     wakeFromSleep() override { ++wake_count; }
    void     reboot(const std::string& reason) override {
        ++reboot_count;
        last_reboot_reason = reason;
        if (on_reboot_hook) on_reboot_hook(reason);
    }
    void     shutdown(const std::string& reason) override {
        ++shutdown_count;
        last_shutdown_reason = reason;
        if (on_shutdown_hook) on_shutdown_hook(reason);
    }
    void getWifiStatus(bool& connected, std::string& ssid, int& out_rssi) const override {
        connected = wifi_connected;
        ssid      = active_ssid;
        out_rssi  = rssi;
    }
    void printSerial(const std::string& line) override { serial_prints.push_back(line); }
    bool isRelayNeeded() const override { return relay_needed; }
};

class MockBleTransport : public IBleTransport {
public:
    bool                     connected = true;
    std::vector<std::string> sent_telemetry;
    size_t                   audio_bytes_sent = 0;
    CommandCallback          handler;

    bool init() override { return true; }
    bool isConnected() const override { return connected; }
    bool sendTelemetry(const std::string& json_line) override {
        if (!connected) return false;
        sent_telemetry.push_back(json_line);
        return true;
    }
    bool sendAudioChunk(const uint8_t*, size_t len) override {
        if (!connected) return false;
        audio_bytes_sent += len;
        return true;
    }
    void setCommandHandler(CommandCallback cb) override { handler = std::move(cb); }

    void simulateIncomingWrite(const std::string& payload) {
        if (handler) handler(payload);
    }
};

class MockUsbTransport : public IUsbSerialTransport {
public:
    bool                     connected = true;
    std::vector<std::string> sent_lines;
    CommandCallback          handler;

    bool init() override { return true; }
    bool isConnected() const override { return connected; }
    bool writeLine(const std::string& json_line) override {
        if (!connected) return false;
        sent_lines.push_back(json_line);
        return true;
    }
    void setCommandHandler(CommandCallback cb) override { handler = std::move(cb); }

    void simulateIncomingLine(const std::string& line) {
        if (handler) handler(line);
    }
};

struct TestHarness {
    MockBatteryHal   battery_hal;
    MockDisplayHal   display_hal;
    MockAudioHal     audio_hal;
    MockStorageHal   storage_hal;
    MockSystemHal    sys_hal;
    MockBleTransport ble_hal;
    MockUsbTransport usb_hal;

    LyraLogger    logger{&sys_hal, 64};
    LyraBattery   battery{battery_hal, &logger};
    LyraPower     power{display_hal, sys_hal, &logger};
    LyraWifiStore wifi{storage_hal, &logger};
    LyraAudio     audio{audio_hal, &logger};
    LyraUi        ui{display_hal, &logger};
    LyraProtocol  proto{sys_hal, battery, power, wifi, audio, ui, &logger};

    TestHarness() {
        storage_hal.init();
        display_hal.init();
        battery.init();
        battery.poll(sys_hal.now_ms);
        wifi.load();
        audio.init();
        power.init(sys_hal.now_ms);
        ui.init();
        proto.attachTransports(&ble_hal, &usb_hal);
    }
};

std::vector<int16_t> makeConstantTone(size_t count, int16_t amplitude) {
    return std::vector<int16_t>(count, amplitude);
}

// ---------------------------------------------------------------------------
// 1. Config, Theme & Asset Descriptor Tests
// ---------------------------------------------------------------------------
void testConfigAndAssetsParity() {
    EXPECT_EQ(std::string(config::DEVICE_NAME), std::string("Lyra-Charm"));
    EXPECT_EQ(std::string(config::FIRMWARE_DEFAULT_VERSION), std::string("0.1.0-lyra"));
    EXPECT_EQ(std::string(config::BLE_SERVICE_UUID), std::string("6E400001-B5A3-F393-E0A9-E50E24DCCA9E"));
    EXPECT_EQ(std::string(config::BLE_CMD_WRITE_UUID), std::string("6E400002-B5A3-F393-E0A9-E50E24DCCA9E"));
    EXPECT_EQ(std::string(config::BLE_TELEMETRY_NOTIFY_UUID), std::string("6E400003-B5A3-F393-E0A9-E50E24DCCA9E"));
    EXPECT_EQ(std::string(config::BLE_AUDIO_STREAM_UUID), std::string("6E400004-B5A3-F393-E0A9-E50E24DCCA9E"));
    EXPECT_EQ(std::string(config::BLE_CCCD_UUID), std::string("00002902-0000-1000-8000-00805F9B34FB"));
    EXPECT_EQ(config::hw::LCD_WIDTH, static_cast<uint16_t>(466));
    EXPECT_EQ(config::hw::LCD_HEIGHT, static_cast<uint16_t>(466));

    uint32_t rgb = 0;
    EXPECT_TRUE(config::parseHexColor("#10B981", rgb));
    EXPECT_EQ(rgb, static_cast<uint32_t>(0x10B981));
    EXPECT_EQ(config::rgb888ToRgb565(0xFFFFFF), static_cast<uint16_t>(0xFFFF));
    EXPECT_FALSE(config::parseHexColor("10B981", rgb));
    EXPECT_FALSE(config::parseHexColor("#10B98Z", rgb));

    EXPECT_EQ(assets::AVATAR_COUNT, static_cast<size_t>(3));
    EXPECT_EQ(std::string(assets::getAvatarAssetByMode("gemma").source_path),
              std::string("shared/assets/lyra_avatar_gemma.png"));
    EXPECT_EQ(std::string(assets::getAvatarAssetByMode("gemini").source_path),
              std::string("shared/assets/lyra_avatar_gemini.png"));
    EXPECT_EQ(std::string(assets::getAvatarAssetByMode("antigravity").source_path),
              std::string("shared/assets/lyra_avatar_antigravity.png"));
    EXPECT_TRUE(assets::LYRA_AVATAR_GEMINI.source_width == 512);
    EXPECT_TRUE(assets::LYRA_AVATAR_GEMINI.source_png_bytes > 100000u);
    EXPECT_EQ(assets::LYRA_AVATAR_GEMINI.lvgl_rgb565_bytes, static_cast<uint32_t>(240 * 240 * 2));
}

// ---------------------------------------------------------------------------
// 2. Structured Logger Tests
// ---------------------------------------------------------------------------
void testLoggerRingBufferAndFiltering() {
    MockSystemHal sys;
    sys.now_ms = 4200;
    LyraLogger logger(&sys, 3);
    logger.setSerialOutputEnabled(true);

    std::vector<std::string> sink_out;
    logger.setOutputSink([&](const std::string& line) { sink_out.push_back(line); });

    logger.setMinLevel(LogLevel::INFO);
    logger.debug("TEST", "ignored debug");
    EXPECT_EQ(logger.size(), static_cast<size_t>(0));

    logger.info("BOOT", "one");
    sys.now_ms = 5000;
    logger.warn("POWER", "two");
    sys.now_ms = 6000;
    logger.error("AUDIO", "three");
    sys.now_ms = 7000;
    logger.info("WIFI", "four");  // evicts "one"

    EXPECT_EQ(logger.size(), static_cast<size_t>(3));
    EXPECT_EQ(logger.totalLogged(), static_cast<uint64_t>(4));
    auto all = logger.entries();
    EXPECT_EQ(all[0].message, std::string("two"));
    EXPECT_EQ(all[1].message, std::string("three"));
    EXPECT_EQ(all[2].message, std::string("four"));
    EXPECT_EQ(all[0].timestamp_ms, static_cast<uint64_t>(5000));

    auto errs = logger.entriesAtOrAbove(LogLevel::ERROR);
    EXPECT_EQ(errs.size(), static_cast<size_t>(1));
    EXPECT_EQ(errs[0].tag, std::string("AUDIO"));

    EXPECT_EQ(sink_out.size(), static_cast<size_t>(4));
    EXPECT_EQ(sys.serial_prints.size(), static_cast<size_t>(4));
    EXPECT_EQ(LyraLogger::formatEntry(all[0]), std::string("[00005000][WARN][POWER] two"));

    logger.clear();
    EXPECT_EQ(logger.size(), static_cast<size_t>(0));
}

// ---------------------------------------------------------------------------
// 3. AXP2101 Battery Telemetry Tests
// ---------------------------------------------------------------------------
void testBatteryTelemetryAndLowWarning() {
    MockBatteryHal hal;
    LyraLogger     logger;
    LyraBattery    bat(hal, &logger);

    int          change_events = 0;
    int          low_events    = 0;
    BatteryState last_cb{};
    bat.setOnTelemetryChanged([&](const BatteryState& s) {
        ++change_events;
        last_cb = s;
    });
    bat.setOnLowBattery([&](const BatteryState&) { ++low_events; });

    EXPECT_TRUE(bat.init());

    // Initial poll -> always emits telemetry change
    hal.next_sample = {94, false, 4120, true};
    EXPECT_TRUE(bat.poll(1000));
    EXPECT_EQ(change_events, 1);
    EXPECT_EQ(bat.state().percentage, static_cast<uint8_t>(94));
    EXPECT_FALSE(bat.state().charging);
    EXPECT_EQ(bat.state().voltage_mv, static_cast<uint16_t>(4120));
    EXPECT_FALSE(bat.state().low_battery);

    // Minor voltage jitter (<20mV) should NOT trigger telemetry spam
    hal.next_sample = {94, false, 4110, true};
    EXPECT_TRUE(bat.poll(2000));
    EXPECT_EQ(change_events, 1);

    // Drop to low battery (14%, not charging) -> fires change + low_battery callback
    hal.next_sample = {14, false, 3580, true};
    EXPECT_TRUE(bat.poll(3000));
    EXPECT_EQ(change_events, 2);
    EXPECT_EQ(low_events, 1);
    EXPECT_TRUE(bat.state().low_battery);
    EXPECT_FALSE(bat.state().critical);

    // Plugged into USB-C charger -> low_battery clears
    hal.next_sample = {14, true, 3900, true};
    EXPECT_TRUE(bat.poll(4000));
    EXPECT_EQ(change_events, 3);
    EXPECT_TRUE(bat.state().charging);
    EXPECT_FALSE(bat.state().low_battery);

    // Clamping out-of-range HAL values
    hal.next_sample = {142, true, 4200, true};
    EXPECT_TRUE(bat.poll(5000));
    EXPECT_EQ(bat.state().percentage, static_cast<uint8_t>(100));
    hal.next_sample = {-5, false, 3200, true};
    EXPECT_TRUE(bat.poll(6000));
    EXPECT_EQ(bat.state().percentage, static_cast<uint8_t>(0));
    EXPECT_TRUE(bat.state().critical);
}

// ---------------------------------------------------------------------------
// 4. Auto-Sleep / Dormant Power Manager Tests
// ---------------------------------------------------------------------------
void testAutoSleepAndWakeSources() {
    MockDisplayHal display;
    MockSystemHal  sys;
    LyraLogger     logger(&sys);
    LyraPower      power(display, sys, &logger);

    // Default 150s (2.5 min)
    power.init(0);
    EXPECT_EQ(power.sleepTimeoutSec(), static_cast<uint32_t>(150));
    EXPECT_EQ(power.state(), PowerState::Active);
    EXPECT_EQ(display.getBrightness(), static_cast<uint8_t>(85));

    // Clamping bounds 30..600s
    power.setSleepTimeoutSec(5);
    EXPECT_EQ(power.sleepTimeoutSec(), static_cast<uint32_t>(30));
    power.setSleepTimeoutSec(9999);
    EXPECT_EQ(power.sleepTimeoutSec(), static_cast<uint32_t>(600));
    power.setSleepTimeoutSec(150);

    // Just before 80% (119s) -> still Active
    power.tick(119000);
    EXPECT_EQ(power.state(), PowerState::Active);
    EXPECT_EQ(display.getBrightness(), static_cast<uint8_t>(85));

    // At 80% (120s) -> Dimmed AMOLED
    power.tick(120000);
    EXPECT_EQ(power.state(), PowerState::Dimmed);
    EXPECT_TRUE(power.isDimmed());
    EXPECT_TRUE(display.getBrightness() < 85 && display.getBrightness() >= config::MIN_BRIGHTNESS_PCT);
    EXPECT_TRUE(display.isDisplayOn());

    // At 100% (150s) -> Dormant / light-sleep
    power.tick(150000);
    EXPECT_EQ(power.state(), PowerState::Dormant);
    EXPECT_TRUE(power.isSleeping());
    EXPECT_FALSE(display.isDisplayOn());
    EXPECT_EQ(sys.light_sleep_count, 1);

    // Sub-threshold IMU jitter does NOT wake
    EXPECT_FALSE(power.onImuMotion(0.12f, 155000));
    EXPECT_TRUE(power.isSleeping());

    // IMU shake/tilt >= 0.35g wakes immediately
    EXPECT_TRUE(power.onImuMotion(0.60f, 156000));
    EXPECT_FALSE(power.isSleeping());
    EXPECT_EQ(power.lastWakeReason(), WakeReason::ImuMotion);
    EXPECT_TRUE(display.isDisplayOn());
    EXPECT_EQ(display.getBrightness(), static_cast<uint8_t>(85));
    EXPECT_EQ(sys.wake_count, 1);

    // Put to sleep -> wake via PWR button
    power.sleepNow(160000);
    EXPECT_TRUE(power.isSleeping());
    power.onButtonPress(/*is_boot=*/false, 165000);
    EXPECT_FALSE(power.isSleeping());
    EXPECT_EQ(power.lastWakeReason(), WakeReason::ButtonPwr);

    // Put to sleep -> wake via BOOT button
    power.sleepNow(170000);
    power.onButtonPress(/*is_boot=*/true, 175000);
    EXPECT_FALSE(power.isSleeping());
    EXPECT_EQ(power.lastWakeReason(), WakeReason::ButtonBoot);

    // Put to sleep -> wake via incoming Antigravity completion push
    power.sleepNow(180000);
    power.onAntigravityPush(185000);
    EXPECT_FALSE(power.isSleeping());
    EXPECT_EQ(power.lastWakeReason(), WakeReason::AntigravityPush);

    // Put to sleep -> wake via BLE command
    power.sleepNow(190000);
    power.wake(195000, WakeReason::BleCommand);
    EXPECT_FALSE(power.isSleeping());
    EXPECT_EQ(power.lastWakeReason(), WakeReason::BleCommand);
}

// ---------------------------------------------------------------------------
// 5. NVS Wi-Fi Credential Store Tests
// ---------------------------------------------------------------------------
void testWifiStoreCrudValidationAndRedaction() {
    MockStorageHal storage;
    LyraLogger     logger;
    LyraWifiStore  store(storage, &logger);
    EXPECT_TRUE(store.load());
    EXPECT_EQ(store.count(), static_cast<size_t>(0));

    // Validation: empty SSID, >32 byte SSID, >63 byte password
    std::string err;
    EXPECT_FALSE(store.add("", "password123", &err));
    EXPECT_FALSE(store.add(std::string(33, 'A'), "password123", &err));
    EXPECT_FALSE(store.add("ValidSSID", std::string(64, 'P'), &err));

    // Add 8 networks (including an open network)
    for (int i = 1; i <= 8; ++i) {
        std::string ssid = "Net-" + std::to_string(i);
        std::string pass = (i == 8) ? "" : ("SuperSecret-" + std::to_string(i));
        EXPECT_TRUE(store.add(ssid, pass, &err));
    }
    EXPECT_EQ(store.count(), static_cast<size_t>(8));

    // 9th distinct network must fail
    EXPECT_FALSE(store.add("Net-9", "overflow", &err));
    EXPECT_EQ(store.count(), static_cast<size_t>(8));

    // Updating existing SSID works in-place even when full!
    EXPECT_TRUE(store.add("Net-2", "UpdatedSecret-2", &err));
    EXPECT_EQ(store.count(), static_cast<size_t>(8));
    std::string station_pw;
    EXPECT_TRUE(store.getPasswordForStation("Net-2", station_pw));
    EXPECT_EQ(station_pw, std::string("UpdatedSecret-2"));

    // Redacted list returns SSID + has_password only
    auto listed = store.list();
    EXPECT_EQ(listed.size(), static_cast<size_t>(8));
    EXPECT_EQ(listed[0].ssid, std::string("Net-1"));
    EXPECT_TRUE(listed[0].has_password);
    EXPECT_EQ(listed[7].ssid, std::string("Net-8"));
    EXPECT_FALSE(listed[7].has_password);

    // Remove existing & nonexistent
    EXPECT_TRUE(store.remove("Net-3", &err));
    EXPECT_EQ(store.count(), static_cast<size_t>(7));
    EXPECT_FALSE(store.remove("DoesNotExist", &err));

    // Persistence round-trip into fresh LyraWifiStore instance
    LyraWifiStore reloaded(storage, &logger);
    EXPECT_TRUE(reloaded.load());
    EXPECT_EQ(reloaded.count(), static_cast<size_t>(7));
    EXPECT_TRUE(reloaded.contains("Net-2"));
    EXPECT_FALSE(reloaded.contains("Net-3"));
    EXPECT_TRUE(reloaded.getPasswordForStation("Net-2", station_pw));
    EXPECT_EQ(station_pw, std::string("UpdatedSecret-2"));
}

// ---------------------------------------------------------------------------
// 6. Audio Pipeline (ES7210 / ES8311), PTT, AEC & 5 Lip-Sync Visemes Tests
// ---------------------------------------------------------------------------
void testAudioPttAndLipSyncVisemes() {
    MockAudioHal hal;
    LyraLogger   logger;
    LyraAudio    audio(hal, &logger);

    EXPECT_TRUE(audio.init());
    EXPECT_TRUE(audio.isMicReady());
    EXPECT_TRUE(audio.isSpeakerReady());
    EXPECT_TRUE(audio.isAecEnabled());

    // AEC & volume controls
    audio.setAecEnabled(false);
    EXPECT_FALSE(audio.isAecEnabled());
    EXPECT_FALSE(hal.aec_enabled);
    audio.setAecEnabled(true);
    EXPECT_TRUE(hal.aec_enabled);

    audio.setVolume(120);
    EXPECT_EQ(audio.volume(), static_cast<uint8_t>(100));
    audio.setVolume(65);
    EXPECT_EQ(audio.volume(), static_cast<uint8_t>(65));

    // Push-to-talk capture (16kHz / 20ms = 320 samples)
    std::vector<int16_t> pcm;
    EXPECT_EQ(audio.captureMicFrame(pcm), static_cast<size_t>(0));  // inactive before PTT

    hal.mic_pattern = {4000, -4000};
    EXPECT_TRUE(audio.startPushToTalk());
    EXPECT_TRUE(audio.isPushToTalkActive());
    EXPECT_TRUE(hal.mic_enabled);
    EXPECT_EQ(audio.captureMicFrame(pcm), config::hw::AUDIO_FRAME_SAMPLES);
    EXPECT_NEAR(audio.lastMicRms(), 4000.0 / 32768.0, 0.005);

    audio.stopPushToTalk();
    EXPECT_FALSE(audio.isPushToTalkActive());
    EXPECT_FALSE(hal.mic_enabled);

    // Lip-sync 5 visemes across amplitude levels
    std::vector<MouthViseme> transitions;
    audio.setOnVisemeChanged([&](MouthViseme v, float) { transitions.push_back(v); });

    auto f_silent = makeConstantTone(320, 100);     // ~0.003 -> Closed
    auto f_subtle = makeConstantTone(320, 2000);    // ~0.061 -> Subtle
    auto f_small  = makeConstantTone(320, 5000);    // ~0.153 -> OpenSmall
    auto f_medium = makeConstantTone(320, 10000);   // ~0.305 -> OpenMedium
    auto f_wide   = makeConstantTone(320, 20000);   // ~0.610 -> Wide

    audio.playSpeakerFrame(f_silent.data(), f_silent.size());
    EXPECT_EQ(audio.currentViseme(), MouthViseme::Closed);

    audio.playSpeakerFrame(f_subtle.data(), f_subtle.size());
    EXPECT_EQ(audio.currentViseme(), MouthViseme::Subtle);

    audio.playSpeakerFrame(f_small.data(), f_small.size());
    EXPECT_EQ(audio.currentViseme(), MouthViseme::OpenSmall);

    audio.playSpeakerFrame(f_medium.data(), f_medium.size());
    EXPECT_EQ(audio.currentViseme(), MouthViseme::OpenMedium);

    audio.playSpeakerFrame(f_wide.data(), f_wide.size());
    EXPECT_EQ(audio.currentViseme(), MouthViseme::Wide);

    // Stopping speech closes mouth immediately
    audio.setSpeaking(false);
    EXPECT_EQ(audio.currentViseme(), MouthViseme::Closed);
    EXPECT_EQ(transitions.size(), static_cast<size_t>(5));  // Subtle->Small->Med->Wide->Closed

    // Mic unavailable fails PTT cleanly
    hal.mic_ready = false;
    EXPECT_FALSE(audio.startPushToTalk());
}

// ---------------------------------------------------------------------------
// 7. Lyra UI Modes, Aura Colors, Fonts & PiP Post-Speech Countdown Tests
// ---------------------------------------------------------------------------
void testUiModesAndPipVisualCards() {
    MockDisplayHal display;
    LyraLogger     logger;
    LyraUi         ui(display, &logger);
    ui.init();

    // Default Gemini mode + sapphire-violet aura
    EXPECT_EQ(ui.mode(), BrainMode::Gemini);
    EXPECT_EQ(ui.activePrimaryColor(), std::string("#4285F4"));
    EXPECT_EQ(ui.activeSecondaryColor(), std::string("#A855F7"));
    EXPECT_EQ(std::string(ui.activeAvatarAsset().id), std::string("lyra_avatar_gemini"));

    // Gemma mode -> mint-teal aura
    ui.setMode(BrainMode::Gemma);
    EXPECT_EQ(ui.activePrimaryColor(), std::string("#10B981"));
    EXPECT_EQ(ui.activeSecondaryColor(), std::string("#2DD4BF"));
    EXPECT_EQ(std::string(ui.activeAvatarAsset().id), std::string("lyra_avatar_gemma"));

    // Antigravity mode -> sunset gold-magenta aura
    ui.setMode(BrainMode::Antigravity);
    EXPECT_EQ(ui.activePrimaryColor(), std::string("#F59E0B"));
    EXPECT_EQ(ui.activeSecondaryColor(), std::string("#EC4899"));
    EXPECT_EQ(std::string(ui.activeAvatarAsset().id), std::string("lyra_avatar_antigravity"));

    // Custom colors & all 4 font styles
    EXPECT_TRUE(ui.setModeColor(BrainMode::Gemma, "#00FFAA"));
    EXPECT_FALSE(ui.setModeColor(BrainMode::Gemma, "not-a-hex"));
    ui.setMode(BrainMode::Gemma);
    EXPECT_EQ(ui.activePrimaryColor(), std::string("#00FFAA"));

    ui.setFontStyle(FontStyle::Mono);
    EXPECT_EQ(std::string(ui.fontStyleString()), std::string("mono"));
    ui.setFontStyle(FontStyle::Editorial);
    EXPECT_EQ(std::string(ui.fontStyleString()), std::string("editorial"));

    // PiP card post-speech auto-return (default 8s, NEVER expires while speaking!)
    EXPECT_EQ(ui.cardTimeoutSec(), static_cast<uint32_t>(8));
    ui.setSpeaking(true, 1000);
    ui.showCard(CardType::Inches, "Ruler", "12 in", "1 foot = 30.48 cm", 1000);
    EXPECT_TRUE(ui.isCardVisible());
    EXPECT_EQ(ui.currentCard().type, CardType::Inches);

    // Even after 60 seconds of continuous speech, PiP card MUST remain visible!
    ui.tick(61000);
    EXPECT_TRUE(ui.isCardVisible());
    EXPECT_EQ(ui.cardRemainingMs(61000), static_cast<uint64_t>(8000));

    // Speech finishes at t=61000 -> 8s countdown begins
    ui.setSpeaking(false, 61000);
    ui.tick(68999);
    EXPECT_TRUE(ui.isCardVisible());
    EXPECT_EQ(ui.cardRemainingMs(68999), static_cast<uint64_t>(1));

    // At t=69000 (8000ms post-speech) -> auto-dismisses back to Lyra Memoji!
    ui.tick(69000);
    EXPECT_FALSE(ui.isCardVisible());
    EXPECT_FALSE(display.last_frame.card_visible);

    // Instant dismiss on screen tap
    ui.showCard(CardType::WeatherMoon, "Night Sky", "68°F Clear", "Waxing Gibbous 78%", 70000);
    EXPECT_TRUE(ui.isCardVisible());
    EXPECT_TRUE(ui.onScreenTap());
    EXPECT_FALSE(ui.isCardVisible());

    // Instant dismiss on side button
    ui.showCard(CardType::Constellation, "Orion", "Betelgeuse", "Look South-East", 71000);
    EXPECT_TRUE(ui.isCardVisible());
    EXPECT_TRUE(ui.onSideButton());
    EXPECT_FALSE(ui.isCardVisible());
}

// ---------------------------------------------------------------------------
// 8. Protocol JSON-Lines Dispatcher (USB-C & BLE Shared) Tests
// ---------------------------------------------------------------------------
void testProtocolStatusAndCommands() {
    TestHarness h;
    h.wifi.add("Home-5G", "TopSecretWifiPass");
    h.wifi.add("Pixel-Hotspot", "AnotherSecret99");

    // 1) get_status exact schema parity with shared/protocol.json
    std::string status_raw = h.proto.handleCommandLine(R"({"cmd":"get_status"})", CommandSource::UsbSerial);
    json::Value st;
    EXPECT_TRUE(json::parse(status_raw, st));
    std::string s_val;
    int64_t     i_val = 0;
    bool        b_val = false;

    EXPECT_TRUE(st.getString("type", s_val));
    EXPECT_EQ(s_val, std::string("status"));
    EXPECT_TRUE(st.getString("device_name", s_val));
    EXPECT_EQ(s_val, std::string("Lyra-Charm"));
    EXPECT_TRUE(st.getString("firmware_version", s_val));
    EXPECT_EQ(s_val, std::string("0.1.0-lyra"));
    EXPECT_TRUE(st.getInt("battery_pct", i_val));
    EXPECT_EQ(i_val, static_cast<int64_t>(94));
    EXPECT_TRUE(st.getBool("charging", b_val));
    EXPECT_FALSE(b_val);
    EXPECT_TRUE(st.getInt("voltage_mv", i_val));
    EXPECT_EQ(i_val, static_cast<int64_t>(4120));
    EXPECT_TRUE(st.getString("active_mode", s_val));
    EXPECT_EQ(s_val, std::string("gemini"));
    EXPECT_TRUE(st.getBool("sleeping", b_val));
    EXPECT_FALSE(b_val);
    EXPECT_TRUE(st.getInt("idle_sec", i_val));
    EXPECT_EQ(i_val, static_cast<int64_t>(0));
    EXPECT_TRUE(st.getInt("sleep_timeout_sec", i_val));
    EXPECT_EQ(i_val, static_cast<int64_t>(150));
    EXPECT_TRUE(st.getInt("card_timeout_sec", i_val));
    EXPECT_EQ(i_val, static_cast<int64_t>(8));
    EXPECT_TRUE(st.getInt("brightness_pct", i_val));
    EXPECT_EQ(i_val, static_cast<int64_t>(85));
    EXPECT_TRUE(st.getString("font_style", s_val));
    EXPECT_EQ(s_val, std::string("rounded"));
    EXPECT_TRUE(st.getBool("mic_ready", b_val));
    EXPECT_TRUE(b_val);
    EXPECT_TRUE(st.getBool("speaker_ready", b_val));
    EXPECT_TRUE(b_val);
    EXPECT_TRUE(st.getBool("wifi_connected", b_val));
    EXPECT_TRUE(b_val);
    EXPECT_TRUE(st.getString("active_ssid", s_val));
    EXPECT_EQ(s_val, std::string("Home-5G"));
    EXPECT_TRUE(st.getInt("rssi", i_val));
    EXPECT_EQ(i_val, static_cast<int64_t>(-54));
    EXPECT_TRUE(st.getInt("saved_wifi_count", i_val));
    EXPECT_EQ(i_val, static_cast<int64_t>(2));

    const json::Value* colors = st.get("colors");
    EXPECT_TRUE(colors != nullptr && colors->isObject());
    EXPECT_TRUE(colors->getString("gemma", s_val));
    EXPECT_EQ(s_val, std::string("#10B981"));
    EXPECT_TRUE(colors->getString("gemini", s_val));
    EXPECT_EQ(s_val, std::string("#4285F4"));
    EXPECT_TRUE(colors->getString("antigravity", s_val));
    EXPECT_EQ(s_val, std::string("#F59E0B"));

    // 2) set_mode + invalid mode
    std::string resp = h.proto.handleCommandLine(R"({"cmd":"set_mode","mode":"antigravity"})");
    json::Value ack;
    EXPECT_TRUE(json::parse(resp, ack));
    EXPECT_TRUE(ack.getBool("ok", b_val) && b_val);
    EXPECT_EQ(h.ui.mode(), BrainMode::Antigravity);

    resp = h.proto.handleCommandLine(R"({"cmd":"set_mode","mode":"invalid"})");
    EXPECT_TRUE(json::parse(resp, ack));
    EXPECT_TRUE(ack.getBool("ok", b_val) && !b_val);

    // 3) show_card + dismiss_card
    resp = h.proto.handleCommandLine(
        R"({"cmd":"show_card","card_type":"text","title":"Build","headline":"Tests Green","subtitle":"All 42 passed"})");
    EXPECT_TRUE(json::parse(resp, ack));
    EXPECT_TRUE(ack.getBool("ok", b_val) && b_val);
    EXPECT_TRUE(h.ui.isCardVisible());
    EXPECT_EQ(h.ui.currentCard().headline, std::string("Tests Green"));

    resp = h.proto.handleCommandLine(R"({"cmd":"dismiss_card"})");
    EXPECT_TRUE(json::parse(resp, ack));
    EXPECT_TRUE(ack.getBool("ok", b_val) && b_val);
    EXPECT_FALSE(h.ui.isCardVisible());

    // 4) wifi_list (MUST redact passwords!), wifi_add, wifi_remove
    resp = h.proto.handleCommandLine(R"({"cmd":"wifi_list"})");
    EXPECT_TRUE(resp.find("TopSecretWifiPass") == std::string::npos);
    EXPECT_TRUE(resp.find("AnotherSecret99") == std::string::npos);
    json::Value wlist;
    EXPECT_TRUE(json::parse(resp, wlist));
    EXPECT_TRUE(wlist.getString("type", s_val) && s_val == "wifi_list");
    EXPECT_TRUE(wlist.getInt("count", i_val) && i_val == 2);

    resp = h.proto.handleCommandLine(R"({"cmd":"wifi_add","ssid":"Cafe-Guest","password":"latte"})");
    EXPECT_TRUE(json::parse(resp, ack) && ack.getBool("ok", b_val) && b_val);
    EXPECT_EQ(h.wifi.count(), static_cast<size_t>(3));

    resp = h.proto.handleCommandLine(R"({"cmd":"wifi_remove","ssid":"Cafe-Guest"})");
    EXPECT_TRUE(json::parse(resp, ack) && ack.getBool("ok", b_val) && b_val);
    EXPECT_EQ(h.wifi.count(), static_cast<size_t>(2));

    // 5) set_settings quick push (color + font + timeouts + brightness)
    resp = h.proto.handleCommandLine(
        R"({"cmd":"set_settings","sleep_timeout_sec":180,"card_timeout_sec":12,"brightness_pct":70,"font_style":"geometric","color_gemma":"#14B8A6","color_gemini":"#6366F1","color_antigravity":"#F97316"})");
    EXPECT_TRUE(json::parse(resp, ack) && ack.getBool("ok", b_val) && b_val);
    EXPECT_EQ(h.power.sleepTimeoutSec(), static_cast<uint32_t>(180));
    EXPECT_EQ(h.ui.cardTimeoutSec(), static_cast<uint32_t>(12));
    EXPECT_EQ(h.power.activeBrightnessPct(), static_cast<uint8_t>(70));
    EXPECT_EQ(h.ui.fontStyle(), FontStyle::Geometric);
    EXPECT_EQ(h.ui.modeColors().gemma, std::string("#14B8A6"));
    EXPECT_EQ(h.ui.modeColors().gemini, std::string("#6366F1"));
    EXPECT_EQ(h.ui.modeColors().antigravity, std::string("#F97316"));

    // Invalid hex color in set_settings fails atomically without mutating font_style
    resp = h.proto.handleCommandLine(
        R"({"cmd":"set_settings","font_style":"mono","color_gemma":"BADHEX"})");
    EXPECT_TRUE(json::parse(resp, ack) && ack.getBool("ok", b_val) && !b_val);
    EXPECT_EQ(h.ui.fontStyle(), FontStyle::Geometric);

    // 6) sleep & wake over BLE
    h.ble_hal.simulateIncomingWrite(R"({"cmd":"sleep"})");
    EXPECT_TRUE(h.power.isSleeping());
    EXPECT_EQ(h.ble_hal.sent_telemetry.size(), static_cast<size_t>(1));

    h.ble_hal.simulateIncomingWrite(R"({"cmd":"wake"})");
    EXPECT_FALSE(h.power.isSleeping());
    EXPECT_EQ(h.power.lastWakeReason(), WakeReason::BleCommand);
    EXPECT_EQ(h.ble_hal.sent_telemetry.size(), static_cast<size_t>(2));

    // 7) USB newline-delimited stream chunking
    h.proto.feedStreamBytes(R"({"cmd":"set_mode",)", CommandSource::UsbSerial);
    EXPECT_EQ(h.usb_hal.sent_lines.size(), static_cast<size_t>(0));
    h.proto.feedStreamBytes(R"("mode":"gemma"})" "\n", CommandSource::UsbSerial);
    EXPECT_EQ(h.usb_hal.sent_lines.size(), static_cast<size_t>(1));
    EXPECT_EQ(h.ui.mode(), BrainMode::Gemma);

    // 8) Malformed JSON & unknown command errors
    resp = h.proto.handleCommandLine("{not json");
    EXPECT_TRUE(json::parse(resp, ack) && ack.getBool("ok", b_val) && !b_val);

    resp = h.proto.handleCommandLine(R"({"cmd":"self_destruct"})");
    EXPECT_TRUE(json::parse(resp, ack) && ack.getBool("ok", b_val) && !b_val);
}

// ---------------------------------------------------------------------------
// 9. Remote Reboot Command Order-of-Operations & Telemetry Broadcast Tests
// ---------------------------------------------------------------------------
void testRemoteRebootAndTelemetryBroadcast() {
    TestHarness h;

    // Verify ACK is transmitted to BLE peer BEFORE ISystemHal::reboot() executes!
    bool ack_already_sent_when_rebooting = false;
    h.sys_hal.on_reboot_hook             = [&](const std::string& reason) {
        ack_already_sent_when_rebooting =
            (!h.ble_hal.sent_telemetry.empty()
             && h.ble_hal.sent_telemetry.back().find("\"cmd\":\"reboot\"") != std::string::npos
             && reason == "ota_finish");
    };

    h.ble_hal.simulateIncomingWrite(R"({"cmd":"reboot","reason":"ota_finish"})");
    EXPECT_EQ(h.sys_hal.reboot_count, 1);
    EXPECT_EQ(h.sys_hal.last_reboot_reason, std::string("ota_finish"));
    EXPECT_TRUE(ack_already_sent_when_rebooting);

    // Default reboot reason over USB-C Serial
    h.usb_hal.simulateIncomingLine(R"({"cmd":"reboot"})");
    EXPECT_EQ(h.sys_hal.reboot_count, 2);
    EXPECT_EQ(h.sys_hal.last_reboot_reason, std::string("user_requested"));
    EXPECT_EQ(h.usb_hal.sent_lines.size(), static_cast<size_t>(1));

    // Unsolicited telemetry broadcast reaches both BLE & USB
    size_t ble_before = h.ble_hal.sent_telemetry.size();
    size_t usb_before = h.usb_hal.sent_lines.size();
    h.proto.broadcastTelemetry();
    EXPECT_EQ(h.ble_hal.sent_telemetry.size(), ble_before + 1);
    EXPECT_EQ(h.usb_hal.sent_lines.size(), usb_before + 1);
}

// ---------------------------------------------------------------------------
// 10. Lightweight JSON Parser Escapes, Arrays & Edge Cases
// ---------------------------------------------------------------------------
void testJsonParserEdgeCases() {
    json::Value v;
    std::string err;
    EXPECT_TRUE(json::parse(
        R"({"text":"Hello \"Lyra\"\nLine2 \\ \u0041","neg":-54,"flt":3.14,"arr":[1,true,null],"empty":{}})",
        v,
        &err));

    std::string text;
    int64_t     neg = 0;
    EXPECT_TRUE(v.getString("text", text));
    EXPECT_EQ(text, std::string("Hello \"Lyra\"\nLine2 \\ A"));
    EXPECT_TRUE(v.getInt("neg", neg));
    EXPECT_EQ(neg, static_cast<int64_t>(-54));
    const json::Value* arr = v.get("arr");
    EXPECT_TRUE(arr != nullptr && arr->isArray() && arr->array_val.size() == 3);
    EXPECT_TRUE(arr->array_val[0].isInt() && arr->array_val[0].int_val == 1);
    EXPECT_TRUE(arr->array_val[1].isBool() && arr->array_val[1].bool_val);
    EXPECT_TRUE(arr->array_val[2].isNull());

    // Round-trip escaping special characters
    std::string quoted = json::quote("Quote\"Slash\\Tab\tNewline\n");
    json::Value parsed_str;
    EXPECT_TRUE(json::parse(quoted, parsed_str));
    EXPECT_EQ(parsed_str.str_val, std::string("Quote\"Slash\\Tab\tNewline\n"));

    // Reject trailing garbage & unterminated strings
    EXPECT_FALSE(json::parse(R"({"a":1} trailing)", v, &err));
    EXPECT_FALSE(json::parse(R"({"a":"unterminated)", v, &err));
}

// ---------------------------------------------------------------------------
// 11. Battery HAL Failure Handling & Custom Thresholds
// ---------------------------------------------------------------------------
void testBatteryHalFailuresAndThresholds() {
    MockBatteryHal hal;
    LyraLogger     logger;
    LyraBattery    bat(hal, &logger);

    hal.init_ok = false;
    EXPECT_FALSE(bat.init());
    EXPECT_FALSE(bat.isInitialized());

    hal.init_ok = true;
    EXPECT_TRUE(bat.init());
    hal.read_ok = false;
    EXPECT_FALSE(bat.poll(1000));

    hal.read_ok = true;
    bat.setLowThresholdPct(20);
    bat.setCriticalThresholdPct(8);
    hal.next_sample = {19, false, 3650, true};
    EXPECT_TRUE(bat.poll(2000));
    EXPECT_TRUE(bat.state().low_battery);
    EXPECT_FALSE(bat.state().critical);

    hal.next_sample = {7, false, 3420, true};
    EXPECT_TRUE(bat.poll(3000));
    EXPECT_TRUE(bat.state().critical);
}

// ---------------------------------------------------------------------------
// 12. Power Dim-to-Active Recovery Without Sleep & Idle Seconds Tracking
// ---------------------------------------------------------------------------
void testPowerDimRecoveryAndIdleTracking() {
    MockDisplayHal display;
    MockSystemHal  sys;
    LyraPower      power(display, sys);

    power.init(10000);
    power.setSleepTimeoutSec(100);  // 80% = 80s

    EXPECT_EQ(power.idleSec(55000), static_cast<uint32_t>(45));
    power.tick(90000);  // 80s idle -> Dimmed (not Dormant)
    EXPECT_EQ(power.state(), PowerState::Dimmed);
    EXPECT_EQ(sys.light_sleep_count, 0);

    // Voice activity wakes from Dimmed back to Active without calling wakeFromSleep()
    power.onVoiceActivity(95000);
    EXPECT_EQ(power.state(), PowerState::Active);
    EXPECT_EQ(power.lastWakeReason(), WakeReason::Voice);
    EXPECT_EQ(power.idleSec(95000), static_cast<uint32_t>(0));
    EXPECT_EQ(display.getBrightness(), static_cast<uint8_t>(85));
    EXPECT_EQ(sys.light_sleep_count, 0);
}

// ---------------------------------------------------------------------------
// 13. PiP Card Pauses When Speech Resumes Mid-Countdown
// ---------------------------------------------------------------------------
void testPipCardPauseWhenSpeechResumesMidCountdown() {
    MockDisplayHal display;
    LyraUi         ui(display);
    ui.init();

    // Show card while silent -> 8s countdown begins at t=1000
    ui.showCard(CardType::Text, "Reminder", "Call Mom", "at 6:00 PM", 1000);
    ui.tick(6000);  // 5s elapsed, 3s remaining
    EXPECT_TRUE(ui.isCardVisible());
    EXPECT_EQ(ui.cardRemainingMs(6000), static_cast<uint64_t>(3000));

    // Lyra starts speaking again at t=6000 -> countdown pauses indefinitely
    ui.setSpeaking(true, 6000);
    ui.tick(26000);  // 20s later while still speaking
    EXPECT_TRUE(ui.isCardVisible());

    // Speech finishes at t=26000 -> fresh 8s post-speech countdown starts
    ui.setSpeaking(false, 26000);
    ui.tick(33999);
    EXPECT_TRUE(ui.isCardVisible());
    ui.tick(34000);
    EXPECT_FALSE(ui.isCardVisible());
}

// ---------------------------------------------------------------------------
// 14. End-to-End Wiring: Audio Viseme -> UI & Battery Change -> BLE/USB Relay
// ---------------------------------------------------------------------------
void testEndToEndAudioUiAndBatteryRelay() {
    TestHarness h;

    // Wire callbacks exactly as src/main.cpp does
    h.audio.setOnVisemeChanged([&](MouthViseme v, float) { h.ui.setMouthViseme(v); });
    h.battery.setOnTelemetryChanged([&](const BatteryState&) { h.proto.broadcastTelemetry(); });

    // Playing loud TTS audio frame updates Lyra Memoji viseme on display HAL
    auto loud = makeConstantTone(320, 22000);
    h.audio.playSpeakerFrame(loud.data(), loud.size());
    EXPECT_EQ(h.ui.mouthViseme(), MouthViseme::Wide);
    EXPECT_EQ(h.display_hal.last_frame.mouth_viseme, static_cast<uint8_t>(MouthViseme::Wide));

    // Battery percentage change automatically relays status JSON over BLE & USB
    h.ble_hal.sent_telemetry.clear();
    h.usb_hal.sent_lines.clear();
    h.battery_hal.next_sample = {82, true, 4050, true};
    h.sys_hal.now_ms          = 6000;
    EXPECT_TRUE(h.battery.poll(h.sys_hal.now_ms));

    EXPECT_EQ(h.ble_hal.sent_telemetry.size(), static_cast<size_t>(1));
    EXPECT_EQ(h.usb_hal.sent_lines.size(), static_cast<size_t>(1));
    json::Value relayed;
    EXPECT_TRUE(json::parse(h.ble_hal.sent_telemetry[0], relayed));
    int64_t pct = 0;
    bool    chg = false;
    EXPECT_TRUE(relayed.getInt("battery_pct", pct) && pct == 82);
    EXPECT_TRUE(relayed.getBool("charging", chg) && chg);
}

// ---------------------------------------------------------------------------
// 15. First-Boot Default Wi-Fi Seeding & Special-Char ('&') Password Round-Trip
// ---------------------------------------------------------------------------
void testSeedDefaultWifiAndAmpersandPasswordRoundTrip() {
    TestHarness h;

    const char* test_ssid = "Test Home WiFi";
    const char* test_pass = "MockPass&With&Ampersands_42!";

    // Null or empty SSID is safely ignored
    EXPECT_FALSE(seed_default_wifi(h.wifi, nullptr, test_pass, &h.logger));
    EXPECT_FALSE(seed_default_wifi(h.wifi, "", test_pass, &h.logger));
    EXPECT_EQ(h.wifi.count(), static_cast<size_t>(0));

    // First boot seeds the network into NVS
    EXPECT_TRUE(seed_default_wifi(h.wifi, test_ssid, test_pass, &h.logger));
    EXPECT_EQ(h.wifi.count(), static_cast<size_t>(1));

    // Verify NVS persistence round-trip preserves spaces in SSID and '&' in password verbatim
    LyraWifiStore reloaded(h.storage_hal, &h.logger);
    EXPECT_TRUE(reloaded.load());
    EXPECT_TRUE(reloaded.contains(test_ssid));
    std::string loaded_pw;
    EXPECT_TRUE(reloaded.getPasswordForStation(test_ssid, loaded_pw));
    EXPECT_EQ(loaded_pw, std::string(test_pass));

    // Subsequent boot does NOT overwrite a user-updated credential
    EXPECT_TRUE(reloaded.add(test_ssid, "UserCustom&NewPass"));
    EXPECT_FALSE(seed_default_wifi(reloaded, test_ssid, test_pass, &h.logger));
    EXPECT_TRUE(reloaded.getPasswordForStation(test_ssid, loaded_pw));
    EXPECT_EQ(loaded_pw, std::string("UserCustom&NewPass"));

    // JSON-lines protocol wifi_add / wifi_list round-trip with '&' in password and spaces in SSID
    std::string add_resp = h.proto.handleCommandLine(
        R"({"cmd":"wifi_add","ssid":"Guest Lounge WiFi","password":"Alpha&Beta&Gamma99"})",
        CommandSource::BleGatt);
    json::Value ack;
    bool        ok_val = false;
    EXPECT_TRUE(json::parse(add_resp, ack) && ack.getBool("ok", ok_val) && ok_val);

    std::string proto_pw;
    EXPECT_TRUE(h.wifi.getPasswordForStation("Guest Lounge WiFi", proto_pw));
    EXPECT_EQ(proto_pw, std::string("Alpha&Beta&Gamma99"));

    // Reload from NVS after protocol wifi_add and confirm '&' survives intact
    LyraWifiStore after_proto(h.storage_hal, &h.logger);
    EXPECT_TRUE(after_proto.load());
    EXPECT_TRUE(after_proto.getPasswordForStation("Guest Lounge WiFi", proto_pw));
    EXPECT_EQ(proto_pw, std::string("Alpha&Beta&Gamma99"));

    // wifi_list JSON includes SSIDs with spaces and NEVER leaks '&' passwords
    std::string list_resp = h.proto.handleCommandLine(R"({"cmd":"wifi_list"})", CommandSource::UsbSerial);
    EXPECT_TRUE(list_resp.find("Test Home WiFi") != std::string::npos);
    EXPECT_TRUE(list_resp.find("Guest Lounge WiFi") != std::string::npos);
    EXPECT_TRUE(list_resp.find("MockPass&With&Ampersands_42!") == std::string::npos);
    EXPECT_TRUE(list_resp.find("Alpha&Beta&Gamma99") == std::string::npos);

    // Logger ring buffer must also never contain raw passwords
    for (const auto& entry : h.logger.entries()) {
        EXPECT_TRUE(entry.message.find("MockPass&With&Ampersands_42!") == std::string::npos);
        EXPECT_TRUE(entry.message.find("Alpha&Beta&Gamma99") == std::string::npos);
    }
}

// ---------------------------------------------------------------------------
// 16. Multi-Network First-Boot Seeding (WPA + Open Networks, Idempotent)
// ---------------------------------------------------------------------------
void testSeedMultipleDefaultWifisWpaAndOpen() {
    TestHarness h;

    const DefaultWifiEntry defaults[] = {
        {"Mock Primary WiFi", "Pass&One1"},
        {"Mock_Server", "J&TestPass2"},
        {"Mock Family Home", "simplepass3"},
        {"Mock Friend WiFi", "P1st0lTest!"},
        {"Mock-Guest", ""},
        {"MockGuest", ""},
    };
    const size_t count = sizeof(defaults) / sizeof(defaults[0]);

    size_t added_first = seed_default_wifis(h.wifi, defaults, count, &h.logger);
    EXPECT_EQ(added_first, static_cast<size_t>(6));
    EXPECT_EQ(h.wifi.count(), static_cast<size_t>(6));

    // Re-running on subsequent boot adds 0 duplicates
    size_t added_second = seed_default_wifis(h.wifi, defaults, count, &h.logger);
    EXPECT_EQ(added_second, static_cast<size_t>(0));
    EXPECT_EQ(h.wifi.count(), static_cast<size_t>(6));

    // Verify open networks report has_password=false while WPA networks report has_password=true
    auto listed = h.wifi.list();
    EXPECT_EQ(listed.size(), static_cast<size_t>(6));
    EXPECT_TRUE(listed[0].has_password);
    EXPECT_TRUE(listed[3].has_password);
    EXPECT_FALSE(listed[4].has_password);
    EXPECT_FALSE(listed[5].has_password);

    // Reload from NVS and confirm open network password stays empty and special chars survive
    LyraWifiStore reloaded(h.storage_hal, &h.logger);
    EXPECT_TRUE(reloaded.load());
    EXPECT_EQ(reloaded.count(), static_cast<size_t>(6));
    std::string pw;
    EXPECT_TRUE(reloaded.getPasswordForStation("Mock Friend WiFi", pw));
    EXPECT_EQ(pw, std::string("P1st0lTest!"));
    EXPECT_TRUE(reloaded.getPasswordForStation("Mock-Guest", pw));
    EXPECT_TRUE(pw.empty());
}

// ---------------------------------------------------------------------------
// 17. Wi-Fi Store Rolls Back In-Memory State on NVS Persistence Failure
// ---------------------------------------------------------------------------
void testWifiStoreRollbackOnSaveFailure() {
    MockStorageHal storage;
    LyraLogger     logger;
    LyraWifiStore  store(storage, &logger);
    EXPECT_TRUE(store.load());
    EXPECT_TRUE(store.add("Home-5G", "InitialPass"));
    EXPECT_EQ(store.count(), static_cast<size_t>(1));

    storage.fail_writes = true;
    std::string err;

    // Failed insert leaves count and entries unchanged
    EXPECT_FALSE(store.add("Cafe-Guest", "latte", &err));
    EXPECT_EQ(store.count(), static_cast<size_t>(1));
    EXPECT_FALSE(store.contains("Cafe-Guest"));

    // Failed password update restores previous password
    EXPECT_FALSE(store.add("Home-5G", "NewPass", &err));
    std::string pw;
    EXPECT_TRUE(store.getPasswordForStation("Home-5G", pw));
    EXPECT_EQ(pw, std::string("InitialPass"));

    // Failed remove restores original entry
    EXPECT_FALSE(store.remove("Home-5G", &err));
    EXPECT_EQ(store.count(), static_cast<size_t>(1));
    EXPECT_TRUE(store.contains("Home-5G"));
    EXPECT_TRUE(store.getPasswordForStation("Home-5G", pw));
    EXPECT_EQ(pw, std::string("InitialPass"));

    // Once storage recovers, operations succeed and reload cleanly
    storage.fail_writes = false;
    EXPECT_TRUE(store.add("Cafe-Guest", "latte", &err));
    EXPECT_EQ(store.count(), static_cast<size_t>(2));
    LyraWifiStore reloaded(storage, &logger);
    EXPECT_TRUE(reloaded.load());
    EXPECT_EQ(reloaded.count(), static_cast<size_t>(2));
}

// ---------------------------------------------------------------------------
// 18. BLE Telemetry <=180B Newline Chunking & Cross-Client Mode Broadcast
// ---------------------------------------------------------------------------
void testBleTelemetryChunkingAndModeBroadcast() {
    TestHarness h;
    h.proto.attachTransports(&h.ble_hal, &h.usb_hal);

    // 1) Status JSON (~480B) framed with '\n' and split into <= 180B chunks
    std::string status_json = h.proto.buildStatusJson();
    EXPECT_TRUE(status_json.size() > 360);
    auto chunks = chunkBleTelemetryFrame(status_json, 180);
    EXPECT_TRUE(chunks.size() >= 3);

    std::string reassembled;
    for (const auto& c : chunks) {
        EXPECT_TRUE(!c.empty());
        EXPECT_TRUE(c.size() <= 180);
        reassembled += c;
    }
    EXPECT_EQ(reassembled.back(), '\n');
    EXPECT_EQ(reassembled.substr(0, reassembled.size() - 1), status_json);

    // 2) Already-terminated line does not gain a duplicate '\n'
    auto already_framed = chunkBleTelemetryFrame("{\"ok\":true}\n", 180);
    EXPECT_EQ(already_framed.size(), static_cast<size_t>(1));
    EXPECT_EQ(already_framed[0], std::string("{\"ok\":true}\n"));

    // 3) Switching mode + broadcastTelemetry() updates BOTH BLE and USB-C peers with valid JSON
    h.ble_hal.sent_telemetry.clear();
    h.usb_hal.sent_lines.clear();
    h.ui.setMode(BrainMode::Antigravity);
    h.proto.broadcastTelemetry();

    EXPECT_EQ(h.ble_hal.sent_telemetry.size(), static_cast<size_t>(1));
    EXPECT_EQ(h.usb_hal.sent_lines.size(), static_cast<size_t>(1));
    EXPECT_EQ(h.ble_hal.sent_telemetry[0], h.usb_hal.sent_lines[0]);

    json::Value st;
    std::string mode_str;
    EXPECT_TRUE(json::parse(h.ble_hal.sent_telemetry[0], st));
    EXPECT_TRUE(st.getString("active_mode", mode_str));
    EXPECT_EQ(mode_str, std::string("antigravity"));
}

// ---------------------------------------------------------------------------
// 19. 4-bit IMA-ADPCM Header Framing, Chunked Encoding & Sine-Wave SNR
// ---------------------------------------------------------------------------
void testImaAdpcmEncodeDecodeFidelity() {
    constexpr size_t kSampleRate = 16000;
    constexpr size_t kNumSamples = 1601;  // 100ms + 1 sample (even number of subsequent nibbles)
    std::vector<int16_t> orig(kNumSamples);
    // Smooth 440 Hz cosine with non-zero negative DC/initial value (-1234) so LE header is verified
    // without introducing an artificial step discontinuity at sample 0.
    constexpr int16_t kInitSample = -1234;
    for (size_t i = 0; i < kNumSamples; ++i) {
        double phase = 2.0 * 3.141592653589793 * 440.0 * static_cast<double>(i) / static_cast<double>(kSampleRate);
        orig[i] = static_cast<int16_t>(static_cast<double>(kInitSample) + std::sin(phase) * 14000.0);
    }

    std::vector<uint8_t> encoded(4 + (kNumSamples / 2) + 8, 0);
    ImaAdpcmStreamEncoder enc;
    enc.reset(encoded.data(), encoded.size());

    // Stream-encode in realistic 256-sample mic chunks
    size_t pos = 0;
    while (pos < kNumSamples) {
        size_t chunk = std::min<size_t>(256, kNumSamples - pos);
        size_t done  = enc.encodeChunk(orig.data() + pos, chunk);
        EXPECT_EQ(done, chunk);
        pos += done;
    }
    size_t total_bytes = enc.finish();
    EXPECT_EQ(enc.samplesEncoded(), kNumSamples);
    EXPECT_EQ(total_bytes, static_cast<size_t>(4 + (kNumSamples - 1) / 2));

    // Verify exact 4-byte header: int16_t LE init_predictor, init_index=0, reserved=0
    uint16_t hdr_pred = static_cast<uint16_t>(encoded[0]) | (static_cast<uint16_t>(encoded[1]) << 8);
    EXPECT_EQ(static_cast<int16_t>(hdr_pred), static_cast<int16_t>(-1234));
    EXPECT_EQ(encoded[2], static_cast<uint8_t>(0));
    EXPECT_EQ(encoded[3], static_cast<uint8_t>(0));

    // Decode & verify high SNR (> 24 dB for 4-bit IMA-ADPCM on 440 Hz sine @ 16 kHz)
    auto decoded = decodeImaAdpcm(encoded.data(), total_bytes);
    EXPECT_EQ(decoded.size(), kNumSamples);
    EXPECT_EQ(decoded[0], orig[0]);

    double sig_pow = 0.0;
    double err_pow = 0.0;
    for (size_t i = 0; i < kNumSamples; ++i) {
        double s = static_cast<double>(orig[i]);
        double e = s - static_cast<double>(decoded[i]);
        sig_pow += s * s;
        err_pow += e * e;
    }
    double snr_db = 10.0 * std::log10(sig_pow / (err_pow + 1e-9));
    EXPECT_TRUE(snr_db > 24.0);
}

void testUiModeAvailabilityAndRecovery() {
    MockDisplayHal display;
    LyraLogger     logger;
    LyraUi         ui(display, &logger);
    ui.init();

    // All modes default to available
    EXPECT_TRUE(ui.isModeAvailable(BrainMode::Gemma));
    EXPECT_TRUE(ui.isModeAvailable(BrainMode::Gemini));
    EXPECT_TRUE(ui.isModeAvailable(BrainMode::Antigravity));
    EXPECT_TRUE(ui.buildFrameSnapshot().mode_available);

    // PC / Tailscale offline grays out Local Gemma cleanly with reason tag
    ui.setMode(BrainMode::Gemma);
    ui.setModeAvailable(BrainMode::Gemma, false, "PC / TAILSCALE OFF");
    EXPECT_FALSE(ui.isModeAvailable(BrainMode::Gemma));
    auto snap = ui.buildFrameSnapshot();
    EXPECT_FALSE(snap.mode_available);
    EXPECT_EQ(snap.unavailable_label, std::string("PC / TAILSCALE OFF"));

    // Switching to Gemini still reflects Gemini's independent availability
    ui.setMode(BrainMode::Gemini);
    EXPECT_TRUE(ui.buildFrameSnapshot().mode_available);

    // Recovering Local Gemma clears unavailable reason and restores vibrant frame
    ui.setMode(BrainMode::Gemma);
    ui.setModeAvailable(BrainMode::Gemma, true);
    EXPECT_TRUE(ui.isModeAvailable(BrainMode::Gemma));
    EXPECT_TRUE(ui.buildFrameSnapshot().mode_available);
    EXPECT_EQ(ui.buildFrameSnapshot().unavailable_label, std::string(""));
}

// ---------------------------------------------------------------------------
// 21. Remote Shutdown Protocol Emits ACK Before Hardware Power-Off
// ---------------------------------------------------------------------------
void testProtocolShutdownAckBeforePowerOff() {
    TestHarness h;
    std::vector<std::string> call_order;

    h.sys_hal.on_shutdown_hook = [&](const std::string& reason) {
        call_order.push_back("hardware_shutdown:" + reason);
    };

    std::string ack_resp = h.proto.handleCommandLine(
        R"({"cmd":"shutdown","reason":"overnight_battery_save"})",
        CommandSource::BleGatt,
        [&](const std::string& resp) {
            call_order.push_back("ack_emitted");
            EXPECT_EQ(h.sys_hal.shutdown_count, 0);
            EXPECT_TRUE(resp.find("\"cmd\":\"shutdown\"") != std::string::npos);
        });

    EXPECT_EQ(h.sys_hal.shutdown_count, 1);
    EXPECT_EQ(h.sys_hal.last_shutdown_reason, std::string("overnight_battery_save"));
    EXPECT_EQ(call_order.size(), static_cast<size_t>(2));
    EXPECT_EQ(call_order[0], std::string("ack_emitted"));
    EXPECT_EQ(call_order[1], std::string("hardware_shutdown:overnight_battery_save"));

    json::Value ack;
    std::string cmd_val, reason_val;
    bool        ok_val = false;
    EXPECT_TRUE(json::parse(ack_resp, ack));
    EXPECT_TRUE(ack.getString("cmd", cmd_val) && cmd_val == "shutdown");
    EXPECT_TRUE(ack.getBool("ok", ok_val) && ok_val);
    EXPECT_TRUE(ack.getString("reason", reason_val) && reason_val == "overnight_battery_save");

    // Default reason when omitted
    h.proto.handleCommandLine(R"({"cmd":"shutdown"})", CommandSource::UsbSerial);
    EXPECT_EQ(h.sys_hal.shutdown_count, 2);
    EXPECT_EQ(h.sys_hal.last_shutdown_reason, std::string("user_requested"));

    // IBatteryHal::shutdownPower() hook works cleanly
    EXPECT_FALSE(h.battery_hal.shutdown_power);
    h.battery_hal.shutdownPower();
    EXPECT_TRUE(h.battery_hal.shutdown_power);
}

// ---------------------------------------------------------------------------
// 22. Independent Availability: Gemma & Antigravity Offline, Gemini Ready
// ---------------------------------------------------------------------------
void testIndependentAvailabilityGeminiReadyWhenPcOffline() {
    TestHarness h;
    h.ui.init();

    // Arch PC / Tailscale offline while Gemini Direct Cloud probe succeeds
    h.ui.setModeAvailable(BrainMode::Gemma, false, "PC / TAILSCALE OFF");
    h.ui.setModeAvailable(BrainMode::Antigravity, false, "PC / TAILSCALE OFF");
    h.ui.setModeAvailable(BrainMode::Gemini, true);

    EXPECT_FALSE(h.ui.isModeAvailable(BrainMode::Gemma));
    EXPECT_FALSE(h.ui.isModeAvailable(BrainMode::Antigravity));
    EXPECT_TRUE(h.ui.isModeAvailable(BrainMode::Gemini));
    EXPECT_EQ(h.ui.modeUnavailableReason(BrainMode::Gemma), std::string("PC / TAILSCALE OFF"));
    EXPECT_EQ(h.ui.modeUnavailableReason(BrainMode::Antigravity), std::string("PC / TAILSCALE OFF"));
    EXPECT_TRUE(h.ui.modeUnavailableReason(BrainMode::Gemini).empty());

    h.ui.setMode(BrainMode::Gemma);
    EXPECT_FALSE(h.ui.buildFrameSnapshot().mode_available);
    EXPECT_EQ(h.ui.buildFrameSnapshot().unavailable_label, std::string("PC / TAILSCALE OFF"));

    h.ui.setMode(BrainMode::Antigravity);
    EXPECT_FALSE(h.ui.buildFrameSnapshot().mode_available);
    EXPECT_EQ(h.ui.buildFrameSnapshot().unavailable_label, std::string("PC / TAILSCALE OFF"));

    h.ui.setMode(BrainMode::Gemini);
    EXPECT_TRUE(h.ui.buildFrameSnapshot().mode_available);
    EXPECT_TRUE(h.ui.buildFrameSnapshot().unavailable_label.empty());
}

// ---------------------------------------------------------------------------
// 23. PiP Card Kinds (weather/timer/fact) & get_status Active Card Telemetry
// ---------------------------------------------------------------------------
void testPipCardKindsAndStatusTelemetry() {
    TestHarness h;

    // Idle status reports card_active=false and card_kind="none"
    std::string idle_resp = h.proto.handleCommandLine(R"({"cmd":"get_status"})", CommandSource::UsbSerial);
    json::Value idle_json;
    bool        card_active = true;
    std::string card_kind;
    std::string card_title;
    std::string card_value;
    std::string card_sub;
    EXPECT_TRUE(json::parse(idle_resp, idle_json));
    EXPECT_TRUE(idle_json.getBool("card_active", card_active) && !card_active);
    EXPECT_TRUE(idle_json.getString("card_kind", card_kind) && card_kind == "none");

    // show_card with kind="timer", value, sub aliases
    std::string ack_timer = h.proto.handleCommandLine(
        R"({"cmd":"show_card","kind":"timer","title":"Timer Set","value":"2:00","sub":"tea"})",
        CommandSource::UsbSerial);
    json::Value ack_json;
    bool        ok = false;
    EXPECT_TRUE(json::parse(ack_timer, ack_json));
    EXPECT_TRUE(ack_json.getBool("ok", ok) && ok);

    std::string timer_status = h.proto.handleCommandLine(R"({"cmd":"get_status"})", CommandSource::UsbSerial);
    json::Value st_json;
    EXPECT_TRUE(json::parse(timer_status, st_json));
    EXPECT_TRUE(st_json.getBool("card_active", card_active) && card_active);
    EXPECT_TRUE(st_json.getString("card_kind", card_kind) && card_kind == "timer");
    EXPECT_TRUE(st_json.getString("card_title", card_title) && card_title == "Timer Set");
    EXPECT_TRUE(st_json.getString("card_value", card_value) && card_value == "2:00");
    EXPECT_TRUE(st_json.getString("card_subtitle", card_sub) && card_sub == "tea");
    EXPECT_EQ(h.ui.buildFrameSnapshot().card_type, std::string("timer"));

    // Weather and gemma/fact card kinds
    std::string ack_wx = h.proto.handleCommandLine(
        R"({"cmd":"show_card","kind":"weather","title":"Austin Weather","value":"58F - Clear","sub":"Low 43F - Light south breeze"})",
        CommandSource::UsbSerial);
    EXPECT_TRUE(json::parse(ack_wx, ack_json) && ack_json.getBool("ok", ok) && ok);
    EXPECT_EQ(h.ui.buildFrameSnapshot().card_type, std::string("weather"));

    std::string ack_gemma = h.proto.handleCommandLine(
        R"({"cmd":"show_card","kind":"gemma","title":"Local Gemma","value":"12 inches","sub":"1 foot = 12 inches"})",
        CommandSource::UsbSerial);
    EXPECT_TRUE(json::parse(ack_gemma, ack_json) && ack_json.getBool("ok", ok) && ok);
    EXPECT_EQ(h.ui.buildFrameSnapshot().card_type, std::string("fact"));

    std::string gemma_status = h.proto.handleCommandLine(R"({"cmd":"get_status"})", CommandSource::UsbSerial);
    EXPECT_TRUE(json::parse(gemma_status, st_json));
    EXPECT_TRUE(st_json.getString("card_kind", card_kind) && card_kind == "gemma");
    EXPECT_TRUE(st_json.getString("card_value", card_value) && card_value == "12 inches");

    // Invalid card kind still rejected
    std::string bad_ack = h.proto.handleCommandLine(
        R"({"cmd":"show_card","kind":"not_a_real_kind","title":"Bad"})",
        CommandSource::UsbSerial);
    EXPECT_TRUE(json::parse(bad_ack, ack_json) && ack_json.getBool("ok", ok) && !ok);

    // Dismissing card clears card_active in get_status
    h.proto.handleCommandLine(R"({"cmd":"dismiss_card"})", CommandSource::UsbSerial);
    std::string after_dismiss = h.proto.handleCommandLine(R"({"cmd":"get_status"})", CommandSource::UsbSerial);
    EXPECT_TRUE(json::parse(after_dismiss, st_json));
    EXPECT_TRUE(st_json.getBool("card_active", card_active) && !card_active);
    EXPECT_TRUE(st_json.getString("card_kind", card_kind) && card_kind == "none");
}

// ---------------------------------------------------------------------------
// 24. Native Hardware Timer: Live Tick, Mid-Timer Query, Sleep Inhibit, Expiry Chime & Post-Speech Timeout
// ---------------------------------------------------------------------------
void testNativeHardwareTimerLifecycleAndPostSpeechTimeout() {
    TestHarness h;
    int         expired_calls = 0;
    int         chime_calls   = 0;

    h.ui.setOnTimerActivityChanged([&](bool busy) {
        h.power.setSleepInhibited(busy, h.sys_hal.now_ms);
    });
    h.ui.setOnTimerExpired([&]() {
        ++expired_calls;
        h.power.wake(h.sys_hal.now_ms, WakeReason::AntigravityPush);
    });
    h.ui.setOnTimerChime([&]() { ++chime_calls; });

    // (a) Start 30s timer via protocol; verify live 1s ticks and NO premature 8s card timeout
    h.sys_hal.now_ms = 10000;
    std::string ack_start = h.proto.handleCommandLine(
        R"({"cmd":"start_timer","seconds":30,"label":"tea"})", CommandSource::UsbSerial);
    json::Value j;
    bool        ok = false;
    EXPECT_TRUE(json::parse(ack_start, j) && j.getBool("ok", ok) && ok);
    EXPECT_TRUE(h.ui.timerState().active);
    EXPECT_FALSE(h.ui.timerState().ringing);
    EXPECT_EQ(h.ui.timerState().remaining_sec, static_cast<uint32_t>(30));
    EXPECT_TRUE(h.ui.isCardVisible());
    EXPECT_EQ(h.ui.currentCard().headline, std::string("0:30"));

    // Advance 12s (> default 8s card_timeout_sec): active timer card MUST stay visible and tick to 0:18!
    for (uint64_t dt = 1000; dt <= 12000; dt += 1000) {
        h.sys_hal.now_ms = 10000 + dt;
        h.ui.tick(h.sys_hal.now_ms);
    }
    EXPECT_TRUE(h.ui.isCardVisible());
    EXPECT_EQ(h.ui.timerState().remaining_sec, static_cast<uint32_t>(18));
    EXPECT_EQ(h.ui.currentCard().headline, std::string("0:18"));

    // (b) Ask another question mid-timer (e.g. Local Gemma fact): fact card displays for 8s after speech,
    //     then auto-dismisses back to Lyra avatar while timer keeps ticking in the background!
    h.sys_hal.now_ms = 22000;
    h.ui.setSpeaking(true, h.sys_hal.now_ms);
    h.ui.showCard(CardType::Fact, "Local Gemma", "Root veggie", "A potato is a tuber", h.sys_hal.now_ms, "fact");
    // Simulate 5 seconds of TTS playback (card timeout must NOT tick during speech!)
    h.sys_hal.now_ms = 27000;
    h.ui.tick(h.sys_hal.now_ms);
    h.ui.setSpeaking(false, h.sys_hal.now_ms);
    h.ui.refreshCardTimeout(h.sys_hal.now_ms);
    EXPECT_TRUE(h.ui.isCardVisible());
    EXPECT_EQ(h.ui.currentCard().title, std::string("Local Gemma"));
    EXPECT_EQ(h.ui.timerState().remaining_sec, static_cast<uint32_t>(13));  // Kept ticking during speech!

    // 7s after speech finished -> fact card MUST still be visible (full 8s post-speech window!)
    h.sys_hal.now_ms = 34000;
    h.ui.tick(h.sys_hal.now_ms);
    EXPECT_TRUE(h.ui.isCardVisible());
    EXPECT_EQ(h.ui.currentCard().title, std::string("Local Gemma"));
    EXPECT_EQ(h.ui.timerState().remaining_sec, static_cast<uint32_t>(6));

    // 8s after speech finished -> fact card dismisses cleanly to avatar, timer still running in bg!
    h.sys_hal.now_ms = 35000;
    h.ui.tick(h.sys_hal.now_ms);
    EXPECT_FALSE(h.ui.isCardVisible());
    EXPECT_TRUE(h.ui.timerState().active);
    EXPECT_EQ(h.ui.timerState().remaining_sec, static_cast<uint32_t>(5));
    auto bg_snap = h.ui.buildFrameSnapshot();
    EXPECT_TRUE(bg_snap.timer_active);
    EXPECT_EQ(bg_snap.timer_remaining_sec, static_cast<uint32_t>(5));

    // (c) Sleep inhibit prevents dormant sleep even well past sleep_timeout_sec while timer is active
    h.power.setSleepTimeoutSec(15);
    h.power.tick(h.sys_hal.now_ms);
    EXPECT_FALSE(h.power.isSleeping());
    EXPECT_FALSE(h.power.isDimmed());

    // (d) Timer hits 0:00 at t=40000 -> wakes, shows Timer Done! 0:00, rings 3 chimes spaced 2.5s
    h.sys_hal.now_ms = 40000;
    h.ui.tick(h.sys_hal.now_ms);
    EXPECT_TRUE(h.ui.timerState().ringing);
    EXPECT_EQ(expired_calls, 1);
    EXPECT_EQ(chime_calls, 1);
    EXPECT_TRUE(h.ui.isCardVisible());
    EXPECT_EQ(h.ui.currentCard().title, std::string("Timer Done!"));
    EXPECT_EQ(h.ui.currentCard().headline, std::string("0:00"));

    // Verify get_status reports timer_active, timer_ringing, timer_remaining_sec, timer_label
    std::string st_ring = h.proto.handleCommandLine(R"({"cmd":"get_status"})", CommandSource::UsbSerial);
    json::Value stj;
    bool        t_act = false, t_ring = false;
    int64_t     t_rem = -1;
    std::string t_lbl;
    EXPECT_TRUE(json::parse(st_ring, stj));
    EXPECT_TRUE(stj.getBool("timer_active", t_act) && t_act);
    EXPECT_TRUE(stj.getBool("timer_ringing", t_ring) && t_ring);
    EXPECT_TRUE(stj.getInt("timer_remaining_sec", t_rem) && t_rem == 0);
    EXPECT_TRUE(stj.getString("timer_label", t_lbl) && t_lbl == "tea");

    // Second chime at +2.5s
    h.sys_hal.now_ms = 42500;
    h.ui.tick(h.sys_hal.now_ms);
    EXPECT_EQ(chime_calls, 2);

    // Tap screen immediately silences ringing & clears timer + releases sleep inhibit
    EXPECT_TRUE(h.ui.onScreenTap());
    EXPECT_FALSE(h.ui.timerState().active);
    EXPECT_FALSE(h.ui.timerState().ringing);
    EXPECT_FALSE(h.ui.isCardVisible());
    EXPECT_FALSE(h.power.isSleepInhibited());

    // (e) cancel_timer clears an active timer cleanly via protocol
    h.sys_hal.now_ms = 50000;
    h.proto.handleCommandLine(R"({"cmd":"start_timer","seconds":45,"label":"pasta"})", CommandSource::BleGatt);
    EXPECT_TRUE(h.ui.timerState().active);
    std::string ack_cancel = h.proto.handleCommandLine(R"({"cmd":"cancel_timer"})", CommandSource::BleGatt);
    EXPECT_TRUE(json::parse(ack_cancel, j) && j.getBool("ok", ok) && ok);
    EXPECT_FALSE(h.ui.timerState().active);
    EXPECT_FALSE(h.ui.isCardVisible());
    EXPECT_FALSE(h.power.isSleepInhibited());
}

// ---------------------------------------------------------------------------
// 25. Framed BLE Audio Pack/Unpack, Selective-Repeat ACK, Stale ID & relay_needed
// ---------------------------------------------------------------------------
void testFramedBleAudioSelectiveRepeatAndRelayNeeded() {
    // 1. 6-byte LE header pack & unpack round-trip + chunk calculation
    EXPECT_EQ(computeBleChunkCount(0, 440), static_cast<uint16_t>(0));
    EXPECT_EQ(computeBleChunkCount(440, 440), static_cast<uint16_t>(1));
    EXPECT_EQ(computeBleChunkCount(441, 440), static_cast<uint16_t>(2));
    EXPECT_EQ(computeBleChunkCount(24000, 440), static_cast<uint16_t>(55));

    const uint8_t sample_payload[] = {0x11, 0x22, 0x33, 0x44, 0x55};
    std::vector<uint8_t> frame;
    EXPECT_TRUE(packBleAudioFrame(0x1234, 0x002A, sample_payload, sizeof(sample_payload), frame));
    EXPECT_EQ(frame.size(), static_cast<size_t>(kBleAudioHeaderBytes + sizeof(sample_payload)));
    // Verify exact little-endian wire layout: [req_lo, req_hi, seq_lo, seq_hi, len_lo, len_hi]
    EXPECT_EQ(frame[0], static_cast<uint8_t>(0x34));
    EXPECT_EQ(frame[1], static_cast<uint8_t>(0x12));
    EXPECT_EQ(frame[2], static_cast<uint8_t>(0x2A));
    EXPECT_EQ(frame[3], static_cast<uint8_t>(0x00));
    EXPECT_EQ(frame[4], static_cast<uint8_t>(0x05));
    EXPECT_EQ(frame[5], static_cast<uint8_t>(0x00));

    BleAudioFrameHeader hdr{};
    const uint8_t*      payload_ptr = nullptr;
    EXPECT_TRUE(unpackBleAudioFrame(frame.data(), frame.size(), hdr, payload_ptr));
    EXPECT_EQ(hdr.req_id, static_cast<uint16_t>(0x1234));
    EXPECT_EQ(hdr.seq, static_cast<uint16_t>(0x002A));
    EXPECT_EQ(hdr.payload_len, static_cast<uint16_t>(5));
    EXPECT_TRUE(payload_ptr != nullptr && payload_ptr[0] == 0x11 && payload_ptr[4] == 0x55);

    // Truncated / length-mismatched frame must fail unpack
    EXPECT_FALSE(unpackBleAudioFrame(frame.data(), frame.size() - 1, hdr, payload_ptr));
    EXPECT_FALSE(unpackBleAudioFrame(frame.data(), 4, hdr, payload_ptr));

    // 2. Selective-repeat audio_ack & voice_ack parsing
    BleAudioAck audio_ack;
    EXPECT_TRUE(parseBleAudioAckJson(
        R"({"cmd":"audio_ack","id":7,"next_seq":4,"missing":[4,5]})", audio_ack));
    EXPECT_TRUE(audio_ack.valid);
    EXPECT_EQ(audio_ack.req_id, static_cast<uint32_t>(7));
    EXPECT_EQ(audio_ack.next_seq, static_cast<uint16_t>(4));
    EXPECT_EQ(audio_ack.missing.size(), static_cast<size_t>(2));
    EXPECT_EQ(audio_ack.missing[0], static_cast<uint16_t>(4));
    EXPECT_EQ(audio_ack.missing[1], static_cast<uint16_t>(5));

    BleAudioAck clean_ack;
    EXPECT_TRUE(parseBleAudioAckJson(
        R"({"cmd":"audio_ack","id":7,"next_seq":6,"missing":[]})", clean_ack));
    EXPECT_EQ(clean_ack.next_seq, static_cast<uint16_t>(6));
    EXPECT_TRUE(clean_ack.missing.empty());

    BleVoiceAck vack;
    EXPECT_TRUE(parseBleVoiceAckJson(R"({"cmd":"voice_ack","id":7,"stage":"ready"})", vack));
    EXPECT_EQ(vack.req_id, static_cast<uint32_t>(7));
    EXPECT_EQ(vack.stage, std::string("ready"));

    // 3. Stale req_id rejection
    EXPECT_FALSE(isStaleBleReplyId(7, 7, true));
    EXPECT_TRUE(isStaleBleReplyId(6, 7, true));
    EXPECT_TRUE(isStaleBleReplyId(0, 7, true));
    EXPECT_TRUE(isStaleBleReplyId(7, 7, false));

    // 4. get_status emits relay_needed=false on Wi-Fi+bridge, true when Wi-Fi off OR bridge off
    TestHarness h;
    json::Value st;
    bool        rn = true;
    h.sys_hal.wifi_connected = true;
    h.sys_hal.relay_needed   = false;
    EXPECT_TRUE(json::parse(h.proto.handleCommandLine(R"({"cmd":"get_status"})", CommandSource::BleGatt), st));
    EXPECT_TRUE(st.getBool("relay_needed", rn) && !rn);

    // Wi-Fi drops -> relay_needed becomes true automatically!
    h.sys_hal.wifi_connected = false;
    EXPECT_TRUE(json::parse(h.proto.handleCommandLine(R"({"cmd":"get_status"})", CommandSource::BleGatt), st));
    EXPECT_TRUE(st.getBool("relay_needed", rn) && rn);

    // Wi-Fi back, but bridge unreachable -> relay_needed stays true!
    h.sys_hal.wifi_connected = true;
    h.sys_hal.relay_needed   = true;
    EXPECT_TRUE(json::parse(h.proto.handleCommandLine(R"({"cmd":"get_status"})", CommandSource::BleGatt), st));
    EXPECT_TRUE(st.getBool("relay_needed", rn) && rn);
}

// ---------------------------------------------------------------------------
// 26. Interactive Timer Touch Controls: HIDE, CANCEL, Tap-to-Reopen Pill & Silence
// ---------------------------------------------------------------------------
void testInteractiveTimerTouchHideCancelAndReopenPill() {
    TestHarness h;
    h.ui.setMode(BrainMode::Gemma);
    h.sys_hal.now_ms = 2000;

    // Start 45s timer -> full Timer PiP card visible
    h.ui.startTimer(45, "tea", h.sys_hal.now_ms, /*show_card=*/true);
    EXPECT_TRUE(h.ui.timerState().active);
    EXPECT_TRUE(h.ui.isCardVisible());
    EXPECT_EQ(h.ui.currentCard().type, CardType::Timer);

    // (a) Tap HIDE button (left lower pill x=160, y=350): hides card, keeps timer ticking in bg!
    EXPECT_EQ(h.ui.handleTouchTap(160, 350, 3000), TouchAction::CardDismissed);
    EXPECT_FALSE(h.ui.isCardVisible());
    EXPECT_TRUE(h.ui.timerState().active);
    EXPECT_EQ(h.ui.mode(), BrainMode::Gemma);

    // Tick 5s in background -> remaining drops 45 -> 40
    h.ui.tick(7000);
    EXPECT_EQ(h.ui.timerState().remaining_sec, static_cast<uint32_t>(40));

    // (d) Tap bottom Mode Pill (x=233, y=382): cycles mode, preserves bg timer!
    EXPECT_EQ(h.ui.handleTouchTap(233, 382, 7500), TouchAction::ModeCycled);
    EXPECT_EQ(h.ui.mode(), BrainMode::Gemini);
    EXPECT_FALSE(h.ui.isCardVisible());
    EXPECT_TRUE(h.ui.timerState().active);

    // (b) Tap the avatar TIMER pill (x=233, y=340): reopens full Timer card WITHOUT cycling mode!
    EXPECT_EQ(h.ui.handleTouchTap(233, 340, 8000), TouchAction::TimerReopened);
    EXPECT_EQ(h.ui.mode(), BrainMode::Gemini);
    EXPECT_TRUE(h.ui.isCardVisible());
    EXPECT_EQ(h.ui.currentCard().type, CardType::Timer);
    EXPECT_EQ(h.ui.currentCard().headline, std::string("0:40"));

    // (c) Tap CANCEL button (right lower pill x=306, y=350): stops timer & dismisses card cleanly!
    EXPECT_EQ(h.ui.handleTouchTap(306, 350, 8500), TouchAction::TimerCanceled);
    EXPECT_FALSE(h.ui.timerState().active);
    EXPECT_FALSE(h.ui.timerState().ringing);
    EXPECT_FALSE(h.ui.isCardVisible());

    // (e) Start short 2s timer -> let expire to ringing -> tap anywhere (even edge x=40, y=40) silences alarm!
    h.ui.startTimer(2, "eggs", 10000, /*show_card=*/true);
    h.ui.tick(12000);
    EXPECT_TRUE(h.ui.timerState().ringing);
    EXPECT_EQ(h.ui.currentCard().title, std::string("Timer Done!"));
    EXPECT_EQ(h.ui.handleTouchTap(40, 40, 12500), TouchAction::AlarmSilenced);
    EXPECT_FALSE(h.ui.timerState().ringing);
    EXPECT_FALSE(h.ui.timerState().active);
    EXPECT_FALSE(h.ui.isCardVisible());
}

// ---------------------------------------------------------------------------
// 27. Buttonless Touchscreen Voice Controls: Avatar/Mic Start, SEND/CANCEL, Mode Pill & Status
// ---------------------------------------------------------------------------
void testButtonlessTouchscreenVoiceControls() {
    TestHarness h;
    h.ui.setMode(BrainMode::Gemma);
    h.sys_hal.now_ms = 5000;

    // 1. Stray outer bezel tap -> TouchAction::None (no mode switch, no voice start)
    EXPECT_EQ(h.ui.handleTouchTap(40, 40, 5000), TouchAction::None);
    EXPECT_EQ(h.ui.handleTouchTap(233, 60, 5000), TouchAction::None);
    EXPECT_EQ(h.ui.mode(), BrainMode::Gemma);

    // 2. Bottom Mode Pill tap -> cycles Gemma -> Gemini -> Antigravity -> Gemma
    EXPECT_EQ(h.ui.handleTouchTap(233, 382, 5100), TouchAction::ModeCycled);
    EXPECT_EQ(h.ui.mode(), BrainMode::Gemini);
    EXPECT_EQ(h.ui.handleTouchTap(140, 375, 5200), TouchAction::ModeCycled);
    EXPECT_EQ(h.ui.mode(), BrainMode::Antigravity);
    EXPECT_EQ(h.ui.handleTouchTap(330, 380, 5300), TouchAction::ModeCycled);
    EXPECT_EQ(h.ui.mode(), BrainMode::Gemma);

    // 3. Avatar center & floating Mic Badge tap -> VoiceStartRequested
    EXPECT_EQ(h.ui.handleTouchTap(233, 226, 5400), TouchAction::VoiceStartRequested);
    EXPECT_EQ(h.ui.handleTouchTap(306, 294, 5450), TouchAction::VoiceStartRequested);

    // 4. Enter Listening state -> verify snapshot + get_status JSON "listening": true
    h.ui.setListening(true, 0, 25, 5500);
    EXPECT_TRUE(h.ui.isListening());
    auto snap = h.ui.buildFrameSnapshot();
    EXPECT_TRUE(snap.listening);
    EXPECT_EQ(snap.listening_elapsed_sec, static_cast<uint32_t>(0));
    EXPECT_EQ(snap.listening_level_pct, static_cast<uint8_t>(25));

    h.ui.updateListeningProgress(7, 82);
    snap = h.ui.buildFrameSnapshot();
    EXPECT_EQ(snap.listening_elapsed_sec, static_cast<uint32_t>(7));
    EXPECT_EQ(snap.listening_level_pct, static_cast<uint8_t>(82));

    json::Value st;
    bool        is_listening = false;
    EXPECT_TRUE(json::parse(h.proto.handleCommandLine(R"({"cmd":"get_status"})", CommandSource::UsbSerial), st));
    EXPECT_TRUE(st.getBool("listening", is_listening) && is_listening);

    // 5. While listening: right SEND button & upper card -> VoiceSendRequested; left CANCEL -> VoiceCancelRequested
    EXPECT_EQ(h.ui.handleTouchTap(306, 350, 6000), TouchAction::VoiceSendRequested);
    EXPECT_EQ(h.ui.handleTouchTap(233, 190, 6050), TouchAction::VoiceSendRequested);
    EXPECT_EQ(h.ui.handleTouchTap(160, 350, 6100), TouchAction::VoiceCancelRequested);

    // Exit listening -> get_status JSON "listening": false
    h.ui.setListening(false, 0, 0, 6200);
    EXPECT_FALSE(h.ui.isListening());
    EXPECT_TRUE(json::parse(h.proto.handleCommandLine(R"({"cmd":"get_status"})", CommandSource::UsbSerial), st));
    EXPECT_TRUE(st.getBool("listening", is_listening) && !is_listening);

    // 6. With active background timer: TIMER pill reopens, Avatar still starts voice, Mode Pill still cycles!
    h.ui.startTimer(60, "tea", 7000, /*show_card=*/false);
    EXPECT_EQ(h.ui.handleTouchTap(233, 220, 7100), TouchAction::VoiceStartRequested);
    EXPECT_EQ(h.ui.handleTouchTap(233, 382, 7200), TouchAction::ModeCycled);
    EXPECT_EQ(h.ui.mode(), BrainMode::Gemini);
    EXPECT_EQ(h.ui.handleTouchTap(233, 336, 7300), TouchAction::TimerReopened);
    EXPECT_TRUE(h.ui.isCardVisible());
    EXPECT_EQ(h.ui.currentCard().type, CardType::Timer);
}

}  // namespace

int main() {
    std::cout << "Running Lyra Charm ESP32-S3 Firmware Native C++17 Test Suite\n";
    std::cout << "============================================================\n";

    runTest("config_theme_and_asset_descriptors_parity", testConfigAndAssetsParity);
    runTest("logger_ring_buffer_levels_and_formatting", testLoggerRingBufferAndFiltering);
    runTest("battery_axp2101_telemetry_and_low_warning", testBatteryTelemetryAndLowWarning);
    runTest("power_auto_sleep_dim_dormant_and_wake_sources", testAutoSleepAndWakeSources);
    runTest("wifi_store_crud_validation_redaction_and_nvs", testWifiStoreCrudValidationAndRedaction);
    runTest("audio_es7210_es8311_ptt_aec_and_5_visemes", testAudioPttAndLipSyncVisemes);
    runTest("ui_3_modes_aura_colors_fonts_and_pip_countdown", testUiModesAndPipVisualCards);
    runTest("protocol_json_lines_commands_and_schema_parity", testProtocolStatusAndCommands);
    runTest("protocol_remote_reboot_order_and_telemetry_push", testRemoteRebootAndTelemetryBroadcast);
    runTest("json_parser_escapes_arrays_and_edge_cases", testJsonParserEdgeCases);
    runTest("battery_hal_failures_and_custom_thresholds", testBatteryHalFailuresAndThresholds);
    runTest("power_dim_recovery_and_idle_tracking", testPowerDimRecoveryAndIdleTracking);
    runTest("ui_pip_card_pause_when_speech_resumes_mid_countdown", testPipCardPauseWhenSpeechResumesMidCountdown);
    runTest("end_to_end_audio_viseme_to_ui_and_battery_relay", testEndToEndAudioUiAndBatteryRelay);
    runTest("seed_default_wifi_and_ampersand_password_round_trip", testSeedDefaultWifiAndAmpersandPasswordRoundTrip);
    runTest("seed_multiple_default_wifis_wpa_and_open_networks", testSeedMultipleDefaultWifisWpaAndOpen);
    runTest("wifi_store_rollback_on_save_failure", testWifiStoreRollbackOnSaveFailure);
    runTest("ble_telemetry_chunking_and_mode_broadcast", testBleTelemetryChunkingAndModeBroadcast);
    runTest("ima_adpcm_encode_decode_fidelity", testImaAdpcmEncodeDecodeFidelity);
    runTest("ui_mode_availability_and_recovery", testUiModeAvailabilityAndRecovery);
    runTest("protocol_shutdown_ack_before_poweroff", testProtocolShutdownAckBeforePowerOff);
    runTest("ui_pc_offline_keeps_gemini_available", testIndependentAvailabilityGeminiReadyWhenPcOffline);
    runTest("pip_card_kinds_and_status_telemetry", testPipCardKindsAndStatusTelemetry);
    runTest("native_hardware_timer_lifecycle_and_post_speech_timeout", testNativeHardwareTimerLifecycleAndPostSpeechTimeout);
    runTest("framed_ble_audio_selective_repeat_and_relay_needed", testFramedBleAudioSelectiveRepeatAndRelayNeeded);
    runTest("interactive_timer_touch_hide_cancel_and_reopen_pill", testInteractiveTimerTouchHideCancelAndReopenPill);
    runTest("buttonless_touchscreen_voice_controls", testButtonlessTouchscreenVoiceControls);

    std::cout << "============================================================\n";
    std::cout << "Summary: " << g_tests_passed << "/" << g_tests_run << " passed, "
              << g_tests_failed << " failed.\n";

    return (g_tests_failed == 0) ? 0 : 1;
}
