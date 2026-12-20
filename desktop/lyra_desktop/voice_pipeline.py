"""Voice STT (Gemini 3.5 Flash Lite) and multi-tier TTS (Ursa -> Aoede -> Local Neural edge-tts) pipeline."""

from __future__ import annotations

import array
import base64
import io
import logging
import math
import os
import re
import shutil
import struct
import subprocess
import tempfile
import wave
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from .logging_setup import log_event

DEFAULT_STT_MODEL = "gemini-3.5-flash-lite"
STT_FALLBACK_MODELS: tuple[str, ...] = (
    "gemini-3.5-flash-lite",
    "gemini-4-helium",
    "gemini-2.5-flash",
)

DEFAULT_TTS_MODEL = "gemini-3.8-flash-lite-tts"
TTS_GEMINI3_MODELS: tuple[str, ...] = (
    "gemini-3.8-flash-lite-tts",
    "gemini-3.8-flash-tts",
    "gemini-3.1-flash-tts-preview",
)
TTS_GEMINI25_MODELS: tuple[str, ...] = (
    "gemini-2.5-flash-preview-tts",
    "gemini-2.5-pro-preview-tts",
)
TTS_FALLBACK_MODELS: tuple[str, ...] = TTS_GEMINI3_MODELS + TTS_GEMINI25_MODELS

DEFAULT_TTS_VOICE = "Ursa"
GEMINI25_TTS_VOICE = "Aoede"
LOCAL_NEURAL_TTS_VOICE = "en-US-AvaMultilingualNeural"

DEFAULT_SAMPLE_RATE = 16000
MAX_TTS_PCM_SECONDS = 12
MAX_TTS_PCM_BYTES = DEFAULT_SAMPLE_RATE * 2 * MAX_TTS_PCM_SECONDS  # 384,000 bytes
STT_MP3_THRESHOLD_SEC = 15.0

IMA_ADPCM_HEADER_BYTES = 4
IMA_INDEX_TABLE: tuple[int, ...] = (
    -1, -1, -1, -1, 2, 4, 6, 8,
    -1, -1, -1, -1, 2, 4, 6, 8,
)
IMA_STEP_TABLE: tuple[int, ...] = (
    7, 8, 9, 10, 11, 12, 13, 14, 16, 17,
    19, 21, 23, 25, 28, 31, 34, 37, 41, 45,
    50, 55, 60, 66, 73, 80, 88, 97, 107, 118,
    130, 143, 157, 173, 190, 209, 230, 253, 279, 307,
    337, 371, 408, 449, 494, 544, 598, 658, 724, 796,
    876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066,
    2272, 2499, 2749, 3024, 3327, 3660, 4026, 4428, 4871, 5358,
    5894, 6484, 7132, 7845, 8630, 9493, 10442, 11487, 12635, 13899,
    15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794, 32767,
)

STT_PROMPT = (
    "Transcribe the spoken audio verbatim for a pocket voice assistant receiving questions "
    "and commands (such as 'set a timer for 45 seconds' or 'cancel the timer'). "
    "Pay close attention to spoken numbers after 'for' and never duplicate 'for' as a leading "
    "digit '4' (e.g. transcribe 'for 45 seconds', not 'for 445 seconds'). "
    "Return ONLY the plain transcript text. If silent or unintelligible, return empty string."
)

_RATE_RE = re.compile(r"rate=(\d+)")


class VoicePipelineError(RuntimeError):
    """Raised when audio transcription, TTS synthesis, or ffmpeg conversion fails."""


def voice_for_tts_model(model: str, preferred_voice: str = DEFAULT_TTS_VOICE) -> str:
    """Map Gemini 3 TTS models to Ursa and Gemini 2.5 TTS models to Aoede."""
    if model in TTS_GEMINI25_MODELS or model.startswith("gemini-2.5-"):
        return GEMINI25_TTS_VOICE
    return preferred_voice or DEFAULT_TTS_VOICE


def tts_tier_for_model(model: str) -> str:
    """Return the availability tier key ('tts_ursa' or 'tts_aoede') for a Gemini TTS model."""
    if model in TTS_GEMINI25_MODELS or model.startswith("gemini-2.5-"):
        return "tts_aoede"
    return "tts_ursa"


def find_local_tts_command() -> list[str] | None:
    """Locate local neural edge-tts runner (`edge-tts` or `uvx --from edge-tts edge-tts`)."""
    edge_bin = shutil.which("edge-tts")
    if edge_bin and os.access(edge_bin, os.X_OK):
        return [edge_bin]
    uvx_bin = shutil.which("uvx")
    if uvx_bin and os.access(uvx_bin, os.X_OK):
        return [uvx_bin, "--from", "edge-tts", "edge-tts"]
    local_uvx = Path.home() / ".local" / "bin" / "uvx"
    if local_uvx.is_file() and os.access(local_uvx, os.X_OK):
        return [str(local_uvx), "--from", "edge-tts", "edge-tts"]
    return None


def analyze_pcm16(pcm_bytes: bytes) -> dict[str, float]:
    """Return sample_count, duration_ms, rms, and peak for 16kHz 16-bit LE mono PCM."""
    aligned = pcm_bytes[: len(pcm_bytes) - (len(pcm_bytes) % 2)]
    if not aligned:
        return {"samples": 0.0, "duration_ms": 0.0, "rms": 0.0, "peak": 0.0}
    samples = array.array("h")
    samples.frombytes(aligned)
    n = len(samples)
    if n == 0:
        return {"samples": 0.0, "duration_ms": 0.0, "rms": 0.0, "peak": 0.0}
    mean = sum(samples) / n
    sq_sum = 0.0
    peak = 0.0
    for s in samples:
        v = s - mean
        av = abs(v)
        if av > peak:
            peak = av
        sq_sum += v * v
    rms = math.sqrt(sq_sum / n)
    return {
        "samples": float(n),
        "duration_ms": round((n * 1000.0) / DEFAULT_SAMPLE_RATE, 1),
        "rms": round(rms, 1),
        "peak": round(peak, 1),
    }


def normalize_pcm16(
    pcm_bytes: bytes,
    *,
    target_peak: float = 24000.0,
    min_signal_peak: float = 120.0,
    max_gain: float = 24.0,
) -> bytes:
    """Remove DC offset and apply bounded peak AGC so quiet MEMS mic audio transcribes reliably."""
    aligned = pcm_bytes[: len(pcm_bytes) - (len(pcm_bytes) % 2)]
    if not aligned:
        return b""
    samples = array.array("h")
    samples.frombytes(aligned)
    n = len(samples)
    if n == 0:
        return b""
    mean = sum(samples) / n
    peak = max(abs(s - mean) for s in samples)
    if peak < min_signal_peak:
        gain = 1.0
    else:
        gain = min(max_gain, target_peak / peak)
        if gain < 1.0:
            gain = 1.0
    out = array.array("h")
    for s in samples:
        val = int(round((s - mean) * gain))
        if val > 32767:
            val = 32767
        elif val < -32768:
            val = -32768
        out.append(val)
    return out.tobytes()


def decode_ima_adpcm_to_pcm16(data: bytes) -> bytes:
    """Decode Lyra's 16 kHz mono 4-bit IMA-ADPCM stream (4B header + low/high nibbles) to s16le PCM."""
    if not data or len(data) < IMA_ADPCM_HEADER_BYTES:
        raise VoicePipelineError("IMA-ADPCM payload is too short (expected at least 4-byte header).")

    predictor, init_index, _reserved = struct.unpack_from("<hBB", data, 0)
    step_index = 0 if init_index < 0 else (88 if init_index > 88 else init_index)

    step_table = IMA_STEP_TABLE
    index_table = IMA_INDEX_TABLE
    out = array.array("h")
    append = out.append
    append(predictor)

    for packed in data[IMA_ADPCM_HEADER_BYTES:]:
        for code in (packed & 0x0F, (packed >> 4) & 0x0F):
            step = step_table[step_index]
            vpdiff = step >> 3
            if code & 4:
                vpdiff += step
            if code & 2:
                vpdiff += step >> 1
            if code & 1:
                vpdiff += step >> 2

            if code & 8:
                predictor -= vpdiff
            else:
                predictor += vpdiff
            if predictor > 32767:
                predictor = 32767
            elif predictor < -32768:
                predictor = -32768

            step_index += index_table[code]
            if step_index < 0:
                step_index = 0
            elif step_index > 88:
                step_index = 88

            append(predictor)

    return out.tobytes()


def encode_pcm16_to_ima_adpcm(pcm_bytes: bytes) -> bytes:
    """Encode 16-bit LE mono PCM bytes into Lyra's 4-bit IMA-ADPCM wire format (matches lyra_adpcm.hpp)."""
    aligned = pcm_bytes[: len(pcm_bytes) - (len(pcm_bytes) % 2)]
    if not aligned:
        return b""
    samples = array.array("h")
    samples.frombytes(aligned)
    if not samples:
        return b""

    step_table = IMA_STEP_TABLE
    index_table = IMA_INDEX_TABLE
    predictor = int(samples[0])
    step_index = 0
    out = bytearray(struct.pack("<hBB", predictor, 0, 0))

    pending_byte = 0
    has_low = False
    for sample in samples[1:]:
        diff = int(sample) - predictor
        code = 0
        if diff < 0:
            code = 8
            diff = -diff

        step = step_table[step_index]
        vpdiff = step >> 3
        if diff >= step:
            code |= 4
            diff -= step
            vpdiff += step
        step >>= 1
        if diff >= step:
            code |= 2
            diff -= step
            vpdiff += step
        step >>= 1
        if diff >= step:
            code |= 1
            vpdiff += step

        if code & 8:
            predictor -= vpdiff
        else:
            predictor += vpdiff
        if predictor > 32767:
            predictor = 32767
        elif predictor < -32768:
            predictor = -32768

        step_index += index_table[code & 0x0F]
        if step_index < 0:
            step_index = 0
        elif step_index > 88:
            step_index = 88

        if not has_low:
            pending_byte = code & 0x0F
            has_low = True
        else:
            out.append(pending_byte | ((code & 0x0F) << 4))
            pending_byte = 0
            has_low = False

    if has_low:
        out.append(pending_byte)
    return bytes(out)


def encode_audio_to_mp3(
    audio_bytes: bytes,
    *,
    is_wav: bool = False,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    bitrate: str = "32k",
    ffmpeg_bin: str | None = None,
    timeout_sec: float = 30.0,
) -> bytes | None:
    """Compress raw PCM16 or WAV bytes to compact mono MP3 via ffmpeg; returns None if unavailable."""
    ffmpeg_path = ffmpeg_bin or shutil.which("ffmpeg")
    if not ffmpeg_path or not audio_bytes:
        return None
    cmd = [ffmpeg_path, "-hide_banner", "-loglevel", "error"]
    if not is_wav:
        cmd.extend(["-f", "s16le", "-ar", str(int(sample_rate)), "-ac", "1"])
    cmd.extend(["-i", "pipe:0", "-c:a", "libmp3lame", "-ac", "1", "-b:a", bitrate, "-f", "mp3", "pipe:1"])
    try:
        proc = subprocess.run(
            cmd,
            input=audio_bytes,
            capture_output=True,
            timeout=timeout_sec,
            check=False,
        )
    except Exception:
        return None
    if proc.returncode != 0 or not proc.stdout:
        return None
    return proc.stdout


def _estimate_wav_duration_sec(wav_bytes: bytes, fallback_rate: int = DEFAULT_SAMPLE_RATE) -> float:
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            fr = wf.getframerate()
            if fr > 0:
                return wf.getnframes() / float(fr)
    except Exception:
        pass
    return len(wav_bytes) / float(max(1, fallback_rate * 2))


def pcm16_to_wav(pcm_bytes: bytes, sample_rate: int = DEFAULT_SAMPLE_RATE) -> bytes:
    """Wrap raw 16-bit signed little-endian mono PCM bytes into a standard WAV container."""
    if sample_rate <= 0:
        raise ValueError("sample_rate must be positive.")
    aligned = pcm_bytes[: len(pcm_bytes) - (len(pcm_bytes) % 2)]
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sample_rate))
        wf.writeframes(aligned)
    return buf.getvalue()


def _extract_gemini_error(resp: httpx.Response) -> str:
    detail = resp.text[:240]
    try:
        data = resp.json()
        if isinstance(data, dict):
            err = data.get("error")
            if isinstance(err, dict) and err.get("message"):
                detail = str(err["message"])
    except Exception:
        pass
    return detail


def transcribe_audio(
    audio_bytes: bytes,
    api_key: str,
    is_wav: bool = False,
    *,
    model: str | None = None,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    http_client: httpx.Client | None = None,
    timeout_sec: float = 60.0,
) -> str:
    """Transcribe 16kHz mono PCM or WAV bytes using Gemini generateContent (MP3-compressed if > 15s)."""
    if not audio_bytes:
        return ""
    cleaned_key = (api_key or "").strip()
    if not cleaned_key:
        raise VoicePipelineError("Gemini API key is required for voice transcription.")

    mime_type = "audio/wav"
    if is_wav:
        duration_sec = _estimate_wav_duration_sec(audio_bytes, fallback_rate=sample_rate)
        payload_bytes = audio_bytes
        if duration_sec > STT_MP3_THRESHOLD_SEC:
            mp3_bytes = encode_audio_to_mp3(audio_bytes, is_wav=True, sample_rate=sample_rate)
            if mp3_bytes:
                payload_bytes = mp3_bytes
                mime_type = "audio/mpeg"
    else:
        normalized_pcm = normalize_pcm16(audio_bytes)
        duration_sec = (len(normalized_pcm) / 2.0) / float(max(1, sample_rate))
        if duration_sec > STT_MP3_THRESHOLD_SEC:
            mp3_bytes = encode_audio_to_mp3(normalized_pcm, is_wav=False, sample_rate=sample_rate)
            if mp3_bytes:
                payload_bytes = mp3_bytes
                mime_type = "audio/mpeg"
            else:
                payload_bytes = pcm16_to_wav(normalized_pcm, sample_rate=sample_rate)
        else:
            payload_bytes = pcm16_to_wav(normalized_pcm, sample_rate=sample_rate)

    audio_b64 = base64.b64encode(payload_bytes).decode("ascii")

    models_to_try: tuple[str, ...] = (model.strip(),) if (model and model.strip()) else STT_FALLBACK_MODELS
    headers = {"x-goog-api-key": cleaned_key}
    body = {
        "contents": [
            {
                "role": "user",
                "parts": [
                    {"text": STT_PROMPT},
                    {
                        "inlineData": {
                            "mimeType": mime_type,
                            "data": audio_b64,
                        }
                    },
                ],
            }
        ]
    }

    client = http_client or httpx.Client(timeout=timeout_sec)
    close_after = http_client is None
    resp: httpx.Response | None = None
    last_detail = ""
    try:
        for idx, candidate_model in enumerate(models_to_try):
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{candidate_model}:generateContent"
            try:
                resp = client.post(url, headers=headers, json=body)
            except Exception as exc:
                log_event("voice.stt", logging.WARNING, f"Gemini STT request failed: {exc}", event="voice.stt_error")
                raise VoicePipelineError(f"Gemini STT request failed: {exc}") from exc

            if resp.status_code in (404, 429, 500, 502, 503) and idx + 1 < len(models_to_try):
                last_detail = _extract_gemini_error(resp)
                log_event(
                    "voice.stt",
                    logging.INFO,
                    f"STT model '{candidate_model}' returned HTTP {resp.status_code}, falling back to '{models_to_try[idx + 1]}'",
                    event="voice.stt_fallback",
                )
                continue
            break
    finally:
        if close_after:
            client.close()

    if resp is None:
        raise VoicePipelineError(f"Gemini STT failed: {last_detail or 'no response'}")

    if resp.status_code >= 400:
        detail = _extract_gemini_error(resp)
        log_event(
            "voice.stt",
            logging.WARNING,
            f"Gemini STT HTTP {resp.status_code}: {detail}",
            event="voice.stt_http_error",
            status_code=resp.status_code,
        )
        raise VoicePipelineError(f"Gemini STT error (HTTP {resp.status_code}): {detail}")

    try:
        data = resp.json()
    except Exception as exc:
        raise VoicePipelineError(f"Invalid JSON from Gemini STT: {exc}") from exc

    parts_out: list[str] = []
    candidates = data.get("candidates") if isinstance(data, dict) else None
    if isinstance(candidates, list) and candidates:
        content = candidates[0].get("content") if isinstance(candidates[0], dict) else None
        parts = content.get("parts") if isinstance(content, dict) else None
        if isinstance(parts, list):
            for part in parts:
                if isinstance(part, dict) and part.get("text"):
                    parts_out.append(str(part["text"]))

    return " ".join(" ".join(parts_out).split()).strip()


def convert_audio_to_pcm16(
    audio_bytes: bytes,
    *,
    mime_type: str = "audio/wav",
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    max_bytes: int = MAX_TTS_PCM_BYTES,
    ffmpeg_bin: str | None = None,
    timeout_sec: float = 15.0,
) -> bytes:
    """Convert WAV, MP3, or audio/L16 bytes to 16kHz 16-bit LE mono raw PCM via ffmpeg (<= max_bytes)."""
    if not audio_bytes:
        return b""

    ffmpeg_path = ffmpeg_bin or shutil.which("ffmpeg") or "ffmpeg"
    lower_mime = (mime_type or "").lower()
    is_raw_l16 = (not audio_bytes[:4] == b"RIFF") and ("audio/l16" in lower_mime or "pcm" in lower_mime)

    cmd = [ffmpeg_path, "-hide_banner", "-loglevel", "error"]
    if is_raw_l16:
        rate_match = _RATE_RE.search(lower_mime)
        in_rate = rate_match.group(1) if rate_match else "24000"
        cmd.extend(["-f", "s16le", "-ar", in_rate, "-ac", "1"])
    cmd.extend(
        [
            "-i",
            "pipe:0",
            "-f",
            "s16le",
            "-ac",
            "1",
            "-ar",
            str(int(sample_rate)),
            "pipe:1",
        ]
    )

    try:
        proc = subprocess.run(
            cmd,
            input=audio_bytes,
            capture_output=True,
            timeout=timeout_sec,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise VoicePipelineError(f"ffmpeg conversion timed out after {timeout_sec:.0f}s.") from exc
    except OSError as exc:
        raise VoicePipelineError(f"Failed to invoke ffmpeg ({ffmpeg_path}): {exc}") from exc

    if proc.returncode != 0:
        err = (proc.stderr or b"").decode("utf-8", errors="replace").strip()
        raise VoicePipelineError(f"ffmpeg failed (rc={proc.returncode}): {err or 'unknown error'}")

    pcm = proc.stdout or b""
    limit = max(0, (int(max_bytes) // 2) * 2)
    if limit and len(pcm) > limit:
        pcm = pcm[:limit]
    if len(pcm) % 2:
        pcm = pcm[:-1]
    return pcm


def synthesize_local_neural_pcm16(
    text: str,
    *,
    voice_name: str = LOCAL_NEURAL_TTS_VOICE,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    max_bytes: int = MAX_TTS_PCM_BYTES,
    timeout_sec: float = 25.0,
) -> bytes:
    """Synthesize speech locally via `uvx --from edge-tts edge-tts` + `ffmpeg` -> 16kHz mono PCM16 (<= 12s)."""
    cleaned_text = " ".join((text or "").split()).strip()
    if not cleaned_text:
        return b""

    runner = find_local_tts_command()
    if not runner:
        raise VoicePipelineError("Local neural TTS unavailable (`edge-tts` / `uvx` not found).")

    fd, tmp_name = tempfile.mkstemp(prefix="lyra-edge-tts-", suffix=".mp3")
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        cmd = [
            *runner,
            "--voice",
            voice_name,
            "--text",
            cleaned_text,
            "--write-media",
            str(tmp_path),
        ]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout_sec,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise VoicePipelineError(f"Local neural TTS timed out after {timeout_sec:.0f}s.") from exc
        except OSError as exc:
            raise VoicePipelineError(f"Failed to launch local neural TTS: {exc}") from exc

        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()[:240] or f"exit code {proc.returncode}"
            raise VoicePipelineError(f"Local neural TTS failed (rc={proc.returncode}): {err}")

        if not tmp_path.is_file() or tmp_path.stat().st_size == 0:
            raise VoicePipelineError("Local neural TTS wrote empty media output.")

        mp3_bytes = tmp_path.read_bytes()
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass

    pcm = convert_audio_to_pcm16(
        mp3_bytes,
        mime_type="audio/mpeg",
        sample_rate=sample_rate,
        max_bytes=max_bytes,
    )
    if not pcm:
        raise VoicePipelineError("Local neural TTS conversion produced empty PCM.")
    log_event(
        "voice.tts",
        logging.INFO,
        f"Synthesized {len(pcm)} bytes via local neural TTS ({voice_name})",
        event="voice.tts_local_ok",
        voice=voice_name,
    )
    return pcm


def _extract_inline_audio(data: Any) -> tuple[bytes, str]:
    """Extract decoded audio bytes and MIME type from a Gemini TTS generateContent payload."""
    if not isinstance(data, dict):
        return b"", ""
    candidates = data.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        return b"", ""
    content = candidates[0].get("content") if isinstance(candidates[0], dict) else None
    parts = content.get("parts") if isinstance(content, dict) else None
    if not isinstance(parts, list):
        return b"", ""

    for part in parts:
        if not isinstance(part, dict):
            continue
        inline = part.get("inlineData") or part.get("inline_data")
        if isinstance(inline, dict) and inline.get("data"):
            mime = str(inline.get("mimeType") or inline.get("mime_type") or "audio/wav")
            try:
                raw = base64.b64decode(str(inline["data"]))
            except Exception as exc:
                raise VoicePipelineError(f"Invalid base64 audio returned by Gemini TTS: {exc}") from exc
            return raw, mime
    return b"", ""


def synthesize_ursa_pcm16(
    text: str,
    api_key: str,
    *,
    model: str | None = None,
    voice_name: str = DEFAULT_TTS_VOICE,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    max_bytes: int = MAX_TTS_PCM_BYTES,
    http_client: httpx.Client | None = None,
    timeout_sec: float = 20.0,
    allow_local_fallback: bool = True,
    skip_gemini_tts: bool = False,
    on_tier_event: Callable[[str, str, str], None] | None = None,
) -> bytes:
    """Synthesize speech cascading Gemini 3 (Ursa) -> Gemini 2.5 (Aoede) -> local neural edge-tts PCM16."""
    cleaned_text = " ".join((text or "").split()).strip()
    if not cleaned_text:
        return b""
    cleaned_key = (api_key or "").strip()

    def _emit_tier(tier: str, outcome: str, detail: str = "") -> None:
        if on_tier_event is not None:
            try:
                on_tier_event(tier, outcome, detail)
            except Exception:
                pass

    last_error = ""
    gemini_attempted = False
    tier_429_counts: dict[str, int] = {"tts_ursa": 0, "tts_aoede": 0}
    tier_total_counts: dict[str, int] = {"tts_ursa": 0, "tts_aoede": 0}

    if cleaned_key and not skip_gemini_tts:
        models_to_try: tuple[str, ...] = (model.strip(),) if (model and model.strip()) else TTS_FALLBACK_MODELS
        headers = {"x-goog-api-key": cleaned_key}
        client = http_client or httpx.Client(timeout=timeout_sec)
        close_after = http_client is None
        try:
            for idx, candidate_model in enumerate(models_to_try):
                gemini_attempted = True
                tier = tts_tier_for_model(candidate_model)
                tier_total_counts[tier] = tier_total_counts.get(tier, 0) + 1
                selected_voice = voice_for_tts_model(candidate_model, preferred_voice=voice_name)
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{candidate_model}:generateContent"
                body = {
                    "contents": [
                        {
                            "role": "user",
                            "parts": [{"text": cleaned_text}],
                        }
                    ],
                    "generationConfig": {
                        "responseModalities": ["AUDIO"],
                        "speechConfig": {
                            "voiceConfig": {
                                "prebuiltVoiceConfig": {
                                    "voiceName": selected_voice,
                                }
                            }
                        },
                    },
                }

                try:
                    resp = client.post(url, headers=headers, json=body)
                except Exception as exc:
                    last_error = f"Gemini TTS request failed ({candidate_model}): {exc}"
                    log_event("voice.tts", logging.WARNING, last_error, event="voice.tts_error", model=candidate_model)
                    continue

                if resp.status_code in (400, 404, 429, 503):
                    detail = _extract_gemini_error(resp)
                    last_error = f"Gemini TTS error (HTTP {resp.status_code}) on {candidate_model}: {detail}"
                    if resp.status_code == 429:
                        tier_429_counts[tier] = tier_429_counts.get(tier, 0) + 1
                    next_hint = models_to_try[idx + 1] if idx + 1 < len(models_to_try) else "local-neural-tts"
                    log_event(
                        "voice.tts",
                        logging.INFO,
                        f"TTS model '{candidate_model}' ({selected_voice}) returned HTTP {resp.status_code}; cascading to '{next_hint}'",
                        event="voice.tts_fallback",
                        status_code=resp.status_code,
                        model=candidate_model,
                    )
                    continue

                if resp.status_code >= 400:
                    detail = _extract_gemini_error(resp)
                    last_error = f"Gemini TTS error (HTTP {resp.status_code}) on {candidate_model}: {detail}"
                    log_event(
                        "voice.tts",
                        logging.WARNING,
                        last_error,
                        event="voice.tts_http_error",
                        status_code=resp.status_code,
                        model=candidate_model,
                    )
                    break

                try:
                    data = resp.json()
                except Exception as exc:
                    last_error = f"Invalid JSON from Gemini TTS ({candidate_model}): {exc}"
                    continue

                raw_audio, mime_type = _extract_inline_audio(data)
                if not raw_audio:
                    last_error = f"Gemini TTS ({candidate_model}) returned no inline audio data."
                    continue

                pcm = convert_audio_to_pcm16(
                    raw_audio,
                    mime_type=mime_type,
                    sample_rate=sample_rate,
                    max_bytes=max_bytes,
                )
                if not pcm:
                    last_error = f"TTS audio conversion produced empty PCM ({candidate_model})."
                    continue

                # If an earlier tier hit 429 on every model attempted in that tier, mark it in cooldown
                for t_key in ("tts_ursa", "tts_aoede"):
                    if t_key != tier and tier_total_counts.get(t_key, 0) > 0 and tier_429_counts.get(t_key, 0) == tier_total_counts[t_key]:
                        _emit_tier(t_key, "cooldown", "Quota exhausted (HTTP 429)")
                _emit_tier(tier, "ready", f"{candidate_model} ({selected_voice})")
                return pcm
        finally:
            if close_after:
                client.close()

        for t_key in ("tts_ursa", "tts_aoede"):
            if tier_total_counts.get(t_key, 0) > 0 and tier_429_counts.get(t_key, 0) == tier_total_counts[t_key]:
                _emit_tier(t_key, "cooldown", "Quota exhausted (HTTP 429)")
    elif not cleaned_key and not allow_local_fallback:
        raise VoicePipelineError("Gemini API key is required for Ursa TTS synthesis.")

    # Local neural fallback (edge-tts) when all Gemini TTS tiers fail/429 or spend cap is reached
    if allow_local_fallback:
        try:
            pcm_local = synthesize_local_neural_pcm16(
                cleaned_text,
                voice_name=LOCAL_NEURAL_TTS_VOICE,
                sample_rate=sample_rate,
                max_bytes=max_bytes,
            )
            _emit_tier("tts_local", "ready", LOCAL_NEURAL_TTS_VOICE)
            return pcm_local
        except VoicePipelineError as local_exc:
            _emit_tier("tts_local", "offline", str(local_exc))
            if last_error:
                raise VoicePipelineError(f"{last_error}; local neural TTS fallback failed: {local_exc}") from local_exc
            raise

    if not gemini_attempted and not cleaned_key:
        raise VoicePipelineError("Gemini API key is required for Ursa TTS synthesis.")
    raise VoicePipelineError(last_error or "Gemini TTS synthesis failed.")
