"""Acoustic naturalness proxy & neural-MOS feasibility audit (T1.5)."""

from __future__ import annotations

import io
from pathlib import Path
import sys
from typing import Any, Dict, Union

SRC_DIR = str(Path(__file__).resolve().parents[1] / "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

import numpy as np
import soundfile as sf

from engine.audio.qc import compute_audio_qc


def score_acoustic_naturalness(audio: Union[str, Path, bytes]) -> Dict[str, Any]:
    """Compute a deterministic acoustic naturalness proxy (1.0-5.0 scale) from speech smoothness & SNR.

    NOTE (T1.5 feasibility caveat): Neural MOS models (UTMOS/NISQA) are trained primarily on
    English studio speech and require separate online downloads; they under-score Tamil prosody.
    This heuristic proxy evaluates artifact-free clarity (SNR, clipping, dynamic pause flow) only
    and does NOT replace human listening MOS/SMOS tests for Tamil.
    """
    qc = compute_audio_qc(audio)
    if isinstance(audio, (bytes, bytearray)):
        wav, sr = sf.read(io.BytesIO(audio), dtype="float32")
    else:
        wav, sr = sf.read(str(audio), dtype="float32")
    if wav.ndim > 1:
        wav = np.mean(wav, axis=1)

    # Frame spectral flatness proxy via zero-crossing stability on voiced frames
    frame_len = max(1, int(sr * 0.025))
    usable = (wav.shape[0] // frame_len) * frame_len
    if usable >= frame_len:
        frames = wav[:usable].reshape(-1, frame_len)
        energies = np.sqrt(np.mean(np.square(frames), axis=1))
        voiced = frames[energies > 0.02]
        if voiced.shape[0] >= 2:
            zcrs = np.mean(np.abs(np.diff(np.signbit(voiced).astype(np.int8), axis=1)), axis=1)
            zcr_std = float(np.std(zcrs))
        else:
            zcr_std = 0.0
    else:
        zcr_std = 0.0

    # Score components on 1.0 - 5.0 heuristic scale
    snr_score = min(1.0, max(0.0, (qc.snr_db - 8.0) / 30.0)) * 2.0
    clip_penalty = min(1.5, qc.clipping_ratio * 100.0)
    flow_bonus = 0.8 if (0.04 <= qc.silence_ratio <= 0.45) else 0.3
    stability_bonus = 0.6 if zcr_std > 0.005 else 0.2
    raw = 1.6 + snr_score + flow_bonus + stability_bonus - clip_penalty
    proxy_mos = round(min(5.0, max(1.0, raw)), 2)
    return {
        "proxy_mos": proxy_mos,
        "snr_db": qc.snr_db,
        "silence_ratio": qc.silence_ratio,
        "clipping_ratio": qc.clipping_ratio,
        "warning": "Acoustic clarity proxy only (English neural MOS unavailable offline; human MOS required for Tamil).",
    }
