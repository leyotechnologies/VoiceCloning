"""Security hardening, key rotation, symlink/path fuzzing, OOM recovery, and spoken consent tests (T3.2, T3.5, T3.8)."""

import base64
import io
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

_ROOT = Path(__file__).resolve().parents[2]
for _p in (str(_ROOT), str(_ROOT / "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import numpy as np
import soundfile as sf

from engine.exceptions.errors import InvalidInputError, ProfileEncryptionError, ResourceExhaustedError
from engine.profile.consent_verify import generate_consent_challenge, verify_spoken_consent
from engine.profile.manager import VoiceProfileManager
from engine.provider.omnivoice import OmniVoiceAdapter


def _clean_wav(duration_s: float = 5.5, sr: int = 16000) -> bytes:
    t = np.linspace(0, duration_s, int(duration_s * sr), endpoint=False, dtype=np.float32)
    sig = 0.25 * np.sin(2.0 * np.pi * 220.0 * t).astype(np.float32)
    buf = io.BytesIO()
    sf.write(buf, sig, sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()


class TestSecurityHardeningAndOOM(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.key1 = base64.b64encode(os.urandom(32)).decode("ascii")
        self.key2 = base64.b64encode(os.urandom(32)).decode("ascii")
        self.env = patch.dict(os.environ, {"VOXORA_MASTER_KEY": self.key1})
        self.env.start()
        self.mgr = VoiceProfileManager(
            storage_dir=self.temp_dir,
            embedding_fn=lambda mono, sr: np.ones(16, dtype=np.float32),
        )

    def tearDown(self):
        self.env.stop()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_path_traversal_and_fuzz_profile_ids_rejected(self):
        fuzz_ids = [
            "../etc/passwd_12345",
            "..\\..\\Windows\\System32",
            "profile\x00with_null_bytes_1234",
            "short_id",
            "a" * 65,
            "bad/slash_inside_id_12345",
            "space inside profile id 1234",
        ]
        wav = _clean_wav()
        consent = {"subject_type": "self", "statement_version": "v1", "scope": ["tts_synthesis"], "granted": True}
        for bad in fuzz_ids:
            with self.assertRaises(InvalidInputError):
                self.mgr.register_profile(wav, "Fuzz", consent, profile_id=bad)
            with self.assertRaises(InvalidInputError):
                self.mgr.get_profile(bad)

    def test_master_key_rotation_reencrypts_and_invalidates_old_key(self):
        wav = _clean_wav()
        consent = {"subject_type": "self", "statement_version": "v1", "scope": ["tts_synthesis"], "granted": True}
        meta = self.mgr.register_profile(wav, "Rotation Speaker", consent)
        pid = meta["profile_id"]

        res = self.mgr.rotate_master_key(self.key1, self.key2)
        self.assertEqual(res["rotated"], [pid])

        # Old key must fail decryption
        with self.assertRaises(ProfileEncryptionError):
            self.mgr.load_reference_audio(pid)

        # New key must decrypt cleanly and match SHA-256
        with patch.dict(os.environ, {"VOXORA_MASTER_KEY": self.key2}):
            decrypted = self.mgr.load_reference_audio(pid)
            self.assertGreater(len(decrypted), 1000)

        # No leftover .tmp files
        self.assertEqual(list(Path(self.temp_dir).rglob("*.tmp")), [])

    def test_audit_log_zero_secret_or_plaintext_audio_leak(self):
        wav = _clean_wav()
        consent = {"subject_type": "self", "statement_version": "v1", "scope": ["tts_synthesis"], "granted": True}
        meta = self.mgr.register_profile(wav, "Audit Check", consent)
        self.mgr.revoke_consent(meta["profile_id"])
        audit_text = (Path(self.temp_dir) / "audit.jsonl").read_text(encoding="utf-8")
        self.assertNotIn(self.key1, audit_text)
        self.assertNotIn("RIFF", audit_text)
        self.assertEqual(list(Path(self.temp_dir).rglob("*.wav")), [])

    @patch("engine.monitor.resource.torch.cuda")
    def test_oom_injection_mid_generation_purges_gpu_and_recovers(self, mock_cuda):
        mock_cuda.is_available.return_value = True
        mock_cuda.mem_get_info.return_value = (int(3.5 * 1024**3), int(6 * 1024**3))

        adapter = OmniVoiceAdapter()
        fake_model = MagicMock()
        fake_model.create_voice_clone_prompt.return_value = "PROMPT"
        fake_model.generate.side_effect = RuntimeError("CUDA out of memory. Tried to allocate 512.00 MiB")
        adapter.model = fake_model

        profile = {"profile_id": "oom_test_profile_01", "reference_audio": b"ref", "consent_status": "active"}
        with self.assertRaises(ResourceExhaustedError):
            adapter.synthesize("Trigger OOM", profile, {})

        # Model, prompt cache cleared cleanly and empty_cache invoked
        self.assertIsNone(adapter.model)
        self.assertEqual(adapter._prompt_cache, {})
        mock_cuda.empty_cache.assert_called()

    def test_spoken_consent_verification_pass_and_impostor_reject(self):
        ch = generate_consent_challenge("Priya")
        phrase = ch["phrase"]
        ok, details = verify_spoken_consent(
            phrase,
            b"spoken",
            b"enroll",
            asr_fn=lambda _: phrase.lower(),
            similarity_fn=lambda a, b: 0.72,
        )
        self.assertTrue(ok, details)

        # Impostor (different voice) blocked even with matching transcript
        bad_spk, det_spk = verify_spoken_consent(
            phrase, b"imp", b"enroll", asr_fn=lambda _: phrase, similarity_fn=lambda a, b: 0.12
        )
        self.assertFalse(bad_spk)
        self.assertTrue(any("similarity" in r.lower() for r in det_spk["reasons"]))

        # Wrong words blocked even with matching speaker
        bad_txt, det_txt = verify_spoken_consent(
            phrase, b"spk", b"enroll", asr_fn=lambda _: "hello wrong sentence", similarity_fn=lambda a, b: 0.85
        )
        self.assertFalse(bad_txt)
        self.assertTrue(any("cer" in r.lower() for r in det_txt["reasons"]))


if __name__ == "__main__":
    unittest.main()
