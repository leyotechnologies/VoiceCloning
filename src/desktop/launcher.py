"""Application launcher and clean lifecycle orchestration for VOXORA — AI Voice Studio."""

from __future__ import annotations

import argparse
from contextlib import suppress
import ctypes
import os
from pathlib import Path
import socket
import sys
import threading
from typing import Optional, Sequence

_SRC_DIR = Path(__file__).resolve().parents[1]
_ROOT_DIR = _SRC_DIR.parent
for _p in (str(_SRC_DIR), str(_ROOT_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from desktop import APP_WINDOW_TITLE
from desktop.paths import resolve_desktop_paths
from desktop.runtime import (
    BackendStartupError,
    DesktopBackendSupervisor,
    DesktopSessionBridge,
    DesktopUIServer,
)
from desktop.security import generate_session_token, load_or_create_master_key
from engine.exceptions.errors import ProfileEncryptionError

_ASSETS_DIR = Path(__file__).resolve().parent / "assets"


def _show_native_error(title: str, message: str) -> None:
    """Display a user-friendly Windows error dialog without falling back to a browser."""
    if sys.stderr is not None:
        with suppress(OSError):
            print(f"{title}: {message}", file=sys.stderr)
    if sys.platform == "win32":
        with suppress(Exception):
            ctypes.windll.user32.MessageBoxW(None, message, title, 0x00000010 | 0x00010000)


def _run_backend_worker(host: str, port: int, *, shutdown_port: Optional[int] = None) -> int:
    """Entrypoint invoked cleanly inside a windowless subprocess for uvicorn single-worker serving."""
    import uvicorn

    for _p in (str(_SRC_DIR), str(_ROOT_DIR)):
        if _p not in sys.path:
            sys.path.insert(0, _p)

    config = uvicorn.Config(
        "api.app:app",
        host=host,
        port=port,
        workers=1,
        log_level="warning",
        access_log=False,
        use_colors=False,
    )
    server = uvicorn.Server(config)

    ctrl_secret = os.environ.pop("VOXORA_DESKTOP_SHUTDOWN_SECRET", "").strip()
    if shutdown_port is not None and ctrl_secret:
        def _watch_control_socket() -> None:
            try:
                sock = socket.create_connection(("127.0.0.1", shutdown_port), timeout=5.0)
                sock.sendall((ctrl_secret + "\n").encode("ascii"))
                sock.settimeout(None)
                while True:
                    chunk = sock.recv(64)
                    if not chunk or b"SHUTDOWN" in chunk:
                        server.should_exit = True
                        break
                sock.close()
            except Exception:
                server.should_exit = True

        threading.Thread(target=_watch_control_socket, name="voxora-ctrl-shutdown", daemon=True).start()

    server.run()
    return 0


def run_headless_smoke(data_dir: Optional[Path] = None) -> int:
    """Start UI + backend cleanly, verify health/auth/status payloads, and shut down without opening a GUI."""
    import httpx

    paths = resolve_desktop_paths(data_dir).ensure_dirs()
    master_key = load_or_create_master_key(paths.config_dir)
    backend_key = generate_session_token()
    session_token = generate_session_token()
    backend = DesktopBackendSupervisor(
        paths,
        startup_timeout_s=60.0,
        master_key=master_key,
        api_key=backend_key,
    )
    ui_server = DesktopUIServer(paths, backend=backend, session_token=session_token)
    try:
        backend.start()
        ui_url = ui_server.start()
        with httpx.Client(timeout=3.0, trust_env=False) as client:
            unauth = client.get(f"{ui_url}desktop/api/status")
            if unauth.status_code != 401:
                raise RuntimeError(f"Expected 401 for unauthenticated desktop API request, got {unauth.status_code}")
            auth = client.get(
                f"{ui_url}desktop/api/status",
                headers={"X-Voxora-Session": session_token},
            )
            if auth.status_code != 200:
                raise RuntimeError(f"Expected 200 for authenticated desktop status, got {auth.status_code}")
        return 0
    finally:
        ui_server.stop()
        backend.stop()


def launch_desktop_app(data_dir: Optional[Path] = None) -> int:
    """Start the managed backend + loopback UI server and open the pywebview desktop window."""
    try:
        import webview
    except ImportError:
        _show_native_error(
            "VOXORA — Desktop Shell Unavailable",
            "The required desktop UI package (pywebview) is not installed.\n"
            "Install optional desktop dependencies ('pip install .[desktop]') or reinstall using VOXORA_Setup.exe.",
        )
        return 1

    try:
        paths = resolve_desktop_paths(data_dir).ensure_dirs()
        master_key = load_or_create_master_key(paths.config_dir)
    except (ProfileEncryptionError, RuntimeError, OSError) as exc:
        _show_native_error("VOXORA — Startup Error", str(exc))
        return 1

    backend_key = generate_session_token()
    session_token = generate_session_token()

    backend = DesktopBackendSupervisor(
        paths,
        startup_timeout_s=60.0,
        master_key=master_key,
        api_key=backend_key,
    )
    startup_error: Optional[str] = None
    try:
        backend.start()
    except BackendStartupError as exc:
        startup_error = str(exc)

    ui_server = DesktopUIServer(
        paths,
        backend=backend if startup_error is None else None,
        session_token=session_token,
        backend_startup_error=startup_error,
    )
    if startup_error is not None:
        ui_server.log_event(f"Backend startup failure: {startup_error}")

    ui_url = ui_server.start()
    bridge = DesktopSessionBridge(session_token=session_token)
    icon_path = _ASSETS_DIR / ("voxora.ico" if sys.platform == "win32" else "voxora.png")

    try:
        window = webview.create_window(
            title=APP_WINDOW_TITLE,
            url=ui_url,
            js_api=bridge,
            width=1320,
            height=840,
            min_size=(1060, 680),
            background_color="#0b1120",
            text_select=True,
        )

        def _on_loaded() -> None:
            if window is not None:
                tok = bridge.consume_bootstrap_token()
                if tok:
                    with suppress(Exception):
                        window.evaluate_js(f"window.__voxoraBootstrapToken && window.__voxoraBootstrapToken({tok!r});")

        def _on_closing() -> None:
            ui_server.log_event("Desktop window closing; stopping local services.")
            ui_server.stop()
            backend.stop()

        if window is not None:
            window.events.loaded += _on_loaded
            window.events.closing += _on_closing

        webview.start(
            icon=str(icon_path) if icon_path.is_file() else None,
            private_mode=True,
            debug=False,
        )
    except Exception as exc:
        ui_server.log_event(f"WebView2 initialization failed: {exc}")
        _show_native_error(
            "VOXORA — WebView2 Runtime Required",
            "Microsoft Edge WebView2 Runtime could not be initialized on this PC.\n"
            "Please install the Microsoft Edge WebView2 Evergreen Runtime from Microsoft and relaunch VOXORA.\n\n"
            f"Details: {exc}",
        )
        return 1
    finally:
        ui_server.stop()
        backend.stop()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="VOXORA — AI Voice Studio Desktop Launcher")
    parser.add_argument("--data-dir", type=Path, default=None, help="Override per-user desktop data directory.")
    parser.add_argument("--headless-smoke", action="store_true", help="Run headless startup/auth/shutdown smoke test.")
    parser.add_argument("--backend-worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--shutdown-port", type=int, default=None, help=argparse.SUPPRESS)
    parser.add_argument("--host", default="127.0.0.1", help=argparse.SUPPRESS)
    parser.add_argument("--port", type=int, default=8000, help=argparse.SUPPRESS)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    if args.backend_worker:
        return _run_backend_worker(host=args.host, port=args.port, shutdown_port=args.shutdown_port)
    if args.headless_smoke:
        return run_headless_smoke(data_dir=args.data_dir)
    return launch_desktop_app(data_dir=args.data_dir)


if __name__ == "__main__":
    raise SystemExit(main())
