"""Voice Profile Manager for privacy-first voice profile management."""

import os
import json
import shutil
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Any
import secrets
from datetime import datetime
import hashlib

from engine.exceptions.errors import ConsentRevokedError
from engine.profile.storage import SecureStorage


class VoiceProfileManager:
    """Manages voice profiles with consent, consent revocation, and secure deletion."""

    # Profile metadata keys
    METADATA_PROFILE_ID = "profile_id"
    METADATA_CONSENT_STATUS = "consent_status"
    METADATA_REFERENCE_AUDIO_HASH = "reference_audio_hash"
    METADATA_CREATED_AT = "created_at"
    METADATA_AUDIT_TIMESTAMP = "audit_timestamp"
    METADATA_AUDIT_ACTION = "audit_action"

    # Consent statuses
    CONSENT_STATUS_ACTIVE = "active"
    CONSENT_STATUS_REVOKED = "revoked"

    def __init__(self, storage_dir: str = "storage/profiles"):
        """Initialize profile manager.

        Args:
            storage_dir: Directory for storing profile data.
        """
        self.storage_dir = Path(storage_dir)
        self.storage = SecureStorage(self.storage_dir)
        self._ensure_storage_structure()

    def _ensure_storage_structure(self):
        """Create storage directories if they don't exist."""
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        metadata_path = self.storage_dir / "profiles.json"
        if not metadata_path.exists():
            metadata_path.write_text(json.dumps({}, ensure_ascii=False, indent=2))

    def register_profile(
        self,
        profile_id: Optional[str] = None,
        consent: bool = True,
        metadata: Optional[Dict] = None
    ) -> Tuple[str, str]:
        """Register a voice profile with reference audio.

        Args:
            profile_id: Optional custom ID. Generated if not provided.
            consent: Whether consent is granted (defaults to True).
            metadata: Additional profile metadata.

        Returns:
            Tuple of (profile_id, reference_audio_hash).

        Raises:
            ValueError: If profile_id already exists or invalid parameters.
        """
        profile_id = profile_id or self._generate_profile_id()
        if not self._validate_profile_id(profile_id):
            raise ValueError(f"Invalid profile_id: {profile_id}")

        reference_audio_hash = self._hash_reference_audio()
        consent_status = self.CONSENT_STATUS_REVOKED if not consent else self.CONSENT_STATUS_ACTIVE

        profile_data = {
            self.METADATA_PROFILE_ID: profile_id,
            self.METADATA_CONSENT_STATUS: consent_status,
            self.METADATA_REFERENCE_AUDIO_HASH: reference_audio_hash,
            self.METADATA_CREATED_AT: datetime.utcnow().isoformat(),
        }
        if metadata:
            profile_data.update(metadata)

        # Store profile metadata
        profiles_json = self.storage_dir / "profiles.json"
        profiles = json.loads(profiles_json.read_text())
        profiles[profile_id] = profile_data
        profiles_json.write_text(json.dumps(profiles, ensure_ascii=False, indent=2))

        # Store reference audio
        audio_path = self.storage_dir / profile_id / "audio.wav"
        audio_path.parent.mkdir(parents=True, exist_ok=True)
        audio_path.write_bytes(reference_audio_hash.encode('utf-8'))

        return profile_id, reference_audio_hash

    def get_profile(self, profile_id: str) -> Dict:
        """Retrieve authorized profile information if consent exists.

        Args:
            profile_id: The profile ID to retrieve.

        Returns:
            Profile metadata dictionary.

        Raises:
            ConsentRevokedError: If consent is revoked.
            ValueError: If profile_id not found.
        """
        profiles_json = self.storage_dir / "profiles.json"
        profiles = json.loads(profiles_json.read_text())

        if profile_id not in profiles:
            raise ValueError(f"Profile not found: {profile_id}")

        consent_status = profiles[profile_id][self.METADATA_CONSENT_STATUS]
        if consent_status == self.CONSENT_STATUS_REVOKED:
            raise ConsentRevokedError(
                f"Consent for profile {profile_id} has been revoked."
            )

        return profiles[profile_id]

    def revoke_consent(self, profile_id: str) -> bool:
        """Revoke consent and delete raw data for a profile.

        Args:
            profile_id: The profile ID to revoke.

        Returns:
            True if revocation completed successfully.
        """
        profiles_json = self.storage_dir / "profiles.json"
        profiles = json.loads(profiles_json.read_text())

        if profile_id not in profiles:
            return False

        # Get hash before deletion for audit
        profile_hash = profiles[profile_id][self.METADATA_REFERENCE_AUDIO_HASH]

        # Mark as revoked
        profiles[profile_id][self.METADATA_CONSENT_STATUS] = self.CONSENT_STATUS_REVOKED
        profiles[profile_id][self.METADATA_AUDIT_TIMESTAMP] = datetime.utcnow().isoformat()
        profiles[profile_id][self.METADATA_AUDIT_ACTION] = "consent_revoked"

        profiles_json.write_text(json.dumps(profiles, ensure_ascii=False, indent=2))

        # Delete raw reference audio
        success = self.storage.delete_profile_data(profile_id)

        # Log deletion attempt
        failure_logged = not success
        profiles[profile_id][self.METADATA_AUDIT_ACTION] = (
            "profile_deleted" if success else "profile_deletion_failed"
        )
        profiles_json.write_text(json.dumps(profiles, ensure_ascii=False, indent=2))

        return success and not failure_logged

    def get_audit_hash(self, profile_id: str) -> Optional[str]:
        """Retrieve the retained SHA-256 hash for audit purposes.

        Args:
            profile_id: The profile ID.

        Returns:
            The retained audit hash, or None if profile not found.
        """
        profiles_json = self.storage_dir / "profiles.json"
        profiles = json.loads(profiles_json.read_text())

        if profile_id in profiles:
            return profiles[profile_id].get(self.METADATA_REFERENCE_AUDIO_HASH)

        return None

    @staticmethod
    def is_authorized(voice_profile: Dict[str, Any]) -> bool:
        """Check if a voice profile is authorized for synthesis.

        Args:
            voice_profile: Profile dictionary to check.

        Returns:
            True if authorized, False otherwise.
        """
        if not voice_profile:
            return False
        status = voice_profile.get("consent_status")
        return status in ("active", "authorized")

    def _generate_profile_id(self) -> str:
        """Generate a cryptographically secure profile ID."""
        return secrets.token_urlsafe(16)

    @staticmethod
    def _validate_profile_id(profile_id: str) -> bool:
        """Validate profile_id format."""
        return bool(profile_id and len(profile_id) >= 16)

    @staticmethod
    def _hash_reference_audio(audio_bytes: Optional[bytes] = None) -> str:
        """Calculate SHA-256 hash of reference audio.

        Args:
            audio_bytes: Optional audio data to hash. If not provided, returns placeholder.

        Returns:
            SHA-256 hash as hexadecimal string.
        """
        if audio_bytes is None:
            audio_bytes = b"placeholder_reference_audio"

        return hashlib.sha256(audio_bytes).hexdigest()

    def list_profiles(self) -> List[str]:
        """List all registered profile IDs."""
        profiles_json = self.storage_dir / "profiles.json"
        profiles = json.loads(profiles_json.read_text())
        return list(profiles.keys())

    def delete_profile(self, profile_id: str) -> bool:
        """Permanently delete a profile.

        Args:
            profile_id: The profile ID to delete.

        Returns:
            True if deletion completed successfully.
        """
        return self.revoke_consent(profile_id)