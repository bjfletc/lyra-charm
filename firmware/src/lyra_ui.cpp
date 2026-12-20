#include "lyra_ui.hpp"

#include <algorithm>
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
    bool was_speaking = speaking_;
    speaking_         = speaking;

    if (card_.visible) {
        if (speaking_) {
            // Post-speech timer pauses and never expires while Lyra is speaking.
            countdown_running_ = false;
        } else if (was_speaking || !countdown_running_) {
            countdown_start_ms_ = now_ms;
            countdown_running_  = true;
        }
    }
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
        if (speaking_) {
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

void LyraUi::dismissCard() {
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
    if (card_.visible) {
        dismissCard();
        return true;
    }
    return false;
}

bool LyraUi::onSideButton() {
    if (card_.visible) {
        dismissCard();
        return true;
    }
    return false;
}

void LyraUi::tick(uint64_t now_ms) {
    if (!card_.visible) {
        return;
    }
    if (speaking_) {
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
    if (speaking_ || !countdown_running_) {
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
    return frame;
}

void LyraUi::render() {
    display_.renderFrame(buildFrameSnapshot());
}

}  // namespace lyra
