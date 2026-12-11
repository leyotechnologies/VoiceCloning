"""Backend subprocess supervisor, loopback static/API shell server, and runtime diagnostics."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from functools import partial
import hmac
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import platform
import socket
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Dict, IO, List, Optional, Tuple
from urllib.parse import unquote, urlsplit

import httpx
import torch

from desktop import APP_MILESTONE, APP_NAME, APP_SUBTITLE, APP_VERSION
from desktop.paths import DesktopPaths, resolve_desktop_paths
from desktop.security import generate_session_token, load_or_create_master_key, redact_sensitive_text
from engine.emotion.taxonomy import (
    WS12_CONTEXTUAL_TAGS,
    WS12_DELIVERY_STYLES,
    WS12_EMOTION_LABELS,
    WS12_UNDETERMINED_LABELS,
    is_ws12_emotion_enabled,
)

_UI_DIR = Path(__file__).resolve().parent / "ui"
_ASSETS_DIR = Path(__file__).resolve().parent / "assets"
_SRC_DIR = Path(__file__).resolve().parents[1]
_ROOT_DIR = _SRC_DIR.parent

# Deterministic production defaults applied after stripping all inherited VOXORA_* env overrides.
DESKTOP_BACKEND_ENV_DEFAULTS: Dict[str, str] = {
    "VOXORA_ENV": "production",
    "VOXORA_HOST": "127.0.0.1",
    "VOXORA_WORKERS": "1",
    "WEB_CONCURRENCY": "1",
    "UVICORN_WORKERS": "1",
    "VOXORA_PRELOAD_MODEL": "0",
    "VOXORA_MIN_FREE_VRAM_GB": "2.5",
    "VOXORA_MIN_FREE_VRAM_LOADED_GB": "0.75",
    "VOXORA_GPU_LOCK_TIMEOUT_S": "30.0",
    "VOXORA_MAX_UPLOAD_MB": "25",
    "VOXORA_WS12_EMOTION_ENABLED": "0",
}

_MIME_TYPES: Dict[str, str] = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".json": "application/json; charset=utf-8",
}

_SECURITY_HEADERS: Dict[str, str] = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
    "Content-Security-Policy": (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self'; "
        "img-src 'self' data:; "
        "connect-src 'self'; "
        "frame-ancestors 'none'"
    ),
}


class BackendStartupError(RuntimeError):
    """Raised when the managed local VOXORA backend fails to start or become healthy."""


def _reserve_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _select_windowless_python() -> str:
    """Return pythonw.exe on non-frozen Windows when launching headless backend worker cleanly."""
    exe = Path(sys.executable)
    if getattr(sys, "frozen", False):
        return str(exe)
    if sys.platform == "win32" and exe.name.lower() == "python.exe":
        pw = exe.with_name("pythonw.exe")
        if pw.is_file():
            return str(pw)
    return str(exe)


if sys.platform == "win32":
    _kernel32 = ctypes.windll.kernel32
    _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
    _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000

    class _IO_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_uint64),
            ("WriteOperationCount", ctypes.c_uint64),
            ("OtherOperationCount", ctypes.c_uint64),
            ("ReadTransferCount", ctypes.c_uint64),
            ("WriteTransferCount", ctypes.c_uint64),
            ("OtherTransferCount", ctypes.c_uint64),
        ]

    class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
            ("IoInfo", _IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    def _create_kill_on_close_job(pid: int) -> Optional[int]:
        job = _kernel32.CreateJobObjectW(None, None)
        if not job:
            return None
        info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        ok = _kernel32.SetInformationJobObject(
            job,
            _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
            ctypes.byref(info),
            ctypes.sizeof(info),
        )
        if not ok:
            _kernel32.CloseHandle(job)
            return None
        proc_handle = _kernel32.OpenProcess(0x1F0FFF, False, pid)
        if not proc_handle:
            _kernel32.CloseHandle(job)
            return None
        try:
            if not _kernel32.AssignProcessToJobObject(job, proc_handle):
                _kernel32.CloseHandle(job)
                return None
        finally:
            _kernel32.CloseHandle(proc_handle)
        return int(job)

    def _close_job_handle_only(job: Optional[int]) -> None:
        if job:
            try:
                _kernel32.CloseHandle(wintypes.HANDLE(job))
            except Exception:
                pass

    def _terminate_and_close_job(job: Optional[int]) -> None:
        if job:
            try:
                _kernel32.TerminateJobObject(wintypes.HANDLE(job), 0)
            except Exception:
                pass
            _close_job_handle_only(job)

else:

    def _create_kill_on_close_job(pid: int) -> Optional[int]:
        return None

    def _close_job_handle_only(job: Optional[int]) -> None:
        return None

    def _terminate_and_close_job(job: Optional[int]) -> None:
        return None


def _read_redacted_log_tail(
    log_path: Path,
    *,
    max_lines: int = 80,
    secrets_to_scrub: tuple[str, ...] = (),
) -> List[str]:
    if not log_path.is_file():
        return []
    try:
        lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    tail = lines[-max_lines:]
    return [redact_sensitive_text(line, secrets_to_scrub) for line in tail]


def _probe_hardware_capabilities(paths: DesktopPaths) -> Dict[str, Any]:
    cuda_available = False
    gpu_name: Optional[str] = None
    free_vram_gb: Optional[float] = None
    total_vram_gb: Optional[float] = None
    try:
        cuda_available = bool(torch.cuda.is_available())
        if cuda_available:
            gpu_name = str(torch.cuda.get_device_name(0))
            free_b, total_b = torch.cuda.mem_get_info()
            free_vram_gb = round(free_b / (1024**3), 2)
            total_vram_gb = round(total_b / (1024**3), 2)
    except Exception:
        cuda_available = False

    omni_dir = paths.models_dir / "OmniVoice"
    omni_weights_present = (omni_dir / "config.json").is_file() and (
        (omni_dir / "model.safetensors").is_file()
        or any(omni_dir.glob("*.safetensors"))
    )

    try:
        import importlib.util

        omnivoice_installed = importlib.util.find_spec("omnivoice") is not None
    except Exception:
        omnivoice_installed = False

    return {
        "os": platform.platform(),
        "machine": platform.machine(),
        "python_version": platform.python_version(),
        "cpu_count": os.cpu_count() or 1,
        "cuda_available": cuda_available,
        "gpu_name": gpu_name,
        "free_vram_gb": free_vram_gb,
        "total_vram_gb": total_vram_gb,
        "disk_free_gb": paths.free_disk_gb(),
        "omnivoice_package_installed": omnivoice_installed,
        "omnivoice_weights_present": omni_weights_present,
        "omnivoice_model_dir": str(omni_dir),
    }


class DesktopBackendSupervisor:
    """Supervises a local loopback-only single-worker VOXORA FastAPI backend subprocess."""

    def __init__(
        self,
        paths: Optional[DesktopPaths] = None,
        *,
        startup_timeout_s: float = 60.0,
        master_key: Optional[str] = None,
        api_key: Optional[str] = None,
    ) -> None:
        self.paths = (paths or resolve_desktop_paths()).ensure_dirs()
        self.startup_timeout_s = float(startup_timeout_s)
        self.master_key = master_key or load_or_create_master_key(self.paths.config_dir)
        self.api_key = api_key or generate_session_token()
        self.port: Optional[int] = None
        self.base_url: Optional[str] = None
        self._proc: Optional[subprocess.Popen[bytes]] = None
        self._job_handle: Optional[int] = None
        self._log_fh: Optional[IO[bytes]] = None
        self._ctrl_srv: Optional[socket.socket] = None
        self._ctrl_conn: Optional[socket.socket] = None
        self._ctrl_secret: Optional[str] = None
        self._lock = threading.Lock()
        self.backend_log_path = self.paths.logs_dir / "backend.log"

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    def _build_subprocess_cmd(self, port: int, shutdown_port: Optional[int] = None) -> List[str]:
        exe = _select_windowless_python()
        args = ["--backend-worker", "--host", "127.0.0.1", "--port", str(port)]
        if shutdown_port is not None:
            args.extend(["--shutdown-port", str(shutdown_port)])
        if getattr(sys, "frozen", False):
            return [exe, *args]
        return [exe, "-m", "desktop.launcher", *args]

    def _build_subprocess_env(self, port: int) -> Dict[str, str]:
        env = os.environ.copy()
        # Strip ALL inherited VOXORA_* and worker overrides so no dev/webhook flags can leak in.
        for key in [k for k in env if k.upper().startswith("VOXORA_")]:
            env.pop(key, None)
        for key in ("WEB_CONCURRENCY", "UVICORN_WORKERS"):
            env.pop(key, None)

        # Preserve OS/Python/CUDA runtime variables while enforcing isolated desktop defaults.
        existing_pp = env.get("PYTHONPATH", "").strip()
        base_pp = f"{_SRC_DIR}{os.pathsep}{_ROOT_DIR}"
        env["PYTHONPATH"] = f"{base_pp}{os.pathsep}{existing_pp}" if existing_pp else base_pp
        env.update(DESKTOP_BACKEND_ENV_DEFAULTS)
        env["VOXORA_PORT"] = str(port)
        env["VOXORA_STORAGE_DIR"] = str(self.paths.storage_dir)
        env["VOXORA_OUTPUT_DIR"] = str(self.paths.outputs_dir)
        env["VOXORA_MODEL_DIR"] = str(self.paths.models_dir)
        env["HF_HOME"] = str(self.paths.hf_cache_dir)
        env["VOXORA_MASTER_KEY"] = self.master_key
        env["VOXORA_API_KEYS"] = f"desktop_user:{self.api_key}"
        return env

    def start(self) -> str:
        """Launch the local FastAPI backend and wait until GET /health responds HTTP 200."""
        with self._lock:
            if self._proc is not None and self._proc.poll() is None and self.base_url:
                return self.base_url

            self.paths.ensure_dirs()
            port = _reserve_loopback_port()
            ctrl_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            ctrl_srv.bind(("127.0.0.1", 0))
            ctrl_srv.listen(4)
            ctrl_port = int(ctrl_srv.getsockname()[1])
            ctrl_secret = generate_session_token()

            cmd = self._build_subprocess_cmd(port, shutdown_port=ctrl_port)
            env = self._build_subprocess_env(port)
            env["VOXORA_DESKTOP_SHUTDOWN_SECRET"] = ctrl_secret
            self._log_fh = open(self.backend_log_path, "ab")
            popen_kwargs: Dict[str, Any] = {
                "cwd": str(self.paths.base_dir),
                "env": env,
                "stdin": subprocess.DEVNULL,
                "stdout": self._log_fh,
                "stderr": subprocess.STDOUT,
            }
            if sys.platform == "win32":
                popen_kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW

            try:
                proc = subprocess.Popen(cmd, **popen_kwargs)
            except OSError as exc:
                try:
                    ctrl_srv.close()
                except OSError:
                    pass
                self._close_log_handle_unlocked()
                raise BackendStartupError(f"Failed to launch VOXORA backend process: {exc}") from exc

            self._proc = proc
            self._ctrl_srv = ctrl_srv
            self._ctrl_secret = ctrl_secret
            self._ctrl_conn = None
            self._job_handle = _create_kill_on_close_job(proc.pid)
            self.port = port
            self.base_url = f"http://127.0.0.1:{port}"

            self._start_control_accept_thread(ctrl_srv, ctrl_secret, proc)

        deadline = time.monotonic() + self.startup_timeout_s
        last_error = "Timed out waiting for /health."
        with httpx.Client(timeout=1.5, trust_env=False) as client:
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    tail = "\n".join(
                        _read_redacted_log_tail(
                            self.backend_log_path,
                            max_lines=25,
                            secrets_to_scrub=self._secrets_to_scrub(),
                        )
                    )
                    self.stop()
                    raise BackendStartupError(
                        f"VOXORA backend exited during startup (code={proc.returncode}).\n{tail}".strip()
                    )
                try:
                    resp = client.get(f"http://127.0.0.1:{port}/health")
                    if resp.status_code == 200:
                        return f"http://127.0.0.1:{port}"
                    last_error = f"Unexpected /health status {resp.status_code}"
                except httpx.HTTPError as exc:
                    last_error = str(exc)
                time.sleep(0.2)

        tail = "\n".join(
            _read_redacted_log_tail(
                self.backend_log_path,
                max_lines=25,
                secrets_to_scrub=self._secrets_to_scrub(),
            )
        )
        self.stop()
        raise BackendStartupError(
            f"VOXORA backend did not become healthy within {self.startup_timeout_s:.1f}s ({last_error}).\n{tail}".strip()
        )

    def _secrets_to_scrub(self) -> Tuple[str, ...]:
        items: List[str] = [self.master_key, self.api_key]
        if self._ctrl_secret:
            items.append(self._ctrl_secret)
        return tuple(items)

    def _start_control_accept_thread(
        self,
        ctrl_srv: socket.socket,
        ctrl_secret: str,
        proc: Optional[subprocess.Popen[bytes]],
        *,
        timeout_s: Optional[float] = None,
    ) -> threading.Thread:
        """Accept control connections until authenticated worker connects, server closes, or timeout expires."""
        accept_deadline = time.monotonic() + (timeout_s if timeout_s is not None else self.startup_timeout_s)

        def _accept_loop() -> None:
            try:
                while True:
                    with self._lock:
                        if self._ctrl_srv is not ctrl_srv:
                            return
                    if proc is not None and proc.poll() is not None:
                        return
                    remaining = accept_deadline - time.monotonic()
                    if remaining <= 0:
                        return
                    try:
                        ctrl_srv.settimeout(min(0.5, remaining))
                        conn, _addr = ctrl_srv.accept()
                    except socket.timeout:
                        continue
                    except OSError:
                        return

                    try:
                        conn.settimeout(1.0)
                        raw = conn.recv(256).decode("ascii", errors="ignore").strip()
                    except OSError:
                        raw = ""

                    if raw and hmac.compare_digest(raw, ctrl_secret):
                        try:
                            conn.settimeout(None)
                        except OSError:
                            pass
                        with self._lock:
                            if self._ctrl_srv is ctrl_srv:
                                self._ctrl_conn = conn
                                try:
                                    ctrl_srv.close()
                                except OSError:
                                    pass
                                return
                    try:
                        conn.close()
                    except OSError:
                        pass
            finally:
                try:
                    ctrl_srv.close()
                except OSError:
                    pass

        thread = threading.Thread(target=_accept_loop, name="voxora-backend-ctrl", daemon=True)
        thread.start()
        return thread

    def query_json(self, path: str, *, authenticated: bool = False) -> Dict[str, Any]:
        if not self.base_url:
            return {"ok": False, "status_code": None, "error": "Backend not started."}
        headers: Dict[str, str] = {}
        if authenticated:
            headers["X-API-Key"] = self.api_key
        try:
            with httpx.Client(timeout=3.0, trust_env=False) as client:
                resp = client.get(f"{self.base_url}{path}", headers=headers)
            try:
                body = resp.json()
            except ValueError:
                body = {"raw": resp.text}
            return {"ok": 200 <= resp.status_code < 300, "status_code": resp.status_code, "data": body}
        except httpx.HTTPError as exc:
            return {"ok": False, "status_code": None, "error": str(exc)}

    def _close_log_handle_unlocked(self) -> None:
        if self._log_fh is not None:
            try:
                self._log_fh.close()
            except OSError:
                pass
            self._log_fh = None

    def stop(self, timeout_s: float = 5.0) -> None:
        with self._lock:
            proc = self._proc
            job = self._job_handle
            ctrl_srv = self._ctrl_srv
            ctrl_conn = self._ctrl_conn
            self._proc = None
            self._job_handle = None
            self._ctrl_srv = None
            self._ctrl_conn = None
            self._ctrl_secret = None
            self.base_url = None
            self.port = None

            if ctrl_conn is not None:
                try:
                    ctrl_conn.sendall(b"SHUTDOWN\n")
                except OSError:
                    pass
                try:
                    ctrl_conn.close()
                except OSError:
                    pass
            if ctrl_srv is not None:
                try:
                    ctrl_srv.close()
                except OSError:
                    pass

            if proc is not None:
                descendants = []
                try:
                    import psutil

                    if psutil.pid_exists(proc.pid):
                        descendants = psutil.Process(proc.pid).children(recursive=True)
                except Exception:
                    descendants = []

                graceful_exit = False
                if proc.poll() is None and ctrl_conn is not None:
                    try:
                        proc.wait(timeout=timeout_s)
                        graceful_exit = True
                    except subprocess.TimeoutExpired:
                        graceful_exit = False
                elif proc.poll() is not None:
                    graceful_exit = True

                # 2. Enforce Job Object & fallback termination if graceful shutdown did not finish in time
                live_children = [c for c in descendants if c.is_running()]
                if not graceful_exit or live_children:
                    _terminate_and_close_job(job)
                    if proc.poll() is None:
                        try:
                            proc.terminate()
                            proc.wait(timeout=2.0)
                        except subprocess.TimeoutExpired:
                            try:
                                proc.kill()
                                proc.wait(timeout=2.0)
                            except OSError:
                                pass
                        except OSError:
                            pass
                    for child in descendants:
                        try:
                            if child.is_running():
                                child.kill()
                            child.wait(timeout=2.0)
                        except Exception:
                            pass
                else:
                    _close_job_handle_only(job)
            else:
                _close_job_handle_only(job)
            self._close_log_handle_unlocked()


class DesktopSessionBridge:
    """Strictly allowlisted pywebview JS bridge exposing single-use ephemeral session context."""

    def __init__(self, session_token: str) -> None:
        self._session_token = session_token
        self._consumed = False
        self._lock = threading.Lock()

    def consume_bootstrap_token(self) -> Optional[str]:
        """Consume the ephemeral session token once for Python-side window injection."""
        with self._lock:
            if self._consumed:
                return None
            self._consumed = True
            return self._session_token

    def get_session_context(self) -> Dict[str, Any]:
        """Return ephemeral desktop UI session context once; subsequent calls cannot re-read token."""
        with self._lock:
            if self._consumed:
                return {
                    "token": "",
                    "consumed": True,
                    "appName": APP_NAME,
                    "appSubtitle": APP_SUBTITLE,
                    "appVersion": APP_VERSION,
                    "milestone": APP_MILESTONE,
                }
            self._consumed = True
            return {
                "token": self._session_token,
                "consumed": False,
                "appName": APP_NAME,
                "appSubtitle": APP_SUBTITLE,
                "appVersion": APP_VERSION,
                "milestone": APP_MILESTONE,
            }


class DesktopUIServer:
    """Loopback static asset and session-authenticated desktop status HTTP server."""

    def __init__(
        self,
        paths: DesktopPaths,
        backend: Optional[DesktopBackendSupervisor] = None,
        *,
        session_token: Optional[str] = None,
        backend_startup_error: Optional[str] = None,
    ) -> None:
        self.paths = paths
        self.backend = backend
        self.session_token = session_token or generate_session_token()
        self.backend_startup_error = backend_startup_error
        self.desktop_log_path = self.paths.logs_dir / "desktop.log"
        self._server: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self.port: Optional[int] = None

    @property
    def url(self) -> str:
        if self.port is None:
            raise RuntimeError("DesktopUIServer has not been started.")
        return f"http://127.0.0.1:{self.port}/"

    def log_event(self, message: str) -> None:
        self.paths.ensure_dirs()
        scrub_list = [self.session_token]
        if self.backend is not None:
            scrub_list.extend(self.backend._secrets_to_scrub())
        line = redact_sensitive_text(message, scrub_list)
        try:
            with open(self.desktop_log_path, "a", encoding="utf-8") as fh:
                fh.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {line}\n")
        except OSError:
            pass

    def build_status_payload(self) -> Dict[str, Any]:
        hardware = _probe_hardware_capabilities(self.paths)
        health_res = (
            self.backend.query_json("/health", authenticated=False)
            if self.backend is not None and self.backend.is_running
            else {"ok": False, "status_code": None, "error": self.backend_startup_error or "Backend offline"}
        )
        ready_res = (
            self.backend.query_json("/ready", authenticated=False)
            if self.backend is not None and self.backend.is_running
            else {"ok": False, "status_code": None, "error": self.backend_startup_error or "Backend not ready"}
        )
        languages_res = (
            self.backend.query_json("/languages", authenticated=True)
            if self.backend is not None and self.backend.is_running
            else {"ok": False, "status_code": None, "data": {}}
        )

        # Truthful demo mode: active when GPU/model weights absent or backend studio wiring is not complete
        demo_reasons: List[str] = []
        if not hardware["cuda_available"]:
            demo_reasons.append("NVIDIA CUDA GPU not detected")
        if not hardware["omnivoice_weights_present"]:
            demo_reasons.append("OmniVoice model weights not installed in AppData model directory")
        demo_reasons.append("WS13.1 Desktop Shell milestone (Voice Studio & Profile actions wire in WS13.2–WS13.3)")

        library_files: List[Dict[str, Any]] = []
        if self.paths.outputs_dir.is_dir():
            for p in sorted(self.paths.outputs_dir.glob("*.wav")):
                if p.is_file() and not p.is_symlink():
                    library_files.append(
                        {"name": p.name, "size_bytes": p.stat().st_size}
                    )

        scrub = [self.session_token]
        if self.backend is not None:
            scrub.extend(self.backend._secrets_to_scrub())

        return {
            "app": {
                "name": APP_NAME,
                "subtitle": APP_SUBTITLE,
                "version": APP_VERSION,
                "milestone": APP_MILESTONE,
                "shell": "pywebview (WebView2)",
            },
            "demo_mode": {
                "active": True,
                "synthesis_ready": False,
                "reasons": demo_reasons,
            },
            "backend": {
                "running": bool(self.backend is not None and self.backend.is_running),
                "loopback_host": "127.0.0.1",
                "port": self.backend.port if self.backend is not None else None,
                "startup_error": self.backend_startup_error,
                "health": health_res,
                "ready": ready_res,
                "languages": languages_res.get("data", {}) if languages_res.get("ok") else {},
            },
            "hardware": hardware,
            "paths": self.paths.to_dict(),
            "security": {
                "loopback_only": True,
                "per_launch_session_auth": True,
                "master_key_configured": bool(self.backend is not None and bool(self.backend.master_key)),
                "dpapi_protected": sys.platform == "win32",
            },
            "taxonomy": {
                "emotions": list(WS12_EMOTION_LABELS),
                "undetermined_states": list(WS12_UNDETERMINED_LABELS),
                "delivery_styles": list(WS12_DELIVERY_STYLES),
                "contextual_tags": list(WS12_CONTEXTUAL_TAGS),
                "ws12_pipeline_enabled": is_ws12_emotion_enabled(),
                "status_note": (
                    "Canonical WS12.1.2 8-label contract loaded. "
                    "Automatic emotion detection and multi-emotion synthesis are Coming Soon (WS12.2–WS12.6)."
                ),
            },
            "audio_library": {
                "count": len(library_files),
                "items": library_files[:50],
            },
            "logs": {
                "desktop_tail": _read_redacted_log_tail(self.desktop_log_path, max_lines=40, secrets_to_scrub=tuple(scrub)),
                "backend_tail": (
                    _read_redacted_log_tail(self.backend.backend_log_path, max_lines=40, secrets_to_scrub=tuple(scrub))
                    if self.backend is not None
                    else []
                ),
            },
        }

    def start(self) -> str:
        if self._server is not None:
            return self.url

        handler_cls = partial(_DesktopHTTPHandler, ui_server=self)
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        server.daemon_threads = True
        self._server = server
        self.port = int(server.server_address[1])
        self._thread = threading.Thread(target=server.serve_forever, name="voxora-desktop-ui", daemon=True)
        self._thread.start()
        self.log_event(f"DesktopUIServer listening on 127.0.0.1:{self.port}")
        return self.url

    def stop(self) -> None:
        srv = self._server
        self._server = None
        self.port = None
        if srv is not None:
            try:
                srv.shutdown()
                srv.server_close()
            except OSError:
                pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._thread = None


class _DesktopHTTPHandler(BaseHTTPRequestHandler):
    """Minimal loopback HTTP handler serving static Studio assets and session-gated desktop status."""

    def __init__(self, *args: Any, ui_server: DesktopUIServer, **kwargs: Any) -> None:
        self.ui_server = ui_server
        super().__init__(*args, **kwargs)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _send_headers(self, status: int, content_type: str, length: int) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        for k, v in _SECURITY_HEADERS.items():
            self.send_header(k, v)
        self.end_headers()

    def _send_json(self, status: int, payload: Dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_headers(status, "application/json; charset=utf-8", len(body))
        self.wfile.write(body)

    def _is_host_allowed(self) -> bool:
        hosts = self.headers.get_all("Host")
        if not hosts or len(hosts) != 1:
            return False
        raw = hosts[0].strip().lower()
        if not raw or any(ch.isspace() for ch in raw) or "@" in raw or "/" in raw:
            return False
        port = self.ui_server.port
        if port is None:
            return False
        return raw in (f"127.0.0.1:{port}", f"localhost:{port}")

    def _is_session_authorized(self) -> bool:
        presented = (self.headers.get("X-Voxora-Session") or "").strip()
        if not presented:
            return False
        return hmac.compare_digest(presented, self.ui_server.session_token)

    def _serve_file(self, base_dir: Path, rel_path: str) -> None:
        cleaned = unquote(rel_path).lstrip("/").replace("\\", "/")
        if ".." in cleaned.split("/") or not cleaned:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "NOT_FOUND"})
            return
        candidate = (base_dir / cleaned).resolve(strict=False)
        root_resolved = base_dir.resolve(strict=False)
        if candidate != root_resolved and root_resolved not in candidate.parents:
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "FORBIDDEN"})
            return
        if not candidate.is_file() or candidate.is_symlink():
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "NOT_FOUND"})
            return
        data = candidate.read_bytes()
        ctype = _MIME_TYPES.get(candidate.suffix.lower(), "application/octet-stream")
        self._send_headers(HTTPStatus.OK, ctype, len(data))
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        if not self._is_host_allowed():
            self._send_json(
                HTTPStatus.FORBIDDEN,
                {"error": "FORBIDDEN_HOST", "detail": "Missing or disallowed HTTP Host header."},
            )
            return

        parsed = urlsplit(self.path)
        path = parsed.path

        if path.startswith("/desktop/api/"):
            if not self._is_session_authorized():
                self._send_json(
                    HTTPStatus.UNAUTHORIZED,
                    {"error": "UNAUTHORIZED", "detail": "Missing or invalid desktop session token."},
                )
                return
            if path == "/desktop/api/status":
                self._send_json(HTTPStatus.OK, self.ui_server.build_status_payload())
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "NOT_FOUND"})
            return

        if path in ("/", "/index.html"):
            self._serve_file(_UI_DIR, "index.html")
            return
        if path in ("/styles.css", "/app.js"):
            self._serve_file(_UI_DIR, path.lstrip("/"))
            return
        if path.startswith("/assets/"):
            self._serve_file(_ASSETS_DIR, path[len("/assets/") :])
            return
        self._send_json(HTTPStatus.NOT_FOUND, {"error": "NOT_FOUND"})
