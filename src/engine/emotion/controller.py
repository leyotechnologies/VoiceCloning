"""Text sentiment, acoustic emotion feature check, and expressive control planner (T5.1-T5.4)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import math
from typing import Any, Dict, List, Optional

import numpy as np

from engine.exceptions.errors import InvalidInputError

SUPPORTED_EMOTIONS = ("neutral", "happy", "sad", "angry", "calm", "whisper")

DEFAULT_EMOTION_SPEEDS: Dict[str, float] = {
    "neutral": 1.0,
    "happy": 1.08,
    "sad": 0.90,
    "angry": 1.12,
    "calm": 0.92,
    "whisper": 0.95,
}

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

    speed_factor = float(requested_speed) if requested_speed is not None else DEFAULT_EMOTION_SPEEDS.get(emo, 1.0)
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


class EmotionController:
    """Validates expressive controls and plans speed/instruct/reference execution."""

    supported_emotions = SUPPORTED_EMOTIONS
    default_speeds = DEFAULT_EMOTION_SPEEDS

    def validate_emotion(self, emotion: Optional[str]) -> Optional[str]:
        """Validate and normalize an emotion label, or return None if unset."""
        if emotion is None:
            return None
        if not isinstance(emotion, str):
            raise InvalidInputError(f"emotion must be a string; got {type(emotion).__name__}.")
        cleaned = emotion.strip().lower()
        if not cleaned:
            return None
        if cleaned not in self.supported_emotions:
            raise InvalidInputError(
                f"Unsupported emotion '{emotion}'. Supported emotions: {list(self.supported_emotions)}."
            )
        return cleaned

    def validate_speed(self, speed_ratio: Optional[Any]) -> Optional[float]:
        """Validate speed_ratio within [0.5, 2.0]."""
        if speed_ratio is None:
            return None
        try:
            val = float(speed_ratio)
        except (TypeError, ValueError) as exc:
            raise InvalidInputError(f"speed_ratio must be numeric; got {speed_ratio!r}.") from exc
        if not math.isfinite(val) or val < 0.5 or val > 2.0:
            raise InvalidInputError("speed_ratio must be between 0.5 and 2.0.")
        return val

    def analyze_sentiment(self, text: str) -> str:
        return analyze_text_sentiment(text)

    def estimate_acoustic_arousal(self, mono: np.ndarray, sample_rate: int) -> Dict[str, Any]:
        return estimate_audio_emotion_features(mono, sample_rate)

    def plan(
        self,
        text: str,
        *,
        requested_emotion: Optional[str] = None,
        requested_speed: Optional[Any] = None,
        auto_sentiment: bool = False,
        available_emotion_refs: Optional[Dict[str, Any]] = None,
        strict: bool = True,
    ) -> EmotionPlan:
        """Build an EmotionPlan with optional strict validation of emotion and speed_ratio."""
        if strict:
            emo = self.validate_emotion(requested_emotion)
            speed = self.validate_speed(requested_speed)
        else:
            emo = (requested_emotion or "").strip().lower() or None
            speed = float(requested_speed) if requested_speed is not None else None

        return plan_expressive_controls(
            text,
            requested_emotion=emo,
            requested_speed=speed,
            auto_sentiment=auto_sentiment,
            available_emotion_refs=available_emotion_refs,
        )

    def plan_clauses(
        self,
        clauses: List[str],
        *,
        requested_emotion: Optional[str] = None,
        requested_speed: Optional[Any] = None,
        auto_sentiment: bool = False,
        available_emotion_refs: Optional[Dict[str, Any]] = None,
        strict: bool = True,
    ) -> List[EmotionPlan]:
        """Plan expressive controls per streaming clause (supports per-clause auto_sentiment)."""
        if strict:
            emo = self.validate_emotion(requested_emotion)
            speed = self.validate_speed(requested_speed)
        else:
            emo = (requested_emotion or "").strip().lower() or None
            speed = float(requested_speed) if requested_speed is not None else None

        return [
            plan_expressive_controls(
                clause,
                requested_emotion=emo,
                requested_speed=speed,
                auto_sentiment=auto_sentiment and emo is None,
                available_emotion_refs=available_emotion_refs,
            )
            for clause in clauses
        ]
