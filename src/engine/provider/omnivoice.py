import hashlib
import os
from pathlib import Path
import stat
import threading
from typing import Any, Dict, Iterator, List, Optional, Tuple, Union

import numpy as np
import torch

from engine.audio.contract import AudioContract
from engine.audio.formats import normalize_loudness
from engine.audio.watermark import embed_watermark
from engine.emotion.controller import EmotionController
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
from engine.provider.streaming import (
    append_silence_wav,
    crossfade_wav_chunks,
    plan_streaming_chunks,
)


ENV_MODEL_DIR = "VOXORA_MODEL_DIR"
ENV_REQUIRE_LOCAL_WEIGHTS = "VOXORA_REQUIRE_LOCAL_WEIGHTS"


def _is_reparse_or_symlink(path: Path) -> bool:
    """Detect POSIX/Windows symlinks and NTFS directory junctions/reparse points safely."""
    if path.is_symlink():
        return True
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    reparse_attr = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    if reparse_attr and (getattr(st, "st_file_attributes", 0) & reparse_attr):
        return True
    if getattr(st, "st_reparse_tag", 0) != 0:
        return True
    return False


def _assert_safe_model_path(path: Path) -> None:
    """Reject symlink or reparse-point components along a local model directory chain."""
    abs_path = Path(os.path.abspath(os.fspath(path)))
    for candidate in (abs_path, *abs_path.parents):
        if _is_reparse_or_symlink(candidate):
            raise ModelLoadingError(f"Symlink or reparse-point model path rejected: {candidate}")


def is_local_weights_required() -> bool:
    """Return True when desktop/offline mode requires pre-installed local model weights."""
    return os.getenv(ENV_REQUIRE_LOCAL_WEIGHTS, "").strip().lower() in ("1", "true", "yes")


def resolve_omnivoice_model_path(explicit_path: Optional[str] = None) -> str:
    """Resolve OmniVoice model path honoring VOXORA_MODEL_DIR without enabling auto-downloads."""
    if isinstance(explicit_path, str) and explicit_path.strip():
        candidate = Path(explicit_path.strip())
        _assert_safe_model_path(candidate)
        return str(candidate)

    env_dir = os.getenv(ENV_MODEL_DIR, "").strip()
    if env_dir:
        base = Path(env_dir)
        _assert_safe_model_path(base)
        if (base / "config.json").is_file() or any(base.glob("*.safetensors")):
            return str(base)
        omni_sub = base / "OmniVoice"
        _assert_safe_model_path(omni_sub)
        return str(omni_sub)

    return "models/OmniVoice"


def has_local_omnivoice_weights(model_path: Optional[Union[str, Path]] = None) -> bool:
    """Return True iff local OmniVoice config.json and safetensors weights exist safely on disk."""
    try:
        resolved = Path(resolve_omnivoice_model_path(str(model_path) if model_path is not None else None))
    except ModelLoadingError:
        return False
    if not resolved.is_dir():
        return False
    cfg = resolved / "config.json"
    if not cfg.is_file() or _is_reparse_or_symlink(cfg):
        return False
    weights = [resolved / "model.safetensors", *resolved.glob("*.safetensors")]
    return any(w.is_file() and not _is_reparse_or_symlink(w) for w in weights)


class OmniVoiceAdapter(VoiceProvider):
    """Implementation of VoiceProvider for OmniVoice v0.2.1 with prompt caching and CUDA OOM recovery."""

    MODEL_VERSION = "omnivoice-0.2.1"

    def __init__(self):
        super().__init__()
        self.resource_monitor = ResourceMonitor()
        self.emotion_controller = EmotionController()
        self.model = None
        self.tokenizer = None
        self._cache_lock = threading.Lock()
        self._prompt_cache: Dict[Tuple[Any, ...], Any] = {}

    def invalidate_prompt(self, profile_id: str) -> None:
        """Invalidate cached voice-clone prompts for a revoked or updated profile."""
        with self._cache_lock:
            keys = [k for k in self._prompt_cache if k[0] == profile_id]
            for k in keys:
                self._prompt_cache.pop(k, None)

    def clear_prompt_cache(self) -> None:
        """Clear all cached voice-clone prompts."""
        with self._cache_lock:
            self._prompt_cache.clear()

    def preload(self, model_path: Optional[str] = None) -> None:
        """Preload OmniVoice onto CUDA upfront to eliminate first-request cold start (T4.3)."""
        if self.model is not None:
            return
        if not self.resource_monitor.is_gpu_available(model_loaded=False):
            reason = (
                "CUDA GPU unavailable; CPU synthesis is not supported"
                if not torch.cuda.is_available()
                else f"free VRAM below {self.resource_monitor.min_free_vram_gb} GB policy threshold"
            )
            raise ResourceExhaustedError(f"GPU resources insufficient to preload model ({reason}).")

        resolved_path = resolve_omnivoice_model_path(model_path)
        if is_local_weights_required() and not has_local_omnivoice_weights(resolved_path):
            raise ModelLoadingError(
                f"OmniVoice model weights are missing in '{resolved_path}'. "
                "Place licensed CC-BY-NC weights there manually; automatic download is disabled."
            )

        try:
            from omnivoice import OmniVoice

            self.model = OmniVoice.from_pretrained(
                resolved_path,
                torch_dtype=torch.float16,
                device_map="cuda:0",
            )
        except Exception as e:
            if "CUDA out of memory" in str(e):
                raise RuntimeError("CUDA out of memory") from e
            if isinstance(e, ModelLoadingError):
                raise
            raise ModelLoadingError(f"Failed to load OmniVoice model from {resolved_path}: {e}") from e

    @staticmethod
    def _prepare_text_and_controls(
        text: str,
        voice_profile: Dict[str, Any],
        params: Dict[str, Any],
        *,
        allow_emotion_param: bool = False,
        controller: Optional[EmotionController] = None,
    ) -> Tuple[str, Dict[str, Any]]:
        lang_code = params.get("language") or voice_profile.get("language") or "en"
        lang_info = get_language_info(str(lang_code))
        target_text = text
        if params.get("normalize_text"):
            target_text, _ = preprocess_for_synthesis(
                text,
                language=lang_info["code"],
                normalize=True,
                custom_lexicon=params.get("custom_lexicon"),
            )

        extra: Dict[str, Any] = {}
        ov_lang = lang_info.get("omnivoice_name")
        if ov_lang:
            extra["language"] = ov_lang
        elif lang_info["code"] == "ta-en":
            extra["language"] = "Tamil"

        ctrl = controller or EmotionController()
        speed_ratio = params.get("speed_ratio")
        if allow_emotion_param and speed_ratio is None and params.get("speed") is not None:
            speed_ratio = params.get("speed")
        emo_req = (
            params.get("emotion") if params.get("emotion") is not None else params.get("expressive_emotion")
        ) if allow_emotion_param else params.get("expressive_emotion")
        auto_sentiment = bool(params.get("auto_sentiment", False))
        emotion_refs = voice_profile.get("emotion_refs")

        if speed_ratio is not None or emo_req or auto_sentiment:
            plan = ctrl.plan(
                target_text,
                requested_emotion=emo_req,
                requested_speed=speed_ratio,
                auto_sentiment=auto_sentiment,
                available_emotion_refs=emotion_refs if isinstance(emotion_refs, dict) else None,
                strict=True,
            )
            extra["speed"] = plan.speed_factor
            extra["emotion"] = plan.emotion
            if plan.omnivoice_instruct:
                extra["instruct"] = plan.omnivoice_instruct
            if plan.uses_emotion_reference and isinstance(emotion_refs, dict) and plan.emotion in emotion_refs:
                extra["emotion_ref_audio"] = emotion_refs[plan.emotion]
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

        target_text, extra = self._prepare_text_and_controls(
            text,
            voice_profile,
            params,
            allow_emotion_param=False,
            controller=self.emotion_controller,
        )
        run_kwargs: Dict[str, Any] = {}
        if profile_manager is not None:
            run_kwargs["profile_manager"] = profile_manager
        if (
            params.get("language")
            or params.get("speed_ratio") is not None
            or params.get("expressive_emotion")
            or params.get("auto_sentiment")
        ):
            for key in ("language", "speed", "instruct"):
                if key in extra:
                    run_kwargs[key] = extra[key]
            if "emotion_ref_audio" in extra:
                run_kwargs["ref_audio_override"] = extra["emotion_ref_audio"]
                run_kwargs["cache_tag"] = extra.get("emotion")

        # 3. Resource check and OOM recovery
        try:
            model_loaded = self.model is not None
            if not self.resource_monitor.is_gpu_available(model_loaded=model_loaded):
                req_gb = (
                    self.resource_monitor.min_free_vram_loaded_gb
                    if model_loaded
                    else self.resource_monitor.min_free_vram_gb
                )
                reason = (
                    f"CUDA GPU unavailable or free VRAM below {req_gb} GB threshold (CPU synthesis is not supported)"
                    if not torch.cuda.is_available()
                    else f"free VRAM below {req_gb} GB policy threshold (CPU synthesis is not supported)"
                )
                raise ResourceExhaustedError(f"GPU resources insufficient - {reason}")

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

        target_text, extra = self._prepare_text_and_controls(
            text,
            voice_profile,
            p,
            allow_emotion_param=True,
            controller=self.emotion_controller,
        )
        planned_chunks = plan_streaming_chunks(
            target_text,
            first_chunk_max_chars=int(p.get("first_chunk_max_chars", 90)),
            max_chunk_chars=int(p.get("max_chunk_chars", 220)),
            sentence_pause_ms=float(p.get("sentence_pause_ms", 160.0)),
            clause_pause_ms=float(p.get("clause_pause_ms", 80.0)),
        )
        if not planned_chunks:
            raise InvalidInputError("Input text must be non-empty")

        explicit_emo = p.get("emotion") if p.get("emotion") is not None else p.get("expressive_emotion")
        speed_req = p.get("speed_ratio") if p.get("speed_ratio") is not None else p.get("speed")
        auto_sentiment = bool(p.get("auto_sentiment", False))
        emotion_refs = voice_profile.get("emotion_refs") if isinstance(voice_profile.get("emotion_refs"), dict) else None
        controls_active = bool(speed_req is not None or explicit_emo or auto_sentiment)
        clause_plans = (
            self.emotion_controller.plan_clauses(
                [c.text for c in planned_chunks],
                requested_emotion=explicit_emo,
                requested_speed=speed_req,
                auto_sentiment=auto_sentiment,
                available_emotion_refs=emotion_refs,
                strict=True,
            )
            if controls_active
            else None
        )

        use_loudness = bool(p.get("normalize_loudness", False))
        target_dbfs = float(p.get("target_dbfs", -18.0))
        use_pacing = bool(p.get("pacing", True))
        use_watermark = bool(p.get("watermark", False))
        profile_id = voice_profile.get("profile_id")
        cancel_event = p.get("_cancel_event")

        total = len(planned_chunks)
        for idx, seg in enumerate(planned_chunks):
            if cancel_event is not None and cancel_event.is_set():
                raise InvalidInputError("Streaming synthesis cancelled.")
            self._authorize_profile_record(voice_profile, profile_manager=profile_manager)

            model_loaded = self.model is not None
            if not self.resource_monitor.is_gpu_available(model_loaded=model_loaded):
                reason = (
                    "CUDA GPU unavailable or free VRAM below policy threshold (CPU synthesis is not supported)"
                    if not torch.cuda.is_available()
                    else "free VRAM below policy threshold (CPU synthesis is not supported)"
                )
                raise ResourceExhaustedError(f"GPU resources insufficient during streaming synthesis ({reason}).")

            chunk_speed = extra.get("speed")
            chunk_instruct = extra.get("instruct")
            chunk_ref_override = None
            chunk_cache_tag = None
            if clause_plans is not None:
                c_plan = clause_plans[idx]
                chunk_speed = c_plan.speed_factor
                chunk_instruct = c_plan.omnivoice_instruct
                if c_plan.uses_emotion_reference and emotion_refs and c_plan.emotion in emotion_refs:
                    chunk_ref_override = emotion_refs[c_plan.emotion]
                    chunk_cache_tag = c_plan.emotion

            chunk_wav = self._run_inference(
                seg.text,
                voice_profile,
                profile_manager=profile_manager,
                language=extra.get("language"),
                speed=chunk_speed,
                instruct=chunk_instruct,
                ref_audio_override=chunk_ref_override,
                cache_tag=chunk_cache_tag,
            )
            if use_loudness:
                chunk_wav = normalize_loudness(chunk_wav, target_dbfs=target_dbfs)
            if use_pacing and seg.pause_after_ms > 0.0:
                chunk_wav = append_silence_wav(chunk_wav, seg.pause_after_ms)
            if use_watermark:
                chunk_wav, _ = embed_watermark(
                    chunk_wav, profile_id=profile_id, model_version=self.MODEL_VERSION
                )
            yield idx, total, chunk_wav, seg.text

    def synthesize_long(
        self,
        text: str,
        voice_profile: Dict[str, Any],
        params: Optional[Dict[str, Any]] = None,
        profile_manager: Optional[VoiceProfileManager] = None,
        max_chars: int = 2000,
    ) -> bytes:
        """Synthesize up to 2,000 characters by chunking + crossfading safely inside 6 GB VRAM (T4.4)."""
        p = dict(params or {})
        stream_params = dict(p)
        stream_params["watermark"] = False
        chunks = [
            chunk_wav
            for _, _, chunk_wav, _ in self.synthesize_stream(
                text,
                voice_profile,
                params=stream_params,
                profile_manager=profile_manager,
                max_chars=max_chars,
            )
        ]
        combined = crossfade_wav_chunks(chunks, crossfade_ms=float(p.get("crossfade_ms", 40.0)))
        if p.get("normalize_loudness"):
            combined = normalize_loudness(combined, target_dbfs=float(p.get("target_dbfs", -18.0)))
        if p.get("watermark"):
            combined, _ = embed_watermark(
                combined,
                profile_id=voice_profile.get("profile_id"),
                model_version=self.MODEL_VERSION,
            )
        return combined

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

    def _authorize_profile_record(
        self,
        voice_profile: Dict[str, Any],
        profile_manager: Optional[VoiceProfileManager] = None,
    ) -> None:
        """Fail closed on revoked profiles or unverified/malformed third-party spoken consent."""
        if not VoiceProfileManager.is_authorized(voice_profile):
            raise ConsentRevokedError("Voice profile authorization failed.")
        if voice_profile.get("status") == "revoked" or voice_profile.get("consent_status") == "revoked":
            raise ConsentRevokedError("Voice profile consent has been revoked.")

        profile_id = voice_profile.get("profile_id")
        if profile_manager is not None and profile_id:
            try:
                live_meta = profile_manager.get_profile(profile_id)
            except ValueError as exc:
                self.invalidate_prompt(profile_id)
                raise ConsentRevokedError(f"Voice profile {profile_id} no longer exists.") from exc
            if not VoiceProfileManager.is_authorized(live_meta):
                self.invalidate_prompt(profile_id)
                raise ConsentRevokedError("Voice profile authorization failed or has been revoked.")
            if not VoiceProfileManager.is_third_party_consent_satisfied(live_meta):
                self.invalidate_prompt(profile_id)
                raise ConsentRevokedError(
                    "Third-party voice profile requires strict spoken_consent_verified=True."
                )
        elif not VoiceProfileManager.is_third_party_consent_satisfied(voice_profile):
            raise ConsentRevokedError(
                "Third-party voice profile requires strict spoken_consent_verified=True."
            )

    def _run_inference(
        self,
        text: str,
        voice_profile: Dict[str, Any],
        profile_manager: Optional[VoiceProfileManager] = None,
        language: Optional[str] = None,
        speed: Optional[float] = None,
        instruct: Optional[str] = None,
        ref_audio_override: Optional[Any] = None,
        cache_tag: Optional[str] = None,
    ) -> bytes:
        """Run actual inference on OmniVoice model."""
        self._authorize_profile_record(voice_profile, profile_manager=profile_manager)
        profile_id = voice_profile.get("profile_id")

        if profile_id:
            cache_key: Optional[Tuple[Any, ...]] = (
                (profile_id, self.MODEL_VERSION, cache_tag)
                if cache_tag
                else (profile_id, self.MODEL_VERSION)
            )
        else:
            cache_key = None
        with self._cache_lock:
            prompt = self._prompt_cache.get(cache_key) if cache_key else None

        ref_audio = None
        if prompt is None:
            if ref_audio_override is not None:
                if isinstance(ref_audio_override, (str, os.PathLike)):
                    ov_path = Path(ref_audio_override)
                    if ov_path.is_symlink() or not ov_path.is_file():
                        raise InvalidInputError("Invalid or symlinked emotion reference audio path.")
                    if profile_manager is not None:
                        base_dir = Path(profile_manager.storage_dir).resolve(strict=False)
                        resolved_ov = ov_path.resolve(strict=False)
                        if base_dir not in resolved_ov.parents:
                            raise InvalidInputError("Emotion reference audio path escapes profile storage.")
                ref_audio = ref_audio_override
            else:
                ref_audio = self._resolve_reference_audio(voice_profile, profile_manager)

        target_language = language or voice_profile.get("language", "English")
        model_path = resolve_omnivoice_model_path(voice_profile.get("model_path"))

        if self.model is None:
            if is_local_weights_required() and not has_local_omnivoice_weights(model_path):
                raise ModelLoadingError(
                    f"OmniVoice model weights are missing in '{model_path}'. "
                    "Place licensed CC-BY-NC weights there manually; automatic download is disabled."
                )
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
                        with self._cache_lock:
                            self._prompt_cache[cache_key] = prompt

                if profile_manager is not None and profile_id:
                    live_meta_pre_gen = profile_manager.get_profile(profile_id)
                    if not VoiceProfileManager.is_authorized(live_meta_pre_gen):
                        self.invalidate_prompt(profile_id)
                        raise ConsentRevokedError("Voice profile revoked prior to generation.")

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
