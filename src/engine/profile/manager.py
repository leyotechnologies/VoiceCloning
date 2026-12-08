"""Voice Profile Manager for encrypted, consent-enforced voice profile management."""

from __future__ import annotations

import hashlib
import io
import json
import os
import secrets
import sys
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

import numpy as np
import soundfile as sf
import torch

from engine.audio.qc import check_enrollment_quality, compute_audio_qc
from engine.audio.validation import WAV_FORMAT_IEEE_FLOAT, WAV_FORMAT_PCM, validate_wav_bytes
from engine.exceptions.errors import (
    ConsentError,
    ConsentRevokedError,
    InvalidInputError,
    ProfileEncryptionError,
)
from engine.profile.storage import SecureStorage

MIN_DURATION_SECONDS = 5.0
MAX_DURATION_SECONDS = 60.0
MIN_SAMPLE_RATE = 16000
MAX_CLIPPING_RATIO = 0.01


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class VoiceProfileManager:
    """Manages encrypted voice profiles, explicit consent, revocation, and audit logs."""

    STATUS_ACTIVE = "active"
    STATUS_REVOKED = "revoked"
    CONSENT_STATUS_ACTIVE = "active"
    CONSENT_STATUS_REVOKED = "revoked"
    VALID_SUBJECT_TYPES = ("self", "third_party")

    def __init__(
        self,
        storage_dir: Union[str, Path] = "storage/profiles",
        embedding_fn: Optional[Callable[[np.ndarray, int], np.ndarray]] = None,
        on_revoke: Optional[Callable[[str], None]] = None,
    ):
        self.storage_dir = Path(storage_dir)
        self.storage = SecureStorage(self.storage_dir)
        self._embedding_fn = embedding_fn
        self._scorer = None
        self._locks_guard = threading.Lock()
        self._profile_locks: Dict[str, threading.RLock] = {}
        self._audit_lock = threading.Lock()
        self._on_revoke_callbacks: List[Callable[[str], None]] = []
        if on_revoke is not None:
            self._on_revoke_callbacks.append(on_revoke)
        self._ensure_storage_structure()

    def _profile_lock(self, profile_id: str) -> threading.RLock:
        with self._locks_guard:
            lock = self._profile_locks.get(profile_id)
            if lock is None:
                lock = threading.RLock()
                self._profile_locks[profile_id] = lock
            return lock

    def register_revoke_callback(self, callback: Callable[[str], None]) -> None:
        if callback not in self._on_revoke_callbacks:
            self._on_revoke_callbacks.append(callback)

    def _ensure_storage_structure(self) -> None:
        self.storage._assert_not_symlink(self.storage_dir)
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        audit_path = self.storage_dir / "audit.jsonl"
        if audit_path.exists():
            self.storage._assert_not_symlink(audit_path)

    def _append_audit(
        self, event: str, profile_id: str, outcome: str, detail: Optional[str] = None
    ) -> None:
        """Append a non-sensitive JSONL audit record (no raw audio, text, or keys)."""
        self._ensure_storage_structure()
        audit_path = (self.storage_dir.resolve(strict=False) / "audit.jsonl")
        self.storage._assert_not_symlink(audit_path)
        entry: Dict[str, Any] = {
            "event": event,
            "profile_id": profile_id,
            "utc_time": _utc_iso(),
            "outcome": outcome,
        }
        if detail:
            entry["detail"] = detail
        with self._audit_lock:
            with open(audit_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    @staticmethod
    def _generate_profile_id() -> str:
        # token_urlsafe(16) returns 22 chars matching ^[A-Za-z0-9_-]{16,64}$
        return secrets.token_urlsafe(16)

    @staticmethod
    def _validate_consent(consent: Any) -> Dict[str, Any]:
        if not isinstance(consent, dict):
            raise ConsentError(
                "Explicit consent dictionary is required (subject_type, statement_version, scope)."
            )
        if consent.get("granted") is False:
            raise ConsentError("Consent must be explicitly granted (granted=True).")

        subject_type = consent.get("subject_type")
        if subject_type not in VoiceProfileManager.VALID_SUBJECT_TYPES:
            raise ConsentError(
                f"Invalid subject_type: expected one of {VoiceProfileManager.VALID_SUBJECT_TYPES}."
            )

        statement_version = consent.get("statement_version")
        if not isinstance(statement_version, str) or not statement_version.strip():
            raise ConsentError("statement_version must be a non-empty string.")

        scope = consent.get("scope")
        if (
            not isinstance(scope, list)
            or len(scope) == 0
            or not all(isinstance(item, str) and item.strip() for item in scope)
        ):
            raise ConsentError("scope must be a non-empty list of strings.")

        notes = consent.get("notes", "")
        if notes is None:
            notes = ""
        if not isinstance(notes, str):
            raise ConsentError("notes must be a string.")

        return {
            "consent_id": str(uuid.uuid4()),
            "subject_type": subject_type,
            "statement_version": statement_version.strip(),
            "scope": [s.strip() for s in scope],
            "granted_at": _utc_iso(),
            "revoked_at": None,
            "notes": notes,
        }

    @staticmethod
    def _load_and_validate_audio(
        audio_bytes_or_path: Union[bytes, bytearray, str, os.PathLike],
    ) -> Tuple[bytes, np.ndarray, int, float]:
        if isinstance(audio_bytes_or_path, (str, os.PathLike)):
            audio_path = Path(audio_bytes_or_path)
            if audio_path.is_symlink():
                raise InvalidInputError("Symlinks are not allowed for reference audio paths.")
            if not audio_path.is_file():
                raise InvalidInputError(f"Reference audio file not found: {audio_path}")
            raw_bytes = audio_path.read_bytes()
        elif isinstance(audio_bytes_or_path, (bytes, bytearray)):
            raw_bytes = bytes(audio_bytes_or_path)
        else:
            raise InvalidInputError("audio_bytes_or_path must be bytes or a file path.")

        if not raw_bytes:
            raise InvalidInputError("Reference audio payload is empty.")

        if raw_bytes[:4] == b"RIFF":
            validate_wav_bytes(
                raw_bytes,
                allowed_formats=(WAV_FORMAT_PCM, WAV_FORMAT_IEEE_FLOAT),
            )

        try:
            data, sample_rate = sf.read(io.BytesIO(raw_bytes), dtype="float32")
        except Exception as exc:
            raise InvalidInputError(f"Failed to decode reference audio: {exc}") from exc

        if sample_rate < MIN_SAMPLE_RATE:
            raise InvalidInputError(
                f"Reference audio sample rate {sample_rate} Hz is below minimum {MIN_SAMPLE_RATE} Hz."
            )

        if data.ndim > 1:
            if data.shape[1] < 1:
                raise InvalidInputError("Reference audio has zero channels.")
            mono = np.mean(data, axis=1, dtype=np.float32)
        else:
            mono = data.astype(np.float32, copy=False)

        if mono.size == 0 or not np.isfinite(mono).all():
            raise InvalidInputError("Reference audio contains empty or non-finite samples.")

        duration_s = float(mono.shape[0] / sample_rate)
        if duration_s < MIN_DURATION_SECONDS or duration_s > MAX_DURATION_SECONDS:
            raise InvalidInputError(
                f"Reference audio duration {duration_s:.2f}s must be between "
                f"{MIN_DURATION_SECONDS:.0f}s and {MAX_DURATION_SECONDS:.0f}s."
            )

        clipping_ratio = float(np.mean(np.abs(mono) >= 0.999))
        if clipping_ratio > MAX_CLIPPING_RATIO:
            raise InvalidInputError(
                f"Reference audio is clipped (clipping ratio {clipping_ratio:.2%} > {MAX_CLIPPING_RATIO:.0%})."
            )

        qc = compute_audio_qc((mono, int(sample_rate)))
        qc_ok, qc_reasons = check_enrollment_quality(
            qc,
            min_duration_s=MIN_DURATION_SECONDS,
            max_duration_s=MAX_DURATION_SECONDS,
            min_sample_rate=MIN_SAMPLE_RATE,
            max_clipping_ratio=MAX_CLIPPING_RATIO,
        )
        if not qc_ok:
            raise InvalidInputError(f"Enrollment audio quality check failed: {'; '.join(qc_reasons)}")

        buf = io.BytesIO()
        sf.write(buf, mono, sample_rate, format="WAV", subtype="PCM_16")
        canonical_wav_bytes = buf.getvalue()
        return canonical_wav_bytes, mono, int(sample_rate), duration_s, qc.to_dict()

    def _compute_embedding(self, mono: np.ndarray, sample_rate: int) -> np.ndarray:
        if self._embedding_fn is not None:
            vec = np.asarray(self._embedding_fn(mono, sample_rate), dtype=np.float32).reshape(-1)
            return vec

        if self._scorer is None:
            repo_root = str(Path(__file__).resolve().parents[3])
            if repo_root not in sys.path:
                sys.path.insert(0, repo_root)
            from evaluation.speaker_sim import SpeakerSimilarityScorer

            self._scorer = SpeakerSimilarityScorer(local_files_only=True)

        emb_tensor = self._scorer.extract_embedding_from_array(mono, sample_rate)
        return emb_tensor.detach().cpu().numpy().astype(np.float32).reshape(-1)

    def register_profile(
        self,
        audio_bytes_or_path: Union[bytes, bytearray, str, os.PathLike],
        name: str,
        consent: Dict[str, Any],
        profile_id: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        owner_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Validate, encrypt, and register a new voice profile with explicit consent."""
        if not isinstance(name, str) or not name.strip():
            raise InvalidInputError("Profile name must be a non-empty string.")

        pid = profile_id or self._generate_profile_id()
        self.storage.validate_profile_id(pid)

        if self.storage.profile_exists(pid):
            raise InvalidInputError(f"Profile already exists: {pid}")

        max_cap = int(os.getenv("VOXORA_MAX_PROFILES_PER_USER", "0") or 0)
        if max_cap > 0:
            existing = self.search_profiles(owner_id=owner_id, active_only=True)
            if len(existing) >= max_cap:
                raise InvalidInputError(f"Profile limit reached ({max_cap} active profiles max).")

        # Fail fast if master encryption key is missing/invalid before creating artifacts
        self.storage.load_master_key()

        consent_record = self._validate_consent(consent)
        is_third_party = consent_record["subject_type"] == "third_party"
        canonical_wav, mono, sample_rate, duration_s, audio_qc = self._load_and_validate_audio(
            audio_bytes_or_path
        )
        audio_sha256 = hashlib.sha256(canonical_wav).hexdigest()
        embedding_vec = self._compute_embedding(mono, sample_rate)
        embedding_payload = json.dumps(
            {
                "dim": int(embedding_vec.shape[0]),
                "dtype": "float32",
                "vector": embedding_vec.tolist(),
            }
        ).encode("utf-8")

        meta_record: Dict[str, Any] = {
            "profile_id": pid,
            "name": name.strip(),
            "owner_id": owner_id,
            "is_primary_active": False,
            "status": self.STATUS_ACTIVE,
            "consent_status": self.CONSENT_STATUS_ACTIVE,
            "consent_id": consent_record["consent_id"],
            "subject_type": consent_record["subject_type"],
            "third_party": is_third_party,
            "spoken_consent_verified": False if is_third_party else None,
            "reference_audio_hash": audio_sha256,
            "embedding_dim": int(embedding_vec.shape[0]),
            "sample_rate": sample_rate,
            "duration_seconds": round(duration_s, 3),
            "audio_qc": audio_qc,
            "created_at": consent_record["granted_at"],
            "revoked_at": None,
            "pending_deletion": False,
        }
        if metadata:
            for k, v in metadata.items():
                if k not in meta_record:
                    meta_record[k] = v

        self.storage.ensure_profile_dir(pid)
        self.storage.store_encrypted_audio(pid, canonical_wav)
        self.storage.store_encrypted_embedding(pid, embedding_payload)
        self.storage.write_json(pid, self.storage.CONSENT_FILE, consent_record)
        self.storage.write_json(pid, self.storage.META_FILE, meta_record)

        self._append_audit("register_profile", pid, "success")
        return meta_record

    def get_profile(self, profile_id: str) -> Dict[str, Any]:
        """Return profile metadata (including revoked profiles with status='revoked')."""
        self.storage.validate_profile_id(profile_id)
        meta = self.storage.read_json(profile_id, self.storage.META_FILE)
        if meta is None:
            raise ValueError(f"Profile not found: {profile_id}")
        return meta

    def get_consent(self, profile_id: str) -> Dict[str, Any]:
        self.storage.validate_profile_id(profile_id)
        consent = self.storage.read_json(profile_id, self.storage.CONSENT_FILE)
        if consent is None:
            raise ValueError(f"Consent record not found: {profile_id}")
        return consent

    @staticmethod
    def is_third_party_consent_satisfied(voice_profile: Optional[Dict[str, Any]]) -> bool:
        """Require strict boolean spoken_consent_verified is True for third-party profiles."""
        if not voice_profile:
            return False
        is_third_party = (
            bool(voice_profile.get("third_party"))
            or str(voice_profile.get("subject_type") or "").strip().lower() == "third_party"
        )
        if not is_third_party:
            return True
        verified = voice_profile.get("spoken_consent_verified")
        return type(verified) is bool and verified is True

    @staticmethod
    def is_authorized(voice_profile: Optional[Dict[str, Any]]) -> bool:
        """Check if a voice profile dictionary is authorized for synthesis."""
        if not voice_profile:
            return False
        if voice_profile.get("pending_deletion") is True:
            return False
        status = voice_profile.get("status")
        consent_status = voice_profile.get("consent_status")
        if status == "revoked" or consent_status == "revoked":
            return False
        return status == "active" or consent_status in ("active", "authorized")

    def load_reference_audio(self, profile_id: str) -> bytes:
        """Decrypt and integrity-verify reference WAV bytes; raise ConsentRevokedError if revoked."""
        with self._profile_lock(profile_id):
            meta = self.get_profile(profile_id)
            if not self.is_authorized(meta):
                self._append_audit("load_reference_audio", profile_id, "denied_revoked")
                raise ConsentRevokedError(f"Consent for profile {profile_id} has been revoked.")

            audio_bytes = self.storage.load_encrypted_audio(profile_id)
            actual_hash = hashlib.sha256(audio_bytes).hexdigest()
            if actual_hash != meta.get("reference_audio_hash"):
                raise ProfileEncryptionError(
                    f"Reference audio integrity hash mismatch for profile {profile_id}."
                )
            return audio_bytes

    def load_reference_waveform(self, profile_id: str) -> Tuple[torch.Tensor, int]:
        """Decrypt reference audio into an in-memory (1 x T float32 tensor, sample_rate) tuple."""
        audio_bytes = self.load_reference_audio(profile_id)
        data, sr = sf.read(io.BytesIO(audio_bytes), dtype="float32")
        if data.ndim > 1:
            data = np.mean(data, axis=1, dtype=np.float32)
        tensor = torch.from_numpy(np.ascontiguousarray(data)).unsqueeze(0)
        return tensor, int(sr)

    def load_embedding(self, profile_id: str) -> np.ndarray:
        """Decrypt speaker embedding; raise ConsentRevokedError if revoked."""
        with self._profile_lock(profile_id):
            meta = self.get_profile(profile_id)
            if not self.is_authorized(meta):
                raise ConsentRevokedError(f"Consent for profile {profile_id} has been revoked.")
            raw = self.storage.load_encrypted_embedding(profile_id)
            payload = json.loads(raw.decode("utf-8"))
            return np.asarray(payload["vector"], dtype=np.float32)

    def revoke_consent(self, profile_id: str) -> bool:
        """Persist revoked status first, invalidate caches, then delete encrypted biometrics."""
        try:
            self.storage.validate_profile_id(profile_id)
        except InvalidInputError:
            return False

        with self._profile_lock(profile_id):
            try:
                meta = self.get_profile(profile_id)
            except (ValueError, InvalidInputError):
                return False

            revoked_at = _utc_iso()
            # Step 1: persist revoked + pending_deletion=True BEFORE deleting files
            meta["status"] = self.STATUS_REVOKED
            meta["consent_status"] = self.CONSENT_STATUS_REVOKED
            meta["revoked_at"] = revoked_at
            meta["pending_deletion"] = True
            meta["is_primary_active"] = False
            meta["spoken_consent_verified"] = False
            self.storage.write_json(profile_id, self.storage.META_FILE, meta)

            consent = self.storage.read_json(profile_id, self.storage.CONSENT_FILE)
            if consent is not None:
                consent["revoked_at"] = revoked_at
                if isinstance(consent.get("spoken_verification"), dict):
                    consent["spoken_verification"]["verified"] = False
                self.storage.write_json(profile_id, self.storage.CONSENT_FILE, consent)

            # Step 2: invalidate any cached prompts
            for cb in self._on_revoke_callbacks:
                cb(profile_id)

            # Step 3: delete encrypted audio & embedding
            deleted = self.storage.delete_profile_artifacts(profile_id)
            if deleted:
                meta["pending_deletion"] = False
                self.storage.write_json(profile_id, self.storage.META_FILE, meta)
                self._append_audit("revoke_consent", profile_id, "success")
                return True

            self._append_audit("revoke_consent", profile_id, "pending_deletion")
            return False

    def retry_deletion(self, profile_id: str) -> bool:
        """Retry deleting biometric artifacts for a revoked profile with pending_deletion=True."""
        with self._profile_lock(profile_id):
            meta = self.get_profile(profile_id)
            if meta.get("status") != self.STATUS_REVOKED:
                raise InvalidInputError(f"Profile {profile_id} is not revoked.")

            deleted = self.storage.delete_profile_artifacts(profile_id)
            if deleted:
                meta["pending_deletion"] = False
                self.storage.write_json(profile_id, self.storage.META_FILE, meta)
                self._append_audit("retry_deletion", profile_id, "success")
                return True

            self._append_audit("retry_deletion", profile_id, "pending_deletion")
            return False

    def retry_pending_deletions(self) -> Dict[str, bool]:
        """Retry deletion across all revoked profiles marked pending_deletion=True."""
        results: Dict[str, bool] = {}
        for pid in self.list_profiles():
            meta = self.get_profile(pid)
            if meta.get("status") == self.STATUS_REVOKED and meta.get("pending_deletion"):
                results[pid] = self.retry_deletion(pid)
        return results

    def get_audit_hash(self, profile_id: str) -> Optional[str]:
        try:
            return self.get_profile(profile_id).get("reference_audio_hash")
        except (ValueError, InvalidInputError):
            return None

    def list_profiles(self) -> List[str]:
        return self.storage.list_profile_ids()

    def search_profiles(
        self,
        query: Optional[str] = None,
        owner_id: Optional[str] = None,
        active_only: bool = False,
    ) -> List[Dict[str, Any]]:
        """Search profiles by substring name/id, owner_id, and active state."""
        q_low = query.strip().lower() if query else None
        results: List[Dict[str, Any]] = []
        for pid in self.list_profiles():
            meta = self.get_profile(pid)
            if owner_id is not None and meta.get("owner_id") != owner_id:
                continue
            if active_only and meta.get("status") != self.STATUS_ACTIVE:
                continue
            if q_low and q_low not in meta.get("name", "").lower() and q_low not in pid.lower():
                continue
            results.append(meta)
        return results

    def rename_profile(self, profile_id: str, new_name: str) -> Dict[str, Any]:
        if not isinstance(new_name, str) or not new_name.strip():
            raise InvalidInputError("New profile name must be a non-empty string.")
        meta = self.get_profile(profile_id)
        meta["name"] = new_name.strip()
        self.storage.write_json(profile_id, self.storage.META_FILE, meta)
        self._append_audit("rename_profile", profile_id, "success")
        return meta

    def set_active_profile(self, profile_id: str, active: bool = True) -> Dict[str, Any]:
        meta = self.get_profile(profile_id)
        if active and not self.is_authorized(meta):
            raise ConsentRevokedError(f"Cannot activate revoked profile {profile_id}.")
        owner = meta.get("owner_id")
        if active:
            for other_id in self.list_profiles():
                if other_id == profile_id:
                    continue
                other = self.get_profile(other_id)
                if owner is not None and other.get("owner_id") != owner:
                    continue
                if other.get("is_primary_active"):
                    other["is_primary_active"] = False
                    self.storage.write_json(other_id, self.storage.META_FILE, other)
        meta["is_primary_active"] = bool(active)
        self.storage.write_json(profile_id, self.storage.META_FILE, meta)
        self._append_audit("set_active_profile", profile_id, "success")
        return meta

    def export_profile(self, profile_id: str) -> Dict[str, Any]:
        """Export non-sensitive metadata, consent record, and audit history for GDPR/DPDP portability."""
        meta = self.get_profile(profile_id)
        consent = self.get_consent(profile_id)
        audit_path = self.storage_dir.resolve(strict=False) / "audit.jsonl"
        events: List[Dict[str, Any]] = []
        if audit_path.is_file():
            for line in audit_path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                row = json.loads(line)
                if row.get("profile_id") == profile_id:
                    events.append(row)
        payload = {
            "exported_at": _utc_iso(),
            "profile": meta,
            "consent": consent,
            "audit_events": events,
        }
        payload["export_sha256"] = hashlib.sha256(
            json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        self._append_audit("export_profile", profile_id, "success")
        return payload

    def build_deletion_receipt(self, profile_id: str, deleted_artifacts: bool) -> Dict[str, Any]:
        """Generate a verifiable deletion receipt after revocation/deletion."""
        meta = self.get_profile(profile_id)
        receipt = {
            "receipt_id": str(uuid.uuid4()),
            "profile_id": profile_id,
            "status": meta.get("status"),
            "revoked_at": meta.get("revoked_at"),
            "issued_at": _utc_iso(),
            "artifacts_removed": bool(deleted_artifacts),
            "pending_deletion": bool(meta.get("pending_deletion")),
        }
        receipt["receipt_sha256"] = hashlib.sha256(
            json.dumps(receipt, sort_keys=True).encode("utf-8")
        ).hexdigest()
        return receipt

    def rotate_master_key(self, old_key_b64: str, new_key_b64: str) -> Dict[str, Any]:
        """Rotate AES-256-GCM master key across all active profiles (T3.5)."""
        rotated: List[str] = []
        skipped_revoked: List[str] = []
        for pid in self.list_profiles():
            meta = self.get_profile(pid)
            if meta.get("status") != self.STATUS_ACTIVE:
                skipped_revoked.append(pid)
                continue
            if self.storage.reencrypt_profile_artifacts(pid, old_key_b64, new_key_b64):
                rotated.append(pid)
                self._append_audit("rotate_master_key", pid, "success")
        return {"rotated": rotated, "skipped_revoked": skipped_revoked}

    def record_spoken_consent_verification(
        self,
        profile_id: str,
        *,
        challenge_id: str,
        speaker_similarity: float,
        cer: float,
    ) -> Dict[str, Any]:
        """Persist passed spoken-consent verification in meta.json and consent.json."""
        with self._profile_lock(profile_id):
            meta = self.get_profile(profile_id)
            if not self.is_authorized(meta):
                raise ConsentRevokedError(f"Consent for profile {profile_id} has been revoked.")

            verified_at = _utc_iso()
            record = {
                "verified": True,
                "challenge_id": challenge_id,
                "verified_at": verified_at,
                "speaker_similarity": round(float(speaker_similarity), 4),
                "cer": round(float(cer), 4),
            }
            meta["spoken_consent_verified"] = True
            meta["spoken_consent_verified_at"] = verified_at
            meta["spoken_consent_challenge_id"] = challenge_id
            self.storage.write_json(profile_id, self.storage.META_FILE, meta)

            consent = self.storage.read_json(profile_id, self.storage.CONSENT_FILE)
            if consent is not None:
                consent["spoken_verification"] = record
                self.storage.write_json(profile_id, self.storage.CONSENT_FILE, consent)

            self._append_audit("verify_spoken_consent", profile_id, "success", detail=f"challenge={challenge_id}")
            return meta

    def migrate_legacy_profile_owner(self, profile_id: str, new_owner_id: str) -> Dict[str, Any]:
        """Explicit administrative migration assigning owner_id to an unowned legacy profile."""
        if not isinstance(new_owner_id, str) or not new_owner_id.strip():
            raise InvalidInputError("new_owner_id must be a non-empty string.")
        with self._profile_lock(profile_id):
            meta = self.get_profile(profile_id)
            current = meta.get("owner_id")
            if isinstance(current, str) and current.strip():
                raise InvalidInputError(f"Profile {profile_id} already has an owner.")
            meta["owner_id"] = new_owner_id.strip()
            meta.pop("quarantined", None)
            self.storage.write_json(profile_id, self.storage.META_FILE, meta)
            self._append_audit("migrate_legacy_owner", profile_id, "success")
            return meta

    def delete_profile(self, profile_id: str) -> bool:
        return self.revoke_consent(profile_id)
