#pragma once

#include <cstdint>
#include <functional>

#include "lyra_config.hpp"
#include "lyra_hal.hpp"
#include "lyra_logger.hpp"

namespace lyra {

enum class PowerState : uint8_t {
    Active  = 0,
    Dimmed  = 1,
    Dormant = 2
};

enum class WakeReason : uint8_t {
    None            = 0,
    ButtonPwr       = 1,
    ButtonBoot      = 2,
    ImuMotion       = 3,
    BleCommand      = 4,
    UsbCommand      = 5,
    AntigravityPush = 6,
    Touch           = 7,
    Voice           = 8
};

const char* powerStateToString(PowerState state);
const char* wakeReasonToString(WakeReason reason);

class LyraPower {
public:
    using StateChangeCallback = std::function<void(PowerState, WakeReason)>;

    LyraPower(IDisplayHal& display, ISystemHal& sys, LyraLogger* logger = nullptr);

    void init(uint64_t now_ms);
    void tick(uint64_t now_ms);

    // Timeout & brightness controls
    void     setSleepTimeoutSec(uint32_t sec);
    uint32_t sleepTimeoutSec() const { return sleep_timeout_sec_; }

    void    setActiveBrightnessPct(uint8_t pct);
    uint8_t activeBrightnessPct() const { return active_brightness_pct_; }
    uint8_t dimmedBrightnessPct() const;

    // Activity & wake/sleep transitions
    void recordActivity(uint64_t now_ms, WakeReason source = WakeReason::Touch);
    void wake(uint64_t now_ms, WakeReason reason);
    void sleepNow(uint64_t now_ms);
    void setSleepInhibited(bool inhibited, uint64_t now_ms = 0);
    bool isSleepInhibited() const { return sleep_inhibited_; }

    // Hardware & push event helpers
    void onButtonPress(bool is_boot_button, uint64_t now_ms);
    bool onImuMotion(float accel_delta_g, uint64_t now_ms);
    void onAntigravityPush(uint64_t now_ms);
    void onVoiceActivity(uint64_t now_ms);

    // Introspection
    PowerState state() const { return state_; }
    bool       isSleeping() const { return state_ == PowerState::Dormant; }
    bool       isDimmed() const { return state_ == PowerState::Dimmed; }
    WakeReason lastWakeReason() const { return last_wake_reason_; }
    uint32_t   idleSec(uint64_t now_ms) const;

    void setOnStateChanged(StateChangeCallback cb) { on_state_changed_ = std::move(cb); }

private:
    void transitionTo(PowerState next, WakeReason reason);

    IDisplayHal&        display_;
    ISystemHal&         sys_;
    LyraLogger*         logger_                = nullptr;
    PowerState          state_                 = PowerState::Active;
    WakeReason          last_wake_reason_      = WakeReason::None;
    uint32_t            sleep_timeout_sec_     = config::DEFAULT_SLEEP_TIMEOUT_SEC;
    uint8_t             active_brightness_pct_ = config::DEFAULT_BRIGHTNESS_PCT;
    uint64_t            last_activity_ms_      = 0;
    bool                sleep_inhibited_       = false;
    StateChangeCallback on_state_changed_;
};

}  // namespace lyra
