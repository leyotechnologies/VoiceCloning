"""Sync and async Python SDK for the VOXORA Voice Engine HTTP & streaming API."""

from __future__ import annotations

import base64
from dataclasses import dataclass
import json
import os
from pathlib import Path
from typing import Any, AsyncIterator, Dict, Iterator, List, Optional, Sequence, Tuple, Union

import httpx


DEFAULT_BASE_URL = "http://127.0.0.1:8000"


class VoxoraClientError(Exception):
    """Base exception raised by VoxoraClient and AsyncVoxoraClient."""

    def __init__(
        self,
        message: str,
        *,
        status_code: Optional[int] = None,
        detail: Optional[str] = None,
        request_id: Optional[str] = None,
        payload: Optional[Any] = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.detail = detail
        self.request_id = request_id
        self.payload = payload


class VoxoraAuthError(VoxoraClientError):
    """Raised on HTTP 401/403 authentication, ownership, or consent scope failures."""


class VoxoraNotFoundError(VoxoraClientError):
    """Raised on HTTP 404 when a profile or resource does not exist."""


class VoxoraRateLimitError(VoxoraClientError):
    """Raised on HTTP 429 rate-limit or GPU resource exhaustion errors."""


class VoxoraValidationError(VoxoraClientError):
    """Raised on HTTP 400/413/422 invalid input or payload size errors."""


class VoxoraServerError(VoxoraClientError):
    """Raised on HTTP 5xx server or model inference failures."""


@dataclass(slots=True)
class SynthesisResult:
    """Binary audio response returned by /synthesize and /synthesize/long."""

    audio_bytes: bytes
    media_type: str = "audio/wav"
    provenance: Optional[Dict[str, Any]] = None
    request_id: Optional[str] = None

    @property
    def content(self) -> bytes:
        return self.audio_bytes

    def save(self, path: Union[str, Path]) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(self.audio_bytes)
        return target


@dataclass(slots=True)
class StreamChunk:
    """Decoded audio chunk yielded by /synthesize/stream."""

    chunk: int
    total: int
    clause: str
    audio_bytes: bytes
    format: str = "wav"
    media_type: str = "audio/wav"
    provenance: Optional[Dict[str, Any]] = None


def _coerce_audio_bytes(
    audio: Union[str, Path, bytes, bytearray], default_filename: str = "audio.wav"
) -> Tuple[str, bytes]:
    if isinstance(audio, (bytes, bytearray)):
        return default_filename, bytes(audio)
    path = Path(audio)
    return path.name or default_filename, path.read_bytes()


def _parse_provenance_header(headers: httpx.Headers) -> Optional[Dict[str, Any]]:
    raw = headers.get("x-voxora-provenance")
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


def _extract_error_detail(resp: httpx.Response) -> Tuple[str, Any]:
    payload: Any = None
    try:
        payload = resp.json()
    except Exception:
        text = resp.text.strip()
        return text or f"HTTP {resp.status_code}", None

    if isinstance(payload, dict):
        detail = payload.get("detail") or payload.get("message") or payload.get("error")
        if isinstance(detail, (dict, list)):
            return json.dumps(detail), payload
        if detail is not None:
            return str(detail), payload
    return json.dumps(payload), payload


def _raise_for_status(resp: httpx.Response) -> None:
    if resp.status_code < 400:
        return
    detail, payload = _extract_error_detail(resp)
    req_id = resp.headers.get("x-request-id")
    msg = f"VOXORA API error {resp.status_code}: {detail}"
    kwargs = {
        "status_code": resp.status_code,
        "detail": detail,
        "request_id": req_id,
        "payload": payload,
    }
    if resp.status_code in (401, 403):
        raise VoxoraAuthError(msg, **kwargs)
    if resp.status_code == 404:
        raise VoxoraNotFoundError(msg, **kwargs)
    if resp.status_code == 429:
        raise VoxoraRateLimitError(msg, **kwargs)
    if resp.status_code in (400, 413, 422):
        raise VoxoraValidationError(msg, **kwargs)
    if resp.status_code >= 500:
        raise VoxoraServerError(msg, **kwargs)
    raise VoxoraClientError(msg, **kwargs)


def _merge_synth_params(
    params: Optional[Dict[str, Any]] = None, **overrides: Any
) -> Dict[str, Any]:
    merged: Dict[str, Any] = dict(params or {})
    for key, val in overrides.items():
        if val is not None:
            merged[key] = val
    return merged


def _build_batch_payload(
    voice_profile_id: str,
    lines: Optional[Sequence[str]] = None,
    items: Optional[Sequence[Dict[str, Any]]] = None,
    params: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    payload: Dict[str, Any] = {"voice_profile_id": voice_profile_id}
    if lines is not None:
        payload["lines"] = list(lines)
    if items is not None:
        payload["items"] = [dict(item) for item in items]
    if params is not None:
        payload["params"] = dict(params)
    return payload


def _build_agent_payload(
    voice_profile_id: str,
    user_text: str,
    *,
    target_language: str = "ta-en",
    register: str = "casual",
    speed_ratio: Optional[float] = None,
    session_id: Optional[str] = None,
    history: Optional[List[Dict[str, str]]] = None,
    system_prompt: Optional[str] = None,
    emotion: Optional[str] = None,
    auto_sentiment: Optional[bool] = None,
    normalize_loudness: Optional[bool] = None,
    format: Optional[str] = None,
) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "voice_profile_id": voice_profile_id,
        "user_text": user_text,
        "target_language": target_language,
        "register": register,
    }
    optional_fields = {
        "speed_ratio": speed_ratio,
        "session_id": session_id,
        "history": history,
        "system_prompt": system_prompt,
        "emotion": emotion,
        "auto_sentiment": auto_sentiment,
        "normalize_loudness": normalize_loudness,
        "format": format,
    }
    for key, val in optional_fields.items():
        if val is not None:
            payload[key] = val
    return payload


def _parse_stream_line(raw_line: str) -> Optional[StreamChunk]:
    line = raw_line.strip()
    if not line:
        return None
    obj = json.loads(line)
    b64 = obj.get("audio_base64") or obj.get("wav_base64") or ""
    return StreamChunk(
        chunk=int(obj.get("chunk", 0)),
        total=int(obj.get("total", 0)),
        clause=str(obj.get("clause", "")),
        audio_bytes=base64.b64decode(b64) if b64 else b"",
        format=str(obj.get("format", "wav")),
        media_type=str(obj.get("media_type", "audio/wav")),
        provenance=obj.get("provenance"),
    )


def _build_headers(api_key: Optional[str], extra_headers: Optional[Dict[str, str]]) -> Dict[str, str]:
    headers: Dict[str, str] = {}
    if extra_headers:
        headers.update(extra_headers)
    if api_key:
        headers.setdefault("X-API-Key", api_key)
    return headers


class VoxoraClient:
    """Synchronous Python SDK client for the VOXORA Voice Engine API."""

    def __init__(
        self,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        *,
        timeout: float = 60.0,
        headers: Optional[Dict[str, str]] = None,
        transport: Optional[httpx.BaseTransport] = None,
        client: Optional[httpx.Client] = None,
    ) -> None:
        resolved_url = (base_url or os.getenv("VOXORA_URL") or DEFAULT_BASE_URL).rstrip("/")
        resolved_key = api_key if api_key is not None else os.getenv("VOXORA_API_KEY")
        self.base_url = resolved_url
        self.api_key = resolved_key.strip() if resolved_key else None
        self._owns_client = client is None
        self._client = client or httpx.Client(
            base_url=self.base_url,
            headers=_build_headers(self.api_key, headers),
            timeout=timeout,
            transport=transport,
        )

    def __enter__(self) -> "VoxoraClient":
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.close()

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def _request_headers(self) -> Dict[str, str]:
        # When an external client (e.g. FastAPI TestClient) is injected, pass auth header explicitly.
        if not self._owns_client and self.api_key:
            return {"X-API-Key": self.api_key}
        return {}

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        extra = self._request_headers()
        if extra:
            merged = dict(extra)
            merged.update(kwargs.pop("headers", {}) or {})
            kwargs["headers"] = merged
        resp = self._client.request(method, path, **kwargs)
        _raise_for_status(resp)
        return resp

    # ------------------------------------------------------------------
    # Health, readiness, metrics, languages
    # ------------------------------------------------------------------

    def health(self) -> Dict[str, Any]:
        return self._request("GET", "/health").json()

    def ready(self, *, raise_on_not_ready: bool = False) -> Dict[str, Any]:
        resp = self._client.request("GET", "/ready", headers=self._request_headers())
        if resp.status_code == 503 and not raise_on_not_ready:
            return resp.json()
        _raise_for_status(resp)
        return resp.json()

    def metrics(self) -> Dict[str, Any]:
        return self._request("GET", "/metrics").json()

    def languages(self) -> Dict[str, Any]:
        return self._request("GET", "/languages").json()

    # ------------------------------------------------------------------
    # Profile CRUD, export, consent, revocation
    # ------------------------------------------------------------------

    def create_profile(
        self,
        audio: Union[str, Path, bytes, bytearray],
        name: str,
        *,
        subject_type: str = "self",
        statement_version: str = "v1",
        scope: Sequence[str] = ("tts_synthesis",),
        notes: str = "",
        profile_id: Optional[str] = None,
        reference_text: Optional[str] = None,
        filename: str = "reference.wav",
    ) -> Dict[str, Any]:
        fname, raw = _coerce_audio_bytes(audio, filename)
        form: Dict[str, Any] = {
            "name": name,
            "subject_type": subject_type,
            "statement_version": statement_version,
            "scope": json.dumps(list(scope)),
            "notes": notes,
        }
        if profile_id is not None:
            form["profile_id"] = profile_id
        if reference_text is not None:
            form["reference_text"] = reference_text
        return self._request(
            "POST",
            "/profiles",
            files={"file": (fname, raw, "audio/wav")},
            data=form,
        ).json()

    def list_profiles(self, q: Optional[str] = None) -> List[Dict[str, Any]]:
        params = {"q": q} if q else None
        data = self._request("GET", "/profiles", params=params).json()
        return list(data.get("profiles", []))

    def get_profile(self, profile_id: str) -> Dict[str, Any]:
        return self._request("GET", f"/profiles/{profile_id}").json()

    def update_profile(
        self,
        profile_id: str,
        *,
        name: Optional[str] = None,
        is_primary_active: Optional[bool] = None,
    ) -> Dict[str, Any]:
        body: Dict[str, Any] = {}
        if name is not None:
            body["name"] = name
        if is_primary_active is not None:
            body["is_primary_active"] = is_primary_active
        return self._request("PATCH", f"/profiles/{profile_id}", json=body).json()

    def export_profile(self, profile_id: str) -> Dict[str, Any]:
        return self._request("GET", f"/profiles/{profile_id}/export").json()

    def revoke_profile(self, profile_id: str) -> Dict[str, Any]:
        return self._request("POST", f"/profiles/{profile_id}/revoke").json()

    def delete_profile(self, profile_id: str) -> Dict[str, Any]:
        return self._request("DELETE", f"/profiles/{profile_id}").json()

    def consent_challenge(
        self, subject_name: str = "speaker", *, profile_id: Optional[str] = None
    ) -> Dict[str, Any]:
        form: Dict[str, Any] = {"subject_name": subject_name}
        if profile_id is not None:
            form["profile_id"] = profile_id
        return self._request(
            "POST", "/profiles/consent-challenge", data=form
        ).json()

    def ws_ticket(self, operation: str = "/ws/synthesize") -> Dict[str, Any]:
        return self._request("POST", "/ws/ticket", json={"operation": operation}).json()

    def verify_consent(
        self,
        profile_id: str,
        audio: Union[str, Path, bytes, bytearray],
        expected_phrase: str,
        *,
        challenge_id: Optional[str] = None,
        language: str = "english",
        filename: str = "consent.wav",
    ) -> Dict[str, Any]:
        fname, raw = _coerce_audio_bytes(audio, filename)
        form: Dict[str, Any] = {
            "profile_id": profile_id,
            "expected_phrase": expected_phrase,
            "language": language,
        }
        if challenge_id is not None:
            form["challenge_id"] = challenge_id
        return self._request(
            "POST",
            "/profiles/verify-consent",
            files={"file": (fname, raw, "audio/wav")},
            data=form,
        ).json()

    # ------------------------------------------------------------------
    # Synthesis, streaming, batch
    # ------------------------------------------------------------------

    def synthesize(
        self,
        text: str,
        voice_profile_id: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        long: bool = False,
        **extra_params: Any,
    ) -> SynthesisResult:
        merged = _merge_synth_params(params, **extra_params)
        endpoint = "/synthesize/long" if long else "/synthesize"
        payload: Dict[str, Any] = {"text": text, "voice_profile_id": voice_profile_id}
        if merged:
            payload["params"] = merged
        resp = self._request("POST", endpoint, json=payload)
        return SynthesisResult(
            audio_bytes=resp.content,
            media_type=resp.headers.get("content-type", "audio/wav").split(";")[0],
            provenance=_parse_provenance_header(resp.headers),
            request_id=resp.headers.get("x-request-id"),
        )

    def synthesize_long(
        self,
        text: str,
        voice_profile_id: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        language: Optional[str] = None,
        normalize_text: Optional[bool] = None,
        speed_ratio: Optional[float] = None,
        emotion: Optional[str] = None,
        auto_sentiment: Optional[bool] = None,
        normalize_loudness: Optional[bool] = None,
        format: Optional[str] = None,
        watermark: Optional[bool] = None,
    ) -> SynthesisResult:
        return self.synthesize(
            text,
            voice_profile_id,
            params=params,
            long=True,
            language=language,
            normalize_text=normalize_text,
            speed_ratio=speed_ratio,
            emotion=emotion,
            auto_sentiment=auto_sentiment,
            normalize_loudness=normalize_loudness,
            format=format,
            watermark=watermark,
        )

    def synthesize_stream(
        self,
        text: str,
        voice_profile_id: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        **extra_params: Any,
    ) -> Iterator[StreamChunk]:
        merged = _merge_synth_params(params, **extra_params)
        payload: Dict[str, Any] = {"text": text, "voice_profile_id": voice_profile_id}
        if merged:
            payload["params"] = merged

        if not self._owns_client:
            # TestClient does not always support httpx.Client.stream cleanly across versions; request directly
            resp = self._request("POST", "/synthesize/stream", json=payload)
            for line in resp.text.splitlines():
                chunk = _parse_stream_line(line)
                if chunk is not None:
                    yield chunk
            return

        with self._client.stream(
            "POST", "/synthesize/stream", json=payload, headers=self._request_headers()
        ) as resp:
            _raise_for_status(resp)
            for line in resp.iter_lines():
                chunk = _parse_stream_line(line)
                if chunk is not None:
                    yield chunk

    stream = synthesize_stream

    def synthesize_batch(
        self,
        voice_profile_id: str,
        lines: Optional[Sequence[str]] = None,
        *,
        items: Optional[Sequence[Dict[str, Any]]] = None,
        params: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        payload = _build_batch_payload(voice_profile_id, lines=lines, items=items, params=params)
        return self._request("POST", "/synthesize/batch", json=payload).json()

    batch = synthesize_batch

    # ------------------------------------------------------------------
    # Language, watermark, voice agent, ASR
    # ------------------------------------------------------------------

    def preprocess_text(
        self,
        text: str,
        *,
        language: str = "ta-en",
        normalize: bool = True,
        custom_lexicon: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        body: Dict[str, Any] = {"text": text, "language": language, "normalize": normalize}
        if custom_lexicon is not None:
            body["custom_lexicon"] = custom_lexicon
        return self._request("POST", "/text/preprocess", json=body).json()

    def rewrite_text(
        self,
        text: str,
        *,
        target_language: str = "ta",
        register: str = "neutral",
    ) -> Dict[str, Any]:
        return self._request(
            "POST",
            "/text/rewrite",
            json={"text": text, "target_language": target_language, "register": register},
        ).json()

    rewrite = rewrite_text

    def verify_watermark(
        self,
        audio: Union[str, Path, bytes, bytearray],
        *,
        filename: str = "audio.wav",
    ) -> Dict[str, Any]:
        fname, raw = _coerce_audio_bytes(audio, filename)
        return self._request(
            "POST", "/watermark/verify", files={"file": (fname, raw, "audio/wav")}
        ).json()

    def agent_chat(
        self,
        voice_profile_id: str,
        user_text: str,
        *,
        target_language: str = "ta-en",
        register: str = "casual",
        speed_ratio: Optional[float] = None,
        session_id: Optional[str] = None,
        history: Optional[List[Dict[str, str]]] = None,
        system_prompt: Optional[str] = None,
        emotion: Optional[str] = None,
        auto_sentiment: Optional[bool] = None,
        normalize_loudness: Optional[bool] = None,
        format: Optional[str] = None,
    ) -> Dict[str, Any]:
        payload = _build_agent_payload(
            voice_profile_id,
            user_text,
            target_language=target_language,
            register=register,
            speed_ratio=speed_ratio,
            session_id=session_id,
            history=history,
            system_prompt=system_prompt,
            emotion=emotion,
            auto_sentiment=auto_sentiment,
            normalize_loudness=normalize_loudness,
            format=format,
        )
        return self._request("POST", "/agent/chat", json=payload).json()

    def transcribe(
        self,
        audio: Union[str, Path, bytes, bytearray],
        *,
        language: str = "english",
        filename: str = "audio.wav",
    ) -> Dict[str, Any]:
        fname, raw = _coerce_audio_bytes(audio, filename)
        return self._request(
            "POST",
            "/asr/transcribe",
            files={"file": (fname, raw, "audio/wav")},
            data={"language": language},
        ).json()


class AsyncVoxoraClient:
    """Asynchronous Python SDK client for the VOXORA Voice Engine API."""

    def __init__(
        self,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        *,
        timeout: float = 60.0,
        headers: Optional[Dict[str, str]] = None,
        transport: Optional[httpx.AsyncBaseTransport] = None,
        client: Optional[httpx.AsyncClient] = None,
    ) -> None:
        resolved_url = (base_url or os.getenv("VOXORA_URL") or DEFAULT_BASE_URL).rstrip("/")
        resolved_key = api_key if api_key is not None else os.getenv("VOXORA_API_KEY")
        self.base_url = resolved_url
        self.api_key = resolved_key.strip() if resolved_key else None
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            base_url=self.base_url,
            headers=_build_headers(self.api_key, headers),
            timeout=timeout,
            transport=transport,
        )

    async def __aenter__(self) -> "AsyncVoxoraClient":
        return self

    async def __aexit__(self, *_exc: Any) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    def _request_headers(self) -> Dict[str, str]:
        if not self._owns_client and self.api_key:
            return {"X-API-Key": self.api_key}
        return {}

    async def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        extra = self._request_headers()
        if extra:
            merged = dict(extra)
            merged.update(kwargs.pop("headers", {}) or {})
            kwargs["headers"] = merged
        resp = await self._client.request(method, path, **kwargs)
        _raise_for_status(resp)
        return resp

    # ------------------------------------------------------------------
    # Health, readiness, metrics, languages
    # ------------------------------------------------------------------

    async def health(self) -> Dict[str, Any]:
        return (await self._request("GET", "/health")).json()

    async def ready(self, *, raise_on_not_ready: bool = False) -> Dict[str, Any]:
        resp = await self._client.request("GET", "/ready", headers=self._request_headers())
        if resp.status_code == 503 and not raise_on_not_ready:
            return resp.json()
        _raise_for_status(resp)
        return resp.json()

    async def metrics(self) -> Dict[str, Any]:
        return (await self._request("GET", "/metrics")).json()

    async def languages(self) -> Dict[str, Any]:
        return (await self._request("GET", "/languages")).json()

    # ------------------------------------------------------------------
    # Profile CRUD, export, consent, revocation
    # ------------------------------------------------------------------

    async def create_profile(
        self,
        audio: Union[str, Path, bytes, bytearray],
        name: str,
        *,
        subject_type: str = "self",
        statement_version: str = "v1",
        scope: Sequence[str] = ("tts_synthesis",),
        notes: str = "",
        profile_id: Optional[str] = None,
        reference_text: Optional[str] = None,
        filename: str = "reference.wav",
    ) -> Dict[str, Any]:
        fname, raw = _coerce_audio_bytes(audio, filename)
        form: Dict[str, Any] = {
            "name": name,
            "subject_type": subject_type,
            "statement_version": statement_version,
            "scope": json.dumps(list(scope)),
            "notes": notes,
        }
        if profile_id is not None:
            form["profile_id"] = profile_id
        if reference_text is not None:
            form["reference_text"] = reference_text
        resp = await self._request(
            "POST",
            "/profiles",
            files={"file": (fname, raw, "audio/wav")},
            data=form,
        )
        return resp.json()

    async def list_profiles(self, q: Optional[str] = None) -> List[Dict[str, Any]]:
        params = {"q": q} if q else None
        data = (await self._request("GET", "/profiles", params=params)).json()
        return list(data.get("profiles", []))

    async def get_profile(self, profile_id: str) -> Dict[str, Any]:
        return (await self._request("GET", f"/profiles/{profile_id}")).json()

    async def update_profile(
        self,
        profile_id: str,
        *,
        name: Optional[str] = None,
        is_primary_active: Optional[bool] = None,
    ) -> Dict[str, Any]:
        body: Dict[str, Any] = {}
        if name is not None:
            body["name"] = name
        if is_primary_active is not None:
            body["is_primary_active"] = is_primary_active
        return (await self._request("PATCH", f"/profiles/{profile_id}", json=body)).json()

    async def export_profile(self, profile_id: str) -> Dict[str, Any]:
        return (await self._request("GET", f"/profiles/{profile_id}/export")).json()

    async def revoke_profile(self, profile_id: str) -> Dict[str, Any]:
        return (await self._request("POST", f"/profiles/{profile_id}/revoke")).json()

    async def delete_profile(self, profile_id: str) -> Dict[str, Any]:
        return (await self._request("DELETE", f"/profiles/{profile_id}")).json()

    async def consent_challenge(
        self, subject_name: str = "speaker", *, profile_id: Optional[str] = None
    ) -> Dict[str, Any]:
        form: Dict[str, Any] = {"subject_name": subject_name}
        if profile_id is not None:
            form["profile_id"] = profile_id
        return (
            await self._request(
                "POST", "/profiles/consent-challenge", data=form
            )
        ).json()

    async def ws_ticket(self, operation: str = "/ws/synthesize") -> Dict[str, Any]:
        return (await self._request("POST", "/ws/ticket", json={"operation": operation})).json()

    async def verify_consent(
        self,
        profile_id: str,
        audio: Union[str, Path, bytes, bytearray],
        expected_phrase: str,
        *,
        challenge_id: Optional[str] = None,
        language: str = "english",
        filename: str = "consent.wav",
    ) -> Dict[str, Any]:
        fname, raw = _coerce_audio_bytes(audio, filename)
        form: Dict[str, Any] = {
            "profile_id": profile_id,
            "expected_phrase": expected_phrase,
            "language": language,
        }
        if challenge_id is not None:
            form["challenge_id"] = challenge_id
        return (
            await self._request(
                "POST",
                "/profiles/verify-consent",
                files={"file": (fname, raw, "audio/wav")},
                data=form,
            )
        ).json()

    # ------------------------------------------------------------------
    # Synthesis, streaming, batch
    # ------------------------------------------------------------------

    async def synthesize(
        self,
        text: str,
        voice_profile_id: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        long: bool = False,
        **extra_params: Any,
    ) -> SynthesisResult:
        merged = _merge_synth_params(params, **extra_params)
        endpoint = "/synthesize/long" if long else "/synthesize"
        payload: Dict[str, Any] = {"text": text, "voice_profile_id": voice_profile_id}
        if merged:
            payload["params"] = merged
        resp = await self._request("POST", endpoint, json=payload)
        return SynthesisResult(
            audio_bytes=resp.content,
            media_type=resp.headers.get("content-type", "audio/wav").split(";")[0],
            provenance=_parse_provenance_header(resp.headers),
            request_id=resp.headers.get("x-request-id"),
        )

    async def synthesize_long(
        self,
        text: str,
        voice_profile_id: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        language: Optional[str] = None,
        normalize_text: Optional[bool] = None,
        speed_ratio: Optional[float] = None,
        emotion: Optional[str] = None,
        auto_sentiment: Optional[bool] = None,
        normalize_loudness: Optional[bool] = None,
        format: Optional[str] = None,
        watermark: Optional[bool] = None,
    ) -> SynthesisResult:
        return await self.synthesize(
            text,
            voice_profile_id,
            params=params,
            long=True,
            language=language,
            normalize_text=normalize_text,
            speed_ratio=speed_ratio,
            emotion=emotion,
            auto_sentiment=auto_sentiment,
            normalize_loudness=normalize_loudness,
            format=format,
            watermark=watermark,
        )

    async def synthesize_stream(
        self,
        text: str,
        voice_profile_id: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        **extra_params: Any,
    ) -> AsyncIterator[StreamChunk]:
        merged = _merge_synth_params(params, **extra_params)
        payload: Dict[str, Any] = {"text": text, "voice_profile_id": voice_profile_id}
        if merged:
            payload["params"] = merged

        async with self._client.stream(
            "POST", "/synthesize/stream", json=payload, headers=self._request_headers()
        ) as resp:
            _raise_for_status(resp)
            async for line in resp.aiter_lines():
                chunk = _parse_stream_line(line)
                if chunk is not None:
                    yield chunk

    stream = synthesize_stream

    async def synthesize_batch(
        self,
        voice_profile_id: str,
        lines: Optional[Sequence[str]] = None,
        *,
        items: Optional[Sequence[Dict[str, Any]]] = None,
        params: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        payload = _build_batch_payload(voice_profile_id, lines=lines, items=items, params=params)
        return (await self._request("POST", "/synthesize/batch", json=payload)).json()

    batch = synthesize_batch

    # ------------------------------------------------------------------
    # Language, watermark, voice agent, ASR
    # ------------------------------------------------------------------

    async def preprocess_text(
        self,
        text: str,
        *,
        language: str = "ta-en",
        normalize: bool = True,
        custom_lexicon: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        body: Dict[str, Any] = {"text": text, "language": language, "normalize": normalize}
        if custom_lexicon is not None:
            body["custom_lexicon"] = custom_lexicon
        return (await self._request("POST", "/text/preprocess", json=body)).json()

    async def rewrite_text(
        self,
        text: str,
        *,
        target_language: str = "ta",
        register: str = "neutral",
    ) -> Dict[str, Any]:
        return (
            await self._request(
                "POST",
                "/text/rewrite",
                json={"text": text, "target_language": target_language, "register": register},
            )
        ).json()

    rewrite = rewrite_text

    async def verify_watermark(
        self,
        audio: Union[str, Path, bytes, bytearray],
        *,
        filename: str = "audio.wav",
    ) -> Dict[str, Any]:
        fname, raw = _coerce_audio_bytes(audio, filename)
        return (
            await self._request(
                "POST", "/watermark/verify", files={"file": (fname, raw, "audio/wav")}
            )
        ).json()

    async def agent_chat(
        self,
        voice_profile_id: str,
        user_text: str,
        *,
        target_language: str = "ta-en",
        register: str = "casual",
        speed_ratio: Optional[float] = None,
        session_id: Optional[str] = None,
        history: Optional[List[Dict[str, str]]] = None,
        system_prompt: Optional[str] = None,
        emotion: Optional[str] = None,
        auto_sentiment: Optional[bool] = None,
        normalize_loudness: Optional[bool] = None,
        format: Optional[str] = None,
    ) -> Dict[str, Any]:
        payload = _build_agent_payload(
            voice_profile_id,
            user_text,
            target_language=target_language,
            register=register,
            speed_ratio=speed_ratio,
            session_id=session_id,
            history=history,
            system_prompt=system_prompt,
            emotion=emotion,
            auto_sentiment=auto_sentiment,
            normalize_loudness=normalize_loudness,
            format=format,
        )
        return (await self._request("POST", "/agent/chat", json=payload)).json()

    async def transcribe(
        self,
        audio: Union[str, Path, bytes, bytearray],
        *,
        language: str = "english",
        filename: str = "audio.wav",
    ) -> Dict[str, Any]:
        fname, raw = _coerce_audio_bytes(audio, filename)
        return (
            await self._request(
                "POST",
                "/asr/transcribe",
                files={"file": (fname, raw, "audio/wav")},
                data={"language": language},
            )
        ).json()


__all__ = [
    "AsyncVoxoraClient",
    "DEFAULT_BASE_URL",
    "StreamChunk",
    "SynthesisResult",
    "VoxoraAuthError",
    "VoxoraClient",
    "VoxoraClientError",
    "VoxoraNotFoundError",
    "VoxoraRateLimitError",
    "VoxoraServerError",
    "VoxoraValidationError",
]
