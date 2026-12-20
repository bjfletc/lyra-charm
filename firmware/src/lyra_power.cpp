#include "lyra_power.hpp"

#include <algorithm>
#include <string>

namespace lyra {

const char* powerStateToString(PowerState state) {
    switch (state) {
        case PowerState::Active:  return "active";
        case PowerState::Dimmed:  return "dimmed";
        case PowerState::Dormant: return "dormant";
    }
    return "active";
}

const char* wakeReasonToString(WakeReason reason) {
    switch (reason) {
        case WakeReason::None:            return "none";
        case WakeReason::ButtonPwr:       return "button_pwr";
        case WakeReason::ButtonBoot:      return "button_boot";
        case WakeReason::ImuMotion:       return "imu_motion";
        case WakeReason::BleCommand:      return "ble_command";
        case WakeReason::UsbCommand:      return "usb_command";
        case WakeReason::AntigravityPush: return "antigravity_push";
        case WakeReason::Touch:           return "touch";
        case WakeReason::Voice:           return "voice";
    }
    return "none";
}

LyraPower::LyraPower(IDisplayHal& display, ISystemHal& sys, LyraLogger* logger)
    : display_(display), sys_(sys), logger_(logger) {}

void LyraPower::init(uint64_t now_ms) {
    last_activity_ms_ = now_ms;
    state_            = PowerState::Active;
    display_.setDisplayPower(true);
    display_.setBrightness(active_brightness_pct_);
    if (logger_ != nullptr) {
        logger_->info("POWER",
                      "Power manager ready (auto-sleep=" + std::to_string(sleep_timeout_sec_) + "s)");
    }
}

void LyraPower::setSleepTimeoutSec(uint32_t sec) {
    sleep_timeout_sec_ = std::max(config::MIN_SLEEP_TIMEOUT_SEC,
                                  std::min(config::MAX_SLEEP_TIMEOUT_SEC, sec));
    if (logger_ != nullptr) {
        logger_->info("POWER", "Auto-sleep timeout set to " + std::to_string(sleep_timeout_sec_) + "s");
    }
}

void LyraPower::setActiveBrightnessPct(uint8_t pct) {
    active_brightness_pct_ = std::max(config::MIN_BRIGHTNESS_PCT,
                                      std::min(config::MAX_BRIGHTNESS_PCT, pct));
    if (state_ == PowerState::Active) {
        display_.setBrightness(active_brightness_pct_);
    } else if (state_ == PowerState::Dimmed) {
        display_.setBrightness(dimmedBrightnessPct());
    }
}

uint8_t LyraPower::dimmedBrightnessPct() const {
    uint8_t dimmed = static_cast<uint8_t>(active_brightness_pct_ / 4);
    return std::max<uint8_t>(config::MIN_BRIGHTNESS_PCT, std::min<uint8_t>(dimmed, active_brightness_pct_));
}

uint32_t LyraPower::idleSec(uint64_t now_ms) const {
    if (now_ms <= last_activity_ms_) {
        return 0;
    }
    return static_cast<uint32_t>((now_ms - last_activity_ms_) / 1000ULL);
}

void LyraPower::setSleepInhibited(bool inhibited, uint64_t now_ms) {
    if (sleep_inhibited_ == inhibited) {
        return;
    }
    sleep_inhibited_ = inhibited;
    if (!inhibited && now_ms > 0) {
        last_activity_ms_ = now_ms;
    } else if (inhibited && now_ms > 0 && state_ != PowerState::Active) {
        wake(now_ms, WakeReason::AntigravityPush);
    }
}

void LyraPower::tick(uint64_t now_ms) {
    if (sleep_inhibited_) {
        return;
    }
    if (state_ == PowerState::Dormant) {
        return;
    }
    if (now_ms <= last_activity_ms_) {
        return;
    }

    uint64_t idle_ms    = now_ms - last_activity_ms_;
    uint64_t timeout_ms = static_cast<uint64_t>(sleep_timeout_sec_) * 1000ULL;
    uint64_t dim_ms     = (timeout_ms * config::DIM_THRESHOLD_PCT) / 100ULL;

    if (idle_ms >= timeout_ms) {
        display_.setBrightness(0);
        display_.setDisplayPower(false);
        transitionTo(PowerState::Dormant, WakeReason::None);
        sys_.enterLightSleep();
    } else if (idle_ms >= dim_ms && state_ == PowerState::Active) {
        display_.setBrightness(dimmedBrightnessPct());
        transitionTo(PowerState::Dimmed, WakeReason::None);
    }
}

void LyraPower::recordActivity(uint64_t now_ms, WakeReason source) {
    last_activity_ms_ = now_ms;
    if (state_ != PowerState::Active) {
        wake(now_ms, source);
    }
}

void LyraPower::wake(uint64_t now_ms, WakeReason reason) {
    last_activity_ms_ = now_ms;
    last_wake_reason_ = reason;
    bool was_dormant  = (state_ == PowerState::Dormant);
    bool was_inactive = (state_ != PowerState::Active);

    if (was_dormant) {
        sys_.wakeFromSleep();
    }
    display_.setDisplayPower(true);
    display_.setBrightness(active_brightness_pct_);

    if (was_inactive) {
        transitionTo(PowerState::Active, reason);
    }
}

void LyraPower::sleepNow(uint64_t now_ms) {
    // Push last_activity_ms_ back if needed so idle reflects dormancy cleanly
    if (now_ms < last_activity_ms_) {
        last_activity_ms_ = now_ms;
    }
    if (state_ == PowerState::Dormant) {
        return;
    }
    display_.setBrightness(0);
    display_.setDisplayPower(false);
    transitionTo(PowerState::Dormant, WakeReason::None);
    sys_.enterLightSleep();
}

void LyraPower::onButtonPress(bool is_boot_button, uint64_t now_ms) {
    WakeReason reason = is_boot_button ? WakeReason::ButtonBoot : WakeReason::ButtonPwr;
    recordActivity(now_ms, reason);
}

bool LyraPower::onImuMotion(float accel_delta_g, uint64_t now_ms) {
    if (accel_delta_g < config::hw::IMU_WAKE_THRESHOLD_G) {
        return false;
    }
    recordActivity(now_ms, WakeReason::ImuMotion);
    return true;
}

void LyraPower::onAntigravityPush(uint64_t now_ms) {
    wake(now_ms, WakeReason::AntigravityPush);
}

void LyraPower::onVoiceActivity(uint64_t now_ms) {
    recordActivity(now_ms, WakeReason::Voice);
}

void LyraPower::transitionTo(PowerState next, WakeReason reason) {
    PowerState prev = state_;
    state_          = next;
    if (logger_ != nullptr) {
        std::string msg = std::string("Power transition ") + powerStateToString(prev) + " -> "
                          + powerStateToString(next);
        if (reason != WakeReason::None) {
            msg += std::string(" (reason=") + wakeReasonToString(reason) + ")";
        }
        logger_->info("POWER", msg);
    }
    if (on_state_changed_) {
        on_state_changed_(state_, reason);
    }
}

}  // namespace lyra
