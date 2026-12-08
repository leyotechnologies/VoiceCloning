"""Expressive controls package (T5.1-T5.4)."""

from engine.emotion.controller import (
    DEFAULT_EMOTION_SPEEDS,
    SUPPORTED_EMOTIONS,
    EmotionController,
    EmotionPlan,
    analyze_text_sentiment,
    estimate_audio_emotion_features,
    plan_expressive_controls,
)

__all__ = [
    "DEFAULT_EMOTION_SPEEDS",
    "EmotionController",
    "EmotionPlan",
    "SUPPORTED_EMOTIONS",
    "analyze_text_sentiment",
    "estimate_audio_emotion_features",
    "plan_expressive_controls",
]
