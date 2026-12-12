"""WS13.2 — OmniVoice Desktop Synthesis Integration, zero-shot consent, path isolation, and GPU tests."""

from __future__ import annotations

import base64
import io
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch
import wave

import httpx
import numpy as np
import pytest
import soundfile as sf
import torch
from fastapi.testclient import TestClient

_ROOT = Path(__file__).resolve().parents[2]
for _p in (str(_ROOT), str(_ROOT / "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from api import app as app_module
from api.security import rate_limiter, ws_ticket_store
from desktop.paths import resolve_desktop_paths
from desktop.runtime import DesktopBackendSupervisor, DesktopUIServer
from desktop.security import generate_session_token
from engine.audio.validation import validate_wav_bytes
from engine.audio.watermark import detect_watermark
from engine.exceptions.errors import ModelLoadingError, ResourceExhaustedError
from engine.profile.manager import VoiceProfileManager
from engine.provider.omnivoice import (
    OmniVoiceAdapter,
    has_local_omnivoice_weights,
    resolve_omnivoice_model_path,
)

_REPO_MODEL_DIR = _ROOT / "models" / "OmniVoice"
_REF_AUDIO_PATH = _ROOT / "test_samples" / "librispeech" / "reference.wav"
_REF_TRANSCRIPT_PATH = _ROOT / "test_samples" / "librispeech" / "transcript.txt"
_RUN_IN_PYTEST = bool(os.getenv("PYTEST_VERSION")) or os.getenv("VOXORA_RUN_GPU_TESTS") == "1"


def _make_clean_wav(duration_s: float = 5.5, sr: int = 24000, amp: float = 0.25) -> bytes:
    t = np.linspace(0.0, duration_s, int(duration_s * sr), endpoint=False, dtype=np.float32)
    sig = amp * np.sin(2.0 * np.pi * 220.0 * t).astype(np.float32)
    buf = io.BytesIO()
    sf.write(buf, sig, sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def _fake_embedding(mono: np.ndarray, sr: int) -> np.ndarray:
    vec = np.zeros(16, dtype=np.float32)
    vec[0] = 1.0
    return vec


class TestWS13DesktopSynthesisOffline(unittest.TestCase):
    """Offline tests for WS13.2 OmniVoice desktop synthesis, consent, security, and error handling."""

    def setUp(self) -> None:
        self.temp_dir = Path(tempfile.mkdtemp(prefix="voxora_ws13_2_"))
        self.master_key = base64.b64encode(os.urandom(32)).decode("ascii")
        self.env_patcher = patch.dict(
            os.environ,
            {
                "VOXORA_MASTER_KEY": self.master_key,
                "VOXORA_API_KEYS": "desktop_user:desk_tok_123",
            },
            clear=False,
        )
        self.env_patcher.start()
        rate_limiter.reset()
        ws_ticket_store.reset()

        self.clean_24k_out = _make_clean_wav(duration_s=1.2, sr=24000, amp=0.18)
        self.clean_ref_wav = _make_clean_wav(duration_s=5.5, sr=16000, amp=0.22)

        self.mock_adapter = MagicMock(spec=OmniVoiceAdapter)
        self.mock_adapter.MODEL_VERSION = "omnivoice-0.2.1"
        self.mock_adapter._prompt_cache = {}
        self.mock_adapter.model = None
        self.mock_adapter.synthesize_long.return_value = self.clean_24k_out

        self.mgr = VoiceProfileManager(
            storage_dir=self.temp_dir / "profiles",
            embedding_fn=_fake_embedding,
            on_revoke=self.mock_adapter.invalidate_prompt,
        )
        self.p1 = patch.object(app_module, "voice_adapter", self.mock_adapter)
        self.p2 = patch.object(app_module, "voice_profile_manager", self.mgr)
        self.p1.start()
        self.p2.start()
        self.client = TestClient(app_module.app)

    def tearDown(self) -> None:
        self.p2.stop()
        self.p1.stop()
        self.env_patcher.stop()
        rate_limiter.reset()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_model_dir_resolution_and_local_weights_required_guard(self) -> None:
        models_root = self.temp_dir / "appdata_models"
        omni_sub = models_root / "OmniVoice"
        omni_sub.mkdir(parents=True, exist_ok=True)

        with patch.dict(os.environ, {"VOXORA_MODEL_DIR": str(models_root)}, clear=False):
            resolved = Path(resolve_omnivoice_model_path())
            self.assertEqual(resolved, omni_sub)
            self.assertFalse(has_local_omnivoice_weights())

            # Create config.json + model.safetensors directly inside sub-dir
            (omni_sub / "config.json").write_text("{}", encoding="utf-8")
            (omni_sub / "model.safetensors").write_bytes(b"weights")
            self.assertTrue(has_local_omnivoice_weights())

        # Direct weights folder passed as VOXORA_MODEL_DIR is also recognized
        with patch.dict(os.environ, {"VOXORA_MODEL_DIR": str(omni_sub)}, clear=False):
            self.assertEqual(Path(resolve_omnivoice_model_path()), omni_sub)
            self.assertTrue(has_local_omnivoice_weights())

        # Missing weights with VOXORA_REQUIRE_LOCAL_WEIGHTS=1 fails closed BEFORE downloading
        missing_root = self.temp_dir / "empty_models"
        missing_root.mkdir(parents=True, exist_ok=True)
        adapter = OmniVoiceAdapter()
        with patch.dict(
            os.environ,
            {
                "VOXORA_MODEL_DIR": str(missing_root),
                "VOXORA_REQUIRE_LOCAL_WEIGHTS": "1",
            },
            clear=False,
        ):
            with patch("engine.provider.omnivoice.torch.cuda.is_available", return_value=True):
                with patch("engine.monitor.resource.torch.cuda.is_available", return_value=True):
                    with patch(
                        "engine.monitor.resource.torch.cuda.mem_get_info",
                        return_value=(int(4 * 1024**3), int(6 * 1024**3)),
                    ):
                        with patch("omnivoice.OmniVoice.from_pretrained") as mock_fp:
                            with self.assertRaises(ModelLoadingError) as ctx:
                                adapter.preload()
                            mock_fp.assert_not_called()
                            self.assertIn("automatic download is disabled", str(ctx.exception))

        # Missing CUDA raises ResourceExhaustedError clearly (never claims CPU works)
        with patch("engine.provider.omnivoice.torch.cuda.is_available", return_value=False):
            with patch("engine.monitor.resource.torch.cuda.is_available", return_value=False):
                with self.assertRaises(ResourceExhaustedError) as cuda_ctx:
                    adapter.synthesize_long(
                        "Hello",
                        {"status": "active", "consent_status": "active", "reference_audio": b"wav"},
                    )
                self.assertIn("CPU synthesis is not supported", str(cuda_ctx.exception))

    def test_zero_shot_endpoint_auth_consent_and_audio_validation(self) -> None:
        auth = {"X-API-Key": "desk_tok_123"}

        # 1. Unauthenticated request blocked with 401
        r_unauth = self.client.post(
            "/synthesize/zero-shot",
            files={"file": ("ref.wav", self.clean_ref_wav, "audio/wav")},
            data={"text": "Hello", "consent_confirmed": "true"},
        )
        self.assertEqual(r_unauth.status_code, 401)

        # 2. Missing explicit consent blocked with 403
        r_no_consent = self.client.post(
            "/synthesize/zero-shot",
            headers=auth,
            files={"file": ("ref.wav", self.clean_ref_wav, "audio/wav")},
            data={"text": "Hello", "language": "en", "consent_confirmed": "false"},
        )
        self.assertEqual(r_no_consent.status_code, 403)

        # 3. Third-party claim rejected on stateless endpoint (preserves P0-C spoken verification)
        r_tp = self.client.post(
            "/synthesize/zero-shot",
            headers=auth,
            files={"file": ("ref.wav", self.clean_ref_wav, "audio/wav")},
            data={"text": "Hello", "subject_type": "third_party", "consent_confirmed": "true"},
        )
        self.assertEqual(r_tp.status_code, 403)

        # 4. Insufficient consent scope rejected with 403
        r_scope = self.client.post(
            "/synthesize/zero-shot",
            headers=auth,
            files={"file": ("ref.wav", self.clean_ref_wav, "audio/wav")},
            data={"text": "Hello", "scope": '["voice_agent"]', "consent_confirmed": "true"},
        )
        self.assertEqual(r_scope.status_code, 403)

        # 5. Corrupt non-WAV and too-short WAV rejected with 400
        r_bad_wav = self.client.post(
            "/synthesize/zero-shot",
            headers=auth,
            files={"file": ("ref.wav", b"not-a-wav-payload", "audio/wav")},
            data={"text": "Hello", "consent_confirmed": "true"},
        )
        self.assertEqual(r_bad_wav.status_code, 400)

        short_wav = _make_clean_wav(duration_s=1.0, sr=16000, amp=0.22)
        r_short = self.client.post(
            "/synthesize/zero-shot",
            headers=auth,
            files={"file": ("ref.wav", short_wav, "audio/wav")},
            data={"text": "Hello", "consent_confirmed": "true"},
        )
        self.assertEqual(r_short.status_code, 400)

        # 6. Oversized text (>2000) and unsupported language rejected with 400
        r_long_text = self.client.post(
            "/synthesize/zero-shot",
            headers=auth,
            files={"file": ("ref.wav", self.clean_ref_wav, "audio/wav")},
            data={"text": "a" * 2001, "language": "en", "consent_confirmed": "true"},
        )
        self.assertEqual(r_long_text.status_code, 400)

        r_bad_lang = self.client.post(
            "/synthesize/zero-shot",
            headers=auth,
            files={"file": ("ref.wav", self.clean_ref_wav, "audio/wav")},
            data={"text": "Hello", "language": "xx-invalid", "consent_confirmed": "true"},
        )
        self.assertEqual(r_bad_lang.status_code, 400)

        # 7. Upload exceeding max limit rejected with 413
        with patch.dict(os.environ, {"VOXORA_MAX_UPLOAD_BYTES": "1024"}):
            r_big = self.client.post(
                "/synthesize/zero-shot",
                headers=auth,
                files={"file": ("ref.wav", self.clean_ref_wav, "audio/wav")},
                data={"text": "Hello", "language": "en", "consent_confirmed": "true"},
            )
            self.assertEqual(r_big.status_code, 413)

        # 8. Valid zero-shot synthesis for Tamil, English, and Tanglish works end-to-end
        for lang, sample_text in (
            ("en", "Hello world, testing zero-shot speech."),
            ("ta", "வணக்கம், இது ஒரு சோதனை."),
            ("ta-en", "Inniku meeting romba nalla poguthu!"),
        ):
            r_ok = self.client.post(
                "/synthesize/zero-shot",
                headers=auth,
                files={"file": ("my_voice.wav", self.clean_ref_wav, "audio/wav")},
                data={
                    "text": sample_text,
                    "language": lang,
                    "speed_ratio": "1.1",
                    "expressive_emotion": "whisper" if lang == "en" else "normal",
                    "normalize_text": "true",
                    "consent_confirmed": "true",
                    "subject_type": "self",
                },
            )
            self.assertEqual(r_ok.status_code, 200, r_ok.text)
            self.assertEqual(r_ok.headers["content-type"], "audio/wav")
            val = validate_wav_bytes(r_ok.content)
            self.assertTrue(val.valid)
            det = detect_watermark(r_ok.content)
            self.assertTrue(det["detected"])

    def test_zero_shot_concurrent_requests_and_gpu_error_mapping(self) -> None:
        auth = {"X-API-Key": "desk_tok_123"}

        # Missing GPU error mapped cleanly to 429 RESOURCE_EXHAUSTED
        self.mock_adapter.synthesize_long.side_effect = ResourceExhaustedError("CUDA GPU is unavailable")
        r_gpu = self.client.post(
            "/synthesize/zero-shot",
            headers=auth,
            files={"file": ("ref.wav", self.clean_ref_wav, "audio/wav")},
            data={"text": "Hello GPU", "language": "en", "consent_confirmed": "true"},
        )
        self.assertEqual(r_gpu.status_code, 429)
        self.assertIn("CUDA GPU", r_gpu.json()["detail"])

        # Missing model weights error mapped cleanly to 500 MODEL_LOADING_FAILED
        self.mock_adapter.synthesize_long.side_effect = ModelLoadingError("OmniVoice model weights are missing")
        r_weights = self.client.post(
            "/synthesize/zero-shot",
            headers=auth,
            files={"file": ("ref.wav", self.clean_ref_wav, "audio/wav")},
            data={"text": "Hello Weights", "language": "en", "consent_confirmed": "true"},
        )
        self.assertEqual(r_weights.status_code, 500)
        self.assertIn("missing", r_weights.json()["detail"])

        # Concurrent GPU slot busy past timeout returns 429
        self.mock_adapter.synthesize_long.side_effect = lambda *a, **kw: (time.sleep(0.35), self.clean_24k_out)[1]
        with patch.object(app_module.gpu_coordinator, "_timeout_override", 0.08):
            results: list[int] = []
            errors: list[Exception] = []

            def _worker() -> None:
                try:
                    c = TestClient(app_module.app)
                    resp = c.post(
                        "/synthesize/zero-shot",
                        headers=auth,
                        files={"file": ("ref.wav", self.clean_ref_wav, "audio/wav")},
                        data={"text": "Concurrent test", "language": "en", "consent_confirmed": "true"},
                    )
                    results.append(resp.status_code)
                except Exception as exc:
                    errors.append(exc)

            t1 = threading.Thread(target=_worker)
            t2 = threading.Thread(target=_worker)
            t1.start()
            time.sleep(0.03)
            t2.start()
            t1.join(timeout=5.0)
            t2.join(timeout=5.0)
            self.assertEqual(errors, [])
            self.assertEqual(sorted(results), [200, 429])

    def test_desktop_ui_server_synthesis_proxy_playback_export_and_isolation(self) -> None:
        paths = resolve_desktop_paths(self.temp_dir / "appdata").ensure_dirs()
        session_tok = generate_session_token()

        fake_backend = MagicMock(spec=DesktopBackendSupervisor)
        fake_backend.is_running = True
        fake_backend.port = 8999
        fake_backend.master_key = self.master_key
        fake_backend.api_key = "backend_secret_should_never_leak"
        fake_backend.backend_log_path = paths.logs_dir / "backend.log"
        fake_backend._secrets_to_scrub.return_value = (self.master_key, "backend_secret_should_never_leak")
        fake_backend.query_json.side_effect = lambda p, authenticated=False: (
            {"ok": True, "status_code": 200, "data": {"status": "healthy"}}
            if p == "/health"
            else {"ok": True, "status_code": 200, "data": {"ready": True, "checks": {"model_loaded": True}}}
            if p == "/ready"
            else {"ok": True, "status_code": 200, "data": {"tier1_focus": ["ta", "en", "ta-en"]}}
        )
        fake_backend.request_backend.return_value = {
            "ok": True,
            "status_code": 200,
            "headers": {"content-type": "audio/wav", "x-voxora-provenance": '{"v":1}'},
            "content": self.clean_24k_out,
            "json": None,
        }

        ui_server = DesktopUIServer(paths, backend=fake_backend, session_token=session_tok)
        url = ui_server.start()
        try:
            with httpx.Client(timeout=5.0, trust_env=False) as client:
                # 1. CSP allows blob media playback & blocks inline script/style
                root = client.get(url)
                self.assertEqual(root.status_code, 200)
                csp = root.headers.get("content-security-policy", "")
                self.assertIn("media-src 'self' blob:", csp)
                self.assertIn("Voice Studio", root.text)

                # 2. Unauthenticated desktop studio POST/GET denied with 401; bad Host denied with 403
                self.assertEqual(client.post(f"{url}desktop/api/studio/synthesize", json={"text": "hi"}).status_code, 401)
                self.assertEqual(client.get(f"{url}desktop/api/studio/profiles").status_code, 401)
                self.assertEqual(
                    client.post(
                        f"{url}desktop/api/studio/synthesize",
                        headers={"Host": "evil.attacker:80", "X-Voxora-Session": session_tok},
                        json={"text": "hi"},
                    ).status_code,
                    403,
                )

                hdr = {"X-Voxora-Session": session_tok}

                # 3. Missing consent in reference mode fails closed (403) before backend call
                no_consent = client.post(
                    f"{url}desktop/api/studio/synthesize",
                    headers=hdr,
                    json={
                        "mode": "reference",
                        "text": "Hello",
                        "language": "en",
                        "consent_confirmed": False,
                        "reference_audio_b64": base64.b64encode(self.clean_ref_wav).decode("ascii"),
                    },
                )
                self.assertEqual(no_consent.status_code, 403)
                fake_backend.request_backend.assert_not_called()

                # 4. Successful zero-shot synthesis saves WAV exclusively inside paths.outputs_dir
                ok = client.post(
                    f"{url}desktop/api/studio/synthesize",
                    headers=hdr,
                    json={
                        "mode": "reference",
                        "text": "Vanakkam! Indha test Tanglish speech.",
                        "language": "ta-en",
                        "speed_ratio": 1.0,
                        "delivery_style": "normal",
                        "normalize_text": True,
                        "normalize_loudness": False,
                        "consent_confirmed": True,
                        "subject_type": "self",
                        "reference_filename": "my_sample.wav",
                        "reference_text": "My voice sample",
                        "reference_audio_b64": base64.b64encode(self.clean_ref_wav).decode("ascii"),
                    },
                )
                self.assertEqual(ok.status_code, 200, ok.text)
                body = ok.json()
                self.assertTrue(body["ok"])
                saved_name = body["filename"]
                saved_path = paths.outputs_dir / saved_name
                self.assertTrue(saved_path.is_file())
                self.assertTrue(body["audio_url"].endswith(saved_name))
                self.assertGreater(body["duration_s"], 0.0)
                self.assertEqual(body["sample_rate"], 24000)

                # Backend received form fields + WAV file on /synthesize/zero-shot
                fake_backend.request_backend.assert_called_once()
                call_args = fake_backend.request_backend.call_args
                self.assertEqual(call_args.args, ("POST", "/synthesize/zero-shot"))

                # 5. Authenticated playback & download URLs serve saved WAV cleanly
                play_resp = client.get(f"{url.rstrip('/')}{body['audio_url']}", headers=hdr)
                self.assertEqual(play_resp.status_code, 200)
                self.assertEqual(play_resp.headers["content-type"], "audio/wav")
                self.assertIn("inline;", play_resp.headers["content-disposition"])
                self.assertEqual(play_resp.content, self.clean_24k_out)

                dl_resp = client.get(f"{url.rstrip('/')}{body['audio_url']}?download=1", headers=hdr)
                self.assertEqual(dl_resp.status_code, 200)
                self.assertIn("attachment;", dl_resp.headers["content-disposition"])

                # Path traversal & unauthorized output access blocked
                self.assertEqual(client.get(f"{url.rstrip('/')}{body['audio_url']}").status_code, 401)
                self.assertIn(
                    client.get(f"{url}desktop/api/outputs/..%2Fsecret.wav", headers=hdr).status_code,
                    (400, 403, 404),
                )

                # 6. Truthful readiness: Demo mode stays active unless GPU + package + local weights exist
                (paths.models_dir / "OmniVoice").mkdir(parents=True, exist_ok=True)
                (paths.models_dir / "OmniVoice" / "config.json").write_text("{}", encoding="utf-8")
                (paths.models_dir / "OmniVoice" / "model.safetensors").write_bytes(b"w")
                with patch("desktop.runtime.torch.cuda.is_available", return_value=True), patch(
                    "desktop.runtime.torch.cuda.get_device_name", return_value="Mock RTX 4050"
                ), patch(
                    "desktop.runtime.torch.cuda.mem_get_info", return_value=(int(4 * 1024**3), int(6 * 1024**3))
                ), patch("importlib.util.find_spec", return_value=object()):
                    st_live = client.get(f"{url}desktop/api/status", headers=hdr).json()
                self.assertFalse(st_live["demo_mode"]["active"])
                self.assertTrue(st_live["demo_mode"]["synthesis_ready"])
                self.assertTrue(st_live["backend"]["model_loaded"])
                self.assertEqual(st_live["audio_library"]["count"], 1)

                # Logs never contain raw user synthesis text or API secrets
                log_text = "\n".join(st_live["logs"]["desktop_tail"])
                self.assertNotIn("Vanakkam! Indha test Tanglish speech.", log_text)
                self.assertNotIn("backend_secret_should_never_leak", log_text)
                self.assertIn(saved_name, log_text)

                # 7. Backend error message never exposes secrets to frontend
                fake_backend.request_backend.return_value = {
                    "ok": False,
                    "status_code": 500,
                    "headers": {},
                    "content": b"",
                    "json": {"detail": f"Error with VOXORA_API_KEYS={fake_backend.api_key}"},
                }
                err_resp = client.post(
                    f"{url}desktop/api/studio/synthesize",
                    headers=hdr,
                    json={
                        "mode": "reference",
                        "text": "Trigger error",
                        "language": "en",
                        "consent_confirmed": True,
                        "subject_type": "self",
                        "reference_audio_b64": base64.b64encode(self.clean_ref_wav).decode("ascii"),
                    },
                )
                self.assertEqual(err_resp.status_code, 500)
                self.assertNotIn("backend_secret_should_never_leak", err_resp.text)
                self.assertIn("[REDACTED]", err_resp.json()["detail"])
        finally:
            ui_server.stop()

    def test_real_backend_supervisor_wires_appdata_storage_and_model_dir(self) -> None:
        paths = resolve_desktop_paths(self.temp_dir / "real_subproc_appdata").ensure_dirs()
        supervisor = DesktopBackendSupervisor(paths, startup_timeout_s=60.0)
        api_url = supervisor.start()
        try:
            with httpx.Client(timeout=5.0, trust_env=False) as client:
                ready = client.get(f"{api_url}/ready")
                self.assertEqual(ready.status_code, 200)
                checks = ready.json()["checks"]
                self.assertTrue(checks["storage_writable"])
                self.assertEqual(Path(checks["model_dir"]), paths.models_dir / "OmniVoice")
                self.assertFalse(checks["model_weights_present"])

                # Missing weights fails closed cleanly in desktop subprocess when synthesizing via zero-shot
                bad = client.post(
                    f"{api_url}/synthesize/zero-shot",
                    headers={"X-API-Key": supervisor.api_key},
                    files={"file": ("ref.wav", self.clean_ref_wav, "audio/wav")},
                    data={"text": "Hello", "language": "en", "consent_confirmed": "true"},
                )
                self.assertIn(bad.status_code, (429, 500))
        finally:
            supervisor.stop()


@pytest.mark.gpu
@unittest.skipUnless(_RUN_IN_PYTEST and torch.cuda.is_available(), "GPU real-model test: run with pytest -m gpu")
class TestWS13DesktopSynthesisGPU(unittest.TestCase):
    """End-to-end live GPU OmniVoice synthesis through DesktopUIServer -> FastAPI /synthesize/zero-shot."""

    @classmethod
    def setUpClass(cls) -> None:
        if not (_REPO_MODEL_DIR / "config.json").is_file() or not _REF_AUDIO_PATH.is_file():
            raise unittest.SkipTest("Local OmniVoice model or reference audio missing")

        cls.temp_dir = Path(tempfile.mkdtemp(prefix="voxora_ws13_gpu_"))
        cls.paths = resolve_desktop_paths(cls.temp_dir / "appdata").ensure_dirs()
        cls.master_key = base64.b64encode(os.urandom(32)).decode("ascii")
        cls.env_patcher = patch.dict(
            os.environ,
            {
                "VOXORA_MASTER_KEY": cls.master_key,
                "VOXORA_API_KEYS": "desktop_user:gpu_desk_key",
                "VOXORA_STORAGE_DIR": str(cls.paths.storage_dir),
                "VOXORA_MODEL_DIR": str(_REPO_MODEL_DIR.parent),
            },
            clear=False,
        )
        cls.env_patcher.start()

        cls.adapter = OmniVoiceAdapter()
        cls.mgr = VoiceProfileManager(storage_dir=cls.paths.storage_dir, on_revoke=cls.adapter.invalidate_prompt)
        cls.p1 = patch.object(app_module, "voice_adapter", cls.adapter)
        cls.p2 = patch.object(app_module, "voice_profile_manager", cls.mgr)
        cls.p1.start()
        cls.p2.start()
        cls.client = TestClient(app_module.app)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.p2.stop()
        cls.p1.stop()
        cls.env_patcher.stop()
        cls.adapter._purge_gpu_references()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        shutil.rmtree(cls.temp_dir, ignore_errors=True)

    def test_real_gpu_desktop_zero_shot_english_and_tanglish(self) -> None:
        ref_bytes = _REF_AUDIO_PATH.read_bytes()
        ref_text = _REF_TRANSCRIPT_PATH.read_text(encoding="utf-8").strip()
        session_tok = generate_session_token()

        # Adapter forwarding DesktopBackendSupervisor.request_backend calls to real FastAPI TestClient
        class _InProcessBackendShim:
            is_running = True
            port = 8000
            master_key = self.master_key
            api_key = "gpu_desk_key"
            backend_log_path = self.paths.logs_dir / "backend.log"

            def _secrets_to_scrub(self_shim):
                return (self.master_key, "gpu_desk_key")

            def query_json(self_shim, path: str, *, authenticated: bool = False):
                hdr = {"X-API-Key": "gpu_desk_key"} if authenticated else {}
                r = self.client.get(path, headers=hdr)
                return {"ok": 200 <= r.status_code < 300, "status_code": r.status_code, "data": r.json()}

            def request_backend(self_shim, method: str, path: str, *, authenticated: bool = True, **kw):
                hdr = {"X-API-Key": "gpu_desk_key"} if authenticated else {}
                r = self.client.request(
                    method,
                    path,
                    headers=hdr,
                    json=kw.get("json_body"),
                    data=kw.get("data"),
                    files=kw.get("files"),
                )
                return {
                    "ok": 200 <= r.status_code < 300,
                    "status_code": r.status_code,
                    "headers": dict(r.headers),
                    "content": r.content,
                    "json": r.json() if "application/json" in r.headers.get("content-type", "") else None,
                }

        ui_server = DesktopUIServer(self.paths, backend=_InProcessBackendShim(), session_token=session_tok)  # type: ignore[arg-type]
        url = ui_server.start()
        try:
            hdr = {"X-Voxora-Session": session_tok}
            ref_b64 = base64.b64encode(ref_bytes).decode("ascii")
            with httpx.Client(timeout=180.0, trust_env=False) as http:
                for lang, prompt_text in (
                    ("en", "Hello from VOXORA desktop studio running live on RTX GPU."),
                    ("ta-en", "Inniku weather romba pleasant ah irukku."),
                ):
                    resp = http.post(
                        f"{url}desktop/api/studio/synthesize",
                        headers=hdr,
                        json={
                            "mode": "reference",
                            "text": prompt_text,
                            "language": lang,
                            "speed_ratio": 1.0,
                            "delivery_style": "normal",
                            "normalize_text": True,
                            "consent_confirmed": True,
                            "subject_type": "self",
                            "reference_filename": "reference.wav",
                            "reference_text": ref_text,
                            "reference_audio_b64": ref_b64,
                        },
                    )
                    self.assertEqual(resp.status_code, 200, resp.text)
                    meta = resp.json()
                    saved_file = self.paths.outputs_dir / meta["filename"]
                    self.assertTrue(saved_file.is_file())
                    with wave.open(io.BytesIO(saved_file.read_bytes()), "rb") as wf:
                        self.assertEqual(wf.getframerate(), 24000)
                        self.assertEqual(wf.getnchannels(), 1)
                        self.assertEqual(wf.getsampwidth(), 2)
                        self.assertGreater(wf.getnframes() / 24000.0, 0.5)
                    det = detect_watermark(saved_file.read_bytes())
                    self.assertTrue(det["detected"])
        finally:
            ui_server.stop()


if __name__ == "__main__":
    unittest.main()
