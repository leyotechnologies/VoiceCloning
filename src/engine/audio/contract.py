import numpy as np
import torchaudio
import io
import torch

class AudioContract:
    """Normalizes audio to 24kHz, mono, 16-bit PCM WAV."""

    TARGET_SR = 24000

    @staticmethod
    def normalize(audio_data: torch.Tensor, original_sr: int) -> bytes:
        """Normalizes tensor to 24kHz, mono, 16-bit PCM."""

        # 1. Resample
        if original_sr != AudioContract.TARGET_SR:
            resampler = torchaudio.transforms.Resample(orig_freq=original_sr, new_freq=AudioContract.TARGET_SR)
            audio_data = resampler(audio_data)

        # 2. Downmix to mono (if stereo)
        if audio_data.dim() > 1 and audio_data.shape[0] > 1:
            audio_data = torch.mean(audio_data, dim=0, keepdim=True)

        # 3. Ensure float32 for conversion
        audio_data = audio_data.to(torch.float32)

        # 4. Convert to 16-bit PCM
        audio_data = (audio_data * 32767.0).clamp(-32768, 32767).to(torch.int16)

        # 5. Save as WAV in memory using standard wave module
        import wave
        buffer = io.BytesIO()
        audio_np = audio_data.detach().cpu().numpy()
        if audio_np.ndim == 2:
            audio_np = audio_np.squeeze(0) if audio_np.shape[0] == 1 else audio_np.T
        with wave.open(buffer, 'wb') as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(AudioContract.TARGET_SR)
            wf.writeframes(audio_np.tobytes())
        return buffer.getvalue()
