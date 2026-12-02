import json
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel

from api.gateway import (
    HealthCheckResponse,
    SynthesizeRequest,
    validate_synthesize_request,
)
from engine.exceptions.errors import (
    ConsentError,
    ConsentRevokedError,
    InvalidInputError,
    ProfileEncryptionError,
)
from engine.profile.manager import VoiceProfileManager
from engine.provider.omnivoice import OmniVoiceAdapter

app = FastAPI()
voice_adapter = OmniVoiceAdapter()
voice_profile_manager = VoiceProfileManager(on_revoke=voice_adapter.invalidate_prompt)


class SynthesizeRequestModel(BaseModel):
    text: str
    voice_profile_id: str
    params: Optional[Dict[str, Any]] = None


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
    file: UploadFile = File(...),
    name: str = Form(...),
    subject_type: str = Form(...),
    statement_version: str = Form(...),
    scope: str = Form(...),
    notes: str = Form(""),
    profile_id: Optional[str] = Form(None),
    reference_text: Optional[str] = Form(None),
):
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
        )
        return meta
    except (InvalidInputError, ConsentError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except ProfileEncryptionError as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid scope JSON: {exc}")


@app.get("/profiles")
async def list_profiles():
    ids = voice_profile_manager.list_profiles()
    return {"profiles": [voice_profile_manager.get_profile(pid) for pid in ids]}


@app.get("/profiles/{profile_id}")
async def get_profile(profile_id: str):
    try:
        return voice_profile_manager.get_profile(profile_id)
    except InvalidInputError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.post("/profiles/{profile_id}/revoke")
async def revoke_profile(profile_id: str):
    try:
        voice_profile_manager.get_profile(profile_id)
    except InvalidInputError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    voice_adapter.invalidate_prompt(profile_id)
    voice_profile_manager.revoke_consent(profile_id)
    return voice_profile_manager.get_profile(profile_id)


@app.delete("/profiles/{profile_id}")
async def delete_profile(profile_id: str):
    try:
        voice_profile_manager.get_profile(profile_id)
    except InvalidInputError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    voice_adapter.invalidate_prompt(profile_id)
    deleted = voice_profile_manager.delete_profile(profile_id)
    meta = voice_profile_manager.get_profile(profile_id)
    return {
        "profile_id": profile_id,
        "status": meta["status"],
        "deleted_artifacts": deleted,
        "pending_deletion": meta["pending_deletion"],
    }


@app.post("/synthesize")
async def synthesize(body: SynthesizeRequestModel):
    # Retrieve voice profile
    try:
        voice_profile = voice_profile_manager.get_profile(body.voice_profile_id)
        if not voice_profile_manager.is_authorized(voice_profile):
            raise ConsentRevokedError(f"Consent revoked for profile {body.voice_profile_id}")
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ConsentRevokedError as e:
        raise HTTPException(status_code=403, detail=str(e))

    # Validate request
    error_response, _ = validate_synthesize_request(
        body.text, voice_profile, body.params
    )
    if error_response:
        raise HTTPException(
            status_code=error_response["http_status"],
            detail=error_response["message"],
        )

    # Execute synthesis
    synthesize_request = SynthesizeRequest(
        text=body.text,
        voice_profile=voice_profile,
        params=body.params,
        adapter=voice_adapter,
        profile_manager=voice_profile_manager,
    )
    error_response, audio_bytes = synthesize_request.execute()

    if error_response:
        raise HTTPException(
            status_code=error_response["http_status"],
            detail=error_response["message"],
        )

    return Response(content=audio_bytes, media_type="audio/wav")


@app.get("/health")
async def health():
    return HealthCheckResponse().to_dict()
