package com.lyracharm.companion.audio

import java.io.ByteArrayOutputStream

/**
 * Standard DVI / IMA 4-bit ADPCM codec (16 kHz mono) matching
 * `firmware/include/lyra_adpcm.hpp` and `desktop/lyra_desktop/voice_pipeline.py` bit-for-bit.
 *
 * Wire format:
 *  - 4-byte header: int16 LE init_predictor (first sample), uint8 init_index (0), uint8 reserved (0)
 *  - Body: packed 4-bit nibbles (low nibble first, high nibble second)
 */
object ImaAdpcmCodec {

    const val HEADER_BYTES = 4

    private val INDEX_TABLE = intArrayOf(
        -1, -1, -1, -1, 2, 4, 6, 8,
        -1, -1, -1, -1, 2, 4, 6, 8
    )

    private val STEP_TABLE = intArrayOf(
        7, 8, 9, 10, 11, 12, 13, 14, 16, 17,
        19, 21, 23, 25, 28, 31, 34, 37, 41, 45,
        50, 55, 60, 66, 73, 80, 88, 97, 107, 118,
        130, 143, 157, 173, 190, 209, 230, 253, 279, 307,
        337, 371, 408, 449, 494, 544, 598, 658, 724, 796,
        876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066,
        2272, 2499, 2749, 3024, 3327, 3660, 4026, 4428, 4871, 5358,
        5894, 6484, 7132, 7845, 8630, 9493, 10442, 11487, 12635, 13899,
        15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794, 32767
    )

    fun encodePcm16Le(pcm16Bytes: ByteArray, maxOutputBytes: Int = 120_000): ByteArray {
        val sampleCount = pcm16Bytes.size / 2
        if (sampleCount <= 0) return ByteArray(0)

        fun sampleAt(idx: Int): Int {
            val lo = pcm16Bytes[idx * 2].toInt() and 0xFF
            val hi = pcm16Bytes[idx * 2 + 1].toInt()
            return (hi shl 8) or lo
        }

        val out = ByteArrayOutputStream(minOf(maxOutputBytes, HEADER_BYTES + sampleCount / 2 + 1))
        var predictor = sampleAt(0)
        var stepIndex = 0

        out.write(predictor and 0xFF)
        out.write((predictor ushr 8) and 0xFF)
        out.write(0)
        out.write(0)

        var pending = 0
        var hasLow = false

        for (i in 1 until sampleCount) {
            if (!hasLow && out.size() >= maxOutputBytes) break
            val sample = sampleAt(i)
            var diff = sample - predictor
            var code = 0
            if (diff < 0) {
                code = 8
                diff = -diff
            }

            var step = STEP_TABLE[stepIndex]
            var vpdiff = step ushr 3
            if (diff >= step) {
                code = code or 4
                diff -= step
                vpdiff += step
            }
            step = step ushr 1
            if (diff >= step) {
                code = code or 2
                diff -= step
                vpdiff += step
            }
            step = step ushr 1
            if (diff >= step) {
                code = code or 1
                vpdiff += step
            }

            predictor = if ((code and 8) != 0) predictor - vpdiff else predictor + vpdiff
            if (predictor > 32767) predictor = 32767
            if (predictor < -32768) predictor = -32768

            stepIndex += INDEX_TABLE[code and 0x0F]
            if (stepIndex < 0) stepIndex = 0
            if (stepIndex > 88) stepIndex = 88

            if (!hasLow) {
                pending = code and 0x0F
                hasLow = true
            } else {
                out.write(pending or ((code and 0x0F) shl 4))
                pending = 0
                hasLow = false
            }
        }
        if (hasLow && out.size() < maxOutputBytes) {
            out.write(pending)
        }
        return out.toByteArray()
    }

    fun decodeToPcm16Le(adpcm: ByteArray): ByteArray {
        if (adpcm.size < HEADER_BYTES) return ByteArray(0)
        val lo0 = adpcm[0].toInt() and 0xFF
        val hi0 = adpcm[1].toInt()
        var predictor = (hi0 shl 8) or lo0
        var stepIndex = (adpcm[2].toInt() and 0xFF).coerceIn(0, 88)

        val out = ByteArrayOutputStream((1 + (adpcm.size - HEADER_BYTES) * 2) * 2)
        fun emit(s: Int) {
            out.write(s and 0xFF)
            out.write((s ushr 8) and 0xFF)
        }
        emit(predictor)

        fun decodeNibble(code: Int) {
            val step = STEP_TABLE[stepIndex]
            var vpdiff = step ushr 3
            if ((code and 4) != 0) vpdiff += step
            if ((code and 2) != 0) vpdiff += (step ushr 1)
            if ((code and 1) != 0) vpdiff += (step ushr 2)

            predictor = if ((code and 8) != 0) predictor - vpdiff else predictor + vpdiff
            if (predictor > 32767) predictor = 32767
            if (predictor < -32768) predictor = -32768

            stepIndex = (stepIndex + INDEX_TABLE[code and 0x0F]).coerceIn(0, 88)
            emit(predictor)
        }

        for (i in HEADER_BYTES until adpcm.size) {
            val packed = adpcm[i].toInt() and 0xFF
            decodeNibble(packed and 0x0F)
            decodeNibble((packed ushr 4) and 0x0F)
        }
        return out.toByteArray()
    }
}
