#pragma once

#include <cstddef>
#include <cstdint>
#include <functional>
#include <vector>

#include "lyra_config.hpp"
#include "lyra_hal.hpp"
#include "lyra_logger.hpp"

namespace lyra {

// 5 mouth lip-sync viseme levels driven by real-time TTS audio RMS
enum class MouthViseme : uint8_t {
    Closed     = 0,
    Subtle     = 1,
    OpenSmall  = 2,
    OpenMedium = 3,
    Wide       = 4
};

const char* mouthVisemeToString(MouthViseme viseme);

class LyraAudio {
public:
    using VisemeCallback = std::function<void(MouthViseme, float)>;

    LyraAudio(IAudioHal& hal, LyraLogger* logger = nullptr);

    bool init();

    // Hardware readiness
    bool isMicReady() const { return hal_.isMicReady(); }
    bool isSpeakerReady() const { return hal_.isSpeakerReady(); }

    // Push-to-talk (ES7210 dual-mic capture)
    bool startPushToTalk();
    void stopPushToTalk();
    bool isPushToTalkActive() const { return ptt_active_; }

    // Acoustic Echo Cancellation (ES7210 reference channel + AEC pipeline)
    void setAecEnabled(bool enabled);
    bool isAecEnabled() const { return aec_enabled_; }

    // Speaker (ES8311) volume & playback state
    void    setVolume(uint8_t pct);
    uint8_t volume() const { return volume_pct_; }

    void setSpeaking(bool speaking);
    bool isSpeaking() const { return speaking_; }

    // 16kHz / 20ms (320-sample) PCM frame processing
    size_t captureMicFrame(std::vector<int16_t>& out_pcm);
    size_t playSpeakerFrame(const int16_t* pcm_samples, size_t sample_count);

    // Lip-sync RMS & 5-viseme mapper
    static float       computeNormalizedRms(const int16_t* samples, size_t count);
    static MouthViseme visemeFromRms(float normalized_rms);

    float       lastMicRms() const { return last_mic_rms_; }
    float       lastSpeakerRms() const { return last_speaker_rms_; }
    MouthViseme currentViseme() const { return current_viseme_; }

    void setOnVisemeChanged(VisemeCallback cb) { on_viseme_changed_ = std::move(cb); }

private:
    IAudioHal&     hal_;
    LyraLogger*    logger_           = nullptr;
    bool           initialized_      = false;
    bool           ptt_active_       = false;
    bool           aec_enabled_      = true;
    bool           speaking_         = false;
    uint8_t        volume_pct_       = 80;
    float          last_mic_rms_     = 0.0f;
    float          last_speaker_rms_ = 0.0f;
    MouthViseme    current_viseme_   = MouthViseme::Closed;
    VisemeCallback on_viseme_changed_;
};

}  // namespace lyra
