"""Core exception definitions for the VOXORA voice engine."""


class VoiceEngineError(Exception):
    """Base exception for all VOXORA engine errors."""
    pass


class InvalidInputError(VoiceEngineError):
    """Raised when input validation fails."""
    pass


class ResourceExhaustedError(VoiceEngineError):
    """Raised when system resources are exhausted."""
    pass


class ConsentRevokedError(VoiceEngineError):
    """Raised when voice profile consent has been revoked."""
    pass


class ModelLoadingError(VoiceEngineError):
    """Raised when model weights fail to load."""
    pass
