#pragma once

#include <cstdint>
#include <functional>

#include "lyra_config.hpp"
#include "lyra_hal.hpp"
#include "lyra_logger.hpp"

namespace lyra {

struct BatteryState {
    uint8_t  percentage     = 100;
    bool     charging       = false;
    uint16_t voltage_mv     = 4150;
    bool     present        = true;
    bool     low_battery    = false;
    bool     critical       = false;
    uint64_t last_poll_ms   = 0;
};

class LyraBattery {
public:
    using TelemetryChangeCallback = std::function<void(const BatteryState&)>;
    using LowBatteryCallback      = std::function<void(const BatteryState&)>;

    LyraBattery(IBatteryHal& hal, LyraLogger* logger = nullptr);

    bool init();
    bool poll(uint64_t now_ms);

    const BatteryState& state() const { return state_; }
    bool                isInitialized() const { return initialized_; }

    void    setLowThresholdPct(uint8_t pct);
    uint8_t lowThresholdPct() const { return low_threshold_pct_; }

    void    setCriticalThresholdPct(uint8_t pct);
    uint8_t criticalThresholdPct() const { return critical_threshold_pct_; }

    void setOnTelemetryChanged(TelemetryChangeCallback cb) { on_changed_ = std::move(cb); }
    void setOnLowBattery(LowBatteryCallback cb) { on_low_battery_ = std::move(cb); }

private:
    IBatteryHal&            hal_;
    LyraLogger*             logger_                 = nullptr;
    BatteryState            state_{};
    bool                    initialized_            = false;
    bool                    has_polled_             = false;
    uint8_t                 low_threshold_pct_      = config::DEFAULT_LOW_BATTERY_PCT;
    uint8_t                 critical_threshold_pct_ = config::DEFAULT_CRITICAL_BATTERY_PCT;
    TelemetryChangeCallback on_changed_;
    LowBatteryCallback      on_low_battery_;
};

}  // namespace lyra
