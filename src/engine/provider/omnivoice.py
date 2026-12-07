import hashlib
from typing import Any, Dict, Iterator, List, Optional, Tuple

import numpy as np
import torch

from engine.audio.contract import AudioContract
from engine.emotion.controller import plan_expressive_controls
from engine.exceptions.errors import (
    ConsentRevokedError,
    InvalidInputError,
    ModelLoadingError,
    ResourceExhaustedError,
)
from engine.language.normalizer import preprocess_for_synthesis
from engine.language.registry import get_language_info
from engine.monitor.resource import ResourceMonitor
from engine.profile.manager import VoiceProfileManager
from engine.provider.base import VoiceProvider
from engine.provider.streaming import crossfade_wav_chunks, split_text_for_streaming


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

    def preload(self, model_path: str = "models/OmniVoice") -> None:
        """Preload OmniVoice onto CUDA upfront to eliminate first-request cold start (T4.3)."""
        if self.model is not None:
            return
        if not self.resource_monitor.is_gpu_available(model_loaded=False):
            raise ResourceExhaustedError(
                f"GPU resources insufficient to preload model (< {self.resource_monitor.min_free_vram_gb} GB free)"
            )
        from omnivoice import OmniVoice

        self.model = OmniVoice.from_pretrained(
            model_path,
            torch_dtype=torch.float16,
            device_map="cuda:0",
        )

    @staticmethod
    def _prepare_text_and_controls(
        text: str, voice_profile: Dict[str, Any], params: Dict[str, Any]
    ) -> Tuple[str, Dict[str, Any]]:
        lang_code = params.get("language") or voice_profile.get("language") or "en"
        lang_info = get_language_info(str(lang_code))
        target_text = text
        if params.get("normalize_text"):
            target_text, _ = preprocess_for_synthesis(text, language=lang_info["code"], normalize=True)

        extra: Dict[str, Any] = {}
        ov_lang = lang_info.get("omnivoice_name")
        if ov_lang:
            extra["language"] = ov_lang
        elif lang_info["code"] == "ta-en":
            extra["language"] = "Tamil"

        speed_ratio = params.get("speed_ratio")
        emo_req = params.get("expressive_emotion")
        if speed_ratio is not None or emo_req or params.get("auto_sentiment"):
            if speed_ratio is not None and (float(speed_ratio) < 0.5 or float(speed_ratio) > 2.0):
                raise InvalidInputError("speed_ratio must be between 0.5 and 2.0.")
            plan = plan_expressive_controls(
                target_text,
                requested_emotion=emo_req,
                requested_speed=float(speed_ratio) if speed_ratio is not None else None,
                auto_sentiment=bool(params.get("auto_sentiment", False)),
            )
            extra["speed"] = plan.speed_factor
            if plan.omnivoice_instruct:
                extra["instruct"] = plan.omnivoice_instruct
        return target_text, extra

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

        # 2. Parameter validation - reject raw speed and emotion parameters on strict route
        unsupported_params = [k for k in params if k in ["speed", "emotion"] and params[k] is not None]
        if unsupported_params:
            raise InvalidInputError(f"Unsupported parameters for OmniVoiceAdapter: {unsupported_params}")

        target_text, extra = self._prepare_text_and_controls(text, voice_profile, params)
        run_kwargs: Dict[str, Any] = {}
        if profile_manager is not None:
            run_kwargs["profile_manager"] = profile_manager
        if params.get("language") or params.get("speed_ratio") is not None or params.get("expressive_emotion"):
            run_kwargs.update(extra)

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

            return self._run_inference(target_text, voice_profile, **run_kwargs)

        except RuntimeError as e:
            if "CUDA out of memory" in str(e):
                self._purge_gpu_references()
                if hasattr(torch.cuda, "empty_cache"):
                    torch.cuda.empty_cache()
                return self._run_cpu_fallback(text, voice_profile)
            raise e

    def synthesize_stream(
        self,
        text: str,
        voice_profile: Dict[str, Any],
        params: Optional[Dict[str, Any]] = None,
        profile_manager: Optional[VoiceProfileManager] = None,
        max_chars: int = 2000,
    ) -> Iterator[Tuple[int, int, bytes, str]]:
        """Yield (chunk_idx, total_chunks, wav_bytes, clause_text) incrementally for streaming TTFA (T4.1)."""
        p = params or {}
        if not text or not text.strip():
            raise InvalidInputError("Input text must be non-empty")
        if len(text) > max_chars:
            raise InvalidInputError(f"Input text exceeds maximum {max_chars} characters")

        target_text, extra = self._prepare_text_and_controls(text, voice_profile, p)
        clauses = split_text_for_streaming(target_text)
        total = len(clauses)
        for idx, clause in enumerate(clauses):
            model_loaded = self.model is not None
            if not self.resource_monitor.is_gpu_available(model_loaded=model_loaded):
                raise ResourceExhaustedError("GPU resources insufficient during streaming synthesis.")
            chunk_wav = self._run_inference(
                clause,
                voice_profile,
                profile_manager=profile_manager,
                language=extra.get("language"),
                speed=extra.get("speed"),
                instruct=extra.get("instruct"),
            )
            yield idx, total, chunk_wav, clause

    def synthesize_long(
        self,
        text: str,
        voice_profile: Dict[str, Any],
        params: Optional[Dict[str, Any]] = None,
        profile_manager: Optional[VoiceProfileManager] = None,
        max_chars: int = 2000,
    ) -> bytes:
        """Synthesize up to 2,000 characters by chunking + crossfading safely inside 6 GB VRAM (T4.4)."""
        chunks = [chunk_wav for _, _, chunk_wav, _ in self.synthesize_stream(
            text, voice_profile, params=params, profile_manager=profile_manager, max_chars=max_chars
        )]
        return crossfade_wav_chunks(chunks, crossfade_ms=40.0)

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
        language: Optional[str] = None,
        speed: Optional[float] = None,
        instruct: Optional[str] = None,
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

        target_language = language or voice_profile.get("language", "English")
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

                gen_kwargs: Dict[str, Any] = {
                    "text": text,
                    "voice_clone_prompt": prompt,
                    "language": target_language,
                    "num_step": 32,
                    "guidance_scale": 2.0,
                    "denoise": True,
                    "postprocess_output": True,
                }
                if speed is not None:
                    gen_kwargs["speed"] = float(speed)
                if instruct is not None:
                    gen_kwargs["instruct"] = instruct

                audio_arrays = self.model.generate(**gen_kwargs)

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
