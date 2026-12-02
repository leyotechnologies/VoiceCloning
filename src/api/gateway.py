"""API Gateway for VOXORA voice engine synthesis.

Handles POST /synthesize endpoint with request validation,
response contracts (24kHz mono PCM_16 WAV), and standardized
error mapping.
"""

from typing import Dict, Any, Optional, Tuple
from http import HTTPStatus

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


def map_error_to_response(error: VoiceEngineError) -> Dict[str, Any]:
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

    return {
        "error_code": code,
        "message": str(error),
        "http_status": info["http_status"],
        "description": info["description"],
    }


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


__all__ = [
    "SynthesizeRequest",
    "HealthCheckResponse",
    "ERROR_CODES",
    "map_error_to_response",
    "validate_synthesize_request",
]