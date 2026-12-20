#include "lyra_audio.hpp"

#include <algorithm>
#include <cmath>
#include <string>

namespace lyra {

const char* mouthVisemeToString(MouthViseme viseme) {
    switch (viseme) {
        case MouthViseme::Closed:     return "closed";
        case MouthViseme::Subtle:     return "subtle";
        case MouthViseme::OpenSmall:  return "open_small";
        case MouthViseme::OpenMedium: return "open_medium";
        case MouthViseme::Wide:       return "wide";
    }
    return "closed";
}

LyraAudio::LyraAudio(IAudioHal& hal, LyraLogger* logger)
    : hal_(hal), logger_(logger) {}

bool LyraAudio::init() {
    initialized_ = hal_.init();
    hal_.setAecEnabled(aec_enabled_);
    hal_.setVolume(volume_pct_);
    hal_.setMicEnabled(false);
    hal_.setSpeakerEnabled(true);

    if (logger_ != nullptr) {
        logger_->info("AUDIO",
                      std::string("Audio pipeline init (mic=")
                          + (hal_.isMicReady() ? "ES7210-OK" : "OFF") + ", spk="
                          + (hal_.isSpeakerReady() ? "ES8311-OK" : "OFF") + ", 16kHz/20ms)");
    }
    return initialized_;
}

bool LyraAudio::startPushToTalk() {
    if (!hal_.isMicReady()) {
        if (logger_ != nullptr) {
            logger_->warn("AUDIO", "Cannot start PTT: ES7210 mic not ready");
        }
        return false;
    }
    ptt_active_ = true;
    hal_.setMicEnabled(true);
    if (logger_ != nullptr) {
        logger_->info("AUDIO", "Push-to-talk started");
    }
    return true;
}

void LyraAudio::stopPushToTalk() {
    if (!ptt_active_) {
        return;
    }
    ptt_active_   = false;
    last_mic_rms_ = 0.0f;
    hal_.setMicEnabled(false);
    if (logger_ != nullptr) {
        logger_->info("AUDIO", "Push-to-talk stopped");
    }
}

void LyraAudio::setAecEnabled(bool enabled) {
    aec_enabled_ = enabled;
    hal_.setAecEnabled(enabled);
    if (logger_ != nullptr) {
        logger_->info("AUDIO", std::string("AEC ") + (enabled ? "enabled" : "disabled"));
    }
}

void LyraAudio::setVolume(uint8_t pct) {
    volume_pct_ = std::min<uint8_t>(pct, 100);
    hal_.setVolume(volume_pct_);
}

void LyraAudio::setSpeaking(bool speaking) {
    speaking_ = speaking;
    if (!speaking_) {
        last_speaker_rms_ = 0.0f;
        if (current_viseme_ != MouthViseme::Closed) {
            current_viseme_ = MouthViseme::Closed;
            if (on_viseme_changed_) {
                on_viseme_changed_(current_viseme_, 0.0f);
            }
        }
    }
}

size_t LyraAudio::captureMicFrame(std::vector<int16_t>& out_pcm) {
    if (!ptt_active_ || !hal_.isMicReady()) {
        out_pcm.clear();
        return 0;
    }
    out_pcm.resize(config::hw::AUDIO_FRAME_SAMPLES);
    size_t read_count = hal_.readMicFrame(out_pcm.data(), out_pcm.size());
    out_pcm.resize(read_count);
    last_mic_rms_ = computeNormalizedRms(out_pcm.data(), out_pcm.size());
    return read_count;
}

size_t LyraAudio::playSpeakerFrame(const int16_t* pcm_samples, size_t sample_count) {
    if (pcm_samples == nullptr || sample_count == 0 || !hal_.isSpeakerReady()) {
        return 0;
    }
    speaking_        = true;
    size_t written   = hal_.writeSpeakerFrame(pcm_samples, sample_count);
    last_speaker_rms_ = computeNormalizedRms(pcm_samples, written);

    MouthViseme next_viseme = visemeFromRms(last_speaker_rms_);
    if (next_viseme != current_viseme_) {
        current_viseme_ = next_viseme;
        if (on_viseme_changed_) {
            on_viseme_changed_(current_viseme_, last_speaker_rms_);
        }
    }
    return written;
}

float LyraAudio::computeNormalizedRms(const int16_t* samples, size_t count) {
    if (samples == nullptr || count == 0) {
        return 0.0f;
    }
    double sum_sq = 0.0;
    for (size_t i = 0; i < count; ++i) {
        double s = static_cast<double>(samples[i]) / 32768.0;
        sum_sq += s * s;
    }
    double rms = std::sqrt(sum_sq / static_cast<double>(count));
    if (rms < 0.0) rms = 0.0;
    if (rms > 1.0) rms = 1.0;
    return static_cast<float>(rms);
}

MouthViseme LyraAudio::visemeFromRms(float normalized_rms) {
    if (normalized_rms < 0.03f) {
        return MouthViseme::Closed;
    }
    if (normalized_rms < 0.10f) {
        return MouthViseme::Subtle;
    }
    if (normalized_rms < 0.22f) {
        return MouthViseme::OpenSmall;
    }
    if (normalized_rms < 0.40f) {
        return MouthViseme::OpenMedium;
    }
    return MouthViseme::Wide;
}

}  // namespace lyra
