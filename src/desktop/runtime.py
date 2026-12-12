"""Backend subprocess supervisor, loopback static/API shell server, and runtime diagnostics."""

from __future__ import annotations

import base64
import binascii
import ctypes
from ctypes import wintypes
from datetime import datetime, timezone
from functools import partial
import hmac
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import platform
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Dict, IO, List, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlsplit

import httpx
import torch

from desktop import APP_MILESTONE, APP_NAME, APP_SUBTITLE, APP_VERSION
from desktop.paths import DesktopPaths, _assert_not_symlink_chain, _is_reparse_or_symlink, resolve_desktop_paths
from desktop.security import generate_session_token, load_or_create_master_key, redact_sensitive_text
from engine.audio.validation import WAV_FORMAT_IEEE_FLOAT, WAV_FORMAT_PCM, validate_wav_bytes
from engine.emotion.taxonomy import (
    WS12_CONTEXTUAL_TAGS,
    WS12_DELIVERY_STYLES,
    WS12_EMOTION_LABELS,
    WS12_UNDETERMINED_LABELS,
    is_ws12_emotion_enabled,
)
from engine.exceptions.errors import InvalidInputError
from engine.language.registry import get_language_info
from engine.profile.manager import VoiceProfileManager
from engine.provider.omnivoice import has_local_omnivoice_weights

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
    "VOXORA_REQUIRE_LOCAL_WEIGHTS": "1",
    "VOXORA_WS12_EMOTION_ENABLED": "0",
}

_SAFE_WAV_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+\.wav$")
_SAFE_PROFILE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,128}$")
_MAX_DESKTOP_UPLOAD_BYTES = int(DESKTOP_BACKEND_ENV_DEFAULTS["VOXORA_MAX_UPLOAD_MB"]) * 1024 * 1024
_MAX_SYNTH_JSON_BYTES = (_MAX_DESKTOP_UPLOAD_BYTES * 4 // 3) + (512 * 1024)

_MIME_TYPES: Dict[str, str] = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".wav": "audio/wav",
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
        "media-src 'self' blob:; "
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
    omni_weights_present = has_local_omnivoice_weights(omni_dir)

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

    def request_backend(
        self,
        method: str,
        path: str,
        *,
        authenticated: bool = True,
        json_body: Optional[Dict[str, Any]] = None,
        data: Optional[Dict[str, Any]] = None,
        files: Optional[Dict[str, Tuple[str, bytes, str]]] = None,
        timeout_s: float = 10.0,
    ) -> Dict[str, Any]:
        """Execute a loopback HTTP request against the managed FastAPI backend."""
        if not self.base_url:
            return {"ok": False, "status_code": 503, "headers": {}, "content": b"", "error": "Backend not started."}
        headers: Dict[str, str] = {}
        if authenticated:
            headers["X-API-Key"] = self.api_key
        try:
            with httpx.Client(timeout=timeout_s, trust_env=False) as client:
                resp = client.request(
                    method.upper(),
                    f"{self.base_url}{path}",
                    headers=headers,
                    json=json_body,
                    data=data,
                    files=files,
                )
            parsed_json: Optional[Dict[str, Any]] = None
            ctype = resp.headers.get("content-type", "").lower()
            if "application/json" in ctype or resp.content.startswith(b"{"):
                try:
                    raw = resp.json()
                    if isinstance(raw, dict):
                        parsed_json = raw
                except ValueError:
                    parsed_json = None
            return {
                "ok": 200 <= resp.status_code < 300,
                "status_code": resp.status_code,
                "headers": dict(resp.headers),
                "content": resp.content,
                "json": parsed_json,
            }
        except httpx.HTTPError as exc:
            return {"ok": False, "status_code": 502, "headers": {}, "content": b"", "error": str(exc)}

    def query_json(self, path: str, *, authenticated: bool = False) -> Dict[str, Any]:
        res = self.request_backend("GET", path, authenticated=authenticated, timeout_s=3.0)
        if "error" in res:
            return {"ok": False, "status_code": None, "error": res["error"]}
        body = res.get("json")
        if body is None:
            raw_text = (res.get("content") or b"").decode("utf-8", errors="replace")
            body = {"raw": raw_text}
        return {"ok": bool(res["ok"]), "status_code": res["status_code"], "data": body}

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
        self._studio_lock = threading.Lock()
        self._active_syntheses = 0

    def is_synthesis_in_progress(self) -> bool:
        with self._studio_lock:
            return self._active_syntheses > 0

    def save_generated_wav(self, wav_bytes: bytes, *, language: str) -> Dict[str, Any]:
        """Validate returned synthesis WAV and persist it atomically in AppData outputs_dir."""
        val = validate_wav_bytes(
            wav_bytes,
            allowed_formats=(WAV_FORMAT_PCM, WAV_FORMAT_IEEE_FLOAT),
            allowed_channels=(1,),
        )
        _assert_not_symlink_chain(self.paths.outputs_dir)
        self.paths.ensure_dirs()

        clean_lang = re.sub(r"[^a-z0-9_-]", "", (language or "en").strip().lower()) or "en"
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        filename = f"voxora_{stamp}_{clean_lang}_{secrets.token_hex(4)}.wav"
        outputs_resolved = self.paths.outputs_dir.resolve(strict=False)
        target = (outputs_resolved / filename).resolve(strict=False)
        if target.parent != outputs_resolved or _is_reparse_or_symlink(target):
            raise RuntimeError("Refusing unsafe generated audio output destination.")

        tmp_path = outputs_resolved / f".{filename}.tmp.{os.getpid()}.{threading.get_ident()}"
        tmp_path.write_bytes(wav_bytes)
        os.replace(tmp_path, target)
        return {
            "filename": filename,
            "audio_url": f"/desktop/api/outputs/{filename}",
            "size_bytes": val.byte_size,
            "duration_s": round(val.duration_s, 3),
            "sample_rate": val.sample_rate,
            "sha256": val.sha256,
            "output_dir": str(outputs_resolved),
        }

    def list_studio_profiles(self) -> Tuple[int, Dict[str, Any]]:
        """Query authorized voice profiles from the local backend without exposing API keys."""
        if self.backend is None or not self.backend.is_running:
            return int(HTTPStatus.SERVICE_UNAVAILABLE), {
                "error": "BACKEND_OFFLINE",
                "detail": self.backend_startup_error or "Local VOXORA backend is offline.",
                "profiles": [],
            }
        res = self.backend.request_backend("GET", "/profiles", authenticated=True, timeout_s=5.0)
        if not res["ok"]:
            detail = (res.get("json") or {}).get("detail") or res.get("error") or "Unable to fetch profiles."
            return int(res.get("status_code") or 502), {
                "error": "PROFILE_FETCH_FAILED",
                "detail": str(detail),
                "profiles": [],
            }
        raw_profiles = (res.get("json") or {}).get("profiles") or []
        profiles_out: List[Dict[str, Any]] = []
        for meta in raw_profiles:
            if not isinstance(meta, dict):
                continue
            pid = str(meta.get("profile_id") or "")
            if not pid:
                continue
            authorized = VoiceProfileManager.is_authorized(meta)
            tp_ok = VoiceProfileManager.is_third_party_consent_satisfied(meta)
            profiles_out.append(
                {
                    "profile_id": pid,
                    "name": str(meta.get("name") or pid),
                    "status": str(meta.get("status") or "unknown"),
                    "subject_type": str(meta.get("subject_type") or "self"),
                    "third_party": bool(meta.get("third_party")),
                    "spoken_consent_verified": meta.get("spoken_consent_verified"),
                    "synthesizable": bool(authorized and tp_ok),
                    "duration_seconds": meta.get("duration_seconds"),
                    "sample_rate": meta.get("sample_rate"),
                }
            )
        return int(HTTPStatus.OK), {"profiles": profiles_out}

    def synthesize_studio(self, payload: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
        """Validate desktop Voice Studio request, invoke FastAPI synthesis, and save WAV to AppData."""
        if self.backend is None or not self.backend.is_running:
            return int(HTTPStatus.SERVICE_UNAVAILABLE), {
                "error": "BACKEND_OFFLINE",
                "detail": self.backend_startup_error or "Local VOXORA backend is not running.",
            }

        if not isinstance(payload, dict):
            return int(HTTPStatus.BAD_REQUEST), {"error": "INVALID_INPUT", "detail": "Request JSON must be an object."}

        text = payload.get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > 2000:
            return int(HTTPStatus.BAD_REQUEST), {
                "error": "INVALID_INPUT",
                "detail": "Input text must be a non-empty string up to 2,000 characters.",
            }

        raw_lang = str(payload.get("language") or "en").strip()
        lang_info = get_language_info(raw_lang)
        if lang_info.get("tier") == "unsupported":
            return int(HTTPStatus.BAD_REQUEST), {
                "error": "INVALID_INPUT",
                "detail": f"Unsupported language '{raw_lang}'. Choose Tamil (ta), English (en), or Tanglish (ta-en).",
            }

        raw_speed = payload.get("speed_ratio", 1.0)
        if isinstance(raw_speed, bool):
            return int(HTTPStatus.BAD_REQUEST), {"error": "INVALID_INPUT", "detail": "speed_ratio must be a number."}
        try:
            speed_ratio = float(raw_speed)
        except (TypeError, ValueError):
            return int(HTTPStatus.BAD_REQUEST), {"error": "INVALID_INPUT", "detail": "speed_ratio must be a number."}
        if not math.isfinite(speed_ratio) or speed_ratio < 0.5 or speed_ratio > 2.0:
            return int(HTTPStatus.BAD_REQUEST), {
                "error": "INVALID_INPUT",
                "detail": "speed_ratio must be finite and between 0.5 and 2.0.",
            }

        delivery_style = str(payload.get("delivery_style") or "normal").strip().lower()
        if delivery_style not in ("normal", "whisper"):
            return int(HTTPStatus.BAD_REQUEST), {
                "error": "INVALID_INPUT",
                "detail": "delivery_style must be 'normal' or 'whisper'.",
            }

        normalize_text = bool(payload.get("normalize_text", True))
        normalize_loudness = bool(payload.get("normalize_loudness", False))
        watermark = bool(payload.get("watermark", True))

        profile_id = payload.get("voice_profile_id")
        ref_b64 = payload.get("reference_audio_b64")
        mode = str(payload.get("mode") or ("profile" if profile_id else "reference")).strip().lower()
        if mode not in ("profile", "reference"):
            return int(HTTPStatus.BAD_REQUEST), {
                "error": "INVALID_INPUT",
                "detail": "mode must be 'reference' or 'profile'.",
            }

        t0 = time.perf_counter()
        with self._studio_lock:
            self._active_syntheses += 1
        try:
            if mode == "profile":
                if not isinstance(profile_id, str) or not _SAFE_PROFILE_ID_RE.match(profile_id.strip()):
                    return int(HTTPStatus.BAD_REQUEST), {
                        "error": "INVALID_INPUT",
                        "detail": "A valid voice_profile_id is required in profile synthesis mode.",
                    }
                params: Dict[str, Any] = {
                    "language": lang_info["code"],
                    "normalize_text": normalize_text,
                    "speed_ratio": speed_ratio,
                    "normalize_loudness": normalize_loudness,
                    "watermark": watermark,
                    "format": "wav",
                    "use_context": "tts_synthesis",
                }
                if delivery_style == "whisper":
                    params["expressive_emotion"] = "whisper"

                res = self.backend.request_backend(
                    "POST",
                    "/synthesize/long",
                    authenticated=True,
                    json_body={
                        "text": text,
                        "voice_profile_id": profile_id.strip(),
                        "params": params,
                    },
                    timeout_s=180.0,
                )
            else:
                if payload.get("consent_confirmed") is not True:
                    return int(HTTPStatus.FORBIDDEN), {
                        "error": "CONSENT_REQUIRED",
                        "detail": "Confirm explicit voice-owner consent before synthesizing speech.",
                    }
                subject_type = str(payload.get("subject_type") or "self").strip().lower()
                if subject_type != "self":
                    return int(HTTPStatus.FORBIDDEN), {
                        "error": "CONSENT_REQUIRED",
                        "detail": (
                            "Direct reference audio mode is limited to your own voice (subject_type='self'). "
                            "Third-party voices require enrolled spoken-consent verification."
                        ),
                    }
                if not isinstance(ref_b64, str) or not ref_b64.strip():
                    return int(HTTPStatus.BAD_REQUEST), {
                        "error": "INVALID_INPUT",
                        "detail": "Select a WAV reference audio clip (5-60s, >= 16 kHz) before synthesizing.",
                    }
                clean_b64 = ref_b64.strip()
                if "," in clean_b64 and clean_b64.lower().startswith("data:"):
                    clean_b64 = clean_b64.split(",", 1)[1]
                try:
                    audio_bytes = base64.b64decode(clean_b64, validate=True)
                except (binascii.Error, ValueError):
                    return int(HTTPStatus.BAD_REQUEST), {
                        "error": "INVALID_INPUT",
                        "detail": "Malformed base64 reference audio payload.",
                    }
                if not audio_bytes:
                    return int(HTTPStatus.BAD_REQUEST), {
                        "error": "INVALID_INPUT",
                        "detail": "Uploaded reference audio payload is empty.",
                    }
                if len(audio_bytes) > _MAX_DESKTOP_UPLOAD_BYTES:
                    return int(HTTPStatus.REQUEST_ENTITY_TOO_LARGE), {
                        "error": "PAYLOAD_TOO_LARGE",
                        "detail": f"Reference audio exceeds maximum {_MAX_DESKTOP_UPLOAD_BYTES // (1024 * 1024)} MB limit.",
                    }

                ref_text = payload.get("reference_text")
                clean_ref_text = ref_text.strip() if isinstance(ref_text, str) and ref_text.strip() else ""
                if len(clean_ref_text) > 2000:
                    return int(HTTPStatus.BAD_REQUEST), {
                        "error": "INVALID_INPUT",
                        "detail": "Reference transcript must be <= 2,000 characters.",
                    }

                raw_fname = Path(str(payload.get("reference_filename") or "reference.wav")).name
                safe_fname = raw_fname if _SAFE_WAV_NAME_RE.match(raw_fname) else "reference.wav"

                form_data: Dict[str, Any] = {
                    "text": text,
                    "language": lang_info["code"],
                    "normalize_text": "true" if normalize_text else "false",
                    "speed_ratio": str(speed_ratio),
                    "expressive_emotion": delivery_style,
                    "normalize_loudness": "true" if normalize_loudness else "false",
                    "watermark": "true" if watermark else "false",
                    "subject_type": "self",
                    "consent_confirmed": "true",
                    "statement_version": "ws13.2-self-zero-shot-v1",
                    "scope": "tts_synthesis",
                }
                if clean_ref_text:
                    form_data["reference_text"] = clean_ref_text

                res = self.backend.request_backend(
                    "POST",
                    "/synthesize/zero-shot",
                    authenticated=True,
                    data=form_data,
                    files={"file": (safe_fname, audio_bytes, "audio/wav")},
                    timeout_s=180.0,
                )

            if not res["ok"]:
                err_json = res.get("json") or {}
                detail = err_json.get("detail") or err_json.get("message") or res.get("error") or "Synthesis failed."
                status_code = int(res.get("status_code") or 500)
                return status_code, {
                    "error": "SYNTHESIS_FAILED",
                    "detail": redact_sensitive_text(str(detail), self.backend._secrets_to_scrub()),
                }

            try:
                saved = self.save_generated_wav(res["content"], language=lang_info["code"])
            except (InvalidInputError, RuntimeError, OSError) as exc:
                return int(HTTPStatus.INTERNAL_SERVER_ERROR), {
                    "error": "OUTPUT_SAVE_FAILED",
                    "detail": f"Synthesis returned invalid WAV or failed to write output: {exc}",
                }

            elapsed_s = round(time.perf_counter() - t0, 3)
            prov_header = (res.get("headers") or {}).get("x-voxora-provenance")
            self.log_event(
                f"Studio synthesis saved {saved['filename']} "
                f"(lang={lang_info['code']}, chars={len(text)}, duration_s={saved['duration_s']}, elapsed_s={elapsed_s})"
            )
            return int(HTTPStatus.OK), {
                "ok": True,
                **saved,
                "language": lang_info["code"],
                "language_name": lang_info.get("name"),
                "speed_ratio": speed_ratio,
                "delivery_style": delivery_style,
                "normalize_text": normalize_text,
                "normalize_loudness": normalize_loudness,
                "watermark_present": bool(prov_header) or watermark,
                "elapsed_s": elapsed_s,
            }
        finally:
            with self._studio_lock:
                self._active_syntheses = max(0, self._active_syntheses - 1)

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

        ready_checks = (ready_res.get("data") or {}).get("checks") or {}
        model_loaded = bool(ready_checks.get("model_loaded", False))
        backend_running = bool(self.backend is not None and self.backend.is_running)

        # Truthful capability / Demo Mode evaluation
        demo_reasons: List[str] = []
        if not hardware["cuda_available"]:
            demo_reasons.append("NVIDIA CUDA GPU not detected (CPU synthesis is unsupported)")
        if not hardware["omnivoice_package_installed"]:
            demo_reasons.append("OmniVoice package is not installed in runtime")
        if not hardware["omnivoice_weights_present"]:
            demo_reasons.append("OmniVoice model weights not installed in AppData model directory")
        if not backend_running:
            demo_reasons.append("Local VOXORA synthesis backend is offline")

        synthesis_ready = bool(
            backend_running
            and hardware["cuda_available"]
            and hardware["omnivoice_package_installed"]
            and hardware["omnivoice_weights_present"]
        )

        library_files: List[Dict[str, Any]] = []
        if self.paths.outputs_dir.is_dir():
            wav_candidates = [
                p
                for p in self.paths.outputs_dir.glob("*.wav")
                if p.is_file() and not _is_reparse_or_symlink(p) and _SAFE_WAV_NAME_RE.match(p.name)
            ]
            wav_candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
            for p in wav_candidates:
                st = p.stat()
                library_files.append(
                    {
                        "name": p.name,
                        "size_bytes": st.st_size,
                        "audio_url": f"/desktop/api/outputs/{p.name}",
                        "modified_at": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).strftime(
                            "%Y-%m-%d %H:%M:%S UTC"
                        ),
                    }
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
                "active": not synthesis_ready,
                "synthesis_ready": synthesis_ready,
                "reasons": demo_reasons,
            },
            "backend": {
                "running": backend_running,
                "loopback_host": "127.0.0.1",
                "port": self.backend.port if self.backend is not None else None,
                "startup_error": self.backend_startup_error,
                "model_loaded": model_loaded,
                "synthesis_in_progress": self.is_synthesis_in_progress(),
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
                    _read_redacted_log_tail(
                        backend_log,
                        max_lines=40,
                        secrets_to_scrub=tuple(scrub),
                    )
                    if (backend_log := getattr(self.backend, "backend_log_path", None)) is not None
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

    def _send_headers(
        self,
        status: int,
        content_type: str,
        length: int,
        extra_headers: Optional[Dict[str, str]] = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        for k, v in _SECURITY_HEADERS.items():
            self.send_header(k, v)
        if extra_headers:
            for k, v in extra_headers.items():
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

    def _serve_output_wav(self, raw_name: str, *, as_download: bool = False) -> None:
        name = unquote(raw_name)
        if "/" in name or "\\" in name or ".." in name or "\x00" in name or not _SAFE_WAV_NAME_RE.match(name):
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "INVALID_FILENAME", "detail": "Invalid WAV filename."})
            return
        try:
            _assert_not_symlink_chain(self.ui_server.paths.outputs_dir)
        except RuntimeError:
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "FORBIDDEN", "detail": "Unsafe outputs path."})
            return
        outputs_resolved = self.ui_server.paths.outputs_dir.resolve(strict=False)
        candidate = (outputs_resolved / name).resolve(strict=False)
        if candidate.parent != outputs_resolved:
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "FORBIDDEN"})
            return
        if not candidate.is_file() or _is_reparse_or_symlink(candidate):
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "NOT_FOUND", "detail": "Output audio file not found."})
            return
        data = candidate.read_bytes()
        disp = f'attachment; filename="{name}"' if as_download else f'inline; filename="{name}"'
        self._send_headers(HTTPStatus.OK, "audio/wav", len(data), extra_headers={"Content-Disposition": disp})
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
            if path == "/desktop/api/studio/profiles":
                status_code, payload = self.ui_server.list_studio_profiles()
                self._send_json(status_code, payload)
                return
            if path.startswith("/desktop/api/outputs/"):
                qs = parse_qs(parsed.query)
                dl = qs.get("download", ["0"])[0] in ("1", "true", "yes")
                self._serve_output_wav(path[len("/desktop/api/outputs/") :], as_download=dl)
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

    def do_POST(self) -> None:  # noqa: N802
        if not self._is_host_allowed():
            self._send_json(
                HTTPStatus.FORBIDDEN,
                {"error": "FORBIDDEN_HOST", "detail": "Missing or disallowed HTTP Host header."},
            )
            return

        path = urlsplit(self.path).path
        if not path.startswith("/desktop/api/"):
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "NOT_FOUND"})
            return

        if not self._is_session_authorized():
            self._send_json(
                HTTPStatus.UNAUTHORIZED,
                {"error": "UNAUTHORIZED", "detail": "Missing or invalid desktop session token."},
            )
            return

        if path != "/desktop/api/studio/synthesize":
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "NOT_FOUND"})
            return

        raw_cl = (self.headers.get("Content-Length") or "").strip()
        try:
            content_length = int(raw_cl)
        except ValueError:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "INVALID_INPUT", "detail": "Invalid Content-Length."})
            return
        if content_length <= 0:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "INVALID_INPUT", "detail": "Request body is empty."})
            return
        if content_length > _MAX_SYNTH_JSON_BYTES:
            self._send_json(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                {"error": "PAYLOAD_TOO_LARGE", "detail": "Request payload exceeds desktop upload limit."},
            )
            return

        raw_body = self.rfile.read(content_length)
        if len(raw_body) != content_length:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "INVALID_INPUT", "detail": "Truncated request body."})
            return
        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "INVALID_INPUT", "detail": "Malformed JSON payload."})
            return

        status_code, resp_payload = self.ui_server.synthesize_studio(payload)
        self._send_json(status_code, resp_payload)
