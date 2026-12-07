"""Output loudness normalization (T4.6) and format transcoding: WAV, u-law 8kHz, MP3/Opus (T4.5)."""

from __future__ import annotations

import io
import shutil
from typing import Tuple

import numpy as np
import soundfile as sf
import torch
import torchaudio

from engine.exceptions.errors import InvalidInputError

SUPPORTED_EXPORT_FORMATS = ("wav", "ulaw_8k", "mp3", "opus")


def normalize_loudness(wav_bytes: bytes, target_dbfs: float = -18.0) -> bytes:
    """Normalize mono/stereo PCM-16 WAV loudness safely with peak limiting (T4.6)."""
    data, sr = sf.read(io.BytesIO(wav_bytes), dtype="float32")
    if data.size == 0:
        return wav_bytes
    rms = float(np.sqrt(np.mean(np.square(data))))
    if rms <= 1e-7:
        return wav_bytes
    current_dbfs = 20.0 * np.log10(rms)
    gain_db = target_dbfs - current_dbfs
    gain = float(10.0 ** (gain_db / 20.0))
    scaled = data * gain
    peak = float(np.max(np.abs(scaled)))
    if peak > 0.98:
        scaled = scaled * (0.98 / peak)
    buf = io.BytesIO()
    sf.write(buf, scaled.astype(np.float32), sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def _encode_ulaw_8k(wav_bytes: bytes) -> bytes:
    """Transcode 24 kHz PCM-16 WAV into 8 kHz G.711 u-law WAV for telephony (no external ffmpeg required)."""
    data, sr = sf.read(io.BytesIO(wav_bytes), dtype="float32")
    if data.ndim > 1:
        data = np.mean(data, axis=1)
    tensor = torch.from_numpy(data)
    if sr != 8000:
        tensor = torchaudio.functional.resample(tensor, orig_freq=sr, new_freq=8000)

    out = io.BytesIO()
    sf.write(out, np.clip(tensor.numpy(), -1.0, 1.0).astype(np.float32), 8000, format="WAV", subtype="ULAW")
    return out.getvalue()


def export_audio_format(wav_bytes: bytes, fmt: str = "wav") -> Tuple[bytes, str]:
    """Transcode canonical 24 kHz WAV into wav, ulaw_8k, mp3, or opus; return (bytes, mime_type)."""
    fmt_low = (fmt or "wav").strip().lower()
    if fmt_low not in SUPPORTED_EXPORT_FORMATS:
        raise InvalidInputError(f"Unsupported output format '{fmt}'. Expected one of {SUPPORTED_EXPORT_FORMATS}.")

    if fmt_low == "wav":
        return wav_bytes, "audio/wav"

    if fmt_low == "ulaw_8k":
        return _encode_ulaw_8k(wav_bytes), "audio/basic"

    # mp3 or opus require ffmpeg binary for pydub export
    if not shutil.which("ffmpeg"):
        raise InvalidInputError(
            f"Format '{fmt_low}' requires ffmpeg installed on system PATH (not found on this host)."
        )

    from pydub import AudioSegment

    seg = AudioSegment.from_wav(io.BytesIO(wav_bytes))
    buf = io.BytesIO()
    if fmt_low == "mp3":
        seg.export(buf, format="mp3", bitrate="128k")
        return buf.getvalue(), "audio/mpeg"
    seg.export(buf, format="opus")
    return buf.getvalue(), "audio/ogg"
