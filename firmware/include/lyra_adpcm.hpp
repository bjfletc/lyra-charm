#pragma once

#include <cstddef>
#include <cstdint>
#include <vector>

namespace lyra {

// Standard DVI / IMA 4-bit ADPCM tables (shared bit-for-bit with desktop voice_pipeline.py)
inline constexpr int8_t kImaIndexTable[16] = {
    -1, -1, -1, -1, 2, 4, 6, 8,
    -1, -1, -1, -1, 2, 4, 6, 8,
};

inline constexpr int16_t kImaStepTable[89] = {
    7,     8,     9,     10,    11,    12,    13,    14,    16,    17,
    19,    21,    23,    25,    28,    31,    34,    37,    41,    45,
    50,    55,    60,    66,    73,    80,    88,    97,    107,   118,
    130,   143,   157,   173,   190,   209,   230,   253,   279,   307,
    337,   371,   408,   449,   494,   544,   598,   658,   724,   796,
    876,   963,   1060,  1166,  1282,  1411,  1552,  1707,  1878,  2066,
    2272,  2499,  2749,  3024,  3327,  3660,  4026,  4428,  4871,  5358,
    5894,  6484,  7132,  7845,  8630,  9493,  10442, 11487, 12635, 13899,
    15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794, 32767,
};

// Wire format (audio/x-ima-adpcm, 16 kHz mono):
//   - 4-byte header: int16_t init_predictor (LE, first sample), uint8_t init_index (0), uint8_t reserved (0)
//   - Body: packed 4-bit IMA-ADPCM nibbles for all subsequent samples (low nibble first, then high nibble)
class ImaAdpcmStreamEncoder {
public:
    static constexpr size_t HEADER_BYTES = 4;

    void reset(uint8_t* out_buf, size_t out_capacity) {
        out_buf_         = out_buf;
        out_capacity_    = out_capacity;
        bytes_written_   = 0;
        samples_encoded_ = 0;
        predictor_       = 0;
        step_index_      = 0;
        pending_byte_    = 0;
        has_low_nibble_  = false;
        initialized_     = false;
    }

    size_t encodeChunk(const int16_t* pcm, size_t num_samples) {
        if (out_buf_ == nullptr || pcm == nullptr || num_samples == 0 || out_capacity_ < HEADER_BYTES) {
            return 0;
        }
        size_t consumed = 0;
        for (size_t i = 0; i < num_samples; ++i) {
            if (!initialized_) {
                predictor_         = pcm[i];
                step_index_        = 0;
                uint16_t u16       = static_cast<uint16_t>(pcm[i]);
                out_buf_[0]        = static_cast<uint8_t>(u16 & 0xFFU);
                out_buf_[1]        = static_cast<uint8_t>((u16 >> 8) & 0xFFU);
                out_buf_[2]        = 0U;
                out_buf_[3]        = 0U;
                bytes_written_     = HEADER_BYTES;
                samples_encoded_   = 1;
                initialized_       = true;
                ++consumed;
                continue;
            }

            if (!has_low_nibble_ && bytes_written_ >= out_capacity_) {
                break;
            }

            uint8_t code = encodeNibble(pcm[i]);
            if (!has_low_nibble_) {
                pending_byte_   = static_cast<uint8_t>(code & 0x0FU);
                has_low_nibble_ = true;
            } else {
                out_buf_[bytes_written_++] = static_cast<uint8_t>(pending_byte_ | ((code & 0x0FU) << 4));
                pending_byte_              = 0;
                has_low_nibble_            = false;
            }
            ++samples_encoded_;
            ++consumed;
        }
        return consumed;
    }

    size_t finish() {
        if (out_buf_ != nullptr && has_low_nibble_ && bytes_written_ < out_capacity_) {
            out_buf_[bytes_written_++] = pending_byte_;
            pending_byte_              = 0;
            has_low_nibble_            = false;
        }
        return bytes_written_;
    }

    size_t bytesWritten() const { return bytes_written_; }
    size_t samplesEncoded() const { return samples_encoded_; }
    size_t capacity() const { return out_capacity_; }
    bool   isFull() const { return initialized_ && !has_low_nibble_ && bytes_written_ >= out_capacity_; }

private:
    uint8_t encodeNibble(int16_t sample) {
        int32_t diff = static_cast<int32_t>(sample) - predictor_;
        uint8_t code = 0;
        if (diff < 0) {
            code = 8;
            diff = -diff;
        }

        int32_t step   = kImaStepTable[step_index_];
        int32_t vpdiff = step >> 3;
        if (diff >= step) {
            code |= 4;
            diff -= step;
            vpdiff += step;
        }
        step >>= 1;
        if (diff >= step) {
            code |= 2;
            diff -= step;
            vpdiff += step;
        }
        step >>= 1;
        if (diff >= step) {
            code |= 1;
            vpdiff += step;
        }

        if (code & 8) {
            predictor_ -= vpdiff;
        } else {
            predictor_ += vpdiff;
        }
        if (predictor_ > 32767) predictor_ = 32767;
        if (predictor_ < -32768) predictor_ = -32768;

        step_index_ += kImaIndexTable[code & 0x0FU];
        if (step_index_ < 0) step_index_ = 0;
        if (step_index_ > 88) step_index_ = 88;

        return code;
    }

    uint8_t* out_buf_         = nullptr;
    size_t   out_capacity_    = 0;
    size_t   bytes_written_   = 0;
    size_t   samples_encoded_ = 0;
    int32_t  predictor_       = 0;
    int32_t  step_index_      = 0;
    uint8_t  pending_byte_    = 0;
    bool     has_low_nibble_  = false;
    bool     initialized_     = false;
};

inline std::vector<int16_t> decodeImaAdpcm(const uint8_t* data, size_t len) {
    std::vector<int16_t> out;
    if (data == nullptr || len < ImaAdpcmStreamEncoder::HEADER_BYTES) {
        return out;
    }

    uint16_t raw_pred   = static_cast<uint16_t>(data[0]) | (static_cast<uint16_t>(data[1]) << 8);
    int32_t  predictor  = static_cast<int16_t>(raw_pred);
    int32_t  step_index = static_cast<int32_t>(data[2]);
    if (step_index < 0) step_index = 0;
    if (step_index > 88) step_index = 88;

    out.reserve(1 + (len - ImaAdpcmStreamEncoder::HEADER_BYTES) * 2);
    out.push_back(static_cast<int16_t>(predictor));

    auto decode_nibble = [&](uint8_t code) {
        int32_t step   = kImaStepTable[step_index];
        int32_t vpdiff = step >> 3;
        if (code & 4U) vpdiff += step;
        if (code & 2U) vpdiff += (step >> 1);
        if (code & 1U) vpdiff += (step >> 2);

        if (code & 8U) {
            predictor -= vpdiff;
        } else {
            predictor += vpdiff;
        }
        if (predictor > 32767) predictor = 32767;
        if (predictor < -32768) predictor = -32768;

        step_index += kImaIndexTable[code & 0x0FU];
        if (step_index < 0) step_index = 0;
        if (step_index > 88) step_index = 88;

        out.push_back(static_cast<int16_t>(predictor));
    };

    for (size_t i = ImaAdpcmStreamEncoder::HEADER_BYTES; i < len; ++i) {
        uint8_t packed = data[i];
        decode_nibble(static_cast<uint8_t>(packed & 0x0FU));
        decode_nibble(static_cast<uint8_t>((packed >> 4) & 0x0FU));
    }
    return out;
}

}  // namespace lyra
