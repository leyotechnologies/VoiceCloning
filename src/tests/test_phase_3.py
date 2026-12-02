"""Unit tests for Voice Profile Manager v2 (encrypted storage, consent, revocation, audit)."""

import base64
import hashlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import soundfile as sf

SRC_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from engine.exceptions.errors import (
    ConsentError,
    ConsentRevokedError,
    InvalidInputError,
    ProfileEncryptionError,
)
from engine.profile.manager import VoiceProfileManager


def _make_wav_bytes(duration_s: float = 5.5, sample_rate: int = 16000, channels: int = 1, amplitude: float = 0.25) -> bytes:
    t = np.linspace(0, duration_s, int(duration_s * sample_rate), endpoint=False, dtype=np.float32)
    wave = amplitude * np.sin(2.0 * np.pi * 220.0 * t).astype(np.float32)
    if channels > 1:
        wave = np.stack([wave] * channels, axis=1)
    buf = io.BytesIO()
    sf.write(buf, wave, sample_rate, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def _dummy_embedding(mono: np.ndarray, sr: int) -> np.ndarray:
    vec = np.zeros(512, dtype=np.float32)
    vec[0] = float(np.mean(np.abs(mono)))
    vec[1] = float(sr) / 16000.0
    norm = float(np.linalg.norm(vec)) or 1.0
    return vec / norm


def _valid_consent(subject_type: str = "self") -> dict:
    return {
        "subject_type": subject_type,
        "statement_version": "v1.0",
        "scope": ["tts_synthesis", "voice_cloning"],
        "granted": True,
        "notes": "Unit test consent",
    }


class TestPhase3(unittest.TestCase):
    """Test VoiceProfileManager v2 lifecycle, AES-256-GCM encryption, consent, and audit."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.raw_key = os.urandom(32)
        self.master_key_b64 = base64.b64encode(self.raw_key).decode("ascii")
        self.env_patcher = patch.dict(os.environ, {"VOXORA_MASTER_KEY": self.master_key_b64})
        self.env_patcher.start()
        self.valid_wav = _make_wav_bytes(duration_s=5.5, sample_rate=16000)
        self.manager = VoiceProfileManager(storage_dir=self.temp_dir, embedding_fn=_dummy_embedding)

    def tearDown(self):
        self.env_patcher.stop()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_profile_registration(self):
        """Test profile registration generates valid ID, encrypts audio/embedding, and stores meta/consent."""
        meta = self.manager.register_profile(
            audio_bytes_or_path=self.valid_wav,
            name="Alice Test",
            consent=_valid_consent("self"),
        )
        profile_id = meta["profile_id"]
        self.assertRegex(profile_id, r"^[A-Za-z0-9_-]{16,64}$")
        self.assertEqual(meta["status"], "active")
        self.assertFalse(meta["third_party"])
        self.assertIn(profile_id, self.manager.list_profiles())

        pdir = Path(self.temp_dir) / profile_id
        for fname in ("audio.enc", "embedding.enc", "meta.json", "consent.json"):
            self.assertTrue((pdir / fname).is_file(), f"Missing {fname}")

        decrypted_wav = self.manager.load_reference_audio(profile_id)
        self.assertEqual(hashlib.sha256(decrypted_wav).hexdigest(), meta["reference_audio_hash"])
        emb = self.manager.load_embedding(profile_id)
        self.assertEqual(emb.shape, (512,))

    def test_unique_profile_ids(self):
        """Test that multiple registrations generate unique IDs and distinct random nonces."""
        ids = []
        nonces = []
        for idx in range(4):
            meta = self.manager.register_profile(
                audio_bytes_or_path=self.valid_wav,
                name=f"Speaker {idx}",
                consent=_valid_consent("self"),
            )
            pid = meta["profile_id"]
            ids.append(pid)
            nonce = (Path(self.temp_dir) / pid / "audio.enc").read_bytes()[:12]
            nonces.append(nonce)
        self.assertEqual(len(set(ids)), 4)
        self.assertEqual(len(set(nonces)), 4)

    def test_profile_metadata_and_third_party_flag(self):
        """Test profile metadata, third_party flag, and consent.json fields."""
        meta = self.manager.register_profile(
            audio_bytes_or_path=self.valid_wav,
            name="Third Party Voice",
            consent=_valid_consent("third_party"),
            metadata={"language": "en-US"},
        )
        pid = meta["profile_id"]
        loaded = self.manager.get_profile(pid)
        self.assertEqual(loaded["profile_id"], pid)
        self.assertEqual(loaded["status"], "active")
        self.assertTrue(loaded["third_party"])
        self.assertEqual(loaded["language"], "en-US")

        consent_rec = self.manager.get_consent(pid)
        self.assertEqual(consent_rec["subject_type"], "third_party")
        self.assertEqual(consent_rec["statement_version"], "v1.0")
        self.assertEqual(consent_rec["scope"], ["tts_synthesis", "voice_cloning"])
        self.assertIsNotNone(consent_rec["consent_id"])
        self.assertIsNone(consent_rec["revoked_at"])

    def test_consent_verification_active(self):
        """Test that active consent is authorized and allows audio loading."""
        meta = self.manager.register_profile(
            audio_bytes_or_path=self.valid_wav,
            name="Active Voice",
            consent=_valid_consent("self"),
        )
        pid = meta["profile_id"]
        profile = self.manager.get_profile(pid)
        self.assertEqual(profile["status"], "active")
        self.assertTrue(self.manager.is_authorized(profile))
        self.assertGreater(len(self.manager.load_reference_audio(pid)), 0)

    def test_consent_verification_revoked(self):
        """Updated per C.5: get_profile returns status='revoked' and is_authorized is False."""
        meta = self.manager.register_profile(
            audio_bytes_or_path=self.valid_wav,
            name="Revoked Voice",
            consent=_valid_consent("self"),
        )
        pid = meta["profile_id"]
        self.manager.revoke_consent(pid)

        profile = self.manager.get_profile(pid)
        self.assertEqual(profile["status"], "revoked")
        self.assertFalse(self.manager.is_authorized(profile))

    def test_revoked_consent_rejects_access(self):
        """Updated per C.5: load_reference_audio and load_embedding raise ConsentRevokedError when revoked."""
        meta = self.manager.register_profile(
            audio_bytes_or_path=self.valid_wav,
            name="Revoked Access",
            consent=_valid_consent("self"),
        )
        pid = meta["profile_id"]
        self.manager.revoke_consent(pid)

        with self.assertRaises(ConsentRevokedError):
            self.manager.load_reference_audio(pid)
        with self.assertRaises(ConsentRevokedError):
            self.manager.load_embedding(pid)

    def test_data_deletion_success(self):
        """Test successful deletion of encrypted audio/embedding on consent revocation."""
        meta = self.manager.register_profile(
            audio_bytes_or_path=self.valid_wav,
            name="Delete Me",
            consent=_valid_consent("self"),
        )
        pid = meta["profile_id"]
        audit_hash = self.manager.get_audit_hash(pid)
        self.assertIsNotNone(audit_hash)

        success = self.manager.revoke_consent(pid)
        self.assertTrue(success)

        pdir = Path(self.temp_dir) / pid
        self.assertFalse((pdir / "audio.enc").exists())
        self.assertFalse((pdir / "embedding.enc").exists())
        updated = self.manager.get_profile(pid)
        self.assertEqual(updated["status"], "revoked")
        self.assertFalse(updated["pending_deletion"])
        self.assertEqual(self.manager.get_audit_hash(pid), audit_hash)

    def test_data_deletion_failure_simulation(self):
        """Test simulated deletion failure sets pending_deletion=True and retry_deletion cleans up."""
        meta = self.manager.register_profile(
            audio_bytes_or_path=self.valid_wav,
            name="Retry Delete",
            consent=_valid_consent("self"),
        )
        pid = meta["profile_id"]

        with patch.object(self.manager.storage, "delete_profile_artifacts", return_value=False):
            success = self.manager.revoke_consent(pid)
        self.assertFalse(success)

        profile = self.manager.get_profile(pid)
        self.assertEqual(profile["status"], "revoked")
        self.assertTrue(profile["pending_deletion"])
        self.assertFalse(self.manager.is_authorized(profile))
        with self.assertRaises(ConsentRevokedError):
            self.manager.load_reference_audio(pid)

        # Retry without failure simulation
        retried = self.manager.retry_deletion(pid)
        self.assertTrue(retried)
        profile_after = self.manager.get_profile(pid)
        self.assertFalse(profile_after["pending_deletion"])
        pdir = Path(self.temp_dir) / pid
        self.assertFalse((pdir / "audio.enc").exists())
        self.assertFalse((pdir / "embedding.enc").exists())

    def test_profile_reuse_prevention(self):
        """Updated per C.5: revoked profile cannot be reused for reference loading across manager instances."""
        meta = self.manager.register_profile(
            audio_bytes_or_path=self.valid_wav,
            name="Reuse Prevention",
            consent=_valid_consent("self"),
        )
        pid = meta["profile_id"]
        self.assertTrue(self.manager.is_authorized(self.manager.get_profile(pid)))
        self.manager.revoke_consent(pid)

        manager2 = VoiceProfileManager(storage_dir=self.temp_dir, embedding_fn=_dummy_embedding)
        profile_after = manager2.get_profile(pid)
        self.assertEqual(profile_after["status"], "revoked")
        self.assertFalse(manager2.is_authorized(profile_after))
        with self.assertRaises(ConsentRevokedError):
            manager2.load_reference_audio(pid)

    def test_custom_profile_id_and_invalid_id(self):
        """Test custom valid IDs succeed and invalid/traversal IDs are rejected."""
        custom_id = "custom-voice_id_16"
        meta = self.manager.register_profile(
            audio_bytes_or_path=self.valid_wav,
            name="Custom ID",
            consent=_valid_consent("self"),
            profile_id=custom_id,
        )
        self.assertEqual(meta["profile_id"], custom_id)

        for bad_id in ("short", "../escape_attempt_1234", "bad/slash_profile_1234", "bad spaces profile 12"):
            with self.assertRaises(InvalidInputError):
                self.manager.register_profile(
                    audio_bytes_or_path=self.valid_wav,
                    name="Bad ID",
                    consent=_valid_consent("self"),
                    profile_id=bad_id,
                )

    def test_consent_required_for_registration(self):
        """Updated per C.4/C.5: missing/invalid explicit consent raises ConsentError."""
        for bad_consent in (
            None,
            {},
            {"subject_type": "self", "statement_version": "v1.0", "scope": ["tts"], "granted": False},
            {"subject_type": "unknown", "statement_version": "v1.0", "scope": ["tts"]},
            {"subject_type": "self", "statement_version": "", "scope": ["tts"]},
            {"subject_type": "self", "statement_version": "v1.0", "scope": []},
        ):
            with self.assertRaises(ConsentError):
                self.manager.register_profile(
                    audio_bytes_or_path=self.valid_wav,
                    name="No Consent",
                    consent=bad_consent,
                )

    def test_missing_master_key_refuses_registration(self):
        """Test missing VOXORA_MASTER_KEY refuses registration with no default fallback."""
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ProfileEncryptionError):
                self.manager.register_profile(
                    audio_bytes_or_path=self.valid_wav,
                    name="No Key",
                    consent=_valid_consent("self"),
                )

    def test_tampered_ciphertext_and_wrong_aad_rejected(self):
        """Test AES-256-GCM tamper detection and AAD binding."""
        meta = self.manager.register_profile(
            audio_bytes_or_path=self.valid_wav,
            name="Tamper Check",
            consent=_valid_consent("self"),
        )
        pid = meta["profile_id"]
        enc_path = Path(self.temp_dir) / pid / "audio.enc"
        blob = bytearray(enc_path.read_bytes())

        # Wrong profile_id as AAD must fail
        with self.assertRaises(ProfileEncryptionError):
            self.manager.storage.decrypt_blob("other-profile-id-1234", bytes(blob))

        # Flipping a ciphertext byte must fail authentication
        blob[-1] ^= 0xFF
        enc_path.write_bytes(bytes(blob))
        with self.assertRaises(ProfileEncryptionError):
            self.manager.load_reference_audio(pid)

    def test_audio_validation_rules(self):
        """Test audio validation rejects <5s, >60s, <16kHz, clipped, and accepts stereo >=16kHz."""
        too_short = _make_wav_bytes(duration_s=2.0, sample_rate=16000)
        too_long = _make_wav_bytes(duration_s=62.0, sample_rate=16000)
        low_sr = _make_wav_bytes(duration_s=6.0, sample_rate=8000)
        clipped = _make_wav_bytes(duration_s=6.0, sample_rate=16000, amplitude=1.5)
        stereo_valid = _make_wav_bytes(duration_s=6.0, sample_rate=24000, channels=2, amplitude=0.25)

        for bad_wav in (too_short, too_long, low_sr, clipped, b"not-a-wav"):
            with self.assertRaises(InvalidInputError):
                self.manager.register_profile(
                    audio_bytes_or_path=bad_wav,
                    name="Invalid Audio",
                    consent=_valid_consent("self"),
                )

        meta = self.manager.register_profile(
            audio_bytes_or_path=stereo_valid,
            name="Stereo Valid",
            consent=_valid_consent("self"),
        )
        decrypted = self.manager.load_reference_audio(meta["profile_id"])
        info = sf.info(io.BytesIO(decrypted))
        self.assertEqual(info.channels, 1)
        self.assertEqual(info.samplerate, 24000)

    def test_audit_log_excludes_secrets_and_raw_audio(self):
        """Test audit.jsonl and storage files never contain master key or raw plaintext WAV bytes."""
        meta = self.manager.register_profile(
            audio_bytes_or_path=self.valid_wav,
            name="Audit Secret Scan",
            consent=_valid_consent("self"),
        )
        pid = meta["profile_id"]
        self.manager.revoke_consent(pid)

        audit_path = Path(self.temp_dir) / "audit.jsonl"
        self.assertTrue(audit_path.is_file())
        lines = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual([x["event"] for x in lines], ["register_profile", "revoke_consent"])
        self.assertEqual([x["outcome"] for x in lines], ["success", "success"])

        # Grep all files under temp_dir for key material or plaintext RIFF WAV header
        key_bytes_b64 = self.master_key_b64.encode("ascii")
        for fpath in Path(self.temp_dir).rglob("*"):
            if fpath.is_file():
                content = fpath.read_bytes()
                self.assertNotIn(key_bytes_b64, content, f"Base64 master key leaked in {fpath}")
                self.assertNotIn(self.raw_key, content, f"Raw master key leaked in {fpath}")
                self.assertNotIn(b"RIFF", content, f"Plaintext WAV header leaked in {fpath}")


if __name__ == "__main__":
    unittest.main()
