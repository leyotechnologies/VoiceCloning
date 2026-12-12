"""VOXORA language front-end package."""

from engine.language.normalizer import (
    apply_pronunciation_lexicon,
    normalize_english_text,
    normalize_tamil_text,
    normalize_text_for_speech,
    preprocess_for_synthesis,
    segment_code_switch,
    transliterate_tanglish_to_tamil,
)
from engine.language.registry import LANGUAGE_REGISTRY, get_language_info, list_languages
from engine.language.rewriter import (
    VALID_REGISTERS,
    BaseTextRewriter,
    GeminiTextRewriter,
    OpenAICompatibleTextRewriter,
    RuleBasedTextRewriter,
    build_text_rewriter,
)

__all__ = [
    "BaseTextRewriter",
    "GeminiTextRewriter",
    "LANGUAGE_REGISTRY",
    "OpenAICompatibleTextRewriter",
    "RuleBasedTextRewriter",
    "VALID_REGISTERS",
    "apply_pronunciation_lexicon",
    "build_text_rewriter",
    "get_language_info",
    "list_languages",
    "normalize_english_text",
    "normalize_tamil_text",
    "normalize_text_for_speech",
    "preprocess_for_synthesis",
    "segment_code_switch",
    "transliterate_tanglish_to_tamil",
]
