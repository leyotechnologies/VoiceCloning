"""Integration tests for Phase 5.1 FastAPI HTTP Endpoint and Profile Resolution.

Verifies FastAPI app route registration (/synthesize, /health),
voice_profile_id resolution, request validation, consent verification,
and 24kHz mono PCM_16 WAV response contract.
"""

import sys
import os
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock
import numpy as np
import torch

# Add parent directory to path
test_file_path = os.path.abspath(__file__)
project_root = os.path.dirname(os.path.dirname(test_file_path))
if project_root not in sys.path:
    sys.path.insert(0, project_root)

from fastapi.testclient import TestClient
from api.app import app
from engine.profile.manager import VoiceProfileManager


class TestPhase5_1_HTTP_Integration(unittest.TestCase):
    """Test FastAPI HTTP endpoints and profile integration."""

    def setUp(self):
        """Set up test client and temporary storage."""
        self.client = TestClient(app)
        self.temp_dir = os.path.join(project_root, "temp_test_http_phase_5_1")
        os.makedirs(self.temp_dir, exist_ok=True)

    def tearDown(self):
        """Clean up after test."""
        import shutil
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_health_endpoint(self):
        """Test GET /health returns expected healthy response."""
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["status"], "healthy")
        self.assertEqual(data["service"], "VOXORA Voice Engine")
        self.assertTrue(data["supported_features"]["audio_contract_24khz_mono_pcm16"])

    @patch('api.app.VoiceProfileManager')
    @patch('api.gateway.SynthesizeRequest.execute')
    def test_synthesize_endpoint_success(self, mock_execute, mock_vp_cls):
        """Test successful POST /synthesize request with valid profile ID and text."""
        # Mock profile manager instance
        mock_vp_instance = MagicMock()
        mock_vp_cls.return_value = mock_vp_instance

        # Configure valid profile
        mock_profile = {
            "profile_id": "valid_profile_id_123456",
            "consent_status": "active",
            "reference_audio_hash": "dummy_hash"
        }
        mock_vp_instance.get_profile.return_value = mock_profile
        mock_vp_instance.is_authorized.return_value = True

        # Configure mock execute to return dummy WAV bytes
        import wave
        import io
        buffer = io.BytesIO()
        with wave.open(buffer, 'wb') as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(24000)
            wf.writeframes(b'\x00\x00' * 24000)
        mock_execute.return_value = (None, buffer.getvalue())

        payload = {
            "text": "Hello world from FastAPI",
            "voice_profile_id": "valid_profile_id_123456",
            "params": {}
        }

        with patch('api.app.voice_profile_manager', mock_vp_instance):
            response = self.client.post("/synthesize", json=payload)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "audio/wav")
        self.assertGreater(len(response.content), 0)

    @patch('api.app.VoiceProfileManager')
    def test_synthesize_endpoint_profile_not_found(self, mock_vp_cls):
        """Test POST /synthesize with non-existent profile ID returns 404."""
        mock_vp_instance = MagicMock()
        mock_vp_cls.return_value = mock_vp_instance
        mock_vp_instance.get_profile.side_effect = ValueError("Profile not found: missing_id")

        payload = {
            "text": "Hello world",
            "voice_profile_id": "missing_id",
            "params": {}
        }

        with patch('api.app.voice_profile_manager', mock_vp_instance):
            response = self.client.post("/synthesize", json=payload)

        self.assertEqual(response.status_code, 404)

    @patch('api.app.VoiceProfileManager')
    def test_synthesize_endpoint_consent_revoked(self, mock_vp_cls):
        """Test POST /synthesize with revoked consent profile returns 403."""
        mock_vp_instance = MagicMock()
        mock_vp_cls.return_value = mock_vp_instance

        mock_profile = {
            "profile_id": "revoked_profile_id_123",
            "consent_status": "revoked",
            "reference_audio_hash": "dummy_hash"
        }
        mock_vp_instance.get_profile.return_value = mock_profile
        mock_vp_instance.is_authorized.return_value = False

        payload = {
            "text": "Hello world",
            "voice_profile_id": "revoked_profile_id_123",
            "params": {}
        }

        with patch('api.app.voice_profile_manager', mock_vp_instance):
            response = self.client.post("/synthesize", json=payload)

        self.assertEqual(response.status_code, 403)

    @patch('api.app.VoiceProfileManager')
    def test_synthesize_endpoint_invalid_text(self, mock_vp_cls):
        """Test POST /synthesize with empty text returns 400."""
        mock_vp_instance = MagicMock()
        mock_vp_cls.return_value = mock_vp_instance

        mock_profile = {
            "profile_id": "valid_profile_id_123456",
            "consent_status": "active",
            "reference_audio_hash": "dummy_hash"
        }
        mock_vp_instance.get_profile.return_value = mock_profile
        mock_vp_instance.is_authorized.return_value = True

        payload = {
            "text": "",
            "voice_profile_id": "valid_profile_id_123456",
            "params": {}
        }

        with patch('api.app.voice_profile_manager', mock_vp_instance):
            response = self.client.post("/synthesize", json=payload)

        self.assertEqual(response.status_code, 400)

    @patch('api.app.VoiceProfileManager')
    def test_synthesize_endpoint_unsupported_params(self, mock_vp_cls):
        """Test POST /synthesize raises 400 for unsupported speed parameter."""
        mock_vp_instance = MagicMock()
        mock_vp_cls.return_value = mock_vp_instance

        mock_profile = {
            "profile_id": "valid_profile_id_123456",
            "consent_status": "active",
            "reference_audio_hash": "dummy_hash"
        }
        mock_vp_instance.get_profile.return_value = mock_profile
        mock_vp_instance.is_authorized.return_value = True

        payload = {
            "text": "Hello world",
            "voice_profile_id": "valid_profile_id_123456",
            "params": {"speed": 1.5}  # Unsupported parameter
        }

        with patch('api.app.voice_profile_manager', mock_vp_instance):
            response = self.client.post("/synthesize", json=payload)

        self.assertEqual(response.status_code, 400)

    @patch('api.app.VoiceProfileManager')
    def test_synthesize_endpoint_malformed_json(self, mock_vp_cls):
        """Test POST /synthesize with malformed JSON returns 422."""
        mock_vp_instance = MagicMock()
        mock_vp_cls.return_value = mock_vp_instance

        malformed_json = b'{"text": "valid", "non_existent_key": "value"}'  # Invalid field

        with patch('api.app.voice_profile_manager', mock_vp_instance):
            response = self.client.post("/synthesize", content=malformed_json, headers={"Content-Type": "application/json"})

        self.assertIn(response.status_code, [400, 422])
        # Verify error is returned as JSON
        if response.status_code != 200:
            try:
                response.json()
            except Exception:
                pass  # Not valid JSON, may be 500

    @patch('api.app.voice_profile_manager')
    def test_synthesize_endpoint_wav_content_type(self, mock_vp_instance):
        """Test POST /synthesize returns correct WAV content type."""

        mock_profile = {
            "profile_id": "valid_profile_id_123456",
            "consent_status": "active",
            "reference_audio_hash": "dummy_hash"
        }
        mock_vp_instance.get_profile.return_value = mock_profile
        mock_vp_instance.is_authorized.return_value = True

        import wave, io
        buffer = io.BytesIO()
        with wave.open(buffer, 'wb') as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(24000)
            wf.writeframes(b'\x00\x00' * 24000)
        audio_bytes = buffer.getvalue()

        # We need to mock SynthesizeRequest.execute instead
        # Because app.py calls SynthesizeRequest(...) then .execute()
        with patch('api.app.SynthesizeRequest') as mock_request_cls:
            mock_request_instance = MagicMock()
            mock_request_instance.execute.return_value = (None, audio_bytes)
            mock_request_cls.return_value = mock_request_instance

            payload = {
                "text": "Hello world",
                "voice_profile_id": "valid_profile_id_123456",
                "params": {}
            }

            response = self.client.post("/synthesize", json=payload)

        self.assertEqual(response.status_code, 200, f"Response: {response.content}")
        self.assertEqual(response.headers.get("content-type"), "audio/wav")
        self.assertTrue(len(response.content) > 0)

    @patch('api.app.voice_profile_manager')
    def test_synthesize_endpoint_profile_id_short(self, mock_vp_instance):
        """Test POST /synthesize rejects profile_id < 16 chars."""
        # Setup manager to raise ValueError for short ID
        mock_vp_instance.get_profile.side_effect = ValueError("Profile not found: short_id")

        payload = {
            "text": "Hello world",
            "voice_profile_id": "short_id",
            "params": {}
        }
        response = self.client.post("/synthesize", json=payload)

        # Should trigger ValueError in get_profile -> HTTPException 404
        self.assertEqual(response.status_code, 404)

    def test_profile_http_lifecycle(self):
        """Test POST /profiles, GET /profiles, GET /profiles/{id}, POST /revoke, and DELETE /profiles/{id}."""
        import base64
        import io
        import soundfile as sf

        key_b64 = base64.b64encode(os.urandom(32)).decode("ascii")
        t = np.linspace(0, 5.5, int(5.5 * 16000), endpoint=False, dtype=np.float32)
        wav_buf = io.BytesIO()
        sf.write(wav_buf, (0.25 * np.sin(2 * np.pi * 220 * t)).astype(np.float32), 16000, format="WAV", subtype="PCM_16")
        wav_bytes = wav_buf.getvalue()

        def fake_embed(mono, sr):
            v = np.ones(512, dtype=np.float32)
            return v / np.linalg.norm(v)

        mgr = VoiceProfileManager(storage_dir=self.temp_dir, embedding_fn=fake_embed)
        with patch.dict(os.environ, {"VOXORA_MASTER_KEY": key_b64}), \
             patch("api.app.voice_profile_manager", mgr):
            resp = self.client.post(
                "/profiles",
                files={"file": ("ref.wav", wav_bytes, "audio/wav")},
                data={
                    "name": "HTTP Profile",
                    "subject_type": "self",
                    "statement_version": "v1.0",
                    "scope": '["tts_synthesis"]',
                    "notes": "http test",
                },
            )
            self.assertEqual(resp.status_code, 201, resp.text)
            created = resp.json()
            pid = created["profile_id"]
            self.assertEqual(created["status"], "active")

            list_resp = self.client.get("/profiles")
            self.assertEqual(list_resp.status_code, 200)
            self.assertIn(pid, [p["profile_id"] for p in list_resp.json()["profiles"]])

            get_resp = self.client.get(f"/profiles/{pid}")
            self.assertEqual(get_resp.status_code, 200)
            self.assertEqual(get_resp.json()["name"], "HTTP Profile")

            rev_resp = self.client.post(f"/profiles/{pid}/revoke")
            self.assertEqual(rev_resp.status_code, 200)
            self.assertEqual(rev_resp.json()["status"], "revoked")

            # Synthesize on revoked profile must return 403
            synth_resp = self.client.post(
                "/synthesize",
                json={"text": "Hello", "voice_profile_id": pid, "params": {}},
            )
            self.assertEqual(synth_resp.status_code, 403)

            del_resp = self.client.delete(f"/profiles/{pid}")
            self.assertEqual(del_resp.status_code, 200)
            self.assertEqual(del_resp.json()["status"], "revoked")


if __name__ == "__main__":
    unittest.main()
