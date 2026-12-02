from abc import ABC, abstractmethod
from typing import List, Dict, Any, Optional
import hashlib
import torch
import numpy as np
from engine.exceptions.errors import (
    InvalidInputError,
    ResourceExhaustedError,
    ConsentRevokedError,
    ModelLoadingError
)
from engine.monitor.resource import ResourceMonitor
from engine.audio.contract import AudioContract
from engine.provider.base import VoiceProvider
from engine.profile.manager import VoiceProfileManager


class OmniVoiceAdapter(VoiceProvider):
    """Implementation of VoiceProvider for OmniVoice v0.2.1 with CUDA OOM recovery."""

    def __init__(self):
        super().__init__()
        self.resource_monitor = ResourceMonitor()
        self.model = None
        self.tokenizer = None

    def synthesize(self, text: str, voice_profile: Dict[str, Any], params: Dict[str, Any]) -> bytes:
        """Synthesize text into audio payload using OmniVoice model.

        Args:
            text: Input text to synthesize
            voice_profile: Dictionary containing voice profile information
            params: Additional parameters (currently empty for OmniVoice)

        Returns:
            Bytes representing the synthesized audio as 24kHz mono PCM_16 WAV

        Raises:
            InvalidInputError: For text validation or unsupported parameters
            ResourceExhaustedError: If GPU resources are insufficient
            ModelLoadingError: If model loading fails
            ConsentRevokedError: If profile consent is revoked
        """
        # 1. Input validation
        if not text or len(text) > 500:
            raise InvalidInputError("Input text must be non-empty and less than 500 characters")

        # 2. Parameter validation - reject speed and emotion parameters
        unsupported_params = [k for k in params if k in ["speed", "emotion"] and params[k] is not None]
        if unsupported_params:
            raise InvalidInputError(f"Unsupported parameters for OmniVoiceAdapter: {unsupported_params}")

        # 3. Resource check and OOM recovery
        try:
            # Check GPU availability and minimum free VRAM
            if not self.resource_monitor.is_gpu_available():
                raise ResourceExhaustedError(
                    f"GPU resources insufficient - free VRAM below {self.resource_monitor.min_free_vram_gb} GB policy threshold"
                )

            # Attempt synthesis
            return self._run_inference(text, voice_profile)

        except RuntimeError as e:
            if "CUDA out of memory" in str(e):
                # OOM recovery
                self._purge_gpu_references()
                torch.cuda.empty_cache()
                return self._run_cpu_fallback(text, voice_profile)
            raise e

    def _run_inference(self, text: str, voice_profile: Dict[str, Any]) -> bytes:
        """Run actual inference on OmniVoice model."""
        # Check consent if specified in voice profile
                # Verify authorization through VoiceProfileManager
        if not VoiceProfileManager.is_authorized(voice_profile):
            raise ConsentRevokedError("Voice profile authorization failed.")
        if voice_profile.get("consent_status") == "revoked":
            raise ConsentRevokedError("Voice profile consent has been revoked.")

        ref_audio = voice_profile.get("reference_audio")
        if not ref_audio and "reference_audio_path" in voice_profile:
            ref_audio = voice_profile["reference_audio_path"]

        if not ref_audio:
            raise InvalidInputError("Reference audio not provided in voice profile")

        language = voice_profile.get("language", "English")
        model_path = voice_profile.get("model_path", "models/OmniVoice")

        if self.model is None:
            try:
                from omnivoice import OmniVoice
                self.model = OmniVoice.from_pretrained(
                    model_path,
                    torch_dtype=torch.float16,
                    device_map="cuda:0"
                )
            except Exception as e:
                if "CUDA out of memory" in str(e):
                    raise RuntimeError("CUDA out of memory") from e
                raise ModelLoadingError(f"Failed to load OmniVoice model from {model_path}: {e}")

        try:
            with torch.inference_mode():
                prompt = self.model.create_voice_clone_prompt(
                    ref_audio=ref_audio,
                    ref_text=voice_profile.get("reference_text"),
                    preprocess_prompt=True
                )

                audio_arrays = self.model.generate(
                    text=text,
                    voice_clone_prompt=prompt,
                    language=language,
                    num_step=32,
                    guidance_scale=2.0,
                    denoise=True,
                    postprocess_output=True
                )

            if not audio_arrays or len(audio_arrays) == 0:
                raise InvalidInputError("OmniVoice generation returned empty audio output.")

            audio_data = audio_arrays[0]

            # Convert numpy array to torch Tensor if needed
            if isinstance(audio_data, np.ndarray):
                audio_data = torch.from_numpy(audio_data)
            elif not isinstance(audio_data, torch.Tensor):
                raise InvalidInputError("OmniVoice generation output format is invalid.")

            # Validate generated result
            if audio_data.numel() == 0 or torch.isnan(audio_data).any() or torch.isinf(audio_data).any():
                raise InvalidInputError("Generated audio contains invalid or empty data.")

            # Ensure 2D tensor (channels x samples)
            if audio_data.dim() == 1:
                audio_data = audio_data.unsqueeze(0)
            elif audio_data.dim() > 2:
                audio_data = audio_data.squeeze()
                if audio_data.dim() == 1:
                    audio_data = audio_data.unsqueeze(0)

            return AudioContract.normalize(audio_data, 24000)

        except Exception as e:
            if "CUDA out of memory" in str(e):
                raise RuntimeError("CUDA out of memory") from e
            if isinstance(e, (InvalidInputError, ConsentRevokedError, ModelLoadingError, ResourceExhaustedError)):
                raise e
            raise RuntimeError(f"OmniVoice inference failed: {e}") from e
        finally:
            if hasattr(torch.cuda, "empty_cache"):
                torch.cuda.empty_cache()

    def _purge_gpu_references(self):
        """Clear GPU references to model and tokenizer."""
        self.model = None
        self.tokenizer = None

    def _run_cpu_fallback(self, text: str, voice_profile: Dict[str, Any]) -> bytes:
        """CPU fallback handler. Raises ResourceExhaustedError as CPU execution is unverified."""
        raise ResourceExhaustedError(
            "CPU fallback is not supported for OmniVoice inference (CPU compatibility unverified)."
        )

    def get_supported_languages(self) -> List[str]:
        """Return list of supported languages."""
        return ["en", "ta"]

    def supports_streaming(self) -> bool:
        """Return whether streaming is supported."""
        return False

    @staticmethod
    def _hash_reference_audio(audio_bytes: Optional[bytes] = None) -> str:
        """Calculate SHA-256 hash of reference audio."""
        if audio_bytes is None:
            raise ValueError("Reference audio bytes not provided")
        return hashlib.sha256(audio_bytes).hexdigest()
