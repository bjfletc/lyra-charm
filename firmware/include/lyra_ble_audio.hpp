#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

#include "lyra_protocol.hpp"

namespace lyra {

constexpr size_t   kBleAudioHeaderBytes       = 6;
constexpr size_t   kBleAudioDefaultChunkBytes = 440;
constexpr uint16_t kBleAudioWindowChunks      = 6;

struct BleAudioFrameHeader {
    uint16_t req_id      = 0;
    uint16_t seq         = 0;
    uint16_t payload_len = 0;
};

struct BleVoiceAck {
    uint32_t    req_id = 0;
    std::string stage;
    bool        valid = false;
};

struct BleAudioAck {
    uint32_t              req_id   = 0;
    uint16_t              next_seq = 0;
    std::vector<uint16_t> missing;
    bool                  valid = false;
};

inline uint16_t computeBleChunkCount(size_t total_bytes,
                                     size_t chunk_size = kBleAudioDefaultChunkBytes) {
    if (total_bytes == 0 || chunk_size == 0) {
        return 0;
    }
    return static_cast<uint16_t>((total_bytes + chunk_size - 1U) / chunk_size);
}

inline size_t packBleAudioFrame(uint16_t req_id,
                                uint16_t seq,
                                const uint8_t* payload,
                                size_t payload_len,
                                uint8_t* dst,
                                size_t dst_cap) {
    if (dst == nullptr || dst_cap < kBleAudioHeaderBytes + payload_len) {
        return 0;
    }
    if (payload_len > 0 && payload == nullptr) {
        return 0;
    }
    if (payload_len > 0xFFFFU) {
        return 0;
    }
    dst[0] = static_cast<uint8_t>(req_id & 0xFFU);
    dst[1] = static_cast<uint8_t>((req_id >> 8) & 0xFFU);
    dst[2] = static_cast<uint8_t>(seq & 0xFFU);
    dst[3] = static_cast<uint8_t>((seq >> 8) & 0xFFU);
    dst[4] = static_cast<uint8_t>(payload_len & 0xFFU);
    dst[5] = static_cast<uint8_t>((payload_len >> 8) & 0xFFU);
    for (size_t i = 0; i < payload_len; ++i) {
        dst[kBleAudioHeaderBytes + i] = payload[i];
    }
    return kBleAudioHeaderBytes + payload_len;
}

inline bool packBleAudioFrame(uint16_t req_id,
                              uint16_t seq,
                              const uint8_t* payload,
                              size_t payload_len,
                              std::vector<uint8_t>& out) {
    out.resize(kBleAudioHeaderBytes + payload_len);
    size_t n = packBleAudioFrame(req_id, seq, payload, payload_len, out.data(), out.size());
    if (n == 0) {
        out.clear();
        return false;
    }
    return true;
}

inline bool unpackBleAudioFrame(const uint8_t* frame,
                                size_t frame_len,
                                BleAudioFrameHeader& hdr,
                                const uint8_t*& payload_ptr) {
    payload_ptr = nullptr;
    if (frame == nullptr || frame_len < kBleAudioHeaderBytes) {
        return false;
    }
    hdr.req_id      = static_cast<uint16_t>(frame[0] | (static_cast<uint16_t>(frame[1]) << 8));
    hdr.seq         = static_cast<uint16_t>(frame[2] | (static_cast<uint16_t>(frame[3]) << 8));
    hdr.payload_len = static_cast<uint16_t>(frame[4] | (static_cast<uint16_t>(frame[5]) << 8));
    if (static_cast<size_t>(hdr.payload_len) != (frame_len - kBleAudioHeaderBytes)) {
        return false;
    }
    payload_ptr = frame + kBleAudioHeaderBytes;
    return true;
}

inline bool isStaleBleReplyId(uint32_t msg_id, uint32_t active_id, bool active) {
    return !active || active_id == 0 || msg_id == 0 || msg_id != active_id;
}

inline bool parseBleVoiceAckJson(const std::string& json_line, BleVoiceAck& out) {
    out = BleVoiceAck{};
    json::Value root;
    if (!json::parse(json_line, root) || !root.isObject()) {
        return false;
    }
    std::string cmd;
    if (!root.getString("cmd", cmd) || cmd != "voice_ack") {
        return false;
    }
    int64_t id_val = 0;
    if (!root.getInt("id", id_val) || id_val <= 0) {
        return false;
    }
    std::string stage;
    if (!root.getString("stage", stage) || stage.empty()) {
        return false;
    }
    out.req_id = static_cast<uint32_t>(id_val);
    out.stage  = stage;
    out.valid  = true;
    return true;
}

inline bool parseBleAudioAckJson(const std::string& json_line, BleAudioAck& out) {
    out = BleAudioAck{};
    json::Value root;
    if (!json::parse(json_line, root) || !root.isObject()) {
        return false;
    }
    std::string cmd;
    if (!root.getString("cmd", cmd) || cmd != "audio_ack") {
        return false;
    }
    int64_t id_val = 0;
    if (!root.getInt("id", id_val) || id_val <= 0) {
        return false;
    }
    int64_t next_seq_val = 0;
    if (!root.getInt("next_seq", next_seq_val) || next_seq_val < 0 || next_seq_val > 0xFFFF) {
        return false;
    }
    out.req_id   = static_cast<uint32_t>(id_val);
    out.next_seq = static_cast<uint16_t>(next_seq_val);

    const json::Value* missing_val = root.get("missing");
    if (missing_val != nullptr && missing_val->type == json::Value::Type::Array) {
        for (const auto& item : missing_val->array_val) {
            if (item.type == json::Value::Type::Int && item.int_val >= 0 && item.int_val <= 0xFFFF) {
                out.missing.push_back(static_cast<uint16_t>(item.int_val));
            }
        }
    }
    out.valid = true;
    return true;
}

}  // namespace lyra
