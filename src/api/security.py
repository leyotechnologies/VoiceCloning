"""API key auth, CORS, request tracing, security headers, upload guards, rate limits, and /metrics."""

from __future__ import annotations

import asyncio
from collections import defaultdict, deque
import hmac
import json
import logging
import os
import re
import threading
import time
from typing import Any, Deque, Dict, List, Optional
import uuid

from fastapi import HTTPException, Request, UploadFile, WebSocket
from starlette.middleware.cors import CORSMiddleware
from starlette.types import ASGIApp, Receive, Scope, Send
import torch

from engine.exceptions.errors import ProfileEncryptionError
from engine.profile.storage import SecureStorage

logger = logging.getLogger("voxora.api")

_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
_DEFAULT_MAX_UPLOAD_MB = 25
_PUBLIC_CACHEABLE_PATHS = {"/dashboard", "/listening-test", "/manifest.webmanifest", "/sw.js", "/docs", "/openapi.json"}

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


def is_production_env() -> bool:
    """Return True when VOXORA_ENV indicates production."""
    return os.getenv("VOXORA_ENV", "").strip().lower() in ("production", "prod")


def validate_production_config() -> None:
    """Fail-closed startup guard for VOXORA_ENV=production."""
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
    """Emit a non-secret structured JSON log entry for every HTTP request."""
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


class SlidingWindowRateLimiter:
    """Thread-safe per-principal 60-second sliding-window rate limiter."""

    def __init__(self, limit_per_min: Optional[int] = None) -> None:
        self._limit_override = limit_per_min
        self._hits: Dict[str, Deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def current_limit(self) -> int:
        if self._limit_override is not None:
            return self._limit_override
        return int(os.getenv("VOXORA_RATE_LIMIT_PER_MIN", "60"))

    def check_and_consume(self, principal: str) -> None:
        limit = self.current_limit()
        if limit <= 0:
            return
        now = time.monotonic()
        cutoff = now - 60.0
        with self._lock:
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
metrics_registry = MetricsRegistry()
gpu_inference_lock = asyncio.Lock()


def _authenticate_credentials(
    *,
    headers: Any,
    client_host: str,
    query_api_key: Optional[str] = None,
) -> Optional[str]:
    keys = parse_api_keys_env()
    if not keys:
        rate_limiter.check_and_consume(client_host)
        return None

    provided = str(headers.get("x-api-key", "")).strip()
    if not provided:
        auth = str(headers.get("authorization", "")).strip()
        if auth.lower().startswith("bearer "):
            provided = auth[7:].strip()
    if not provided and query_api_key:
        provided = query_api_key.strip()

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


def authenticate_request(request: Request) -> Optional[str]:
    """Authenticate API key when VOXORA_API_KEYS is set; return owner_id or None in open dev mode."""
    client_host = request.client.host if request.client else "anonymous"
    return _authenticate_credentials(headers=request.headers, client_host=client_host)


def authenticate_websocket(websocket: WebSocket) -> Optional[str]:
    """Authenticate WebSocket connection via headers or ?api_key= query parameter."""
    client_host = websocket.client.host if websocket.client else "anonymous"
    query_key = websocket.query_params.get("api_key")
    return _authenticate_credentials(
        headers=websocket.headers,
        client_host=client_host,
        query_api_key=query_key,
    )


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
    """Enforce per-user profile isolation when API auth is active."""
    if caller_owner is None:
        return
    profile_owner = meta.get("owner_id")
    if profile_owner and profile_owner != caller_owner:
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
