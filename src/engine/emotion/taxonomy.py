"""Canonical WS12 emotion, vocal delivery, contextual tag, language, and modality taxonomy."""

from __future__ import annotations

import os
from types import MappingProxyType
from typing import Mapping, Tuple

ENV_WS12_EMOTION_ENABLED = "VOXORA_WS12_EMOTION_ENABLED"

# Canonical core emotions (vocal styles like 'whisper' and contextual tags like 'sarcasm' are excluded).
WS12_EMOTION_LABELS: Tuple[str, ...] = (
    "neutral",
    "happy",
    "sad",
    "angry",
    "fearful",
    "surprised",
    "calm",
    "disgusted",
)

WS12_UNDETERMINED_LABELS: Tuple[str, ...] = (
    "unknown",
    "ambiguous",
)

WS12_PREDICTION_LABELS: Tuple[str, ...] = WS12_EMOTION_LABELS + WS12_UNDETERMINED_LABELS

# Vocal delivery styles kept distinct from emotions (strictly compatible with OmniVoice v0.2.1).
WS12_DELIVERY_STYLES: Tuple[str, ...] = (
    "normal",
    "whisper",
)

# Pragmatic / contextual communication attributes kept distinct from emotion categories.
WS12_CONTEXTUAL_TAGS: Tuple[str, ...] = (
    "sarcasm",
    "urgency",
    "curiosity",
    "empathy",
    "reassurance",
    "excitement",
    "confidence",
    "uncertainty",
)

WS12_MODALITIES: Tuple[str, ...] = (
    "text",
    "audio",
    "fused",
)

WS12_LANGUAGES: Tuple[str, ...] = (
    "ta",
    "en",
    "ta-en",
    "unknown",
)

_LANGUAGE_ALIASES: Mapping[str, str] = MappingProxyType(
    {
        "ta": "ta",
        "tamil": "ta",
        "en": "en",
        "english": "en",
        "ta-en": "ta-en",
        "tanglish": "ta-en",
        "unknown": "unknown",
    }
)

_EMOTION_ALIASES: Mapping[str, str] = MappingProxyType(
    {
        "neutral": "neutral",
        "happy": "happy",
        "happiness": "happy",
        "sad": "sad",
        "sadness": "sad",
        "angry": "angry",
        "anger": "angry",
        "fearful": "fearful",
        "fear": "fearful",
        "surprised": "surprised",
        "surprise": "surprised",
        "calm": "calm",
        "calmness": "calm",
        "disgusted": "disgusted",
        "disgust": "disgusted",
        "repulsed": "disgusted",
        "revulsion": "disgusted",
    }
)


def is_ws12_emotion_enabled() -> bool:
    """Return True only when the WS12 emotion pipeline feature flag is explicitly enabled."""
    return os.getenv(ENV_WS12_EMOTION_ENABLED, "").strip().lower() in ("1", "true", "yes")


def normalize_emotion_label(label: str, *, allow_undetermined: bool = True) -> str:
    """Normalize and validate an emotion label against the canonical WS12 taxonomy."""
    if not isinstance(label, str) or not label.strip():
        raise ValueError("Emotion label must be a non-empty string.")
    cleaned = label.strip().lower()
    if cleaned in WS12_DELIVERY_STYLES and cleaned != "normal":
        raise ValueError(
            f"'{cleaned}' is a vocal delivery style, not an emotion. Use selected_delivery_style='{cleaned}'."
        )
    if cleaned in WS12_CONTEXTUAL_TAGS:
        raise ValueError(
            f"'{cleaned}' is a contextual tag, not an emotion. Place it in contextual_tags."
        )
    canonical = _EMOTION_ALIASES.get(cleaned, cleaned)
    valid = WS12_PREDICTION_LABELS if allow_undetermined else WS12_EMOTION_LABELS
    if canonical not in valid:
        raise ValueError(f"Unsupported emotion label '{label}'. Expected one of {list(valid)}.")
    return canonical


def normalize_delivery_style(style: str) -> str:
    """Validate and normalize a WS12 vocal delivery style."""
    if not isinstance(style, str) or not style.strip():
        raise ValueError("Delivery style must be a non-empty string.")
    cleaned = style.strip().lower()
    if cleaned not in WS12_DELIVERY_STYLES:
        raise ValueError(
            f"Unsupported delivery style '{style}'. Supported styles: {list(WS12_DELIVERY_STYLES)}."
        )
    return cleaned


def normalize_contextual_tag(tag: str) -> str:
    """Validate and normalize a WS12 contextual communication tag."""
    if not isinstance(tag, str) or not tag.strip():
        raise ValueError("Contextual tag must be a non-empty string.")
    cleaned = tag.strip().lower()
    if cleaned not in WS12_CONTEXTUAL_TAGS:
        raise ValueError(
            f"Unsupported contextual tag '{tag}'. Supported tags: {list(WS12_CONTEXTUAL_TAGS)}."
        )
    return cleaned


def normalize_ws12_language(language: str) -> str:
    """Normalize supported WS12 language codes (ta, en, ta-en, unknown)."""
    if not isinstance(language, str) or not language.strip():
        raise ValueError("Language must be a non-empty string.")
    cleaned = language.strip().lower()
    mapped = _LANGUAGE_ALIASES.get(cleaned)
    if mapped is None:
        raise ValueError(
            f"Unsupported WS12 language '{language}'. Supported languages: {list(WS12_LANGUAGES)}."
        )
    return mapped


def legacy_control_to_ws12(legacy_emotion: str) -> Tuple[str, str]:
    """Map a legacy WS5 controller label cleanly into (ws12_emotion, delivery_style)."""
    cleaned = (legacy_emotion or "neutral").strip().lower()
    if cleaned == "whisper":
        return "neutral", "whisper"
    return normalize_emotion_label(cleaned, allow_undetermined=False), "normal"
