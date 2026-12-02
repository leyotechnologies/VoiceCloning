import hashlib
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import torch

from engine.audio.contract import AudioContract
from engine.exceptions.errors import (
    ConsentRevokedError,
    InvalidInputError,
    ModelLoadingError,
    ResourceExhaustedError,
)
from engine.monitor.resource import ResourceMonitor
from engine.profile.manager import VoiceProfileManager
from engine.provider.base import VoiceProvider


class OmniVoiceAdapter(VoiceProvider):
    """Implementation of VoiceProvider for OmniVoice v0.2.1 with prompt caching and CUDA OOM recovery."""

    MODEL_VERSION = "omnivoice-0.2.1"

    def __init__(self):
        super().__init__()
        self.resource_monitor = ResourceMonitor()
        self.model = None
        self.tokenizer = None
        self._prompt_cache: Dict[Tuple[str, str], Any] = {}

    def invalidate_prompt(self, profile_id: str) -> None:
        """Invalidate cached voice-clone prompts for a revoked or updated profile."""
        keys = [k for k in self._prompt_cache if k[0] == profile_id]
        for k in keys:
            self._prompt_cache.pop(k, None)

    def clear_prompt_cache(self) -> None:
        """Clear all cached voice-clone prompts."""
        self._prompt_cache.clear()

    def synthesize(
        self,
        text: str,
        voice_profile: Dict[str, Any],
        params: Dict[str, Any],
        profile_manager: Optional[VoiceProfileManager] = None,
    ) -> bytes:
        """Synthesize text into 24kHz mono PCM_16 WAV bytes using OmniVoice."""
        # 1. Input validation
        if not text or len(text) > 500:
            raise InvalidInputError("Input text must be non-empty and less than 500 characters")

        # 2. Parameter validation - reject speed and emotion parameters
        unsupported_params = [k for k in params if k in ["speed", "emotion"] and params[k] is not None]
        if unsupported_params:
            raise InvalidInputError(f"Unsupported parameters for OmniVoiceAdapter: {unsupported_params}")

        # 3. Resource check and OOM recovery
        try:
            model_loaded = self.model is not None
            if not self.resource_monitor.is_gpu_available(model_loaded=model_loaded):
                req_gb = (
                    self.resource_monitor.min_free_vram_loaded_gb
                    if model_loaded
                    else self.resource_monitor.min_free_vram_gb
                )
                raise ResourceExhaustedError(
                    f"GPU resources insufficient - free VRAM below {req_gb} GB policy threshold"
                )

            if profile_manager is not None:
                return self._run_inference(text, voice_profile, profile_manager=profile_manager)
            return self._run_inference(text, voice_profile)

        except RuntimeError as e:
            if "CUDA out of memory" in str(e):
                self._purge_gpu_references()
                if hasattr(torch.cuda, "empty_cache"):
                    torch.cuda.empty_cache()
                return self._run_cpu_fallback(text, voice_profile)
            raise e

    def _resolve_reference_audio(
        self,
        voice_profile: Dict[str, Any],
        profile_manager: Optional[VoiceProfileManager],
    ) -> Any:
        profile_id = voice_profile.get("profile_id")
        if profile_manager is not None and profile_id:
            return profile_manager.load_reference_waveform(profile_id)

        ref_audio = voice_profile.get("reference_audio")
        if not ref_audio and "reference_audio_path" in voice_profile:
            ref_audio = voice_profile["reference_audio_path"]
        if not ref_audio:
            raise InvalidInputError("Reference audio not provided in voice profile")
        return ref_audio

    def _run_inference(
        self,
        text: str,
        voice_profile: Dict[str, Any],
        profile_manager: Optional[VoiceProfileManager] = None,
    ) -> bytes:
        """Run actual inference on OmniVoice model."""
        if not VoiceProfileManager.is_authorized(voice_profile):
            raise ConsentRevokedError("Voice profile authorization failed.")
        if voice_profile.get("status") == "revoked" or voice_profile.get("consent_status") == "revoked":
            raise ConsentRevokedError("Voice profile consent has been revoked.")

        profile_id = voice_profile.get("profile_id")
        cache_key = (profile_id, self.MODEL_VERSION) if profile_id else None
        prompt = self._prompt_cache.get(cache_key) if cache_key else None

        ref_audio = None
        if prompt is None:
            ref_audio = self._resolve_reference_audio(voice_profile, profile_manager)

        language = voice_profile.get("language", "English")
        model_path = voice_profile.get("model_path", "models/OmniVoice")

        if self.model is None:
            try:
                from omnivoice import OmniVoice
                self.model = OmniVoice.from_pretrained(
                    model_path,
                    torch_dtype=torch.float16,
                    device_map="cuda:0",
                )
            except Exception as e:
                if "CUDA out of memory" in str(e):
                    raise RuntimeError("CUDA out of memory") from e
                raise ModelLoadingError(f"Failed to load OmniVoice model from {model_path}: {e}")

        try:
            with torch.inference_mode():
                if prompt is None:
                    had_asr_pipe = getattr(self.model, "_asr_pipe", None) is not None
                    prompt = self.model.create_voice_clone_prompt(
                        ref_audio=ref_audio,
                        ref_text=voice_profile.get("reference_text"),
                        preprocess_prompt=True,
                    )
                    if not had_asr_pipe and getattr(self.model, "_asr_pipe", None) is not None:
                        self.model._asr_pipe = None
                    if cache_key is not None:
                        self._prompt_cache[cache_key] = prompt

                audio_arrays = self.model.generate(
                    text=text,
                    voice_clone_prompt=prompt,
                    language=language,
                    num_step=32,
                    guidance_scale=2.0,
                    denoise=True,
                    postprocess_output=True,
                )

            if not audio_arrays or len(audio_arrays) == 0:
                raise InvalidInputError("OmniVoice generation returned empty audio output.")

            audio_data = audio_arrays[0]

            if isinstance(audio_data, np.ndarray):
                audio_data = torch.from_numpy(audio_data)
            elif not isinstance(audio_data, torch.Tensor):
                raise InvalidInputError("OmniVoice generation output format is invalid.")

            if audio_data.numel() == 0 or torch.isnan(audio_data).any() or torch.isinf(audio_data).any():
                raise InvalidInputError("Generated audio contains invalid or empty data.")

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
            if isinstance(
                e,
                (
                    InvalidInputError,
                    ConsentRevokedError,
                    ModelLoadingError,
                    ResourceExhaustedError,
                ),
            ):
                raise e
            raise RuntimeError(f"OmniVoice inference failed: {e}") from e
        finally:
            if hasattr(torch.cuda, "empty_cache"):
                torch.cuda.empty_cache()

    def _purge_gpu_references(self):
        """Clear GPU references to model, tokenizer, and cached prompts."""
        self.clear_prompt_cache()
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
            raise InvalidInputError("Reference audio bytes not provided")
        return hashlib.sha256(audio_bytes).hexdigest()
