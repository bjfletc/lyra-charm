package com.lyracharm.companion.audio

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.PI
import kotlin.math.log10
import kotlin.math.sin

class ImaAdpcmCodecTest {

    @Test
    fun roundTripSineWavePreservesHeaderAndHighSnr() {
        val sampleCount = 1601 // 100ms @ 16kHz (odd so exact nibble count)
        val pcm = ByteArray(sampleCount * 2)
        for (i in 0 until sampleCount) {
            val s = (12000.0 * sin(2.0 * PI * 440.0 * i / 16000.0)).toInt().coerceIn(-32768, 32767)
            pcm[i * 2] = (s and 0xFF).toByte()
            pcm[i * 2 + 1] = ((s ushr 8) and 0xFF).toByte()
        }

        val adpcm = ImaAdpcmCodec.encodePcm16Le(pcm)
        assertEquals(ImaAdpcmCodec.HEADER_BYTES + (sampleCount - 1) / 2, adpcm.size)

        val decoded = ImaAdpcmCodec.decodeToPcm16Le(adpcm)
        assertEquals(pcm.size, decoded.size)

        var sigPow = 0.0
        var errPow = 0.0
        for (i in 0 until sampleCount) {
            val orig = ((pcm[i * 2 + 1].toInt() shl 8) or (pcm[i * 2].toInt() and 0xFF)).toDouble()
            val dec = ((decoded[i * 2 + 1].toInt() shl 8) or (decoded[i * 2].toInt() and 0xFF)).toDouble()
            sigPow += orig * orig
            errPow += (orig - dec) * (orig - dec)
        }
        val snrDb = 10.0 * log10(sigPow / (errPow + 1e-9))
        assertTrue("Expected SNR > 24 dB, got $snrDb dB", snrDb > 24.0)
    }
}
