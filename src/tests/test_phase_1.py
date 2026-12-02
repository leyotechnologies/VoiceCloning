import os
import sys
import unittest
from abc import ABC

SRC_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from engine.provider.base import VoiceProvider
from engine.exceptions.errors import (
    VoiceEngineError,
    InvalidInputError,
    ResourceExhaustedError,
    ConsentRevokedError,
    ModelLoadingError
)

class TestCoreAbstraction(unittest.TestCase):
    """Test core engine abstractions and exceptions."""

    def test_provider_cannot_be_instantiated(self):
        """Verify VoiceProvider cannot be instantiated directly."""
        with self.assertRaises(TypeError):
            VoiceProvider()

    def test_concrete_provider_instantiation(self):
        """Verify concrete implementation can be instantiated."""
        class ConcreteProvider(VoiceProvider):
            def synthesize(self, text, voice_profile, params): return b""
            def get_supported_languages(self): return ["en"]
            def supports_streaming(self): return False

        provider = ConcreteProvider()
        self.assertIsInstance(provider, VoiceProvider)

    def test_incomplete_provider_instantiation_fails(self):
        """Verify partial implementation fails to instantiate."""
        class IncompleteProvider(VoiceProvider):
            def synthesize(self, text, voice_profile, params): return b""
            # Missing get_supported_languages and supports_streaming

        with self.assertRaises(TypeError):
            IncompleteProvider()

    def test_exception_inheritance(self):
        """Verify exceptions inherit from base VoiceEngineError."""
        for exc_class in [
            InvalidInputError,
            ResourceExhaustedError,
            ConsentRevokedError,
            ModelLoadingError
        ]:
            with self.subTest(exc=exc_class):
                exc = exc_class("test message")
                self.assertIsInstance(exc, VoiceEngineError)
                self.assertIsInstance(exc, Exception)

    def test_exception_raising(self):
        """Verify exceptions can be raised and caught."""
        with self.assertRaises(InvalidInputError):
            raise InvalidInputError("invalid")


if __name__ == "__main__":
    unittest.main()
