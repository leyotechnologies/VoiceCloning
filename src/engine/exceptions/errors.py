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


class ConsentError(VoiceEngineError):
    """Raised when voice profile consent is missing or invalid."""
    pass


class ConsentRevokedError(ConsentError):
    """Raised when voice profile consent has been revoked."""
    pass


class ProfileEncryptionError(VoiceEngineError):
    """Raised when profile encryption key or ciphertext verification fails."""
    pass


class ModelLoadingError(VoiceEngineError):
    """Raised when model weights fail to load."""
    pass
