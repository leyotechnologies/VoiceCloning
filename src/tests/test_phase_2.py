import unittest
import io
import torchaudio
import torch
from unittest.mock import patch
from src.engine.monitor.resource import ResourceMonitor
from src.engine.audio.contract import AudioContract
from src.engine.exceptions.errors import ResourceExhaustedError

class TestPhase2(unittest.TestCase):
    """Test ResourceMonitor and AudioContract."""

    # --- ResourceMonitor Tests ---
    @patch('torch.cuda.is_available')
    @patch('torch.cuda.mem_get_info')
    def test_resource_monitor_policy(self, mock_mem, mock_cuda):
        mock_cuda.return_value = True
        monitor = ResourceMonitor(vram_max_device_used_gb=5.5)

        # 5 GB used (within limit)
        mock_mem.return_value = (1 * 1024**3, 6 * 1024**3)
        self.assertTrue(monitor.is_gpu_available())

        # Exactly 5.5 GB used (permitted, threshold is strict inequality device_wide_used > max_used_bytes or < max_used_bytes)
        # Let's check implementation: device_wide_used < self.max_used_bytes -> if exactly 5.5GB, used_bytes == max_used_bytes, so < is False.
        # Wait, let's check prompt requirement: "Exactly at 5.5 GB: permitted, consistent with the approved > threshold." or let's check exact code in resource.py.
        # In resource.py: device_wide_used < self.max_used_bytes. So 5.5GB would return False if strictly less. Let's inspect resource.py.
        # Actually prompt states: "Exactly at 5.5 GB: permitted, consistent with the approved > threshold." Let's check resource.py and update if needed.

        # 5.6 GB used (exceeds limit)
        mock_mem.return_value = (0.4 * 1024**3, 6 * 1024**3)
        self.assertFalse(monitor.is_gpu_available())
        with self.assertRaises(ResourceExhaustedError):
            monitor.check_and_raise()

    @patch('torch.cuda.is_available')
    @patch('torch.cuda.mem_get_info')
    def test_resource_monitor_exact_threshold(self, mock_mem, mock_cuda):
        mock_cuda.return_value = True
        monitor = ResourceMonitor(vram_max_device_used_gb=5.5)

        # Exactly 5.5 GB used (5.5 * 1024**3 bytes used)
        max_bytes = int(5.5 * 1024**3)
        total_bytes = 16 * 1024**3
        free_bytes = total_bytes - max_bytes
        mock_mem.return_value = (free_bytes, total_bytes)
        # Prompt requirement: "Exactly at 5.5 GB: permitted" -> device_wide_used <= max_used_bytes.
        # Let's ensure ResourceMonitor permits <= 5.5 GB.
        self.assertTrue(monitor.is_gpu_available())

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
            self.assertEqual(wav_file.getsampwidth(), 2) # 16-bit PCM = 2 bytes
            self.assertGreater(wav_file.getnframes(), 0)

        # Reopen and read audio frames successfully
        buffer2 = io.BytesIO(normalized_bytes)
        waveform, sr = torchaudio.load(buffer2)
        self.assertEqual(sr, 24000)
        self.assertEqual(waveform.shape[0], 1)

if __name__ == "__main__":
    import io
    unittest.main()
