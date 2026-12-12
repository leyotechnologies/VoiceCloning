"""Production hardening unit tests for src/engine/** (emotion, streaming, rewriter, audio)."""

import base64
import io
import json
import os
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch
import wave

_ROOT = Path(__file__).resolve().parents[2]
for _p in (str(_ROOT), str(_ROOT / "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import numpy as np
import soundfile as sf

from engine.audio import (
    WAV_FORMAT_PCM,
    detect_watermark,
    is_valid_wav_bytes,
    stitch_clips_with_manifest,
    stitch_wav_clips,
    validate_wav_bytes,
    write_stitched_bundle,
)
from engine.emotion import EmotionController, SUPPORTED_EMOTIONS
from engine.exceptions.errors import InvalidInputError
from engine.language import (
    GeminiTextRewriter,
    OpenAICompatibleTextRewriter,
    RuleBasedTextRewriter,
    build_text_rewriter,
)
from engine.profile.manager import VoiceProfileManager
from engine.provider.omnivoice import OmniVoiceAdapter
from engine.provider.streaming import (
    append_silence_wav,
    plan_streaming_chunks,
    split_text_for_streaming,
)


def _make_sine_wav(
    duration_s: float = 0.6,
    sr: int = 24000,
    channels: int = 1,
    amp: float = 0.2,
    freq: float = 220.0,
) -> bytes:
    n = int(round(duration_s * sr))
    t = np.linspace(0.0, duration_s, n, endpoint=False, dtype=np.float32)
    sig = (amp * np.sin(2.0 * np.pi * freq * t)).astype(np.float32)
    if channels > 1:
        sig = np.stack([sig] * channels, axis=1)
    buf = io.BytesIO()
    sf.write(buf, sig, sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()


class TestEmotionAndAdapterWiring(unittest.TestCase):
    def setUp(self):
        self.patcher = patch("omnivoice.OmniVoice")
        self.mock_omnivoice = self.patcher.start()
        self.mock_model = MagicMock()
        self.mock_omnivoice.from_pretrained.return_value = self.mock_model
        self.mock_model.create_voice_clone_prompt.return_value = MagicMock()
        t = np.linspace(0.0, 0.8, int(0.8 * 24000), endpoint=False, dtype=np.float32)
        self.mock_model.generate.return_value = [(0.15 * np.sin(2.0 * np.pi * 220.0 * t)).astype(np.float32)]
        self.adapter = OmniVoiceAdapter()

    def tearDown(self):
        self.patcher.stop()

    def test_emotion_controller_validation_and_clause_planning(self):
        ctrl = EmotionController()
        self.assertEqual(ctrl.supported_emotions, SUPPORTED_EMOTIONS)
        with self.assertRaises(InvalidInputError):
            ctrl.plan("Hello", requested_emotion="furious_unknown")
        with self.assertRaises(InvalidInputError):
            ctrl.plan("Hello", requested_speed=2.5)
        with self.assertRaises(InvalidInputError):
            ctrl.plan("Hello", requested_speed="fast")

        plans = ctrl.plan_clauses(
            ["This is awesome and wonderful!", "I am so sorry for this loss."],
            auto_sentiment=True,
        )
        self.assertEqual([p.emotion for p in plans], ["happy", "sad"])
        self.assertAlmostEqual(plans[0].speed_factor, 1.08)
        self.assertAlmostEqual(plans[1].speed_factor, 0.90)

    def test_legacy_synthesize_still_rejects_speed_and_emotion(self):
        vp = {"reference_audio": b"ref", "consent_status": "active"}
        with self.assertRaises(InvalidInputError):
            self.adapter.synthesize("Hello", vp, {"speed": 1.1})
        with self.assertRaises(InvalidInputError):
            self.adapter.synthesize("Hello", vp, {"emotion": "happy"})

    @patch("engine.monitor.resource.torch.cuda")
    def test_synthesize_long_and_stream_wire_emotion_sentiment_and_speed(self, mock_cuda):
        mock_cuda.is_available.return_value = True
        mock_cuda.mem_get_info.return_value = (int(1024**3 * 3.5), int(1024**3 * 6))
        vp = {"profile_id": "prof_1234567890abcdef", "reference_audio": b"ref", "consent_status": "active"}

        # Explicit emotion='whisper' + speed_ratio=1.15 on synthesize_long
        out = self.adapter.synthesize_long(
            "Keep this quiet. Second sentence.",
            vp,
            params={"emotion": "whisper", "speed_ratio": 1.15, "watermark": True, "normalize_loudness": True},
        )
        self.assertTrue(out.startswith(b"RIFF"))
        det = detect_watermark(out)
        self.assertTrue(det["detected"])
        self.assertTrue(det["verified"])
        for call in self.mock_model.generate.call_args_list:
            self.assertEqual(call.kwargs.get("instruct"), "whisper")
            self.assertAlmostEqual(call.kwargs.get("speed"), 1.15)

        # Auto-sentiment per-clause on synthesize_stream with loudness & watermark
        self.mock_model.generate.reset_mock()
        chunks = list(
            self.adapter.synthesize_stream(
                "This is awesome and wonderful! I am so sorry for this loss.",
                vp,
                params={"auto_sentiment": True, "normalize_loudness": True, "watermark": True},
            )
        )
        self.assertEqual(len(chunks), 2)
        speeds = [call.kwargs.get("speed") for call in self.mock_model.generate.call_args_list]
        self.assertAlmostEqual(speeds[0], 1.08)
        self.assertAlmostEqual(speeds[1], 0.90)
        for idx, total, wav_bytes, _clause in chunks:
            self.assertEqual(total, 2)
            det_chunk = detect_watermark(wav_bytes)
            self.assertTrue(det_chunk["detected"], f"Watermark missing on chunk {idx}")
            self.assertTrue(det_chunk["verified"])

    @patch("engine.monitor.resource.torch.cuda")
    def test_emotion_reference_cache_isolation(self, mock_cuda):
        mock_cuda.is_available.return_value = True
        mock_cuda.mem_get_info.return_value = (int(1024**3 * 3.5), int(1024**3 * 6))
        vp = {
            "profile_id": "prof_emo_cache_1234",
            "reference_audio": b"neutral_ref",
            "emotion_refs": {"happy": b"happy_ref"},
            "consent_status": "active",
        }
        self.adapter.synthesize("Neutral line.", vp, {})
        self.adapter.synthesize_long("Happy line.", vp, params={"emotion": "happy"})
        self.assertEqual(self.mock_model.create_voice_clone_prompt.call_count, 2)


class TestStreamingChunkingAndPacing(unittest.TestCase):
    def test_abbreviations_newlines_and_pacing_metadata(self):
        text = "Dr. Kumar paid Rs. 500 today.\nMr. Rao said, \"Awesome!\" Wait, is it ready?"
        planned = plan_streaming_chunks(text, first_chunk_max_chars=60, max_chunk_chars=90)
        texts = [c.text for c in planned]
        self.assertIn("Dr. Kumar paid Rs. 500 today.", texts[0])
        self.assertEqual(planned[0].boundary, "newline")
        self.assertGreater(planned[0].pause_after_ms, 0.0)
        self.assertEqual(planned[-1].pause_after_ms, 0.0)
        self.assertTrue(all(len(c) <= 90 for c in texts))
        self.assertLessEqual(len(texts[0]), 60)

    def test_word_wrap_and_long_token_splitting(self):
        long_token = "x" * 100
        chunks = split_text_for_streaming(long_token, first_chunk_max_chars=30, max_chunk_chars=40)
        self.assertEqual("".join(chunks), long_token)
        self.assertLessEqual(len(chunks[0]), 30)
        self.assertTrue(all(len(c) <= 40 for c in chunks[1:]))

    def test_append_silence_wav_adds_exact_frames(self):
        wav = _make_sine_wav(duration_s=0.5, sr=24000)
        padded = append_silence_wav(wav, silence_ms=200.0)
        with wave.open(io.BytesIO(padded), "rb") as wf:
            self.assertEqual(wf.getnframes(), int(0.7 * 24000))


class TestRewriterProduction(unittest.TestCase):
    def test_rule_based_rewriter_across_registers_and_languages(self):
        rb = RuleBasedTextRewriter()
        self.assertEqual(rb.rewrite("வணக்கம்", "ta", "casual"), "ஹலோ")
        self.assertEqual(rb.rewrite("வணக்கம்", "ta", "slang"), "ஹாய் பா")
        self.assertEqual(rb.rewrite("ஹலோ, வரேன்", "ta", "formal"), "வணக்கம், வருகிறேன்")
        self.assertEqual(rb.rewrite("Hi, I'm gonna go, thanks!", "en", "formal"), "Greetings, I am going to go, thank you very much!")
        self.assertEqual(rb.rewrite("Greetings, I cannot help.", "en", "casual"), "Hey, I can't help.")
        self.assertEqual(rb.rewrite("Hello friend, going to work", "en", "slang"), "Hey there buddy, gonna work")
        ta_en = rb.rewrite("Hey machi, வணக்கம்", "ta-en", "formal")
        self.assertIn("Vanakkam", ta_en)
        self.assertIn("nanba", ta_en)

    def test_openai_compatible_rewriter_and_factory(self):
        rw = OpenAICompatibleTextRewriter(api_key="", base_url="https://api.openai.com/v1")
        with self.assertRaises(InvalidInputError):
            rw.rewrite("Hello", "en", "casual")

        mock_resp = MagicMock()
        mock_resp.json.return_value = {
            "choices": [{"message": {"content": "வணக்கம் நண்பா!"}}]
        }
        with patch("engine.language.rewriter.httpx.post", return_value=mock_resp) as post_mock:
            local_rw = OpenAICompatibleTextRewriter(
                api_key="sk-test",
                base_url="http://localhost:11434/v1/",
                model="llama3.1",
            )
            out = local_rw.rewrite(
                "Hello friend",
                target_language="ta",
                register="casual",
                system_prompt="Be warm.",
                history=[{"role": "user", "content": "Hi"}, {"role": "assistant", "content": "Hello"}],
            )
            self.assertEqual(out, "வணக்கம் நண்பா!")
            call_kwargs = post_mock.call_args
            self.assertEqual(call_kwargs.args[0], "http://localhost:11434/v1/chat/completions")
            payload = call_kwargs.kwargs["json"]
            self.assertEqual(payload["model"], "llama3.1")
            self.assertEqual(len(payload["messages"]), 4)

        with patch.dict(os.environ, {"OPENAI_API_KEY": "sk-env"}, clear=False):
            self.assertIsInstance(build_text_rewriter(), OpenAICompatibleTextRewriter)
        with patch.dict(os.environ, {"OPENAI_API_KEY": "", "VOXORA_LLM_API_KEY": "", "VOXORA_LLM_BASE_URL": "", "OPENAI_BASE_URL": "", "GEMINI_API_KEY": "gem-env"}, clear=False):
            self.assertIsInstance(build_text_rewriter(), GeminiTextRewriter)
        with patch.dict(os.environ, {"OPENAI_API_KEY": "", "VOXORA_LLM_API_KEY": "", "VOXORA_LLM_BASE_URL": "", "OPENAI_BASE_URL": "", "GEMINI_API_KEY": ""}, clear=False):
            self.assertIsInstance(build_text_rewriter(), RuleBasedTextRewriter)


class TestAudioValidationAndStitcher(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_strict_wav_magic_byte_validation(self):
        wav = _make_sine_wav(duration_s=0.5, sr=24000)
        res = validate_wav_bytes(wav, allowed_formats=(WAV_FORMAT_PCM,), allowed_sample_rates=(24000,))
        self.assertTrue(res.valid)
        self.assertEqual(res.sample_rate, 24000)
        self.assertEqual(res.channels, 1)
        self.assertEqual(res.bits_per_sample, 16)
        self.assertAlmostEqual(res.duration_s, 0.5, places=3)

        self.assertFalse(is_valid_wav_bytes(b""))
        self.assertFalse(is_valid_wav_bytes(b"ID3" + b"\x00" * 100))
        self.assertFalse(is_valid_wav_bytes(b"RIFF" + struct.pack("<I", 100) + b"AVI " + b"\x00" * 100))
        # Truncated RIFF payload
        self.assertFalse(is_valid_wav_bytes(wav[:-20]))
        # Corrupt data subchunk size
        bad_riff = bytearray(wav)
        data_idx = bad_riff.find(b"data")
        struct.pack_into("<I", bad_riff, data_idx + 4, 999999)
        self.assertFalse(is_valid_wav_bytes(bytes(bad_riff)))

    def test_profile_manager_rejects_corrupt_riff_payload(self):
        key_b64 = base64.b64encode(os.urandom(32)).decode("ascii")
        with patch.dict(os.environ, {"VOXORA_MASTER_KEY": key_b64}):
            mgr = VoiceProfileManager(storage_dir=self.temp_dir)
            fake_riff = b"RIFF" + struct.pack("<I", 500) + b"WAVEfmt " + b"\x00" * 50
            with self.assertRaises(InvalidInputError):
                mgr.register_profile(
                    fake_riff,
                    "Bad Wav",
                    {"subject_type": "self", "statement_version": "v1", "scope": ["tts_synthesis"], "granted": True},
                )

    def test_multi_clip_stitching_manifest_and_bundle(self):
        c1 = _make_sine_wav(duration_s=0.5, sr=16000, channels=1, amp=0.05)
        c2 = _make_sine_wav(duration_s=0.6, sr=48000, channels=2, amp=0.3)

        stitched_wav, manifest = stitch_clips_with_manifest(
            [
                {"wav_bytes": c1, "clip_id": "intro", "text": "Hello", "speaker": "A", "pause_after_ms": 150.0},
                {"wav_bytes": c2, "clip_id": "outro", "text": "World", "speaker": "B"},
            ],
            target_sr=24000,
            normalize_clips=True,
            normalize_output=True,
            watermark=True,
            profile_id="prof_stitch_12345678",
        )
        val = validate_wav_bytes(stitched_wav, allowed_sample_rates=(24000,), allowed_channels=(1,))
        self.assertTrue(val.valid)
        self.assertEqual(manifest.clip_count, 2)
        self.assertEqual(len(manifest.segments), 2)
        self.assertEqual(manifest.segments[0].clip_id, "intro")
        self.assertEqual(manifest.segments[0].gap_after_ms, 150.0)
        self.assertEqual(manifest.segments[1].gap_after_ms, 0.0)
        self.assertGreater(manifest.segments[1].start_s, manifest.segments[0].end_s)
        det = detect_watermark(stitched_wav)
        self.assertTrue(det["detected"])
        self.assertTrue(det["verified"])

        # Simple wrapper & disk bundle
        wav_only = stitch_wav_clips([c1, c2], default_gap_ms=50.0)
        self.assertTrue(is_valid_wav_bytes(wav_only))

        out_wav = Path(self.temp_dir) / "bundle.wav"
        wav_p, man_p, man_obj = write_stitched_bundle(out_wav, [c1, c2])
        self.assertTrue(wav_p.is_file())
        self.assertTrue(man_p.is_file())
        parsed = json.loads(man_p.read_text(encoding="utf-8"))
        self.assertEqual(parsed["output_sha256"], man_obj.output_sha256)

        with self.assertRaises(InvalidInputError):
            stitch_clips_with_manifest([c1, b"not-a-wav"])


if __name__ == "__main__":
    unittest.main()
