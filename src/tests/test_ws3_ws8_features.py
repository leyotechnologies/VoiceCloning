"""Offline integration and unit tests for WS3, WS4, WS5, WS7, and WS8 features."""

import base64
import io
import json
import os
from pathlib import Path
import shutil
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
from fastapi.testclient import TestClient

from api import app as app_module
from api.security import rate_limiter
from engine.audio.formats import export_audio_format, normalize_loudness
from engine.audio.watermark import detect_watermark, embed_watermark
from engine.emotion.controller import analyze_text_sentiment, plan_expressive_controls
from engine.exceptions.errors import InvalidInputError
from engine.profile.manager import VoiceProfileManager
from engine.provider.omnivoice import OmniVoiceAdapter
from engine.provider.streaming import crossfade_wav_chunks, split_text_for_streaming


def _make_clean_wav(duration_s: float = 5.5, sr: int = 16000, amp: float = 0.25) -> bytes:
    t = np.linspace(0, duration_s, int(duration_s * sr), endpoint=False, dtype=np.float32)
    sig = amp * np.sin(2.0 * np.pi * 220.0 * t).astype(np.float32)
    buf = io.BytesIO()
    sf.write(buf, sig, sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def _dummy_emb(mono: np.ndarray, sr: int) -> np.ndarray:
    vec = np.zeros(64, dtype=np.float32)
    vec[0] = 1.0
    return vec


class TestWS3ThroughWS8Features(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.master_key = base64.b64encode(os.urandom(32)).decode("ascii")
        self.env_patcher = patch.dict(os.environ, {"VOXORA_MASTER_KEY": self.master_key})
        self.env_patcher.start()
        rate_limiter.reset()

        self.mock_adapter = MagicMock(spec=OmniVoiceAdapter)
        self.mock_adapter.MODEL_VERSION = "omnivoice-0.2.1"
        self.mock_adapter._prompt_cache = {}
        self.clean_24k = _make_clean_wav(duration_s=1.2, sr=24000, amp=0.2)
        self.mock_adapter.synthesize.return_value = self.clean_24k
        self.mock_adapter.synthesize_long.return_value = self.clean_24k
        self.mock_adapter.synthesize_stream.side_effect = lambda *a, **kw: iter([
            (0, 2, self.clean_24k, "Hello."),
            (1, 2, self.clean_24k, "World."),
        ])

        self.mgr = VoiceProfileManager(
            storage_dir=self.temp_dir,
            embedding_fn=_dummy_emb,
            on_revoke=self.mock_adapter.invalidate_prompt,
        )
        self.p1 = patch.object(app_module, "voice_adapter", self.mock_adapter)
        self.p2 = patch.object(app_module, "voice_profile_manager", self.mgr)
        self.p1.start()
        self.p2.start()
        self.client = TestClient(app_module.app)

    def tearDown(self):
        self.p2.stop()
        self.p1.stop()
        self.env_patcher.stop()
        shutil.rmtree(self.temp_dir, ignore_errors=True)
        rate_limiter.reset()

    def test_watermark_roundtrip_and_tamper_detection(self):
        wav = _make_clean_wav(duration_s=1.5, sr=24000, amp=0.2)
        marked, prov = embed_watermark(wav, profile_id="prof_1234567890abcdef")
        det = detect_watermark(marked)
        self.assertTrue(det["detected"])
        self.assertTrue(det["verified"])
        self.assertEqual(det["payload"]["sig"], prov["sig"])

        # Corrupting samples invalidates detection
        tampered = marked[:60] + b"\xff\x00" * 40 + marked[140:]
        det_bad = detect_watermark(tampered)
        self.assertFalse(det_bad["detected"] and det_bad["verified"])

    def test_formats_ulaw_and_loudness_normalization(self):
        quiet = _make_clean_wav(duration_s=1.0, sr=24000, amp=0.02)
        normed = normalize_loudness(quiet, target_dbfs=-18.0)
        data, sr = sf.read(io.BytesIO(normed), dtype="float32")
        self.assertEqual(sr, 24000)
        rms = float(np.sqrt(np.mean(np.square(data))))
        self.assertGreater(20.0 * np.log10(rms), -21.0)

        ulaw_bytes, mime = export_audio_format(normed, fmt="ulaw_8k")
        self.assertEqual(mime, "audio/basic")
        info = sf.info(io.BytesIO(ulaw_bytes))
        self.assertEqual(info.samplerate, 8000)
        self.assertEqual(info.subtype, "ULAW")

    def test_streaming_chunker_and_crossfade(self):
        text = "வணக்கம் நண்பா. இன்று வானிலை மிகவும் நன்றாக உள்ளது! This is the second clause; final check."
        chunks = split_text_for_streaming(text, first_chunk_max_chars=30, max_chunk_chars=80)
        self.assertGreaterEqual(len(chunks), 3)
        self.assertLessEqual(len(chunks[0]), 30)

        joined = crossfade_wav_chunks([self.clean_24k, self.clean_24k], crossfade_ms=40.0)
        with wave.open(io.BytesIO(joined), "rb") as wf:
            self.assertEqual(wf.getframerate(), 24000)
            self.assertEqual(wf.getnchannels(), 1)

    def test_expressive_controls_and_sentiment(self):
        self.assertEqual(analyze_text_sentiment("This is awesome and wonderful!"), "happy")
        self.assertEqual(analyze_text_sentiment("I am so sorry for this loss."), "sad")
        plan = plan_expressive_controls("Hello", requested_emotion="whisper", requested_speed=1.2)
        self.assertEqual(plan.omnivoice_instruct, "whisper")
        self.assertAlmostEqual(plan.speed_factor, 1.2)

        adapter = OmniVoiceAdapter()
        with self.assertRaises(InvalidInputError):
            adapter.synthesize_long("Hello", {}, params={"speed_ratio": 4.0})

    def test_api_key_isolation_rate_limit_and_consent_scope(self):
        with patch.dict(os.environ, {"VOXORA_API_KEYS": "alice:k_alice,bob:k_bob", "VOXORA_RATE_LIMIT_PER_MIN": "20"}):
            # Missing key -> 401
            r_unauth = self.client.get("/profiles")
            self.assertEqual(r_unauth.status_code, 401)

            # Register as Alice with scope ["tts_synthesis"] (no "voice_agent")
            wav = _make_clean_wav()
            r_reg = self.client.post(
                "/profiles",
                headers={"X-API-Key": "k_alice"},
                files={"file": ("ref.wav", wav, "audio/wav")},
                data={
                    "name": "Alice Voice",
                    "subject_type": "self",
                    "statement_version": "v1",
                    "scope": '["tts_synthesis"]',
                },
            )
            self.assertEqual(r_reg.status_code, 201, r_reg.text)
            pid = r_reg.json()["profile_id"]

            # Bob cannot read or synthesize Alice's profile -> 403
            r_bob = self.client.get(f"/profiles/{pid}", headers={"X-API-Key": "k_bob"})
            self.assertEqual(r_bob.status_code, 403)

            # Scope enforcement: voice_agent context denied -> 403
            r_scope = self.client.post(
                "/agent/chat",
                headers={"X-API-Key": "k_alice"},
                json={"voice_profile_id": pid, "user_text": "Hi"},
            )
            self.assertEqual(r_scope.status_code, 403)

            # Export, rename, and delete with receipt as Alice
            r_patch = self.client.patch(
                f"/profiles/{pid}",
                headers={"X-API-Key": "k_alice"},
                json={"name": "Alice Primary", "is_primary_active": True},
            )
            self.assertEqual(r_patch.status_code, 200)
            self.assertEqual(r_patch.json()["name"], "Alice Primary")

            r_exp = self.client.get(f"/profiles/{pid}/export", headers={"X-API-Key": "k_alice"})
            self.assertEqual(r_exp.status_code, 200)
            self.assertIn("export_sha256", r_exp.json())

            r_del = self.client.delete(f"/profiles/{pid}", headers={"X-API-Key": "k_alice"})
            self.assertEqual(r_del.status_code, 200)
            self.assertIn("receipt_sha256", r_del.json()["deletion_receipt"])

        # Rate limit check
        with patch.dict(os.environ, {"VOXORA_API_KEYS": "rl:k_rl", "VOXORA_RATE_LIMIT_PER_MIN": "2"}):
            rate_limiter.reset()
            self.assertEqual(self.client.get("/metrics", headers={"X-API-Key": "k_rl"}).status_code, 200)
            self.assertEqual(self.client.get("/metrics", headers={"X-API-Key": "k_rl"}).status_code, 200)
            self.assertEqual(self.client.get("/metrics", headers={"X-API-Key": "k_rl"}).status_code, 429)

    def test_routes_streaming_websocket_languages_agent_ui(self):
        # Register open-mode profile
        wav = _make_clean_wav()
        pid = self.client.post(
            "/profiles",
            files={"file": ("ref.wav", wav, "audio/wav")},
            data={
                "name": "UI Speaker",
                "subject_type": "self",
                "statement_version": "v1",
                "scope": '["tts_synthesis","voice_agent"]',
            },
        ).json()["profile_id"]

        self.assertEqual(self.client.get("/languages").status_code, 200)
        r_pre = self.client.post("/text/preprocess", json={"text": "Vanakkam Rs. 500", "language": "ta-en"})
        self.assertEqual(r_pre.status_code, 200)
        self.assertIn("வணக்கம்", r_pre.json()["processed_text"])

        r_rew = self.client.post("/text/rewrite", json={"text": "வணக்கம்", "target_language": "ta", "register": "casual"})
        self.assertEqual(r_rew.status_code, 200)
        self.assertEqual(r_rew.json()["rewritten_text"], "ஹலோ")

        # HTTP streaming
        r_stream = self.client.post("/synthesize/stream", json={"text": "Hello. World!", "voice_profile_id": pid})
        self.assertEqual(r_stream.status_code, 200)
        lines = [json.loads(line) for line in r_stream.text.strip().splitlines()]
        self.assertEqual(len(lines), 2)

        # WebSocket streaming
        with self.client.websocket_connect("/ws/synthesize") as ws:
            ws.send_text(json.dumps({"text": "Hello. World!", "voice_profile_id": pid}))
            ev1 = ws.receive_json()
            self.assertEqual(ev1["event"], "ttfa")
            ev2 = ws.receive_json()
            self.assertEqual(ev2["event"], "chunk_meta")
            bin1 = ws.receive_bytes()
            self.assertTrue(bin1.startswith(b"RIFF"))

        # Watermark verify endpoint
        r_synth = self.client.post("/synthesize", json={"text": "Watermarked output.", "voice_profile_id": pid})
        self.assertEqual(r_synth.status_code, 200)
        r_wm = self.client.post("/watermark/verify", files={"file": ("out.wav", r_synth.content, "audio/wav")})
        self.assertTrue(r_wm.json()["detected"])
        self.assertTrue(r_wm.json()["verified"])

        # Agent + UI pages
        r_agent = self.client.post("/agent/chat", json={"voice_profile_id": pid, "user_text": "வணக்கம்"})
        self.assertEqual(r_agent.status_code, 200)
        self.assertIn("audio_base64", r_agent.json())

        self.assertEqual(self.client.get("/dashboard").status_code, 200)
        self.assertEqual(self.client.get("/listening-test").status_code, 200)
        self.assertEqual(self.client.get("/metrics").status_code, 200)

        # PWA, consent-challenge, Alexa, Twilio 8kHz, and mocked ASR
        r_pwa = self.client.get("/manifest.webmanifest")
        self.assertEqual(r_pwa.status_code, 200)
        self.assertEqual(r_pwa.json()["short_name"], "VOXORA")

        r_ch = self.client.post("/profiles/consent-challenge", data={"subject_name": "Santhosh"})
        self.assertEqual(r_ch.status_code, 200)
        self.assertIn("Santhosh", r_ch.json()["phrase"])

        r_alexa = self.client.post("/integrations/alexa", json={"request": {"type": "LaunchRequest"}})
        self.assertEqual(r_alexa.status_code, 200)
        self.assertEqual(r_alexa.json()["response"]["outputSpeech"]["type"], "SSML")

        r_twiml = self.client.post("/voice/twilio/twiml?play_url=https://example.com/audio.wav")
        self.assertEqual(r_twiml.status_code, 200)
        self.assertIn("<Play>", r_twiml.text)

        r_twaud = self.client.post("/voice/twilio/audio", json={"text": "Phone audio", "voice_profile_id": pid})
        self.assertEqual(r_twaud.status_code, 200)
        self.assertEqual(r_twaud.headers.get("content-type"), "audio/basic")

        with patch("api.app.transcribe_audio_bytes", return_value={"text": "Hello mic", "language": "english", "model": "mock"}):
            r_asr = self.client.post("/asr/transcribe", files={"file": ("mic.wav", wav, "audio/wav")}, data={"language": "en"})
            self.assertEqual(r_asr.status_code, 200)
            self.assertEqual(r_asr.json()["text"], "Hello mic")


if __name__ == "__main__":
    unittest.main()
