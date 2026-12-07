"""Third-party spoken consent verification (random challenge phrase + speaker + transcript match, T3.2)."""

from __future__ import annotations

import secrets
from typing import Any, Callable, Dict, Tuple

from evaluation.metrics import compute_text_accuracy

_CHALLENGE_WORDS = [
    "alpha", "beacon", "cobalt", "delta", "emerald", "falcon",
    "harbor", "indigo", "jasper", "kestrel", "lantern", "meadow",
    "nectar", "oracle", "prism", "quartz", "ripple", "summit",
]


def generate_consent_challenge(subject_name: str = "speaker") -> Dict[str, str]:
    """Return a randomized anti-replay consent statement with nonce words."""
    code_words = " ".join(secrets.choice(_CHALLENGE_WORDS) for _ in range(3))
    clean_name = (subject_name or "speaker").strip() or "speaker"
    phrase = f"I {clean_name} consent to voice cloning on VOXORA verification {code_words}"
    return {"challenge_id": secrets.token_hex(8), "phrase": phrase}


def verify_spoken_consent(
    expected_phrase: str,
    spoken_wav: bytes,
    enrollment_wav: bytes,
    *,
    asr_fn: Callable[[bytes], str],
    similarity_fn: Callable[[bytes, bytes], float],
    min_similarity: float = 0.3832,
    max_cer: float = 0.35,
) -> Tuple[bool, Dict[str, Any]]:
    """Verify both spoken phrase accuracy and speaker voice match against calibrated FAR=1% threshold."""
    transcript = (asr_fn(spoken_wav) or "").strip()
    acc = compute_text_accuracy(expected_phrase, transcript)
    sim = float(similarity_fn(spoken_wav, enrollment_wav))

    phrase_ok = acc["cer"] <= max_cer
    speaker_ok = sim >= min_similarity
    passed = phrase_ok and speaker_ok
    reasons = []
    if not phrase_ok:
        reasons.append(f"Spoken phrase CER {acc['cer']:.2f} exceeded {max_cer:.2f}")
    if not speaker_ok:
        reasons.append(f"Speaker similarity {sim:.3f} below threshold {min_similarity:.3f}")

    return passed, {
        "passed": passed,
        "transcript": transcript,
        "cer": acc["cer"],
        "wer": acc["wer"],
        "speaker_similarity": round(sim, 4),
        "threshold": min_similarity,
        "reasons": reasons,
    }
