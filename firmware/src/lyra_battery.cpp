#include "lyra_battery.hpp"

#include <algorithm>
#include <cstdlib>
#include <string>

namespace lyra {

LyraBattery::LyraBattery(IBatteryHal& hal, LyraLogger* logger)
    : hal_(hal), logger_(logger) {}

bool LyraBattery::init() {
    initialized_ = hal_.init();
    if (logger_ != nullptr) {
        if (initialized_) {
            logger_->info("BATTERY", "AXP2101 PMU initialized");
        } else {
            logger_->error("BATTERY", "Failed to initialize AXP2101 PMU");
        }
    }
    return initialized_;
}

void LyraBattery::setLowThresholdPct(uint8_t pct) {
    low_threshold_pct_ = std::min<uint8_t>(pct, 50);
    if (critical_threshold_pct_ > low_threshold_pct_) {
        critical_threshold_pct_ = low_threshold_pct_;
    }
}

void LyraBattery::setCriticalThresholdPct(uint8_t pct) {
    critical_threshold_pct_ = std::min<uint8_t>(pct, low_threshold_pct_);
}

bool LyraBattery::poll(uint64_t now_ms) {
    BatterySample sample;
    if (!hal_.readSample(sample)) {
        if (logger_ != nullptr) {
            logger_->warn("BATTERY", "AXP2101 telemetry read failed");
        }
        return false;
    }

    int clamped_pct = std::max(0, std::min(100, sample.percentage));
    BatteryState next{};
    next.percentage   = static_cast<uint8_t>(clamped_pct);
    next.charging     = sample.charging;
    next.voltage_mv   = sample.voltage_mv;
    next.present      = sample.present;
    next.low_battery  = (!next.charging && next.percentage <= low_threshold_pct_);
    next.critical     = (!next.charging && next.percentage <= critical_threshold_pct_);
    next.last_poll_ms = now_ms;

    int voltage_delta = std::abs(static_cast<int>(next.voltage_mv) - static_cast<int>(state_.voltage_mv));
    bool changed = !has_polled_
                   || (next.percentage != state_.percentage)
                   || (next.charging != state_.charging)
                   || (next.present != state_.present)
                   || (next.low_battery != state_.low_battery)
                   || (next.critical != state_.critical)
                   || (voltage_delta >= static_cast<int>(config::VOLTAGE_DELTA_REPORT_MV));

    bool entered_low = (!state_.low_battery && next.low_battery);
    state_           = next;
    has_polled_      = true;

    if (entered_low) {
        if (logger_ != nullptr) {
            logger_->warn("BATTERY",
                          "Low battery warning: " + std::to_string(state_.percentage) + "% ("
                              + std::to_string(state_.voltage_mv) + "mV)");
        }
        if (on_low_battery_) {
            on_low_battery_(state_);
        }
    }

    if (changed) {
        if (logger_ != nullptr) {
            logger_->debug("BATTERY",
                           "Telemetry update: " + std::to_string(state_.percentage) + "% "
                               + (state_.charging ? "CHG " : "BAT ")
                               + std::to_string(state_.voltage_mv) + "mV");
        }
        if (on_changed_) {
            on_changed_(state_);
        }
    }

    return true;
}

}  // namespace lyra
