"""Platform integration helpers: Whisper ASR (T8.1), Alexa Skill (T8.5), Twilio 8kHz (T8.7), PWA manifest & SW (T8.6)."""

from __future__ import annotations

import gc
import io
from typing import Any, Callable, Dict, Optional

import numpy as np
import soundfile as sf
import torch
import torchaudio

from engine.exceptions.errors import InvalidInputError

PWA_MANIFEST: Dict[str, Any] = {
    "name": "VOXORA Voice Cloning & Agent",
    "short_name": "VOXORA",
    "start_url": "/dashboard",
    "display": "standalone",
    "background_color": "#0f172a",
    "theme_color": "#38bdf8",
    "description": "Consent-enforced local multilingual voice cloning dashboard and mobile PWA.",
}

SERVICE_WORKER_JS = """const CACHE_NAME = 'voxora-pwa-v1';
const APP_SHELL = ['/dashboard', '/manifest.webmanifest'];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(APP_SHELL)).catch(() => undefined)
  );
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(self.clients.claim());
});

self.addEventListener('fetch', (event) => {
  if (event.request.method !== 'GET') return;
  event.respondWith(
    fetch(event.request).catch(() => caches.match(event.request))
  );
});
"""

_CACHED_SCORER: Any = None


def _decode_mono_float32(wav_bytes: bytes) -> tuple[np.ndarray, int]:
    try:
        data, sr = sf.read(io.BytesIO(wav_bytes), dtype="float32")
    except Exception as exc:
        raise InvalidInputError(f"Invalid WAV audio payload: {exc}") from exc
    if data.ndim > 1:
        data = np.mean(data, axis=1, dtype=np.float32)
    else:
        data = data.astype(np.float32, copy=False)
    if data.size == 0 or not np.isfinite(data).all():
        raise InvalidInputError("Audio payload is empty or contains non-finite samples.")
    return data, int(sr)


def compute_speaker_similarity_from_wav(
    spoken_wav: bytes,
    enrollment_wav: bytes,
    *,
    embedding_fn: Optional[Callable[[np.ndarray, int], np.ndarray]] = None,
) -> float:
    """Compute cosine speaker similarity between spoken consent WAV and enrollment WAV."""
    global _CACHED_SCORER
    mono_spoken, sr_spoken = _decode_mono_float32(spoken_wav)
    mono_enroll, sr_enroll = _decode_mono_float32(enrollment_wav)

    if embedding_fn is not None:
        vec_a = np.asarray(embedding_fn(mono_spoken, sr_spoken), dtype=np.float32).reshape(-1)
        vec_b = np.asarray(embedding_fn(mono_enroll, sr_enroll), dtype=np.float32).reshape(-1)
    else:
        if _CACHED_SCORER is None:
            from evaluation.speaker_sim import SpeakerSimilarityScorer

            _CACHED_SCORER = SpeakerSimilarityScorer(local_files_only=True)
        vec_a = _CACHED_SCORER.extract_embedding_from_array(mono_spoken, sr_spoken).detach().cpu().numpy().reshape(-1)
        vec_b = _CACHED_SCORER.extract_embedding_from_array(mono_enroll, sr_enroll).detach().cpu().numpy().reshape(-1)

    denom = float(np.linalg.norm(vec_a) * np.linalg.norm(vec_b))
    if denom <= 1e-8:
        return 0.0
    sim = float(np.dot(vec_a, vec_b) / denom)
    return max(-1.0, min(1.0, sim))


def transcribe_audio_bytes(
    wav_bytes: bytes,
    *,
    language: str = "english",
    model_id: str = "openai/whisper-large-v3-turbo",
    local_files_only: bool = True,
) -> Dict[str, Any]:
    """Transcribe WAV bytes via Whisper while immediately freeing GPU VRAM afterward (T8.1)."""
    from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor

    data, sr = sf.read(io.BytesIO(wav_bytes), dtype="float32")
    if data.ndim > 1:
        data = np.mean(data, axis=1)
    if sr != 16000:
        data = torchaudio.functional.resample(torch.from_numpy(data), orig_freq=sr, new_freq=16000).numpy()

    device = "cuda:0" if torch.cuda.is_available() else "cpu"
    dtype = torch.float16 if device.startswith("cuda") else torch.float32
    processor = AutoProcessor.from_pretrained(model_id, local_files_only=local_files_only)
    model = AutoModelForSpeechSeq2Seq.from_pretrained(
        model_id, dtype=dtype, local_files_only=local_files_only
    ).to(device)
    try:
        inputs = processor(data, sampling_rate=16000, return_tensors="pt").to(device, dtype=dtype)
        lang_arg = {"ta": "tamil", "en": "english", "ta-en": "tamil"}.get(language.lower(), language)
        forced = processor.get_decoder_prompt_ids(language=lang_arg, task="transcribe")
        with torch.inference_mode():
            ids = model.generate(**inputs, forced_decoder_ids=forced, max_new_tokens=200)
        text = processor.batch_decode(ids, skip_special_tokens=True)[0].strip()
        return {"text": text, "language": lang_arg, "model": model_id}
    finally:
        del model, processor
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()


def build_alexa_response(speech_text: str, audio_url: Optional[str] = None, end_session: bool = False) -> Dict[str, Any]:
    """Format an Alexa Custom Skill response JSON (SSML or pre-rendered AudioPlayer, T8.5)."""
    if audio_url:
        ssml = f'<speak><audio src="{audio_url}" /></speak>'
    else:
        safe = speech_text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        ssml = f"<speak>{safe}</speak>"
    return {
        "version": "1.0",
        "response": {
            "outputSpeech": {"type": "SSML", "ssml": ssml},
            "shouldEndSession": end_session,
        },
    }


def build_twilio_twiml(play_url: Optional[str] = None, say_fallback: Optional[str] = None) -> str:
    """Format Twilio TwiML XML pointing at VOXORA 8 kHz u-law audio or fallback text (T8.7)."""
    if play_url:
        safe_url = play_url.replace("&", "&amp;")
        return f'<?xml version="1.0" encoding="UTF-8"?><Response><Play>{safe_url}</Play></Response>'
    safe_text = (say_fallback or "Hello from VOXORA.").replace("&", "&amp;").replace("<", "&lt;")
    return f'<?xml version="1.0" encoding="UTF-8"?><Response><Say>{safe_text}</Say></Response>'
