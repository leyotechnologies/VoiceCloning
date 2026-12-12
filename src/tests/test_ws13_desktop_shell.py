"""WS13.1 — Windows Desktop Shell, lifecycle supervision, session auth, and demo mode tests."""

from __future__ import annotations

import base64
from contextlib import ExitStack
from html.parser import HTMLParser
import os
from pathlib import Path
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import tomllib
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import httpx

_ROOT = Path(__file__).resolve().parents[2]
for _p in (str(_ROOT), str(_ROOT / "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from desktop import APP_WINDOW_TITLE
from desktop.launcher import launch_desktop_app, run_headless_smoke
from desktop.paths import _is_reparse_or_symlink, resolve_desktop_paths
from desktop.runtime import (
    DESKTOP_BACKEND_ENV_DEFAULTS,
    BackendStartupError,
    DesktopBackendSupervisor,
    DesktopSessionBridge,
    DesktopUIServer,
)
from desktop.security import (
    generate_session_token,
    load_or_create_master_key,
    protect_bytes,
    redact_sensitive_text,
    unprotect_bytes,
)
from engine.exceptions.errors import ProfileEncryptionError


_FAKE_DPAPI_PREFIX = b"VOXORA_TEST_DPAPI_V1:"


def _test_fake_protect(data: bytes) -> bytes:
    """Deterministic reversible ciphertext for non-Windows unit tests only (never used in production)."""
    encoded = base64.b64encode(bytes(b ^ 0xA5 for b in data))
    return _FAKE_DPAPI_PREFIX + encoded


def _test_fake_unprotect(cipher_blob: bytes) -> bytes:
    """Decrypt deterministic test blob or fail with RuntimeError on malformed/corrupt payloads."""
    if not cipher_blob.startswith(_FAKE_DPAPI_PREFIX):
        raise RuntimeError("Mock DPAPI CryptUnprotectData failed (invalid blob header).")
    raw_b64 = cipher_blob[len(_FAKE_DPAPI_PREFIX) :]
    try:
        decoded = base64.b64decode(raw_b64, validate=True)
    except Exception as exc:
        raise RuntimeError(f"Mock DPAPI CryptUnprotectData failed ({exc}).") from exc
    return bytes(b ^ 0xA5 for b in decoded)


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
        self._stack = ExitStack()
        if sys.platform != "win32":
            # Isolate Windows DPAPI on Linux/macOS CI using deterministic non-plaintext test mocks
            self._stack.enter_context(patch("desktop.security.protect_bytes", side_effect=_test_fake_protect))
            self._stack.enter_context(patch("desktop.security.unprotect_bytes", side_effect=_test_fake_unprotect))

    def tearDown(self) -> None:
        self._stack.close()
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
        self.assertEqual(public_methods, ["consume_bootstrap_token", "get_session_context"])
        ctx = bridge.get_session_context()
        self.assertEqual(ctx["token"], "tok-123")
        self.assertFalse(ctx["consumed"])
        # Single-use guard blocks subsequent token reads
        ctx_repeat = bridge.get_session_context()
        self.assertEqual(ctx_repeat["token"], "")
        self.assertTrue(ctx_repeat["consumed"])
        self.assertIsNone(bridge.consume_bootstrap_token())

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
        supervisor = DesktopBackendSupervisor(paths, startup_timeout_s=60.0)
        api_url = supervisor.start()
        child_pids: list[int] = []
        try:
            self.assertTrue(api_url.startswith("http://127.0.0.1:"))
            self.assertTrue(supervisor.is_running)
            try:
                import psutil
            except ImportError:
                psutil = None

            if psutil is not None and supervisor._proc is not None and psutil.pid_exists(supervisor._proc.pid):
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
        if psutil is not None:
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

    def test_ws13_1_1_f01_host_header_and_f04_single_use_bootstrap(self) -> None:
        paths = resolve_desktop_paths(self.temp_dir).ensure_dirs()
        tok = generate_session_token()
        ui_server = DesktopUIServer(paths, backend=None, session_token=tok)
        url = ui_server.start()
        port = ui_server.port
        assert port is not None
        try:
            def _raw_get(path: str, headers_list: list[tuple[str, str]]) -> int:
                lines = [f"GET {path} HTTP/1.1"] + [f"{k}: {v}" for k, v in headers_list] + ["Connection: close", "", ""]
                payload = "\r\n".join(lines).encode("ascii")
                with socket.create_connection(("127.0.0.1", port), timeout=3.0) as sock:
                    sock.sendall(payload)
                    resp_head = sock.recv(1024).decode("ascii", errors="replace")
                return int(resp_head.splitlines()[0].split()[1])

            # Disallowed / malformed / missing / duplicate Host headers rejected cleanly with 403
            for bad_headers in (
                [],
                [("Host", "evil.attacker:80")],
                [("Host", "app.voxora.local")],
                [("Host", f"127.0.0.1")],
                [("Host", "127.0.0.1:notaport")],
                [("Host", f"127.0.0.1:{port + 1}")],
                [("Host", f"127.0.0.1:{port}"), ("Host", f"localhost:{port}")],
            ):
                self.assertEqual(_raw_get("/", bad_headers), 403)
                self.assertEqual(_raw_get("/desktop/api/status", [*bad_headers, ("X-Voxora-Session", tok)]), 403)

            # Approved loopback and localhost Host values succeed consistently
            for ok_host in (f"127.0.0.1:{port}", f"localhost:{port}"):
                self.assertEqual(_raw_get("/", [("Host", ok_host)]), 200)
                self.assertEqual(_raw_get("/desktop/api/status", [("Host", ok_host)]), 401)
                self.assertEqual(
                    _raw_get("/desktop/api/status", [("Host", ok_host), ("X-Voxora-Session", tok)]),
                    200,
                )
        finally:
            ui_server.stop()

        # Verify single-use bridge when loaded event fires first
        bridge2 = DesktopSessionBridge("tok-abc")
        self.assertEqual(bridge2.consume_bootstrap_token(), "tok-abc")
        self.assertIsNone(bridge2.consume_bootstrap_token())
        self.assertTrue(bridge2.get_session_context()["consumed"])
        self.assertEqual(bridge2.get_session_context()["token"], "")

    def test_ws13_1_1_f02_deps_missing_pywebview_and_webview2_failure(self) -> None:
        pyproject = tomllib.loads((_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertIn("desktop", pyproject["project"]["optional-dependencies"])
        self.assertTrue(any("pywebview>=5.0" in dep for dep in pyproject["project"]["optional-dependencies"]["desktop"]))
        self.assertEqual(pyproject["project"]["scripts"]["voxora"], "voxora_cli:main")
        self.assertEqual(pyproject["project"]["gui-scripts"]["voxora-desktop"], "desktop.launcher:main")

        # 1. Missing pywebview triggers native error dialog cleanly without browser fallback
        with patch.dict(sys.modules, {"webview": None}), patch("desktop.launcher._show_native_error") as err_box, patch("webbrowser.open") as wb:
            rc = launch_desktop_app(data_dir=self.temp_dir)
        self.assertEqual(rc, 1)
        err_box.assert_called_once()
        self.assertIn("Desktop Shell Unavailable", err_box.call_args.args[0])
        self.assertIn("pywebview", err_box.call_args.args[1])
        self.assertIn("pip install .[desktop]", err_box.call_args.args[1])
        wb.assert_not_called()

        # 2. Missing WebView2 runtime exception cleans up services and shows native error
        fake_webview = MagicMock()
        fake_webview.create_window.return_value = MagicMock()
        fake_webview.start.side_effect = RuntimeError("WebView2 runtime not found")
        with patch.dict(sys.modules, {"webview": fake_webview}), patch("desktop.launcher._show_native_error") as err_box, patch("webbrowser.open") as wb:
            rc2 = launch_desktop_app(data_dir=self.temp_dir)
        self.assertEqual(rc2, 1)
        err_box.assert_called_once()
        self.assertIn("WebView2", err_box.call_args.args[0])
        self.assertIn("Microsoft Edge WebView2", err_box.call_args.args[1])
        self.assertIn("Evergreen Runtime", err_box.call_args.args[1])
        wb.assert_not_called()

    def test_ws13_1_1_f03_dpapi_corruption_preserves_key_file(self) -> None:
        paths = resolve_desktop_paths(self.temp_dir).ensure_dirs()
        key_file = paths.config_dir / "master_key.dpapi"
        corrupted = b"corrupted-dpapi-blob-do-not-overwrite"
        key_file.write_bytes(corrupted)

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("VOXORA_MASTER_KEY", None)
            with self.assertRaises(ProfileEncryptionError) as ctx:
                load_or_create_master_key(paths.config_dir)
            self.assertIn("preserved untouched", str(ctx.exception))
            self.assertEqual(key_file.read_bytes(), corrupted)

            with patch("desktop.launcher._show_native_error") as err_box:
                rc = launch_desktop_app(data_dir=self.temp_dir)
            self.assertEqual(rc, 1)
            err_box.assert_called_once()
            self.assertEqual(key_file.read_bytes(), corrupted)

    def test_ws13_1_1_f05_f06_shutdown_accessibility_env_scrub_and_symlinks(self) -> None:
        # Accessibility & single-use JS token cleanup verified in static assets
        html_text = (_ROOT / "src" / "desktop" / "ui" / "index.html").read_text(encoding="utf-8")
        css_text = (_ROOT / "src" / "desktop" / "ui" / "styles.css").read_text(encoding="utf-8")
        js_text = (_ROOT / "src" / "desktop" / "ui" / "app.js").read_text(encoding="utf-8")
        self.assertIn('class="skip-link" href="#main-content"', html_text)
        self.assertIn('aria-current="page"', html_text)
        self.assertIn(":focus-visible", css_text)
        self.assertIn(".skip-link", css_text)
        self.assertIn("delete window.__voxoraBootstrapToken", js_text)
        self.assertIn("aria-current", js_text)

        # F06: Symlinked ancestor directory rejected even when target dir does not exist yet
        real_parent = self.temp_dir / "real_parent"
        real_parent.mkdir()
        link_parent = self.temp_dir / "link_parent"
        try:
            os.symlink(real_parent, link_parent, target_is_directory=True)
            with self.assertRaises(RuntimeError):
                resolve_desktop_paths(link_parent / "VOXORA")
        except OSError:
            # Unprivileged Windows accounts without Developer Mode cannot create OS symlinks; verify via Path.is_symlink patch
            with patch.object(Path, "is_symlink", autospec=True, side_effect=lambda p: p.name == "link_parent"):
                with self.assertRaises(RuntimeError):
                    resolve_desktop_paths(self.temp_dir / "link_parent" / "VOXORA")

        # F06: Inherited dev/webhook flags scrubbed cleanly while production startup stays healthy
        dirty_env = {
            "VOXORA_DATA_DIR": str(self.temp_dir / "isolated_appdata"),
            "VOXORA_REQUIRE_GPU": "1",
            "VOXORA_ALEXA_SKILL_ID": "amzn1.ask.skill.dev",
            "VOXORA_ALEXA_VERIFY": "1",
            "VOXORA_CORS_ORIGINS": "*",
        }
        with patch.dict(os.environ, dirty_env, clear=False):
            paths = resolve_desktop_paths().ensure_dirs()
            sup = DesktopBackendSupervisor(paths, startup_timeout_s=60.0)
            sub_env = sup._build_subprocess_env(8123)
            self.assertNotIn("VOXORA_REQUIRE_GPU", sub_env)
            self.assertNotIn("VOXORA_ALEXA_SKILL_ID", sub_env)
            self.assertNotIn("VOXORA_ALEXA_VERIFY", sub_env)
            self.assertNotIn("VOXORA_CORS_ORIGINS", sub_env)
            self.assertEqual(sub_env["VOXORA_ENV"], "production")
            url = sup.start()
            proc = sup._proc
            try:
                with httpx.Client(timeout=3.0, trust_env=False) as client:
                    # Because VOXORA_REQUIRE_GPU=1 was scrubbed, /ready returns 200 cleanly on CPU or GPU
                    self.assertEqual(client.get(f"{url}/ready").status_code, 200)
            finally:
                sup.stop(timeout_s=5.0)
            self.assertFalse(sup.is_running)
            self.assertIsNotNone(proc)
            self.assertEqual(proc.returncode, 0)  # Graceful exit code 0 via control socket

        # F05: Forced fallback cleanup when a child ignores graceful shutdown
        stub_sup = DesktopBackendSupervisor(paths, startup_timeout_s=5.0)
        proc2 = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        stub_sup._proc = proc2
        stub_sup.stop(timeout_s=0.3)
        self.assertIsNotNone(proc2.poll())

    def test_ws13_1_2_r1_ntfs_junction_and_reparse_detection(self) -> None:
        # 1. Ordinary directory accepted cleanly
        ordinary = self.temp_dir / "ordinary_appdata"
        paths = resolve_desktop_paths(ordinary).ensure_dirs()
        self.assertFalse(_is_reparse_or_symlink(ordinary))
        self.assertTrue(paths.config_dir.is_dir())

        # 2. Live NTFS directory junction rejected on Windows when mklink /J permissions allow
        if sys.platform == "win32":
            target_dir = self.temp_dir / "outside_target"
            target_dir.mkdir()
            junction_dir = self.temp_dir / "junction_appdata"
            mk = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(junction_dir), str(target_dir)],
                capture_output=True,
                text=True,
            )
            if mk.returncode == 0 and junction_dir.exists():
                self.assertTrue(_is_reparse_or_symlink(junction_dir))
                with self.assertRaises(RuntimeError):
                    resolve_desktop_paths(junction_dir / "VOXORA")
                with patch.dict(os.environ, {"VOXORA_DATA_DIR": str(junction_dir / "VOXORA")}, clear=False):
                    with self.assertRaises(RuntimeError):
                        resolve_desktop_paths()

        # 3. Independently verify Python 3.11 Windows junction/reparse attributes even when is_symlink() is False
        fake_anc = (self.temp_dir / "mock_junction").resolve(strict=False)
        fake_anc.mkdir(exist_ok=True)
        real_lstat = os.lstat

        def _fake_lstat(p, *args, **kwargs):
            if Path(os.path.abspath(os.fspath(p))) == fake_anc:
                return SimpleNamespace(
                    st_mode=stat.S_IFDIR | 0o755,
                    st_file_attributes=getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400),
                    st_reparse_tag=getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003),
                )
            return real_lstat(p, *args, **kwargs)

        with patch("desktop.paths.os.lstat", side_effect=_fake_lstat):
            self.assertTrue(_is_reparse_or_symlink(fake_anc))
            with patch.dict(os.environ, {"VOXORA_DATA_DIR": str(fake_anc / "VOXORA")}, clear=False):
                with self.assertRaises(RuntimeError):
                    resolve_desktop_paths()

        # Default %LOCALAPPDATA%\VOXORA still resolves normally when VOXORA_DATA_DIR is unset
        with patch.dict(os.environ, {"LOCALAPPDATA": str(ordinary)}, clear=False):
            os.environ.pop("VOXORA_DATA_DIR", None)
            def_paths = resolve_desktop_paths()
            if os.name == "nt":
                self.assertEqual(def_paths.base_dir, (ordinary / "VOXORA").resolve())

    def test_ws13_1_2_r2_authenticated_shutdown_socket_and_retries(self) -> None:
        import time

        paths = resolve_desktop_paths(self.temp_dir).ensure_dirs()
        sup = DesktopBackendSupervisor(paths, startup_timeout_s=5.0)
        ctrl_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        ctrl_srv.bind(("127.0.0.1", 0))
        ctrl_srv.listen(4)
        ctrl_port = int(ctrl_srv.getsockname()[1])
        ctrl_secret = generate_session_token()
        sup._ctrl_srv = ctrl_srv
        sup._ctrl_secret = ctrl_secret
        self.assertIn(ctrl_secret, sup._secrets_to_scrub())
        self.assertNotIn(ctrl_secret, redact_sensitive_text(f"secret={ctrl_secret}", sup._secrets_to_scrub()))

        t = sup._start_control_accept_thread(ctrl_srv, ctrl_secret, proc=None, timeout_s=5.0)
        try:
            # 1. Wrong-secret connection is rejected and does NOT disable subsequent valid auth
            with socket.create_connection(("127.0.0.1", ctrl_port), timeout=2.0) as bad_sock:
                bad_sock.sendall(b"wrong-secret\n")
                # Peer closes cleanly
                self.assertEqual(bad_sock.recv(16), b"")
            self.assertIsNone(sup._ctrl_conn)

            # 2. Slow valid worker connecting after delay succeeds
            time.sleep(0.35)
            valid_sock = socket.create_connection(("127.0.0.1", ctrl_port), timeout=2.0)
            try:
                valid_sock.sendall((ctrl_secret + "\n").encode("ascii"))
                t.join(timeout=2.0)
                self.assertFalse(t.is_alive())
                self.assertIsNotNone(sup._ctrl_conn)
            finally:
                valid_sock.close()
        finally:
            sup.stop(timeout_s=1.0)
        self.assertIsNone(sup._ctrl_secret)

        # 3. Timeout expires safely without hanging when no valid worker connects
        sup_to = DesktopBackendSupervisor(paths, startup_timeout_s=0.35)
        srv2 = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv2.bind(("127.0.0.1", 0))
        srv2.listen(4)
        sup_to._ctrl_srv = srv2
        t2 = sup_to._start_control_accept_thread(srv2, "never-used-secret", proc=None, timeout_s=0.35)
        t2.join(timeout=2.0)
        self.assertFalse(t2.is_alive())
        self.assertIsNone(sup_to._ctrl_conn)
        sup_to.stop(timeout_s=0.2)

    def test_ws13_1_2_r3_runtime_env_sanitization_and_allowlist(self) -> None:
        paths = resolve_desktop_paths(self.temp_dir).ensure_dirs()
        dirty_parent = {
            "CUDA_VISIBLE_DEVICES": "0",
            "VOXORA_MIN_FREE_VRAM_GB": "0.01",
            "VOXORA_MIN_FREE_VRAM_LOADED_GB": "0.01",
            "VOXORA_GPU_LOCK_TIMEOUT_S": "999",
            "VOXORA_MAX_UPLOAD_MB": "500",
            "VOXORA_MAX_UPLOAD_BYTES": "999999999",
            "VOXORA_WS12_EMOTION_ENABLED": "1",
            "VOXORA_RATE_LIMIT_PER_MIN": "99999",
            "VOXORA_MAX_BATCH_ITEMS": "9999",
            "VOXORA_LLM_API_KEY": "dev-llm-key",
            "VOXORA_REWRITER": "gemini",
            "VOXORA_REQUIRE_GPU": "1",
            "VOXORA_ALEXA_SKILL_ID": "amzn1.ask.skill.dev",
            "VOXORA_UNEXPECTED_DEV_FLAG": "evil",
            "WEB_CONCURRENCY": "4",
            "UVICORN_WORKERS": "4",
        }
        with patch.dict(os.environ, dirty_parent, clear=False):
            sup = DesktopBackendSupervisor(paths, startup_timeout_s=60.0)
            child_env = sup._build_subprocess_env(8765)

        for k, v in DESKTOP_BACKEND_ENV_DEFAULTS.items():
            self.assertEqual(child_env[k], v)
        self.assertEqual(child_env["VOXORA_PORT"], "8765")
        self.assertEqual(child_env["VOXORA_STORAGE_DIR"], str(paths.storage_dir))
        self.assertEqual(child_env["VOXORA_OUTPUT_DIR"], str(paths.outputs_dir))
        self.assertEqual(child_env["VOXORA_MODEL_DIR"], str(paths.models_dir))
        self.assertEqual(child_env["HF_HOME"], str(paths.hf_cache_dir))
        self.assertEqual(child_env["VOXORA_MASTER_KEY"], sup.master_key)
        self.assertEqual(child_env["VOXORA_API_KEYS"], f"desktop_user:{sup.api_key}")

        # Required Windows/Python/CUDA runtime variables preserved
        self.assertEqual(child_env["CUDA_VISIBLE_DEVICES"], "0")
        self.assertIn("PYTHONPATH", child_env)
        if os.name == "nt":
            self.assertIn("SYSTEMROOT", {k.upper() for k in child_env})

        # Unapproved developer VOXORA_* overrides must NOT reach child process
        for blocked in (
            "VOXORA_MAX_UPLOAD_BYTES",
            "VOXORA_RATE_LIMIT_PER_MIN",
            "VOXORA_MAX_BATCH_ITEMS",
            "VOXORA_LLM_API_KEY",
            "VOXORA_REWRITER",
            "VOXORA_REQUIRE_GPU",
            "VOXORA_ALEXA_SKILL_ID",
            "VOXORA_UNEXPECTED_DEV_FLAG",
        ):
            self.assertNotIn(blocked, child_env)

    def test_production_dpapi_fails_closed_when_unavailable(self) -> None:
        paths = resolve_desktop_paths(self.temp_dir).ensure_dirs()
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("VOXORA_MASTER_KEY", None)
            with patch(
                "desktop.security.protect_bytes",
                side_effect=RuntimeError("DPAPI encryption is only available on Windows hosts."),
            ):
                with self.assertRaises(ProfileEncryptionError) as ctx:
                    load_or_create_master_key(paths.config_dir)
                self.assertIn("Unable to create DPAPI-protected encryption key", str(ctx.exception))


@unittest.skipUnless(sys.platform == "win32", "Native Windows DPAPI and NTFS junction integration tests")
class TestWS13WindowsNativeIntegration(unittest.TestCase):
    """Windows-native integration tests exercising unmocked CryptProtectData and NTFS junctions."""

    def setUp(self) -> None:
        self.temp_dir = Path(tempfile.mkdtemp(prefix="voxora_win_native_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_windows_native_dpapi_roundtrip_and_corrupt_key_preservation(self) -> None:
        raw = b"native-dpapi-roundtrip-secret"
        encrypted = protect_bytes(raw)
        self.assertNotEqual(encrypted, raw)
        self.assertEqual(unprotect_bytes(encrypted), raw)

        paths = resolve_desktop_paths(self.temp_dir).ensure_dirs()
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("VOXORA_MASTER_KEY", None)
            k1 = load_or_create_master_key(paths.config_dir)
            k2 = load_or_create_master_key(paths.config_dir)
            self.assertEqual(k1, k2)

            key_file = paths.config_dir / "master_key.dpapi"
            corrupt = b"corrupt-native-dpapi-payload"
            key_file.write_bytes(corrupt)
            with self.assertRaises(ProfileEncryptionError) as ctx:
                load_or_create_master_key(paths.config_dir)
            self.assertIn("preserved untouched", str(ctx.exception))
            self.assertEqual(key_file.read_bytes(), corrupt)

    def test_windows_native_ntfs_junction_rejection(self) -> None:
        target_dir = self.temp_dir / "target"
        target_dir.mkdir()
        junction_dir = self.temp_dir / "junction"
        mk = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(junction_dir), str(target_dir)],
            capture_output=True,
            text=True,
        )
        if mk.returncode != 0 or not junction_dir.exists():
            self.skipTest(f"NTFS junction creation not permitted in current environment: {mk.stderr.strip()}")
        self.assertTrue(_is_reparse_or_symlink(junction_dir))
        with self.assertRaises(RuntimeError):
            resolve_desktop_paths(junction_dir / "VOXORA")


if __name__ == "__main__":
    unittest.main()
