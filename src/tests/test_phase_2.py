import os
import sys
import unittest
import io
import torchaudio
import torch
from unittest.mock import patch

SRC_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from engine.monitor.resource import ResourceMonitor
from engine.audio.contract import AudioContract
from engine.exceptions.errors import ResourceExhaustedError


class TestPhase2(unittest.TestCase):
    """Test ResourceMonitor and AudioContract."""

    # --- ResourceMonitor Tests (6 GB GPU mock) ---
    @patch('torch.cuda.is_available')
    @patch('torch.cuda.mem_get_info')
    def test_resource_monitor_policy(self, mock_mem, mock_cuda):
        mock_cuda.return_value = True
        monitor = ResourceMonitor(min_free_vram_gb=2.5)

        # 3.0 GB free out of 6.0 GB (within limit)
        mock_mem.return_value = (int(3.0 * 1024**3), int(6 * 1024**3))
        self.assertTrue(monitor.is_gpu_available())

        # 2.0 GB free out of 6.0 GB (below 2.5 GB min free limit)
        mock_mem.return_value = (int(2.0 * 1024**3), int(6 * 1024**3))
        self.assertFalse(monitor.is_gpu_available())
        with self.assertRaises(ResourceExhaustedError):
            monitor.check_and_raise()

    @patch('torch.cuda.is_available')
    @patch('torch.cuda.mem_get_info')
    def test_resource_monitor_exact_threshold(self, mock_mem, mock_cuda):
        mock_cuda.return_value = True
        monitor = ResourceMonitor(min_free_vram_gb=2.5)

        # Exactly 2.5 GB free out of 6.0 GB total -> permitted (>= min_free_bytes)
        free_bytes = int(2.5 * 1024**3)
        total_bytes = int(6 * 1024**3)
        mock_mem.return_value = (free_bytes, total_bytes)
        self.assertTrue(monitor.is_gpu_available())

    @patch.dict(os.environ, {"VOXORA_MIN_FREE_VRAM_GB": "3.2"})
    @patch('torch.cuda.is_available')
    @patch('torch.cuda.mem_get_info')
    def test_resource_monitor_env_override(self, mock_mem, mock_cuda):
        mock_cuda.return_value = True
        monitor = ResourceMonitor()
        self.assertAlmostEqual(monitor.min_free_vram_gb, 3.2)

        # 3.0 GB free out of 6.0 GB fails 3.2 GB env threshold
        mock_mem.return_value = (int(3.0 * 1024**3), int(6 * 1024**3))
        self.assertFalse(monitor.is_gpu_available())

        # 3.5 GB free out of 6.0 GB passes 3.2 GB env threshold
        mock_mem.return_value = (int(3.5 * 1024**3), int(6 * 1024**3))
        self.assertTrue(monitor.is_gpu_available())

        # When model is already loaded, only min_free_vram_loaded_gb (0.75 GB default) is required
        mock_mem.return_value = (int(1.2 * 1024**3), int(6 * 1024**3))
        self.assertFalse(monitor.is_gpu_available(model_loaded=False))
        self.assertTrue(monitor.is_gpu_available(model_loaded=True))
        mock_mem.return_value = (int(0.4 * 1024**3), int(6 * 1024**3))
        self.assertFalse(monitor.is_gpu_available(model_loaded=True))

    # --- AudioContract Tests ---
    def test_audio_normalization_and_wav_header(self):
        """Verify normalization outputs correct WAV header and format."""
        import wave
        audio = torch.randn(2, 48000)
        normalized_bytes = AudioContract.normalize(audio, original_sr=48000)

        # Verify reading with standard library wave module to check exact header specs
        buffer = io.BytesIO(normalized_bytes)
        with wave.open(buffer, 'rb') as wav_file:
            self.assertEqual(wav_file.getframerate(), 24000)
            self.assertEqual(wav_file.getnchannels(), 1)
            self.assertEqual(wav_file.getsampwidth(), 2)  # 16-bit PCM = 2 bytes
            self.assertGreater(wav_file.getnframes(), 0)

        # Reopen and read audio frames successfully
        buffer2 = io.BytesIO(normalized_bytes)
        waveform, sr = torchaudio.load(buffer2)
        self.assertEqual(sr, 24000)
        self.assertEqual(waveform.shape[0], 1)


if __name__ == "__main__":
    unittest.main()
