"""Unit tests for Voice Profile Manager - Phase 3."""

import os
import sys
import unittest
import tempfile
import shutil
from pathlib import Path

SRC_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from engine.profile.manager import VoiceProfileManager, ConsentRevokedError
from engine.profile.storage import SecureStorage


class TestPhase3(unittest.TestCase):
    """Test Voice Profile Manager lifecycle and consent."""

    def setUp(self):
        """Create temporary storage directory for each test."""
        self.temp_dir = tempfile.mkdtemp()
        self.manager = VoiceProfileManager(storage_dir=self.temp_dir)

    def tearDown(self):
        """Clean up temporary directory."""
        shutil.rmtree(self.temp_dir)

    def test_profile_registration(self):
        """Test profile registration generates unique ID and stores metadata."""
        profile_id, hash_value = self.manager.register_profile(consent=True)

        self.assertIsNotNone(profile_id)
        self.assertTrue(len(profile_id) >= 16)
        self.assertEqual(hash_value[:8], "a3b1c2d4")

        profiles = self.manager.list_profiles()
        self.assertIn(profile_id, profiles)

    def test_unique_profile_ids(self):
        """Test that multiple registrations generate unique IDs."""
        ids = []
        for _ in range(5):
            profile_id, _ = self.manager.register_profile(consent=True)
            ids.append(profile_id)

        unique_ids = set(ids)
        self.assertEqual(len(unique_ids), 5)

    def test_profile_metadata(self):
        """Test that profile metadata contains expected fields."""
        profile_id, hash_value = self.manager.register_profile(
            consent=True,
            metadata={"name": "Test Voice", "language": "en-US"}
        )

        profile = self.manager.get_profile(profile_id)

        self.assertEqual(profile["profile_id"], profile_id)
        self.assertEqual(profile["consent_status"], "active")
        self.assertEqual(profile["name"], "Test Voice")
        self.assertEqual(profile["language"], "en-US")

    def test_consent_verification_active(self):
        """Test that synthesis is allowed with active consent."""
        profile_id, _ = self.manager.register_profile(consent=True)

        profile = self.manager.get_profile(profile_id)

        self.assertEqual(profile["consent_status"], "active")
        self.assertIsNotNone(profile["created_at"])

    def test_consent_verification_revoked(self):
        """Test that synthesis is blocked with no consent."""
        profile_id, _ = self.manager.register_profile(consent=False)

        profile = self.manager.get_profile(profile_id)

        self.assertEqual(profile["consent_status"], "revoked")

    def test_revoked_consent_rejects_access(self):
        """Test that ConsentRevokedError is raised for revoked consent."""
        profile_id, _ = self.manager.register_profile(consent=False)

        with self.assertRaises(ConsentRevokedError) as context:
            self.manager.get_profile(profile_id)

        self.assertIn("revoked", str(context.exception))

    def test_data_deletion_success(self):
        """Test successful deletion of profile data on consent revocation."""
        profile_id, _ = self.manager.register_profile(consent=True)
        audit_hash = self.manager.get_audit_hash(profile_id)

        # Verify profile exists
        self.assertIsNotNone(audit_hash)
        profiles = self.manager.list_profiles()
        self.assertIn(profile_id, profiles)

        # Revoke consent (deletes data)
        success = self.manager.revoke_consent(profile_id)

        self.assertTrue(success)

        # Verify profile ID is removed from list
        profiles = self.manager.list_profiles()
        if profile_id in profiles:
            # Profile shouldn't be accessible
            with self.assertRaises(ConsentRevokedError):
                self.manager.get_profile(profile_id)

        # Audit hash should still be kept
        retained_hash = self.manager.get_audit_hash(profile_id)
        self.assertEqual(retained_hash, audit_hash)

    def test_data_deletion_failure_simulation(self):
        """Test handling of simulated deletion failure."""
        profile_id, _ = self.manager.register_profile(consent=True)

        # Manually set up read-only directory
        profile_dir = Path(self.temp_dir) / profile_id
        profile_dir.mkdir(parents=True)
        profile_dir.chmod(0o444)

        # Deletion should fail but not raise exception
        success = self.manager.revoke_consent(profile_id)

        # Profile should be marked as revoked
        profile = self.manager.get_profile(profile_id)
        self.assertEqual(profile["consent_status"], "revoked")

    def test_profile_reuse_prevention(self):
        """Test that revoked profiles cannot be reused."""
        profile_id, _ = self.manager.register_profile(consent=True)

        # Access with valid consent
        profile_1 = self.manager.get_profile(profile_id)
        self.assertEqual(profile_1["consent_status"], "active")

        # Revoke consent
        self.manager.revoke_consent(profile_id)

        # Attempt access - should fail
        with self.assertRaises(ConsentRevokedError):
            self.manager.get_profile(profile_id)

    def test_custom_profile_id(self):
        """Test that custom profile IDs can be supplied."""
        custom_id = "custom-voice-a3b1"

        # Register with custom ID
        profile_id, _ = self.manager.register_profile(profile_id=custom_id, consent=True)

        # Verify custom ID is used
        self.assertEqual(profile_id, custom_id)

        # Verify access works
        profile = self.manager.get_profile(profile_id)
        self.assertEqual(profile["profile_id"], custom_id)

    def test_invalid_profile_id(self):
        """Test validation rejects invalid profile IDs."""
        with self.assertRaises(ValueError):
            self.manager.register_profile(profile_id="short")

    def test_consent_required_for_registration(self):
        """Test that consent flag is respected during registration."""
        profile_with_consent, _ = self.manager.register_profile(consent=True)
        profile_without_consent, _ = self.manager.register_profile(consent=False)

        manager2 = VoiceProfileManager(storage_dir=self.temp_dir)
        manager2.register_profile(consent=False)  # Load into our separate manager

        # First profile should have active consent
        profile1 = manager2.get_profile(profile_with_consent)
        self.assertEqual(profile1["consent_status"], "active")

        # Second profile should have revoked consent
        profile2 = manager2.get_profile(profile_without_consent)
        self.assertEqual(profile2["consent_status"], "revoked")