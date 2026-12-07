"""Shared audio quality-control (QC) measurements and enrollment gate."""

from __future__ import annotations

import io
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

import numpy as np
import soundfile as sf


@dataclass
class AudioQCResult:
    duration_s: float
    sample_rate: int
    channels: int
    clipping_ratio: float
    peak_amplitude: float
    rms_dbfs: float
    silence_ratio: float
    snr_db: float

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def load_waveform_array(audio: Union[str, Path, bytes]) -> Tuple[np.ndarray, int]:
    """Load WAV/audio from path or bytes as float32 array and sample rate."""
    if isinstance(audio, (bytes, bytearray)):
        data, sr = sf.read(io.BytesIO(audio), dtype="float32", always_2d=False)
    else:
        data, sr = sf.read(str(audio), dtype="float32", always_2d=False)
    return data, int(sr)


def compute_audio_qc(
    audio: Union[str, Path, bytes, Tuple[np.ndarray, int]],
    silence_threshold: float = 0.01,
    frame_ms: float = 25.0,
) -> AudioQCResult:
    """Compute objective QC metrics (duration, SR, clipping, RMS dBFS, silence, SNR dB)."""
    if isinstance(audio, tuple):
        data, sr = audio
        data = np.asarray(data, dtype=np.float32)
    else:
        data, sr = load_waveform_array(audio)

    channels = 1 if data.ndim == 1 else int(data.shape[1])
    mono = data if data.ndim == 1 else np.mean(data, axis=1)
    n_samples = int(mono.shape[0])
    duration_s = float(n_samples / sr) if sr > 0 else 0.0

    if n_samples == 0:
        return AudioQCResult(
            duration_s=0.0,
            sample_rate=int(sr),
            channels=channels,
            clipping_ratio=0.0,
            peak_amplitude=0.0,
            rms_dbfs=-120.0,
            silence_ratio=1.0,
            snr_db=0.0,
        )

    abs_mono = np.abs(mono)
    peak_amp = float(np.max(abs_mono))
    clipping_ratio = float(np.mean(abs_mono >= 0.99))
    rms = float(np.sqrt(np.mean(np.square(mono))))
    rms_dbfs = float(20.0 * np.log10(max(rms, 1e-9)))
    silence_ratio = float(np.mean(abs_mono < silence_threshold))

    # Frame-level RMS energy percentile estimate for SNR without separate noise track
    frame_len = max(1, int(sr * (frame_ms / 1000.0)))
    usable = (n_samples // frame_len) * frame_len
    if usable >= frame_len * 4:
        frames = mono[:usable].reshape(-1, frame_len)
        frame_rms = np.sqrt(np.mean(np.square(frames), axis=1))
        noise_floor = float(np.percentile(frame_rms, 10))
        speech_level = float(np.percentile(frame_rms, 90))
        if noise_floor >= silence_threshold and mono.size > 1:
            # No silent pause frames: estimate broadband noise residual via normalized first diff
            diff_rms = float(np.sqrt(np.mean(np.square(np.diff(mono)))) / np.sqrt(2.0))
            noise_floor = diff_rms
        if speech_level <= 1e-7:
            snr_db = 0.0
        elif noise_floor <= 1e-7:
            snr_db = 60.0
        else:
            snr_db = float(max(0.0, 20.0 * np.log10(speech_level / noise_floor)))
    else:
        snr_db = 60.0 if rms > silence_threshold else 0.0

    return AudioQCResult(
        duration_s=round(duration_s, 4),
        sample_rate=int(sr),
        channels=channels,
        clipping_ratio=round(clipping_ratio, 6),
        peak_amplitude=round(peak_amp, 6),
        rms_dbfs=round(rms_dbfs, 2),
        silence_ratio=round(silence_ratio, 4),
        snr_db=round(snr_db, 2),
    )


def check_enrollment_quality(
    qc: AudioQCResult,
    *,
    min_duration_s: float = 5.0,
    max_duration_s: float = 60.0,
    min_sample_rate: int = 16000,
    max_clipping_ratio: float = 0.01,
    min_rms_dbfs: float = -45.0,
    max_silence_ratio: float = 0.70,
    min_snr_db: float = 8.0,
) -> Tuple[bool, List[str]]:
    """Validate enrollment audio quality and return plain-English rejection reasons."""
    reasons: List[str] = []
    if qc.sample_rate < min_sample_rate:
        reasons.append(f"Sample rate {qc.sample_rate} Hz is below minimum {min_sample_rate} Hz")
    if qc.channels not in (1, 2):
        reasons.append(f"Unsupported channel count {qc.channels} (must be mono or stereo)")
    if qc.duration_s < min_duration_s or qc.duration_s > max_duration_s:
        reasons.append(
            f"Duration {qc.duration_s:.2f}s must be between {min_duration_s:.0f}s and {max_duration_s:.0f}s"
        )
    if qc.clipping_ratio > max_clipping_ratio:
        reasons.append(
            f"Audio is distorted/clipping ({qc.clipping_ratio:.2%} > {max_clipping_ratio:.2%})"
        )
    if qc.rms_dbfs < min_rms_dbfs:
        reasons.append(f"Audio is too quiet (RMS {qc.rms_dbfs:.1f} dBFS < {min_rms_dbfs:.1f} dBFS)")
    if qc.silence_ratio > max_silence_ratio:
        reasons.append(
            f"Too much silence ({qc.silence_ratio:.0%} > {max_silence_ratio:.0%})"
        )
    if qc.snr_db < min_snr_db:
        reasons.append(
            f"Background noise too high (estimated SNR {qc.snr_db:.1f} dB < {min_snr_db:.1f} dB)"
        )
    return (len(reasons) == 0), reasons
