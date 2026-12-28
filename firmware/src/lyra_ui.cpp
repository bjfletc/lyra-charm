#include "lyra_ui.hpp"

#include <algorithm>
#include <cstdio>
#include <string>

namespace lyra {

const char* brainModeToString(BrainMode mode) {
    switch (mode) {
        case BrainMode::Gemma:       return "gemma";
        case BrainMode::Gemini:      return "gemini";
        case BrainMode::Antigravity: return "antigravity";
    }
    return "gemini";
}

bool parseBrainMode(const std::string& str, BrainMode& out) {
    if (str == "gemma") {
        out = BrainMode::Gemma;
        return true;
    }
    if (str == "gemini") {
        out = BrainMode::Gemini;
        return true;
    }
    if (str == "antigravity") {
        out = BrainMode::Antigravity;
        return true;
    }
    return false;
}

const char* fontStyleToString(FontStyle style) {
    switch (style) {
        case FontStyle::Rounded:   return "rounded";
        case FontStyle::Geometric: return "geometric";
        case FontStyle::Mono:      return "mono";
        case FontStyle::Editorial: return "editorial";
    }
    return "rounded";
}

bool parseFontStyle(const std::string& str, FontStyle& out) {
    if (str == "rounded") {
        out = FontStyle::Rounded;
        return true;
    }
    if (str == "geometric") {
        out = FontStyle::Geometric;
        return true;
    }
    if (str == "mono") {
        out = FontStyle::Mono;
        return true;
    }
    if (str == "editorial") {
        out = FontStyle::Editorial;
        return true;
    }
    return false;
}

const char* cardTypeToString(CardType type) {
    switch (type) {
        case CardType::None:          return "none";
        case CardType::Inches:        return "inches";
        case CardType::WeatherMoon:   return "weather_moon";
        case CardType::Constellation: return "constellation";
        case CardType::Text:          return "text";
        case CardType::Weather:       return "weather";
        case CardType::Timer:         return "timer";
        case CardType::Fact:          return "fact";
    }
    return "none";
}

const char* touchActionToString(TouchAction action) {
    switch (action) {
        case TouchAction::None:                 return "none";
        case TouchAction::ModeCycled:           return "mode_cycled";
        case TouchAction::CardDismissed:        return "card_dismissed";
        case TouchAction::TimerReopened:        return "timer_reopened";
        case TouchAction::TimerCanceled:        return "timer_canceled";
        case TouchAction::AlarmSilenced:        return "alarm_silenced";
        case TouchAction::VoiceStartRequested:  return "voice_start";
        case TouchAction::VoiceSendRequested:   return "voice_send";
        case TouchAction::VoiceCancelRequested: return "voice_cancel";
    }
    return "none";
}

bool parseCardType(const std::string& str, CardType& out) {
    if (str == "inches") {
        out = CardType::Inches;
        return true;
    }
    if (str == "weather_moon") {
        out = CardType::WeatherMoon;
        return true;
    }
    if (str == "constellation") {
        out = CardType::Constellation;
        return true;
    }
    if (str == "text" || str == "error") {
        out = CardType::Text;
        return true;
    }
    if (str == "weather") {
        out = CardType::Weather;
        return true;
    }
    if (str == "timer") {
        out = CardType::Timer;
        return true;
    }
    if (str == "fact" || str == "gemma" || str == "gemini" || str == "antigravity"
        || str == "calendar" || str == "gmail" || str == "drive" || str == "tasks") {
        out = CardType::Fact;
        return true;
    }
    return false;
}

std::string formatTimerDuration(uint32_t seconds) {
    char buf[24];
    if (seconds >= 3600U) {
        uint32_t h = seconds / 3600U;
        uint32_t m = (seconds % 3600U) / 60U;
        uint32_t s = seconds % 60U;
        std::snprintf(buf, sizeof(buf), "%u:%02u:%02u",
                      static_cast<unsigned>(h),
                      static_cast<unsigned>(m),
                      static_cast<unsigned>(s));
    } else {
        uint32_t m = seconds / 60U;
        uint32_t s = seconds % 60U;
        std::snprintf(buf, sizeof(buf), "%u:%02u",
                      static_cast<unsigned>(m),
                      static_cast<unsigned>(s));
    }
    return std::string(buf);
}

LyraUi::LyraUi(IDisplayHal& display, LyraLogger* logger)
    : display_(display), logger_(logger) {}

void LyraUi::init() {
    render();
    if (logger_ != nullptr) {
        logger_->info("UI", "Lyra 3D Memoji UI initialized (mode=" + std::string(modeString()) + ")");
    }
}

void LyraUi::setMode(BrainMode mode) {
    mode_ = mode;
    if (logger_ != nullptr) {
        logger_->info("UI", "Switched brain mode to " + std::string(brainModeToString(mode_)));
    }
    render();
}

void LyraUi::setModeAvailable(BrainMode mode, bool available, const std::string& reason) {
    size_t idx = static_cast<size_t>(mode);
    if (idx >= 3) {
        return;
    }
    std::string next_reason = available ? std::string() : reason;
    if (mode_available_[idx] == available && mode_unavail_reason_[idx] == next_reason) {
        return;
    }
    mode_available_[idx]      = available;
    mode_unavail_reason_[idx] = next_reason;
    if (mode_ == mode) {
        render();
    }
}

bool LyraUi::isModeAvailable(BrainMode mode) const {
    size_t idx = static_cast<size_t>(mode);
    return (idx < 3) ? mode_available_[idx] : true;
}

const std::string& LyraUi::modeUnavailableReason(BrainMode mode) const {
    static const std::string kEmpty;
    size_t idx = static_cast<size_t>(mode);
    return (idx < 3) ? mode_unavail_reason_[idx] : kEmpty;
}

const assets::AssetDescriptor& LyraUi::activeAvatarAsset() const {
    return assets::getAvatarAssetByMode(brainModeToString(mode_));
}

std::string LyraUi::activePrimaryColor() const {
    switch (mode_) {
        case BrainMode::Gemma:       return colors_.gemma;
        case BrainMode::Gemini:      return colors_.gemini;
        case BrainMode::Antigravity: return colors_.antigravity;
    }
    return colors_.gemini;
}

std::string LyraUi::activeSecondaryColor() const {
    switch (mode_) {
        case BrainMode::Gemma:       return config::theme::MODE_GEMMA_SECONDARY;
        case BrainMode::Gemini:      return config::theme::MODE_GEMINI_SECONDARY;
        case BrainMode::Antigravity: return config::theme::MODE_ANTIGRAVITY_SECONDARY;
    }
    return config::theme::MODE_GEMINI_SECONDARY;
}

bool LyraUi::setModeColor(BrainMode mode, const std::string& hex_color) {
    uint32_t rgb = 0;
    if (!config::parseHexColor(hex_color, rgb)) {
        return false;
    }
    switch (mode) {
        case BrainMode::Gemma:       colors_.gemma = hex_color; break;
        case BrainMode::Gemini:      colors_.gemini = hex_color; break;
        case BrainMode::Antigravity: colors_.antigravity = hex_color; break;
    }
    render();
    return true;
}

void LyraUi::setFontStyle(FontStyle style) {
    font_style_ = style;
    render();
}

void LyraUi::setMouthViseme(MouthViseme viseme) {
    if (viseme_ != viseme) {
        viseme_ = viseme;
        render();
    }
}

void LyraUi::setSpeaking(bool speaking, uint64_t now_ms) {
    speaking_ = speaking;

    if (card_.visible) {
        if (speaking_ || isRunningTimerCard()) {
            // Post-speech timer pauses while Lyra speaks or while showing an active countdown timer.
            countdown_running_ = false;
        } else {
            // Always start a fresh full card_timeout_sec window once speech finishes!
            countdown_start_ms_ = now_ms;
            countdown_running_  = true;
        }
    }
}

void LyraUi::refreshCardTimeout(uint64_t now_ms) {
    if (!card_.visible) {
        return;
    }
    if (speaking_ || isRunningTimerCard()) {
        countdown_running_ = false;
        return;
    }
    countdown_start_ms_ = now_ms;
    countdown_running_  = true;
}

void LyraUi::setCardTimeoutSec(uint32_t sec) {
    card_timeout_sec_ = std::max(config::MIN_CARD_TIMEOUT_SEC,
                                 std::min(config::MAX_CARD_TIMEOUT_SEC, sec));
}

void LyraUi::showCard(CardType type,
                      const std::string& title,
                      const std::string& headline,
                      const std::string& subtitle,
                      uint64_t now_ms,
                      const std::string& kind_override) {
    card_.type     = type;
    card_.kind     = (type == CardType::None)
                         ? std::string("none")
                         : (kind_override.empty() ? std::string(cardTypeToString(type)) : kind_override);
    card_.title    = title;
    card_.headline = headline;
    card_.subtitle = subtitle;
    card_.visible  = (type != CardType::None);

    if (card_.visible) {
        if (speaking_ || isRunningTimerCard()) {
            countdown_running_ = false;
        } else {
            countdown_start_ms_ = now_ms;
            countdown_running_  = true;
        }
        if (logger_ != nullptr) {
            logger_->info("UI", "Showing PiP card (" + std::string(cardTypeToString(type)) + "): " + title);
        }
    }
    render();
}

void LyraUi::notifyTimerActivity() {
    bool busy = isTimerBusy();
    if (busy != last_timer_busy_notified_) {
        last_timer_busy_notified_ = busy;
        if (on_timer_activity_changed_) {
            on_timer_activity_changed_(busy);
        }
    }
}

void LyraUi::startTimer(uint32_t seconds,
                        const std::string& label,
                        uint64_t now_ms,
                        bool show_card) {
    if (seconds == 0) {
        seconds = 1;
    } else if (seconds > 86400U) {
        seconds = 86400U;
    }
    std::string clean_label = label;
    while (!clean_label.empty() && clean_label.front() == ' ') clean_label.erase(clean_label.begin());
    while (!clean_label.empty() && clean_label.back() == ' ') clean_label.pop_back();
    if (clean_label.empty()) {
        clean_label = "Timer";
    } else if (clean_label.size() > 24) {
        clean_label = clean_label.substr(0, 24);
    }

    timer_.active        = true;
    timer_.ringing       = false;
    timer_.total_sec     = seconds;
    timer_.remaining_sec = seconds;
    timer_.label         = clean_label;
    timer_end_ms_        = now_ms + static_cast<uint64_t>(seconds) * 1000ULL;
    timer_ring_start_ms_ = 0;
    timer_chimes_played_ = 0;
    timer_next_chime_ms_ = 0;

    notifyTimerActivity();

    if (logger_ != nullptr) {
        logger_->info("TIMER",
                      "Started native hardware timer (" + formatTimerDuration(seconds) + ", label="
                          + clean_label + ")");
    }

    if (show_card) {
        std::string sub = (clean_label == "Timer") ? "Running on Charm" : clean_label;
        showCard(CardType::Timer, "Timer", formatTimerDuration(seconds), sub, now_ms, "timer");
    } else {
        render();
    }
}

void LyraUi::cancelTimer(uint64_t /*now_ms*/) {
    bool had_timer = isTimerBusy();
    timer_               = TimerState{};
    timer_end_ms_        = 0;
    timer_ring_start_ms_ = 0;
    timer_chimes_played_ = 0;
    timer_next_chime_ms_ = 0;

    if (card_.visible && card_.type == CardType::Timer) {
        card_              = VisualCard{};
        countdown_running_ = false;
    }
    notifyTimerActivity();
    if (had_timer && logger_ != nullptr) {
        logger_->info("TIMER", "Canceled native hardware timer");
    }
    render();
}

void LyraUi::stopRingingTimer() {
    if (!timer_.ringing) {
        return;
    }
    timer_               = TimerState{};
    timer_end_ms_        = 0;
    timer_ring_start_ms_ = 0;
    timer_chimes_played_ = 0;
    timer_next_chime_ms_ = 0;
    if (card_.visible && card_.type == CardType::Timer) {
        card_              = VisualCard{};
        countdown_running_ = false;
    }
    notifyTimerActivity();
    if (logger_ != nullptr) {
        logger_->info("TIMER", "Stopped ringing timer alert");
    }
    render();
}

void LyraUi::dismissCard() {
    if (timer_.ringing) {
        stopRingingTimer();
        return;
    }
    if (!card_.visible) {
        return;
    }
    card_              = VisualCard{};
    countdown_running_ = false;
    if (logger_ != nullptr) {
        logger_->info("UI", "Dismissed PiP card -> returning to Lyra Memoji");
    }
    render();
}

bool LyraUi::onScreenTap() {
    if (timer_.ringing) {
        stopRingingTimer();
        return true;
    }
    if (card_.visible) {
        dismissCard();
        return true;
    }
    return false;
}

bool LyraUi::onSideButton() {
    if (timer_.ringing) {
        stopRingingTimer();
        return true;
    }
    if (card_.visible) {
        dismissCard();
        return true;
    }
    return false;
}

void LyraUi::setListening(bool active,
                          uint32_t elapsed_sec,
                          uint8_t level_pct,
                          uint64_t /*now_ms*/) {
    listening_             = active;
    listening_elapsed_sec_ = active ? elapsed_sec : 0U;
    listening_level_pct_   = active ? std::min<uint8_t>(100U, level_pct) : 0U;
    if (active) {
        countdown_running_ = false;
    }
    render();
}

void LyraUi::updateListeningProgress(uint32_t elapsed_sec, uint8_t level_pct) {
    if (!listening_) {
        return;
    }
    uint8_t clamped = std::min<uint8_t>(100U, level_pct);
    if (elapsed_sec == listening_elapsed_sec_ && clamped == listening_level_pct_) {
        return;
    }
    listening_elapsed_sec_ = elapsed_sec;
    listening_level_pct_   = clamped;
    render();
}

TouchAction LyraUi::handleTouchTap(int16_t x, int16_t y, uint64_t now_ms) {
    // 1. While actively recording voice on Listening screen:
    //    Left lower pill -> CANCEL; right lower pill OR upper card -> SEND
    if (listening_) {
        if (x < 233 && y >= 305) {
            return TouchAction::VoiceCancelRequested;
        }
        return TouchAction::VoiceSendRequested;
    }
    // 2. While timer alarm is ringing: ANY tap anywhere silences & clears alarm
    if (timer_.ringing) {
        stopRingingTimer();
        return TouchAction::AlarmSilenced;
    }
    // 3. While running Timer PiP card is visible: HIDE (left/upper) vs CANCEL (right lower)
    if (card_.visible && card_.type == CardType::Timer && timer_.active) {
        if (x >= 233 && y >= 305) {
            cancelTimer(now_ms);
            return TouchAction::TimerCanceled;
        }
        dismissCard();
        return TouchAction::CardDismissed;
    }
    // 4. While any other PiP card is visible: tap dismisses back to Lyra avatar
    if (card_.visible) {
        dismissCard();
        return TouchAction::CardDismissed;
    }
    // 5. On Avatar screen (!card_.visible && !listening_):
    //    5a. Background TIMER m:ss pill (y=[308..354], x=[96..370]) -> reopen full Timer card
    if (timer_.active && !timer_.ringing && x >= 96 && x <= 370 && y >= 308 && y <= 354) {
        std::string sub = (timer_.label.empty() || timer_.label == "Timer") ? "Running on Charm"
                                                                            : timer_.label;
        showCard(CardType::Timer, "Timer", formatTimerDuration(timer_.remaining_sec), sub, now_ms, "timer");
        return TouchAction::TimerReopened;
    }
    //    5b. Bottom Mode Pill (y >= 352, x=[96..370]) -> cycle Gemma -> Gemini -> Antigravity
    if (y >= 352 && x >= 96 && x <= 370) {
        BrainMode next = (mode_ == BrainMode::Gemma)
                             ? BrainMode::Gemini
                             : (mode_ == BrainMode::Gemini) ? BrainMode::Antigravity : BrainMode::Gemma;
        setMode(next);
        return TouchAction::ModeCycled;
    }
    //    5c. Lyra's Avatar + glowing Mic Badge -> start buttonless voice recording!
    const int16_t avatar_bottom = timer_.active ? 308 : 346;
    if (x >= 100 && x <= 366 && y >= 106 && y < avatar_bottom) {
        return TouchAction::VoiceStartRequested;
    }
    //    5d. Stray outer bezel tap -> ignore cleanly
    return TouchAction::None;
}

void LyraUi::tick(uint64_t now_ms) {
    // 1. Native hardware countdown timer tick (runs in foreground OR background!)
    if (timer_.active && !timer_.ringing) {
        if (now_ms >= timer_end_ms_) {
            timer_.remaining_sec = 0;
            timer_.ringing       = true;
            timer_ring_start_ms_ = now_ms;
            timer_chimes_played_ = 0;
            timer_next_chime_ms_ = now_ms;

            std::string sub = timer_.label.empty() ? "Tap to stop" : (timer_.label + " - Tap to stop");
            card_.type         = CardType::Timer;
            card_.kind         = "timer";
            card_.title        = "Timer Done!";
            card_.headline     = "0:00";
            card_.subtitle     = sub;
            card_.visible      = true;
            countdown_running_ = false;

            if (logger_ != nullptr) {
                logger_->info("TIMER", "Native timer expired! (" + timer_.label + ")");
            }
            render();
            if (on_timer_expired_) {
                on_timer_expired_();
            }
        } else {
            uint64_t rem_ms = timer_end_ms_ - now_ms;
            uint32_t rem_s  = static_cast<uint32_t>((rem_ms + 999ULL) / 1000ULL);
            if (rem_s != timer_.remaining_sec) {
                timer_.remaining_sec = rem_s;
                if (card_.visible && card_.type == CardType::Timer) {
                    card_.headline = formatTimerDuration(rem_s);
                }
                render();
            }
        }
    }

    // 2. Ringing timer chime cycles (3 melodic chimes spaced ~2.5s apart; auto-clear after ~15s)
    if (timer_.ringing) {
        if (timer_chimes_played_ < 3 && now_ms >= timer_next_chime_ms_) {
            ++timer_chimes_played_;
            timer_next_chime_ms_ = now_ms + 2500ULL;
            if (on_timer_chime_) {
                on_timer_chime_();
            }
        }
        if (timer_chimes_played_ >= 3 && now_ms >= timer_ring_start_ms_
            && (now_ms - timer_ring_start_ms_) >= 15000ULL) {
            stopRingingTimer();
        }
        return;
    }

    // 3. Standard PiP card auto-return countdown (never auto-dismisses an active running Timer card!)
    if (!card_.visible) {
        return;
    }
    if (speaking_ || isRunningTimerCard()) {
        countdown_running_ = false;
        return;
    }
    if (!countdown_running_) {
        countdown_start_ms_ = now_ms;
        countdown_running_  = true;
        return;
    }
    uint64_t timeout_ms = static_cast<uint64_t>(card_timeout_sec_) * 1000ULL;
    if (now_ms >= countdown_start_ms_ && (now_ms - countdown_start_ms_) >= timeout_ms) {
        dismissCard();
    }
}

uint64_t LyraUi::cardRemainingMs(uint64_t now_ms) const {
    if (!card_.visible) {
        return 0;
    }
    uint64_t timeout_ms = static_cast<uint64_t>(card_timeout_sec_) * 1000ULL;
    if (speaking_ || isRunningTimerCard() || !countdown_running_) {
        return timeout_ms;
    }
    if (now_ms <= countdown_start_ms_) {
        return timeout_ms;
    }
    uint64_t elapsed = now_ms - countdown_start_ms_;
    return (elapsed >= timeout_ms) ? 0 : (timeout_ms - elapsed);
}

DisplayFrameState LyraUi::buildFrameSnapshot() const {
    DisplayFrameState frame;
    frame.active_mode         = brainModeToString(mode_);
    frame.primary_color_hex   = activePrimaryColor();
    frame.secondary_color_hex = activeSecondaryColor();
    frame.font_style          = fontStyleToString(font_style_);
    frame.mouth_viseme        = static_cast<uint8_t>(viseme_);
    frame.card_visible        = card_.visible;
    frame.card_type           = cardTypeToString(card_.type);
    frame.card_title          = card_.title;
    frame.card_headline       = card_.headline;
    frame.card_subtitle       = card_.subtitle;
    frame.brightness_pct      = display_.getBrightness();
    frame.display_on          = display_.isDisplayOn();
    frame.mode_available      = isModeAvailable(mode_);
    frame.unavailable_label   = modeUnavailableReason(mode_);
    frame.timer_active          = timer_.active;
    frame.timer_ringing         = timer_.ringing;
    frame.timer_remaining_sec   = timer_.remaining_sec;
    frame.timer_label           = timer_.label;
    frame.listening             = listening_;
    frame.listening_elapsed_sec = listening_elapsed_sec_;
    frame.listening_max_sec     = listening_max_sec_;
    frame.listening_level_pct   = listening_level_pct_;
    return frame;
}

void LyraUi::render() {
    display_.renderFrame(buildFrameSnapshot());
}

}  // namespace lyra
