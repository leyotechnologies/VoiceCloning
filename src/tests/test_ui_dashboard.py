"""Unit and integration tests for upgraded VOXORA Dashboard and Listening Test UI."""

import base64
from html.parser import HTMLParser
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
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
from fastapi.testclient import TestClient

from api import app as app_module
from api.security import rate_limiter
from api.ui import DASHBOARD_HTML, LISTENING_TEST_HTML
from engine.language.rewriter import VALID_REGISTERS
from engine.profile.manager import VoiceProfileManager
from engine.provider.omnivoice import OmniVoiceAdapter


def _make_clean_wav(duration_s: float = 5.5, sr: int = 16000, amp: float = 0.25) -> bytes:
    t = np.linspace(0, duration_s, int(duration_s * sr), endpoint=False, dtype=np.float32)
    sig = amp * np.sin(2.0 * np.pi * 220.0 * t).astype(np.float32)
    buf = io.BytesIO()
    sf.write(buf, sig, sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def _dummy_emb(mono: np.ndarray, sr: int) -> np.ndarray:
    vec = np.zeros(64, dtype=np.float32)
    vec[0] = 1.0
    return vec


class _AccessibilityHTMLInspector(HTMLParser):
    """Lightweight HTML parser verifying unique IDs, label associations, and landmarks."""

    def __init__(self) -> None:
        super().__init__()
        self.ids: list[str] = []
        self.label_fors: set[str] = set()
        self.controls: list[tuple[str, dict[str, str | None]]] = []
        self.landmarks: set[str] = set()
        self.meters: list[dict[str, str | None]] = []
        self._inside_label = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if "id" in attr_map and attr_map["id"]:
            self.ids.append(attr_map["id"])
        if tag in ("header", "nav", "main", "section"):
            self.landmarks.add(tag)
        if tag == "label":
            self._inside_label = True
            if attr_map.get("for"):
                self.label_fors.add(attr_map["for"])
        if tag in ("input", "select", "textarea"):
            self.controls.append((tag, {**attr_map, "_wrapped_label": "1" if self._inside_label else None}))
        if attr_map.get("role") == "meter":
            self.meters.append(attr_map)

    def handle_endtag(self, tag: str) -> None:
        if tag == "label":
            self._inside_label = False


def _extract_scripts(html: str) -> list[str]:
    return re.findall(r"<script(?:\s[^>]*)?>(.*?)</script>", html, flags=re.DOTALL | re.IGNORECASE)


class TestUIDashboardAndListeningTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.master_key = base64.b64encode(os.urandom(32)).decode("ascii")
        self.env_patcher = patch.dict(os.environ, {"VOXORA_MASTER_KEY": self.master_key})
        self.env_patcher.start()
        rate_limiter.reset()

        self.mock_adapter = MagicMock(spec=OmniVoiceAdapter)
        self.mock_adapter.MODEL_VERSION = "omnivoice-0.2.1"
        self.mock_adapter._prompt_cache = {}
        self.clean_24k = _make_clean_wav(duration_s=1.2, sr=24000, amp=0.2)
        self.mock_adapter.synthesize.return_value = self.clean_24k
        self.mock_adapter.synthesize_long.return_value = self.clean_24k
        self.mock_adapter.synthesize_stream.side_effect = lambda *a, **kw: iter([
            (0, 2, self.clean_24k, "Hello."),
            (1, 2, self.clean_24k, "World."),
        ])

        self.mgr = VoiceProfileManager(
            storage_dir=self.temp_dir,
            embedding_fn=_dummy_emb,
            on_revoke=self.mock_adapter.invalidate_prompt,
        )
        self.p1 = patch.object(app_module, "voice_adapter", self.mock_adapter)
        self.p2 = patch.object(app_module, "voice_profile_manager", self.mgr)
        self.p1.start()
        self.p2.start()
        self.client = TestClient(app_module.app)

    def tearDown(self):
        self.p2.stop()
        self.p1.stop()
        self.env_patcher.stop()
        shutil.rmtree(self.temp_dir, ignore_errors=True)
        rate_limiter.reset()

    def test_dashboard_renders_accessible_structure_and_no_duplicate_ids(self):
        resp = self.client.get("/dashboard")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("text/html", resp.headers.get("content-type", ""))
        html = resp.text

        self.assertIn("<!DOCTYPE html>", html)
        self.assertIn('<html lang="en">', html)
        self.assertIn('href="/manifest.webmanifest"', html)
        self.assertIn('class="skip-link"', html)
        self.assertIn(":focus-visible", html)

        inspector = _AccessibilityHTMLInspector()
        inspector.feed(html)
        self.assertEqual(len(inspector.ids), len(set(inspector.ids)), "Duplicate element IDs found in DASHBOARD_HTML")
        self.assertTrue({"header", "nav", "main", "section"}.issubset(inspector.landmarks))
        self.assertGreaterEqual(len(inspector.meters), 4)
        for meter in inspector.meters:
            self.assertIn("aria-label", meter)
            self.assertIn("aria-valuemin", meter)
            self.assertIn("aria-valuemax", meter)

        for tag, attrs in inspector.controls:
            ctrl_id = attrs.get("id")
            self.assertTrue(ctrl_id, f"Control <{tag}> missing id attribute: {attrs}")
            has_label = (ctrl_id in inspector.label_fors) or bool(attrs.get("_wrapped_label"))
            self.assertTrue(has_label, f"Control #{ctrl_id} (<{tag}>) missing accessible <label>")

    def test_dashboard_mic_capture_manual_start_stop_timer_and_rms_meter(self):
        html = DASHBOARD_HTML
        # Hardcoded 6s/4s fixed-timer mic capture flow must be replaced
        self.assertNotIn("Record 6s Mic Sample", html)
        self.assertNotIn("Mic 4s -> Speak", html)
        self.assertNotIn("setTimeout(r, 6000)", html)
        self.assertNotIn("setTimeout(r, 4000)", html)

        for token in (
            "startMicCapture('reg')",
            "stopMicCapture('reg')",
            "clearMicCapture('reg')",
            "regMicTimer",
            "regMicMeter",
            "regMicMeterBar",
            "regMicRms",
            "startMicCapture('consent')",
            "stopMicCapture('consent')",
            "startMicCapture('agent')",
            "stopMicCapture('agent')",
            "updateMeterDisplay(",
            "formatDuration(",
        ):
            self.assertIn(token, html)

    def test_dashboard_profile_search_patch_consent_and_deletion_receipt(self):
        html = DASHBOARD_HTML
        for token in (
            "id=\"pSearch\"",
            "/profiles?q=",
            "id=\"pRename\"",
            "renameSelectedProfile()",
            "togglePrimaryActive()",
            "is_primary_active",
            "method: 'PATCH'",
            "/profiles/consent-challenge",
            "/profiles/verify-consent",
            "generateConsentChallengeUI()",
            "verifySpokenConsentUI()",
            "id=\"deletionReceiptCard\"",
            "id=\"receiptSha256\"",
            "receipt_sha256",
            "copyReceiptHash()",
        ):
            self.assertIn(token, html)

    def test_dashboard_synthesis_studio_controls_and_ws_ttfa(self):
        html = DASHBOARD_HTML
        for token in (
            "id=\"sLang\"",
            "/languages",
            'id="sSpeed" type="range"',
            'min="0.5"',
            'max="2.0"',
            "id=\"sSpeedVal\"",
            "id=\"sEmotion\"",
            "id=\"sAutoSentiment\"",
            "id=\"sFormat\"",
            'value="wav"',
            'value="ulaw_8k"',
            'value="mp3"',
            'value="opus"',
            "/text/preprocess",
            "/text/rewrite",
            "/synthesize/long",
            "/ws/synthesize",
            "wsTtfa",
            "ttfa_s",
            "decodeAudioData",
            "mergeWavArrayBuffers",
            "stopWsStream()",
        ):
            self.assertIn(token, html)

        for emotion in ("neutral", "happy", "sad", "angry", "calm", "whisper"):
            self.assertIn(f'value="{emotion}"', html)

        # Register dropdowns must match VALID_REGISTERS exactly (no invalid 'warm' option)
        for select_id in ("sRegister", "agentRegister"):
            m = re.search(rf'<select id="{select_id}"[^>]*>(.*?)</select>', html, flags=re.DOTALL)
            self.assertIsNotNone(m, f"Missing <select id=\"{select_id}\">")
            opts = re.findall(r'<option value="([^"]+)"', m.group(1))
            self.assertEqual(set(opts), set(VALID_REGISTERS))
            self.assertNotIn("warm", opts)

    def test_dashboard_watermark_observability_and_multiturn_agent(self):
        html = DASHBOARD_HTML
        for token in (
            "id=\"wmFile\"",
            "id=\"wmUseLastBtn\"",
            "id=\"wmBadge\"",
            "/watermark/verify",
            "refreshObservability()",
            "/health",
            "/ready",
            "rdy = await rr.json()",
            "/metrics",
            "id=\"vramBar\"",
            "id=\"obsAutoRefresh\"",
            "id=\"agentTranscript\"",
            'role="log"',
            "id=\"agentSessionId\"",
            "id=\"agentSystemPrompt\"",
            "history: historyPayload",
            "bargeInStop()",
            "AbortController",
            "/sw.js",
        ):
            self.assertIn(token, html)

    def test_javascript_syntax_valid_in_both_views(self):
        node_bin = shutil.which("node")
        if not node_bin:
            self.skipTest("node binary not available on PATH")

        for name, html in (("DASHBOARD_HTML", DASHBOARD_HTML), ("LISTENING_TEST_HTML", LISTENING_TEST_HTML)):
            scripts = _extract_scripts(html)
            self.assertGreaterEqual(len(scripts), 1, f"No <script> found in {name}")
            for idx, js in enumerate(scripts):
                js_path = Path(self.temp_dir) / f"{name}_{idx}.js"
                js_path.write_text(js, encoding="utf-8")
                proc = subprocess.run([node_bin, "--check", str(js_path)], capture_output=True, text=True)
                self.assertEqual(proc.returncode, 0, f"JS syntax error in {name}: {proc.stderr}")

    def test_listening_test_ui_and_submission_flow(self):
        resp = self.client.get("/listening-test")
        self.assertEqual(resp.status_code, 200)
        html = resp.text

        inspector = _AccessibilityHTMLInspector()
        inspector.feed(html)
        self.assertEqual(len(inspector.ids), len(set(inspector.ids)), "Duplicate element IDs in LISTENING_TEST_HTML")
        self.assertTrue({"header", "main", "section"}.issubset(inspector.landmarks))

        for preserved_id in ("lid", "sid", "native", "mos", "smos", "pref", "notes", "audioA", "audioB", "sessionLogBody"):
            self.assertIn(preserved_id, inspector.ids)

        for tag, attrs in inspector.controls:
            ctrl_id = attrs.get("id")
            self.assertTrue(ctrl_id)
            self.assertIn(ctrl_id, inspector.label_fors, f"Listening control #{ctrl_id} (<{tag}>) missing <label>")

        self.assertIn('href="/dashboard"', html)
        self.assertIn("/listening-test/submit", html)
        self.assertIn("/listening-test/export", html)

        temp_eval_log = Path(self.temp_dir) / "listening_eval.jsonl"
        with patch.object(app_module, "_LISTENING_LOG", temp_eval_log):
            r_sub = self.client.post(
                "/listening-test/submit",
                json={
                    "listener_id": "L01",
                    "sample_id": "PAIR-001",
                    "native_tamil": True,
                    "mos": 5,
                    "smos": 4,
                    "ab_preference": "A",
                    "notes": "Natural Tamil prosody",
                },
            )
            self.assertEqual(r_sub.status_code, 200)
            self.assertEqual(r_sub.json()["status"], "recorded")

            r_exp = self.client.get("/listening-test/export")
            self.assertEqual(r_exp.status_code, 200)
            self.assertIn("L01,PAIR-001,True,5,4,A,Natural Tamil prosody", r_exp.text)

    def test_ui_backend_contracts_end_to_end(self):
        wav = _make_clean_wav()
        r_reg = self.client.post(
            "/profiles",
            files={"file": ("ref.wav", wav, "audio/wav")},
            data={
                "name": "UI Studio Speaker",
                "subject_type": "self",
                "statement_version": "v1.0",
                "scope": '["tts_synthesis","voice_agent"]',
            },
        )
        self.assertEqual(r_reg.status_code, 201, r_reg.text)
        pid = r_reg.json()["profile_id"]

        r_search = self.client.get("/profiles", params={"q": "Studio"})
        self.assertEqual(r_search.status_code, 200)
        self.assertEqual(len(r_search.json()["profiles"]), 1)

        r_patch = self.client.patch(f"/profiles/{pid}", json={"name": "Studio Renamed", "is_primary_active": True})
        self.assertEqual(r_patch.status_code, 200)
        self.assertEqual(r_patch.json()["name"], "Studio Renamed")
        self.assertTrue(r_patch.json()["is_primary_active"])

        r_chal = self.client.post("/profiles/consent-challenge", data={"subject_name": "Studio Renamed"})
        self.assertEqual(r_chal.status_code, 200)
        self.assertIn("phrase", r_chal.json())

        self.assertEqual(self.client.get("/languages").status_code, 200)
        self.assertEqual(
            self.client.post("/text/preprocess", json={"text": "Vanakkam Rs. 100", "language": "ta-en"}).status_code,
            200,
        )
        self.assertEqual(
            self.client.post("/text/rewrite", json={"text": "வணக்கம்", "target_language": "ta", "register": "casual"}).status_code,
            200,
        )

        # Legacy /synthesize contract (no speed/emotion keys)
        r_synth = self.client.post(
            "/synthesize",
            json={
                "text": "Testing watermark output.",
                "voice_profile_id": pid,
                "params": {"format": "wav", "normalize_loudness": True, "watermark": True},
            },
        )
        self.assertEqual(r_synth.status_code, 200)
        self.assertIn("X-Voxora-Provenance", r_synth.headers)

        r_wm = self.client.post("/watermark/verify", files={"file": ("out.wav", r_synth.content, "audio/wav")})
        self.assertEqual(r_wm.status_code, 200)
        self.assertTrue(r_wm.json()["detected"])
        self.assertTrue(r_wm.json()["verified"])

        r_long = self.client.post(
            "/synthesize/long",
            json={
                "text": "Vanakkam! Testing long studio controls.",
                "voice_profile_id": pid,
                "params": {"language": "ta-en", "speed_ratio": 1.1, "format": "ulaw_8k", "normalize_loudness": True},
            },
        )
        self.assertEqual(r_long.status_code, 200)
        self.assertEqual(r_long.headers.get("content-type"), "audio/basic")

        with self.client.websocket_connect("/ws/synthesize") as ws:
            ws.send_text(json.dumps({"text": "Hello. World!", "voice_profile_id": pid}))
            ev_ttfa = ws.receive_json()
            self.assertEqual(ev_ttfa["event"], "ttfa")
            self.assertIn("ttfa_s", ev_ttfa)

        r_agent = self.client.post(
            "/agent/chat",
            json={"voice_profile_id": pid, "user_text": "வணக்கம்", "target_language": "ta-en", "register": "casual"},
        )
        self.assertEqual(r_agent.status_code, 200)
        self.assertIn("audio_base64", r_agent.json())

        self.assertEqual(self.client.get("/health").status_code, 200)
        self.assertEqual(self.client.get("/metrics").status_code, 200)

        r_del = self.client.delete(f"/profiles/{pid}")
        self.assertEqual(r_del.status_code, 200)
        receipt = r_del.json()["deletion_receipt"]
        self.assertRegex(receipt["receipt_sha256"], r"^[0-9a-f]{64}$")


if __name__ == "__main__":
    unittest.main()
