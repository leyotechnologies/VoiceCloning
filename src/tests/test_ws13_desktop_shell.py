"""WS13.1 — Windows Desktop Shell, lifecycle supervision, session auth, and demo mode tests."""

from __future__ import annotations

from html.parser import HTMLParser
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import httpx

_ROOT = Path(__file__).resolve().parents[2]
for _p in (str(_ROOT), str(_ROOT / "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from desktop import APP_WINDOW_TITLE
from desktop.launcher import launch_desktop_app, run_headless_smoke
from desktop.paths import resolve_desktop_paths
from desktop.runtime import (
    BackendStartupError,
    DesktopBackendSupervisor,
    DesktopSessionBridge,
    DesktopUIServer,
)
from desktop.security import generate_session_token, load_or_create_master_key, redact_sensitive_text


class _StudioHTMLInspector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.routes: list[str] = []
        self.views: list[str] = []
        self.inline_scripts = 0
        self.inline_styles = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        amap = dict(attrs)
        if tag == "button" and "data-route" in amap and amap["data-route"]:
            self.routes.append(amap["data-route"])
        if tag == "section" and "data-view" in amap and amap["data-view"]:
            self.views.append(amap["data-view"])
        if tag == "script" and not amap.get("src"):
            self.inline_scripts += 1
        if tag == "style":
            self.inline_styles += 1


class TestWS13DesktopShell(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = Path(tempfile.mkdtemp(prefix="voxora_ws13_"))

    def tearDown(self) -> None:
        import shutil

        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_paths_isolation_dpapi_and_log_redaction(self) -> None:
        paths = resolve_desktop_paths(self.temp_dir).ensure_dirs()
        expected_dirs = {
            paths.config_dir,
            paths.logs_dir,
            paths.outputs_dir,
            paths.storage_dir,
            paths.cache_dir,
            paths.hf_cache_dir,
            paths.models_dir,
        }
        for d in expected_dirs:
            self.assertTrue(d.is_dir())
        self.assertTrue(paths.is_isolated_from(r"C:\Program Files\VOXORA"))
        self.assertFalse(paths.is_isolated_from(self.temp_dir))

        # Windows %LOCALAPPDATA%\VOXORA default check when env cleared
        with patch.dict(os.environ, {"VOXORA_DATA_DIR": "", "LOCALAPPDATA": str(self.temp_dir)}, clear=False):
            os.environ.pop("VOXORA_DATA_DIR", None)
            win_paths = resolve_desktop_paths()
            if os.name == "nt":
                self.assertEqual(win_paths.base_dir, (self.temp_dir / "VOXORA").resolve())

        # Per-user DPAPI master key persistence (clearing any existing VOXORA_MASTER_KEY)
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("VOXORA_MASTER_KEY", None)
            key1 = load_or_create_master_key(paths.config_dir)
            key2 = load_or_create_master_key(paths.config_dir)
            self.assertEqual(key1, key2)
            self.assertTrue((paths.config_dir / "master_key.dpapi").is_file())
            self.assertNotEqual((paths.config_dir / "master_key.dpapi").read_bytes(), key1.encode("ascii"))

            scrubbed = redact_sensitive_text(
                f"VOXORA_MASTER_KEY={key1} x-api-key: secret_tok Authorization: Bearer abc123",
                extra_secrets=[key1, "secret_tok"],
            )
            self.assertNotIn(key1, scrubbed)
            self.assertNotIn("secret_tok", scrubbed)
            self.assertNotIn("abc123", scrubbed)

    def test_static_frontend_nine_sections_and_strict_csp(self) -> None:
        ui_dir = _ROOT / "src" / "desktop" / "ui"
        assets_dir = _ROOT / "src" / "desktop" / "assets"
        html_text = (ui_dir / "index.html").read_text(encoding="utf-8")
        css_text = (ui_dir / "styles.css").read_text(encoding="utf-8")
        js_text = (ui_dir / "app.js").read_text(encoding="utf-8")

        self.assertTrue((assets_dir / "voxora.ico").is_file())
        self.assertTrue((assets_dir / "voxora.png").is_file())
        self.assertTrue((assets_dir / "voxora_mark.svg").is_file())
        self.assertGreater(len(css_text), 200)

        inspector = _StudioHTMLInspector()
        inspector.feed(html_text)
        expected_routes = [
            "dashboard",
            "voice-studio",
            "voice-profiles",
            "emotion-studio",
            "audio-library",
            "model-manager",
            "diagnostics",
            "settings",
            "about",
        ]
        self.assertEqual(inspector.routes, expected_routes)
        self.assertEqual(inspector.views, expected_routes)
        self.assertEqual(inspector.inline_scripts, 0)
        self.assertEqual(inspector.inline_styles, 0)
        for route in expected_routes:
            self.assertIn(f'"{route}"' if "-" in route else f"{route}:", js_text)
        self.assertIn("VOXORA — AI Voice Studio", html_text)
        self.assertIn("Demo Mode", html_text)
        self.assertIn("Not Connected Yet", html_text.replace("Not connected yet", "Not Connected Yet"))

    def test_js_bridge_minimal_and_ui_session_auth_and_demo_mode(self) -> None:
        bridge = DesktopSessionBridge(session_token="tok-123")
        public_methods = [m for m in dir(bridge) if not m.startswith("_")]
        self.assertEqual(public_methods, ["get_session_context"])
        ctx = bridge.get_session_context()
        self.assertEqual(ctx["token"], "tok-123")

        paths = resolve_desktop_paths(self.temp_dir).ensure_dirs()
        session_tok = generate_session_token()
        ui_server = DesktopUIServer(paths, backend=None, session_token=session_tok, backend_startup_error="Demo test")
        url = ui_server.start()
        try:
            with httpx.Client(timeout=3.0, trust_env=False) as client:
                # Static UI served with strict headers
                root_resp = client.get(url)
                self.assertEqual(root_resp.status_code, 200)
                self.assertEqual(root_resp.headers.get("x-frame-options"), "DENY")
                self.assertEqual(root_resp.headers.get("x-content-type-options"), "nosniff")
                self.assertIn("default-src 'self'", root_resp.headers.get("content-security-policy", ""))

                # Path traversal blocked
                trav = client.get(f"{url}assets/../ui/index.html")
                self.assertIn(trav.status_code, (403, 404))

                # Missing / invalid / query-string tokens rejected with 401
                self.assertEqual(client.get(f"{url}desktop/api/status").status_code, 401)
                self.assertEqual(
                    client.get(f"{url}desktop/api/status", headers={"X-Voxora-Session": "wrong-token"}).status_code,
                    401,
                )
                self.assertEqual(
                    client.get(f"{url}desktop/api/status?token={session_tok}").status_code,
                    401,
                )

                # Valid token succeeds and returns Demo Mode payload without model weights or GPU
                with patch("desktop.runtime.torch.cuda.is_available", return_value=False):
                    ok = client.get(f"{url}desktop/api/status", headers={"X-Voxora-Session": session_tok})
                self.assertEqual(ok.status_code, 200)
                body = ok.json()
                self.assertTrue(body["demo_mode"]["active"])
                self.assertFalse(body["demo_mode"]["synthesis_ready"])
                self.assertFalse(body["hardware"]["cuda_available"])
                self.assertFalse(body["hardware"]["omnivoice_weights_present"])
                self.assertEqual(len(body["taxonomy"]["emotions"]), 8)
                self.assertIn("disgusted", body["taxonomy"]["emotions"])
                self.assertEqual(body["audio_library"]["count"], 0)
        finally:
            ui_server.stop()

    def test_real_backend_startup_auth_and_clean_shutdown(self) -> None:
        paths = resolve_desktop_paths(self.temp_dir).ensure_dirs()
        supervisor = DesktopBackendSupervisor(paths, startup_timeout_s=45.0)
        api_url = supervisor.start()
        child_pids: list[int] = []
        try:
            self.assertTrue(api_url.startswith("http://127.0.0.1:"))
            self.assertTrue(supervisor.is_running)
            import psutil

            if supervisor._proc is not None and psutil.pid_exists(supervisor._proc.pid):
                child_pids = [c.pid for c in psutil.Process(supervisor._proc.pid).children(recursive=True)]

            with httpx.Client(timeout=3.0, trust_env=False) as client:
                self.assertEqual(client.get(f"{api_url}/health").status_code, 200)
                self.assertEqual(client.get(f"{api_url}/ready").status_code, 200)
                # Backend requires per-launch API key
                self.assertEqual(client.get(f"{api_url}/profiles").status_code, 401)
                self.assertEqual(
                    client.get(f"{api_url}/profiles", headers={"X-API-Key": "wrong-key"}).status_code,
                    401,
                )
                self.assertEqual(
                    client.get(f"{api_url}/profiles", headers={"X-API-Key": supervisor.api_key}).status_code,
                    200,
                )
        finally:
            proc = supervisor._proc
            supervisor.stop()

        self.assertFalse(supervisor.is_running)
        self.assertIsNotNone(proc)
        self.assertIsNotNone(proc.poll())  # Zero orphaned shim process left behind
        for cpid in child_pids:
            self.assertFalse(psutil.pid_exists(cpid))  # Zero orphaned venv child worker left behind

        # Headless desktop end-to-end smoke reuses the same isolated storage dir cleanly after lock release
        self.assertEqual(run_headless_smoke(data_dir=self.temp_dir), 0)

    def test_startup_failure_and_pywebview_window_wiring(self) -> None:
        paths = resolve_desktop_paths(self.temp_dir).ensure_dirs()
        bad_sup = DesktopBackendSupervisor(paths, startup_timeout_s=3.0)
        with patch.object(
            bad_sup,
            "_build_subprocess_cmd",
            return_value=[sys.executable, "-c", "import sys; print('VOXORA_MASTER_KEY=leaked'); sys.exit(2)"],
        ):
            with self.assertRaises(BackendStartupError) as ctx:
                bad_sup.start()
            self.assertIn("exited during startup", str(ctx.exception))
            self.assertNotIn("leaked", str(ctx.exception))

        # Verify launch_desktop_app configures pywebview cleanly and stops backend on exit
        fake_window = MagicMock()
        fake_window.events.loaded = []
        fake_window.events.closing = []

        class _EventList(list):
            def __iadd__(self, fn):
                self.append(fn)
                return self

        fake_window.events.loaded = _EventList()
        fake_window.events.closing = _EventList()

        fake_webview = MagicMock()
        fake_webview.create_window.return_value = fake_window

        def _simulate_start(**kwargs):
            for fn in fake_window.events.loaded:
                fn()
            for fn in fake_window.events.closing:
                fn()

        fake_webview.start.side_effect = _simulate_start

        with patch.dict(sys.modules, {"webview": fake_webview}):
            rc = launch_desktop_app(data_dir=self.temp_dir)

        self.assertEqual(rc, 0)
        call_kw = fake_webview.create_window.call_args.kwargs
        self.assertEqual(call_kw["title"], APP_WINDOW_TITLE)
        self.assertEqual(call_kw["min_size"], (1060, 680))
        self.assertTrue(call_kw["url"].startswith("http://127.0.0.1:"))
        self.assertIsInstance(call_kw["js_api"], DesktopSessionBridge)


if __name__ == "__main__":
    unittest.main()
