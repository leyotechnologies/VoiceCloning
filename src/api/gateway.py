"""API Gateway for VOXORA voice engine synthesis.

Handles POST /synthesize endpoint with request validation,
response contracts (24kHz mono PCM_16 WAV), and standardized
error mapping.
"""

from http import HTTPStatus
import os
import shutil
from typing import Dict, Any, Optional, Tuple

from engine.audio.formats import SUPPORTED_EXPORT_FORMATS
from engine.emotion.controller import SUPPORTED_EMOTIONS
from engine.exceptions.errors import (
    InvalidInputError,
    ResourceExhaustedError,
    ModelLoadingError,
    VoiceEngineError,
)
from engine.provider.omnivoice import OmniVoiceAdapter
from engine.monitor.resource import ResourceMonitor


# ============================================================
# Standardized Error Taxonomy (Machine-Readable)
# ============================================================

ERROR_CODES = {
    "INVALID_INPUT": {
        "http_status": HTTPStatus.BAD_REQUEST,
        "description": "Malformed input: text length, unsupported parameters, "
                       "or missing reference audio.",
    },
    "CONSENT_REQUIRED": {
        "http_status": HTTPStatus.FORBIDDEN,
        "description": "Voice profile consent is required but not provided "
                       "or has been revoked.",
    },
    "CONSENT_REVOKED": {
        "http_status": HTTPStatus.FORBIDDEN,
        "description": "Voice profile consent has been explicitly revoked.",
    },
    "RESOURCE_EXHAUSTED": {
        "http_status": HTTPStatus.TOO_MANY_REQUESTS,
        "description": "GPU VRAM threshold exceeded (>5.5 GB device-wide policy) "
                       "or unsupported CPU fallback.",
    },
    "MODEL_LOADING_FAILED": {
        "http_status": HTTPStatus.INTERNAL_SERVER_ERROR,
        "description": "Failure loading model weights from path.",
    },
    "INFERENCE_FAILED": {
        "http_status": HTTPStatus.INTERNAL_SERVER_ERROR,
        "description": "Runtime failure during model generation.",
    },
}


def map_error_to_response(error: VoiceEngineError, request_id: Optional[str] = None) -> Dict[str, Any]:
    """Map a VoiceEngineError to a standardized error response payload.

    Returns a dict with: error_code, message, http_status, request_id.
    """
    error_name = error.__class__.__name__

    mapping = {
        "InvalidInputError": "INVALID_INPUT",
        "ConsentError": "CONSENT_REQUIRED",
        "ConsentRevokedError": "CONSENT_REVOKED",
        "ResourceExhaustedError": "RESOURCE_EXHAUSTED",
        "ModelLoadingError": "MODEL_LOADING_FAILED",
    }

    code = mapping.get(error_name, "INFERENCE_FAILED")
    info = ERROR_CODES.get(code, ERROR_CODES["INFERENCE_FAILED"])

    payload: Dict[str, Any] = {
        "error_code": code,
        "message": str(error),
        "http_status": info["http_status"],
        "description": info["description"],
    }
    if request_id is not None:
        payload["request_id"] = request_id
    return payload


def normalize_expressive_params(params: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Validate and normalize extended synthesis params for /synthesize/long, /stream, /ws, and /batch."""
    out = dict(params or {})

    fmt = str(out.get("format") or "wav").strip().lower()
    if fmt not in SUPPORTED_EXPORT_FORMATS:
        raise InvalidInputError(
            f"Unsupported output format '{fmt}'. Expected one of {SUPPORTED_EXPORT_FORMATS}."
        )
    if fmt in ("mp3", "opus") and not shutil.which("ffmpeg"):
        raise InvalidInputError(
            f"Format '{fmt}' requires ffmpeg installed on system PATH (not found on this host)."
        )
    out["format"] = fmt

    if out.get("speed_ratio") is not None:
        try:
            sr = float(out["speed_ratio"])
        except (TypeError, ValueError) as exc:
            raise InvalidInputError("speed_ratio must be a number between 0.5 and 2.0.") from exc
        if sr < 0.5 or sr > 2.0:
            raise InvalidInputError("speed_ratio must be between 0.5 and 2.0.")
        out["speed_ratio"] = sr

    raw_emo = out.get("expressive_emotion") if out.get("expressive_emotion") is not None else out.get("emotion")
    if raw_emo is not None:
        emo = str(raw_emo).strip().lower()
        if emo and emo not in SUPPORTED_EMOTIONS:
            raise InvalidInputError(
                f"Unsupported emotion '{raw_emo}'. Expected one of {SUPPORTED_EMOTIONS}."
            )
        if emo:
            out["emotion"] = emo
            out["expressive_emotion"] = emo

    if "auto_sentiment" in out:
        out["auto_sentiment"] = bool(out["auto_sentiment"])
    if "normalize_loudness" in out:
        out["normalize_loudness"] = bool(out["normalize_loudness"])
    return out


def validate_synthesize_request(
    text: str,
    voice_profile: Optional[Dict[str, Any]],
    params: Optional[Dict[str, Any]],
) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    """Validate a synthesize request before passing to OmniVoiceAdapter.

    Returns (error_response, None) if validation fails, or (None, None) if valid.
    """
    # Validate text
    if not text or len(text) == 0:
        return map_error_to_response(InvalidInputError("Input text must be non-empty")), None

    if len(text) > 500:
        return map_error_to_response(
            InvalidInputError("Input text must be less than 500 characters")
        ), None

    # Validate voice_profile is provided
    if voice_profile is None:
        return map_error_to_response(
            InvalidInputError("Voice profile is required")
        ), None

    # Validate unsupported parameters (speed, emotion)
    if params:
        unsupported = [k for k in params if k in ["speed", "emotion"] and params[k] is not None]
        if unsupported:
            return map_error_to_response(
                InvalidInputError(f"Unsupported parameters for OmniVoiceAdapter: {unsupported}")
            ), None

    return None, None


class SynthesizeRequest:
    """Represents a validated synthesize request."""

    def __init__(
        self,
        text: str,
        voice_profile: Dict[str, Any],
        params: Optional[Dict[str, Any]],
        adapter: Optional[OmniVoiceAdapter] = None,
        profile_manager: Optional[Any] = None,
    ):
        self.text = text
        self.voice_profile = voice_profile
        self.params = params or {}
        self.adapter = adapter
        self.profile_manager = profile_manager

    def execute(self) -> Tuple[Optional[Dict[str, Any]], Optional[bytes]]:
        """Execute synthesis, returning (error_response, audio_bytes)."""
        adapter = self.adapter if self.adapter is not None else OmniVoiceAdapter()

        try:
            if self.profile_manager is not None:
                audio_bytes = adapter.synthesize(
                    self.text,
                    self.voice_profile,
                    self.params,
                    profile_manager=self.profile_manager,
                )
            else:
                audio_bytes = adapter.synthesize(self.text, self.voice_profile, self.params)
            return None, audio_bytes
        except VoiceEngineError as e:
            response = map_error_to_response(e)
            return response, None
        except Exception as e:
            # Unexpected error - map to INFERENCE_FAILED
            response = map_error_to_response(
                ModelLoadingError(f"Unexpected inference error: {e}")
            )
            return response, None


class HealthCheckResponse:
    """Response for health check endpoint."""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "status": "healthy",
            "service": "VOXORA Voice Engine",
            "version": "0.2.1",
            "supported_features": {
                "text_validation": True,
                "parameter_filtering": True,
                "audio_contract_24khz_mono_pcm16": True,
                "error_taxonomy": True,
            },
        }


def build_readiness_status(
    *,
    storage_dir: Any,
    model_loaded: bool,
    gpu_available: bool,
    master_key_configured: bool,
    auth_configured: bool,
    is_production: bool,
    model_weights_present: Optional[bool] = None,
    model_dir: Optional[str] = None,
) -> Tuple[int, Dict[str, Any]]:
    """Compute /ready readiness probe status code (200 or 503) and JSON payload."""
    env_name = os.getenv("VOXORA_ENV", "development").strip().lower() or "development"
    storage_writable = False
    try:
        os.makedirs(storage_dir, exist_ok=True)
        storage_writable = os.access(storage_dir, os.W_OK)
    except OSError:
        storage_writable = False

    issues = []
    if not storage_writable:
        issues.append("profile storage directory is not writable")
    if is_production and not master_key_configured:
        issues.append("VOXORA_MASTER_KEY is missing or invalid in production")
    if is_production and not auth_configured:
        issues.append("VOXORA_API_KEYS is not configured in production")
    if os.getenv("VOXORA_PRELOAD_MODEL") == "1" and not model_loaded:
        issues.append("VOXORA_PRELOAD_MODEL=1 is set but OmniVoice model is not loaded")
    if os.getenv("VOXORA_REQUIRE_GPU") == "1" and not gpu_available:
        issues.append("VOXORA_REQUIRE_GPU=1 is set but CUDA GPU is unavailable")

    checks: Dict[str, Any] = {
        "storage_writable": storage_writable,
        "master_key_configured": master_key_configured,
        "auth_configured": auth_configured,
        "model_loaded": model_loaded,
        "gpu_available": gpu_available,
    }
    if model_weights_present is not None:
        checks["model_weights_present"] = bool(model_weights_present)
    if model_dir is not None:
        checks["model_dir"] = str(model_dir)

    ready = len(issues) == 0
    payload = {
        "status": "ready" if ready else "not_ready",
        "ready": ready,
        "service": "VOXORA Voice Engine",
        "env": env_name,
        "checks": checks,
        "issues": issues,
    }
    return (200 if ready else 503), payload


__all__ = [
    "SynthesizeRequest",
    "HealthCheckResponse",
    "ERROR_CODES",
    "map_error_to_response",
    "normalize_expressive_params",
    "build_readiness_status",
    "validate_synthesize_request",
]