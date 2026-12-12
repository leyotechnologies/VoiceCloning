"""Production hardening tests for VOXORA FastAPI platform (CORS, tracing, headers, 413, prod guard, /ready, verify-consent, multi-turn agent, batch, /sw.js, expressive streaming/WS)."""

import base64
import io
import json
import logging
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

_ROOT = Path(__file__).resolve().parents[2]
for _p in (str(_ROOT), str(_ROOT / "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from api import app as app_module
from api.security import rate_limiter, read_upload_with_limit, ws_ticket_store
from engine.language import GeminiTextRewriter
from engine.profile.manager import VoiceProfileManager
from engine.provider.omnivoice import OmniVoiceAdapter


def _make_clean_wav(duration_s: float = 5.5, sr: int = 16000, amp: float = 0.25) -> bytes:
    t = np.linspace(0, duration_s, int(duration_s * sr), endpoint=False, dtype=np.float32)
    sig = amp * np.sin(2.0 * np.pi * 220.0 * t).astype(np.float32)
    buf = io.BytesIO()
    sf.write(buf, sig, sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def _emb_a(mono: np.ndarray, sr: int) -> np.ndarray:
    vec = np.zeros(16, dtype=np.float32)
    vec[0] = 1.0
    return vec


class _LogCaptureHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.records: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(self.format(record))


class TestAPIProductionHardening(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.master_key = base64.b64encode(os.urandom(32)).decode("ascii")
        self.env_patcher = patch.dict(os.environ, {"VOXORA_MASTER_KEY": self.master_key})
        self.env_patcher.start()
        rate_limiter.reset()
        ws_ticket_store.reset()
        app_module.consent_challenge_store.reset()
        with app_module._AGENT_SESSIONS_LOCK:
            app_module._AGENT_SESSIONS.clear()

        self.mock_adapter = MagicMock(spec=OmniVoiceAdapter)
        self.mock_adapter.MODEL_VERSION = "omnivoice-0.2.1"
        self.mock_adapter._prompt_cache = {}
        self.mock_adapter.model = None
        self.clean_24k = _make_clean_wav(duration_s=1.2, sr=24000, amp=0.15)
        self.mock_adapter.synthesize.return_value = self.clean_24k
        self.mock_adapter.synthesize_long.return_value = self.clean_24k
        self.mock_adapter.synthesize_stream.side_effect = lambda *a, **kw: iter([
            (0, 2, self.clean_24k, "Hello."),
            (1, 2, self.clean_24k, "World."),
        ])

        self.mgr = VoiceProfileManager(
            storage_dir=self.temp_dir,
            embedding_fn=_emb_a,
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

    def _register_profile(self, headers=None, scope='["tts_synthesis","voice_agent"]') -> str:
        wav = _make_clean_wav()
        resp = self.client.post(
            "/profiles",
            headers=headers or {},
            files={"file": ("ref.wav", wav, "audio/wav")},
            data={
                "name": "Prod Speaker",
                "subject_type": "self",
                "statement_version": "v1.0",
                "scope": scope,
            },
        )
        self.assertEqual(resp.status_code, 201, resp.text)
        return resp.json()["profile_id"]

    def test_cors_allowlist_and_preflight(self):
        with patch.dict(os.environ, {"VOXORA_CORS_ORIGINS": "https://app.voxora.local,http://localhost:3000"}):
            pre = self.client.options(
                "/health",
                headers={
                    "Origin": "https://app.voxora.local",
                    "Access-Control-Request-Method": "GET",
                    "Access-Control-Request-Headers": "X-API-Key,Content-Type",
                },
            )
            self.assertEqual(pre.status_code, 200)
            self.assertEqual(pre.headers.get("access-control-allow-origin"), "https://app.voxora.local")
            self.assertEqual(pre.headers.get("access-control-allow-credentials"), "true")

            disallowed = self.client.get("/health", headers={"Origin": "https://evil.example.com"})
            self.assertEqual(disallowed.status_code, 200)
            self.assertIsNone(disallowed.headers.get("access-control-allow-origin"))

        with patch.dict(os.environ, {"VOXORA_CORS_ORIGINS": "*"}):
            wild = self.client.get("/health", headers={"Origin": "https://any.example.com"})
            self.assertEqual(wild.headers.get("access-control-allow-origin"), "*")
            self.assertIsNone(wild.headers.get("access-control-allow-credentials"))

    def test_request_id_security_headers_and_non_secret_logs(self):
        api_logger = logging.getLogger("voxora.api")
        prev_level = api_logger.level
        api_logger.setLevel(logging.INFO)
        handler = _LogCaptureHandler()
        api_logger.addHandler(handler)
        try:
            with patch.dict(os.environ, {"VOXORA_API_KEYS": "alice:super_secret_api_key_xyz"}):
                r = self.client.get(
                    "/profiles",
                    headers={"X-API-Key": "super_secret_api_key_xyz", "X-Request-ID": "trace-abc-123"},
                )
                self.assertEqual(r.status_code, 200)
                self.assertEqual(r.headers.get("x-request-id"), "trace-abc-123")
                self.assertEqual(r.headers.get("x-content-type-options"), "nosniff")
                self.assertEqual(r.headers.get("x-frame-options"), "DENY")
                self.assertIn("microphone=(self)", r.headers.get("permissions-policy", ""))
                self.assertEqual(r.headers.get("cache-control"), "no-store")

                # Invalid characters in X-Request-ID are replaced by a clean UUID
                r_bad = self.client.get("/health", headers={"X-Request-ID": "bad id with spaces!"})
                self.assertNotEqual(r_bad.headers.get("x-request-id"), "bad id with spaces!")
                self.assertGreaterEqual(len(r_bad.headers.get("x-request-id", "")), 16)

                # Dashboard remains accessible without no-store breaking PWA/caching semantics
                r_dash = self.client.get("/dashboard")
                self.assertEqual(r_dash.status_code, 200)
                self.assertNotEqual(r_dash.headers.get("cache-control"), "no-store")
        finally:
            api_logger.removeHandler(handler)
            api_logger.setLevel(prev_level)

        joined = "\n".join(handler.records)
        self.assertIn("trace-abc-123", joined)
        self.assertNotIn("super_secret_api_key_xyz", joined)
        self.assertNotIn(self.master_key, joined)
        first_log = json.loads(handler.records[0])
        self.assertEqual(first_log["event"], "http_request")
        self.assertEqual(first_log["request_id"], "trace-abc-123")
        self.assertEqual(first_log["status_code"], 200)

    def test_max_upload_size_guard_413(self):
        with patch.dict(os.environ, {"VOXORA_MAX_UPLOAD_BYTES": "1024"}):
            big_wav = _make_clean_wav(duration_s=0.5, sr=16000)
            self.assertGreater(len(big_wav), 1024)

            # Middleware Content-Length guard
            r_prof = self.client.post(
                "/profiles",
                files={"file": ("big.wav", big_wav, "audio/wav")},
                data={
                    "name": "Big",
                    "subject_type": "self",
                    "statement_version": "v1",
                    "scope": '["tts_synthesis"]',
                },
            )
            self.assertEqual(r_prof.status_code, 413)
            self.assertTrue(r_prof.headers.get("x-request-id"))

            r_wm = self.client.post(
                "/watermark/verify",
                files={"file": ("big.wav", big_wav, "audio/wav")},
            )
            self.assertEqual(r_wm.status_code, 413)

            # Direct upload reader limit (covers chunked uploads without Content-Length)
            import asyncio
            from fastapi import HTTPException

            fake_upload = MagicMock()
            fake_upload.read = MagicMock(side_effect=[b"a" * 600, b"b" * 600, b""])

            async def _run():
                async def _async_read(_n=-1):
                    return fake_upload.read(_n)
                mock_up = MagicMock()
                mock_up.read = _async_read
                return await read_upload_with_limit(mock_up, max_bytes=1024)

            with self.assertRaises(HTTPException) as ctx:
                asyncio.run(_run())
            self.assertEqual(ctx.exception.status_code, 413)

    def test_production_startup_fail_closed_and_ready_probe(self):
        # Missing VOXORA_MASTER_KEY in production -> startup fails
        with patch.dict(os.environ, {"VOXORA_ENV": "production", "VOXORA_MASTER_KEY": "", "VOXORA_API_KEYS": "u:k1"}):
            with self.assertRaises(RuntimeError):
                with TestClient(app_module.app):
                    pass

        # Missing VOXORA_API_KEYS in production -> startup fails
        with patch.dict(os.environ, {"VOXORA_ENV": "production", "VOXORA_MASTER_KEY": self.master_key, "VOXORA_API_KEYS": ""}):
            with self.assertRaises(RuntimeError):
                with TestClient(app_module.app):
                    pass

        # Both configured -> startup succeeds and /ready returns 200
        with patch.dict(os.environ, {"VOXORA_ENV": "production", "VOXORA_MASTER_KEY": self.master_key, "VOXORA_API_KEYS": "u:k1"}):
            with TestClient(app_module.app) as prod_client:
                r_ready = prod_client.get("/ready")
                self.assertEqual(r_ready.status_code, 200)
                body = r_ready.json()
                self.assertTrue(body["ready"])
                self.assertEqual(body["status"], "ready")
                self.assertTrue(body["checks"]["master_key_configured"])
                self.assertTrue(body["checks"]["auth_configured"])

        # Runtime /ready returns 503 if production config missing or preload required without model
        with patch.dict(os.environ, {"VOXORA_ENV": "production", "VOXORA_API_KEYS": ""}):
            r_not_ready = self.client.get("/ready")
            self.assertEqual(r_not_ready.status_code, 503)
            self.assertFalse(r_not_ready.json()["ready"])
            self.assertEqual(r_not_ready.json()["status"], "not_ready")

        with patch.dict(os.environ, {"VOXORA_PRELOAD_MODEL": "1"}):
            r_preload = self.client.get("/ready")
            self.assertEqual(r_preload.status_code, 503)
            self.assertIn("OmniVoice model is not loaded", " ".join(r_preload.json()["issues"]))

    def test_verify_consent_endpoint_pass_and_rejects(self):
        pid = self._register_profile()
        ch1 = self.client.post(
            "/profiles/consent-challenge", data={"subject_name": "Priya", "profile_id": pid}
        ).json()
        spoken_wav = _make_clean_wav(duration_s=3.0, sr=16000, amp=0.22)

        with patch("api.app.transcribe_audio_bytes", return_value={"text": ch1["phrase"], "language": "english", "model": "mock"}):
            ok_resp = self.client.post(
                "/profiles/verify-consent",
                files={"file": ("consent1.wav", spoken_wav, "audio/wav")},
                data={"profile_id": pid, "expected_phrase": ch1["phrase"], "challenge_id": ch1["challenge_id"]},
            )
        self.assertEqual(ok_resp.status_code, 200, ok_resp.text)
        ok_data = ok_resp.json()
        self.assertTrue(ok_data["passed"])
        self.assertEqual(ok_data["profile_id"], pid)
        self.assertEqual(ok_data["challenge_id"], ch1["challenge_id"])
        self.assertGreaterEqual(ok_data["speaker_similarity"], 0.99)

        # Wrong spoken phrase fails CER check (distinct challenge + distinct WAV sample)
        ch2 = self.client.post(
            "/profiles/consent-challenge", data={"subject_name": "Priya", "profile_id": pid}
        ).json()
        spoken_wav_2 = _make_clean_wav(duration_s=3.1, sr=16000, amp=0.21)
        with patch("api.app.transcribe_audio_bytes", return_value={"text": "completely wrong words", "language": "english", "model": "mock"}):
            bad_txt = self.client.post(
                "/profiles/verify-consent",
                files={"file": ("consent2.wav", spoken_wav_2, "audio/wav")},
                data={"profile_id": pid, "expected_phrase": ch2["phrase"], "challenge_id": ch2["challenge_id"]},
            )
        self.assertEqual(bad_txt.status_code, 200)
        self.assertFalse(bad_txt.json()["passed"])
        self.assertTrue(any("cer" in r.lower() for r in bad_txt.json()["reasons"]))

        # Impostor voice fails similarity check
        ch3 = self.client.post(
            "/profiles/consent-challenge", data={"subject_name": "Priya", "profile_id": pid}
        ).json()
        spoken_wav_3 = _make_clean_wav(duration_s=3.2, sr=16000, amp=0.20)
        with patch("api.app.transcribe_audio_bytes", return_value={"text": ch3["phrase"], "language": "english", "model": "mock"}), \
             patch("api.app.compute_speaker_similarity_from_wav", return_value=0.10):
            bad_spk = self.client.post(
                "/profiles/verify-consent",
                files={"file": ("consent3.wav", spoken_wav_3, "audio/wav")},
                data={"profile_id": pid, "expected_phrase": ch3["phrase"], "challenge_id": ch3["challenge_id"]},
            )
        self.assertEqual(bad_spk.status_code, 200)
        self.assertFalse(bad_spk.json()["passed"])
        self.assertTrue(any("similarity" in r.lower() for r in bad_spk.json()["reasons"]))

        # Revoked profile returns 403
        ch4 = self.client.post(
            "/profiles/consent-challenge", data={"subject_name": "Priya", "profile_id": pid}
        ).json()
        self.client.post(f"/profiles/{pid}/revoke")
        rev_resp = self.client.post(
            "/profiles/verify-consent",
            files={"file": ("consent4.wav", spoken_wav_3, "audio/wav")},
            data={"profile_id": pid, "expected_phrase": ch4["phrase"], "challenge_id": ch4["challenge_id"]},
        )
        self.assertEqual(rev_resp.status_code, 403)

    def test_agent_chat_multiturn_session_history_and_system_prompt(self):
        pid = self._register_profile()
        r1 = self.client.post(
            "/agent/chat",
            json={
                "voice_profile_id": pid,
                "user_text": "வணக்கம்",
                "target_language": "ta",
                "register": "casual",
                "session_id": "sess-001",
                "system_prompt": "Keep responses warm and concise.",
                "emotion": "happy",
                "normalize_loudness": True,
            },
        )
        self.assertEqual(r1.status_code, 200, r1.text)
        d1 = r1.json()
        self.assertEqual(d1["session_id"], "sess-001")
        self.assertEqual(d1["system_prompt"], "Keep responses warm and concise.")
        self.assertEqual(d1["turn_count"], 1)
        self.assertEqual(len(d1["history"]), 2)
        self.assertEqual(d1["reply_text"], "ஹலோ")
        self.assertEqual(d1["media_type"], "audio/wav")

        # Turn 2 reuses server-side session history & system_prompt
        r2 = self.client.post(
            "/agent/chat",
            json={
                "voice_profile_id": pid,
                "user_text": "நன்றி",
                "target_language": "ta",
                "register": "casual",
                "session_id": "sess-001",
            },
        )
        self.assertEqual(r2.status_code, 200, r2.text)
        d2 = r2.json()
        self.assertEqual(d2["turn_count"], 2)
        self.assertEqual(len(d2["history"]), 4)
        self.assertEqual(d2["system_prompt"], "Keep responses warm and concise.")

        # LLM rewriter receives formatted system_prompt + history
        mock_rewriter = MagicMock(spec=GeminiTextRewriter)
        mock_rewriter.rewrite.return_value = "Sure!"
        with patch("api.app.build_text_rewriter", return_value=mock_rewriter):
            r3 = self.client.post(
                "/agent/chat",
                json={
                    "voice_profile_id": pid,
                    "user_text": "Tell me more",
                    "target_language": "en",
                    "register": "neutral",
                    "system_prompt": "You are VOXORA.",
                    "history": [{"role": "user", "content": "Hi"}, {"role": "assistant", "content": "Hello"}],
                },
            )
            self.assertEqual(r3.status_code, 200)
            self.assertEqual(r3.json()["reply_text"], "Sure!")
            called_prompt = mock_rewriter.rewrite.call_args[0][0]
            self.assertIn("You are VOXORA.", called_prompt)
            self.assertIn("Conversation history:", called_prompt)

    def test_synthesize_batch_and_service_worker(self):
        pid = self._register_profile()
        r_sw = self.client.get("/sw.js")
        self.assertEqual(r_sw.status_code, 200)
        self.assertIn("application/javascript", r_sw.headers.get("content-type", ""))
        self.assertEqual(r_sw.headers.get("service-worker-allowed"), "/")
        self.assertIn("CACHE_NAME", r_sw.text)

        r_batch = self.client.post(
            "/synthesize/batch",
            json={
                "voice_profile_id": pid,
                "lines": ["First sentence.", "Second sentence."],
                "params": {
                    "format": "ulaw_8k",
                    "normalize_loudness": True,
                    "emotion": "calm",
                    "speed_ratio": 0.95,
                    "language": "en",
                },
            },
        )
        self.assertEqual(r_batch.status_code, 200, r_batch.text)
        bdata = r_batch.json()
        self.assertEqual(bdata["count"], 2)
        self.assertEqual(bdata["format"], "ulaw_8k")
        self.assertEqual(bdata["media_type"], "audio/basic")
        self.assertEqual(len(bdata["results"]), 2)
        for item in bdata["results"]:
            raw = base64.b64decode(item["audio_base64"])
            self.assertTrue(raw.startswith(b"RIFF"))
            self.assertEqual(item["media_type"], "audio/basic")

        # Empty batch rejected with 400
        r_empty = self.client.post("/synthesize/batch", json={"voice_profile_id": pid, "lines": []})
        self.assertEqual(r_empty.status_code, 400)

    def test_expressive_controls_and_formats_across_long_stream_ws_and_strict_legacy(self):
        pid = self._register_profile()

        # Legacy /synthesize STILL strictly rejects params.speed and params.emotion
        r_legacy_speed = self.client.post(
            "/synthesize",
            json={"text": "Hello", "voice_profile_id": pid, "params": {"speed": 1.2}},
        )
        self.assertEqual(r_legacy_speed.status_code, 400)
        r_legacy_emo = self.client.post(
            "/synthesize",
            json={"text": "Hello", "voice_profile_id": pid, "params": {"emotion": "happy"}},
        )
        self.assertEqual(r_legacy_emo.status_code, 400)

        # /synthesize/long accepts format, normalize_loudness, emotion, auto_sentiment, speed_ratio
        r_long = self.client.post(
            "/synthesize/long",
            json={
                "text": "Hello world! This is great.",
                "voice_profile_id": pid,
                "params": {
                    "format": "ulaw_8k",
                    "normalize_loudness": True,
                    "emotion": "happy",
                    "auto_sentiment": True,
                    "speed_ratio": 1.15,
                },
            },
        )
        self.assertEqual(r_long.status_code, 200, r_long.text)
        self.assertEqual(r_long.headers.get("content-type"), "audio/basic")
        fwd_params = self.mock_adapter.synthesize_long.call_args.kwargs["params"]
        self.assertEqual(fwd_params["emotion"], "happy")
        self.assertEqual(fwd_params["expressive_emotion"], "happy")
        self.assertTrue(fwd_params["auto_sentiment"])
        self.assertAlmostEqual(fwd_params["speed_ratio"], 1.15)

        # Invalid format / emotion rejected cleanly with 400
        r_bad_fmt = self.client.post(
            "/synthesize/long",
            json={"text": "Hello", "voice_profile_id": pid, "params": {"format": "aac"}},
        )
        self.assertEqual(r_bad_fmt.status_code, 400)
        r_bad_emo = self.client.post(
            "/synthesize/long",
            json={"text": "Hello", "voice_profile_id": pid, "params": {"emotion": "confused"}},
        )
        self.assertEqual(r_bad_emo.status_code, 400)

        # Mocked mp3/opus export works through /synthesize/long
        with patch("api.gateway.shutil.which", return_value="C:/ffmpeg/bin/ffmpeg.exe"), \
             patch("api.app.export_audio_format", return_value=(b"ID3mp3mock", "audio/mpeg")):
            r_mp3 = self.client.post(
                "/synthesize/long",
                json={"text": "Hello", "voice_profile_id": pid, "params": {"format": "mp3"}},
            )
            self.assertEqual(r_mp3.status_code, 200)
            self.assertEqual(r_mp3.headers.get("content-type"), "audio/mpeg")
            self.assertEqual(r_mp3.content, b"ID3mp3mock")

        # /synthesize/stream forwards expressive params & applies postprocessing + format
        r_stream = self.client.post(
            "/synthesize/stream",
            json={
                "text": "Hello. World!",
                "voice_profile_id": pid,
                "params": {
                    "format": "ulaw_8k",
                    "normalize_loudness": True,
                    "emotion": "whisper",
                    "speed_ratio": 0.95,
                },
            },
        )
        self.assertEqual(r_stream.status_code, 200, r_stream.text)
        stream_rows = [json.loads(line) for line in r_stream.text.strip().splitlines()]
        self.assertEqual(len(stream_rows), 2)
        self.assertEqual(stream_rows[0]["format"], "ulaw_8k")
        self.assertEqual(stream_rows[0]["media_type"], "audio/basic")
        self.assertEqual(stream_rows[0]["wav_base64"], stream_rows[0]["audio_base64"])

        # /ws/synthesize rejects unauthenticated or ?api_key= BEFORE accept() and requires short-lived ticket
        with patch.dict(os.environ, {"VOXORA_API_KEYS": "alice:ws_key"}):
            pid_auth = self._register_profile(headers={"X-API-Key": "ws_key"})
            with self.assertRaises(WebSocketDisconnect) as ctx_unauth:
                with self.client.websocket_connect("/ws/synthesize"):
                    pass
            self.assertEqual(ctx_unauth.exception.code, 4401)

            with self.assertRaises(WebSocketDisconnect) as ctx_qs:
                with self.client.websocket_connect("/ws/synthesize?api_key=ws_key"):
                    pass
            self.assertEqual(ctx_qs.exception.code, 4401)

            tk_resp = self.client.post("/ws/ticket", headers={"X-API-Key": "ws_key"})
            self.assertEqual(tk_resp.status_code, 200, tk_resp.text)
            ticket = tk_resp.json()["ticket"]

            with self.client.websocket_connect(f"/ws/synthesize?ticket={ticket}") as ws:
                ws.send_text(
                    json.dumps(
                        {
                            "text": "Hello. World!",
                            "voice_profile_id": pid_auth,
                            "params": {
                                "format": "ulaw_8k",
                                "normalize_loudness": True,
                                "emotion": "calm",
                                "auto_sentiment": True,
                                "speed_ratio": 1.05,
                            },
                        }
                    )
                )
                ev_ttfa = ws.receive_json()
                self.assertEqual(ev_ttfa["event"], "ttfa")
                ev_meta = ws.receive_json()
                self.assertEqual(ev_meta["event"], "chunk_meta")
                self.assertEqual(ev_meta["format"], "ulaw_8k")
                self.assertEqual(ev_meta["media_type"], "audio/basic")
                bin_chunk = ws.receive_bytes()
                info = sf.info(io.BytesIO(bin_chunk))
                self.assertEqual(info.samplerate, 8000)
                self.assertEqual(info.subtype, "ULAW")


if __name__ == "__main__":
    unittest.main()
