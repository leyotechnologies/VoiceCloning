"""Tests for VOXORA Python SDK (VoxoraClient/AsyncVoxoraClient), CLI, packaging, and Docker assets."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import MagicMock, patch

_ROOT = Path(__file__).resolve().parents[2]
for _p in (str(_ROOT), str(_ROOT / "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from fastapi.testclient import TestClient
import httpx
import numpy as np
import soundfile as sf

from api import app as app_module
from api.security import rate_limiter
from engine.audio.watermark import embed_watermark
from engine.profile.manager import VoiceProfileManager
from engine.provider.omnivoice import OmniVoiceAdapter
import voxora_cli
from voxora_client import (
    AsyncVoxoraClient,
    StreamChunk,
    SynthesisResult,
    VoxoraAuthError,
    VoxoraClient,
    VoxoraNotFoundError,
    VoxoraRateLimitError,
    VoxoraServerError,
    VoxoraValidationError,
)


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


class TestVoxoraSDKAndCLI(unittest.TestCase):
    def setUp(self) -> None:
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
        self.mock_adapter.synthesize_stream.side_effect = lambda *a, **kw: iter(
            [
                (0, 2, self.clean_24k, "Hello."),
                (1, 2, self.clean_24k, "World."),
            ]
        )

        self.mgr = VoiceProfileManager(
            storage_dir=self.temp_dir,
            embedding_fn=_dummy_emb,
            on_revoke=self.mock_adapter.invalidate_prompt,
        )
        self.p1 = patch.object(app_module, "voice_adapter", self.mock_adapter)
        self.p2 = patch.object(app_module, "voice_profile_manager", self.mgr)
        self.p1.start()
        self.p2.start()
        self.test_client = TestClient(app_module.app)

    def tearDown(self) -> None:
        self.p2.stop()
        self.p1.stop()
        self.env_patcher.stop()
        shutil.rmtree(self.temp_dir, ignore_errors=True)
        rate_limiter.reset()

    def test_sync_sdk_end_to_end_against_fastapi_app(self) -> None:
        sdk = VoxoraClient(client=self.test_client)

        health = sdk.health()
        self.assertEqual(health["status"], "healthy")
        langs = sdk.languages()
        self.assertIn("tier1_focus", langs)

        # Profile CRUD + export + consent challenge
        ref_path = Path(self.temp_dir) / "ref.wav"
        ref_path.write_bytes(_make_clean_wav())

        created = sdk.create_profile(
            ref_path,
            "SDK Speaker",
            scope=("tts_synthesis", "voice_agent"),
            reference_text="Test reference.",
        )
        pid = created["profile_id"]
        self.assertEqual(created["name"], "SDK Speaker")

        listed = sdk.list_profiles(q="SDK")
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["profile_id"], pid)

        fetched = sdk.get_profile(pid)
        self.assertEqual(fetched["profile_id"], pid)

        updated = sdk.update_profile(pid, name="SDK Updated", is_primary_active=True)
        self.assertEqual(updated["name"], "SDK Updated")
        self.assertTrue(updated["is_primary_active"])

        exported = sdk.export_profile(pid)
        self.assertIn("export_sha256", exported)

        challenge = sdk.consent_challenge("Priya")
        self.assertIn("Priya", challenge["phrase"])

        # Synthesis + save + watermark verify
        res = sdk.synthesize("Hello from VOXORA SDK.", pid)
        self.assertIsInstance(res, SynthesisResult)
        self.assertTrue(res.audio_bytes.startswith(b"RIFF"))
        self.assertIsNotNone(res.provenance)

        out_wav = Path(self.temp_dir) / "out.wav"
        res.save(out_wav)
        self.assertTrue(out_wav.is_file())

        wm = sdk.verify_watermark(out_wav)
        self.assertTrue(wm["detected"])
        self.assertTrue(wm["verified"])

        # Long synthesis & streaming
        long_res = sdk.synthesize_long(
            "Testing long synthesis.",
            pid,
            language="en",
            speed_ratio=1.1,
            normalize_text=True,
            normalize_loudness=True,
        )
        self.assertTrue(long_res.audio_bytes.startswith(b"RIFF"))

        chunks = list(sdk.synthesize_stream("First clause. Second clause.", pid))
        self.assertEqual(len(chunks), 2)
        self.assertIsInstance(chunks[0], StreamChunk)
        self.assertTrue(chunks[0].audio_bytes.startswith(b"RIFF"))

        # Language preprocess, rewrite, agent, metrics, ASR
        pre = sdk.preprocess_text("Vanakkam Rs. 100", language="ta-en")
        self.assertIn("வணக்கம்", pre["processed_text"])
        rw = sdk.rewrite_text("வணக்கம்", target_language="ta", register="casual")
        self.assertEqual(rw["rewritten_text"], "ஹலோ")
        agent = sdk.agent_chat(pid, "வணக்கம்")
        self.assertIn("audio_base64", agent)
        self.assertIn("requests_total", sdk.metrics())

        with patch(
            "api.app.transcribe_audio_bytes",
            return_value={"text": "hello", "language": "english", "model": "mock"},
        ):
            asr = sdk.transcribe(ref_path, language="en")
            self.assertEqual(asr["text"], "hello")

        # Revoke & delete
        revoked = sdk.revoke_profile(pid)
        self.assertEqual(revoked["status"], "revoked")
        deleted = sdk.delete_profile(pid)
        self.assertIn("deletion_receipt", deleted)

    def test_sdk_error_mapping(self) -> None:
        sdk = VoxoraClient(client=self.test_client)

        with self.assertRaises(VoxoraNotFoundError) as ctx_404:
            sdk.get_profile("nonexistent_profile_123456")
        self.assertEqual(ctx_404.exception.status_code, 404)

        with patch.dict(os.environ, {"VOXORA_API_KEYS": "alice:secret_key", "VOXORA_RATE_LIMIT_PER_MIN": "1"}):
            rate_limiter.reset()
            with self.assertRaises(VoxoraAuthError) as ctx_401:
                sdk.list_profiles()
            self.assertEqual(ctx_401.exception.status_code, 401)

            authed = VoxoraClient(client=self.test_client, api_key="secret_key")
            self.assertEqual(authed.list_profiles(), [])
            with self.assertRaises(VoxoraRateLimitError):
                authed.list_profiles()

        def _err_handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/synthesize":
                return httpx.Response(400, json={"detail": "bad input"}, headers={"X-Request-ID": "req-123"})
            return httpx.Response(500, json={"detail": "boom"})

        mock_sdk = VoxoraClient(base_url="http://test.local", transport=httpx.MockTransport(_err_handler))
        with self.assertRaises(VoxoraValidationError) as ctx_400:
            mock_sdk.synthesize("hi", "prof_1234567890abcdef")
        self.assertEqual(ctx_400.exception.request_id, "req-123")
        with self.assertRaises(VoxoraServerError):
            mock_sdk.health()
        mock_sdk.close()

    def test_sync_and_async_sdk_extended_contracts_via_mock_transport(self) -> None:
        sample_wav = self.clean_24k
        sample_b64 = base64.b64encode(sample_wav).decode("ascii")

        def _handler(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            if path == "/health":
                return httpx.Response(200, json={"status": "healthy", "service": "VOXORA Voice Engine"})
            if path == "/ready":
                if request.url.params.get("sim") == "down":
                    return httpx.Response(503, json={"status": "not_ready", "ready": False, "issues": ["key missing"]})
                return httpx.Response(
                    200,
                    json={
                        "status": "ready",
                        "ready": True,
                        "checks": {"storage_writable": True, "master_key_configured": True},
                        "issues": [],
                    },
                )
            if path == "/profiles/verify-consent":
                return httpx.Response(
                    200,
                    json={
                        "profile_id": "prof_123",
                        "challenge_id": "ch_1",
                        "passed": True,
                        "transcript": "I consent",
                        "cer": 0.0,
                        "wer": 0.0,
                        "speaker_similarity": 0.78,
                        "threshold": 0.3832,
                        "reasons": [],
                    },
                )
            if path == "/synthesize/batch":
                body = json.loads(request.content.decode("utf-8"))
                lines = body.get("lines") or [it["text"] for it in body.get("items", [])]
                return httpx.Response(
                    200,
                    json={
                        "voice_profile_id": body["voice_profile_id"],
                        "count": len(lines),
                        "format": "wav",
                        "media_type": "audio/wav",
                        "total_duration_s": 2.4,
                        "results": [
                            {
                                "index": i,
                                "id": f"line_{i}",
                                "text": txt,
                                "format": "wav",
                                "media_type": "audio/wav",
                                "duration_s": 1.2,
                                "provenance": {"sig": "abcd1234"},
                                "audio_base64": sample_b64,
                            }
                            for i, txt in enumerate(lines)
                        ],
                    },
                )
            if path == "/synthesize/stream":
                ndjson = "\n".join(
                    [
                        json.dumps({"chunk": 1, "total": 2, "clause": "One.", "audio_base64": sample_b64, "format": "wav", "media_type": "audio/wav"}),
                        json.dumps({"chunk": 2, "total": 2, "clause": "Two.", "audio_base64": sample_b64, "format": "wav", "media_type": "audio/wav"}),
                    ]
                )
                return httpx.Response(200, content=ndjson.encode("utf-8"), headers={"content-type": "application/x-ndjson"})
            if path == "/agent/chat":
                body = json.loads(request.content.decode("utf-8"))
                self.assertEqual(body["session_id"], "sess-1")
                self.assertEqual(body["system_prompt"], "Be brief.")
                return httpx.Response(
                    200,
                    json={
                        "session_id": "sess-1",
                        "reply_text": "Hello!",
                        "latency_s": 0.25,
                        "provenance": {"sig": "abcd"},
                        "audio_base64": sample_b64,
                        "media_type": "audio/wav",
                        "system_prompt": "Be brief.",
                        "history": [{"role": "user", "content": body["user_text"]}, {"role": "assistant", "content": "Hello!"}],
                        "turn_count": 1,
                    },
                )
            if path == "/text/rewrite":
                return httpx.Response(200, json={"rewritten_text": "ஹலோ", "register": "casual", "target_language": "ta"})
            if path == "/watermark/verify":
                return httpx.Response(200, json={"detected": True, "verified": True, "payload": {"sig": "abcd"}})
            return httpx.Response(404, json={"detail": "not found"})

        # Sync client
        with VoxoraClient(base_url="http://mock.local", api_key="k1", transport=httpx.MockTransport(_handler)) as sdk:
            self.assertTrue(sdk.ready()["ready"])
            vc = sdk.verify_consent("prof_123", sample_wav, "I consent", challenge_id="ch_1")
            self.assertTrue(vc["passed"])
            batch = sdk.batch("prof_123", lines=["Line A", "Line B"])
            self.assertEqual(batch["count"], 2)
            agent = sdk.agent_chat(
                "prof_123",
                "Hi",
                session_id="sess-1",
                history=[{"role": "user", "content": "Earlier"}],
                system_prompt="Be brief.",
                emotion="happy",
                auto_sentiment=True,
                normalize_loudness=True,
                format="wav",
            )
            self.assertEqual(agent["turn_count"], 1)

        # Async client (both MockTransport and real ASGITransport)
        async def _run_async() -> None:
            async with AsyncVoxoraClient(
                base_url="http://mock.local",
                api_key="k1",
                transport=httpx.MockTransport(_handler),
            ) as asdk:
                self.assertEqual((await asdk.health())["status"], "healthy")
                self.assertTrue((await asdk.ready())["ready"])
                self.assertTrue((await asdk.verify_consent("prof_123", sample_wav, "I consent"))["passed"])
                b = await asdk.synthesize_batch("prof_123", lines=["Async 1", "Async 2"])
                self.assertEqual(b["count"], 2)
                chunks = [c async for c in asdk.synthesize_stream("One. Two.", "prof_123")]
                self.assertEqual(len(chunks), 2)
                self.assertEqual((await asdk.rewrite("வணக்கம்"))["rewritten_text"], "ஹலோ")
                self.assertTrue((await asdk.verify_watermark(sample_wav))["verified"])
                ag = await asdk.agent_chat("prof_123", "Hi", session_id="sess-1", system_prompt="Be brief.")
                self.assertEqual(ag["reply_text"], "Hello!")

            async with AsyncVoxoraClient(
                base_url="http://asgi.local",
                transport=httpx.ASGITransport(app=app_module.app),
            ) as real_asdk:
                self.assertEqual((await real_asdk.health())["status"], "healthy")
                self.assertIn("tier1_focus", await real_asdk.languages())
                created_a = await real_asdk.create_profile(
                    _make_clean_wav(), "Async Speaker", scope=("tts_synthesis", "voice_agent")
                )
                apid = created_a["profile_id"]
                self.assertEqual(len(await real_asdk.list_profiles(q="Async")), 1)
                self.assertEqual((await real_asdk.get_profile(apid))["profile_id"], apid)
                self.assertEqual((await real_asdk.update_profile(apid, name="Async Two"))["name"], "Async Two")
                self.assertIn("export_sha256", await real_asdk.export_profile(apid))
                self.assertIn("phrase", await real_asdk.consent_challenge("AsyncUser"))
                ares = await real_asdk.synthesize("Hello async.", apid)
                self.assertTrue(ares.audio_bytes.startswith(b"RIFF"))
                along = await real_asdk.synthesize_long("Long async.", apid, speed_ratio=1.0)
                self.assertTrue(along.audio_bytes.startswith(b"RIFF"))
                self.assertIn("processed_text", await real_asdk.preprocess_text("Rs. 50", language="ta-en"))
                self.assertEqual((await real_asdk.revoke_profile(apid))["status"], "revoked")
                self.assertIn("deletion_receipt", await real_asdk.delete_profile(apid))

        asyncio.run(_run_async())

    def test_cli_keygen_doctor_serve_and_local_watermark_check(self) -> None:
        buf = io.StringIO()
        err_buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err_buf):
            rc = voxora_cli.main(["keygen", "--raw"])
        self.assertEqual(rc, 0, err_buf.getvalue())
        key = buf.getvalue().strip()
        self.assertEqual(len(base64.b64decode(key)), 32)

        buf = io.StringIO()
        err_buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err_buf):
            rc = voxora_cli.main(["doctor", "--json"])
        self.assertEqual(rc, 0, f"doctor stdout={buf.getvalue()!r} stderr={err_buf.getvalue()!r}")
        report = json.loads(buf.getvalue())
        self.assertTrue(report["ok"], report)
        self.assertTrue(report["environment"]["master_key_valid_aes256"])

        with patch.dict(os.environ, {}, clear=False):
            for k in ("VOXORA_ENV", "VOXORA_WORKERS", "WEB_CONCURRENCY", "UVICORN_WORKERS", "VOXORA_PRELOAD_MODEL"):
                os.environ.pop(k, None)
            serve_err = io.StringIO()
            with patch("uvicorn.run") as mock_run, contextlib.redirect_stderr(serve_err):
                rc = voxora_cli.main(["serve", "--host", "0.0.0.0", "--port", "9000", "--preload"])
            self.assertEqual(rc, 0, serve_err.getvalue())
            mock_run.assert_called_once()
            self.assertEqual(mock_run.call_args.kwargs["port"], 9000)
            self.assertEqual(os.environ.get("VOXORA_PRELOAD_MODEL"), "1")

        # Local watermark-check pass & fail
        marked_path = Path(self.temp_dir) / "marked.wav"
        unmarked_path = Path(self.temp_dir) / "unmarked.wav"
        marked_bytes, _ = embed_watermark(self.clean_24k, profile_id="prof_cli_test_1234")
        marked_path.write_bytes(marked_bytes)
        unmarked_path.write_bytes(self.clean_24k)

        buf = io.StringIO()
        err_buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err_buf):
            rc_ok = voxora_cli.main(["watermark-check", str(marked_path), "--local", "--json"])
        self.assertEqual(rc_ok, 0, f"stdout={buf.getvalue()!r} stderr={err_buf.getvalue()!r}")
        self.assertTrue(json.loads(buf.getvalue())["verified"])

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc_fail = voxora_cli.main(["watermark-check", str(unmarked_path), "--local", "--json"])
        self.assertEqual(rc_fail, 1)

    def test_cli_http_commands_profile_crud_clone_health_batch_rewrite(self) -> None:
        ref_path = Path(self.temp_dir) / "cli_ref.wav"
        ref_path.write_bytes(_make_clean_wav())
        out_wav = Path(self.temp_dir) / "cli_out.wav"
        stream_wav = Path(self.temp_dir) / "cli_stream.wav"
        export_json = Path(self.temp_dir) / "exported.json"
        batch_dir = Path(self.temp_dir) / "batch_out"

        sdk = VoxoraClient(client=self.test_client)
        with patch.object(voxora_cli, "_make_client", return_value=sdk):
            # Avoid closing the shared TestClient across CLI calls
            with patch.object(sdk, "close", return_value=None):
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    self.assertEqual(voxora_cli.main(["health", "--json"]), 0)
                self.assertEqual(json.loads(buf.getvalue())["status"], "healthy")

                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = voxora_cli.main([
                        "profile", "create",
                        "--file", str(ref_path),
                        "--name", "CLI Voice",
                        "--scope", "tts_synthesis,voice_agent",
                        "--json",
                    ])
                self.assertEqual(rc, 0)
                pid = json.loads(buf.getvalue())["profile_id"]

                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    self.assertEqual(voxora_cli.main(["profile", "list", "--json"]), 0)
                self.assertEqual(len(json.loads(buf.getvalue())["profiles"]), 1)

                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    self.assertEqual(voxora_cli.main(["profile", "get", pid, "--json"]), 0)
                self.assertEqual(json.loads(buf.getvalue())["profile_id"], pid)

                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    self.assertEqual(
                        voxora_cli.main(["profile", "update", pid, "--name", "CLI Renamed", "--active", "--json"]),
                        0,
                    )
                self.assertEqual(json.loads(buf.getvalue())["name"], "CLI Renamed")

                self.assertEqual(voxora_cli.main(["profile", "export", pid, "--out", str(export_json)]), 0)
                self.assertTrue(export_json.is_file())

                # clone standard & streaming
                self.assertEqual(
                    voxora_cli.main(["clone", "--profile", pid, "--text", "Hello CLI.", "--out", str(out_wav)]),
                    0,
                )
                self.assertTrue(out_wav.read_bytes().startswith(b"RIFF"))

                self.assertEqual(
                    voxora_cli.main(["watermark-check", "--file", str(out_wav)]),
                    0,
                )

                self.assertEqual(
                    voxora_cli.main([
                        "clone", "--profile", pid, "--text", "One. Two.", "--out", str(stream_wav), "--stream"
                    ]),
                    0,
                )
                self.assertTrue(stream_wav.read_bytes().startswith(b"RIFF"))

                # rewrite
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    self.assertEqual(
                        voxora_cli.main(["rewrite", "--text", "வணக்கம்", "--language", "ta", "--register", "casual"]),
                        0,
                    )
                self.assertEqual(buf.getvalue().strip(), "ஹலோ")

                # revoke & delete
                self.assertEqual(voxora_cli.main(["profile", "revoke", pid]), 0)
                self.assertEqual(voxora_cli.main(["profile", "delete", pid]), 0)

        # batch CLI test via mocked sdk.synthesize_batch
        mock_sdk = MagicMock(spec=VoxoraClient)
        mock_sdk.__enter__.return_value = mock_sdk
        mock_sdk.__exit__.return_value = None
        mock_sdk.synthesize_batch.return_value = {
            "count": 2,
            "total_duration_s": 2.4,
            "results": [
                {"index": 0, "audio_base64": base64.b64encode(self.clean_24k).decode("ascii")},
                {"index": 1, "audio_base64": base64.b64encode(self.clean_24k).decode("ascii")},
            ],
        }
        with patch.object(voxora_cli, "_make_client", return_value=mock_sdk):
            rc = voxora_cli.main([
                "batch", "--profile", "prof_1234567890abcdef",
                "--lines", "Line one", "Line two",
                "--out-dir", str(batch_dir),
            ])
        self.assertEqual(rc, 0)
        self.assertTrue((batch_dir / "line_000.wav").is_file())
        self.assertTrue((batch_dir / "line_001.wav").is_file())

    def test_packaging_and_docker_assets(self) -> None:
        pyproject = tomllib.loads((_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(pyproject["project"]["scripts"]["voxora"], "voxora_cli:main")
        self.assertEqual(pyproject["tool"]["pytest"]["ini_options"]["testpaths"], ["src/tests"])

        dockerfile = (_ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("FROM python:3.11-slim", dockerfile)
        self.assertIn("libsndfile1", dockerfile)
        self.assertIn("ffmpeg", dockerfile)
        self.assertIn("USER voxora", dockerfile)
        self.assertIn("HEALTHCHECK", dockerfile)
        self.assertIn('VOLUME ["/app/storage", "/app/models"]', dockerfile)

        compose = (_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertIn("./storage:/app/storage", compose)
        self.assertIn("./models:/app/models", compose)
        self.assertIn("VOXORA_MASTER_KEY", compose)

        dockerignore = (_ROOT / ".dockerignore").read_text(encoding="utf-8")
        for entry in (".env", "storage/", "models/", "*.wav", ".venv/"):
            self.assertIn(entry, dockerignore)


if __name__ == "__main__":
    unittest.main()
