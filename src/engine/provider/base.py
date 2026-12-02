from abc import ABC, abstractmethod
from typing import List

class VoiceProvider(ABC):
    """Abstract base class for provider-independent voice synthesis."""

    @abstractmethod
    def synthesize(self, text: str, voice_profile: dict, params: dict) -> bytes:
        """Synthesize text into audio payload."""
        pass

    @abstractmethod
    def get_supported_languages(self) -> List[str]:
        """Return list of supported languages."""
        pass

    @abstractmethod
    def supports_streaming(self) -> bool:
        """Return whether streaming is supported."""
        pass
