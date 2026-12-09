"""Provider-independent WS12 emotion prediction, fusion decision, and override schemas."""

from __future__ import annotations

import math
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from engine.emotion.taxonomy import (
    normalize_contextual_tag,
    normalize_delivery_style,
    normalize_emotion_label,
    normalize_ws12_language,
)


def _check_unit_float(value: Any, field_name: str) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"{field_name} must be an int/float in [0.0, 1.0], not {type(value).__name__}."
        )
    val = float(value)
    if not math.isfinite(val) or val < 0.0 or val > 1.0:
        raise ValueError(f"{field_name} must be a finite float between 0.0 and 1.0 (got {value!r}).")
    return val


def _check_valence(value: Any) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"valence must be an int/float in [-1.0, 1.0], not {type(value).__name__}."
        )
    val = float(value)
    if not math.isfinite(val) or val < -1.0 or val > 1.0:
        raise ValueError(f"valence must be a finite float between -1.0 and 1.0 (got {value!r}).")
    return val


class _ValidatedFrozenModel(BaseModel):
    """Frozen Pydantic model whose model_copy(update=...) re-validates changes cleanly."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    def model_copy(
        self,
        *,
        update: Optional[Dict[str, Any]] = None,
        deep: bool = False,
    ) -> Any:
        if not update:
            return super().model_copy(deep=deep)
        base = super().model_copy(deep=True) if deep else self
        payload = {name: getattr(base, name) for name in type(self).model_fields}
        payload.update(update)
        return type(self).model_validate(payload)


class EmotionScore(_ValidatedFrozenModel):
    """Ranked secondary canonical emotion hypothesis without fabricating missing scores."""

    emotion: str
    score: Optional[float] = None

    @field_validator("emotion")
    @classmethod
    def _val_emotion(cls, v: str) -> str:
        # Secondary hypotheses must be canonical emotions, never 'unknown' or 'ambiguous'.
        return normalize_emotion_label(v, allow_undetermined=False)

    @field_validator("score", mode="before")
    @classmethod
    def _val_score(cls, v: Any) -> Optional[float]:
        return _check_unit_float(v, "score")


class EmotionSegmentTimestamp(_ValidatedFrozenModel):
    """Time-aligned segment span for audio/streaming emotion predictions.

    Zero-length point spans (``start_s == end_s``) are explicitly permitted cleanly;
    negative timestamps and inverted spans (``end_s < start_s``) are rejected.
    """

    start_s: float
    end_s: float
    emotion: str = "unknown"
    confidence: Optional[float] = None

    @field_validator("start_s", "end_s", mode="before")
    @classmethod
    def _val_time(cls, v: Any) -> float:
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError(f"Timestamp must be numeric (int/float), not {type(v).__name__}.")
        val = float(v)
        if not math.isfinite(val) or val < 0.0:
            raise ValueError(f"Timestamp must be >= 0.0 (got {v!r}).")
        return val

    @field_validator("emotion")
    @classmethod
    def _val_seg_emo(cls, v: str) -> str:
        return normalize_emotion_label(v, allow_undetermined=True)

    @field_validator("confidence", mode="before")
    @classmethod
    def _val_conf(cls, v: Any) -> Optional[float]:
        return _check_unit_float(v, "confidence")

    @model_validator(mode="after")
    def _val_span(self) -> "EmotionSegmentTimestamp":
        if self.end_s < self.start_s:
            raise ValueError(f"end_s ({self.end_s}) must be >= start_s ({self.start_s}).")
        return self


class EmotionPrediction(_ValidatedFrozenModel):
    """Normalized emotion understanding output from text, audio, or fused inference."""

    modality: Literal["text", "audio", "fused"]
    language: str = "unknown"
    primary_emotion: str = "unknown"
    secondary_emotions: List[EmotionScore] = Field(default_factory=list)
    intensity: Optional[float] = None
    confidence: Optional[float] = None
    contextual_tags: List[str] = Field(default_factory=list)
    valence: Optional[float] = None
    arousal: Optional[float] = None
    needs_review: bool = False
    segment_timestamps: List[EmotionSegmentTimestamp] = Field(default_factory=list)
    model_id: Optional[str] = None
    model_version: Optional[str] = None

    @field_validator("language")
    @classmethod
    def _val_lang(cls, v: str) -> str:
        return normalize_ws12_language(v)

    @field_validator("primary_emotion")
    @classmethod
    def _val_primary(cls, v: str) -> str:
        return normalize_emotion_label(v, allow_undetermined=True)

    @field_validator("intensity", mode="before")
    @classmethod
    def _val_intensity(cls, v: Any) -> Optional[float]:
        return _check_unit_float(v, "intensity")

    @field_validator("confidence", mode="before")
    @classmethod
    def _val_confidence(cls, v: Any) -> Optional[float]:
        return _check_unit_float(v, "confidence")

    @field_validator("contextual_tags")
    @classmethod
    def _val_tags(cls, tags: List[str]) -> List[str]:
        out: List[str] = []
        for tag in tags:
            norm = normalize_contextual_tag(tag)
            if norm not in out:
                out.append(norm)
        return out

    @field_validator("valence", mode="before")
    @classmethod
    def _val_valence(cls, v: Any) -> Optional[float]:
        return _check_valence(v)

    @field_validator("arousal", mode="before")
    @classmethod
    def _val_arousal(cls, v: Any) -> Optional[float]:
        return _check_unit_float(v, "arousal")

    @model_validator(mode="after")
    def _validate_prediction_invariants(self) -> "EmotionPrediction":
        seen_sec: set[str] = set()
        for item in self.secondary_emotions:
            if item.emotion == self.primary_emotion:
                raise ValueError(
                    f"secondary_emotions must not duplicate primary_emotion ({self.primary_emotion!r})."
                )
            if item.emotion in seen_sec:
                raise ValueError(
                    f"secondary_emotions must not contain duplicate label {item.emotion!r}."
                )
            seen_sec.add(item.emotion)

        prev_seg: Optional[EmotionSegmentTimestamp] = None
        for seg in self.segment_timestamps:
            if prev_seg is not None:
                if seg.start_s < prev_seg.start_s:
                    raise ValueError(
                        "segment_timestamps must be in non-decreasing chronological start_s order."
                    )
                if seg.start_s < prev_seg.end_s:
                    raise ValueError(
                        f"segment_timestamps overlap ({seg.start_s} < previous end_s {prev_seg.end_s})."
                    )
            prev_seg = seg

        if "needs_review" not in self.model_fields_set and self.primary_emotion in ("unknown", "ambiguous"):
            object.__setattr__(self, "needs_review", True)
        return self


class EmotionDecision(_ValidatedFrozenModel):
    """Auditable fusion & manual-override decision preserving separate modality evidence."""

    text_prediction: Optional[EmotionPrediction] = None
    audio_prediction: Optional[EmotionPrediction] = None
    fused_prediction: Optional[EmotionPrediction] = None
    conflict_detected: bool = False
    decision_reason: str = "default_neutral"
    override_applied: bool = False
    selected_source: Literal["automatic", "manual_override", "default"] = "default"
    selected_emotion: str = "neutral"
    selected_intensity: Optional[float] = None
    selected_delivery_style: str = "normal"

    @field_validator("selected_emotion")
    @classmethod
    def _val_selected_emotion(cls, v: str) -> str:
        return normalize_emotion_label(v, allow_undetermined=True)

    @field_validator("selected_intensity", mode="before")
    @classmethod
    def _val_selected_intensity(cls, v: Any) -> Optional[float]:
        return _check_unit_float(v, "selected_intensity")

    @field_validator("selected_delivery_style")
    @classmethod
    def _val_style(cls, v: str) -> str:
        return normalize_delivery_style(v)

    @model_validator(mode="after")
    def _validate_modalities_and_override(self) -> "EmotionDecision":
        if self.text_prediction is not None and self.text_prediction.modality != "text":
            raise ValueError("text_prediction must have modality='text'.")
        if self.audio_prediction is not None and self.audio_prediction.modality != "audio":
            raise ValueError("audio_prediction must have modality='audio'.")
        if self.fused_prediction is not None and self.fused_prediction.modality != "fused":
            raise ValueError("fused_prediction must have modality='fused'.")
        if self.override_applied:
            # Manual overrides must select a concrete canonical emotion, never unknown/ambiguous.
            normalize_emotion_label(self.selected_emotion, allow_undetermined=False)
            if self.selected_source != "manual_override":
                raise ValueError("override_applied=True requires selected_source='manual_override'.")
        return self


def _detect_modality_conflict(
    text_prediction: Optional[EmotionPrediction],
    audio_prediction: Optional[EmotionPrediction],
) -> bool:
    if text_prediction is None or audio_prediction is None:
        return False
    t_emo = text_prediction.primary_emotion
    a_emo = audio_prediction.primary_emotion
    if t_emo in ("unknown", "ambiguous") or a_emo in ("unknown", "ambiguous"):
        return False
    return t_emo != a_emo


def resolve_emotion_decision(
    *,
    text_prediction: Optional[EmotionPrediction] = None,
    audio_prediction: Optional[EmotionPrediction] = None,
    fused_prediction: Optional[EmotionPrediction] = None,
    manual_emotion: Optional[str] = None,
    manual_intensity: Optional[float] = None,
    manual_delivery_style: Optional[str] = None,
) -> EmotionDecision:
    """Resolve final emotion decision deterministically while preserving automatic modality outputs.

    Rules:
    1. Explicit ``manual_emotion`` takes precedence over automatic predictions.
    2. Original ``text_prediction``, ``audio_prediction``, and ``fused_prediction`` remain intact.
    3. Disagreements between concrete text and audio predictions always set ``conflict_detected=True``.
    4. Confidence and intensity are never fabricated when not supplied.
    """
    conflict_detected = _detect_modality_conflict(text_prediction, audio_prediction)
    validated_style = (
        normalize_delivery_style(manual_delivery_style)
        if manual_delivery_style is not None
        else "normal"
    )
    validated_manual_intensity = _check_unit_float(manual_intensity, "manual_intensity")

    # Determine automatic selection cleanly without modifying or discarding input predictions
    auto_emotion = "neutral"
    auto_intensity: Optional[float] = None
    auto_reason = "default_neutral"
    auto_source: Literal["automatic", "default"] = "default"

    if fused_prediction is not None:
        auto_emotion = fused_prediction.primary_emotion
        auto_intensity = fused_prediction.intensity
        auto_source = "automatic"
        auto_reason = (
            "fused_prediction_with_modality_conflict"
            if conflict_detected
            else "fused_prediction"
        )
    elif text_prediction is not None and audio_prediction is not None:
        auto_source = "automatic"
        t_emo = text_prediction.primary_emotion
        a_emo = audio_prediction.primary_emotion
        t_und = t_emo in ("unknown", "ambiguous")
        a_und = a_emo in ("unknown", "ambiguous")
        if conflict_detected:
            t_conf = text_prediction.confidence
            a_conf = audio_prediction.confidence
            if t_conf is not None and a_conf is not None and abs(t_conf - a_conf) > 1e-6:
                winner = text_prediction if t_conf > a_conf else audio_prediction
                auto_emotion = winner.primary_emotion
                auto_intensity = winner.intensity
                auto_reason = f"modality_conflict_selected_{winner.modality}_higher_confidence"
            else:
                auto_emotion = "ambiguous"
                auto_intensity = None
                auto_reason = "modality_conflict_unresolved_ambiguous"
        elif not t_und and not a_und:
            auto_emotion = t_emo
            auto_intensity = (
                audio_prediction.intensity
                if audio_prediction.intensity is not None
                else text_prediction.intensity
            )
            auto_reason = "text_audio_agreement"
        elif not t_und and a_und:
            auto_emotion = t_emo
            auto_intensity = text_prediction.intensity
            auto_reason = "text_only_due_to_undetermined_audio"
        elif t_und and not a_und:
            auto_emotion = a_emo
            auto_intensity = audio_prediction.intensity
            auto_reason = "audio_fallback_from_undetermined_text"
        else:
            auto_emotion = "ambiguous" if "ambiguous" in (t_emo, a_emo) else "unknown"
            auto_intensity = None
            auto_reason = "both_modalities_undetermined"
    elif text_prediction is not None:
        auto_source = "automatic"
        auto_emotion = text_prediction.primary_emotion
        auto_intensity = text_prediction.intensity
        auto_reason = "text_only_prediction"
    elif audio_prediction is not None:
        auto_source = "automatic"
        auto_emotion = audio_prediction.primary_emotion
        auto_intensity = audio_prediction.intensity
        auto_reason = "audio_only_prediction"

    if manual_emotion is not None:
        selected_emotion = normalize_emotion_label(manual_emotion, allow_undetermined=False)
        selected_intensity = validated_manual_intensity
        override_reason = (
            "manual_override_with_modality_conflict"
            if conflict_detected
            else "manual_override"
        )
        return EmotionDecision(
            text_prediction=text_prediction,
            audio_prediction=audio_prediction,
            fused_prediction=fused_prediction,
            conflict_detected=conflict_detected,
            decision_reason=override_reason,
            override_applied=True,
            selected_source="manual_override",
            selected_emotion=selected_emotion,
            selected_intensity=selected_intensity,
            selected_delivery_style=validated_style,
        )

    final_intensity = (
        validated_manual_intensity
        if validated_manual_intensity is not None
        else auto_intensity
    )
    return EmotionDecision(
        text_prediction=text_prediction,
        audio_prediction=audio_prediction,
        fused_prediction=fused_prediction,
        conflict_detected=conflict_detected,
        decision_reason=auto_reason,
        override_applied=False,
        selected_source=auto_source,
        selected_emotion=auto_emotion,
        selected_intensity=final_intensity,
        selected_delivery_style=validated_style,
    )


def apply_automatic_predictions(
    decision: EmotionDecision,
    *,
    text_prediction: Optional[EmotionPrediction] = None,
    audio_prediction: Optional[EmotionPrediction] = None,
    fused_prediction: Optional[EmotionPrediction] = None,
) -> EmotionDecision:
    """Attach new automatic modality predictions without ever overwriting a manual override."""
    new_text = text_prediction if text_prediction is not None else decision.text_prediction
    new_audio = audio_prediction if audio_prediction is not None else decision.audio_prediction
    new_fused = fused_prediction if fused_prediction is not None else decision.fused_prediction
    if decision.override_applied:
        return resolve_emotion_decision(
            text_prediction=new_text,
            audio_prediction=new_audio,
            fused_prediction=new_fused,
            manual_emotion=decision.selected_emotion,
            manual_intensity=decision.selected_intensity,
            manual_delivery_style=decision.selected_delivery_style,
        )
    return resolve_emotion_decision(
        text_prediction=new_text,
        audio_prediction=new_audio,
        fused_prediction=new_fused,
        manual_intensity=decision.selected_intensity,
        manual_delivery_style=decision.selected_delivery_style,
    )
