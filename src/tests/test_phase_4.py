"""Unit tests for OmniVoiceAdapter - Phase 4."""

import sys
import os
import unittest
import tempfile
import shutil
import numpy as np
from pathlib import Path
from unittest.mock import patch, MagicMock

# Add parent directory to path (src/tests -> .. -> project root)
test_file_path = os.path.abspath(__file__)
project_root = os.path.dirname(os.path.dirname(test_file_path))
if project_root not in sys.path:
    sys.path.insert(0, project_root)

from engine.provider.omnivoice import OmniVoiceAdapter
from engine.exceptions.errors import InvalidInputError, ResourceExhaustedError
from engine.monitor.resource import ResourceMonitor


class TestPhase4(unittest.TestCase):
    """Test OmniVoiceAdapter parameter validation, VRAM enforcement, and OOM recovery."""

    def setUp(self):
        """Create temporary storage directory for each test."""
        self.temp_dir = tempfile.mkdtemp()
        # Patch omnivoice.OmniVoice package import
        # Note: Depending on project structure, may need to patch 'omnivoice' or 'engine.provider.omnivoice.omnivoice'
        # The code uses 'from omnivoice import OmniVoice' inside _run_inference
        self.patcher = patch('omnivoice.OmniVoice')
        self.mock_omnivoice = self.patcher.start()

        # Configure mock model instance behavior for generate & create_voice_clone_prompt
        self.mock_model_instance = MagicMock()
        self.mock_omnivoice.from_pretrained.return_value = self.mock_model_instance

        # Mock generate to return a valid numpy array representing audio samples (e.g. 24000 samples)
        dummy_audio = np.zeros(24000, dtype=np.float32)
        self.mock_model_instance.generate.return_value = [dummy_audio]

        self.adapter = OmniVoiceAdapter()

    def tearDown(self):
        """Clean up temporary directory."""
        shutil.rmtree(self.temp_dir)
        self.patcher.stop()

    def test_text_validation_empty(self):
        """Test that empty text raises InvalidInputError."""
        with self.assertRaises(InvalidInputError) as context:
            self.adapter.synthesize("", {}, {})
        self.assertIn("non-empty", str(context.exception))

    def test_text_validation_too_long(self):
        """Test that text > 500 characters raises InvalidInputError."""
        long_text = "a" * 501
        with self.assertRaises(InvalidInputError) as context:
            self.adapter.synthesize(long_text, {}, {})
        self.assertIn("500 characters", str(context.exception))

    @patch('engine.monitor.resource.torch.cuda')
    def test_text_validation_valid(self, mock_cuda):
        """Test that valid text passes validation."""
        mock_cuda.is_available.return_value = True
        mock_cuda.mem_get_info.return_value = (int(1024**3 * 3.0), int(1024**3 * 6))
        voice_profile = {"reference_audio": b"valid_audio_bytes", "consent_status": "active"}
        result = self.adapter.synthesize("Hello", voice_profile, {})
        self.assertIsInstance(result, bytes)

    def test_parameter_validation_speed_rejected(self):
        """Test that speed parameter is rejected when provided."""
        with self.assertRaises(InvalidInputError) as context:
            self.adapter.synthesize("Hello", {}, {"speed": 1.5})
        self.assertIn("speed", str(context.exception))

    def test_parameter_validation_emotion_rejected(self):
        """Test that emotion parameter is rejected when provided."""
        with self.assertRaises(InvalidInputError) as context:
            self.adapter.synthesize("Hello", {}, {"emotion": "happy"})
        self.assertIn("emotion", str(context.exception))

    @patch('engine.monitor.resource.torch.cuda')
    def test_parameter_validation_null_values_allowed(self, mock_cuda):
        """Test that null/None values for speed and emotion are allowed."""
        mock_cuda.is_available.return_value = True
        mock_cuda.mem_get_info.return_value = (int(1024**3 * 3.0), int(1024**3 * 6))
        voice_profile = {"reference_audio": b"valid_audio_bytes", "consent_status": "active"}
        result1 = self.adapter.synthesize("Hello", voice_profile, {"speed": None})
        result2 = self.adapter.synthesize("Hello", voice_profile, {"emotion": None})
        self.assertIsInstance(result1, bytes)
        self.assertIsInstance(result2, bytes)

    def test_parameter_validation_multiple_params(self):
        """Test rejection of multiple unsupported parameters."""
        with self.assertRaises(InvalidInputError) as context:
            self.adapter.synthesize("Hello", {}, {"speed": 1.0, "emotion": "sad", "valid": "param"})
        self.assertIn("speed", str(context.exception))
        self.assertIn("emotion", str(context.exception))

    @patch('engine.monitor.resource.torch.cuda')
    @patch('engine.provider.omnivoice.VoiceProfileManager')
    def test_gpu_available_within_threshold(self, mock_vp, mock_cuda):
        """Test synthesis when GPU is available and within free VRAM threshold."""
        mock_vp.is_authorized.return_value = True
        mock_cuda.is_available.return_value = True
        # 3.0 GB free out of 6 GB total (>= 2.5 GB min free policy)
        mock_cuda.mem_get_info.return_value = (int(1024**3 * 3.0), int(1024**3 * 6))

        result = self.adapter.synthesize("Hello", {"reference_audio": b"valid_audio_bytes", "consent_status": "active"}, {})
        self.assertIsInstance(result, bytes)
        mock_cuda.empty_cache.assert_called_once()

    @patch('engine.monitor.resource.torch.cuda')
    @patch('engine.provider.omnivoice.VoiceProfileManager')
    def test_gpu_unavailable_raises_error(self, mock_vp, mock_cuda):
        """Test that unavailable GPU raises ResourceExhaustedError."""
        mock_cuda.is_available.return_value = False

        with self.assertRaises(ResourceExhaustedError) as context:
            self.adapter.synthesize("Hello", {}, {})
        self.assertIn("free VRAM", str(context.exception))

    @patch('engine.monitor.resource.torch.cuda')
    @patch('engine.provider.omnivoice.VoiceProfileManager')
    def test_gpu_over_threshold_raises_error(self, mock_vp, mock_cuda):
        """Test that GPU below minimum free VRAM threshold raises ResourceExhaustedError."""
        mock_cuda.is_available.return_value = True
        # 1.5 GB free out of 6 GB total (< 2.5 GB min free policy)
        mock_cuda.mem_get_info.return_value = (int(1024**3 * 1.5), int(1024**3 * 6))

        with self.assertRaises(ResourceExhaustedError) as context:
            self.adapter.synthesize("Hello", {}, {})
        self.assertIn("free VRAM", str(context.exception))

    @patch('engine.monitor.resource.torch.cuda')
    @patch('engine.provider.omnivoice.VoiceProfileManager')
    def test_cuda_oom_recovery(self, mock_vp, mock_cuda):
        """Test CUDA OOM error triggers recovery and fallback."""
        voice_profile = {"reference_audio": b"valid_audio_bytes", "consent_status": "active"}
        mock_cuda.is_available.return_value = True
        mock_cuda.mem_get_info.return_value = (int(1024**3 * 3.0), int(1024**3 * 6))

        # Mock the _run_inference to raise CUDA OOM error
        with patch.object(self.adapter, '_run_inference', side_effect=RuntimeError("CUDA out of memory")):
            # CPU fallback raises ResourceExhaustedError per architectural policy
            with self.assertRaises(ResourceExhaustedError) as context:
                self.adapter.synthesize("Hello", voice_profile, {})
            self.assertIn("CPU fallback is not supported", str(context.exception))

            # Verify cleanup was called
            mock_cuda.empty_cache.assert_called_once()

    @patch('engine.monitor.resource.torch.cuda')
    def test_other_runtime_error_not_caught(self, mock_cuda):
        """Test that non-CUDA runtime errors are not caught by OOM recovery."""
        voice_profile = {"reference_audio": b"valid_audio_bytes", "consent_status": "active"}
        mock_cuda.is_available.return_value = True
        mock_cuda.mem_get_info.return_value = (int(1024**3 * 3.0), int(1024**3 * 6))

        # Mock the _run_inference to raise a different RuntimeError
        with patch.object(self.adapter, '_run_inference', side_effect=RuntimeError("Model loading failed")):
            # Should raise the original error, not trigger OOM recovery
            with self.assertRaises(RuntimeError) as context:
                self.adapter.synthesize("Hello", voice_profile, {})
            self.assertIn("Model loading failed", str(context.exception))

    @patch('engine.monitor.resource.torch.cuda')
    def test_missing_reference_audio(self, mock_cuda):
        mock_cuda.is_available.return_value = True
        mock_cuda.mem_get_info.return_value = (int(1024**3 * 3.0), int(1024**3 * 6))
        with self.assertRaises(InvalidInputError):
            self.adapter.synthesize("Hello", {"consent_status": "active"}, {})

    @patch('engine.monitor.resource.torch.cuda')
    def test_unauthorized_profile(self, mock_cuda):
        from engine.exceptions.errors import ConsentRevokedError
        mock_cuda.is_available.return_value = True
        mock_cuda.mem_get_info.return_value = (int(1024**3 * 3.0), int(1024**3 * 6))
        voice_profile = {"reference_audio": b"audio", "consent_status": "revoked"}
        with self.assertRaises(ConsentRevokedError):
            self.adapter.synthesize("Hello", voice_profile, {})

    @patch('engine.monitor.resource.torch.cuda')
    def test_authorization_failure(self, mock_cuda):
        from engine.exceptions.errors import ConsentRevokedError
        mock_cuda.is_available.return_value = True
        mock_cuda.mem_get_info.return_value = (int(1024**3 * 3.0), int(1024**3 * 6))
        voice_profile = {"reference_audio": b"audio"}
        with patch('engine.provider.omnivoice.VoiceProfileManager.is_authorized') as mock_auth:
            mock_auth.return_value = False
            with self.assertRaises(ConsentRevokedError):
                self.adapter.synthesize("Hello", voice_profile, {})

    def test_supported_languages(self):
        """Test that correct languages are returned."""
        languages = self.adapter.get_supported_languages()
        self.assertIn("en", languages)
        self.assertIn("ta", languages)
        self.assertEqual(len(languages), 2)

    def test_streaming_not_supported(self):
        """Test that streaming is not supported."""
        self.assertFalse(self.adapter.supports_streaming())

    def test_reference_audio_hashing(self):
        """Test SHA-256 hashing of reference audio."""
        custom_audio = b"test audio data"
        hash1 = OmniVoiceAdapter._hash_reference_audio(custom_audio)
        hash2 = OmniVoiceAdapter._hash_reference_audio(custom_audio)
        self.assertEqual(hash1, hash2)
        self.assertEqual(len(hash1), 64)

        # Missing / None audio raises InvalidInputError
        with self.assertRaises(InvalidInputError):
            OmniVoiceAdapter._hash_reference_audio()
        with self.assertRaises(InvalidInputError):
            OmniVoiceAdapter._hash_reference_audio(None)

    @patch('engine.monitor.resource.torch.cuda')
    def test_prompt_caching_and_invalidation(self, mock_cuda):
        """Test in-memory prompt caching per (profile_id, model_version) and invalidation."""
        mock_cuda.is_available.return_value = True
        mock_cuda.mem_get_info.return_value = (int(1024**3 * 3.0), int(1024**3 * 6))
        self.mock_model_instance.create_voice_clone_prompt.return_value = MagicMock()

        voice_profile = {
            "profile_id": "cached-profile-id-1234",
            "reference_audio": b"valid_audio_bytes",
            "consent_status": "active",
            "status": "active",
        }
        self.adapter.synthesize("First call", voice_profile, {})
        self.adapter.synthesize("Second call", voice_profile, {})
        self.assertEqual(self.mock_model_instance.create_voice_clone_prompt.call_count, 1)

        self.adapter.invalidate_prompt("cached-profile-id-1234")
        self.adapter.synthesize("Third call", voice_profile, {})
        self.assertEqual(self.mock_model_instance.create_voice_clone_prompt.call_count, 2)

    @patch('engine.monitor.resource.torch.cuda')
    def test_resource_monitor_integration(self, mock_cuda):
        """Test that ResourceMonitor is properly integrated."""
        voice_profile = {"reference_audio": b"valid_audio_bytes", "consent_status": "active"}
        # Create a fresh adapter to test integration
        adapter = OmniVoiceAdapter()

        # Mock torch.cuda.is_available() returns True
        mock_cuda.is_available.return_value = True
        # 3.0 GB free out of 6 GB total (>= 2.5 GB min free)
        mock_cuda.mem_get_info.return_value = (int(1024**3 * 3.0), int(1024**3 * 6))

        # Test that the adapter's resource_monitor is used
        with patch.object(adapter.resource_monitor, 'is_gpu_available', return_value=True):
            result = adapter.synthesize("Hello", voice_profile, {})
            self.assertIsInstance(result, bytes)

    @patch('engine.monitor.resource.torch.cuda')
    @patch('engine.provider.omnivoice.VoiceProfileManager')
    def test_voice_profile_dict_passed(self, mock_vp, mock_cuda):
        """Test that voice_profile dictionary is passed through to inference."""
        voice_profile = {"speaker_id": "test_speaker", "language": "en"}
        mock_cuda.is_available.return_value = True
        mock_cuda.mem_get_info.return_value = (int(1024**3 * 3.0), int(1024**3 * 6))

        # Mock the _run_inference to capture the voice_profile
        with patch.object(self.adapter, '_run_inference') as mock_inference:
            mock_inference.return_value = b"mock_audio"

            self.adapter.synthesize("Hello", voice_profile, {})

            # Verify voice_profile was passed
            mock_inference.assert_called_once_with("Hello", voice_profile)


if __name__ == "__main__":
    unittest.main()