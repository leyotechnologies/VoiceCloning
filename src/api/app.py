import base64
from contextlib import asynccontextmanager
import csv
import io
import json
import os
from pathlib import Path
import time
from typing import Any, Dict, List, Optional
import wave

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from api.gateway import (
    HealthCheckResponse,
    SynthesizeRequest,
    map_error_to_response,
    validate_synthesize_request,
)
from api.integrations import (
    PWA_MANIFEST,
    build_alexa_response,
    build_twilio_twiml,
    transcribe_audio_bytes,
)
from api.security import (
    assert_profile_ownership,
    authenticate_request,
    check_consent_scope,
    gpu_inference_lock,
    metrics_registry,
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
from engine.language import build_text_rewriter, list_languages, preprocess_for_synthesis
from engine.profile.consent_verify import generate_consent_challenge
from engine.profile.manager import VoiceProfileManager
from engine.provider.omnivoice import OmniVoiceAdapter

voice_adapter = OmniVoiceAdapter()
voice_profile_manager = VoiceProfileManager(on_revoke=voice_adapter.invalidate_prompt)


@asynccontextmanager
async def lifespan(_app: FastAPI):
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


app = FastAPI(title="VOXORA Voice Engine API", version="0.1.0-stage2", lifespan=lifespan)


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
    audio_bytes = await file.read()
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
    """Long-text synthesis (up to 2,000 chars) with chunked crossfade, speed_ratio, and language front-end."""
    owner_id = authenticate_request(request)
    t0 = time.perf_counter()
    params = dict(body.params or {})
    voice_profile = _authorize_profile_for_synthesis(
        body.voice_profile_id, owner_id, use_context=str(params.get("use_context", "tts_synthesis"))
    )

    try:
        async with gpu_inference_lock:
            audio_bytes = voice_adapter.synthesize_long(
                body.text, voice_profile, params=params, profile_manager=voice_profile_manager
            )
        out_bytes, media_type, provenance = _postprocess_wav(audio_bytes, params, body.voice_profile_id)
    except VoiceEngineError as exc:
        err = map_error_to_response(exc)
        metrics_registry.record(ok=False, status_code=int(err["http_status"]))
        raise HTTPException(status_code=err["http_status"], detail=err["message"])

    elapsed = time.perf_counter() - t0
    metrics_registry.record(ok=True, status_code=200, latency_s=elapsed, ttfa_s=elapsed)
    headers = {"X-Voxora-Provenance": json.dumps(provenance)} if provenance else {}
    return Response(content=out_bytes, media_type=media_type, headers=headers)


@app.post("/synthesize/stream")
async def synthesize_stream(request: Request, body: SynthesizeRequestModel):
    """HTTP chunked WAV streaming (yields sentence/clause WAV blobs progressively)."""
    owner_id = authenticate_request(request)
    params = dict(body.params or {})
    voice_profile = _authorize_profile_for_synthesis(
        body.voice_profile_id, owner_id, use_context=str(params.get("use_context", "tts_synthesis"))
    )
    if not body.text or len(body.text) > 2000:
        raise HTTPException(status_code=400, detail="Input text must be 1..2000 characters.")

    def _chunk_gen():
        t0 = time.perf_counter()
        first = True
        for idx, total, chunk_wav, clause in voice_adapter.synthesize_stream(
            body.text, voice_profile, params=params, profile_manager=voice_profile_manager
        ):
            if first:
                ttfa = time.perf_counter() - t0
                metrics_registry.record(ok=True, status_code=200, ttfa_s=ttfa)
                first = False
            chunk_b64 = base64.b64encode(chunk_wav).decode("ascii")
            yield (json.dumps({"chunk": idx + 1, "total": total, "clause": clause, "wav_base64": chunk_b64}) + "\n").encode("utf-8")

    async def _async_stream():
        async with gpu_inference_lock:
            for item in _chunk_gen():
                yield item

    return StreamingResponse(_async_stream(), media_type="application/x-ndjson")


@app.websocket("/ws/synthesize")
async def ws_synthesize(websocket: WebSocket):
    """WebSocket synthesis streaming clause-by-clause binary WAV frames + metadata JSON."""
    await websocket.accept()
    try:
        raw = await websocket.receive_text()
        payload = json.loads(raw)
        profile_id = payload["voice_profile_id"]
        text = payload["text"]
        params = payload.get("params") or {}
        voice_profile = _authorize_profile_for_synthesis(profile_id, owner_id=None, use_context="tts_synthesis")

        t0 = time.perf_counter()
        async with gpu_inference_lock:
            for idx, total, chunk_wav, clause in voice_adapter.synthesize_stream(
                text, voice_profile, params=params, profile_manager=voice_profile_manager
            ):
                if idx == 0:
                    await websocket.send_json({"event": "ttfa", "ttfa_s": round(time.perf_counter() - t0, 3), "total_chunks": total})
                await websocket.send_json({"event": "chunk_meta", "chunk": idx + 1, "total": total, "clause": clause})
                await websocket.send_bytes(chunk_wav)
        await websocket.send_json({"event": "done"})
    except WebSocketDisconnect:
        return
    except HTTPException as exc:
        await websocket.send_json({"event": "error", "status_code": exc.status_code, "detail": exc.detail})
    except Exception as exc:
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
    wav_bytes = await file.read()
    return detect_watermark(wav_bytes)


@app.post("/agent/chat")
async def agent_chat(request: Request, body: AgentChatModel):
    """End-to-end voice agent turn: generate reply via pluggable LLM/rewriter -> synthesize cloned speech."""
    owner_id = authenticate_request(request)
    voice_profile = _authorize_profile_for_synthesis(
        body.voice_profile_id, owner_id, use_context="voice_agent"
    )
    t0 = time.perf_counter()
    rewriter = build_text_rewriter()
    reply_text = rewriter.rewrite(body.user_text, target_language=body.target_language, register=body.tone_register)
    params: Dict[str, Any] = {"language": body.target_language, "normalize_text": True}
    if body.speed_ratio is not None:
        params["speed_ratio"] = body.speed_ratio

    async with gpu_inference_lock:
        wav_bytes = voice_adapter.synthesize_long(
            reply_text, voice_profile, params=params, profile_manager=voice_profile_manager
        )
    out_bytes, _, provenance = _postprocess_wav(wav_bytes, params, body.voice_profile_id)
    return {
        "reply_text": reply_text,
        "latency_s": round(time.perf_counter() - t0, 3),
        "provenance": provenance,
        "audio_base64": base64.b64encode(out_bytes).decode("ascii"),
    }


@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard_page():
    return DASHBOARD_HTML


@app.get("/manifest.webmanifest")
async def pwa_manifest():
    return PWA_MANIFEST


@app.post("/profiles/consent-challenge")
async def consent_challenge(subject_name: str = Form("speaker")):
    return generate_consent_challenge(subject_name)


@app.post("/asr/transcribe")
async def asr_transcribe(
    request: Request,
    file: UploadFile = File(...),
    language: str = Form("english"),
):
    authenticate_request(request)
    wav_bytes = await file.read()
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


@app.get("/health")
async def health():
    return HealthCheckResponse().to_dict()
