"""Language registry mapping VOXORA support tiers over OmniVoice's 600+ language base."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

# Tier definitions:
# - focus_primary: Core VOXORA target languages (en, ta, ta-en/tanglish)
# - experimental: Supported by OmniVoice v0.2.1 base weights, pending local benchmark (T2.8)
LANGUAGE_REGISTRY: Dict[str, Dict[str, Any]] = {
    "ta": {
        "code": "ta",
        "name": "Tamil",
        "omnivoice_name": "Tamil",
        "tier": "tier1_focus",
        "validation_status": "synthetic_n1_only_pending_asr_and_human_eval",
        "supports_normalizer": True,
        "supports_transliteration": False,
    },
    "en": {
        "code": "en",
        "name": "English",
        "omnivoice_name": "English",
        "tier": "tier1_focus",
        "validation_status": "verified_n1_wer0_and_20spk_sim",
        "supports_normalizer": True,
        "supports_transliteration": False,
    },
    "ta-en": {
        "code": "ta-en",
        "name": "Tanglish (Tamil-English Code-Switch)",
        "omnivoice_name": None,
        "tier": "tier1_focus",
        "validation_status": "frontend_rule_tested_pending_audio_eval",
        "supports_normalizer": True,
        "supports_transliteration": True,
    },
    "hi": {"code": "hi", "name": "Hindi", "omnivoice_name": "Hindi", "tier": "experimental", "validation_status": "untested_omnivoice_base", "supports_normalizer": False, "supports_transliteration": False},
    "te": {"code": "te", "name": "Telugu", "omnivoice_name": "Telugu", "tier": "experimental", "validation_status": "untested_omnivoice_base", "supports_normalizer": False, "supports_transliteration": False},
    "ml": {"code": "ml", "name": "Malayalam", "omnivoice_name": "Malayalam", "tier": "experimental", "validation_status": "untested_omnivoice_base", "supports_normalizer": False, "supports_transliteration": False},
    "kn": {"code": "kn", "name": "Kannada", "omnivoice_name": "Kannada", "tier": "experimental", "validation_status": "untested_omnivoice_base", "supports_normalizer": False, "supports_transliteration": False},
    "bn": {"code": "bn", "name": "Bengali", "omnivoice_name": "Bengali", "tier": "experimental", "validation_status": "untested_omnivoice_base", "supports_normalizer": False, "supports_transliteration": False},
    "mr": {"code": "mr", "name": "Marathi", "omnivoice_name": "Marathi", "tier": "experimental", "validation_status": "untested_omnivoice_base", "supports_normalizer": False, "supports_transliteration": False},
    "es": {"code": "es", "name": "Spanish", "omnivoice_name": "Spanish", "tier": "experimental", "validation_status": "untested_omnivoice_base", "supports_normalizer": False, "supports_transliteration": False},
    "fr": {"code": "fr", "name": "French", "omnivoice_name": "French", "tier": "experimental", "validation_status": "untested_omnivoice_base", "supports_normalizer": False, "supports_transliteration": False},
    "de": {"code": "de", "name": "German", "omnivoice_name": "German", "tier": "experimental", "validation_status": "untested_omnivoice_base", "supports_normalizer": False, "supports_transliteration": False},
    "ar": {"code": "ar", "name": "Arabic", "omnivoice_name": "Arabic", "tier": "experimental", "validation_status": "untested_omnivoice_base", "supports_normalizer": False, "supports_transliteration": False},
    "zh": {"code": "zh", "name": "Chinese (Mandarin)", "omnivoice_name": "Chinese", "tier": "experimental", "validation_status": "untested_omnivoice_base", "supports_normalizer": False, "supports_transliteration": False},
    "ja": {"code": "ja", "name": "Japanese", "omnivoice_name": "Japanese", "tier": "experimental", "validation_status": "untested_omnivoice_base", "supports_normalizer": False, "supports_transliteration": False},
    "ko": {"code": "ko", "name": "Korean", "omnivoice_name": "Korean", "tier": "experimental", "validation_status": "untested_omnivoice_base", "supports_normalizer": False, "supports_transliteration": False},
}

_ALIASES: Dict[str, str] = {
    "english": "en",
    "tamil": "ta",
    "tanglish": "ta-en",
    "hindi": "hi",
    "telugu": "te",
    "malayalam": "ml",
    "kannada": "kn",
    "bengali": "bn",
    "marathi": "mr",
    "spanish": "es",
    "french": "fr",
    "german": "de",
    "arabic": "ar",
    "chinese": "zh",
    "japanese": "ja",
    "korean": "ko",
}


def resolve_language_code(lang: Optional[str]) -> str:
    if not lang:
        return "en"
    key = lang.strip().lower()
    if key in LANGUAGE_REGISTRY:
        return key
    if key in _ALIASES:
        return _ALIASES[key]
    return key


def get_language_info(lang: str) -> Dict[str, Any]:
    code = resolve_language_code(lang)
    if code in LANGUAGE_REGISTRY:
        return dict(LANGUAGE_REGISTRY[code])
    return {
        "code": code,
        "name": code,
        "omnivoice_name": None,
        "tier": "unsupported",
        "validation_status": "unsupported",
        "supports_normalizer": False,
        "supports_transliteration": False,
    }


def list_languages() -> Dict[str, Any]:
    items: List[Dict[str, Any]] = [dict(v) for v in LANGUAGE_REGISTRY.values()]
    return {
        "tier1_focus": [x["code"] for x in items if x["tier"] == "tier1_focus"],
        "experimental": [x["code"] for x in items if x["tier"] == "experimental"],
        "omnivoice_base_total": "600+ language codes declared in OmniVoice v0.2.1 model card",
        "languages": items,
    }
