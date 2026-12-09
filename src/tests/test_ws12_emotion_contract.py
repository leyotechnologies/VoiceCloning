"""WS12.1 — Emotion taxonomy, schemas, override semantics, and legacy backward-compatibility tests."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from pydantic import ValidationError

_ROOT = Path(__file__).resolve().parents[2]
for _p in (str(_ROOT), str(_ROOT / "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from engine.emotion import (
    DEFAULT_EMOTION_SPEEDS,
    ENV_WS12_EMOTION_ENABLED,
    SUPPORTED_EMOTIONS,
    WS12_CONTEXTUAL_TAGS,
    WS12_DELIVERY_STYLES,
    WS12_EMOTION_LABELS,
    WS12_LANGUAGES,
    WS12_MODALITIES,
    WS12_UNDETERMINED_LABELS,
    EmotionController,
    EmotionDecision,
    EmotionPrediction,
    EmotionScore,
    EmotionSegmentTimestamp,
    apply_automatic_predictions,
    is_ws12_emotion_enabled,
    legacy_control_to_ws12,
    normalize_contextual_tag,
    normalize_delivery_style,
    normalize_emotion_label,
    normalize_ws12_language,
    plan_expressive_controls,
    resolve_emotion_decision,
)


class TestWS12EmotionContract(unittest.TestCase):
    def test_feature_flag_defaults_disabled(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop(ENV_WS12_EMOTION_ENABLED, None)
            self.assertFalse(is_ws12_emotion_enabled())
        with patch.dict(os.environ, {ENV_WS12_EMOTION_ENABLED: "1"}):
            self.assertTrue(is_ws12_emotion_enabled())

    def test_canonical_taxonomy_and_rejections(self) -> None:
        self.assertEqual(
            WS12_EMOTION_LABELS,
            ("neutral", "happy", "sad", "angry", "fearful", "surprised", "calm"),
        )
        self.assertNotIn("whisper", WS12_EMOTION_LABELS)
        self.assertEqual(WS12_DELIVERY_STYLES, ("normal", "whisper"))
        self.assertEqual(
            WS12_CONTEXTUAL_TAGS,
            (
                "sarcasm",
                "urgency",
                "curiosity",
                "empathy",
                "reassurance",
                "excitement",
                "confidence",
                "uncertainty",
            ),
        )

        for emo in WS12_EMOTION_LABELS:
            self.assertEqual(normalize_emotion_label(emo, allow_undetermined=False), emo)

        for undet in WS12_UNDETERMINED_LABELS:
            self.assertEqual(normalize_emotion_label(undet, allow_undetermined=True), undet)
            with self.assertRaises(ValueError):
                normalize_emotion_label(undet, allow_undetermined=False)

        for bad_emo in ("whisper", "sarcasm", "furious", "bored", ""):
            with self.assertRaises(ValueError):
                normalize_emotion_label(bad_emo, allow_undetermined=True)

        for tag in WS12_CONTEXTUAL_TAGS:
            self.assertEqual(normalize_contextual_tag(tag), tag)
        with self.assertRaises(ValueError):
            normalize_contextual_tag("happy")

        for style in WS12_DELIVERY_STYLES:
            self.assertEqual(normalize_delivery_style(style), style)
        for bad_style in ("shout", "happy", "singing", ""):
            with self.assertRaises(ValueError):
                normalize_delivery_style(bad_style)

    def test_language_modality_boundaries_and_non_fabricated_scores(self) -> None:
        for mod in WS12_MODALITIES:
            pred = EmotionPrediction(modality=mod)
            self.assertEqual(pred.modality, mod)
            self.assertEqual(pred.language, "unknown")
            self.assertEqual(pred.primary_emotion, "unknown")
            # Missing confidence / intensity are preserved as None rather than fabricated
            self.assertIsNone(pred.intensity)
            self.assertIsNone(pred.confidence)
            self.assertTrue(pred.needs_review)

        with self.assertRaises(ValidationError):
            EmotionPrediction(modality="video")  # type: ignore[arg-type]

        for lang_in, lang_expected in (
            ("ta", "ta"),
            ("Tamil", "ta"),
            ("en", "en"),
            ("english", "en"),
            ("ta-en", "ta-en"),
            ("tanglish", "ta-en"),
            ("unknown", "unknown"),
        ):
            self.assertEqual(normalize_ws12_language(lang_in), lang_expected)
            p = EmotionPrediction(modality="text", language=lang_in, primary_emotion="neutral")
            self.assertIn(p.language, WS12_LANGUAGES)

        with self.assertRaises(ValidationError):
            EmotionPrediction(modality="text", language="fr", primary_emotion="neutral")

        # Intensity and confidence exact boundaries [0.0, 1.0]
        p_bounds = EmotionPrediction(
            modality="audio",
            language="ta",
            primary_emotion="ambiguous",
            secondary_emotions=[EmotionScore(emotion="sad", score=0.5)],
            intensity=0.0,
            confidence=1.0,
            valence=-1.0,
            arousal=0.0,
            contextual_tags=["sarcasm", "uncertainty", "sarcasm"],
            segment_timestamps=[EmotionSegmentTimestamp(start_s=0.0, end_s=1.25, emotion="sad", confidence=0.7)],
            model_id="test-ser",
            model_version="0.1",
        )
        self.assertTrue(p_bounds.needs_review)
        self.assertEqual(p_bounds.contextual_tags, ["sarcasm", "uncertainty"])

        for bad_num in (-0.01, 1.01, float("nan"), float("inf"), True):
            with self.assertRaises(ValidationError):
                EmotionPrediction(modality="text", primary_emotion="happy", intensity=bad_num)
            with self.assertRaises(ValidationError):
                EmotionPrediction(modality="text", primary_emotion="happy", confidence=bad_num)

        with self.assertRaises(ValidationError):
            EmotionSegmentTimestamp(start_s=2.0, end_s=1.0, emotion="happy")

    def test_text_audio_disagreement_preserved_and_manual_override_precedence(self) -> None:
        text_pred = EmotionPrediction(
            modality="text",
            language="en",
            primary_emotion="happy",
            intensity=0.45,
            confidence=0.82,
            contextual_tags=["sarcasm"],
            model_id="text-cand-0",
        )
        audio_pred = EmotionPrediction(
            modality="audio",
            language="en",
            primary_emotion="sad",
            intensity=0.78,
            confidence=0.89,
            model_id="audio-cand-0",
        )

        # Automatic disagreement decision detects conflict and preserves both modality outputs
        auto_dec = resolve_emotion_decision(text_prediction=text_pred, audio_prediction=audio_pred)
        self.assertTrue(auto_dec.conflict_detected)
        self.assertFalse(auto_dec.override_applied)
        self.assertEqual(auto_dec.selected_source, "automatic")
        self.assertEqual(auto_dec.selected_emotion, "sad")
        self.assertEqual(auto_dec.text_prediction.primary_emotion, "happy")  # type: ignore[union-attr]
        self.assertEqual(auto_dec.audio_prediction.primary_emotion, "sad")  # type: ignore[union-attr]

        # Equal confidence disagreement resolves safely as ambiguous
        eq_text = EmotionPrediction(modality="text", language="ta-en", primary_emotion="happy", confidence=0.60)
        eq_audio = EmotionPrediction(modality="audio", language="ta-en", primary_emotion="angry", confidence=0.60)
        eq_dec = resolve_emotion_decision(text_prediction=eq_text, audio_prediction=eq_audio)
        self.assertTrue(eq_dec.conflict_detected)
        self.assertEqual(eq_dec.selected_emotion, "ambiguous")

        # Manual override takes precedence and preserves automatic predictions + disagreement flag
        ovr_dec = resolve_emotion_decision(
            text_prediction=text_pred,
            audio_prediction=audio_pred,
            manual_emotion="calm",
            manual_intensity=0.65,
            manual_delivery_style="whisper",
        )
        self.assertIsInstance(ovr_dec, EmotionDecision)
        self.assertTrue(ovr_dec.override_applied)
        self.assertTrue(ovr_dec.conflict_detected)
        self.assertEqual(ovr_dec.selected_source, "manual_override")
        self.assertEqual(ovr_dec.selected_emotion, "calm")
        self.assertAlmostEqual(ovr_dec.selected_intensity or 0.0, 0.65)
        self.assertEqual(ovr_dec.selected_delivery_style, "whisper")
        self.assertEqual(ovr_dec.text_prediction.primary_emotion, "happy")  # type: ignore[union-attr]
        self.assertEqual(ovr_dec.audio_prediction.primary_emotion, "sad")  # type: ignore[union-attr]

        # Automatic classifier updates NEVER overwrite manual override
        later_fused = EmotionPrediction(
            modality="fused", language="en", primary_emotion="angry", intensity=0.9, confidence=0.99
        )
        locked_dec = apply_automatic_predictions(ovr_dec, fused_prediction=later_fused)
        self.assertTrue(locked_dec.override_applied)
        self.assertEqual(locked_dec.selected_source, "manual_override")
        self.assertEqual(locked_dec.selected_emotion, "calm")
        self.assertEqual(locked_dec.selected_delivery_style, "whisper")
        self.assertEqual(locked_dec.fused_prediction.primary_emotion, "angry")  # type: ignore[union-attr]

        # Unsupported or invalid manual overrides / intensity fail validation cleanly
        with self.assertRaises(ValueError):
            resolve_emotion_decision(text_prediction=text_pred, manual_emotion="whisper")
        with self.assertRaises(ValueError):
            resolve_emotion_decision(text_prediction=text_pred, manual_emotion="unknown")
        with self.assertRaises(ValueError):
            resolve_emotion_decision(text_prediction=text_pred, manual_emotion="happy", manual_intensity=1.2)
        with self.assertRaises(ValueError):
            resolve_emotion_decision(manual_delivery_style="dramatic")

    def test_legacy_emotion_controller_and_whisper_behavior_preserved(self) -> None:
        ctrl = EmotionController()
        self.assertEqual(ctrl.supported_emotions, SUPPORTED_EMOTIONS)
        self.assertIn("whisper", ctrl.supported_emotions)
        self.assertEqual(DEFAULT_EMOTION_SPEEDS["sad"], 0.90)
        self.assertEqual(DEFAULT_EMOTION_SPEEDS["happy"], 1.08)

        # Legacy auto_sentiment, speed mapping, and whisper instruct unchanged
        p_happy = ctrl.plan("This is awesome!", auto_sentiment=True)
        self.assertEqual(p_happy.emotion, "happy")
        self.assertEqual(p_happy.source, "sentiment")
        self.assertAlmostEqual(p_happy.speed_factor, 1.08)
        self.assertIsNone(p_happy.omnivoice_instruct)

        p_whisper = plan_expressive_controls("Secret plan.", requested_emotion="whisper")
        self.assertEqual(p_whisper.emotion, "whisper")
        self.assertEqual(p_whisper.omnivoice_instruct, "whisper")
        self.assertAlmostEqual(p_whisper.speed_factor, 0.95)

        self.assertEqual(legacy_control_to_ws12("whisper"), ("neutral", "whisper"))
        self.assertEqual(legacy_control_to_ws12("happy"), ("happy", "normal"))


if __name__ == "__main__":
    unittest.main()
