"""Text sentiment, acoustic emotion feature check, and expressive control planner (T5.1-T5.4)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Dict, Optional

import numpy as np

SUPPORTED_EMOTIONS = ("neutral", "happy", "sad", "angry", "calm", "whisper")

_LEXICON = {
    "happy": ("happy", "great", "awesome", "wonderful", "congrats", "celebrate", "joy", "excited", "மகிழ்ச்சி", "சந்தோஷம்", "நல்ல"),
    "sad": ("sad", "sorry", "unfortunately", "miss", "loss", "cry", "வருத்தம்", "சோகம்"),
    "angry": ("angry", "furious", "unacceptable", "terrible", "stop", "கோபம்", "மோசம்"),
    "calm": ("calm", "relax", "breathe", "peaceful", "gentle", "அமைதி", "மெதுவாக"),
    "whisper": ("secret", "whisper", "quietly", "hush", "ரகசியம்"),
}


@dataclass
class EmotionPlan:
    emotion: str
    speed_factor: float
    omnivoice_instruct: Optional[str]
    source: str
    uses_emotion_reference: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def analyze_text_sentiment(text: str) -> str:
    """Lightweight deterministic sentiment/emotion classifier for EN/TA text (T5.4)."""
    low = (text or "").lower()
    for emo, cues in _LEXICON.items():
        if any(c in low for c in cues):
            return emo
    if low.count("!") >= 2:
        return "happy"
    return "neutral"


def estimate_audio_emotion_features(mono: np.ndarray, sample_rate: int) -> Dict[str, Any]:
    """Extract speech-emotion acoustic indicators (RMS energy & zero-crossing arousal proxy)."""
    if mono.size == 0:
        return {"predicted_arousal": "low", "rms": 0.0, "zcr": 0.0}
    rms = float(np.sqrt(np.mean(np.square(mono))))
    zcr = float(np.mean(np.abs(np.diff(np.signbit(mono).astype(np.int8))))) if mono.size > 1 else 0.0
    if rms > 0.14 and zcr > 0.08:
        arousal = "high"
    elif rms < 0.04:
        arousal = "low"
    else:
        arousal = "medium"
    return {"predicted_arousal": arousal, "rms": round(rms, 4), "zcr": round(zcr, 4)}


def plan_expressive_controls(
    text: str,
    requested_emotion: Optional[str] = None,
    requested_speed: Optional[float] = None,
    auto_sentiment: bool = False,
    available_emotion_refs: Optional[Dict[str, Any]] = None,
) -> EmotionPlan:
    """Plan honest speed & instruct/emotion-reference execution without spoofing unsupported tags."""
    emo = (requested_emotion or "").strip().lower()
    source = "explicit"
    if not emo:
        emo = analyze_text_sentiment(text) if auto_sentiment else "neutral"
        source = "sentiment" if auto_sentiment else "default"

    default_speeds = {
        "neutral": 1.0,
        "happy": 1.08,
        "sad": 0.90,
        "angry": 1.12,
        "calm": 0.92,
        "whisper": 0.95,
    }
    speed_factor = float(requested_speed) if requested_speed is not None else default_speeds.get(emo, 1.0)
    speed_factor = min(2.0, max(0.5, speed_factor))

    # Native OmniVoice v0.2.1 instruct only supports 'whisper' for expressive style
    omnivoice_instruct = "whisper" if emo == "whisper" else None
    has_ref = bool(available_emotion_refs and emo in available_emotion_refs)

    return EmotionPlan(
        emotion=emo,
        speed_factor=speed_factor,
        omnivoice_instruct=omnivoice_instruct,
        source=source,
        uses_emotion_reference=has_ref,
    )
