"""Real-model GPU integration tests for VOXORA (run with: pytest -m gpu src/tests -v)."""

import base64
import io
import os
import shutil
import sys
import tempfile
import time
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import pytest
import torch
from fastapi.testclient import TestClient

SRC_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from api.app import app
from engine.profile.manager import VoiceProfileManager
from engine.provider.omnivoice import OmniVoiceAdapter

REPO_ROOT = Path(__file__).resolve().parents[2]
REF_AUDIO_PATH = REPO_ROOT / "test_samples" / "librispeech" / "reference.wav"
REF_TRANSCRIPT_PATH = REPO_ROOT / "test_samples" / "librispeech" / "transcript.txt"
MODEL_DIR = REPO_ROOT / "models" / "OmniVoice"

_RUN_IN_PYTEST = bool(os.getenv("PYTEST_VERSION")) or os.getenv("VOXORA_RUN_GPU_TESTS") == "1"


def _assert_valid_wav_contract(wav_bytes: bytes) -> float:
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        assert wf.getframerate() == 24000
        assert wf.getnchannels() == 1
        assert wf.getsampwidth() == 2
        nframes = wf.getnframes()
        assert nframes > 0
        return nframes / wf.getframerate()


@pytest.mark.gpu
@unittest.skipUnless(_RUN_IN_PYTEST and torch.cuda.is_available(), "GPU real-model test: run with pytest -m gpu")
class TestGPURealModel(unittest.TestCase):
    """End-to-end real OmniVoice + encrypted VoiceProfileManager tests on CUDA."""

    @classmethod
    def setUpClass(cls):
        if not MODEL_DIR.exists() or not REF_AUDIO_PATH.exists():
            raise unittest.SkipTest("Local OmniVoice model or reference audio missing")
        cls.temp_dir = tempfile.mkdtemp()
        cls.master_key = base64.b64encode(os.urandom(32)).decode("ascii")
        cls.env_patcher = patch.dict(os.environ, {"VOXORA_MASTER_KEY": cls.master_key})
        cls.env_patcher.start()

        cls.adapter = OmniVoiceAdapter()
        cls.manager = VoiceProfileManager(
            storage_dir=cls.temp_dir,
            on_revoke=cls.adapter.invalidate_prompt,
        )
        cls.app_adapter_patcher = patch("api.app.voice_adapter", cls.adapter)
        cls.app_mgr_patcher = patch("api.app.voice_profile_manager", cls.manager)
        cls.app_adapter_patcher.start()
        cls.app_mgr_patcher.start()
        cls.client = TestClient(app)

        cls.ref_bytes = REF_AUDIO_PATH.read_bytes()
        cls.ref_text = REF_TRANSCRIPT_PATH.read_text(encoding="utf-8").strip().lower()

    @classmethod
    def tearDownClass(cls):
        cls.app_mgr_patcher.stop()
        cls.app_adapter_patcher.stop()
        cls.env_patcher.stop()
        cls.adapter._purge_gpu_references()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        shutil.rmtree(cls.temp_dir, ignore_errors=True)

    def _register_real_profile(self, name: str = "Real GPU Speaker") -> str:
        resp = self.client.post(
            "/profiles",
            files={"file": ("reference.wav", self.ref_bytes, "audio/wav")},
            data={
                "name": name,
                "subject_type": "self",
                "statement_version": "v1.0",
                "scope": '["tts_synthesis"]',
                "notes": "GPU integration test",
                "reference_text": self.ref_text,
            },
        )
        self.assertEqual(resp.status_code, 201, resp.text)
        data = resp.json()
        self.assertEqual(data["status"], "active")
        return data["profile_id"]

    def test_gpu_a_register_and_synthesize_valid_wav(self):
        """(a) Register real profile -> synthesize with real OmniVoice -> 24kHz mono PCM-16 WAV."""
        pid = self._register_real_profile("Real GPU Speaker A")
        resp = self.client.post(
            "/synthesize",
            json={
                "text": "Hello from the real OmniVoice engine.",
                "voice_profile_id": pid,
                "params": {},
            },
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertEqual(resp.headers.get("content-type"), "audio/wav")
        dur = _assert_valid_wav_contract(resp.content)
        self.assertGreater(dur, 0.5)

    def test_gpu_b_revoke_returns_403_and_deletes_files(self):
        """(b) Revoke profile -> files deleted, cache invalidated, and /synthesize returns 403."""
        pid = self._register_real_profile("Real GPU Speaker B")
        pdir = Path(self.temp_dir) / pid
        self.assertTrue((pdir / "audio.enc").is_file())
        self.assertTrue((pdir / "embedding.enc").is_file())

        rev = self.client.post(f"/profiles/{pid}/revoke")
        self.assertEqual(rev.status_code, 200, rev.text)
        self.assertEqual(rev.json()["status"], "revoked")
        self.assertFalse((pdir / "audio.enc").exists())
        self.assertFalse((pdir / "embedding.enc").exists())
        self.assertNotIn((pid, self.adapter.MODEL_VERSION), self.adapter._prompt_cache)

        synth = self.client.post(
            "/synthesize",
            json={"text": "This must be blocked.", "voice_profile_id": pid, "params": {}},
        )
        self.assertEqual(synth.status_code, 403)

    def test_gpu_c_second_request_reuses_cached_prompt_and_is_faster(self):
        """(c) Second request for the same profile reuses cached prompt and completes faster."""
        pid = self._register_real_profile("Real GPU Speaker C")
        # Ensure model is loaded so timing isolates prompt creation + generation
        if self.adapter.model is None:
            _ = self.client.post(
                "/synthesize",
                json={"text": "Warmup request.", "voice_profile_id": pid, "params": {}},
            )
            self.adapter.invalidate_prompt(pid)

        orig_create_prompt = self.adapter.model.create_voice_clone_prompt
        prompt_calls = 0

        def counting_create_prompt(*args, **kwargs):
            nonlocal prompt_calls
            prompt_calls += 1
            return orig_create_prompt(*args, **kwargs)

        with patch.object(self.adapter.model, "create_voice_clone_prompt", side_effect=counting_create_prompt):
            t1 = time.perf_counter()
            r1 = self.client.post(
                "/synthesize",
                json={"text": "Caching benchmark first call.", "voice_profile_id": pid, "params": {}},
            )
            dt1 = time.perf_counter() - t1
            self.assertEqual(r1.status_code, 200, r1.text)

            t2 = time.perf_counter()
            r2 = self.client.post(
                "/synthesize",
                json={"text": "Caching benchmark first call.", "voice_profile_id": pid, "params": {}},
            )
            dt2 = time.perf_counter() - t2
            self.assertEqual(r2.status_code, 200, r2.text)

        self.assertEqual(prompt_calls, 1)
        self.assertIn((pid, self.adapter.MODEL_VERSION), self.adapter._prompt_cache)
        self.assertLess(dt2, dt1)

    def test_gpu_d_two_sequential_requests_under_vram_policy(self):
        """(d) Two sequential real requests succeed under minimum-free-VRAM policy."""
        pid = self._register_real_profile("Real GPU Speaker D")
        for idx, text in enumerate(
            ("First sequential synthesis request.", "Second sequential synthesis request."), 1
        ):
            self.assertTrue(
                self.adapter.resource_monitor.is_gpu_available(
                    model_loaded=self.adapter.model is not None
                ),
                f"Insufficient free VRAM before sequential request {idx}",
            )
            resp = self.client.post(
                "/synthesize",
                json={"text": text, "voice_profile_id": pid, "params": {}},
            )
            self.assertEqual(resp.status_code, 200, resp.text)
            dur = _assert_valid_wav_contract(resp.content)
            self.assertGreater(dur, 0.5)
            self.assertTrue(
                self.adapter.resource_monitor.is_gpu_available(
                    model_loaded=self.adapter.model is not None
                ),
                f"Insufficient free VRAM after sequential request {idx}",
            )
