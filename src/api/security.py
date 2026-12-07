"""API key auth, per-user isolation, sliding-window rate limits, consent scopes, and /metrics (T3.1, T3.3, T3.7, T3.9)."""

from __future__ import annotations

import asyncio
from collections import defaultdict, deque
import hmac
import os
import threading
import time
from typing import Any, Deque, Dict, Optional

from fastapi import HTTPException, Request
import torch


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


def authenticate_request(request: Request) -> Optional[str]:
    """Authenticate API key when VOXORA_API_KEYS is set; return owner_id or None in open dev mode."""
    keys = parse_api_keys_env()
    if not keys:
        client_host = request.client.host if request.client else "anonymous"
        rate_limiter.check_and_consume(client_host)
        return None

    provided = request.headers.get("x-api-key", "").strip()
    if not provided:
        auth = request.headers.get("authorization", "").strip()
        if auth.lower().startswith("bearer "):
            provided = auth[7:].strip()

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
