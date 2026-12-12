"""API key auth, WebSocket tickets, CORS, tracing, headers, upload/rate limits, metrics, and bounded GPU coordination."""

from __future__ import annotations

from collections import defaultdict, deque
from contextlib import contextmanager
from dataclasses import dataclass
import hmac
import json
import logging
import os
from pathlib import Path
import re
import secrets
import threading
import time
from typing import Any, Callable, Deque, Dict, Iterator, List, Optional, Tuple, TypeVar
from urllib.parse import urlsplit
import uuid

import anyio
from fastapi import HTTPException, Request, UploadFile, WebSocket
from fastapi.responses import JSONResponse
from starlette.middleware.cors import CORSMiddleware
from starlette.types import ASGIApp, Receive, Scope, Send
import torch

from engine.exceptions.errors import InvalidInputError, ProfileEncryptionError, ResourceExhaustedError
from engine.profile.storage import SecureStorage

logger = logging.getLogger("voxora.api")

_T = TypeVar("_T")

_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
_DEFAULT_MAX_UPLOAD_MB = 25
_DEFAULT_WS_TICKET_TTL_S = 60.0
_DEFAULT_GPU_LOCK_TIMEOUT_S = 30.0
_PUBLIC_CACHEABLE_PATHS = {
    "/dashboard",
    "/listening-test",
    "/manifest.webmanifest",
    "/sw.js",
    "/docs",
    "/openapi.json",
}

SECURITY_HEADERS: Dict[str, str] = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "microphone=(self), camera=(), geolocation=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Content-Security-Policy": (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline'; "
        "media-src 'self' blob:; "
        "connect-src 'self' ws: wss:; "
        "img-src 'self' data:"
    ),
}


def parse_api_keys_env() -> Dict[str, str]:
    """Parse VOXORA_API_KEYS as {api_key: owner_id}. Empty dict means dev/open mode."""
    raw = os.getenv("VOXORA_API_KEYS", "").strip()
    if not raw:
        return {}
    mapping: Dict[str, str] = {}
    for idx, entry in enumerate(raw.split(","), 1):
        item = entry.strip()
        if not item:
            continue
        if ":" in item:
            owner_id, key = item.split(":", 1)
            mapping[key.strip()] = owner_id.strip() or f"user_{idx}"
        else:
            mapping[item] = f"user_{idx}"
    return mapping


def is_auth_enabled() -> bool:
    """Return True when VOXORA_API_KEYS configures at least one API key."""
    return bool(parse_api_keys_env())


def parse_cors_origins_env() -> List[str]:
    """Parse VOXORA_CORS_ORIGINS comma-separated allowlist."""
    raw = os.getenv("VOXORA_CORS_ORIGINS", "").strip()
    if not raw:
        return []
    origins: List[str] = []
    for item in raw.split(","):
        origin = item.strip()
        if origin and origin not in origins:
            origins.append(origin)
    return origins


def get_max_upload_bytes() -> int:
    """Return max upload size in bytes from VOXORA_MAX_UPLOAD_BYTES or VOXORA_MAX_UPLOAD_MB."""
    raw_bytes = os.getenv("VOXORA_MAX_UPLOAD_BYTES", "").strip()
    if raw_bytes:
        try:
            val = int(raw_bytes)
            if val > 0:
                return val
        except ValueError:
            pass
    raw_mb = os.getenv("VOXORA_MAX_UPLOAD_MB", str(_DEFAULT_MAX_UPLOAD_MB)).strip()
    try:
        mb = int(raw_mb)
    except ValueError:
        mb = _DEFAULT_MAX_UPLOAD_MB
    return max(mb, 1) * 1024 * 1024


def get_gpu_lock_timeout_s() -> float:
    """Return max GPU lock wait timeout in seconds from VOXORA_GPU_LOCK_TIMEOUT_S."""
    raw = os.getenv("VOXORA_GPU_LOCK_TIMEOUT_S", str(_DEFAULT_GPU_LOCK_TIMEOUT_S)).strip()
    try:
        return max(0.01, float(raw))
    except ValueError:
        return _DEFAULT_GPU_LOCK_TIMEOUT_S


def is_production_env() -> bool:
    """Return True when VOXORA_ENV indicates production."""
    return os.getenv("VOXORA_ENV", "").strip().lower() in ("production", "prod")


def get_configured_worker_count(explicit_workers: Optional[int] = None) -> int:
    """Return effective worker process count from explicit CLI flag or standard env vars."""
    candidates: List[Tuple[str, Any]] = [
        ("workers", explicit_workers),
        ("VOXORA_WORKERS", os.getenv("VOXORA_WORKERS")),
        ("WEB_CONCURRENCY", os.getenv("WEB_CONCURRENCY")),
        ("UVICORN_WORKERS", os.getenv("UVICORN_WORKERS")),
    ]
    workers = 1
    for name, raw in candidates:
        if raw is None:
            continue
        text = str(raw).strip()
        if not text:
            continue
        try:
            parsed = int(text)
        except ValueError as exc:
            if is_production_env():
                raise RuntimeError(
                    f"Production startup blocked: invalid worker count {name}={text!r}."
                ) from exc
            logger.warning("Ignoring non-integer worker count %s=%r.", name, text)
            continue
        if parsed < 1:
            if is_production_env():
                raise RuntimeError(
                    f"Production startup blocked: {name} must be >= 1 (got {parsed})."
                )
            continue
        workers = max(workers, parsed)
    return workers


def validate_single_worker_config(explicit_workers: Optional[int] = None) -> int:
    """Enforce single-worker execution in production where in-memory security stores are process-local."""
    workers = get_configured_worker_count(explicit_workers)
    if workers > 1:
        msg = (
            f"Multi-worker mode (workers={workers}) is unsupported because rate limits, "
            "WebSocket tickets, consent challenges, and the GPU slot coordinator are process-local."
        )
        if is_production_env():
            raise RuntimeError(f"Production startup blocked: {msg} Set workers=1.")
        logger.warning("%s Continuing in non-production mode only.", msg)
    return workers


def _acquire_os_lock(fd: int) -> None:
    """Acquire non-blocking exclusive OS kernel lock on file descriptor."""
    if os.name == "nt":
        import msvcrt

        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _release_os_lock(fd: int) -> None:
    """Release OS kernel lock on file descriptor."""
    if os.name == "nt":
        import msvcrt

        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_UN)


class SingleWorkerFileLock:
    """Exclusive OS-level non-blocking lock tied to storage_dir for single-worker production startup.

    Enforces single-worker execution on the same host/filesystem even when launched via
    ``uvicorn api.app:app --workers 2`` or external process managers that omit worker env vars.
    Does not provide multi-host distributed coordination across separate hosts or filesystems.
    """

    LOCK_FILENAME = ".voxora_worker.lock"

    def __init__(self, storage_dir: Optional[os.PathLike[str] | str] = None) -> None:
        raw = storage_dir if storage_dir is not None else (os.getenv("VOXORA_STORAGE_DIR", "").strip() or "storage")
        self.storage_dir = Path(raw)
        self.lock_path = self.storage_dir / self.LOCK_FILENAME
        self._fd: Optional[int] = None
        self._mu = threading.Lock()

    @property
    def is_locked(self) -> bool:
        with self._mu:
            return self._fd is not None

    def acquire(self) -> None:
        with self._mu:
            if self._fd is not None:
                return
            try:
                if self.storage_dir.is_symlink():
                    raise RuntimeError(
                        f"Production startup blocked: symlink storage directory not permitted ({self.storage_dir})."
                    )
                self.storage_dir.mkdir(parents=True, exist_ok=True)
                if self.lock_path.is_symlink():
                    raise RuntimeError(
                        f"Production startup blocked: symlink worker lock file not permitted ({self.lock_path})."
                    )
                flags = os.O_CREAT | os.O_RDWR
                if hasattr(os, "O_BINARY"):
                    flags |= os.O_BINARY
                if hasattr(os, "O_NOFOLLOW"):
                    flags |= os.O_NOFOLLOW
                fd = os.open(str(self.lock_path), flags, 0o600)
            except RuntimeError:
                raise
            except OSError as exc:
                raise RuntimeError(
                    f"Production startup blocked: unable to open single-worker lock '{self.lock_path}': {exc}"
                ) from exc

            try:
                _acquire_os_lock(fd)
            except OSError as exc:
                try:
                    os.close(fd)
                except OSError:
                    pass
                raise RuntimeError(
                    f"Production startup blocked: single-worker storage lock '{self.lock_path}' is already held "
                    f"or unavailable ({exc}). Multi-worker execution on the same storage is unsupported."
                ) from exc

            try:
                os.lseek(fd, 1, os.SEEK_SET)
                os.write(fd, f"pid={os.getpid()}\n".encode("ascii"))
            except OSError:
                pass
            self._fd = fd

    def release(self) -> None:
        with self._mu:
            fd = self._fd
            if fd is None:
                return
            self._fd = None
            try:
                _release_os_lock(fd)
            except OSError:
                pass
            finally:
                try:
                    os.close(fd)
                except OSError:
                    pass


def validate_production_config(workers: Optional[int] = None) -> None:
    """Fail-closed startup guard for VOXORA_ENV=production."""
    validate_single_worker_config(workers)
    if not is_production_env():
        return
    try:
        SecureStorage.load_master_key()
    except ProfileEncryptionError as exc:
        raise RuntimeError(f"Production startup blocked: {exc}") from exc
    if not parse_api_keys_env():
        raise RuntimeError(
            "Production startup blocked: VOXORA_API_KEYS must be configured when VOXORA_ENV=production."
        )


def sanitize_request_id(raw: Optional[str]) -> str:
    """Validate incoming X-Request-ID or generate a safe UUID4 hex identifier."""
    candidate = (raw or "").strip()
    if candidate and _REQUEST_ID_RE.match(candidate):
        return candidate
    return uuid.uuid4().hex


def apply_security_headers(headers: Any, path: str) -> None:
    """Apply standard security headers without breaking dashboard mic/WS/blob playback."""
    for name, value in SECURITY_HEADERS.items():
        if name not in headers:
            headers[name] = value
    if path not in _PUBLIC_CACHEABLE_PATHS and "Cache-Control" not in headers:
        headers["Cache-Control"] = "no-store"


def log_structured_request(
    *,
    request_id: str,
    method: str,
    path: str,
    status_code: int,
    duration_ms: float,
    client_host: str,
    authenticated: bool,
) -> None:
    """Emit a non-secret structured JSON log entry (never logs query strings, tickets, or keys)."""
    payload = {
        "event": "http_request",
        "request_id": request_id,
        "method": method,
        "path": path,
        "status_code": status_code,
        "duration_ms": round(duration_ms, 2),
        "client": client_host,
        "authenticated": authenticated,
    }
    logger.info(json.dumps(payload, ensure_ascii=False))


class DynamicCORSMiddleware(CORSMiddleware):
    """CORSMiddleware that reloads VOXORA_CORS_ORIGINS dynamically when env changes."""

    def __init__(self, app: ASGIApp) -> None:
        self._last_raw: Optional[str] = None
        self._inner_app = app
        super().__init__(app, allow_origins=())
        self._sync_origins()

    def _sync_origins(self) -> None:
        raw = os.getenv("VOXORA_CORS_ORIGINS", "").strip()
        if raw == self._last_raw:
            return
        self._last_raw = raw
        origins = parse_cors_origins_env()
        allow_creds = bool(origins) and "*" not in origins
        CORSMiddleware.__init__(
            self,
            self._inner_app,
            allow_origins=origins,
            allow_methods=("GET", "POST", "PATCH", "DELETE", "OPTIONS"),
            allow_headers=("Authorization", "Content-Type", "X-API-Key", "X-Request-ID"),
            allow_credentials=allow_creds,
            expose_headers=("X-Request-ID", "X-Voxora-Provenance"),
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        self._sync_origins()
        await super().__call__(scope, receive, send)


class _BodyTooLargeError(Exception):
    """Raised by MaxBodySizeMiddleware when streamed HTTP body exceeds limit."""


class MaxBodySizeMiddleware:
    """Pure ASGI middleware enforcing max request body bytes for both Content-Length and chunked uploads."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("method") not in ("POST", "PUT", "PATCH"):
            await self.app(scope, receive, send)
            return

        max_bytes = get_max_upload_bytes()
        headers_list = scope.get("headers") or []
        req_id: Optional[str] = None
        client = scope.get("client")
        client_host = client[0] if client else "anonymous"
        has_auth = False
        content_len_too_large = False

        for k, v in headers_list:
            lk = k.lower()
            if lk == b"content-length":
                try:
                    if int(v.decode("latin1")) > max_bytes:
                        content_len_too_large = True
                except ValueError:
                    pass
            elif lk == b"x-request-id":
                req_id = sanitize_request_id(v.decode("latin1", errors="ignore"))
            elif lk in (b"x-api-key", b"authorization"):
                has_auth = True

        req_id = req_id or sanitize_request_id(None)
        path = scope.get("path", "/")

        async def _send_413() -> None:
            resp = JSONResponse(
                status_code=413,
                content={"detail": f"Request payload exceeds maximum allowed size ({max_bytes} bytes)."},
            )
            resp.headers["X-Request-ID"] = req_id
            apply_security_headers(resp.headers, path)
            log_structured_request(
                request_id=req_id,
                method=scope.get("method", "POST"),
                path=path,
                status_code=413,
                duration_ms=0.0,
                client_host=client_host,
                authenticated=has_auth,
            )
            await resp(scope, receive, send)

        if content_len_too_large:
            await _send_413()
            return

        bytes_seen = 0
        exceeded = False
        response_started = False

        async def _guarded_receive():
            nonlocal bytes_seen, exceeded
            msg = await receive()
            if msg.get("type") == "http.request":
                bytes_seen += len(msg.get("body", b""))
                if bytes_seen > max_bytes:
                    exceeded = True
                    raise _BodyTooLargeError()
            return msg

        async def _tracking_send(message):
            nonlocal response_started
            if exceeded:
                return
            if message.get("type") == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, _guarded_receive, _tracking_send)
        except _BodyTooLargeError:
            pass

        if exceeded and not response_started:
            await _send_413()


class SlidingWindowRateLimiter:
    """Thread-safe bounded per-principal 60-second sliding-window rate limiter."""

    def __init__(self, limit_per_min: Optional[int] = None, max_principals: int = 10000) -> None:
        self._limit_override = limit_per_min
        self._max_principals = max(100, int(max_principals))
        self._hits: Dict[str, Deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def current_limit(self) -> int:
        if self._limit_override is not None:
            return self._limit_override
        return int(os.getenv("VOXORA_RATE_LIMIT_PER_MIN", "60"))

    def _prune_stale_locked(self, cutoff: float) -> None:
        empty_keys = [k for k, dq in self._hits.items() if not dq or dq[-1] < cutoff]
        for k in empty_keys:
            self._hits.pop(k, None)
        while len(self._hits) > self._max_principals:
            oldest = next(iter(self._hits))
            self._hits.pop(oldest, None)

    def check_and_consume(self, principal: str) -> None:
        limit = self.current_limit()
        if limit <= 0:
            return
        now = time.monotonic()
        cutoff = now - 60.0
        with self._lock:
            if len(self._hits) > self._max_principals // 2:
                self._prune_stale_locked(cutoff)
            q = self._hits[principal]
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= limit:
                raise HTTPException(
                    status_code=429,
                    detail=f"Rate limit exceeded ({limit} requests/min) for principal.",
                )
            q.append(now)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


@dataclass
class WsTicketRecord:
    ticket: str
    owner_id: Optional[str]
    operation: str
    issued_at: float
    expires_at: float
    used: bool = False


class WsTicketStore:
    """Short-lived, single-use WebSocket ticket store bound to (owner_id, operation)."""

    def __init__(self, ttl_seconds: Optional[float] = None, max_entries: int = 2000) -> None:
        self._ttl_override = ttl_seconds
        self._max_entries = max(50, int(max_entries))
        self._lock = threading.Lock()
        self._tickets: Dict[str, WsTicketRecord] = {}

    def _effective_ttl(self, ttl_seconds: Optional[float] = None) -> float:
        if ttl_seconds is not None:
            return max(0.01, float(ttl_seconds))
        if self._ttl_override is not None:
            return max(0.01, float(self._ttl_override))
        raw = os.getenv("VOXORA_WS_TICKET_TTL_S", str(_DEFAULT_WS_TICKET_TTL_S)).strip()
        try:
            return max(1.0, float(raw))
        except ValueError:
            return _DEFAULT_WS_TICKET_TTL_S

    def _prune_locked(self, now: float) -> None:
        expired = [tok for tok, rec in self._tickets.items() if rec.expires_at <= now or rec.used]
        for tok in expired:
            self._tickets.pop(tok, None)
        while len(self._tickets) >= self._max_entries:
            oldest = next(iter(self._tickets))
            self._tickets.pop(oldest, None)

    def issue_ticket(
        self,
        *,
        owner_id: Optional[str],
        operation: str = "/ws/synthesize",
        ttl_seconds: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Issue a cryptographically random, short-lived, single-use WS ticket."""
        now = time.time()
        ttl = self._effective_ttl(ttl_seconds)
        token = secrets.token_urlsafe(24)
        rec = WsTicketRecord(
            ticket=token,
            owner_id=owner_id,
            operation=operation,
            issued_at=now,
            expires_at=now + ttl,
            used=False,
        )
        with self._lock:
            self._prune_locked(now)
            self._tickets[token] = rec
        return {
            "ticket": token,
            "operation": operation,
            "expires_in_s": round(ttl, 2),
        }

    def consume_ticket(
        self,
        ticket: str,
        *,
        expected_operation: str = "/ws/synthesize",
        expected_owner: Optional[str] = None,
        has_header_auth: bool = False,
    ) -> Tuple[bool, Optional[str], str]:
        """Validate and atomically consume a single-use WS ticket."""
        tok = (ticket or "").strip()
        if not tok:
            return False, None, "Empty WebSocket ticket."
        now = time.time()
        with self._lock:
            rec = self._tickets.get(tok)
            if rec is None:
                return False, None, "Invalid or unknown WebSocket ticket."
            if rec.expires_at <= now:
                self._tickets.pop(tok, None)
                return False, None, "WebSocket ticket has expired."
            if rec.used:
                self._tickets.pop(tok, None)
                return False, None, "WebSocket ticket has already been used."
            if rec.operation != expected_operation:
                return False, None, "WebSocket ticket is not valid for this operation."
            if has_header_auth and rec.owner_id != expected_owner:
                return False, None, "WebSocket ticket owner does not match caller credentials."
            if is_auth_enabled() and rec.owner_id is None:
                return False, None, "WebSocket ticket lacks an authenticated owner."
            rec.used = True
            self._tickets.pop(tok, None)
            return True, rec.owner_id, "ok"

    def reset(self) -> None:
        with self._lock:
            self._tickets.clear()


class GpuInferenceCoordinator:
    """Single-layer threading.Condition GPU slot coordinator with bounded wait & AnyIO offload.

    Avoids mixing asyncio.Lock and threading.Lock across async routes and worker threads.
    """

    def __init__(self, timeout_s: Optional[float] = None) -> None:
        self._timeout_override = timeout_s
        self._cond = threading.Condition()
        self._busy = False

    def effective_timeout(self, timeout_s: Optional[float] = None) -> float:
        if timeout_s is not None:
            return max(0.01, float(timeout_s))
        if self._timeout_override is not None:
            return max(0.01, float(self._timeout_override))
        return get_gpu_lock_timeout_s()

    def acquire(
        self,
        *,
        timeout: Optional[float] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> bool:
        """Wait up to timeout seconds in a worker thread for exclusive GPU execution."""
        deadline = time.monotonic() + self.effective_timeout(timeout)
        with self._cond:
            while self._busy:
                if cancel_event is not None and cancel_event.is_set():
                    return False
                remaining = deadline - time.monotonic()
                if remaining <= 0.0:
                    return False
                step = min(remaining, 0.05) if cancel_event is not None else remaining
                self._cond.wait(timeout=step)
            if cancel_event is not None and cancel_event.is_set():
                return False
            self._busy = True
            return True

    def release(self) -> None:
        with self._cond:
            self._busy = False
            self._cond.notify_all()

    def notify_waiters(self) -> None:
        """Wake waiting worker threads immediately (e.g., on request cancellation)."""
        with self._cond:
            self._cond.notify_all()

    @contextmanager
    def slot(
        self,
        *,
        timeout: Optional[float] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Iterator[None]:
        """Acquire exclusive GPU slot with bounded wait or raise ResourceExhaustedError."""
        acquired = self.acquire(timeout=timeout, cancel_event=cancel_event)
        if not acquired:
            if cancel_event is not None and cancel_event.is_set():
                raise InvalidInputError("Request cancelled while waiting for GPU slot.")
            raise ResourceExhaustedError(
                f"GPU inference queue timed out after {self.effective_timeout(timeout):.2f}s."
            )
        try:
            yield
        finally:
            self.release()

    def is_busy(self) -> bool:
        with self._cond:
            return self._busy

    async def run(
        self,
        fn: Callable[..., _T],
        *args: Any,
        timeout: Optional[float] = None,
        cancel_event: Optional[threading.Event] = None,
        **kwargs: Any,
    ) -> _T:
        """Run a blocking GPU callable off the event loop under the bounded GPU slot.

        On async cancellation, sets ``cancel_event`` and wakes waiting slot threads
        immediately rather than blocking for the full GPU lock timeout, while keeping
        ``slot()`` release ownership scoped to execution.
        """
        effective_cancel = cancel_event if cancel_event is not None else threading.Event()

        def _worker() -> _T:
            with self.slot(timeout=timeout, cancel_event=effective_cancel):
                if effective_cancel.is_set():
                    raise InvalidInputError("Request cancelled before inference started.")
                return fn(*args, **kwargs)

        try:
            return await anyio.to_thread.run_sync(
                _worker,
                abandon_on_cancel=True,
            )
        except BaseException:
            effective_cancel.set()
            self.notify_waiters()
            raise


class MetricsRegistry:
    """In-process metrics store for /metrics."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.started_at = time.time()
        self.requests_total = 0
        self.requests_success = 0
        self.requests_error = 0
        self.last_latency_s: Optional[float] = None
        self.last_ttfa_s: Optional[float] = None
        self.last_rtf: Optional[float] = None
        self.errors_by_status: Dict[str, int] = defaultdict(int)

    def record(
        self,
        *,
        ok: bool,
        status_code: int,
        latency_s: Optional[float] = None,
        ttfa_s: Optional[float] = None,
        rtf: Optional[float] = None,
    ) -> None:
        with self._lock:
            self.requests_total += 1
            if ok:
                self.requests_success += 1
            else:
                self.requests_error += 1
                self.errors_by_status[str(status_code)] += 1
            if latency_s is not None:
                self.last_latency_s = round(float(latency_s), 4)
            if ttfa_s is not None:
                self.last_ttfa_s = round(float(ttfa_s), 4)
            if rtf is not None:
                self.last_rtf = round(float(rtf), 4)

    def snapshot(self, prompt_cache_size: int = 0) -> Dict[str, Any]:
        gpu_free_gb = None
        gpu_total_gb = None
        if torch.cuda.is_available():
            try:
                free_b, total_b = torch.cuda.mem_get_info()
                gpu_free_gb = round(free_b / 1024**3, 3)
                gpu_total_gb = round(total_b / 1024**3, 3)
            except Exception:
                pass
        with self._lock:
            return {
                "uptime_s": round(time.time() - self.started_at, 1),
                "requests_total": self.requests_total,
                "requests_success": self.requests_success,
                "requests_error": self.requests_error,
                "errors_by_status": dict(self.errors_by_status),
                "last_latency_s": self.last_latency_s,
                "last_ttfa_s": self.last_ttfa_s,
                "last_rtf": self.last_rtf,
                "prompt_cache_entries": prompt_cache_size,
                "gpu_free_vram_gb": gpu_free_gb,
                "gpu_total_vram_gb": gpu_total_gb,
            }


rate_limiter = SlidingWindowRateLimiter()
ws_ticket_store = WsTicketStore()
gpu_coordinator = GpuInferenceCoordinator()
metrics_registry = MetricsRegistry()


def _extract_header_api_key(headers: Any) -> str:
    provided = str(headers.get("x-api-key", "")).strip()
    if provided:
        return provided
    auth = str(headers.get("authorization", "")).strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return ""


def _authenticate_credentials(
    *,
    headers: Any,
    client_host: str,
) -> Optional[str]:
    keys = parse_api_keys_env()
    if not keys:
        rate_limiter.check_and_consume(client_host)
        return None

    provided = _extract_header_api_key(headers)
    if not provided:
        raise HTTPException(status_code=401, detail="Missing API key (X-API-Key or Bearer token required).")

    matched_owner: Optional[str] = None
    for valid_key, owner_id in keys.items():
        if hmac.compare_digest(provided, valid_key):
            matched_owner = owner_id
            break
    if matched_owner is None:
        raise HTTPException(status_code=401, detail="Invalid API key.")

    rate_limiter.check_and_consume(matched_owner)
    return matched_owner


def enforce_rate_limit(request: Request, bucket: str = "public") -> None:
    """Rate-limit unauthenticated / webhook routes using client IP or caller principal."""
    client_host = request.client.host if request.client else "anonymous"
    rate_limiter.check_and_consume(f"{bucket}:{client_host}")


def authenticate_request(request: Request) -> Optional[str]:
    """Authenticate API key when VOXORA_API_KEYS is set; return owner_id or None in open dev mode."""
    client_host = request.client.host if request.client else "anonymous"
    return _authenticate_credentials(headers=request.headers, client_host=client_host)


def _normalize_origin(origin: str) -> Optional[str]:
    """Normalize an HTTP(S) Origin header to scheme://host[:port], or None if invalid."""
    raw = (origin or "").strip()
    if not raw or raw.lower() == "null":
        return None
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return None
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https") or not parsed.netloc:
        return None
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment or parsed.username or parsed.password:
        return None
    host = (parsed.hostname or "").lower()
    if not host:
        return None
    try:
        port = parsed.port
    except ValueError:
        return None
    if port is not None and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc = f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
    else:
        netloc = f"[{host}]" if ":" in host else host
    return f"{scheme}://{netloc}"


def validate_websocket_origin(websocket: WebSocket) -> Tuple[bool, int, str]:
    """Validate WebSocket HTTP Origin header against VOXORA_CORS_ORIGINS before accept().

    Policy:
    - When Origin is present: compare against normalized VOXORA_CORS_ORIGINS. If
      VOXORA_CORS_ORIGINS is empty, only exact same-origin (matching scheme and Host)
      is permitted; cross-origin browser requests and 'null' origins are rejected (4403).
    - When Origin is omitted (non-browser clients such as SDK/CLI tools): allowed by
      default while still requiring WebSocket authentication when enabled. Set
      VOXORA_WS_REQUIRE_ORIGIN=1 to reject connections without an Origin header (4403).
    """
    raw_origin = websocket.headers.get("origin")
    if raw_origin is None or not raw_origin.strip():
        require_origin = os.getenv("VOXORA_WS_REQUIRE_ORIGIN", "").strip().lower() in ("1", "true", "yes")
        if require_origin:
            return False, 4403, "WebSocket Origin header is required."
        return True, 1000, "ok"

    normalized_origin = _normalize_origin(raw_origin)
    if normalized_origin is None:
        return False, 4403, "WebSocket Origin header is invalid or disallowed."

    configured = parse_cors_origins_env()
    if configured:
        if "*" in configured:
            if is_production_env():
                return (
                    False,
                    4403,
                    "Wildcard VOXORA_CORS_ORIGINS='*' is disallowed for browser WebSocket connections in production.",
                )
            return True, 1000, "ok"
        normalized_allowlist = {_normalize_origin(item) for item in configured}
        normalized_allowlist.discard(None)
        if normalized_origin in normalized_allowlist:
            return True, 1000, "ok"
        return False, 4403, "WebSocket Origin is not in VOXORA_CORS_ORIGINS."

    host_header = (websocket.headers.get("host") or "").strip().lower()
    ws_scheme = (getattr(websocket.url, "scheme", None) or "ws").lower()
    expected_scheme = "https" if ws_scheme == "wss" else "http"
    if host_header:
        same_origin = _normalize_origin(f"{expected_scheme}://{host_header}")
        if same_origin is not None and normalized_origin == same_origin:
            return True, 1000, "ok"
    return False, 4403, "Cross-origin WebSocket connection rejected (VOXORA_CORS_ORIGINS not configured)."


def authenticate_websocket_upgrade(
    websocket: WebSocket,
    *,
    expected_operation: str = "/ws/synthesize",
) -> Tuple[bool, Optional[str], int, str]:
    """Validate Origin and authenticate WebSocket BEFORE accept(); enforces short-lived WS tickets."""
    origin_ok, origin_code, origin_reason = validate_websocket_origin(websocket)
    if not origin_ok:
        return False, None, origin_code, origin_reason

    if "api_key" in websocket.query_params:
        return False, None, 4401, "Query-string api_key authentication is disabled; request a /ws/ticket."

    client_host = websocket.client.host if websocket.client else "anonymous"
    header_key = _extract_header_api_key(websocket.headers)
    header_owner: Optional[str] = None
    has_header_auth = bool(header_key)

    if has_header_auth and is_auth_enabled():
        try:
            header_owner = _authenticate_credentials(headers=websocket.headers, client_host=client_host)
        except HTTPException as exc:
            code = 4429 if exc.status_code == 429 else 4401
            return False, None, code, str(exc.detail)
    else:
        try:
            rate_limiter.check_and_consume(f"ws:{client_host}")
        except HTTPException as exc:
            return False, None, 4429, str(exc.detail)

    raw_ticket = websocket.query_params.get("ticket")
    if raw_ticket is not None:
        ok, ticket_owner, reason = ws_ticket_store.consume_ticket(
            raw_ticket,
            expected_operation=expected_operation,
            expected_owner=header_owner,
            has_header_auth=has_header_auth,
        )
        if not ok:
            return False, None, 4401, reason
        if ticket_owner is not None:
            try:
                rate_limiter.check_and_consume(ticket_owner)
            except HTTPException as exc:
                return False, None, 4429, str(exc.detail)
        return True, ticket_owner, 1000, "ok"

    if has_header_auth and header_owner is not None:
        return True, header_owner, 1000, "ok"

    if is_auth_enabled() or is_production_env():
        return False, None, 4401, "Missing WebSocket authentication ticket."

    # Intentional open dev mode ONLY when VOXORA_API_KEYS is unset and VOXORA_ENV != production
    return True, None, 1000, "ok"


async def read_upload_with_limit(
    upload: UploadFile,
    max_bytes: Optional[int] = None,
    *,
    require_non_empty: bool = True,
) -> bytes:
    """Read UploadFile in chunks enforcing max upload size (HTTP 413)."""
    limit = max_bytes if max_bytes is not None else get_max_upload_bytes()
    chunks: List[bytes] = []
    total = 0
    while True:
        chunk = await upload.read(65536)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise HTTPException(
                status_code=413,
                detail=f"Uploaded file exceeds maximum allowed size ({limit} bytes).",
            )
        chunks.append(chunk)
    payload = b"".join(chunks)
    if require_non_empty and not payload:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    return payload


def assert_profile_ownership(meta: Dict[str, Any], caller_owner: Optional[str]) -> None:
    """Enforce strict per-user isolation and quarantine unowned legacy profiles when auth is enabled."""
    auth_active = is_auth_enabled() or is_production_env()
    if not auth_active and caller_owner is None:
        return

    if caller_owner is None:
        raise HTTPException(status_code=401, detail="Authentication required.")

    profile_owner = meta.get("owner_id")
    if not isinstance(profile_owner, str) or not profile_owner.strip():
        raise HTTPException(
            status_code=403,
            detail="Access denied: unowned legacy profile is quarantined while API authentication is enabled.",
        )

    if not hmac.compare_digest(profile_owner.strip(), str(caller_owner)):
        raise HTTPException(status_code=403, detail="Access denied: profile belongs to another user.")


def check_consent_scope(consent: Optional[Dict[str, Any]], use_context: str = "tts_synthesis") -> None:
    """Verify the consent scope covers the requested use context (T3.3)."""
    if not isinstance(consent, dict):
        return
    scopes = consent.get("scope") or []
    if "*" in scopes or use_context in scopes:
        return
    raise HTTPException(
        status_code=403,
        detail=f"Consent scope {scopes} does not authorize '{use_context}'.",
    )
