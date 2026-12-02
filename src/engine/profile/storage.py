"""Secure local profile storage utilities."""

import os
import json
import shutil
from pathlib import Path
from typing import Optional


class SecureStorage:
    """Manages secure local storage for profile data."""

    def __init__(self, storage_dir: str):
        """Initialize secure storage.

        Args:
            storage_dir: The root directory for profile storage.
        """
        self.storage_dir = Path(storage_dir)

import os
import json
import shutil
from pathlib import Path
from typing import Optional


class SecureStorage:
    """Manages secure local storage for profile data."""

    def __init__(self, storage_dir: str):
        """Initialize secure storage.

        Args:
            storage_dir: The root directory for profile storage.
        """
        self.storage_dir = Path(storage_dir)

    def delete_profile_data(self, profile_id: str) -> bool:
        """Delete all data associated with a profile.

        Args:
            profile_id: The profile ID to delete.

        Returns:
            True if deletion completed without errors.
        """
        profile_dir = self.storage_dir / profile_id

        if not profile_dir.exists():
            return False

        try:
            shutil.rmtree(profile_dir)
            return True
        except (OSError, PermissionError) as e:
            print(f"Warning: Deletion failed for profile {profile_id}: {e}")
            return False

    def store_reference_audio(self, profile_id: str, audio_bytes: bytes) -> bool:
        """Store reference audio for a profile.

        Args:
            profile_id: The profile ID.
            audio_bytes: The audio data to store.

        Returns:
            True if storage succeeded.
        """
        profile_dir = self.storage_dir / profile_id
        profile_dir.mkdir(parents=True, exist_ok=True)

        audio_path = profile_dir / "audio.wav"
        try:
            audio_path.write_bytes(audio_bytes)
            return True
        except (OSError, PermissionError) as e:
            print(f"Warning: Failed to store audio for profile {profile_id}: {e}")
            return False

    def retrieve_reference_audio(self, profile_id: str) -> Optional[bytes]:
        """Retrieve reference audio for a profile.

        Args:
            profile_id: The profile ID.

        Returns:
            Audio bytes, or None if not found.
        """
        audio_path = self.storage_dir / profile_id / "audio.wav"

        if not audio_path.exists():
            return None

        try:
            return audio_path.read_bytes()
        except (OSError, PermissionError):
            return None