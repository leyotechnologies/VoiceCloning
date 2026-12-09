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

from engine.emotion import taxonomy as ws12_taxonomy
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
            ("neutral", "happy", "sad", "angry", "fearful", "surprised", "calm", "disgusted"),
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

    def test_ws12_1_1_modality_reasons_neutral_override_and_fused_conflict(self) -> None:
        t_happy = EmotionPrediction(modality="text", language="en", primary_emotion="happy", intensity=0.5, confidence=0.8)
        a_happy = EmotionPrediction(modality="audio", language="en", primary_emotion="happy", intensity=0.75, confidence=0.9)
        t_unk = EmotionPrediction(modality="text", language="en", primary_emotion="unknown")
        a_unk = EmotionPrediction(modality="audio", language="en", primary_emotion="unknown")
        t_amb = EmotionPrediction(modality="text", language="ta-en", primary_emotion="ambiguous")
        a_angry = EmotionPrediction(modality="audio", language="en", primary_emotion="angry", intensity=0.8, confidence=0.7)

        # 1. Text concrete + audio concrete + agreement
        dec_agree = resolve_emotion_decision(text_prediction=t_happy, audio_prediction=a_happy)
        self.assertEqual(dec_agree.decision_reason, "text_audio_agreement")
        self.assertEqual(dec_agree.selected_emotion, "happy")
        self.assertAlmostEqual(dec_agree.selected_intensity or 0.0, 0.75)
        self.assertFalse(dec_agree.conflict_detected)

        # 2. happy + unknown -> text_only_due_to_undetermined_audio (never 'agreement')
        dec_hu = resolve_emotion_decision(text_prediction=t_happy, audio_prediction=a_unk)
        self.assertEqual(dec_hu.selected_emotion, "happy")
        self.assertEqual(dec_hu.decision_reason, "text_only_due_to_undetermined_audio")
        self.assertAlmostEqual(dec_hu.selected_intensity or 0.0, 0.5)
        self.assertFalse(dec_hu.conflict_detected)

        # 3. unknown + happy -> audio_fallback_from_undetermined_text
        dec_uh = resolve_emotion_decision(text_prediction=t_unk, audio_prediction=a_happy)
        self.assertEqual(dec_uh.selected_emotion, "happy")
        self.assertEqual(dec_uh.decision_reason, "audio_fallback_from_undetermined_text")
        self.assertFalse(dec_uh.conflict_detected)

        # 4. unknown + unknown -> both_modalities_undetermined
        dec_uu = resolve_emotion_decision(text_prediction=t_unk, audio_prediction=a_unk)
        self.assertEqual(dec_uu.selected_emotion, "unknown")
        self.assertIsNone(dec_uu.selected_intensity)
        self.assertEqual(dec_uu.decision_reason, "both_modalities_undetermined")
        self.assertFalse(dec_uu.conflict_detected)

        # 5. ambiguous + unknown -> ambiguous + both_modalities_undetermined
        dec_au = resolve_emotion_decision(text_prediction=t_amb, audio_prediction=a_unk)
        self.assertEqual(dec_au.selected_emotion, "ambiguous")
        self.assertEqual(dec_au.decision_reason, "both_modalities_undetermined")
        self.assertFalse(dec_au.conflict_detected)

        # 6. Fused prediction alongside disagreeing modalities preserves conflict flag & reason
        fused_calm = EmotionPrediction(modality="fused", language="en", primary_emotion="calm", intensity=0.6, confidence=0.85)
        dec_fused = resolve_emotion_decision(
            text_prediction=t_happy,
            audio_prediction=a_angry,
            fused_prediction=fused_calm,
        )
        self.assertTrue(dec_fused.conflict_detected)
        self.assertEqual(dec_fused.selected_emotion, "calm")
        self.assertEqual(dec_fused.decision_reason, "fused_prediction_with_modality_conflict")

        # 7. Explicit manual 'neutral' override is distinct from absent override default 'neutral'
        dec_default = resolve_emotion_decision()
        self.assertEqual(dec_default.selected_emotion, "neutral")
        self.assertFalse(dec_default.override_applied)
        self.assertEqual(dec_default.selected_source, "default")

        dec_manual_neutral = resolve_emotion_decision(
            text_prediction=t_happy,
            audio_prediction=a_angry,
            manual_emotion="neutral",
        )
        self.assertEqual(dec_manual_neutral.selected_emotion, "neutral")
        self.assertTrue(dec_manual_neutral.override_applied)
        self.assertTrue(dec_manual_neutral.conflict_detected)
        self.assertEqual(dec_manual_neutral.selected_source, "manual_override")
        self.assertEqual(dec_manual_neutral.decision_reason, "manual_override_with_modality_conflict")

    def test_ws12_1_1_schema_hardening_immutability_and_flag_parsing(self) -> None:
        # 1. secondary_emotions rejects undetermined, duplicates, and primary duplication
        for bad_sec in ("unknown", "ambiguous"):
            with self.assertRaises(ValidationError):
                EmotionScore(emotion=bad_sec, score=0.4)

        with self.assertRaises(ValidationError):
            EmotionPrediction(
                modality="text",
                primary_emotion="happy",
                secondary_emotions=[
                    EmotionScore(emotion="sad", score=0.2),
                    EmotionScore(emotion="sad", score=0.3),
                ],
            )
        with self.assertRaises(ValidationError):
            EmotionPrediction(
                modality="text",
                primary_emotion="happy",
                secondary_emotions=[EmotionScore(emotion="happy", score=0.4)],
            )

        # 2. Numeric strings rejected alongside bool, NaN, Inf, and out-of-range
        for bad_num in ("0.5", "0", "nan", True, False, float("nan"), float("inf"), -0.01, 1.01):
            with self.assertRaises(ValidationError):
                EmotionPrediction(modality="text", primary_emotion="happy", intensity=bad_num)  # type: ignore[arg-type]
            with self.assertRaises(ValidationError):
                EmotionPrediction(modality="text", primary_emotion="happy", confidence=bad_num)  # type: ignore[arg-type]
            with self.assertRaises(ValidationError):
                EmotionScore(emotion="calm", score=bad_num)  # type: ignore[arg-type]
            with self.assertRaises(ValueError):
                resolve_emotion_decision(manual_emotion="happy", manual_intensity=bad_num)  # type: ignore[arg-type]

        with self.assertRaises(ValidationError):
            EmotionSegmentTimestamp(start_s="0.0", end_s=1.0, emotion="happy")  # type: ignore[arg-type]
        with self.assertRaises(ValidationError):
            EmotionSegmentTimestamp(start_s=-0.1, end_s=1.0, emotion="happy")

        # 3. Zero-length timestamps permitted; out-of-order & overlapping rejected
        zero_seg = EmotionSegmentTimestamp(start_s=1.0, end_s=1.0, emotion="calm", confidence=1)
        p_ts = EmotionPrediction(
            modality="audio",
            language="ta",
            primary_emotion="happy",
            intensity=1,
            segment_timestamps=[
                EmotionSegmentTimestamp(start_s=0.0, end_s=1.0, emotion="neutral"),
                zero_seg,
                EmotionSegmentTimestamp(start_s=1.0, end_s=2.0, emotion="happy"),
            ],
        )
        self.assertEqual(len(p_ts.segment_timestamps), 3)
        # Roundtrip JSON serialization preserves exact values without fabrication
        p_round = EmotionPrediction.model_validate_json(p_ts.model_dump_json())
        self.assertEqual(p_round, p_ts)
        self.assertIsNone(p_round.confidence)

        # Reject extra forbidden fields
        with self.assertRaises(ValidationError):
            EmotionPrediction(modality="text", unknown_extra="x")  # type: ignore[call-arg]

        # Out-of-order timestamps rejected
        with self.assertRaises(ValidationError):
            EmotionPrediction(
                modality="audio",
                primary_emotion="sad",
                segment_timestamps=[
                    EmotionSegmentTimestamp(start_s=2.0, end_s=3.0, emotion="sad"),
                    EmotionSegmentTimestamp(start_s=1.0, end_s=1.5, emotion="sad"),
                ],
            )
        # Overlapping timestamps rejected
        with self.assertRaises(ValidationError):
            EmotionPrediction(
                modality="audio",
                primary_emotion="sad",
                segment_timestamps=[
                    EmotionSegmentTimestamp(start_s=0.0, end_s=1.5, emotion="sad"),
                    EmotionSegmentTimestamp(start_s=1.0, end_s=2.0, emotion="sad"),
                ],
            )

        # 4. Frozen model immutability & validated model_copy
        with self.assertRaises(ValidationError):
            p_ts.primary_emotion = "sad"  # type: ignore[misc]
        with self.assertRaises(ValidationError):
            p_ts.model_copy(update={"intensity": 1.5})
        copied_valid = p_ts.model_copy(update={"intensity": 0.4})
        self.assertAlmostEqual(copied_valid.intensity or 0.0, 0.4)

        dec = resolve_emotion_decision(text_prediction=p_ts.model_copy(update={"modality": "text"}))
        with self.assertRaises(ValidationError):
            dec.selected_emotion = "angry"  # type: ignore[misc]
        with self.assertRaises(ValidationError):
            dec.model_copy(update={"override_applied": True, "selected_emotion": "unknown"})

        # 5. Language alias mapping is immutable
        with self.assertRaises(TypeError):
            ws12_taxonomy._LANGUAGE_ALIASES["fr"] = "fr"  # type: ignore[index]

        # 6. Feature flag env parsing edge cases
        for falsy in ("", "0", "false", "FALSE", "no", "invalid_value"):
            with patch.dict(os.environ, {ENV_WS12_EMOTION_ENABLED: falsy}):
                self.assertFalse(is_ws12_emotion_enabled())
        for truthy in ("1", "true", "TRUE", "yes", "Yes"):
            with patch.dict(os.environ, {ENV_WS12_EMOTION_ENABLED: truthy}):
                self.assertTrue(is_ws12_emotion_enabled())

    def test_ws12_1_2_disgusted_taxonomy_aliases_schemas_and_decision_preservation(self) -> None:
        # 1. Canonical label presence and separation from non-canonical states
        self.assertEqual(len(WS12_EMOTION_LABELS), 8)
        self.assertIn("disgusted", WS12_EMOTION_LABELS)
        self.assertNotIn("unknown", WS12_EMOTION_LABELS)
        self.assertNotIn("undetermined", WS12_EMOTION_LABELS)
        self.assertNotIn("undetermined", WS12_UNDETERMINED_LABELS)

        for non_canon in ("unknown", "ambiguous", "undetermined"):
            with self.assertRaises(ValueError):
                normalize_emotion_label(non_canon, allow_undetermined=False)
        with self.assertRaises(ValueError):
            normalize_emotion_label("undetermined", allow_undetermined=True)

        # 2. Unambiguous aliases for 'disgusted' and existing 7 labels normalize cleanly
        for raw, expected in (
            ("disgusted", "disgusted"),
            ("Disgust", "disgusted"),
            (" repulsed ", "disgusted"),
            ("REVULSION", "disgusted"),
            ("happiness", "happy"),
            ("sadness", "sad"),
            ("anger", "angry"),
            ("fear", "fearful"),
            ("surprise", "surprised"),
            ("calmness", "calm"),
        ):
            self.assertEqual(normalize_emotion_label(raw, allow_undetermined=False), expected)
            self.assertEqual(normalize_emotion_label(raw, allow_undetermined=True), expected)

        with self.assertRaises(TypeError):
            ws12_taxonomy._EMOTION_ALIASES["bored"] = "sad"  # type: ignore[index]

        # 3. Primary, secondary, and timestamp support + duplicate/undetermined rejections
        p_dis = EmotionPrediction(
            modality="text",
            language="ta-en",
            primary_emotion="disgust",
            secondary_emotions=[EmotionScore(emotion="angry", score=0.3)],
            intensity=0.7,
            confidence=0.85,
            segment_timestamps=[EmotionSegmentTimestamp(start_s=0.0, end_s=1.2, emotion="revulsion")],
        )
        self.assertEqual(p_dis.primary_emotion, "disgusted")
        self.assertFalse(p_dis.needs_review)
        self.assertEqual(p_dis.segment_timestamps[0].emotion, "disgusted")

        p_sec = EmotionPrediction(
            modality="audio",
            language="ta",
            primary_emotion="angry",
            secondary_emotions=[EmotionScore(emotion="disgust", score=0.4)],
            confidence=0.8,
        )
        self.assertEqual(p_sec.secondary_emotions[0].emotion, "disgusted")
        self.assertEqual(EmotionPrediction.model_validate_json(p_dis.model_dump_json()), p_dis)

        # Primary duplicate (even via alias) and duplicate secondaries still rejected
        with self.assertRaises(ValidationError):
            EmotionPrediction(
                modality="text",
                primary_emotion="disgusted",
                secondary_emotions=[EmotionScore(emotion="disgust", score=0.2)],
            )
        with self.assertRaises(ValidationError):
            EmotionPrediction(
                modality="text",
                primary_emotion="angry",
                secondary_emotions=[
                    EmotionScore(emotion="disgusted", score=0.3),
                    EmotionScore(emotion="disgust", score=0.2),
                ],
            )
        with self.assertRaises(ValidationError):
            EmotionPrediction(
                modality="text",
                primary_emotion="disgusted",
                secondary_emotions=[EmotionScore(emotion="unknown", score=0.2)],
            )

        # 4. Decision resolution & manual override preservation with 'disgusted'
        a_dis = EmotionPrediction(
            modality="audio",
            language="ta-en",
            primary_emotion="disgusted",
            intensity=0.8,
            confidence=0.9,
        )
        dec_agree = resolve_emotion_decision(text_prediction=p_dis, audio_prediction=a_dis)
        self.assertEqual(dec_agree.selected_emotion, "disgusted")
        self.assertEqual(dec_agree.decision_reason, "text_audio_agreement")
        self.assertFalse(dec_agree.conflict_detected)

        t_unk = EmotionPrediction(modality="text", language="en", primary_emotion="unknown")
        dec_fallback = resolve_emotion_decision(text_prediction=t_unk, audio_prediction=a_dis)
        self.assertEqual(dec_fallback.selected_emotion, "disgusted")
        self.assertEqual(dec_fallback.decision_reason, "audio_fallback_from_undetermined_text")

        a_angry = EmotionPrediction(modality="audio", language="en", primary_emotion="angry", confidence=0.7)
        dec_conf = resolve_emotion_decision(text_prediction=p_dis, audio_prediction=a_angry)
        self.assertTrue(dec_conf.conflict_detected)
        self.assertEqual(dec_conf.selected_emotion, "disgusted")
        self.assertEqual(dec_conf.decision_reason, "modality_conflict_selected_text_higher_confidence")

        dec_ovr = resolve_emotion_decision(
            text_prediction=p_dis,
            audio_prediction=a_angry,
            manual_emotion="disgust",
            manual_intensity=0.55,
        )
        self.assertTrue(dec_ovr.override_applied)
        self.assertTrue(dec_ovr.conflict_detected)
        self.assertEqual(dec_ovr.selected_source, "manual_override")
        self.assertEqual(dec_ovr.selected_emotion, "disgusted")
        self.assertEqual(dec_ovr.decision_reason, "manual_override_with_modality_conflict")
        self.assertEqual(EmotionDecision.model_validate_json(dec_ovr.model_dump_json()), dec_ovr)


if __name__ == "__main__":
    unittest.main()
