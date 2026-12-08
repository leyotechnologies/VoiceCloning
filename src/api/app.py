import base64
from contextlib import asynccontextmanager
import csv
import io
import json
import os
from pathlib import Path
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
import uuid
import wave

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
import torch

from api.gateway import (
    HealthCheckResponse,
    SynthesizeRequest,
    build_readiness_status,
    map_error_to_response,
    normalize_expressive_params,
    validate_synthesize_request,
)
from api.integrations import (
    PWA_MANIFEST,
    SERVICE_WORKER_JS,
    build_alexa_response,
    build_twilio_twiml,
    compute_speaker_similarity_from_wav,
    transcribe_audio_bytes,
)
from api.security import (
    DynamicCORSMiddleware,
    apply_security_headers,
    assert_profile_ownership,
    authenticate_request,
    authenticate_websocket,
    check_consent_scope,
    get_max_upload_bytes,
    gpu_inference_lock,
    is_production_env,
    log_structured_request,
    metrics_registry,
    parse_api_keys_env,
    read_upload_with_limit,
    sanitize_request_id,
    validate_production_config,
)
from api.ui import DASHBOARD_HTML, LISTENING_TEST_HTML
from engine.audio.formats import export_audio_format, normalize_loudness
from engine.audio.watermark import detect_watermark, embed_watermark
from engine.exceptions.errors import (
    ConsentError,
    ConsentRevokedError,
    InvalidInputError,
    ProfileEncryptionError,
    VoiceEngineError,
)
from engine.language import RuleBasedTextRewriter, build_text_rewriter, list_languages, preprocess_for_synthesis
from engine.profile.consent_verify import generate_consent_challenge, verify_spoken_consent
from engine.profile.manager import VoiceProfileManager
from engine.profile.storage import SecureStorage
from engine.provider.omnivoice import OmniVoiceAdapter

voice_adapter = OmniVoiceAdapter()
voice_profile_manager = VoiceProfileManager(on_revoke=voice_adapter.invalidate_prompt)

_AGENT_SESSIONS_LOCK = threading.Lock()
_AGENT_SESSIONS: Dict[Tuple[str, str], Dict[str, Any]] = {}
_MAX_AGENT_SESSIONS = 200
_MAX_SESSION_MESSAGES = 40
_DEFAULT_MAX_BATCH_ITEMS = 50


@asynccontextmanager
async def lifespan(_app: FastAPI):
    validate_production_config()
    try:
        voice_profile_manager.retry_pending_deletions()
    except Exception:
        pass
    if os.getenv("VOXORA_PRELOAD_MODEL") == "1":
        try:
            voice_adapter.preload()
        except Exception:
            pass
    yield


app = FastAPI(title="VOXORA Voice Engine API", version="0.2.1", lifespan=lifespan)


@app.middleware("http")
async def security_and_tracing_middleware(request: Request, call_next):
    request_id = sanitize_request_id(request.headers.get("x-request-id"))
    request.state.request_id = request_id
    t0 = time.perf_counter()
    client_host = request.client.host if request.client else "anonymous"
    has_auth = bool(request.headers.get("x-api-key") or request.headers.get("authorization"))

    content_len = request.headers.get("content-length")
    if content_len:
        try:
            max_bytes = get_max_upload_bytes()
            if int(content_len) > max_bytes:
                resp = JSONResponse(
                    status_code=413,
                    content={"detail": f"Request payload exceeds maximum allowed size ({max_bytes} bytes)."},
                )
                resp.headers["X-Request-ID"] = request_id
                apply_security_headers(resp.headers, request.url.path)
                log_structured_request(
                    request_id=request_id,
                    method=request.method,
                    path=request.url.path,
                    status_code=413,
                    duration_ms=(time.perf_counter() - t0) * 1000.0,
                    client_host=client_host,
                    authenticated=has_auth,
                )
                return resp
        except ValueError:
            pass

    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    apply_security_headers(response.headers, request.url.path)
    log_structured_request(
        request_id=request_id,
        method=request.method,
        path=request.url.path,
        status_code=response.status_code,
        duration_ms=(time.perf_counter() - t0) * 1000.0,
        client_host=client_host,
        authenticated=has_auth,
    )
    return response


app.add_middleware(DynamicCORSMiddleware)


class SynthesizeRequestModel(BaseModel):
    text: str
    voice_profile_id: str
    params: Optional[Dict[str, Any]] = None


class ProfileUpdateModel(BaseModel):
    name: Optional[str] = None
    is_primary_active: Optional[bool] = None


class TextPreprocessModel(BaseModel):
    text: str
    language: str = "ta-en"
    normalize: bool = True
    custom_lexicon: Optional[Dict[str, str]] = None


class TextRewriteModel(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    text: str
    target_language: str = "ta"
    tone_register: str = Field(default="neutral", alias="register")


class AgentChatModel(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    voice_profile_id: str
    user_text: str
    target_language: str = "ta-en"
    tone_register: str = Field(default="casual", alias="register")
    speed_ratio: Optional[float] = None
    session_id: Optional[str] = None
    history: Optional[List[Dict[str, str]]] = None
    system_prompt: Optional[str] = None
    emotion: Optional[str] = None
    auto_sentiment: bool = False
    normalize_loudness: bool = False
    format: str = "wav"


class BatchSynthesizeItemModel(BaseModel):
    text: str
    id: Optional[str] = None
    params: Optional[Dict[str, Any]] = None


class BatchSynthesizeRequestModel(BaseModel):
    voice_profile_id: str
    lines: Optional[List[str]] = None
    items: Optional[List[BatchSynthesizeItemModel]] = None
    params: Optional[Dict[str, Any]] = None


class ListeningSubmissionModel(BaseModel):
    listener_id: str
    sample_id: str
    native_tamil: bool = True
    mos: int
    smos: int
    ab_preference: str = "A"
    notes: str = ""


def _parse_scope(scope_raw: str) -> List[str]:
    text = scope_raw.strip()
    if text.startswith("["):
        parsed = json.loads(text)
        if not isinstance(parsed, list):
            raise InvalidInputError("scope JSON must be a list of strings")
        return [str(x).strip() for x in parsed if str(x).strip()]
    return [part.strip() for part in text.split(",") if part.strip()]


@app.post("/profiles", status_code=201)
async def create_profile(
    request: Request,
    file: UploadFile = File(...),
    name: str = Form(...),
    subject_type: str = Form(...),
    statement_version: str = Form(...),
    scope: str = Form(...),
    notes: str = Form(""),
    profile_id: Optional[str] = Form(None),
    reference_text: Optional[str] = Form(None),
):
    owner_id = authenticate_request(request)
    audio_bytes = await read_upload_with_limit(file)
    try:
        scope_list = _parse_scope(scope)
        consent = {
            "subject_type": subject_type,
            "statement_version": statement_version,
            "scope": scope_list,
            "granted": True,
            "notes": notes,
        }
        extra_meta = {"reference_text": reference_text} if reference_text else None
        meta = voice_profile_manager.register_profile(
            audio_bytes_or_path=audio_bytes,
            name=name,
            consent=consent,
            profile_id=profile_id,
            metadata=extra_meta,
            owner_id=owner_id,
        )
        return meta
    except (InvalidInputError, ConsentError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except ProfileEncryptionError as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid scope JSON: {exc}")


@app.get("/profiles")
async def list_profiles(request: Request, q: Optional[str] = Query(None)):
    owner_id = authenticate_request(request)
    if q or owner_id is not None:
        return {"profiles": voice_profile_manager.search_profiles(query=q, owner_id=owner_id)}
    ids = voice_profile_manager.list_profiles()
    return {"profiles": [voice_profile_manager.get_profile(pid) for pid in ids]}


@app.get("/profiles/{profile_id}")
async def get_profile(request: Request, profile_id: str):
    owner_id = authenticate_request(request)
    try:
        meta = voice_profile_manager.get_profile(profile_id)
        assert_profile_ownership(meta, owner_id)
        return meta
    except InvalidInputError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.patch("/profiles/{profile_id}")
async def update_profile(request: Request, profile_id: str, body: ProfileUpdateModel):
    owner_id = authenticate_request(request)
    try:
        meta = voice_profile_manager.get_profile(profile_id)
        assert_profile_ownership(meta, owner_id)
        if body.name is not None:
            meta = voice_profile_manager.rename_profile(profile_id, body.name)
        if body.is_primary_active is not None:
            meta = voice_profile_manager.set_active_profile(profile_id, body.is_primary_active)
        return meta
    except InvalidInputError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except ConsentRevokedError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.get("/profiles/{profile_id}/export")
async def export_profile(request: Request, profile_id: str):
    owner_id = authenticate_request(request)
    try:
        meta = voice_profile_manager.get_profile(profile_id)
        assert_profile_ownership(meta, owner_id)
        return voice_profile_manager.export_profile(profile_id)
    except InvalidInputError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.post("/profiles/{profile_id}/revoke")
async def revoke_profile(request: Request, profile_id: str):
    owner_id = authenticate_request(request)
    try:
        meta = voice_profile_manager.get_profile(profile_id)
        assert_profile_ownership(meta, owner_id)
    except InvalidInputError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    voice_adapter.invalidate_prompt(profile_id)
    voice_profile_manager.revoke_consent(profile_id)
    return voice_profile_manager.get_profile(profile_id)


@app.delete("/profiles/{profile_id}")
async def delete_profile(request: Request, profile_id: str):
    owner_id = authenticate_request(request)
    try:
        meta = voice_profile_manager.get_profile(profile_id)
        assert_profile_ownership(meta, owner_id)
    except InvalidInputError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    voice_adapter.invalidate_prompt(profile_id)
    deleted = voice_profile_manager.delete_profile(profile_id)
    meta = voice_profile_manager.get_profile(profile_id)
    receipt = voice_profile_manager.build_deletion_receipt(profile_id, deleted)
    return {
        "profile_id": profile_id,
        "status": meta["status"],
        "deleted_artifacts": deleted,
        "pending_deletion": meta["pending_deletion"],
        "deletion_receipt": receipt,
    }


def _authorize_profile_for_synthesis(
    profile_id: str, owner_id: Optional[str], use_context: str = "tts_synthesis"
) -> Dict[str, Any]:
    try:
        voice_profile = voice_profile_manager.get_profile(profile_id)
        assert_profile_ownership(voice_profile, owner_id)
        if not voice_profile_manager.is_authorized(voice_profile):
            raise ConsentRevokedError(f"Consent revoked for profile {profile_id}")
        try:
            consent = voice_profile_manager.get_consent(profile_id)
        except ValueError:
            consent = None
        if consent is not None and use_context:
            check_consent_scope(consent, use_context=use_context)
        return voice_profile
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ConsentRevokedError as e:
        raise HTTPException(status_code=403, detail=str(e))


def _postprocess_wav(
    wav_bytes: bytes,
    params: Dict[str, Any],
    profile_id: str,
) -> tuple[bytes, str, Optional[Dict[str, Any]]]:
    out = wav_bytes
    if params.get("normalize_loudness"):
        out = normalize_loudness(out)
    provenance = None
    if params.get("watermark", True):
        out, provenance = embed_watermark(out, profile_id=profile_id, model_version=voice_adapter.MODEL_VERSION)
    fmt = str(params.get("format", "wav"))
    if fmt.lower() != "wav":
        out, media_type = export_audio_format(out, fmt=fmt)
        return out, media_type, provenance
    return out, "audio/wav", provenance


def _wav_duration(wav_bytes: bytes) -> float:
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            return wf.getnframes() / max(wf.getframerate(), 1)
    except Exception:
        return 0.0


@app.post("/synthesize")
async def synthesize(request: Request, body: SynthesizeRequestModel):
    owner_id = authenticate_request(request)
    t0 = time.perf_counter()
    params = dict(body.params or {})
    use_context = str(params.get("use_context", "tts_synthesis"))
    voice_profile = _authorize_profile_for_synthesis(body.voice_profile_id, owner_id, use_context=use_context)

    error_response, _ = validate_synthesize_request(body.text, voice_profile, body.params)
    if error_response:
        metrics_registry.record(ok=False, status_code=int(error_response["http_status"]))
        raise HTTPException(status_code=error_response["http_status"], detail=error_response["message"])

    async with gpu_inference_lock:
        synthesize_request = SynthesizeRequest(
            text=body.text,
            voice_profile=voice_profile,
            params=body.params,
            adapter=voice_adapter,
            profile_manager=voice_profile_manager,
        )
        error_response, audio_bytes = synthesize_request.execute()

    if error_response:
        metrics_registry.record(ok=False, status_code=int(error_response["http_status"]))
        raise HTTPException(status_code=error_response["http_status"], detail=error_response["message"])

    try:
        out_bytes, media_type, provenance = _postprocess_wav(audio_bytes, params, body.voice_profile_id)
    except InvalidInputError as exc:
        metrics_registry.record(ok=False, status_code=400)
        raise HTTPException(status_code=400, detail=str(exc))

    elapsed = time.perf_counter() - t0
    dur = _wav_duration(audio_bytes) if media_type == "audio/wav" else 0.0
    metrics_registry.record(
        ok=True,
        status_code=200,
        latency_s=elapsed,
        ttfa_s=elapsed,
        rtf=(elapsed / dur) if dur > 0 else None,
    )
    headers = {"X-Voxora-Provenance": json.dumps(provenance)} if provenance else {}
    return Response(content=out_bytes, media_type=media_type, headers=headers)


@app.post("/synthesize/long")
async def synthesize_long(request: Request, body: SynthesizeRequestModel):
    """Long-text synthesis (up to 2,000 chars) with chunked crossfade, expressive controls, and format export."""
    owner_id = authenticate_request(request)
    t0 = time.perf_counter()
    raw_params = dict(body.params or {})
    voice_profile = _authorize_profile_for_synthesis(
        body.voice_profile_id, owner_id, use_context=str(raw_params.get("use_context", "tts_synthesis"))
    )

    try:
        params = normalize_expressive_params(raw_params)
        async with gpu_inference_lock:
            audio_bytes = voice_adapter.synthesize_long(
                body.text, voice_profile, params=params, profile_manager=voice_profile_manager
            )
        out_bytes, media_type, provenance = _postprocess_wav(audio_bytes, params, body.voice_profile_id)
    except VoiceEngineError as exc:
        err = map_error_to_response(exc, request_id=getattr(request.state, "request_id", None))
        metrics_registry.record(ok=False, status_code=int(err["http_status"]))
        raise HTTPException(status_code=err["http_status"], detail=err["message"])

    elapsed = time.perf_counter() - t0
    metrics_registry.record(ok=True, status_code=200, latency_s=elapsed, ttfa_s=elapsed)
    headers = {"X-Voxora-Provenance": json.dumps(provenance)} if provenance else {}
    return Response(content=out_bytes, media_type=media_type, headers=headers)


@app.post("/synthesize/batch")
async def synthesize_batch(request: Request, body: BatchSynthesizeRequestModel):
    """GPU-locked multi-line batch synthesis returning base64 audio + metadata per item."""
    owner_id = authenticate_request(request)
    t0 = time.perf_counter()
    base_params = dict(body.params or {})
    voice_profile = _authorize_profile_for_synthesis(
        body.voice_profile_id, owner_id, use_context=str(base_params.get("use_context", "tts_synthesis"))
    )

    raw_items: List[BatchSynthesizeItemModel] = []
    if body.items:
        raw_items = list(body.items)
    elif body.lines:
        raw_items = [BatchSynthesizeItemModel(text=line, id=f"item_{i}") for i, line in enumerate(body.lines)]

    if not raw_items:
        metrics_registry.record(ok=False, status_code=400)
        raise HTTPException(status_code=400, detail="Either 'lines' or 'items' must be a non-empty list.")

    max_batch = int(os.getenv("VOXORA_MAX_BATCH_ITEMS", str(_DEFAULT_MAX_BATCH_ITEMS)) or _DEFAULT_MAX_BATCH_ITEMS)
    if len(raw_items) > max_batch:
        metrics_registry.record(ok=False, status_code=400)
        raise HTTPException(status_code=400, detail=f"Batch exceeds maximum allowed size ({max_batch} items).")

    prepared_items: List[Tuple[int, str, str, Dict[str, Any]]] = []
    try:
        batch_fmt = normalize_expressive_params(base_params).get("format", "wav")
        for idx, item in enumerate(raw_items):
            if not item.text or not item.text.strip() or len(item.text) > 2000:
                raise InvalidInputError(f"Batch item {idx} text must be 1..2000 characters.")
            merged = dict(base_params)
            if item.params:
                merged.update(item.params)
            norm_p = normalize_expressive_params(merged)
            prepared_items.append((idx, item.id or f"item_{idx}", item.text, norm_p))
    except VoiceEngineError as exc:
        err = map_error_to_response(exc, request_id=getattr(request.state, "request_id", None))
        metrics_registry.record(ok=False, status_code=int(err["http_status"]))
        raise HTTPException(status_code=err["http_status"], detail=err["message"])

    results: List[Dict[str, Any]] = []
    total_duration_s = 0.0
    batch_media_type = "audio/wav"
    try:
        async with gpu_inference_lock:
            for idx, item_id, text, item_params in prepared_items:
                wav_bytes = voice_adapter.synthesize_long(
                    text, voice_profile, params=item_params, profile_manager=voice_profile_manager
                )
                dur = round(_wav_duration(wav_bytes), 3)
                total_duration_s += dur
                out_bytes, media_type, provenance = _postprocess_wav(wav_bytes, item_params, body.voice_profile_id)
                if idx == 0:
                    batch_media_type = media_type
                results.append(
                    {
                        "index": idx,
                        "id": item_id,
                        "text": text,
                        "format": item_params["format"],
                        "media_type": media_type,
                        "duration_s": dur,
                        "provenance": provenance,
                        "audio_base64": base64.b64encode(out_bytes).decode("ascii"),
                    }
                )
    except VoiceEngineError as exc:
        err = map_error_to_response(exc, request_id=getattr(request.state, "request_id", None))
        metrics_registry.record(ok=False, status_code=int(err["http_status"]))
        raise HTTPException(status_code=err["http_status"], detail=err["message"])

    elapsed = time.perf_counter() - t0
    metrics_registry.record(ok=True, status_code=200, latency_s=elapsed, ttfa_s=elapsed)
    return {
        "voice_profile_id": body.voice_profile_id,
        "count": len(results),
        "format": batch_fmt,
        "media_type": batch_media_type,
        "total_duration_s": round(total_duration_s, 3),
        "results": results,
    }


@app.post("/synthesize/stream")
async def synthesize_stream(request: Request, body: SynthesizeRequestModel):
    """HTTP chunked streaming (yields sentence/clause audio blobs progressively with expressive & format controls)."""
    owner_id = authenticate_request(request)
    raw_params = dict(body.params or {})
    voice_profile = _authorize_profile_for_synthesis(
        body.voice_profile_id, owner_id, use_context=str(raw_params.get("use_context", "tts_synthesis"))
    )
    if not body.text or not body.text.strip() or len(body.text) > 2000:
        metrics_registry.record(ok=False, status_code=400)
        raise HTTPException(status_code=400, detail="Input text must be 1..2000 characters.")

    try:
        params = normalize_expressive_params(raw_params)
    except VoiceEngineError as exc:
        err = map_error_to_response(exc, request_id=getattr(request.state, "request_id", None))
        metrics_registry.record(ok=False, status_code=int(err["http_status"]))
        raise HTTPException(status_code=err["http_status"], detail=err["message"])

    def _chunk_gen():
        t0 = time.perf_counter()
        first = True
        for idx, total, chunk_wav, clause in voice_adapter.synthesize_stream(
            body.text, voice_profile, params=params, profile_manager=voice_profile_manager
        ):
            out_bytes, media_type, provenance = _postprocess_wav(chunk_wav, params, body.voice_profile_id)
            if first:
                ttfa = time.perf_counter() - t0
                metrics_registry.record(ok=True, status_code=200, ttfa_s=ttfa)
                first = False
            chunk_b64 = base64.b64encode(out_bytes).decode("ascii")
            chunk_payload = {
                "chunk": idx + 1,
                "total": total,
                "clause": clause,
                "format": params["format"],
                "media_type": media_type,
                "provenance": provenance,
                "wav_base64": chunk_b64,
                "audio_base64": chunk_b64,
            }
            yield (json.dumps(chunk_payload) + "\n").encode("utf-8")

    async def _async_stream():
        async with gpu_inference_lock:
            for item in _chunk_gen():
                yield item

    return StreamingResponse(_async_stream(), media_type="application/x-ndjson")


@app.websocket("/ws/synthesize")
async def ws_synthesize(websocket: WebSocket):
    """WebSocket synthesis streaming clause-by-clause binary audio frames + metadata JSON."""
    await websocket.accept()
    try:
        owner_id = authenticate_websocket(websocket)
        raw = await websocket.receive_text()
        payload = json.loads(raw)
        profile_id = payload["voice_profile_id"]
        text = payload["text"]
        if not text or not str(text).strip() or len(str(text)) > 2000:
            raise HTTPException(status_code=400, detail="Input text must be 1..2000 characters.")
        raw_params = dict(payload.get("params") or {})
        voice_profile = _authorize_profile_for_synthesis(
            profile_id, owner_id=owner_id, use_context=str(raw_params.get("use_context", "tts_synthesis"))
        )
        try:
            params = normalize_expressive_params(raw_params)
        except InvalidInputError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        t0 = time.perf_counter()
        async with gpu_inference_lock:
            for idx, total, chunk_wav, clause in voice_adapter.synthesize_stream(
                text, voice_profile, params=params, profile_manager=voice_profile_manager
            ):
                out_bytes, media_type, provenance = _postprocess_wav(chunk_wav, params, profile_id)
                if idx == 0:
                    ttfa = round(time.perf_counter() - t0, 3)
                    metrics_registry.record(ok=True, status_code=200, ttfa_s=ttfa)
                    await websocket.send_json({"event": "ttfa", "ttfa_s": ttfa, "total_chunks": total})
                await websocket.send_json(
                    {
                        "event": "chunk_meta",
                        "chunk": idx + 1,
                        "total": total,
                        "clause": clause,
                        "format": params["format"],
                        "media_type": media_type,
                        "provenance": provenance,
                    }
                )
                await websocket.send_bytes(out_bytes)
        await websocket.send_json({"event": "done"})
    except WebSocketDisconnect:
        return
    except HTTPException as exc:
        metrics_registry.record(ok=False, status_code=int(exc.status_code))
        await websocket.send_json({"event": "error", "status_code": exc.status_code, "detail": exc.detail})
    except VoiceEngineError as exc:
        err = map_error_to_response(exc)
        metrics_registry.record(ok=False, status_code=int(err["http_status"]))
        await websocket.send_json({"event": "error", "status_code": int(err["http_status"]), "detail": err["message"]})
    except Exception as exc:
        metrics_registry.record(ok=False, status_code=500)
        await websocket.send_json({"event": "error", "detail": str(exc)})
    finally:
        try:
            await websocket.close()
        except Exception:
            pass


@app.get("/languages")
async def get_languages():
    return list_languages()


@app.post("/text/preprocess")
async def text_preprocess(body: TextPreprocessModel):
    processed, segments = preprocess_for_synthesis(
        body.text,
        language=body.language,
        normalize=body.normalize,
        custom_lexicon=body.custom_lexicon,
    )
    return {"processed_text": processed, "segments": segments, "language": body.language}


@app.post("/text/rewrite")
async def text_rewrite(body: TextRewriteModel):
    rewriter = build_text_rewriter()
    try:
        rewritten = rewriter.rewrite(body.text, target_language=body.target_language, register=body.tone_register)
        return {"rewritten_text": rewritten, "register": body.tone_register, "target_language": body.target_language}
    except InvalidInputError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/watermark/verify")
async def verify_watermark_route(file: UploadFile = File(...)):
    wav_bytes = await read_upload_with_limit(file)
    return detect_watermark(wav_bytes)


def _format_agent_prompt(
    user_text: str,
    *,
    system_prompt: Optional[str],
    history: List[Dict[str, str]],
) -> str:
    parts: List[str] = []
    if system_prompt:
        parts.append(f"System instruction: {system_prompt.strip()}")
    if history:
        recent = history[-10:]
        turns = "\n".join(f"{m.get('role', 'user')}: {m.get('content', '')}" for m in recent)
        parts.append(f"Conversation history:\n{turns}")
    parts.append(f"User: {user_text}")
    return "\n\n".join(parts)


@app.post("/agent/chat")
async def agent_chat(request: Request, body: AgentChatModel):
    """End-to-end multi-turn voice agent turn: session history + system_prompt -> cloned speech."""
    owner_id = authenticate_request(request)
    voice_profile = _authorize_profile_for_synthesis(
        body.voice_profile_id, owner_id, use_context="voice_agent"
    )
    if not body.user_text or not body.user_text.strip():
        raise HTTPException(status_code=400, detail="user_text must be non-empty.")

    try:
        raw_params: Dict[str, Any] = {
            "language": body.target_language,
            "normalize_text": True,
            "format": body.format,
            "normalize_loudness": body.normalize_loudness,
            "auto_sentiment": body.auto_sentiment,
        }
        if body.speed_ratio is not None:
            raw_params["speed_ratio"] = body.speed_ratio
        if body.emotion is not None:
            raw_params["emotion"] = body.emotion
        params = normalize_expressive_params(raw_params)
    except InvalidInputError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    t0 = time.perf_counter()
    session_id = (body.session_id or "").strip() or uuid.uuid4().hex
    session_key = (owner_id or "anonymous", session_id)

    with _AGENT_SESSIONS_LOCK:
        session_state = _AGENT_SESSIONS.get(session_key, {"history": [], "system_prompt": None})
        prior_history = list(body.history) if body.history is not None else list(session_state["history"])
        effective_system_prompt = (
            body.system_prompt.strip()
            if body.system_prompt and body.system_prompt.strip()
            else session_state.get("system_prompt")
        )

    rewriter = build_text_rewriter()
    try:
        if hasattr(rewriter, "chat"):
            reply_text = rewriter.chat(
                body.user_text,
                history=prior_history,
                system_prompt=effective_system_prompt,
                target_language=body.target_language,
                register=body.tone_register,
            )
        elif not isinstance(rewriter, RuleBasedTextRewriter) and (effective_system_prompt or prior_history):
            prompt_text = _format_agent_prompt(
                body.user_text,
                system_prompt=effective_system_prompt,
                history=prior_history,
            )
            reply_text = rewriter.rewrite(
                prompt_text, target_language=body.target_language, register=body.tone_register
            )
        else:
            reply_text = rewriter.rewrite(
                body.user_text, target_language=body.target_language, register=body.tone_register
            )
    except InvalidInputError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    updated_history = (
        prior_history
        + [
            {"role": "user", "content": body.user_text},
            {"role": "assistant", "content": reply_text},
        ]
    )[-_MAX_SESSION_MESSAGES:]

    with _AGENT_SESSIONS_LOCK:
        if session_key not in _AGENT_SESSIONS and len(_AGENT_SESSIONS) >= _MAX_AGENT_SESSIONS:
            oldest_key = next(iter(_AGENT_SESSIONS))
            _AGENT_SESSIONS.pop(oldest_key, None)
        _AGENT_SESSIONS[session_key] = {
            "history": updated_history,
            "system_prompt": effective_system_prompt,
        }

    async with gpu_inference_lock:
        wav_bytes = voice_adapter.synthesize_long(
            reply_text, voice_profile, params=params, profile_manager=voice_profile_manager
        )
    out_bytes, media_type, provenance = _postprocess_wav(wav_bytes, params, body.voice_profile_id)
    elapsed = round(time.perf_counter() - t0, 3)
    metrics_registry.record(ok=True, status_code=200, latency_s=elapsed, ttfa_s=elapsed)
    return {
        "session_id": session_id,
        "reply_text": reply_text,
        "latency_s": elapsed,
        "provenance": provenance,
        "audio_base64": base64.b64encode(out_bytes).decode("ascii"),
        "media_type": media_type,
        "system_prompt": effective_system_prompt,
        "history": updated_history,
        "turn_count": len(updated_history) // 2,
    }


@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard_page():
    return DASHBOARD_HTML


@app.get("/manifest.webmanifest")
async def pwa_manifest():
    return PWA_MANIFEST


@app.get("/sw.js")
async def pwa_service_worker():
    return Response(
        content=SERVICE_WORKER_JS,
        media_type="application/javascript",
        headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"},
    )


@app.post("/profiles/consent-challenge")
async def consent_challenge(subject_name: str = Form("speaker")):
    return generate_consent_challenge(subject_name)


@app.post("/profiles/verify-consent")
async def verify_consent_route(
    request: Request,
    file: UploadFile = File(...),
    profile_id: str = Form(...),
    expected_phrase: str = Form(...),
    challenge_id: Optional[str] = Form(None),
    language: str = Form("english"),
):
    """Verify spoken consent challenge phrase + speaker biometric match against enrollment audio."""
    owner_id = authenticate_request(request)
    spoken_wav = await read_upload_with_limit(file)
    if not expected_phrase or not expected_phrase.strip():
        raise HTTPException(status_code=400, detail="expected_phrase must be non-empty.")

    try:
        meta = voice_profile_manager.get_profile(profile_id)
        assert_profile_ownership(meta, owner_id)
        enrollment_wav = voice_profile_manager.load_reference_audio(profile_id)
    except InvalidInputError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except ConsentRevokedError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    raw_emb_fn = getattr(voice_profile_manager, "_embedding_fn", None)
    emb_fn = raw_emb_fn if callable(raw_emb_fn) else None

    try:
        async with gpu_inference_lock:
            passed, details = verify_spoken_consent(
                expected_phrase.strip(),
                spoken_wav,
                enrollment_wav,
                asr_fn=lambda wav: str(transcribe_audio_bytes(wav, language=language).get("text", "")),
                similarity_fn=lambda wav_a, wav_b: compute_speaker_similarity_from_wav(
                    wav_a, wav_b, embedding_fn=emb_fn
                ),
            )
    except InvalidInputError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    return {
        "profile_id": profile_id,
        "challenge_id": challenge_id,
        **details,
        "passed": passed,
    }


@app.post("/asr/transcribe")
async def asr_transcribe(
    request: Request,
    file: UploadFile = File(...),
    language: str = Form("english"),
):
    authenticate_request(request)
    wav_bytes = await read_upload_with_limit(file)
    async with gpu_inference_lock:
        return transcribe_audio_bytes(wav_bytes, language=language)


@app.post("/integrations/alexa")
async def alexa_skill_webhook(payload: Dict[str, Any]):
    req = payload.get("request", {})
    req_type = req.get("type", "LaunchRequest")
    if req_type == "LaunchRequest":
        return build_alexa_response("Welcome to VOXORA. Ask me to speak any Tamil or English phrase.")
    intent = req.get("intent", {})
    slots = intent.get("slots", {})
    phrase = slots.get("phrase", {}).get("value") or "VOXORA voice synthesis is ready."
    audio_url = slots.get("audio_url", {}).get("value")
    return build_alexa_response(phrase, audio_url=audio_url, end_session=False)


@app.post("/voice/twilio/twiml")
async def twilio_twiml_webhook(play_url: Optional[str] = Query(None), text: Optional[str] = Query(None)):
    xml = build_twilio_twiml(play_url=play_url, say_fallback=text)
    return Response(content=xml, media_type="application/xml")


@app.post("/voice/twilio/audio")
async def twilio_8khz_audio(request: Request, body: SynthesizeRequestModel):
    owner_id = authenticate_request(request)
    voice_profile = _authorize_profile_for_synthesis(body.voice_profile_id, owner_id, use_context="tts_synthesis")
    async with gpu_inference_lock:
        wav_bytes = voice_adapter.synthesize_long(
            body.text, voice_profile, params=body.params or {}, profile_manager=voice_profile_manager
        )
    ulaw, mime = export_audio_format(wav_bytes, fmt="ulaw_8k")
    return Response(content=ulaw, media_type=mime)


_LISTENING_LOG = Path("outputs/listening_eval.jsonl")


@app.get("/listening-test", response_class=HTMLResponse)
async def listening_test_page():
    return LISTENING_TEST_HTML


@app.post("/listening-test/submit")
async def submit_listening_rating(body: ListeningSubmissionModel):
    if not (1 <= body.mos <= 5) or not (1 <= body.smos <= 5):
        raise HTTPException(status_code=400, detail="MOS and SMOS scores must be between 1 and 5.")
    _LISTENING_LOG.parent.mkdir(parents=True, exist_ok=True)
    record = body.model_dump()
    with open(_LISTENING_LOG, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    return {"status": "recorded", "entry": record}


@app.get("/listening-test/export")
async def export_listening_ratings():
    buf = io.StringIO()
    writer = csv.DictWriter(
        buf, fieldnames=["listener_id", "sample_id", "native_tamil", "mos", "smos", "ab_preference", "notes"]
    )
    writer.writeheader()
    if _LISTENING_LOG.is_file():
        for line in _LISTENING_LOG.read_text(encoding="utf-8").splitlines():
            if line.strip():
                writer.writerow(json.loads(line))
    return PlainTextResponse(buf.getvalue(), media_type="text/csv")


@app.get("/metrics")
async def metrics(request: Request):
    authenticate_request(request)
    return metrics_registry.snapshot(prompt_cache_size=len(voice_adapter._prompt_cache))


@app.get("/ready")
async def ready():
    try:
        SecureStorage.load_master_key()
        master_key_ok = True
    except ProfileEncryptionError:
        master_key_ok = False

    status_code, payload = build_readiness_status(
        storage_dir=voice_profile_manager.storage_dir,
        model_loaded=voice_adapter.model is not None,
        gpu_available=bool(torch.cuda.is_available()),
        master_key_configured=master_key_ok,
        auth_configured=bool(parse_api_keys_env()),
        is_production=is_production_env(),
    )
    return JSONResponse(status_code=status_code, content=payload)


@app.get("/health")
async def health():
    return HealthCheckResponse().to_dict()
