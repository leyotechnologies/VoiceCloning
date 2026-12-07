"""Pluggable translation & colloquial register rewriter (formal/neutral/casual/slang)."""

from __future__ import annotations

import os
from typing import Dict, Optional

import httpx

from engine.exceptions.errors import InvalidInputError

VALID_REGISTERS = ("formal", "neutral", "casual", "slang")


class BaseTextRewriter:
    """Abstract interface for text translation and register adaptation."""

    def rewrite(self, text: str, target_language: str = "ta", register: str = "neutral") -> str:
        raise NotImplementedError


class RuleBasedTextRewriter(BaseTextRewriter):
    """Deterministic offline rewriter for register adaptation and basic EN/TA/Tanglish cleanup."""

    _CASUAL_REPLACEMENTS_TA: Dict[str, str] = {
        "வணக்கம்": "ஹலோ",
        "நன்றி": "ரொம்ப நன்றி",
        "எப்படி இருக்கிறீர்கள்": "எப்படி இருக்கீங்க",
    }
    _SLANG_REPLACEMENTS_TA: Dict[str, str] = {
        "வணக்கம்": "ஹாய் பா",
        "எப்படி இருக்கிறீர்கள்": "எப்படி இருக்க டா",
        "சரி": "செரி",
    }
    _FORMAL_REPLACEMENTS_EN: Dict[str, str] = {
        "hi": "Greetings",
        "hey": "Hello",
        "thanks": "Thank you very much",
        "gonna": "going to",
        "wanna": "want to",
    }

    def rewrite(self, text: str, target_language: str = "ta", register: str = "neutral") -> str:
        if not text or not text.strip():
            raise InvalidInputError("Text to rewrite cannot be empty")
        reg = (register or "neutral").strip().lower()
        if reg not in VALID_REGISTERS:
            raise InvalidInputError(f"Unsupported register '{register}'. Must be one of {VALID_REGISTERS}")

        out = text.strip()
        if reg == "casual" and target_language in ("ta", "ta-en"):
            for k, v in self._CASUAL_REPLACEMENTS_TA.items():
                out = out.replace(k, v)
        elif reg == "slang" and target_language in ("ta", "ta-en"):
            for k, v in self._SLANG_REPLACEMENTS_TA.items():
                out = out.replace(k, v)
        elif reg == "formal" and target_language == "en":
            for k, v in self._FORMAL_REPLACEMENTS_EN.items():
                out = out.replace(f" {k} ", f" {v} ")
        return out


class GeminiTextRewriter(BaseTextRewriter):
    """Gemini REST API translator/rewriter backed by GEMINI_API_KEY."""

    DEFAULT_MODEL = "gemini-2.0-flash"

    def __init__(self, api_key: Optional[str] = None, model: str = DEFAULT_MODEL) -> None:
        self.api_key = api_key or os.getenv("GEMINI_API_KEY", "").strip()
        self.model = model

    def rewrite(self, text: str, target_language: str = "ta", register: str = "neutral") -> str:
        if not text or not text.strip():
            raise InvalidInputError("Text to rewrite cannot be empty")
        reg = (register or "neutral").strip().lower()
        if reg not in VALID_REGISTERS:
            raise InvalidInputError(f"Unsupported register '{register}'. Must be one of {VALID_REGISTERS}")
        if not self.api_key:
            raise InvalidInputError("GEMINI_API_KEY is not configured")

        prompt = (
            f"Rewrite or translate the following message into natural {target_language} "
            f"using a {reg} spoken tone suitable for text-to-speech. Output only the spoken text.\n\n{text}"
        )
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent?key={self.api_key}"
        resp = httpx.post(
            url,
            json={"contents": [{"parts": [{"text": prompt}]}]},
            timeout=15.0,
        )
        resp.raise_for_status()
        data = resp.json()
        return data["candidates"][0]["content"]["parts"][0]["text"].strip()


def build_text_rewriter() -> BaseTextRewriter:
    """Return GeminiTextRewriter if GEMINI_API_KEY is present, otherwise deterministic fallback."""
    if os.getenv("GEMINI_API_KEY", "").strip():
        return GeminiTextRewriter()
    return RuleBasedTextRewriter()
