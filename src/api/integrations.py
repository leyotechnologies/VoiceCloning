"""Platform integration helpers: Whisper ASR (T8.1), Alexa Skill (T8.5), Twilio 8kHz (T8.7), PWA manifest & SW (T8.6)."""

from __future__ import annotations

import base64
from datetime import datetime, timezone
import gc
import hashlib
import hmac
import io
import os
import posixpath
from typing import Any, Callable, Dict, Iterable, Mapping, Optional, Tuple
from urllib.parse import urlparse

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
import httpx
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


def compute_twilio_signature(
    auth_token: str,
    url: str,
    params: Mapping[str, str] | Iterable[Tuple[str, str]] = (),
) -> str:
    """Compute Base64 HMAC-SHA1 signature per Twilio webhook validation spec."""
    items = list(params.items()) if isinstance(params, Mapping) else list(params)
    payload = url + "".join(f"{k}{v}" for k, v in sorted(items, key=lambda kv: (kv[0], kv[1])))
    digest = hmac.new(auth_token.encode("utf-8"), payload.encode("utf-8"), hashlib.sha1).digest()
    return base64.b64encode(digest).decode("ascii")


def verify_twilio_signature(
    *,
    auth_token: str,
    url: str,
    provided_signature: Optional[str],
    form_params: Mapping[str, str] | Iterable[Tuple[str, str]] = (),
    raw_body: Optional[bytes] = None,
    body_sha256_param: Optional[str] = None,
) -> Tuple[bool, str]:
    """Verify Twilio X-Twilio-Signature header (plus optional bodySHA256 for JSON webhooks)."""
    if not auth_token or not provided_signature:
        return False, "Missing Twilio auth token or X-Twilio-Signature header."
    if body_sha256_param is not None and raw_body is not None:
        actual_hash = hashlib.sha256(raw_body).hexdigest()
        if not hmac.compare_digest(actual_hash.lower(), body_sha256_param.strip().lower()):
            return False, "Twilio bodySHA256 digest mismatch."
    expected = compute_twilio_signature(auth_token, url, form_params)
    if not hmac.compare_digest(expected, provided_signature.strip()):
        return False, "Invalid X-Twilio-Signature."
    return True, "ok"


_ALEXA_CERT_CACHE: Dict[str, bytes] = {}


def validate_alexa_cert_chain_url(cert_url: Optional[str]) -> Tuple[bool, str]:
    """Validate Alexa SignatureCertChainUrl host, scheme, port, and normalized /echo.api/ path."""
    if not cert_url or not cert_url.strip():
        return False, "Missing SignatureCertChainUrl header."
    parsed = urlparse(cert_url.strip())
    if parsed.scheme.lower() != "https":
        return False, "SignatureCertChainUrl must use https."
    if (parsed.hostname or "").lower() != "s3.amazonaws.com":
        return False, "SignatureCertChainUrl hostname must be s3.amazonaws.com."
    if parsed.port is not None and parsed.port != 443:
        return False, "SignatureCertChainUrl port must be 443 if specified."
    norm_path = posixpath.normpath(parsed.path or "")
    if not (norm_path == "/echo.api" or norm_path.startswith("/echo.api/")):
        return False, "SignatureCertChainUrl path must begin with /echo.api/."
    return True, "ok"


def fetch_alexa_signing_cert_pem(cert_url: str) -> bytes:
    """Download and cache Alexa X.509 signing certificate chain PEM."""
    cached = _ALEXA_CERT_CACHE.get(cert_url)
    if cached is not None:
        return cached
    resp = httpx.get(cert_url, timeout=5.0, follow_redirects=False)
    resp.raise_for_status()
    pem = resp.content
    _ALEXA_CERT_CACHE[cert_url] = pem
    return pem


def _parse_iso_utc(raw_ts: Any) -> Optional[datetime]:
    if not isinstance(raw_ts, str) or not raw_ts.strip():
        return None
    ts = raw_ts.strip()
    if ts.endswith("Z"):
        ts = ts[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(ts)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def verify_alexa_request(
    *,
    raw_body: bytes,
    payload: Dict[str, Any],
    headers: Mapping[str, str],
    expected_skill_id: Optional[str] = None,
    max_timestamp_skew_s: float = 150.0,
    cert_fetcher: Optional[Callable[[str], bytes]] = None,
) -> Tuple[bool, str]:
    """Verify Alexa Custom Skill request per Amazon signing, cert SAN, timestamp, and skill ID rules."""
    low_headers = {k.lower(): v for k, v in headers.items()}
    cert_url = low_headers.get("signaturecertchainurl")
    ok_url, url_reason = validate_alexa_cert_chain_url(cert_url)
    if not ok_url:
        return False, url_reason

    sig_256 = (low_headers.get("signature-256") or "").strip()
    sig_sha1 = (low_headers.get("signature") or "").strip()
    if sig_256:
        raw_sig_b64 = sig_256
        hash_alg: Any = hashes.SHA256()
    elif sig_sha1:
        raw_sig_b64 = sig_sha1
        hash_alg = hashes.SHA1()
    else:
        return False, "Missing Alexa Signature / Signature-256 header."

    try:
        sig_bytes = base64.b64decode(raw_sig_b64, validate=True)
    except Exception:
        return False, "Invalid Base64 in Alexa Signature header."

    req_block = payload.get("request") if isinstance(payload, dict) else None
    req_ts = _parse_iso_utc((req_block or {}).get("timestamp") if isinstance(req_block, dict) else None)
    if req_ts is None:
        return False, "Missing or invalid Alexa request.timestamp."
    now = datetime.now(timezone.utc)
    if abs((now - req_ts).total_seconds()) > max_timestamp_skew_s:
        return False, f"Alexa request timestamp outside +/-{int(max_timestamp_skew_s)}s anti-replay window."

    if expected_skill_id:
        sess_app = ((payload.get("session") or {}).get("application") or {}).get("applicationId")
        ctx_app = (((payload.get("context") or {}).get("System") or {}).get("application") or {}).get("applicationId")
        actual_app = sess_app or ctx_app
        if actual_app != expected_skill_id:
            return False, "Alexa applicationId does not match configured VOXORA_ALEXA_SKILL_ID."

    pem_override = os.getenv("VOXORA_ALEXA_CERT_PEM", "").strip()
    if pem_override:
        cert_pem = pem_override.encode("utf-8")
    else:
        fetcher = cert_fetcher or fetch_alexa_signing_cert_pem
        try:
            cert_pem = fetcher(cert_url or "")
        except Exception as exc:
            return False, f"Failed to retrieve Alexa signing certificate: {exc}"

    try:
        cert = x509.load_pem_x509_certificate(cert_pem)
    except Exception as exc:
        return False, f"Invalid Alexa X.509 signing certificate: {exc}"

    not_before = (
        cert.not_valid_before_utc
        if hasattr(cert, "not_valid_before_utc")
        else cert.not_valid_before.replace(tzinfo=timezone.utc)
    )
    not_after = (
        cert.not_valid_after_utc
        if hasattr(cert, "not_valid_after_utc")
        else cert.not_valid_after.replace(tzinfo=timezone.utc)
    )
    if not (not_before <= now <= not_after):
        return False, "Alexa signing certificate is expired or not yet valid."

    try:
        san_ext = cert.extensions.get_extension_for_oid(x509.ExtensionOID.SUBJECT_ALTERNATIVE_NAME)
        dns_names = [n.lower() for n in san_ext.value.get_values_for_type(x509.DNSName)]
    except Exception:
        dns_names = []
    if "echo-api.amazon.com" not in dns_names:
        return False, "Alexa certificate SAN does not include echo-api.amazon.com."

    try:
        pub_key = cert.public_key()
        pub_key.verify(sig_bytes, raw_body, padding.PKCS1v15(), hash_alg)
    except InvalidSignature:
        return False, "Alexa request signature verification failed."
    except Exception as exc:
        return False, f"Alexa signature verification error: {exc}"

    return True, "ok"
