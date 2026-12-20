"""Unit & mocked tests for voice_pipeline.py (WAV framing, Gemini STT, Ursa->Aoede->edge-tts cascade, ffmpeg PCM16)."""

from __future__ import annotations

import base64
import inspect
import io
import json
import struct
import wave
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from lyra_desktop.voice_pipeline import (
    DEFAULT_SAMPLE_RATE,
    LOCAL_NEURAL_TTS_VOICE,
    MAX_TTS_PCM_BYTES,
    VoicePipelineError,
    analyze_pcm16,
    convert_audio_to_pcm16,
    decode_ima_adpcm_to_pcm16,
    encode_pcm16_to_ima_adpcm,
    normalize_pcm16,
    pcm16_to_wav,
    synthesize_ursa_pcm16,
    transcribe_audio,
    voice_for_tts_model,
)


def _make_sine_pcm16(duration_sec: float = 0.1, sample_rate: int = 16000) -> bytes:
    num_samples = int(duration_sec * sample_rate)
    samples = [int(12000 * ((i % 32) / 31.0 - 0.5)) for i in range(num_samples)]
    return struct.pack(f"<{num_samples}h", *samples)


def test_pcm16_to_wav_headers_and_alignment() -> None:
    pcm = _make_sine_pcm16(0.05, sample_rate=16000)
    wav_bytes = pcm16_to_wav(pcm + b"\x7f", sample_rate=16000)
    assert wav_bytes[:4] == b"RIFF"

    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getsampwidth() == 2
        assert wf.getframerate() == 16000
        frames = wf.readframes(wf.getnframes())
        assert frames == pcm

    stats = analyze_pcm16(pcm)
    assert stats["samples"] == 800.0
    assert stats["rms"] > 0
    norm = normalize_pcm16(pcm)
    assert len(norm) == len(pcm)


def test_transcribe_audio_uses_x_goog_api_key_inline_wav_and_60s_timeout() -> None:
    assert inspect.signature(transcribe_audio).parameters["timeout_sec"].default == 60.0
    captured: dict[str, object] = {}

    def _stt_handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [{"text": "How many inches are in a foot?"}],
                        }
                    }
                ]
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(_stt_handler))
    pcm = _make_sine_pcm16(0.05)
    transcript = transcribe_audio(pcm, api_key="secret-gemini-key", is_wav=False, http_client=client)

    assert transcript == "How many inches are in a foot?"
    assert captured["url"] == "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent"
    assert captured["headers"]["x-goog-api-key"] == "secret-gemini-key"
    assert "secret-gemini-key" not in str(captured["url"])

    parts = captured["body"]["contents"][0]["parts"]
    inline = parts[1]["inlineData"]
    assert inline["mimeType"] == "audio/wav"
    decoded_wav = base64.b64decode(inline["data"])
    assert decoded_wav[:4] == b"RIFF"


def test_transcribe_audio_errors_and_empty_input() -> None:
    assert transcribe_audio(b"", api_key="k") == ""
    with pytest.raises(VoicePipelineError, match="API key"):
        transcribe_audio(b"\x00\x00", api_key="")

    def _err_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": {"message": "backend overloaded"}})

    client = httpx.Client(transport=httpx.MockTransport(_err_handler))
    with pytest.raises(VoicePipelineError, match="HTTP 500"):
        transcribe_audio(b"\x00\x00\x01\x00", api_key="k", http_client=client)

    # Automatic fallback on HTTP 404 to next model
    called_urls: list[str] = []

    def _fallback_handler(request: httpx.Request) -> httpx.Response:
        called_urls.append(str(request.url))
        if "gemini-3.5-flash-lite" in str(request.url):
            return httpx.Response(404, json={"error": {"message": "not found"}})
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": "fallback ok"}]}}]},
        )

    fb_client = httpx.Client(transport=httpx.MockTransport(_fallback_handler))
    assert transcribe_audio(b"\x00\x00\x01\x00", api_key="k", http_client=fb_client) == "fallback ok"
    assert len(called_urls) == 2
    assert "gemini-3.5-flash-lite" in called_urls[0]
    assert "gemini-4-helium" in called_urls[1]


def test_convert_audio_to_pcm16_with_ffmpeg_and_cap() -> None:
    pcm_24k = _make_sine_pcm16(0.2, sample_rate=24000)
    wav_24k = pcm16_to_wav(pcm_24k, sample_rate=24000)

    pcm_16k = convert_audio_to_pcm16(wav_24k, mime_type="audio/wav", sample_rate=DEFAULT_SAMPLE_RATE)
    assert len(pcm_16k) > 0
    assert len(pcm_16k) % 2 == 0
    assert 5500 <= len(pcm_16k) <= 7200

    capped = convert_audio_to_pcm16(wav_24k, mime_type="audio/wav", max_bytes=1001)
    assert len(capped) == 1000
    assert MAX_TTS_PCM_BYTES == 384000


def test_voice_mapping_for_gemini3_ursa_and_gemini25_aoede() -> None:
    assert voice_for_tts_model("gemini-3.8-flash-lite-tts") == "Ursa"
    assert voice_for_tts_model("gemini-3.8-flash-tts") == "Ursa"
    assert voice_for_tts_model("gemini-3.1-flash-tts-preview") == "Ursa"
    assert voice_for_tts_model("gemini-2.5-flash-preview-tts") == "Aoede"
    assert voice_for_tts_model("gemini-2.5-pro-preview-tts") == "Aoede"


def test_synthesize_ursa_pcm16_contract_and_ffmpeg_decode() -> None:
    sample_wav = pcm16_to_wav(_make_sine_pcm16(0.1, sample_rate=24000), sample_rate=24000)
    sample_b64 = base64.b64encode(sample_wav).decode("ascii")
    captured: dict[str, object] = {}

    def _tts_handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "inlineData": {
                                        "mimeType": "audio/wav",
                                        "data": sample_b64,
                                    }
                                }
                            ]
                        }
                    }
                ]
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(_tts_handler))
    pcm_out = synthesize_ursa_pcm16("There are 12 inches in a foot!", api_key="secret-tts-key", http_client=client)

    assert len(pcm_out) > 0
    assert len(pcm_out) <= MAX_TTS_PCM_BYTES
    assert len(pcm_out) % 2 == 0
    assert (
        captured["url"]
        == "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash-lite-tts:generateContent"
    )
    assert captured["headers"]["x-goog-api-key"] == "secret-tts-key"
    gen_cfg = captured["body"]["generationConfig"]
    assert gen_cfg["responseModalities"] == ["AUDIO"]
    assert gen_cfg["speechConfig"]["voiceConfig"]["prebuiltVoiceConfig"]["voiceName"] == "Ursa"


def test_synthesize_cascades_gemini3_ursa_to_gemini25_aoede_on_400_404_429() -> None:
    sample_wav = pcm16_to_wav(_make_sine_pcm16(0.08, sample_rate=24000), sample_rate=24000)
    sample_b64 = base64.b64encode(sample_wav).decode("ascii")
    calls: list[tuple[str, str]] = []
    tier_events: list[tuple[str, str]] = []

    def _cascade_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        body = json.loads(request.content.decode("utf-8"))
        voice = body["generationConfig"]["speechConfig"]["voiceConfig"]["prebuiltVoiceConfig"]["voiceName"]
        calls.append((url, voice))
        if "gemini-3.8-flash-lite-tts" in url:
            return httpx.Response(429, json={"error": {"message": "Quota exceeded (10/day)"}})
        if "gemini-3.8-flash-tts" in url:
            return httpx.Response(429, json={"error": {"message": "Quota exceeded"}})
        if "gemini-3.1-flash-tts-preview" in url:
            return httpx.Response(429, json={"error": {"message": "Quota exceeded"}})
        if "gemini-2.5-flash-preview-tts" in url:
            return httpx.Response(400, json={"error": {"message": "Transient bad request"}})
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [{"inlineData": {"mimeType": "audio/wav", "data": sample_b64}}]
                        }
                    }
                ]
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(_cascade_handler))
    pcm_out = synthesize_ursa_pcm16(
        "Stars twinkle due to Earth's atmosphere.",
        api_key="k",
        http_client=client,
        on_tier_event=lambda t, o, _d: tier_events.append((t, o)),
    )
    assert len(pcm_out) > 0
    assert len(calls) == 5
    # Gemini 3 models use Ursa; Gemini 2.5 models map automatically to Aoede
    assert calls[0][1] == "Ursa" and "gemini-3.8-flash-lite-tts" in calls[0][0]
    assert calls[1][1] == "Ursa" and "gemini-3.8-flash-tts" in calls[1][0]
    assert calls[2][1] == "Ursa" and "gemini-3.1-flash-tts-preview" in calls[2][0]
    assert calls[3][1] == "Aoede" and "gemini-2.5-flash-preview-tts" in calls[3][0]
    assert calls[4][1] == "Aoede" and "gemini-2.5-pro-preview-tts" in calls[4][0]
    assert ("tts_ursa", "cooldown") in tier_events
    assert ("tts_aoede", "ready") in tier_events


def test_synthesize_falls_back_to_local_neural_edge_tts_when_all_gemini_429(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sample_wav = pcm16_to_wav(_make_sine_pcm16(0.08, sample_rate=24000), sample_rate=24000)

    def _all_429(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"error": {"message": "Quota exhausted"}})

    edge_cmds: list[list[str]] = []
    real_run = __import__("subprocess").run

    def _fake_subprocess_run(cmd: list[str], **kwargs: object):
        if "edge-tts" in " ".join(cmd):
            edge_cmds.append(cmd)
            out_idx = cmd.index("--write-media") + 1
            Path(cmd[out_idx]).write_bytes(sample_wav)
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        return real_run(cmd, **kwargs)

    monkeypatch.setattr("lyra_desktop.voice_pipeline.find_local_tts_command", lambda: ["/usr/bin/uvx", "--from", "edge-tts", "edge-tts"])
    monkeypatch.setattr("lyra_desktop.voice_pipeline.subprocess.run", _fake_subprocess_run)

    tier_events: list[tuple[str, str]] = []
    client = httpx.Client(transport=httpx.MockTransport(_all_429))
    pcm_out = synthesize_ursa_pcm16(
        "Never going silent!",
        api_key="k",
        http_client=client,
        on_tier_event=lambda t, o, _d: tier_events.append((t, o)),
    )
    assert len(pcm_out) > 0
    assert len(edge_cmds) == 1
    assert "--voice" in edge_cmds[0]
    assert LOCAL_NEURAL_TTS_VOICE in edge_cmds[0]
    assert ("tts_ursa", "cooldown") in tier_events
    assert ("tts_aoede", "cooldown") in tier_events
    assert ("tts_local", "ready") in tier_events

    # skip_gemini_tts=True jumps straight to local neural TTS without hitting Gemini HTTP
    edge_cmds.clear()
    pcm_cap = synthesize_ursa_pcm16("Cap active fallback", api_key="k", http_client=client, skip_gemini_tts=True)
    assert len(pcm_cap) > 0
    assert len(edge_cmds) == 1


def test_ima_adpcm_encode_decode_roundtrip_fidelity() -> None:
    import math

    # 16 kHz 440 Hz sine wave (0.25s = 4000 samples = 8000 bytes PCM16)
    num_samples = 4000
    orig = [int(16000 * math.sin(2.0 * math.pi * 440.0 * i / 16000.0)) for i in range(num_samples)]
    pcm_in = struct.pack(f"<{num_samples}h", *orig)

    adpcm = encode_pcm16_to_ima_adpcm(pcm_in)
    # 4-byte header + ceil((4000 - 1) / 2) = 2004 bytes (~4x compression!)
    assert len(adpcm) == 4 + (num_samples // 2)

    pcm_out = decode_ima_adpcm_to_pcm16(adpcm)
    decoded = struct.unpack(f"<{len(pcm_out) // 2}h", pcm_out)
    assert decoded[0] == orig[0]
    assert len(decoded) >= num_samples

    # Verify high SNR (> 25 dB) on decoded 440 Hz sine wave
    signal_power = sum(x * x for x in orig)
    noise_power = sum((orig[i] - decoded[i]) ** 2 for i in range(num_samples))
    snr_db = 10.0 * math.log10(signal_power / max(1, noise_power))
    assert snr_db > 25.0

    with pytest.raises(VoicePipelineError, match="too short"):
        decode_ima_adpcm_to_pcm16(b"\x00\x01")


def test_transcribe_audio_compresses_long_clip_to_mp3() -> None:
    # 16 seconds of 16kHz PCM16 (> 15s threshold -> compressed via ffmpeg to 32k mono audio/mpeg)
    long_pcm = _make_sine_pcm16(16.0, sample_rate=16000)
    captured: dict[str, object] = {}

    def _stt_handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": "Long voice note transcribed."}]}}]},
        )

    client = httpx.Client(transport=httpx.MockTransport(_stt_handler))
    transcript = transcribe_audio(long_pcm, api_key="k", is_wav=False, http_client=client)
    assert transcript == "Long voice note transcribed."
    inline = captured["body"]["contents"][0]["parts"][1]["inlineData"]
    assert inline["mimeType"] == "audio/mpeg"
    mp3_bytes = base64.b64decode(inline["data"])
    # 16s @ 32kbps MP3 is ~64 KB vs 512 KB raw WAV!
    assert 10_000 < len(mp3_bytes) < 120_000
