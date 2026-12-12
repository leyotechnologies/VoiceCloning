"""Pluggable translation & colloquial register rewriter (formal/neutral/casual/slang)."""

from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional

import httpx

from engine.exceptions.errors import InvalidInputError
from engine.language.registry import resolve_language_code

VALID_REGISTERS = ("formal", "neutral", "casual", "slang")


def _validate_rewrite_inputs(text: str, register: str) -> str:
    if not text or not text.strip():
        raise InvalidInputError("Text to rewrite cannot be empty")
    reg = (register or "neutral").strip().lower()
    if reg not in VALID_REGISTERS:
        raise InvalidInputError(f"Unsupported register '{register}'. Must be one of {VALID_REGISTERS}")
    return reg


def _apply_tamil_replacements(text: str, mapping: Dict[str, str]) -> str:
    if not mapping:
        return text
    terms = sorted(mapping.keys(), key=len, reverse=True)
    pattern = re.compile(r"(?<![\u0B80-\u0BFF])(?:" + "|".join(re.escape(t) for t in terms) + r")(?![\u0B80-\u0BFF])")
    return pattern.sub(lambda m: mapping[m.group(0)], text)


def _apply_ascii_replacements(text: str, mapping: Dict[str, str]) -> str:
    if not mapping:
        return text
    low_map = {k.lower(): v for k, v in mapping.items()}
    terms = sorted(low_map.keys(), key=len, reverse=True)
    pattern = re.compile(r"(?<!\w)(?:" + "|".join(re.escape(t) for t in terms) + r")(?!\w)", re.IGNORECASE)

    def _sub(match: re.Match[str]) -> str:
        src = match.group(0)
        rep = low_map[src.lower()]
        if src.isupper() and len(src) > 1:
            return rep.upper()
        if src[0].isupper() and rep and rep[0].islower():
            return rep[0].upper() + rep[1:]
        return rep

    return pattern.sub(_sub, text)


class BaseTextRewriter:
    """Abstract interface for text translation and register adaptation."""

    def rewrite(self, text: str, target_language: str = "ta", register: str = "neutral") -> str:
        raise NotImplementedError


class RuleBasedTextRewriter(BaseTextRewriter):
    """Deterministic offline rewriter for register adaptation and EN/TA/Tanglish cleanup."""

    _FORMAL_REPLACEMENTS_TA: Dict[str, str] = {
        "ஹலோ": "வணக்கம்",
        "ஹாய் பா": "வணக்கம்",
        "ஹாய்": "வணக்கம்",
        "ரொம்ப நன்றி": "மிக்க நன்றி",
        "தேங்க்ஸ்": "மிக்க நன்றி",
        "எப்படி இருக்கீங்க": "தாங்கள் நலமாக இருக்கிறீர்களா",
        "எப்படி இருக்க": "தாங்கள் நலமாக இருக்கிறீர்களா",
        "சாரி": "மன்னிக்கவும்",
        "சாரிங்க": "மன்னிக்கவும்",
        "வரேன்": "வருகிறேன்",
        "போறேன்": "செல்கிறேன்",
        "தெரியல": "தெரியவில்லை",
        "முடியல": "முடியவில்லை",
        "புரியல": "புரியவில்லை",
        "வேணும்": "வேண்டும்",
        "செரி": "சரி",
    }
    _CASUAL_REPLACEMENTS_TA: Dict[str, str] = {
        "வணக்கம்": "ஹலோ",
        "மிக்க நன்றி": "ரொம்ப நன்றி",
        "நன்றி": "ரொம்ப நன்றி",
        "எப்படி இருக்கிறீர்கள்": "எப்படி இருக்கீங்க",
        "தாங்கள் நலமாக இருக்கிறீர்களா": "எப்படி இருக்கீங்க",
        "மன்னிக்கவும்": "சாரிங்க",
        "வருகிறேன்": "வரேன்",
        "செல்கிறேன்": "போறேன்",
        "தெரியவில்லை": "தெரியல",
        "முடியவில்லை": "முடியல",
        "புரியவில்லை": "புரியல",
        "வேண்டும்": "வேணும்",
        "என்ன செய்கிறீர்கள்": "என்ன பண்றீங்க",
    }
    _SLANG_REPLACEMENTS_TA: Dict[str, str] = {
        "வணக்கம்": "ஹாய் பா",
        "ஹலோ": "ஹாய் பா",
        "எப்படி இருக்கிறீர்கள்": "எப்படி இருக்க டா",
        "எப்படி இருக்கீங்க": "எப்படி இருக்க டா",
        "நன்றி": "தேங்க்ஸ் டா",
        "நண்பா": "மச்சி",
        "மிகவும் நன்று": "வேற லெவல்",
        "சரி": "செரி",
        "வாருங்கள்": "வா டா",
        "போங்கள்": "போ டா",
        "என்ன செய்கிறீர்கள்": "என்ன பண்ற டா",
    }

    _FORMAL_REPLACEMENTS_EN: Dict[str, str] = {
        "hi": "Greetings",
        "hey": "Hello",
        "yo": "Hello",
        "thanks": "thank you very much",
        "thx": "thank you",
        "gonna": "going to",
        "wanna": "want to",
        "gotta": "have to",
        "kinda": "kind of",
        "sorta": "sort of",
        "don't": "do not",
        "can't": "cannot",
        "won't": "will not",
        "i'm": "I am",
        "it's": "it is",
        "you're": "you are",
        "we're": "we are",
        "ok": "understood",
        "okay": "understood",
        "yeah": "yes",
        "yep": "yes",
        "nope": "no",
    }
    _CASUAL_REPLACEMENTS_EN: Dict[str, str] = {
        "greetings": "hey",
        "thank you very much": "thanks a lot",
        "thank you": "thanks",
        "do not": "don't",
        "cannot": "can't",
        "will not": "won't",
        "i am": "I'm",
        "it is": "it's",
        "you are": "you're",
        "we are": "we're",
        "understood": "got it",
        "assist": "help",
        "purchase": "buy",
    }
    _SLANG_REPLACEMENTS_EN: Dict[str, str] = {
        "greetings": "yo",
        "hello": "hey there",
        "thank you very much": "big thanks",
        "thank you": "thanks a ton",
        "going to": "gonna",
        "want to": "wanna",
        "have to": "gotta",
        "kind of": "kinda",
        "very good": "awesome",
        "friend": "buddy",
        "yes": "yep",
        "no": "nope",
    }

    _FORMAL_REPLACEMENTS_TANGLISH: Dict[str, str] = {
        "vanakkam": "vanakkam",
        "hey": "vanakkam",
        "hi": "vanakkam",
        "thanks": "nandri",
        "machan": "nanba",
        "machi": "nanba",
    }
    _CASUAL_REPLACEMENTS_TANGLISH: Dict[str, str] = {
        "vanakkam": "hello",
        "eppadi irukkireergal": "eppadi irukkinga",
        "nandri": "romba thanks",
    }
    _SLANG_REPLACEMENTS_TANGLISH: Dict[str, str] = {
        "vanakkam": "hi da",
        "friend": "machan",
        "nanba": "machi",
        "super": "vera level",
        "sari": "seri",
    }

    def rewrite(
        self,
        text: str,
        target_language: str = "ta",
        register: str = "neutral",
        *,
        system_prompt: Optional[str] = None,
    ) -> str:
        del system_prompt  # Deterministic offline rewriter ignores LLM system prompts.
        reg = _validate_rewrite_inputs(text, register)
        lang = resolve_language_code(target_language)
        out = re.sub(r"\s+", " ", text.strip())

        if reg == "neutral":
            return out

        if lang == "ta":
            table = {
                "formal": self._FORMAL_REPLACEMENTS_TA,
                "casual": self._CASUAL_REPLACEMENTS_TA,
                "slang": self._SLANG_REPLACEMENTS_TA,
            }[reg]
            return _apply_tamil_replacements(out, table)

        if lang == "ta-en":
            ta_table = {
                "formal": self._FORMAL_REPLACEMENTS_TA,
                "casual": self._CASUAL_REPLACEMENTS_TA,
                "slang": self._SLANG_REPLACEMENTS_TA,
            }[reg]
            tanglish_table = {
                "formal": self._FORMAL_REPLACEMENTS_TANGLISH,
                "casual": self._CASUAL_REPLACEMENTS_TANGLISH,
                "slang": self._SLANG_REPLACEMENTS_TANGLISH,
            }[reg]
            en_table = {
                "formal": self._FORMAL_REPLACEMENTS_EN,
                "casual": self._CASUAL_REPLACEMENTS_EN,
                "slang": self._SLANG_REPLACEMENTS_EN,
            }[reg]
            combined_ascii = dict(en_table)
            combined_ascii.update(tanglish_table)
            out = _apply_tamil_replacements(out, ta_table)
            return _apply_ascii_replacements(out, combined_ascii)

        en_table = {
            "formal": self._FORMAL_REPLACEMENTS_EN,
            "casual": self._CASUAL_REPLACEMENTS_EN,
            "slang": self._SLANG_REPLACEMENTS_EN,
        }[reg]
        return _apply_ascii_replacements(out, en_table)


class GeminiTextRewriter(BaseTextRewriter):
    """Gemini REST API translator/rewriter backed by GEMINI_API_KEY."""

    DEFAULT_MODEL = "gemini-2.0-flash"

    def __init__(self, api_key: Optional[str] = None, model: str = DEFAULT_MODEL, timeout: float = 15.0) -> None:
        self.api_key = (api_key if api_key is not None else os.getenv("GEMINI_API_KEY", "")).strip()
        self.model = model
        self.timeout = float(timeout)

    def rewrite(
        self,
        text: str,
        target_language: str = "ta",
        register: str = "neutral",
        *,
        system_prompt: Optional[str] = None,
        history: Optional[List[Dict[str, str]]] = None,
    ) -> str:
        reg = _validate_rewrite_inputs(text, register)
        if not self.api_key:
            raise InvalidInputError("GEMINI_API_KEY is not configured")

        sys_prefix = f"{system_prompt.strip()}\n\n" if system_prompt and system_prompt.strip() else ""
        hist_lines: List[str] = []
        for turn in history or []:
            role = str(turn.get("role", "user")).strip().lower()
            content = str(turn.get("content", "")).strip()
            if content and role in ("user", "assistant"):
                hist_lines.append(f"{role}: {content}")
        hist_block = ("\n".join(hist_lines) + "\n\n") if hist_lines else ""

        prompt = (
            f"{sys_prefix}"
            f"Rewrite or translate the following message into natural {target_language} "
            f"using a {reg} spoken tone suitable for text-to-speech. Output only the spoken text.\n\n"
            f"{hist_block}{text}"
        )
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent?key={self.api_key}"
        resp = httpx.post(
            url,
            json={"contents": [{"parts": [{"text": prompt}]}]},
            timeout=self.timeout,
        )
        resp.raise_for_status()
        data = resp.json()
        return data["candidates"][0]["content"]["parts"][0]["text"].strip()


class OpenAICompatibleTextRewriter(BaseTextRewriter):
    """OpenAI-compatible /v1/chat/completions translator/rewriter (OpenAI, Groq, Ollama, vLLM)."""

    DEFAULT_BASE_URL = "https://api.openai.com/v1"
    DEFAULT_MODEL = "gpt-4o-mini"

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        timeout: float = 15.0,
    ) -> None:
        raw_key = (
            api_key
            if api_key is not None
            else (os.getenv("VOXORA_LLM_API_KEY") or os.getenv("OPENAI_API_KEY") or "")
        )
        raw_base = (
            base_url
            if base_url is not None
            else (os.getenv("VOXORA_LLM_BASE_URL") or os.getenv("OPENAI_BASE_URL") or self.DEFAULT_BASE_URL)
        )
        raw_model = (
            model
            if model is not None
            else (os.getenv("VOXORA_LLM_MODEL") or os.getenv("OPENAI_MODEL") or self.DEFAULT_MODEL)
        )
        self.api_key = raw_key.strip()
        self.base_url = raw_base.strip().rstrip("/") or self.DEFAULT_BASE_URL
        self.model = raw_model.strip() or self.DEFAULT_MODEL
        self.timeout = float(timeout)

    def rewrite(
        self,
        text: str,
        target_language: str = "ta",
        register: str = "neutral",
        *,
        system_prompt: Optional[str] = None,
        history: Optional[List[Dict[str, str]]] = None,
    ) -> str:
        reg = _validate_rewrite_inputs(text, register)
        if not self.api_key and "api.openai.com" in self.base_url.lower():
            raise InvalidInputError("OPENAI_API_KEY / VOXORA_LLM_API_KEY is not configured")

        base_instruction = (
            f"Rewrite or translate the user message into natural {target_language} "
            f"using a {reg} spoken tone suitable for text-to-speech. Output only the spoken text."
        )
        sys_msg = (
            f"{system_prompt.strip()}\n\n{base_instruction}"
            if system_prompt and system_prompt.strip()
            else base_instruction
        )
        messages: List[Dict[str, str]] = [{"role": "system", "content": sys_msg}]
        for turn in history or []:
            role = str(turn.get("role", "")).strip().lower()
            content = str(turn.get("content", "")).strip()
            if role in ("user", "assistant") and content:
                messages.append({"role": role, "content": content})
        messages.append({"role": "user", "content": text})

        headers: Dict[str, str] = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        resp = httpx.post(
            f"{self.base_url}/chat/completions",
            headers=headers,
            json={
                "model": self.model,
                "messages": messages,
                "temperature": 0.3,
            },
            timeout=self.timeout,
        )
        resp.raise_for_status()
        data = resp.json()
        choices = data.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            raise InvalidInputError("LLM endpoint returned no completion choices")
        content = (choices[0].get("message") or {}).get("content")
        if not isinstance(content, str) or not content.strip():
            raise InvalidInputError("LLM endpoint returned empty completion text")
        return content.strip()


def build_text_rewriter(provider: Optional[str] = None) -> BaseTextRewriter:
    """Return configured LLM rewriter (OpenAI-compatible or Gemini) or offline RuleBasedTextRewriter."""
    selected = (provider if provider is not None else os.getenv("VOXORA_REWRITER", "")).strip().lower()
    if selected in ("rule", "offline", "rule_based"):
        return RuleBasedTextRewriter()
    if selected in ("openai", "openai_compatible"):
        return OpenAICompatibleTextRewriter()
    if selected == "gemini":
        return GeminiTextRewriter()

    if any(
        os.getenv(var, "").strip()
        for var in ("VOXORA_LLM_API_KEY", "OPENAI_API_KEY", "VOXORA_LLM_BASE_URL", "OPENAI_BASE_URL")
    ):
        return OpenAICompatibleTextRewriter()
    if os.getenv("GEMINI_API_KEY", "").strip():
        return GeminiTextRewriter()
    return RuleBasedTextRewriter()
