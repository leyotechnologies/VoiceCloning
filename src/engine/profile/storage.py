"""Encrypted local storage utilities for VOXORA voice profiles."""

from __future__ import annotations

import base64
import binascii
import json
import os
import re
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from engine.exceptions.errors import InvalidInputError, ProfileEncryptionError

ENV_MASTER_KEY = "VOXORA_MASTER_KEY"
PROFILE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
NONCE_SIZE_BYTES = 12
KEY_SIZE_BYTES = 32


class SecureStorage:
    """Manages path-validated, AES-256-GCM encrypted local profile storage."""

    AUDIO_FILE = "audio.enc"
    EMBEDDING_FILE = "embedding.enc"
    META_FILE = "meta.json"
    CONSENT_FILE = "consent.json"

    def __init__(self, storage_dir: str | Path):
        self.raw_storage_dir = Path(storage_dir)
        self._assert_not_symlink(self.raw_storage_dir)
        self.base_dir = self.raw_storage_dir.resolve(strict=False)

    @staticmethod
    def _assert_not_symlink(path: Path) -> None:
        if path.is_symlink():
            raise InvalidInputError(f"Symlinks are not permitted in profile storage: {path}")

    @staticmethod
    def validate_profile_id(profile_id: str) -> str:
        if not isinstance(profile_id, str) or not PROFILE_ID_PATTERN.match(profile_id):
            raise InvalidInputError(
                "Invalid profile_id: must match ^[A-Za-z0-9_-]{16,64}$."
            )
        return profile_id

    def _resolve_profile_dir(self, profile_id: str) -> Path:
        self.validate_profile_id(profile_id)
        self._assert_not_symlink(self.raw_storage_dir)
        base = self.raw_storage_dir.resolve(strict=False)
        candidate = base / profile_id
        self._assert_not_symlink(candidate)
        resolved = candidate.resolve(strict=False)
        if resolved.parent != base:
            raise InvalidInputError(f"Path traversal rejected for profile_id: {profile_id}")
        return resolved

    def _resolve_profile_file(self, profile_id: str, filename: str) -> Path:
        pdir = self._resolve_profile_dir(profile_id)
        target = pdir / filename
        self._assert_not_symlink(target)
        resolved = target.resolve(strict=False)
        if resolved.parent != pdir:
            raise InvalidInputError(f"Invalid storage target path: {filename}")
        return resolved

    @staticmethod
    def parse_key_token(raw_key: Optional[str]) -> bytes:
        """Validate and decode a 32-byte base64 AES-256-GCM key token."""
        if not raw_key or not raw_key.strip():
            raise ProfileEncryptionError(
                f"{ENV_MASTER_KEY} environment variable is required and must not be empty."
            )
        token = raw_key.strip()
        try:
            if "-" in token or "_" in token:
                key_bytes = base64.urlsafe_b64decode(token.encode("ascii"))
            else:
                key_bytes = base64.b64decode(token.encode("ascii"), validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ProfileEncryptionError(
                f"{ENV_MASTER_KEY} must be valid base64 encoding of 32 bytes."
            ) from exc

        if len(key_bytes) != KEY_SIZE_BYTES:
            raise ProfileEncryptionError(
                f"{ENV_MASTER_KEY} must decode to exactly {KEY_SIZE_BYTES} bytes (got {len(key_bytes)})."
            )
        return key_bytes

    @staticmethod
    def load_master_key() -> bytes:
        """Load and validate the 32-byte base64 AES-256-GCM key from VOXORA_MASTER_KEY."""
        return SecureStorage.parse_key_token(os.getenv(ENV_MASTER_KEY))

    @staticmethod
    def _encrypt_with_key(profile_id: str, plaintext: bytes, key: bytes) -> bytes:
        nonce = os.urandom(NONCE_SIZE_BYTES)
        aad = profile_id.encode("utf-8")
        return nonce + AESGCM(key).encrypt(nonce, plaintext, aad)

    @staticmethod
    def _decrypt_with_key(profile_id: str, blob: bytes, key: bytes) -> bytes:
        if not isinstance(blob, (bytes, bytearray)) or len(blob) < NONCE_SIZE_BYTES + 16:
            raise ProfileEncryptionError("Encrypted blob is missing or truncated.")
        nonce = bytes(blob[:NONCE_SIZE_BYTES])
        ciphertext = bytes(blob[NONCE_SIZE_BYTES:])
        aad = profile_id.encode("utf-8")
        try:
            return AESGCM(key).decrypt(nonce, ciphertext, aad)
        except InvalidTag as exc:
            raise ProfileEncryptionError(
                f"Ciphertext authentication failed for profile {profile_id}."
            ) from exc

    def encrypt_blob(self, profile_id: str, plaintext: bytes) -> bytes:
        """Encrypt bytes with AES-256-GCM, fresh 12-byte nonce, and profile_id AAD."""
        self.validate_profile_id(profile_id)
        return self._encrypt_with_key(profile_id, plaintext, self.load_master_key())

    def decrypt_blob(self, profile_id: str, blob: bytes) -> bytes:
        """Decrypt AES-256-GCM blob using profile_id AAD."""
        self.validate_profile_id(profile_id)
        return self._decrypt_with_key(profile_id, blob, self.load_master_key())

    def reencrypt_profile_artifacts(
        self, profile_id: str, old_key_b64: str, new_key_b64: str
    ) -> bool:
        """Re-encrypt encrypted audio and embedding files from old_key to new_key."""
        self.validate_profile_id(profile_id)
        old_key = self.parse_key_token(old_key_b64)
        new_key = self.parse_key_token(new_key_b64)
        rotated = False
        for fname in (self.AUDIO_FILE, self.EMBEDDING_FILE):
            fpath = self._resolve_profile_file(profile_id, fname)
            if fpath.is_file():
                plain = self._decrypt_with_key(profile_id, fpath.read_bytes(), old_key)
                enc = self._encrypt_with_key(profile_id, plain, new_key)
                tmp = fpath.with_suffix(".tmp")
                tmp.write_bytes(enc)
                os.replace(tmp, fpath)
                rotated = True
        return rotated

    @staticmethod
    def harden_permissions(path: Path) -> None:
        """Restrict directory/file permissions to owner where OS supports it."""
        if os.name == "posix":
            os.chmod(path, 0o700 if path.is_dir() else 0o600)

    def ensure_profile_dir(self, profile_id: str) -> Path:
        self._assert_not_symlink(self.raw_storage_dir)
        self.raw_storage_dir.mkdir(parents=True, exist_ok=True)
        pdir = self._resolve_profile_dir(profile_id)
        pdir.mkdir(parents=True, exist_ok=True)
        self._assert_not_symlink(pdir)
        return pdir

    def store_encrypted_audio(self, profile_id: str, audio_bytes: bytes) -> Path:
        self.ensure_profile_dir(profile_id)
        path = self._resolve_profile_file(profile_id, self.AUDIO_FILE)
        path.write_bytes(self.encrypt_blob(profile_id, audio_bytes))
        return path

    def load_encrypted_audio(self, profile_id: str) -> bytes:
        path = self._resolve_profile_file(profile_id, self.AUDIO_FILE)
        if not path.exists():
            raise FileNotFoundError(f"Encrypted audio not found for profile {profile_id}")
        return self.decrypt_blob(profile_id, path.read_bytes())

    def store_encrypted_embedding(self, profile_id: str, embedding_bytes: bytes) -> Path:
        self.ensure_profile_dir(profile_id)
        path = self._resolve_profile_file(profile_id, self.EMBEDDING_FILE)
        path.write_bytes(self.encrypt_blob(profile_id, embedding_bytes))
        return path

    def load_encrypted_embedding(self, profile_id: str) -> bytes:
        path = self._resolve_profile_file(profile_id, self.EMBEDDING_FILE)
        if not path.exists():
            raise FileNotFoundError(f"Encrypted embedding not found for profile {profile_id}")
        return self.decrypt_blob(profile_id, path.read_bytes())

    def write_json(self, profile_id: str, filename: str, payload: Dict[str, Any]) -> Path:
        self.ensure_profile_dir(profile_id)
        path = self._resolve_profile_file(profile_id, filename)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    def read_json(self, profile_id: str, filename: str) -> Optional[Dict[str, Any]]:
        path = self._resolve_profile_file(profile_id, filename)
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def profile_exists(self, profile_id: str) -> bool:
        try:
            meta_path = self._resolve_profile_file(profile_id, self.META_FILE)
        except InvalidInputError:
            return False
        return meta_path.exists()

    def list_profile_ids(self) -> List[str]:
        if not self.raw_storage_dir.exists():
            return []
        self._assert_not_symlink(self.raw_storage_dir)
        ids: List[str] = []
        for entry in sorted(self.raw_storage_dir.iterdir(), key=lambda p: p.name):
            if entry.is_dir() and not entry.is_symlink() and PROFILE_ID_PATTERN.match(entry.name):
                if (entry / self.META_FILE).exists():
                    ids.append(entry.name)
        return ids

    def delete_profile_artifacts(self, profile_id: str) -> bool:
        """Delete encrypted audio and embedding files, preserving meta/consent for audit."""
        pdir = self._resolve_profile_dir(profile_id)
        if not pdir.exists():
            return True

        all_deleted = True
        for fname in (self.AUDIO_FILE, self.EMBEDDING_FILE, "audio.wav"):
            fpath = self._resolve_profile_file(profile_id, fname)
            if fpath.exists():
                try:
                    fpath.unlink()
                except (OSError, PermissionError):
                    all_deleted = False
        return all_deleted

    def delete_profile_data(self, profile_id: str) -> bool:
        """Delete entire profile directory on disk."""
        pdir = self._resolve_profile_dir(profile_id)
        if not pdir.exists():
            return False
        try:
            shutil.rmtree(pdir)
            return True
        except (OSError, PermissionError):
            return False

    def store_reference_audio(self, profile_id: str, audio_bytes: bytes) -> bool:
        try:
            self.store_encrypted_audio(profile_id, audio_bytes)
            return True
        except (OSError, PermissionError, ProfileEncryptionError):
            return False

    def retrieve_reference_audio(self, profile_id: str) -> Optional[bytes]:
        try:
            return self.load_encrypted_audio(profile_id)
        except (FileNotFoundError, OSError, PermissionError, ProfileEncryptionError):
            return None
