#pragma once

#include <cstdint>
#include <functional>
#include <string>

#include "lyra_assets.hpp"
#include "lyra_audio.hpp"
#include "lyra_config.hpp"
#include "lyra_hal.hpp"
#include "lyra_logger.hpp"

namespace lyra {

enum class BrainMode : uint8_t {
    Gemma       = 0,
    Gemini      = 1,
    Antigravity = 2
};

enum class FontStyle : uint8_t {
    Rounded   = 0,
    Geometric = 1,
    Mono      = 2,
    Editorial = 3
};

enum class CardType : uint8_t {
    None          = 0,
    Inches        = 1,
    WeatherMoon   = 2,
    Constellation = 3,
    Text          = 4,
    Weather       = 5,
    Timer         = 6,
    Fact          = 7
};

enum class TouchAction : uint8_t {
    None                 = 0,
    ModeCycled           = 1,
    CardDismissed        = 2,
    TimerReopened        = 3,
    TimerCanceled        = 4,
    AlarmSilenced        = 5,
    VoiceStartRequested  = 6,
    VoiceSendRequested   = 7,
    VoiceCancelRequested = 8
};

const char* touchActionToString(TouchAction action);

struct VisualCard {
    CardType    type     = CardType::None;
    std::string kind;
    std::string title;
    std::string headline;
    std::string subtitle;
    bool        visible  = false;
};

struct TimerState {
    bool        active        = false;
    bool        ringing       = false;
    uint32_t    total_sec     = 0;
    uint32_t    remaining_sec = 0;
    std::string label;
};

std::string formatTimerDuration(uint32_t seconds);

struct ModeColors {
    std::string gemma       = config::theme::MODE_GEMMA_PRIMARY;
    std::string gemini      = config::theme::MODE_GEMINI_PRIMARY;
    std::string antigravity = config::theme::MODE_ANTIGRAVITY_PRIMARY;
};

const char* brainModeToString(BrainMode mode);
bool        parseBrainMode(const std::string& str, BrainMode& out);

const char* fontStyleToString(FontStyle style);
bool        parseFontStyle(const std::string& str, FontStyle& out);

const char* cardTypeToString(CardType type);
bool        parseCardType(const std::string& str, CardType& out);

class LyraUi {
public:
    LyraUi(IDisplayHal& display, LyraLogger* logger = nullptr);

    void init();
    void tick(uint64_t now_ms);
    void render();

    // Brain mode & aura theme
    void      setMode(BrainMode mode);
    BrainMode mode() const { return mode_; }
    const char* modeString() const { return brainModeToString(mode_); }

    // Per-mode live availability (grays out unavailable cards like PC/Tailscale offline or quota cap)
    void               setModeAvailable(BrainMode mode, bool available, const std::string& reason = "");
    bool               isModeAvailable(BrainMode mode) const;
    const std::string& modeUnavailableReason(BrainMode mode) const;

    const assets::AssetDescriptor& activeAvatarAsset() const;
    std::string                    activePrimaryColor() const;
    std::string                    activeSecondaryColor() const;

    // Customizable theme colors & font style
    bool setModeColor(BrainMode mode, const std::string& hex_color);
    const ModeColors& modeColors() const { return colors_; }

    void        setFontStyle(FontStyle style);
    FontStyle   fontStyle() const { return font_style_; }
    const char* fontStyleString() const { return fontStyleToString(font_style_); }

    // Lip-sync & speech state (controls post-speech PiP auto-return countdown)
    void        setMouthViseme(MouthViseme viseme);
    MouthViseme mouthViseme() const { return viseme_; }

    void setSpeaking(bool speaking, uint64_t now_ms);
    bool isSpeaking() const { return speaking_; }

    // Buttonless touchscreen voice recording / listening UI state
    void     setListening(bool active, uint32_t elapsed_sec, uint8_t level_pct, uint64_t now_ms);
    void     updateListeningProgress(uint32_t elapsed_sec, uint8_t level_pct);
    bool     isListening() const { return listening_; }
    uint32_t listeningElapsedSec() const { return listening_elapsed_sec_; }
    uint8_t  listeningLevelPct() const { return listening_level_pct_; }

    // Picture-in-Picture visual card state machine
    void     setCardTimeoutSec(uint32_t sec);
    uint32_t cardTimeoutSec() const { return card_timeout_sec_; }

    void showCard(CardType type,
                  const std::string& title,
                  const std::string& headline,
                  const std::string& subtitle,
                  uint64_t now_ms,
                  const std::string& kind_override = "");
    void refreshCardTimeout(uint64_t now_ms);
    void dismissCard();
    bool onScreenTap();
    bool onSideButton();
    TouchAction handleTouchTap(int16_t x, int16_t y, uint64_t now_ms);

    // Native on-device hardware countdown timer
    void              startTimer(uint32_t seconds,
                                 const std::string& label,
                                 uint64_t now_ms,
                                 bool show_card = true);
    void              cancelTimer(uint64_t now_ms = 0);
    void              stopRingingTimer();
    const TimerState& timerState() const { return timer_; }
    bool              isTimerBusy() const { return timer_.active || timer_.ringing; }

    void setOnTimerExpired(std::function<void()> cb) { on_timer_expired_ = std::move(cb); }
    void setOnTimerChime(std::function<void()> cb) { on_timer_chime_ = std::move(cb); }
    void setOnTimerActivityChanged(std::function<void(bool)> cb) {
        on_timer_activity_changed_ = std::move(cb);
    }

    const VisualCard& currentCard() const { return card_; }
    bool              isCardVisible() const { return card_.visible; }
    uint64_t          cardRemainingMs(uint64_t now_ms) const;

    DisplayFrameState buildFrameSnapshot() const;
    bool              isDisplayCanvasReady() const { return display_.isCanvasReady(); }

private:
    bool isRunningTimerCard() const {
        return card_.visible && card_.type == CardType::Timer && (timer_.active || timer_.ringing);
    }
    void notifyTimerActivity();

    IDisplayHal&              display_;
    LyraLogger*               logger_                  = nullptr;
    BrainMode                 mode_                    = BrainMode::Gemini;
    FontStyle                 font_style_              = FontStyle::Rounded;
    ModeColors                colors_{};
    MouthViseme               viseme_                  = MouthViseme::Closed;
    bool                      speaking_                = false;
    bool                      listening_               = false;
    uint32_t                  listening_elapsed_sec_   = 0;
    uint32_t                  listening_max_sec_       = 300;
    uint8_t                   listening_level_pct_     = 0;
    VisualCard                card_{};
    uint32_t                  card_timeout_sec_        = config::DEFAULT_CARD_TIMEOUT_SEC;
    uint64_t                  countdown_start_ms_      = 0;
    bool                      countdown_running_       = false;
    bool                      mode_available_[3]       = {true, true, true};
    std::string               mode_unavail_reason_[3];
    TimerState                timer_{};
    uint64_t                  timer_end_ms_            = 0;
    uint64_t                  timer_ring_start_ms_     = 0;
    uint8_t                   timer_chimes_played_     = 0;
    uint64_t                  timer_next_chime_ms_     = 0;
    bool                      last_timer_busy_notified_ = false;
    std::function<void()>     on_timer_expired_;
    std::function<void()>     on_timer_chime_;
    std::function<void(bool)> on_timer_activity_changed_;
};

}  // namespace lyra
