from fastapi import FastAPI, HTTPException, Response, Request
from pydantic import BaseModel
from typing import Optional, Dict, Any
from engine.exceptions.errors import ConsentRevokedError
from engine.profile.manager import VoiceProfileManager
from api.gateway import (
    validate_synthesize_request,
    SynthesizeRequest,
    HealthCheckResponse
)

app = FastAPI()
voice_profile_manager = VoiceProfileManager()

class SynthesizeRequestModel(BaseModel):
    text: str
    voice_profile_id: str
    params: Optional[Dict[str, Any]] = None

@app.post("/synthesize")
async def synthesize(body: SynthesizeRequestModel):
    # Retrieve voice profile
    try:
        voice_profile = voice_profile_manager.get_profile(body.voice_profile_id)
        # Check authorization explicitly
        if not voice_profile_manager.is_authorized(voice_profile):
            raise ConsentRevokedError(f"Consent revoked for profile {body.voice_profile_id}")
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ConsentRevokedError as e:
        # Map using gateway logic - but HTTPException takes detail str
        raise HTTPException(
            status_code=403,
            detail=str(e)
        )

    # Validate request
    error_response, _ = validate_synthesize_request(
        body.text, voice_profile, body.params
    )
    if error_response:
        raise HTTPException(
            status_code=error_response["http_status"],
            detail=error_response["message"]
        )

    # Execute synthesis
    synthesize_request = SynthesizeRequest(
        text=body.text,
        voice_profile=voice_profile,
        params=body.params
    )
    error_response, audio_bytes = synthesize_request.execute()

    if error_response:
        raise HTTPException(
            status_code=error_response["http_status"],
            detail=error_response["message"]
        )

    # Return audio
    return Response(content=audio_bytes, media_type="audio/wav")

@app.get("/health")
async def health():
    return HealthCheckResponse().to_dict()
