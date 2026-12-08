"""VOXORA WS11.1 — P0 Security & Concurrency Regression Test Suite (P0-A through P0-E)."""

from __future__ import annotations

import asyncio
import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import io
import json
import logging
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

_ROOT = Path(__file__).resolve().parents[2]
for _p in (str(_ROOT), str(_ROOT / "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.x509.oid import NameOID
from fastapi.testclient import TestClient
import httpx
import numpy as np
import soundfile as sf
from starlette.websockets import WebSocketDisconnect

from api import app as app_module
from api.integrations import compute_twilio_signature
from api.security import gpu_coordinator, rate_limiter, ws_ticket_store
from api.ui import DASHBOARD_HTML
from engine.profile.manager import VoiceProfileManager
from engine.provider.omnivoice import OmniVoiceAdapter


def _make_clean_wav(duration_s: float = 5.5, sr: int = 16000, amp: float = 0.25, freq: float = 220.0) -> bytes:
    t = np.linspace(0, duration_s, int(duration_s * sr), endpoint=False, dtype=np.float32)
    sig = amp * np.sin(2.0 * np.pi * freq * t).astype(np.float32)
    buf = io.BytesIO()
    sf.write(buf, sig, sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def _emb_a(mono: np.ndarray, sr: int) -> np.ndarray:
    vec = np.zeros(16, dtype=np.float32)
    vec[0] = 1.0
    return vec


class _LogCaptureHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.records: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(self.format(record))


def _generate_alexa_test_cert_and_key(*, san_host: str = "echo-api.amazon.com", valid_offset_days: int = 0):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, san_host)])
    now = datetime.now(timezone.utc) + timedelta(days=valid_offset_days)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=30))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(san_host)]), critical=False)
        .sign(key, hashes.SHA256())
    )
    pem_str = cert.public_bytes(serialization.Encoding.PEM).decode("ascii")
    return key, pem_str


class TestWS11P0Security(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.mkdtemp()
        self.master_key = base64.b64encode(os.urandom(32)).decode("ascii")
        self.env_patcher = patch.dict(os.environ, {"VOXORA_MASTER_KEY": self.master_key})
        self.env_patcher.start()

        rate_limiter.reset()
        ws_ticket_store.reset()
        app_module.consent_challenge_store.reset()
        with app_module._AGENT_SESSIONS_LOCK:
            app_module._AGENT_SESSIONS.clear()

        self.mock_adapter = MagicMock(spec=OmniVoiceAdapter)
        self.mock_adapter.MODEL_VERSION = "omnivoice-0.2.1"
        self.mock_adapter._prompt_cache = {}
        self.mock_adapter.model = None
        self.clean_24k = _make_clean_wav(duration_s=1.2, sr=24000, amp=0.18)
        self.mock_adapter.synthesize.return_value = self.clean_24k
        self.mock_adapter.synthesize_long.return_value = self.clean_24k
        self.mock_adapter.synthesize_stream.side_effect = lambda *a, **kw: iter(
            [
                (0, 2, self.clean_24k, "First sentence."),
                (1, 2, self.clean_24k, "Second sentence."),
            ]
        )

        self.mgr = VoiceProfileManager(
            storage_dir=self.temp_dir,
            embedding_fn=_emb_a,
            on_revoke=self.mock_adapter.invalidate_prompt,
        )
        self.p1 = patch.object(app_module, "voice_adapter", self.mock_adapter)
        self.p2 = patch.object(app_module, "voice_profile_manager", self.mgr)
        self.p1.start()
        self.p2.start()
        self.client = TestClient(app_module.app)

    def tearDown(self) -> None:
        self.p2.stop()
        self.p1.stop()
        self.env_patcher.stop()
        shutil.rmtree(self.temp_dir, ignore_errors=True)
        rate_limiter.reset()
        ws_ticket_store.reset()
        app_module.consent_challenge_store.reset()

    def _register_profile(
        self,
        *,
        headers=None,
        name="Speaker",
        subject_type="self",
        scope='["tts_synthesis","voice_agent"]',
    ) -> str:
        wav = _make_clean_wav()
        resp = self.client.post(
            "/profiles",
            headers=headers or {},
            files={"file": ("ref.wav", wav, "audio/wav")},
            data={
                "name": name,
                "subject_type": subject_type,
                "statement_version": "v1.0",
                "scope": scope,
            },
        )
        self.assertEqual(resp.status_code, 201, resp.text)
        return resp.json()["profile_id"]

    # ------------------------------------------------------------------
    # P0-A: Profile ownership isolation & unowned legacy quarantine
    # ------------------------------------------------------------------

    def test_p0a_ownership_isolation_and_legacy_quarantine(self) -> None:
        # Create a legacy profile while authentication is disabled (owner_id=None)
        legacy_pid = self._register_profile(name="Legacy Open Profile")
        self.assertIsNone(self.mgr.get_profile(legacy_pid)["owner_id"])

        with patch.dict(os.environ, {"VOXORA_API_KEYS": "alice:k_alice,bob:k_bob"}):
            alice_pid = self._register_profile(headers={"X-API-Key": "k_alice"}, name="Alice Voice")

            # Anonymous requests rejected cleanly with 401 when auth is enabled
            self.assertEqual(self.client.get("/profiles").status_code, 401)
            self.assertEqual(self.client.get(f"/profiles/{alice_pid}").status_code, 401)
            self.assertEqual(
                self.client.post("/synthesize", json={"text": "Hi", "voice_profile_id": alice_pid}).status_code,
                401,
            )

            # User A accesses User A's profile -> allowed
            self.assertEqual(
                self.client.get(f"/profiles/{alice_pid}", headers={"X-API-Key": "k_alice"}).status_code,
                200,
            )

            # User B cannot access User A's profile on any endpoint -> 403
            bob_hdr = {"X-API-Key": "k_bob"}
            self.assertEqual(self.client.get(f"/profiles/{alice_pid}", headers=bob_hdr).status_code, 403)
            self.assertEqual(
                self.client.patch(f"/profiles/{alice_pid}", headers=bob_hdr, json={"name": "Hijack"}).status_code,
                403,
            )
            self.assertEqual(self.client.get(f"/profiles/{alice_pid}/export", headers=bob_hdr).status_code, 403)
            self.assertEqual(
                self.client.post(
                    "/synthesize", headers=bob_hdr, json={"text": "Hi", "voice_profile_id": alice_pid}
                ).status_code,
                403,
            )
            self.assertEqual(
                self.client.post(
                    "/synthesize/long", headers=bob_hdr, json={"text": "Hi", "voice_profile_id": alice_pid}
                ).status_code,
                403,
            )
            self.assertEqual(
                self.client.post(
                    "/synthesize/batch",
                    headers=bob_hdr,
                    json={"voice_profile_id": alice_pid, "lines": ["Hi"]},
                ).status_code,
                403,
            )
            self.assertEqual(self.client.post(f"/profiles/{alice_pid}/revoke", headers=bob_hdr).status_code, 403)
            self.assertEqual(self.client.delete(f"/profiles/{alice_pid}", headers=bob_hdr).status_code, 403)

            # User B (or User A) cannot hijack quarantined legacy unowned profile (owner_id=None) -> 403
            self.assertEqual(self.client.get(f"/profiles/{legacy_pid}", headers=bob_hdr).status_code, 403)
            self.assertEqual(
                self.client.post(
                    "/synthesize", headers=bob_hdr, json={"text": "Hi", "voice_profile_id": legacy_pid}
                ).status_code,
                403,
            )
            self.assertEqual(
                self.client.post(f"/profiles/{legacy_pid}/revoke", headers=bob_hdr).status_code,
                403,
            )
            # Legacy profile must NOT be silently claimed as Bob's
            self.assertIsNone(self.mgr.get_profile(legacy_pid)["owner_id"])

            # Explicit offline administrative migration transfers legacy profile only to Alice
            migrated = self.mgr.migrate_legacy_profile_owner(legacy_pid, "alice")
            self.assertEqual(migrated["owner_id"], "alice")
            self.assertEqual(
                self.client.get(f"/profiles/{legacy_pid}", headers={"X-API-Key": "k_alice"}).status_code,
                200,
            )
            self.assertEqual(self.client.get(f"/profiles/{legacy_pid}", headers=bob_hdr).status_code, 403)

            # Revoked / deleted profile access denied (403 on synthesize)
            r_del = self.client.delete(f"/profiles/{alice_pid}", headers={"X-API-Key": "k_alice"})
            self.assertEqual(r_del.status_code, 200)
            self.assertEqual(r_del.json()["status"], "revoked")
            self.assertEqual(
                self.client.post(
                    "/synthesize",
                    headers={"X-API-Key": "k_alice"},
                    json={"text": "Hi", "voice_profile_id": alice_pid},
                ).status_code,
                403,
            )

    # ------------------------------------------------------------------
    # P0-B: Auth, rate limits, bounded storage, chunked 413, & webhooks
    # ------------------------------------------------------------------

    def test_p0b_unauthenticated_blocked_from_llm_cost_and_storage_writes(self) -> None:
        mock_rewriter = MagicMock()
        mock_rewriter.rewrite.return_value = "Should never be called"
        temp_eval_log = Path(self.temp_dir) / "listening_eval.jsonl"

        with patch.dict(os.environ, {"VOXORA_API_KEYS": "alice:k_alice"}), \
             patch("api.app.build_text_rewriter", return_value=mock_rewriter), \
             patch.object(app_module, "_LISTENING_LOG", temp_eval_log):
            # Unauthenticated calls blocked with 401 across all resource/cost endpoints
            r_rw = self.client.post("/text/rewrite", json={"text": "Hello", "target_language": "ta", "register": "casual"})
            self.assertEqual(r_rw.status_code, 401)
            mock_rewriter.rewrite.assert_not_called()

            self.assertEqual(self.client.post("/text/preprocess", json={"text": "Hello"}).status_code, 401)
            self.assertEqual(
                self.client.post("/watermark/verify", files={"file": ("x.wav", self.clean_24k, "audio/wav")}).status_code,
                401,
            )
            self.assertEqual(
                self.client.post("/profiles/consent-challenge", data={"subject_name": "X"}).status_code,
                401,
            )
            self.assertEqual(
                self.client.post(
                    "/listening-test/submit",
                    json={"listener_id": "L1", "sample_id": "S1", "mos": 5, "smos": 5},
                ).status_code,
                401,
            )
            self.assertFalse(temp_eval_log.exists())
            self.assertEqual(self.client.get("/listening-test/export").status_code, 401)

            # Authenticated caller succeeds
            r_rw_ok = self.client.post(
                "/text/rewrite",
                headers={"X-API-Key": "k_alice"},
                json={"text": "Hello", "target_language": "ta", "register": "casual"},
            )
            self.assertEqual(r_rw_ok.status_code, 200)
            mock_rewriter.rewrite.assert_called_once()

    def test_p0b_listening_bounds_rate_limits_and_chunked_upload_limit(self) -> None:
        temp_eval_log = Path(self.temp_dir) / "listening_cap.jsonl"
        with patch.object(app_module, "_LISTENING_LOG", temp_eval_log), \
             patch.dict(os.environ, {"VOXORA_MAX_LISTENING_LOG_BYTES": "250"}):
            # Oversized notes (>500 chars) rejected with 400
            r_bad_notes = self.client.post(
                "/listening-test/submit",
                json={"listener_id": "L1", "sample_id": "S1", "mos": 4, "smos": 4, "notes": "x" * 501},
            )
            self.assertEqual(r_bad_notes.status_code, 400)

            # First write fits under 250 bytes; repeated writes hit bounded cap (429) without unbounded growth
            r1 = self.client.post(
                "/listening-test/submit",
                json={"listener_id": "L1", "sample_id": "S1", "mos": 5, "smos": 5, "notes": "good sample"},
            )
            self.assertEqual(r1.status_code, 200)
            r2 = self.client.post(
                "/listening-test/submit",
                json={"listener_id": "L2", "sample_id": "S2", "mos": 5, "smos": 5, "notes": "second long entry to exceed byte cap"},
            )
            self.assertEqual(r2.status_code, 429)
            self.assertLessEqual(temp_eval_log.stat().st_size, 250)

        # Open-mode rate limit also protects /text/rewrite
        rate_limiter.reset()
        with patch.dict(os.environ, {"VOXORA_RATE_LIMIT_PER_MIN": "2"}):
            self.assertEqual(self.client.post("/text/rewrite", json={"text": "Hi"}).status_code, 200)
            self.assertEqual(self.client.post("/text/rewrite", json={"text": "Hi"}).status_code, 200)
            self.assertEqual(self.client.post("/text/rewrite", json={"text": "Hi"}).status_code, 429)

        # Chunked streaming request body without Content-Length triggers 413 when > VOXORA_MAX_UPLOAD_BYTES
        rate_limiter.reset()
        with patch.dict(os.environ, {"VOXORA_MAX_UPLOAD_BYTES": "512"}):
            async def _chunked_body():
                yield b'{"text": "'
                yield b"a" * 700
                yield b'", "target_language": "en"}'

            async def _run_chunked():
                transport = httpx.ASGITransport(app=app_module.app)
                async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
                    return await ac.post(
                        "/text/preprocess",
                        content=_chunked_body(),
                        headers={"Content-Type": "application/json"},
                    )

            resp = asyncio.run(_run_chunked())
            self.assertEqual(resp.status_code, 413)

    def test_p0b_twilio_and_alexa_webhook_signature_verification(self) -> None:
        # 1. Twilio: with VOXORA_TWILIO_AUTH_TOKEN, valid X-Twilio-Signature succeeds, invalid/missing fails 403
        token = "twilio_secret_token_987"
        with patch.dict(os.environ, {"VOXORA_TWILIO_AUTH_TOKEN": token, "VOXORA_API_KEYS": "alice:k_alice"}):
            r_no_sig = self.client.post("/voice/twilio/twiml?play_url=https://example.com/a.wav")
            self.assertEqual(r_no_sig.status_code, 403)

            # Valid X-API-Key alone CANNOT bypass Twilio webhook signature verification!
            r_key_only = self.client.post(
                "/voice/twilio/twiml?play_url=https://example.com/a.wav",
                headers={"X-API-Key": "k_alice"},
            )
            self.assertEqual(r_key_only.status_code, 403)

            full_url = "http://testserver/voice/twilio/twiml?play_url=https://example.com/a.wav"
            sig = compute_twilio_signature(token, full_url, {})
            r_ok = self.client.post(
                "/voice/twilio/twiml?play_url=https://example.com/a.wav",
                headers={"X-Twilio-Signature": sig},
            )
            self.assertEqual(r_ok.status_code, 200)
            self.assertIn("<Play>", r_ok.text)

            # Signed Twilio audio request succeeds even without X-API-Key when signed by Twilio
            pid = self._register_profile(headers={"X-API-Key": "k_alice"})
            aud_url = "http://testserver/voice/twilio/audio"
            aud_body = json.dumps({"text": "Twilio check", "voice_profile_id": pid}).encode("utf-8")
            aud_sig = compute_twilio_signature(token, aud_url, {})
            r_aud_bad = self.client.post(
                "/voice/twilio/audio",
                content=aud_body,
                headers={"Content-Type": "application/json", "X-Twilio-Signature": "bad"},
            )
            self.assertEqual(r_aud_bad.status_code, 403)
            r_aud_ok = self.client.post(
                "/voice/twilio/audio",
                content=aud_body,
                headers={"Content-Type": "application/json", "X-Twilio-Signature": aud_sig},
            )
            self.assertEqual(r_aud_ok.status_code, 200)
            self.assertEqual(r_aud_ok.headers.get("content-type"), "audio/basic")

        # 2. Alexa: cryptographic RSA signature + cert URL + SAN + timestamp anti-replay + skill ID
        priv_key, cert_pem = _generate_alexa_test_cert_and_key(san_host="echo-api.amazon.com")
        wrong_san_key, wrong_san_pem = _generate_alexa_test_cert_and_key(san_host="evil.example.com")
        now_ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        stale_ts = (datetime.now(timezone.utc) - timedelta(seconds=300)).strftime("%Y-%m-%dT%H:%M:%SZ")

        def _sign_alexa(raw_bytes: bytes, key_obj) -> str:
            sig = key_obj.sign(raw_bytes, padding.PKCS1v15(), hashes.SHA256())
            return base64.b64encode(sig).decode("ascii")

        good_payload = json.dumps(
            {
                "session": {"application": {"applicationId": "amzn1.ask.skill.voxora"}},
                "request": {"type": "LaunchRequest", "timestamp": now_ts},
            }
        ).encode("utf-8")
        good_sig = _sign_alexa(good_payload, priv_key)
        valid_cert_url = "https://s3.amazonaws.com/echo.api/echo-api-cert.pem"

        with patch.dict(
            os.environ,
            {
                "VOXORA_ALEXA_SKILL_ID": "amzn1.ask.skill.voxora",
                "VOXORA_ALEXA_CERT_PEM": cert_pem,
                "VOXORA_API_KEYS": "alice:k_alice",
            },
        ):
            # Missing headers -> 403 (even with API key)
            self.assertEqual(
                self.client.post(
                    "/integrations/alexa",
                    content=good_payload,
                    headers={"Content-Type": "application/json", "X-API-Key": "k_alice"},
                ).status_code,
                403,
            )

            # Bad cert host -> 403
            self.assertEqual(
                self.client.post(
                    "/integrations/alexa",
                    content=good_payload,
                    headers={
                        "Content-Type": "application/json",
                        "SignatureCertChainUrl": "https://evil.com/echo.api/cert.pem",
                        "Signature-256": good_sig,
                    },
                ).status_code,
                403,
            )

            # Stale timestamp outside 150s -> 403
            stale_payload = json.dumps(
                {
                    "session": {"application": {"applicationId": "amzn1.ask.skill.voxora"}},
                    "request": {"type": "LaunchRequest", "timestamp": stale_ts},
                }
            ).encode("utf-8")
            self.assertEqual(
                self.client.post(
                    "/integrations/alexa",
                    content=stale_payload,
                    headers={
                        "Content-Type": "application/json",
                        "SignatureCertChainUrl": valid_cert_url,
                        "Signature-256": _sign_alexa(stale_payload, priv_key),
                    },
                ).status_code,
                403,
            )

            # Wrong skill ID -> 403
            wrong_skill = json.dumps(
                {
                    "session": {"application": {"applicationId": "amzn1.ask.skill.wrong"}},
                    "request": {"type": "LaunchRequest", "timestamp": now_ts},
                }
            ).encode("utf-8")
            self.assertEqual(
                self.client.post(
                    "/integrations/alexa",
                    content=wrong_skill,
                    headers={
                        "Content-Type": "application/json",
                        "SignatureCertChainUrl": valid_cert_url,
                        "Signature-256": _sign_alexa(wrong_skill, priv_key),
                    },
                ).status_code,
                403,
            )

            # Valid signature, cert URL, SAN, timestamp, and skill ID -> 200
            r_ok_alexa = self.client.post(
                "/integrations/alexa",
                content=good_payload,
                headers={
                    "Content-Type": "application/json",
                    "SignatureCertChainUrl": valid_cert_url,
                    "Signature-256": good_sig,
                },
            )
            self.assertEqual(r_ok_alexa.status_code, 200, r_ok_alexa.text)
            self.assertIn("VOXORA", r_ok_alexa.json()["response"]["outputSpeech"]["ssml"])

        # Wrong SAN cert -> 403
        with patch.dict(
            os.environ,
            {
                "VOXORA_ALEXA_VERIFY": "1",
                "VOXORA_ALEXA_CERT_PEM": wrong_san_pem,
            },
        ):
            r_bad_san = self.client.post(
                "/integrations/alexa",
                content=good_payload,
                headers={
                    "Content-Type": "application/json",
                    "SignatureCertChainUrl": valid_cert_url,
                    "Signature-256": _sign_alexa(good_payload, wrong_san_key),
                },
            )
            self.assertEqual(r_bad_san.status_code, 403)

    # ------------------------------------------------------------------
    # P0-C: Spoken consent anti-replay, expiry, binding & third-party gate
    # ------------------------------------------------------------------

    def test_p0c_spoken_consent_anti_replay_expiry_binding_concurrency_and_third_party_gate(self) -> None:
        with patch.dict(os.environ, {"VOXORA_API_KEYS": "alice:k_alice,bob:k_bob"}):
            alice_hdr = {"X-API-Key": "k_alice"}
            bob_hdr = {"X-API-Key": "k_bob"}

            # Register a third-party profile for Alice -> blocked from synthesis until spoken consent passes!
            tp_pid = self._register_profile(headers=alice_hdr, name="Guest Voice", subject_type="third_party")
            other_pid = self._register_profile(headers=alice_hdr, name="Second Alice Voice", subject_type="self")

            r_unverified = self.client.post(
                "/synthesize",
                headers=alice_hdr,
                json={"text": "Hello guest", "voice_profile_id": tp_pid},
            )
            self.assertEqual(r_unverified.status_code, 403)

            # Missing profile_id when auth enabled -> 400
            self.assertEqual(
                self.client.post(
                    "/profiles/consent-challenge", headers=alice_hdr, data={"subject_name": "Guest"}
                ).status_code,
                400,
            )

            ch = self.client.post(
                "/profiles/consent-challenge",
                headers=alice_hdr,
                data={"subject_name": "Guest", "profile_id": tp_pid},
            ).json()

            spoken_wav = _make_clean_wav(duration_s=3.0, sr=16000, freq=260.0)
            spoken_wav_alt = _make_clean_wav(duration_s=3.1, sr=16000, freq=280.0)

            # 1. Wrong owner -> 403
            self.assertEqual(
                self.client.post(
                    "/profiles/verify-consent",
                    headers=bob_hdr,
                    files={"file": ("c.wav", spoken_wav, "audio/wav")},
                    data={"profile_id": tp_pid, "challenge_id": ch["challenge_id"], "expected_phrase": ch["phrase"]},
                ).status_code,
                403,
            )

            # 2. Wrong profile -> 403
            self.assertEqual(
                self.client.post(
                    "/profiles/verify-consent",
                    headers=alice_hdr,
                    files={"file": ("c.wav", spoken_wav, "audio/wav")},
                    data={"profile_id": other_pid, "challenge_id": ch["challenge_id"], "expected_phrase": ch["phrase"]},
                ).status_code,
                403,
            )

            # 3. Client-tampered expected_phrase -> 400
            self.assertEqual(
                self.client.post(
                    "/profiles/verify-consent",
                    headers=alice_hdr,
                    files={"file": ("c.wav", spoken_wav, "audio/wav")},
                    data={"profile_id": tp_pid, "challenge_id": ch["challenge_id"], "expected_phrase": "say anything"},
                ).status_code,
                400,
            )

            # 4. Expired challenge -> 403
            with patch.dict(os.environ, {"VOXORA_CONSENT_CHALLENGE_TTL_S": "1"}):
                ch_exp = self.client.post(
                    "/profiles/consent-challenge",
                    headers=alice_hdr,
                    data={"subject_name": "Guest", "profile_id": tp_pid},
                ).json()
            app_module.consent_challenge_store._records[ch_exp["challenge_id"]].expires_at = time.time() - 5.0
            self.assertEqual(
                self.client.post(
                    "/profiles/verify-consent",
                    headers=alice_hdr,
                    files={"file": ("c.wav", spoken_wav, "audio/wav")},
                    data={"profile_id": tp_pid, "challenge_id": ch_exp["challenge_id"]},
                ).status_code,
                403,
            )

            # 5. Exact enrollment audio replay -> passed=False
            enrollment_wav = self.mgr.load_reference_audio(tp_pid)
            ch_rep = self.client.post(
                "/profiles/consent-challenge",
                headers=alice_hdr,
                data={"subject_name": "Guest", "profile_id": tp_pid},
            ).json()
            with patch("api.app.transcribe_audio_bytes", return_value={"text": ch_rep["phrase"], "language": "english", "model": "mock"}):
                r_replay = self.client.post(
                    "/profiles/verify-consent",
                    headers=alice_hdr,
                    files={"file": ("enroll_replay.wav", enrollment_wav, "audio/wav")},
                    data={"profile_id": tp_pid, "challenge_id": ch_rep["challenge_id"]},
                )
            self.assertEqual(r_replay.status_code, 200)
            self.assertFalse(r_replay.json()["passed"])

            # 6. Concurrent verification attempts with the SAME challenge_id: exactly 1 consumes, 1 fails
            ch_conc = self.client.post(
                "/profiles/consent-challenge",
                headers=alice_hdr,
                data={"subject_name": "Guest", "profile_id": tp_pid},
            ).json()
            barrier = threading.Barrier(2)

            def _attempt_verify(wav_bytes: bytes):
                barrier.wait(timeout=3.0)
                return self.client.post(
                    "/profiles/verify-consent",
                    headers=alice_hdr,
                    files={"file": ("c.wav", wav_bytes, "audio/wav")},
                    data={"profile_id": tp_pid, "challenge_id": ch_conc["challenge_id"]},
                )

            with patch("api.app.transcribe_audio_bytes", return_value={"text": ch_conc["phrase"], "language": "english", "model": "mock"}), \
                 ThreadPoolExecutor(max_workers=2) as pool:
                f1 = pool.submit(_attempt_verify, spoken_wav)
                f2 = pool.submit(_attempt_verify, spoken_wav_alt)
                res_list = [f1.result(), f2.result()]

            statuses = sorted([r.status_code for r in res_list])
            self.assertEqual(statuses, [200, 403])
            passed_resp = next(r for r in res_list if r.status_code == 200)
            self.assertTrue(passed_resp.json()["passed"])

            # 7. Reused challenge after consumption -> 403
            self.assertEqual(
                self.client.post(
                    "/profiles/verify-consent",
                    headers=alice_hdr,
                    files={"file": ("c.wav", _make_clean_wav(3.3, 16000, freq=300.0), "audio/wav")},
                    data={"profile_id": tp_pid, "challenge_id": ch_conc["challenge_id"]},
                ).status_code,
                403,
            )

            # Persistent verification recorded in meta.json and consent.json
            meta_after = self.mgr.get_profile(tp_pid)
            consent_after = self.mgr.get_consent(tp_pid)
            self.assertTrue(meta_after["spoken_consent_verified"])
            self.assertTrue(consent_after["spoken_verification"]["verified"])

            # Now third-party synthesis is allowed!
            r_now_ok = self.client.post(
                "/synthesize",
                headers=alice_hdr,
                json={"text": "Hello guest", "voice_profile_id": tp_pid},
            )
            self.assertEqual(r_now_ok.status_code, 200)

            # 8. Revoking consent immediately blocks both synthesis and further verification
            self.client.post(f"/profiles/{tp_pid}/revoke", headers=alice_hdr)
            self.assertFalse(self.mgr.get_profile(tp_pid)["spoken_consent_verified"])
            self.assertEqual(
                self.client.post(
                    "/synthesize",
                    headers=alice_hdr,
                    json={"text": "Blocked", "voice_profile_id": tp_pid},
                ).status_code,
                403,
            )
            self.assertEqual(
                self.client.post(
                    "/profiles/verify-consent",
                    headers=alice_hdr,
                    files={"file": ("c.wav", spoken_wav_alt, "audio/wav")},
                    data={"profile_id": tp_pid, "challenge_id": ch["challenge_id"]},
                ).status_code,
                403,
            )

    # ------------------------------------------------------------------
    # P0-D: WebSocket single-use ticket auth, pre-accept close, & UI
    # ------------------------------------------------------------------

    def test_p0d_websocket_ticket_lifecycle_pre_accept_reject_and_ui(self) -> None:
        self.assertNotIn("api_key=", DASHBOARD_HTML)
        self.assertIn("/ws/ticket", DASHBOARD_HTML)
        self.assertIn("?ticket=", DASHBOARD_HTML)

        api_logger = logging.getLogger("voxora.api")
        prev_lvl = api_logger.level
        api_logger.setLevel(logging.INFO)
        handler = _LogCaptureHandler()
        api_logger.addHandler(handler)
        try:
            with patch.dict(os.environ, {"VOXORA_API_KEYS": "alice:k_alice_secret,bob:k_bob_secret"}):
                alice_pid = self._register_profile(headers={"X-API-Key": "k_alice_secret"})

                # 1. Invalid ticket rejected before accept()
                with self.assertRaises(WebSocketDisconnect) as ctx_bad:
                    with self.client.websocket_connect("/ws/synthesize?ticket=nonexistent_ticket"):
                        pass
                self.assertEqual(ctx_bad.exception.code, 4401)

                # 2. Query-string ?api_key= rejected before accept()
                with self.assertRaises(WebSocketDisconnect) as ctx_qs:
                    with self.client.websocket_connect("/ws/synthesize?api_key=k_alice_secret"):
                        pass
                self.assertEqual(ctx_qs.exception.code, 4401)

                # 3. Expired ticket rejected before accept()
                tk_exp = self.client.post("/ws/ticket", headers={"X-API-Key": "k_alice_secret"}).json()["ticket"]
                ws_ticket_store._tickets[tk_exp].expires_at = time.time() - 10.0
                with self.assertRaises(WebSocketDisconnect) as ctx_exp:
                    with self.client.websocket_connect(f"/ws/synthesize?ticket={tk_exp}"):
                        pass
                self.assertEqual(ctx_exp.exception.code, 4401)

                # 4. Wrong operation rejected (direct store issuance for another operation)
                tk_wrong_op = ws_ticket_store.issue_ticket(owner_id="alice", operation="/ws/other")["ticket"]
                with self.assertRaises(WebSocketDisconnect) as ctx_op:
                    with self.client.websocket_connect(f"/ws/synthesize?ticket={tk_wrong_op}"):
                        pass
                self.assertEqual(ctx_op.exception.code, 4401)

                # 5. Unauthorized profile via Bob's valid ticket fails profile ownership inside session
                tk_bob = self.client.post("/ws/ticket", headers={"X-API-Key": "k_bob_secret"}).json()["ticket"]
                with self.client.websocket_connect(f"/ws/synthesize?ticket={tk_bob}") as ws_bob:
                    ws_bob.send_text(json.dumps({"text": "Hijack attempt", "voice_profile_id": alice_pid}))
                    err_ev = ws_bob.receive_json()
                    self.assertEqual(err_ev["event"], "error")
                    self.assertEqual(err_ev["status_code"], 403)

                # 6. Valid Alice ticket works once, then replay with same ticket fails before accept()
                tk_alice = self.client.post("/ws/ticket", headers={"X-API-Key": "k_alice_secret"}).json()["ticket"]
                with self.client.websocket_connect(f"/ws/synthesize?ticket={tk_alice}") as ws_ok:
                    ws_ok.send_text(json.dumps({"text": "Hello. World!", "voice_profile_id": alice_pid}))
                    self.assertEqual(ws_ok.receive_json()["event"], "ttfa")
                    self.assertEqual(ws_ok.receive_json()["event"], "chunk_meta")
                    self.assertTrue(ws_ok.receive_bytes().startswith(b"RIFF"))

                with self.assertRaises(WebSocketDisconnect) as ctx_reuse:
                    with self.client.websocket_connect(f"/ws/synthesize?ticket={tk_alice}"):
                        pass
                self.assertEqual(ctx_reuse.exception.code, 4401)
        finally:
            api_logger.removeHandler(handler)
            api_logger.setLevel(prev_lvl)

        logs_joined = "\n".join(handler.records)
        self.assertNotIn("k_alice_secret", logs_joined)
        self.assertNotIn("k_bob_secret", logs_joined)
        self.assertNotIn("ticket=", logs_joined)

    # ------------------------------------------------------------------
    # P0-E: Concurrency, revocation during GPU wait, timeout, non-blocking loop
    # ------------------------------------------------------------------

    def test_p0e_revocation_and_deletion_while_queued_plus_nonblocking_event_loop(self) -> None:
        pid1 = self._register_profile(name="Busy Profile 1")
        pid2 = self._register_profile(name="Revoke While Queued 2")
        pid3 = self._register_profile(name="Delete While Queued 3")

        entered_first = threading.Event()
        release_first = threading.Event()
        calls_by_pid: list[str] = []

        def _slow_or_fast_synth(text, profile, params, profile_manager=None):
            pid = profile.get("profile_id")
            calls_by_pid.append(pid)
            if pid == pid1:
                entered_first.set()
                release_first.wait(timeout=3.0)
            return self.clean_24k

        self.mock_adapter.synthesize.side_effect = _slow_or_fast_synth

        async def _run_concurrent_tests():
            transport = httpx.ASGITransport(app=app_module.app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
                t1 = asyncio.create_task(
                    ac.post("/synthesize", json={"text": "First request", "voice_profile_id": pid1})
                )
                # Wait until t1 holds the GPU slot
                for _ in range(100):
                    if entered_first.is_set():
                        break
                    await asyncio.sleep(0.01)
                self.assertTrue(entered_first.is_set())

                # Queue t2 (will be revoked) and t3 (will be deleted) behind t1
                t2 = asyncio.create_task(
                    ac.post("/synthesize", json={"text": "Second queued", "voice_profile_id": pid2})
                )
                t3 = asyncio.create_task(
                    ac.post("/synthesize", json={"text": "Third queued", "voice_profile_id": pid3})
                )
                await asyncio.sleep(0.05)

                # Non-blocking event loop check: /health succeeds immediately even while GPU slot is held
                t_health0 = time.perf_counter()
                r_health = await ac.get("/health")
                self.assertEqual(r_health.status_code, 200)
                self.assertLess(time.perf_counter() - t_health0, 0.5)

                # Revoke pid2 and delete pid3 while t2/t3 are waiting on GPU slot
                r_rev2 = await ac.post(f"/profiles/{pid2}/revoke")
                self.assertEqual(r_rev2.status_code, 200)
                r_del3 = await ac.delete(f"/profiles/{pid3}")
                self.assertEqual(r_del3.status_code, 200)

                release_first.set()
                res1, res2, res3 = await asyncio.gather(t1, t2, t3)
                return res1, res2, res3

        res1, res2, res3 = asyncio.run(_run_concurrent_tests())
        self.assertEqual(res1.status_code, 200)
        self.assertEqual(res2.status_code, 403)
        self.assertEqual(res3.status_code, 403)
        self.assertEqual(calls_by_pid, [pid1])  # Neither pid2 nor pid3 reached inference!
        self.assertFalse(gpu_coordinator.is_busy())

    def test_p0e_concurrent_separate_profiles_timeout_and_exception_release(self) -> None:
        pid_a = self._register_profile(name="Concurrent A")
        pid_b = self._register_profile(name="Concurrent B")

        # 1. Exception in GPU task cleanly releases lock so next request succeeds
        self.mock_adapter.synthesize.side_effect = RuntimeError("Unexpected GPU boom")
        r_err = self.client.post("/synthesize", json={"text": "Fail once", "voice_profile_id": pid_a})
        self.assertEqual(r_err.status_code, 500)
        self.assertFalse(gpu_coordinator.is_busy())

        # Restore normal synthesis
        self.mock_adapter.synthesize.side_effect = None
        self.mock_adapter.synthesize.return_value = self.clean_24k

        # 2. Concurrent requests for separate profiles both succeed cleanly without deadlock
        with ThreadPoolExecutor(max_workers=2) as pool:
            fa = pool.submit(
                self.client.post, "/synthesize", json={"text": "Speak A", "voice_profile_id": pid_a}
            )
            fb = pool.submit(
                self.client.post, "/synthesize", json={"text": "Speak B", "voice_profile_id": pid_b}
            )
            ra, rb = fa.result(), fb.result()
        self.assertEqual(ra.status_code, 200)
        self.assertEqual(rb.status_code, 200)
        self.assertFalse(gpu_coordinator.is_busy())

        # 3. Bounded lock timeout returns 429 RESOURCE_EXHAUSTED
        held = threading.Event()
        allow_exit = threading.Event()

        def _hold_gpu(*args, **kwargs):
            held.set()
            allow_exit.wait(timeout=2.0)
            return self.clean_24k

        self.mock_adapter.synthesize.side_effect = _hold_gpu
        with patch.dict(os.environ, {"VOXORA_GPU_LOCK_TIMEOUT_S": "0.08"}):
            async def _run_timeout():
                transport = httpx.ASGITransport(app=app_module.app)
                async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
                    t_hold = asyncio.create_task(
                        ac.post("/synthesize", json={"text": "Hold GPU", "voice_profile_id": pid_a})
                    )
                    for _ in range(100):
                        if held.is_set():
                            break
                        await asyncio.sleep(0.01)
                    r_timeout = await ac.post(
                        "/synthesize", json={"text": "Times out", "voice_profile_id": pid_b}
                    )
                    allow_exit.set()
                    r_ok = await t_hold
                    return r_timeout, r_ok

            r_timeout, r_ok = asyncio.run(_run_timeout())
        self.assertEqual(r_timeout.status_code, 429)
        self.assertEqual(r_ok.status_code, 200)
        self.assertFalse(gpu_coordinator.is_busy())

        # 4. Async cancellation of queued GPU task leaves coordinator clean and never hangs
        held.clear()
        allow_exit.clear()

        async def _run_cancel():
            transport = httpx.ASGITransport(app=app_module.app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
                t_hold = asyncio.create_task(
                    ac.post("/synthesize", json={"text": "Hold GPU 2", "voice_profile_id": pid_a})
                )
                for _ in range(100):
                    if held.is_set():
                        break
                    await asyncio.sleep(0.01)

                t_cancel = asyncio.create_task(
                    ac.post("/synthesize", json={"text": "Cancel me", "voice_profile_id": pid_b})
                )
                await asyncio.sleep(0.05)
                t_cancel.cancel()
                try:
                    await t_cancel
                except asyncio.CancelledError:
                    pass
                allow_exit.set()
                return await t_hold

        r_after_cancel = asyncio.run(_run_cancel())
        self.assertEqual(r_after_cancel.status_code, 200)
        self.assertFalse(gpu_coordinator.is_busy())

    def test_p0e_run_inference_revalidates_live_revocation(self) -> None:
        # Direct engine test: even if a stale profile dict says active, _run_inference rejects revoked profile on disk
        meta = self.mgr.register_profile(
            audio_bytes_or_path=_make_clean_wav(),
            name="Stale Dict Speaker",
            consent={"subject_type": "self", "statement_version": "v1", "scope": ["tts_synthesis"], "granted": True},
        )
        pid = meta["profile_id"]
        adapter = OmniVoiceAdapter()
        adapter.model = MagicMock()
        adapter.resource_monitor.is_gpu_available = MagicMock(return_value=True)
        # Pre-populate cache cleanly
        adapter._prompt_cache[(pid, adapter.MODEL_VERSION)] = "CACHED_PROMPT"

        # Revoke via manager AFTER stale `meta` snapshot was copied
        self.mgr.revoke_consent(pid)
        from engine.exceptions.errors import ConsentRevokedError

        with self.assertRaises(ConsentRevokedError):
            adapter._run_inference("Hello", meta, profile_manager=self.mgr)
        adapter.model.generate.assert_not_called()


if __name__ == "__main__":
    unittest.main()
