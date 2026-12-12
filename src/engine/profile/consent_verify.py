"""Third-party spoken consent verification with server-bound anti-replay challenges (P0-C, T3.2).

Security note / honest limitations:
- Challenge tokens bind a phrase, owner, profile, expiry, and single-use consumption server-side.
- Identical audio SHA-256 rejection prevents verbatim file replay of enrollment or prior clips,
  NOT acoustic liveness detection or anti-deepfake defense.
- Automated phrase CER + speaker cosine similarity provide acoustic/lexical corroboration only,
  NOT legal identity verification (KYC).
"""

from __future__ import annotations

import hashlib
import os
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional, Set, Tuple

from engine.exceptions.errors import ConsentError, InvalidInputError
from evaluation.metrics import compute_text_accuracy

_CHALLENGE_WORDS = [
    "alpha", "beacon", "cobalt", "delta", "emerald", "falcon",
    "harbor", "indigo", "jasper", "kestrel", "lantern", "meadow",
    "nectar", "oracle", "prism", "quartz", "ripple", "summit",
]

DEFAULT_CHALLENGE_TTL_S = 300.0
MAX_PENDING_CHALLENGES = 2000


def _default_challenge_ttl() -> float:
    raw = os.getenv("VOXORA_CONSENT_CHALLENGE_TTL_S", str(DEFAULT_CHALLENGE_TTL_S)).strip()
    try:
        return max(1.0, float(raw))
    except ValueError:
        return DEFAULT_CHALLENGE_TTL_S


def generate_consent_challenge(subject_name: str = "speaker") -> Dict[str, str]:
    """Generate a randomized consent verification statement with unpredictable nonce."""
    code_words = " ".join(secrets.choice(_CHALLENGE_WORDS) for _ in range(4))
    short_nonce = secrets.token_hex(3)
    clean_name = (subject_name or "speaker").strip() or "speaker"
    phrase = f"I {clean_name} consent to voice cloning on VOXORA verification {code_words} {short_nonce}"
    return {"challenge_id": secrets.token_urlsafe(18), "phrase": phrase}


@dataclass
class ChallengeRecord:
    challenge_id: str
    profile_id: Optional[str]
    owner_id: Optional[str]
    subject_name: str
    phrase: str
    created_at: float
    expires_at: float
    state: str = "pending"  # "pending" | "consumed"


class ConsentChallengeStore:
    """Thread-safe, TTL-bounded, single-use spoken-consent challenge registry."""

    def __init__(self, ttl_seconds: Optional[float] = None, max_entries: int = MAX_PENDING_CHALLENGES) -> None:
        self._ttl_override = ttl_seconds
        self._max_entries = max(10, int(max_entries))
        self._lock = threading.Lock()
        self._records: Dict[str, ChallengeRecord] = {}
        self._seen_audio_hashes: Dict[str, Set[str]] = {}

    def _effective_ttl(self, ttl_override: Optional[float] = None) -> float:
        if ttl_override is not None:
            return max(0.01, float(ttl_override))
        if self._ttl_override is not None:
            return max(0.01, float(self._ttl_override))
        return _default_challenge_ttl()

    def _prune_locked(self, now: float) -> None:
        expired = [cid for cid, rec in self._records.items() if rec.expires_at <= now]
        for cid in expired:
            self._records.pop(cid, None)
        while len(self._records) >= self._max_entries:
            oldest = next(iter(self._records))
            self._records.pop(oldest, None)

    def issue_challenge(
        self,
        *,
        profile_id: Optional[str],
        owner_id: Optional[str],
        subject_name: str = "speaker",
        ttl_seconds: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Issue and persist a server-bound single-use challenge."""
        generated = generate_consent_challenge(subject_name=subject_name)
        now = time.time()
        expires_at = now + self._effective_ttl(ttl_seconds)
        rec = ChallengeRecord(
            challenge_id=generated["challenge_id"],
            profile_id=profile_id,
            owner_id=owner_id,
            subject_name=(subject_name or "speaker").strip() or "speaker",
            phrase=generated["phrase"],
            created_at=now,
            expires_at=expires_at,
            state="pending",
        )
        with self._lock:
            self._prune_locked(now)
            self._records[rec.challenge_id] = rec
        return {
            "challenge_id": rec.challenge_id,
            "profile_id": rec.profile_id,
            "phrase": rec.phrase,
            "expires_at": rec.expires_at,
            "expires_in_s": round(max(0.0, rec.expires_at - now), 2),
        }

    def claim_challenge(
        self,
        *,
        challenge_id: str,
        profile_id: str,
        owner_id: Optional[str],
        expected_phrase: Optional[str] = None,
    ) -> ChallengeRecord:
        """Atomically validate and consume a single-use challenge under lock."""
        cid = (challenge_id or "").strip()
        if not cid:
            raise InvalidInputError("challenge_id is required.")

        now = time.time()
        with self._lock:
            rec = self._records.get(cid)
            if rec is None:
                raise InvalidInputError("Unknown or expired consent challenge_id.")

            if rec.expires_at <= now:
                self._records.pop(cid, None)
                raise ConsentError("Spoken consent challenge has expired.")

            if rec.owner_id is not None and rec.owner_id != owner_id:
                raise ConsentError("Consent challenge belongs to a different owner.")
            if rec.owner_id is None and owner_id is not None:
                raise ConsentError("Consent challenge is not bound to the authenticated owner.")

            if not rec.profile_id or rec.profile_id != profile_id:
                raise ConsentError("Consent challenge is not bound to the requested voice profile.")

            if expected_phrase is not None and expected_phrase.strip() != rec.phrase:
                raise InvalidInputError("Submitted expected_phrase does not match the server challenge.")

            if rec.state != "pending":
                raise ConsentError("Spoken consent challenge has already been used.")

            # Mark consumed immediately so concurrent requests with the same challenge_id fail atomically.
            rec.state = "consumed"
            return rec

    def invalidate_profile(self, profile_id: str) -> None:
        """Remove active challenges and replay history when a profile is revoked or deleted."""
        with self._lock:
            stale = [cid for cid, rec in self._records.items() if rec.profile_id == profile_id]
            for cid in stale:
                self._records.pop(cid, None)
            self._seen_audio_hashes.pop(profile_id, None)

    def check_and_record_audio_hash(
        self,
        profile_id: str,
        spoken_wav: bytes,
        enrollment_wav: bytes,
    ) -> Optional[str]:
        """Reject verbatim replay of enrollment WAV or previously submitted consent audio."""
        spoken_hash = hashlib.sha256(spoken_wav).hexdigest()
        enroll_hash = hashlib.sha256(enrollment_wav).hexdigest()
        if spoken_hash == enroll_hash:
            return "Submitted spoken audio is byte-identical to enrollment audio (replay rejected)."
        with self._lock:
            seen = self._seen_audio_hashes.setdefault(profile_id, set())
            if spoken_hash in seen:
                return "Submitted spoken audio was already used in a prior consent attempt (replay rejected)."
            seen.add(spoken_hash)
        return None

    def reset(self) -> None:
        with self._lock:
            self._records.clear()
            self._seen_audio_hashes.clear()


def verify_spoken_consent(
    expected_phrase: str,
    spoken_wav: bytes,
    enrollment_wav: bytes,
    *,
    asr_fn: Callable[[bytes], str],
    similarity_fn: Callable[[bytes, bytes], float],
    min_similarity: float = 0.3832,
    max_cer: float = 0.35,
    reject_exact_replay: bool = True,
) -> Tuple[bool, Dict[str, Any]]:
    """Verify phrase accuracy, biometric similarity, and exact-audio non-replay."""
    replay_reason: Optional[str] = None
    if reject_exact_replay and spoken_wav and enrollment_wav:
        if hashlib.sha256(spoken_wav).hexdigest() == hashlib.sha256(enrollment_wav).hexdigest():
            replay_reason = "Submitted spoken audio matches enrollment audio hash (replay rejected)"

    transcript = (asr_fn(spoken_wav) or "").strip()
    acc = compute_text_accuracy(expected_phrase, transcript)
    sim = float(similarity_fn(spoken_wav, enrollment_wav))

    phrase_ok = acc["cer"] <= max_cer
    speaker_ok = sim >= min_similarity
    passed = phrase_ok and speaker_ok and (replay_reason is None)
    reasons = []
    if replay_reason:
        reasons.append(replay_reason)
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
        "verification_limitations": (
            "Audio hash inequality blocks exact-file replay only; "
            "it is not liveness detection or legal identity verification."
        ),
    }
