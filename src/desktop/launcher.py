"""Application launcher and clean lifecycle orchestration for VOXORA — AI Voice Studio."""

from __future__ import annotations

import argparse
from contextlib import suppress
import os
from pathlib import Path
import sys
from typing import List, Optional, Sequence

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

_ASSETS_DIR = Path(__file__).resolve().parent / "assets"


def _run_backend_worker(host: str, port: int) -> int:
    """Entrypoint invoked cleanly inside a windowless subprocess for uvicorn single-worker serving."""
    import uvicorn

    for _p in (str(_SRC_DIR), str(_ROOT_DIR)):
        if _p not in sys.path:
            sys.path.insert(0, _p)
    uvicorn.run(
        "api.app:app",
        host=host,
        port=port,
        workers=1,
        log_level="warning",
        access_log=False,
        use_colors=False,
    )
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
        startup_timeout_s=45.0,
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
    import webview

    paths = resolve_desktop_paths(data_dir).ensure_dirs()
    master_key = load_or_create_master_key(paths.config_dir)
    backend_key = generate_session_token()
    session_token = generate_session_token()

    backend = DesktopBackendSupervisor(
        paths,
        startup_timeout_s=45.0,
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
            with suppress(Exception):
                window.evaluate_js(f"window.__voxoraBootstrapToken && window.__voxoraBootstrapToken({session_token!r});")

    def _on_closing() -> None:
        ui_server.log_event("Desktop window closing; stopping local services.")
        ui_server.stop()
        backend.stop()

    if window is not None:
        window.events.loaded += _on_loaded
        window.events.closing += _on_closing

    try:
        webview.start(
            icon=str(icon_path) if icon_path.is_file() else None,
            private_mode=True,
            debug=False,
        )
    finally:
        ui_server.stop()
        backend.stop()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="VOXORA — AI Voice Studio Desktop Launcher")
    parser.add_argument("--data-dir", type=Path, default=None, help="Override per-user desktop data directory.")
    parser.add_argument("--headless-smoke", action="store_true", help="Run headless startup/auth/shutdown smoke test.")
    parser.add_argument("--backend-worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--host", default="127.0.0.1", help=argparse.SUPPRESS)
    parser.add_argument("--port", type=int, default=8000, help=argparse.SUPPRESS)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    if args.backend_worker:
        return _run_backend_worker(host=args.host, port=args.port)
    if args.headless_smoke:
        return run_headless_smoke(data_dir=args.data_dir)
    return launch_desktop_app(data_dir=args.data_dir)


if __name__ == "__main__":
    raise SystemExit(main())
