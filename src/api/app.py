import asyncio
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

import anyio
import numpy as np
from fastapi import (
    FastAPI,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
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
    MalformedProxyHeaderError,
    PWA_MANIFEST,
    SERVICE_WORKER_JS,
    build_alexa_response,
    build_twilio_twiml,
    compute_speaker_similarity_from_wav,
    reconstruct_external_url,
    transcribe_audio_bytes,
    verify_alexa_request,
    verify_twilio_signature,
)
from api.security import (
    DynamicCORSMiddleware,
    MaxBodySizeMiddleware,
    SingleWorkerFileLock,
    apply_security_headers,
    assert_profile_ownership,
    authenticate_request,
    authenticate_websocket_upgrade,
    check_consent_scope,
    enforce_rate_limit,
    get_max_upload_bytes,
    gpu_coordinator,
    is_auth_enabled,
    is_production_env,
    log_structured_request,
    metrics_registry,
    parse_api_keys_env,
    read_upload_with_limit,
    sanitize_request_id,
    validate_production_config,
    ws_ticket_store,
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
from engine.language import RuleBasedTextRewriter, build_text_rewriter, get_language_info, list_languages, preprocess_for_synthesis
from engine.profile.consent_verify import ConsentChallengeStore, verify_spoken_consent
from engine.profile.manager import VoiceProfileManager
from engine.profile.storage import SecureStorage
from engine.provider.omnivoice import (
    OmniVoiceAdapter,
    has_local_omnivoice_weights,
    resolve_omnivoice_model_path,
)


def _resolve_storage_dir() -> str:
    return os.getenv("VOXORA_STORAGE_DIR", "").strip() or "storage/profiles"


voice_adapter = OmniVoiceAdapter()
voice_profile_manager = VoiceProfileManager(
    storage_dir=_resolve_storage_dir(),
    on_revoke=voice_adapter.invalidate_prompt,
)
consent_challenge_store = ConsentChallengeStore()

_AGENT_SESSIONS_LOCK = threading.Lock()
_AGENT_SESSIONS: Dict[Tuple[str, str], Dict[str, Any]] = {}
_MAX_AGENT_SESSIONS = 200
_MAX_SESSION_MESSAGES = 40
_DEFAULT_MAX_BATCH_ITEMS = 50
_MAX_TEXT_TOOL_CHARS = 4000

_LISTENING_LOG = Path("outputs/listening_eval.jsonl")
_LISTENING_LOG_LOCK = threading.Lock()
_DEFAULT_MAX_LISTENING_LOG_BYTES = 2 * 1024 * 1024


@asynccontextmanager
async def lifespan(_app: FastAPI):
    validate_production_config()
    worker_lock: Optional[SingleWorkerFileLock] = None
    if is_production_env():
        lock_dir = os.getenv("VOXORA_STORAGE_DIR", "").strip() or getattr(voice_profile_manager, "storage_dir", None)
        worker_lock = SingleWorkerFileLock(lock_dir)
        worker_lock.acquire()
    try:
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
    finally:
        if worker_lock is not None:
            worker_lock.release()


app = FastAPI(title="VOXORA Voice Engine API", version="0.2.1", lifespan=lifespan)


@app.middleware("http")
async def security_and_tracing_middleware(request: Request, call_next):
    request_id = sanitize_request_id(request.headers.get("x-request-id"))
    request.state.request_id = request_id
    t0 = time.perf_counter()
    client_host = request.client.host if request.client else "anonymous"
    has_auth = bool(request.headers.get("x-api-key") or request.headers.get("authorization"))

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


app.add_middleware(MaxBodySizeMiddleware)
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


class WsTicketRequestModel(BaseModel):
    operation: str = "/ws/synthesize"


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
        meta = await anyio.to_thread.run_sync(
            lambda: voice_profile_manager.register_profile(
                audio_bytes_or_path=audio_bytes,
                name=name,
                consent=consent,
                profile_id=profile_id,
                metadata=extra_meta,
                owner_id=owner_id,
            )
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
    if (is_auth_enabled() or is_production_env()) and owner_id is None:
        raise HTTPException(status_code=401, detail="Authentication required.")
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

    def _revoke_sync() -> Dict[str, Any]:
        consent_challenge_store.invalidate_profile(profile_id)
        voice_adapter.invalidate_prompt(profile_id)
        voice_profile_manager.revoke_consent(profile_id)
        return voice_profile_manager.get_profile(profile_id)

    return await anyio.to_thread.run_sync(_revoke_sync)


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

    def _delete_sync() -> Dict[str, Any]:
        consent_challenge_store.invalidate_profile(profile_id)
        voice_adapter.invalidate_prompt(profile_id)
        deleted = voice_profile_manager.delete_profile(profile_id)
        updated = voice_profile_manager.get_profile(profile_id)
        receipt = voice_profile_manager.build_deletion_receipt(profile_id, deleted)
        return {
            "profile_id": profile_id,
            "status": updated["status"],
            "deleted_artifacts": deleted,
            "pending_deletion": updated["pending_deletion"],
            "deletion_receipt": receipt,
        }

    return await anyio.to_thread.run_sync(_delete_sync)


def _authorize_profile_for_synthesis(
    profile_id: str,
    owner_id: Optional[str],
    use_context: str = "tts_synthesis",
    *,
    enforce_ownership: bool = True,
) -> Dict[str, Any]:
    try:
        voice_profile = voice_profile_manager.get_profile(profile_id)
        if enforce_ownership:
            assert_profile_ownership(voice_profile, owner_id)
        if not voice_profile_manager.is_authorized(voice_profile):
            raise ConsentRevokedError(f"Consent revoked for profile {profile_id}")
        try:
            consent = voice_profile_manager.get_consent(profile_id)
        except ValueError:
            consent = None
        if isinstance(consent, dict):
            if consent.get("revoked_at") is not None:
                raise ConsentRevokedError(f"Consent revoked for profile {profile_id}")
            if use_context:
                check_consent_scope(consent, use_context=use_context)
        if not voice_profile_manager.is_third_party_consent_satisfied(voice_profile):
            raise ConsentError(
                "Third-party voice profile requires completed spoken consent verification before synthesis."
            )
        return voice_profile
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except (ConsentRevokedError, ConsentError) as e:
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

    cancel_event = threading.Event()

    def _run_sync() -> Tuple[Optional[Dict[str, Any]], Optional[bytes]]:
        live_profile = _authorize_profile_for_synthesis(body.voice_profile_id, owner_id, use_context=use_context)
        synthesize_request = SynthesizeRequest(
            text=body.text,
            voice_profile=live_profile,
            params=body.params,
            adapter=voice_adapter,
            profile_manager=voice_profile_manager,
        )
        return synthesize_request.execute()

    try:
        error_response, audio_bytes = await gpu_coordinator.run(_run_sync, cancel_event=cancel_event)
    except asyncio.CancelledError:
        cancel_event.set()
        raise
    except VoiceEngineError as exc:
        err = map_error_to_response(exc, request_id=getattr(request.state, "request_id", None))
        metrics_registry.record(ok=False, status_code=int(err["http_status"]))
        raise HTTPException(status_code=err["http_status"], detail=err["message"])
    except HTTPException as exc:
        metrics_registry.record(ok=False, status_code=exc.status_code)
        raise

    if error_response or audio_bytes is None:
        code = int((error_response or {}).get("http_status", 500))
        msg = (error_response or {}).get("message", "Inference failed.")
        metrics_registry.record(ok=False, status_code=code)
        raise HTTPException(status_code=code, detail=msg)

    try:
        out_bytes, media_type, provenance = _postprocess_wav(audio_bytes, params, body.voice_profile_id)
    except InvalidInputError as exc:
        metrics_registry.record(ok=False, status_code=400)
        raise HTTPException(status_code=400, detail=str(exc))

    elapsed = time.perf_counter() - t0
    dur = _wav_duration(audio_bytes)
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
    use_context = str(raw_params.get("use_context", "tts_synthesis"))
    _authorize_profile_for_synthesis(body.voice_profile_id, owner_id, use_context=use_context)

    try:
        params = normalize_expressive_params(raw_params)
    except VoiceEngineError as exc:
        err = map_error_to_response(exc, request_id=getattr(request.state, "request_id", None))
        metrics_registry.record(ok=False, status_code=int(err["http_status"]))
        raise HTTPException(status_code=err["http_status"], detail=err["message"])

    cancel_event = threading.Event()

    def _run_long_sync() -> Tuple[bytes, str, Optional[Dict[str, Any]]]:
        live_profile = _authorize_profile_for_synthesis(body.voice_profile_id, owner_id, use_context=use_context)
        audio_bytes = voice_adapter.synthesize_long(
            body.text, live_profile, params=params, profile_manager=voice_profile_manager
        )
        return _postprocess_wav(audio_bytes, params, body.voice_profile_id)

    try:
        out_bytes, media_type, provenance = await gpu_coordinator.run(_run_long_sync, cancel_event=cancel_event)
    except asyncio.CancelledError:
        cancel_event.set()
        raise
    except VoiceEngineError as exc:
        err = map_error_to_response(exc, request_id=getattr(request.state, "request_id", None))
        metrics_registry.record(ok=False, status_code=int(err["http_status"]))
        raise HTTPException(status_code=err["http_status"], detail=err["message"])
    except HTTPException as exc:
        metrics_registry.record(ok=False, status_code=exc.status_code)
        raise

    elapsed = time.perf_counter() - t0
    metrics_registry.record(ok=True, status_code=200, latency_s=elapsed, ttfa_s=elapsed)
    headers = {"X-Voxora-Provenance": json.dumps(provenance)} if provenance else {}
    return Response(content=out_bytes, media_type=media_type, headers=headers)


@app.post("/synthesize/zero-shot")
async def synthesize_zero_shot(
    request: Request,
    file: UploadFile = File(...),
    text: str = Form(...),
    language: str = Form("en"),
    normalize_text: bool = Form(True),
    speed_ratio: Optional[float] = Form(None),
    expressive_emotion: Optional[str] = Form(None),
    normalize_loudness: bool = Form(False),
    watermark: bool = Form(True),
    reference_text: Optional[str] = Form(None),
    subject_type: str = Form("self"),
    consent_confirmed: bool = Form(False),
    statement_version: str = Form("ws13.2-self-zero-shot-v1"),
    scope: str = Form("tts_synthesis"),
):
    """Authenticated zero-shot synthesis from uploaded self-consented reference WAV."""
    owner_id = authenticate_request(request)
    t0 = time.perf_counter()

    if not consent_confirmed:
        metrics_registry.record(ok=False, status_code=403)
        raise HTTPException(
            status_code=403,
            detail="Explicit voice-owner consent confirmation is required prior to zero-shot synthesis.",
        )

    clean_subject = (subject_type or "").strip().lower()
    if clean_subject != "self":
        metrics_registry.record(ok=False, status_code=403)
        raise HTTPException(
            status_code=403,
            detail=(
                "Stateless zero-shot synthesis only permits self-owned voice recordings; "
                "third-party voices require persistent enrollment and spoken consent verification."
            ),
        )

    if not statement_version or not statement_version.strip() or len(statement_version.strip()) > 128:
        metrics_registry.record(ok=False, status_code=400)
        raise HTTPException(status_code=400, detail="statement_version must be 1..128 characters.")

    try:
        scope_list = _parse_scope(scope)
        check_consent_scope({"scope": scope_list}, use_context="tts_synthesis")
    except HTTPException as exc:
        metrics_registry.record(ok=False, status_code=exc.status_code)
        raise
    except (InvalidInputError, json.JSONDecodeError) as exc:
        metrics_registry.record(ok=False, status_code=400)
        raise HTTPException(status_code=400, detail=str(exc))

    clean_text = text or ""
    if not clean_text.strip() or len(clean_text) > 2000:
        metrics_registry.record(ok=False, status_code=400)
        raise HTTPException(status_code=400, detail="Input text must be 1..2000 characters.")

    clean_ref_text: Optional[str] = None
    if reference_text is not None and reference_text.strip():
        clean_ref_text = reference_text.strip()
        if len(clean_ref_text) > 2000:
            metrics_registry.record(ok=False, status_code=400)
            raise HTTPException(status_code=400, detail="reference_text must be <= 2000 characters.")

    lang_info = get_language_info(language)
    if lang_info.get("tier") == "unsupported":
        metrics_registry.record(ok=False, status_code=400)
        raise HTTPException(status_code=400, detail=f"Unsupported language '{language}'.")

    raw_params: Dict[str, Any] = {
        "language": lang_info["code"],
        "normalize_text": bool(normalize_text),
        "normalize_loudness": bool(normalize_loudness),
        "watermark": bool(watermark),
        "format": "wav",
    }
    if speed_ratio is not None:
        raw_params["speed_ratio"] = speed_ratio
    clean_emo = (expressive_emotion or "").strip().lower()
    if clean_emo and clean_emo != "normal":
        raw_params["expressive_emotion"] = clean_emo

    try:
        params = normalize_expressive_params(raw_params)
    except VoiceEngineError as exc:
        err = map_error_to_response(exc, request_id=getattr(request.state, "request_id", None))
        metrics_registry.record(ok=False, status_code=int(err["http_status"]))
        raise HTTPException(status_code=err["http_status"], detail=err["message"])

    audio_bytes = await read_upload_with_limit(file)
    try:
        _canonical_wav, mono, sample_rate, _duration_s, _qc = await anyio.to_thread.run_sync(
            lambda: VoiceProfileManager._load_and_validate_audio(audio_bytes)
        )
    except InvalidInputError as exc:
        metrics_registry.record(ok=False, status_code=400)
        raise HTTPException(status_code=400, detail=str(exc))

    ref_tensor = torch.from_numpy(np.ascontiguousarray(mono)).unsqueeze(0)
    synth_profile: Dict[str, Any] = {
        "owner_id": owner_id,
        "status": "active",
        "consent_status": "active",
        "subject_type": "self",
        "third_party": False,
        "language": lang_info["code"],
        "reference_audio": (ref_tensor, int(sample_rate)),
        "reference_text": clean_ref_text,
    }

    cancel_event = threading.Event()

    def _run_zero_shot_sync() -> Tuple[bytes, str, Optional[Dict[str, Any]]]:
        wav_bytes = voice_adapter.synthesize_long(
            clean_text,
            synth_profile,
            params=params,
            profile_manager=None,
        )
        return _postprocess_wav(wav_bytes, params, "zero_shot_self")

    try:
        out_bytes, media_type, provenance = await gpu_coordinator.run(
            _run_zero_shot_sync,
            cancel_event=cancel_event,
        )
    except asyncio.CancelledError:
        cancel_event.set()
        raise
    except VoiceEngineError as exc:
        err = map_error_to_response(exc, request_id=getattr(request.state, "request_id", None))
        metrics_registry.record(ok=False, status_code=int(err["http_status"]))
        raise HTTPException(status_code=err["http_status"], detail=err["message"])
    except HTTPException as exc:
        metrics_registry.record(ok=False, status_code=exc.status_code)
        raise
    except Exception as exc:
        metrics_registry.record(ok=False, status_code=500)
        msg = "CUDA out of memory" if "CUDA out of memory" in str(exc) else f"Synthesis failed: {exc}"
        raise HTTPException(status_code=500, detail=msg)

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
    use_context = str(base_params.get("use_context", "tts_synthesis"))
    _authorize_profile_for_synthesis(body.voice_profile_id, owner_id, use_context=use_context)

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

    cancel_event = threading.Event()

    def _run_batch_sync() -> Tuple[List[Dict[str, Any]], float, str]:
        results: List[Dict[str, Any]] = []
        total_duration_s = 0.0
        batch_media_type = "audio/wav"
        for idx, item_id, text, item_params in prepared_items:
            if cancel_event.is_set():
                raise InvalidInputError("Batch synthesis cancelled.")
            live_profile = _authorize_profile_for_synthesis(
                body.voice_profile_id, owner_id, use_context=str(item_params.get("use_context", use_context))
            )
            wav_bytes = voice_adapter.synthesize_long(
                text, live_profile, params=item_params, profile_manager=voice_profile_manager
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
        return results, total_duration_s, batch_media_type

    try:
        results, total_duration_s, batch_media_type = await gpu_coordinator.run(
            _run_batch_sync, cancel_event=cancel_event
        )
    except asyncio.CancelledError:
        cancel_event.set()
        raise
    except VoiceEngineError as exc:
        err = map_error_to_response(exc, request_id=getattr(request.state, "request_id", None))
        metrics_registry.record(ok=False, status_code=int(err["http_status"]))
        raise HTTPException(status_code=err["http_status"], detail=err["message"])
    except HTTPException as exc:
        metrics_registry.record(ok=False, status_code=exc.status_code)
        raise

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


def _launch_stream_worker(
    *,
    text: str,
    profile_id: str,
    owner_id: Optional[str],
    use_context: str,
    params: Dict[str, Any],
    cancel_event: threading.Event,
    loop: asyncio.AbstractEventLoop,
    queue: "asyncio.Queue[Tuple[str, Any]]",
) -> "asyncio.Task[None]":
    """Execute synthesize_stream in an AnyIO worker thread under bounded GPU slot without blocking event loop."""

    def _emit(kind: str, payload: Any) -> None:
        try:
            loop.call_soon_threadsafe(queue.put_nowait, (kind, payload))
        except RuntimeError:
            pass

    def _worker() -> None:
        stream_params = dict(params)
        stream_params["_cancel_event"] = cancel_event
        try:
            with gpu_coordinator.slot(cancel_event=cancel_event):
                live_profile = _authorize_profile_for_synthesis(
                    profile_id, owner_id, use_context=use_context
                )
                for idx, total, chunk_wav, clause in voice_adapter.synthesize_stream(
                    text, live_profile, params=stream_params, profile_manager=voice_profile_manager
                ):
                    if cancel_event.is_set():
                        break
                    # Re-check authorization before post-processing/emitting chunk
                    _authorize_profile_for_synthesis(profile_id, owner_id, use_context=use_context)
                    out_bytes, media_type, provenance = _postprocess_wav(chunk_wav, params, profile_id)
                    _emit("chunk", (idx, total, out_bytes, media_type, provenance, clause))
        except Exception as exc:
            _emit("error", exc)
        finally:
            _emit("done", None)

    return asyncio.create_task(anyio.to_thread.run_sync(_worker))


@app.post("/synthesize/stream")
async def synthesize_stream(request: Request, body: SynthesizeRequestModel):
    """HTTP chunked streaming (yields sentence/clause audio blobs progressively with expressive & format controls)."""
    owner_id = authenticate_request(request)
    raw_params = dict(body.params or {})
    use_context = str(raw_params.get("use_context", "tts_synthesis"))
    _authorize_profile_for_synthesis(body.voice_profile_id, owner_id, use_context=use_context)
    if not body.text or not body.text.strip() or len(body.text) > 2000:
        metrics_registry.record(ok=False, status_code=400)
        raise HTTPException(status_code=400, detail="Input text must be 1..2000 characters.")

    try:
        params = normalize_expressive_params(raw_params)
    except VoiceEngineError as exc:
        err = map_error_to_response(exc, request_id=getattr(request.state, "request_id", None))
        metrics_registry.record(ok=False, status_code=int(err["http_status"]))
        raise HTTPException(status_code=err["http_status"], detail=err["message"])

    async def _async_stream():
        t0 = time.perf_counter()
        first = True
        cancel_event = threading.Event()
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[Tuple[str, Any]] = asyncio.Queue()
        worker_task = _launch_stream_worker(
            text=body.text,
            profile_id=body.voice_profile_id,
            owner_id=owner_id,
            use_context=use_context,
            params=params,
            cancel_event=cancel_event,
            loop=loop,
            queue=queue,
        )
        try:
            while True:
                kind, payload = await queue.get()
                if kind == "done":
                    break
                if kind == "error":
                    exc = payload
                    if isinstance(exc, HTTPException):
                        metrics_registry.record(ok=False, status_code=exc.status_code)
                        raise exc
                    if isinstance(exc, VoiceEngineError):
                        err = map_error_to_response(exc)
                        metrics_registry.record(ok=False, status_code=int(err["http_status"]))
                        raise HTTPException(status_code=int(err["http_status"]), detail=err["message"])
                    metrics_registry.record(ok=False, status_code=500)
                    raise HTTPException(status_code=500, detail=str(exc))

                idx, total, out_bytes, media_type, provenance, clause = payload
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
        finally:
            cancel_event.set()
            gpu_coordinator.notify_waiters()
            try:
                await worker_task
            except Exception:
                pass

    return StreamingResponse(_async_stream(), media_type="application/x-ndjson")


@app.post("/ws/ticket")
async def issue_ws_ticket(request: Request, body: Optional[WsTicketRequestModel] = None):
    """Issue a short-lived, single-use WebSocket authentication ticket bound to caller and operation."""
    owner_id = authenticate_request(request)
    op = (body.operation if body else "/ws/synthesize").strip() or "/ws/synthesize"
    if op != "/ws/synthesize":
        raise HTTPException(status_code=400, detail=f"Unsupported WebSocket operation: {op}")
    return ws_ticket_store.issue_ticket(owner_id=owner_id, operation=op)


@app.websocket("/ws/synthesize")
async def ws_synthesize(websocket: WebSocket):
    """WebSocket synthesis authenticating BEFORE accept() via short-lived single-use ticket or headers."""
    allowed, owner_id, close_code, reason = authenticate_websocket_upgrade(
        websocket, expected_operation="/ws/synthesize"
    )
    if not allowed:
        status_num = 403 if close_code == 4403 else (429 if close_code == 4429 else 401)
        metrics_registry.record(ok=False, status_code=status_num)
        try:
            await websocket.close(code=close_code, reason=reason[:120])
        except Exception:
            pass
        return

    await websocket.accept()
    cancel_event = threading.Event()
    worker_task: Optional["asyncio.Task[None]"] = None
    try:
        raw = await websocket.receive_text()
        payload = json.loads(raw)
        profile_id = payload["voice_profile_id"]
        text = payload["text"]
        if not text or not str(text).strip() or len(str(text)) > 2000:
            raise HTTPException(status_code=400, detail="Input text must be 1..2000 characters.")
        raw_params = dict(payload.get("params") or {})
        use_context = str(raw_params.get("use_context", "tts_synthesis"))
        _authorize_profile_for_synthesis(profile_id, owner_id=owner_id, use_context=use_context)
        try:
            params = normalize_expressive_params(raw_params)
        except InvalidInputError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        t0 = time.perf_counter()
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[Tuple[str, Any]] = asyncio.Queue()
        worker_task = _launch_stream_worker(
            text=text,
            profile_id=profile_id,
            owner_id=owner_id,
            use_context=use_context,
            params=params,
            cancel_event=cancel_event,
            loop=loop,
            queue=queue,
        )

        while True:
            kind, item = await queue.get()
            if kind == "done":
                break
            if kind == "error":
                raise item
            idx, total, out_bytes, media_type, provenance, clause = item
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
        cancel_event.set()
        return
    except HTTPException as exc:
        metrics_registry.record(ok=False, status_code=int(exc.status_code))
        try:
            await websocket.send_json({"event": "error", "status_code": exc.status_code, "detail": exc.detail})
        except Exception:
            pass
    except VoiceEngineError as exc:
        err = map_error_to_response(exc)
        metrics_registry.record(ok=False, status_code=int(err["http_status"]))
        try:
            await websocket.send_json({"event": "error", "status_code": int(err["http_status"]), "detail": err["message"]})
        except Exception:
            pass
    except Exception as exc:
        metrics_registry.record(ok=False, status_code=500)
        try:
            await websocket.send_json({"event": "error", "detail": str(exc)})
        except Exception:
            pass
    finally:
        cancel_event.set()
        gpu_coordinator.notify_waiters()
        if worker_task is not None:
            try:
                await worker_task
            except Exception:
                pass
        try:
            await websocket.close()
        except Exception:
            pass


@app.get("/languages")
async def get_languages():
    return list_languages()


@app.post("/text/preprocess")
async def text_preprocess(request: Request, body: TextPreprocessModel):
    authenticate_request(request)
    if not body.text or not body.text.strip() or len(body.text) > _MAX_TEXT_TOOL_CHARS:
        raise HTTPException(status_code=400, detail=f"Text must be 1..{_MAX_TEXT_TOOL_CHARS} characters.")
    processed, segments = preprocess_for_synthesis(
        body.text,
        language=body.language,
        normalize=body.normalize,
        custom_lexicon=body.custom_lexicon,
    )
    return {"processed_text": processed, "segments": segments, "language": body.language}


@app.post("/text/rewrite")
async def text_rewrite(request: Request, body: TextRewriteModel):
    authenticate_request(request)
    if not body.text or not body.text.strip() or len(body.text) > _MAX_TEXT_TOOL_CHARS:
        raise HTTPException(status_code=400, detail=f"Text must be 1..{_MAX_TEXT_TOOL_CHARS} characters.")
    rewriter = build_text_rewriter()
    try:
        rewritten = await anyio.to_thread.run_sync(
            lambda: rewriter.rewrite(body.text, target_language=body.target_language, register=body.tone_register)
        )
        return {"rewritten_text": rewritten, "register": body.tone_register, "target_language": body.target_language}
    except InvalidInputError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/watermark/verify")
async def verify_watermark_route(request: Request, file: UploadFile = File(...)):
    authenticate_request(request)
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
    """End-to-end multi-turn voice agent turn: off-loop LLM + bounded GPU speech generation."""
    owner_id = authenticate_request(request)
    _authorize_profile_for_synthesis(body.voice_profile_id, owner_id, use_context="voice_agent")
    if not body.user_text or not body.user_text.strip() or len(body.user_text) > _MAX_TEXT_TOOL_CHARS:
        raise HTTPException(status_code=400, detail=f"user_text must be 1..{_MAX_TEXT_TOOL_CHARS} characters.")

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

    def _run_llm_sync() -> str:
        if hasattr(rewriter, "chat"):
            return rewriter.chat(
                body.user_text,
                history=prior_history,
                system_prompt=effective_system_prompt,
                target_language=body.target_language,
                register=body.tone_register,
            )
        if not isinstance(rewriter, RuleBasedTextRewriter) and (effective_system_prompt or prior_history):
            prompt_text = _format_agent_prompt(
                body.user_text,
                system_prompt=effective_system_prompt,
                history=prior_history,
            )
            return rewriter.rewrite(
                prompt_text, target_language=body.target_language, register=body.tone_register
            )
        return rewriter.rewrite(
            body.user_text, target_language=body.target_language, register=body.tone_register
        )

    try:
        reply_text = await anyio.to_thread.run_sync(_run_llm_sync)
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

    cancel_event = threading.Event()

    def _run_tts_sync() -> Tuple[bytes, str, Optional[Dict[str, Any]]]:
        live_profile = _authorize_profile_for_synthesis(body.voice_profile_id, owner_id, use_context="voice_agent")
        wav_bytes = voice_adapter.synthesize_long(
            reply_text, live_profile, params=params, profile_manager=voice_profile_manager
        )
        return _postprocess_wav(wav_bytes, params, body.voice_profile_id)

    try:
        out_bytes, media_type, provenance = await gpu_coordinator.run(_run_tts_sync, cancel_event=cancel_event)
    except asyncio.CancelledError:
        cancel_event.set()
        raise
    except VoiceEngineError as exc:
        err = map_error_to_response(exc, request_id=getattr(request.state, "request_id", None))
        metrics_registry.record(ok=False, status_code=int(err["http_status"]))
        raise HTTPException(status_code=err["http_status"], detail=err["message"])
    except HTTPException as exc:
        metrics_registry.record(ok=False, status_code=exc.status_code)
        raise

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
async def consent_challenge(
    request: Request,
    subject_name: str = Form("speaker"),
    profile_id: Optional[str] = Form(None),
):
    """Issue a server-bound, short-lived, single-use spoken consent challenge."""
    owner_id = authenticate_request(request)
    if (is_auth_enabled() or is_production_env()) and not profile_id:
        raise HTTPException(status_code=400, detail="profile_id is required to issue a consent challenge.")
    if profile_id is not None:
        try:
            meta = voice_profile_manager.get_profile(profile_id)
            assert_profile_ownership(meta, owner_id)
            if not voice_profile_manager.is_authorized(meta):
                raise ConsentRevokedError(f"Consent revoked for profile {profile_id}")
        except InvalidInputError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except ConsentRevokedError as exc:
            raise HTTPException(status_code=403, detail=str(exc))

    return consent_challenge_store.issue_challenge(
        profile_id=profile_id,
        owner_id=owner_id,
        subject_name=subject_name,
    )


@app.post("/profiles/verify-consent")
async def verify_consent_route(
    request: Request,
    file: UploadFile = File(...),
    profile_id: str = Form(...),
    challenge_id: str = Form(...),
    expected_phrase: Optional[str] = Form(None),
    language: str = Form("english"),
):
    """Verify spoken consent against a single-use server-issued challenge and record verification."""
    owner_id = authenticate_request(request)
    spoken_wav = await read_upload_with_limit(file)

    try:
        meta = voice_profile_manager.get_profile(profile_id)
        assert_profile_ownership(meta, owner_id)
        if not voice_profile_manager.is_authorized(meta):
            raise ConsentRevokedError(f"Consent revoked for profile {profile_id}")
        challenge_rec = consent_challenge_store.claim_challenge(
            challenge_id=challenge_id,
            profile_id=profile_id,
            owner_id=owner_id,
            expected_phrase=expected_phrase,
        )
        enrollment_wav = voice_profile_manager.load_reference_audio(profile_id)
    except InvalidInputError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except ConsentRevokedError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except ConsentError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    replay_err = consent_challenge_store.check_and_record_audio_hash(profile_id, spoken_wav, enrollment_wav)
    if replay_err is not None:
        return {
            "profile_id": profile_id,
            "challenge_id": challenge_id,
            "passed": False,
            "transcript": "",
            "cer": 1.0,
            "wer": 1.0,
            "speaker_similarity": 0.0,
            "threshold": 0.3832,
            "reasons": [replay_err],
        }

    raw_emb_fn = getattr(voice_profile_manager, "_embedding_fn", None)
    emb_fn = raw_emb_fn if callable(raw_emb_fn) else None
    cancel_event = threading.Event()

    def _run_verify_sync() -> Tuple[bool, Dict[str, Any]]:
        live_enroll = voice_profile_manager.load_reference_audio(profile_id)
        return verify_spoken_consent(
            challenge_rec.phrase,
            spoken_wav,
            live_enroll,
            asr_fn=lambda wav: str(transcribe_audio_bytes(wav, language=language).get("text", "")),
            similarity_fn=lambda wav_a, wav_b: compute_speaker_similarity_from_wav(
                wav_a, wav_b, embedding_fn=emb_fn
            ),
            reject_exact_replay=True,
        )

    try:
        passed, details = await gpu_coordinator.run(_run_verify_sync, cancel_event=cancel_event)
    except asyncio.CancelledError:
        cancel_event.set()
        raise
    except ConsentRevokedError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except VoiceEngineError as exc:
        err = map_error_to_response(exc, request_id=getattr(request.state, "request_id", None))
        raise HTTPException(status_code=int(err["http_status"]), detail=err["message"])

    if passed:
        voice_profile_manager.record_spoken_consent_verification(
            profile_id,
            challenge_id=challenge_id,
            speaker_similarity=float(details["speaker_similarity"]),
            cer=float(details["cer"]),
        )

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
    cancel_event = threading.Event()
    try:
        return await gpu_coordinator.run(
            lambda: transcribe_audio_bytes(wav_bytes, language=language),
            cancel_event=cancel_event,
        )
    except asyncio.CancelledError:
        cancel_event.set()
        raise
    except VoiceEngineError as exc:
        err = map_error_to_response(exc, request_id=getattr(request.state, "request_id", None))
        raise HTTPException(status_code=int(err["http_status"]), detail=err["message"])


@app.post("/integrations/alexa")
async def alexa_skill_webhook(request: Request):
    enforce_rate_limit(request, bucket="alexa")
    raw_body = await request.body()
    try:
        payload = json.loads(raw_body.decode("utf-8")) if raw_body else {}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid Alexa JSON payload: {exc}")

    skill_id = os.getenv("VOXORA_ALEXA_SKILL_ID", "").strip() or None
    strict_alexa = bool(
        skill_id
        or os.getenv("VOXORA_ALEXA_VERIFY", "").strip() == "1"
        or os.getenv("VOXORA_ALEXA_CERT_PEM", "").strip()
        or is_production_env()
        or is_auth_enabled()
    )
    if strict_alexa:
        ok, reason = await anyio.to_thread.run_sync(
            lambda: verify_alexa_request(
                raw_body=raw_body,
                payload=payload if isinstance(payload, dict) else {},
                headers=request.headers,
                expected_skill_id=skill_id,
            )
        )
        if not ok:
            raise HTTPException(status_code=403, detail=reason)

    req = (payload.get("request") if isinstance(payload, dict) else None) or {}
    req_type = req.get("type", "LaunchRequest")
    if req_type == "LaunchRequest":
        return build_alexa_response("Welcome to VOXORA. Ask me to speak any Tamil or English phrase.")
    intent = req.get("intent", {})
    slots = intent.get("slots", {})
    phrase = slots.get("phrase", {}).get("value") or "VOXORA voice synthesis is ready."
    audio_url = slots.get("audio_url", {}).get("value")
    return build_alexa_response(phrase, audio_url=audio_url, end_session=False)


async def _enforce_twilio_webhook_auth(request: Request, raw_body: bytes) -> None:
    enforce_rate_limit(request, bucket="twilio")
    token = os.getenv("VOXORA_TWILIO_AUTH_TOKEN", "").strip()
    if token:
        ctype = (request.headers.get("content-type") or "").lower()
        form_params: List[Tuple[str, str]] = []
        if "application/x-www-form-urlencoded" in ctype and raw_body:
            from urllib.parse import parse_qsl

            form_params = parse_qsl(raw_body.decode("utf-8", errors="ignore"), keep_blank_values=True)
        try:
            external_url = reconstruct_external_url(request)
        except MalformedProxyHeaderError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        ok, reason = verify_twilio_signature(
            auth_token=token,
            url=external_url,
            provided_signature=request.headers.get("x-twilio-signature"),
            form_params=form_params,
            raw_body=raw_body if raw_body else None,
            body_sha256_param=request.query_params.get("bodySHA256"),
        )
        if not ok:
            raise HTTPException(status_code=403, detail=reason)
        return

    if is_production_env() or is_auth_enabled() or os.getenv("VOXORA_TWILIO_VERIFY", "").strip() == "1":
        raise HTTPException(
            status_code=401,
            detail="Twilio webhook signature verification required (VOXORA_TWILIO_AUTH_TOKEN is not configured).",
        )


@app.post("/voice/twilio/twiml")
async def twilio_twiml_webhook(
    request: Request,
    play_url: Optional[str] = Query(None),
    text: Optional[str] = Query(None),
):
    raw_body = await request.body()
    await _enforce_twilio_webhook_auth(request, raw_body)
    xml = build_twilio_twiml(play_url=play_url, say_fallback=text)
    return Response(content=xml, media_type="application/xml")


@app.post("/voice/twilio/audio")
async def twilio_8khz_audio(request: Request, body: SynthesizeRequestModel):
    raw_body = await request.body()
    await _enforce_twilio_webhook_auth(request, raw_body)
    has_key_header = bool(request.headers.get("x-api-key") or request.headers.get("authorization"))
    if has_key_header:
        owner_id = authenticate_request(request)
    else:
        owner_id = os.getenv("VOXORA_TWILIO_OWNER_ID", "").strip() or None
    # Ownership & quarantined unowned-legacy profile protection apply consistently across API and webhooks
    _authorize_profile_for_synthesis(
        body.voice_profile_id, owner_id, use_context="tts_synthesis", enforce_ownership=True
    )

    cancel_event = threading.Event()

    def _run_twilio_sync() -> bytes:
        live_profile = _authorize_profile_for_synthesis(
            body.voice_profile_id,
            owner_id,
            use_context="tts_synthesis",
            enforce_ownership=True,
        )
        wav_bytes = voice_adapter.synthesize_long(
            body.text, live_profile, params=body.params or {}, profile_manager=voice_profile_manager
        )
        ulaw, _ = export_audio_format(wav_bytes, fmt="ulaw_8k")
        return ulaw

    try:
        ulaw_bytes = await gpu_coordinator.run(_run_twilio_sync, cancel_event=cancel_event)
    except asyncio.CancelledError:
        cancel_event.set()
        raise
    except VoiceEngineError as exc:
        err = map_error_to_response(exc, request_id=getattr(request.state, "request_id", None))
        metrics_registry.record(ok=False, status_code=int(err["http_status"]))
        raise HTTPException(status_code=int(err["http_status"]), detail=err["message"])
    return Response(content=ulaw_bytes, media_type="audio/basic")


@app.get("/listening-test", response_class=HTMLResponse)
async def listening_test_page():
    return LISTENING_TEST_HTML


@app.post("/listening-test/submit")
async def submit_listening_rating(request: Request, body: ListeningSubmissionModel):
    authenticate_request(request)
    lid = (body.listener_id or "").strip()
    sid = (body.sample_id or "").strip()
    pref = (body.ab_preference or "").strip().upper()
    clean_notes = " ".join((body.notes or "").splitlines()).strip()

    if not lid or len(lid) > 64:
        raise HTTPException(status_code=400, detail="listener_id must be 1..64 characters.")
    if not sid or len(sid) > 64:
        raise HTTPException(status_code=400, detail="sample_id must be 1..64 characters.")
    if not (1 <= body.mos <= 5) or not (1 <= body.smos <= 5):
        raise HTTPException(status_code=400, detail="MOS and SMOS scores must be between 1 and 5.")
    if pref not in ("", "A", "B", "TIE"):
        raise HTTPException(status_code=400, detail="ab_preference must be A, B, TIE, or empty.")
    if len(clean_notes) > 500:
        raise HTTPException(status_code=400, detail="notes must be at most 500 characters.")

    raw_cap = os.getenv("VOXORA_MAX_LISTENING_LOG_BYTES", str(_DEFAULT_MAX_LISTENING_LOG_BYTES)).strip()
    try:
        max_log_bytes = max(128, int(raw_cap))
    except ValueError:
        max_log_bytes = _DEFAULT_MAX_LISTENING_LOG_BYTES

    record = {
        "listener_id": lid,
        "sample_id": sid,
        "native_tamil": bool(body.native_tamil),
        "mos": int(body.mos),
        "smos": int(body.smos),
        "ab_preference": pref or "A",
        "notes": clean_notes,
    }
    line = json.dumps(record, ensure_ascii=False) + "\n"
    line_bytes = len(line.encode("utf-8"))

    with _LISTENING_LOG_LOCK:
        _LISTENING_LOG.parent.mkdir(parents=True, exist_ok=True)
        existing_size = _LISTENING_LOG.stat().st_size if _LISTENING_LOG.is_file() else 0
        if existing_size + line_bytes > max_log_bytes:
            raise HTTPException(status_code=429, detail="Listening evaluation storage limit reached.")
        with open(_LISTENING_LOG, "a", encoding="utf-8") as fh:
            fh.write(line)
    return {"status": "recorded", "entry": record}


@app.get("/listening-test/export")
async def export_listening_ratings(request: Request):
    authenticate_request(request)
    buf = io.StringIO()
    writer = csv.DictWriter(
        buf, fieldnames=["listener_id", "sample_id", "native_tamil", "mos", "smos", "ab_preference", "notes"]
    )
    writer.writeheader()
    with _LISTENING_LOG_LOCK:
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
        model_weights_present=has_local_omnivoice_weights(),
        model_dir=resolve_omnivoice_model_path(),
    )
    return JSONResponse(status_code=status_code, content=payload)


@app.get("/health")
async def health():
    return HealthCheckResponse().to_dict()
