"""Platform integration helpers: Whisper ASR (T8.1), Alexa Skill (T8.5), Twilio 8kHz (T8.7), PWA manifest & SW (T8.6)."""

from __future__ import annotations

import base64
from collections import OrderedDict
from datetime import datetime, timezone
import gc
import hashlib
import hmac
import io
import ipaddress
import os
import posixpath
import re
import socket
import ssl
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Tuple
from urllib.parse import unquote, urlparse, urlsplit

import certifi
from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.x509.verification import Criticality, ExtensionPolicy, PolicyBuilder, Store, VerificationError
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


_MAX_ALEXA_CERT_BYTES = 262144
_ALEXA_CERT_CACHE_MAX_ENTRIES = 32
_ALEXA_CERT_CACHE_DEFAULT_TTL_S = 3600.0
_ALEXA_CACHE_LOCK = threading.Lock()
_ALEXA_CERT_CACHE: "OrderedDict[str, Tuple[float, bytes]]" = OrderedDict()


def clear_alexa_cert_cache() -> None:
    """Clear the bounded Alexa X.509 certificate cache."""
    with _ALEXA_CACHE_LOCK:
        _ALEXA_CERT_CACHE.clear()


def _first_header_value(raw: Optional[str]) -> str:
    if not raw:
        return ""
    return raw.split(",", 1)[0].strip()


def _is_trusted_proxy_ip(client_host: str, raw_trusted: str) -> bool:
    host = (client_host or "").strip()
    if not host or not raw_trusted.strip():
        return False
    try:
        client_ip = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return False
    for entry in raw_trusted.split(","):
        candidate = entry.strip()
        if not candidate:
            continue
        try:
            net = ipaddress.ip_network(candidate, strict=False)
        except ValueError:
            continue
        if client_ip in net:
            return True
    return False


class MalformedProxyHeaderError(ValueError):
    """Raised when a trusted proxy forwards an invalid or unsafe X-Forwarded-* host/proto header."""


_PERCENT_ESCAPE_RE = re.compile(r"%(?![0-9A-Fa-f]{2})")


def _validate_forwarded_host(xf_host: str) -> str:
    """Strictly validate a forwarded Host[:Port] header; reject ?, #, slashes, userinfo, whitespace."""
    if not xf_host:
        raise MalformedProxyHeaderError("Empty X-Forwarded-Host header.")
    if any(ch in xf_host for ch in ("?", "#", "/", "\\", "@", " ", "\t", "\r", "\n")) or any(
        ord(ch) < 32 or ord(ch) == 127 for ch in xf_host
    ):
        raise MalformedProxyHeaderError("Malformed or unsafe characters in X-Forwarded-Host.")
    try:
        parsed = urlsplit(f"http://{xf_host}")
    except ValueError as exc:
        raise MalformedProxyHeaderError("Unparseable X-Forwarded-Host header.") from exc
    if (
        not parsed.netloc
        or not parsed.hostname
        or parsed.path
        or parsed.query
        or parsed.fragment
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise MalformedProxyHeaderError("Invalid X-Forwarded-Host format.")
    try:
        port = parsed.port
    except ValueError as exc:
        raise MalformedProxyHeaderError("Invalid port in X-Forwarded-Host.") from exc
    if port is not None and not (1 <= port <= 65535):
        raise MalformedProxyHeaderError("Out-of-range port in X-Forwarded-Host.")
    return parsed.netloc


def reconstruct_external_url(request: Any) -> str:
    """Reconstruct the externally visible URL for webhook signature verification.

    Priority:
    1. Configured ``VOXORA_PUBLIC_BASE_URL`` (recommended for TLS-terminating reverse proxies).
    2. ``X-Forwarded-Proto`` / ``X-Forwarded-Host`` / ``X-Forwarded-Port`` headers, ONLY when
       ``request.client.host`` matches an IP/CIDR in ``VOXORA_TRUSTED_PROXIES``.
    3. Direct ``str(request.url)`` (all untrusted forwarded headers are ignored).
    """
    raw_query = getattr(request.url, "query", "") or ""
    query_suffix = f"?{raw_query}" if raw_query else ""
    req_path = getattr(request.url, "path", "") or "/"

    public_base = os.getenv("VOXORA_PUBLIC_BASE_URL", "").strip()
    if public_base:
        parsed_base = urlparse(public_base)
        scheme = (parsed_base.scheme or "").lower()
        if (
            scheme not in ("http", "https")
            or not parsed_base.netloc
            or parsed_base.username is not None
            or parsed_base.password is not None
        ):
            raise ValueError("Invalid VOXORA_PUBLIC_BASE_URL configuration.")
        base_path = parsed_base.path.rstrip("/")
        return f"{scheme}://{parsed_base.netloc}{base_path}{req_path}{query_suffix}"

    trusted_raw = os.getenv("VOXORA_TRUSTED_PROXIES", "").strip()
    client_obj = getattr(request, "client", None)
    client_host = getattr(client_obj, "host", "") if client_obj is not None else ""
    if trusted_raw and _is_trusted_proxy_ip(client_host, trusted_raw):
        xf_proto_raw = request.headers.get("x-forwarded-proto")
        xf_host_raw = request.headers.get("x-forwarded-host")
        xf_port_raw = request.headers.get("x-forwarded-port")

        xf_proto = _first_header_value(xf_proto_raw).lower()
        if xf_proto_raw is not None:
            if xf_proto not in ("http", "https"):
                raise MalformedProxyHeaderError("Invalid X-Forwarded-Proto header.")
            scheme = xf_proto
        else:
            scheme = (getattr(request.url, "scheme", None) or "http").lower()

        netloc = getattr(request.url, "netloc", "") or ""
        if xf_host_raw is not None:
            netloc = _validate_forwarded_host(_first_header_value(xf_host_raw))

        xf_port = _first_header_value(xf_port_raw)
        if xf_port_raw is not None:
            if not xf_port.isdigit() or not (1 <= int(xf_port) <= 65535):
                raise MalformedProxyHeaderError("Invalid X-Forwarded-Port header.")
            port_num = int(xf_port)
            has_port = (
                (netloc.startswith("[") and "]:" in netloc)
                or (not netloc.startswith("[") and ":" in netloc)
            )
            is_default_port = (scheme == "http" and port_num == 80) or (scheme == "https" and port_num == 443)
            if not has_port and not is_default_port and netloc:
                netloc = f"{netloc}:{port_num}"
        if netloc:
            return f"{scheme}://{netloc}{req_path}{query_suffix}"

    return str(request.url)


def validate_alexa_cert_chain_url(cert_url: Optional[str]) -> Tuple[bool, str]:
    """Validate Alexa SignatureCertChainUrl host, scheme, port, userinfo, encoding, and /echo.api/ path."""
    if not cert_url or not cert_url.strip():
        return False, "Missing SignatureCertChainUrl header."
    raw = cert_url.strip()
    if "\\" in raw or any(ord(c) < 32 or ord(c) == 127 for c in raw):
        return False, "SignatureCertChainUrl contains invalid characters."
    try:
        parsed = urlparse(raw)
    except ValueError:
        return False, "Malformed SignatureCertChainUrl."
    if parsed.scheme.lower() != "https":
        return False, "SignatureCertChainUrl must use https."
    if parsed.username is not None or parsed.password is not None:
        return False, "SignatureCertChainUrl must not contain userinfo credentials."
    if (parsed.hostname or "").lower() != "s3.amazonaws.com":
        return False, "SignatureCertChainUrl hostname must be s3.amazonaws.com."
    if parsed.port is not None and parsed.port != 443:
        return False, "SignatureCertChainUrl port must be 443 if specified."

    raw_path = parsed.path or ""
    if _PERCENT_ESCAPE_RE.search(raw_path):
        return False, "SignatureCertChainUrl path contains malformed percent-encoding."
    raw_low = raw_path.lower()
    if "%2f" in raw_low or "%5c" in raw_low:
        return False, "SignatureCertChainUrl path must not contain encoded path separators."

    decoded_path = unquote(raw_path)
    if unquote(decoded_path) != decoded_path:
        return False, "SignatureCertChainUrl path must not contain ambiguous double-encoding."
    if "\\" in decoded_path or any(ord(c) < 32 or ord(c) == 127 for c in decoded_path):
        return False, "SignatureCertChainUrl decoded path contains unsafe characters."

    segments = decoded_path.split("/")
    if any(seg in (".", "..") for seg in segments):
        return False, "SignatureCertChainUrl path must not contain traversal segments."

    norm_path = posixpath.normpath(decoded_path)
    if not (norm_path == "/echo.api" or norm_path.startswith("/echo.api/")):
        return False, "SignatureCertChainUrl path must begin with /echo.api/."
    return True, "ok"


def _validate_public_dns_ips(hostname: str, port: int = 443) -> None:
    """Resolve host and reject private, loopback, link-local, multicast, or reserved IPs (SSRF protection)."""
    try:
        infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ValueError(f"Unable to resolve Alexa certificate host '{hostname}': {exc}") from exc
    if not infos:
        raise ValueError(f"No DNS addresses returned for '{hostname}'.")
    for _, _, _, _, sockaddr in infos:
        addr_str = str(sockaddr[0]).split("%", 1)[0]
        ip_obj = ipaddress.ip_address(addr_str)
        if (
            ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
            or ip_obj.is_unspecified
        ):
            raise ValueError(f"Resolved IP {ip_obj} for '{hostname}' is non-public and blocked.")


def fetch_alexa_signing_cert_pem(
    cert_url: str,
    *,
    ttl_s: Optional[float] = None,
    max_bytes: int = _MAX_ALEXA_CERT_BYTES,
) -> bytes:
    """Download and cache Alexa X.509 signing certificate chain PEM with SSRF, size, and TTL bounds."""
    ok_url, url_reason = validate_alexa_cert_chain_url(cert_url)
    if not ok_url:
        raise ValueError(url_reason)

    eff_ttl = ttl_s
    if eff_ttl is None:
        raw_ttl = os.getenv("VOXORA_ALEXA_CERT_CACHE_TTL_S", str(_ALEXA_CERT_CACHE_DEFAULT_TTL_S)).strip()
        try:
            eff_ttl = max(1.0, float(raw_ttl))
        except ValueError:
            eff_ttl = _ALEXA_CERT_CACHE_DEFAULT_TTL_S
    now = time.monotonic()
    with _ALEXA_CACHE_LOCK:
        expired_keys = [k for k, (exp, _) in _ALEXA_CERT_CACHE.items() if exp <= now]
        for k in expired_keys:
            _ALEXA_CERT_CACHE.pop(k, None)
        entry = _ALEXA_CERT_CACHE.get(cert_url)
        if entry is not None:
            _ALEXA_CERT_CACHE.move_to_end(cert_url)
            return entry[1]

    parsed = urlparse(cert_url.strip())
    _validate_public_dns_ips(parsed.hostname or "", 443)

    chunks: List[bytes] = []
    total = 0
    with httpx.Client(timeout=5.0, follow_redirects=False) as client:
        with client.stream("GET", cert_url) as resp:
            if 300 <= resp.status_code < 400:
                raise ValueError(f"Alexa certificate download attempted disallowed HTTP redirect ({resp.status_code}).")
            resp.raise_for_status()
            raw_len = resp.headers.get("content-length")
            if raw_len and raw_len.strip().isdigit() and int(raw_len.strip()) > max_bytes:
                raise ValueError(f"Alexa certificate response exceeds maximum size ({max_bytes} bytes).")
            for chunk in resp.iter_bytes():
                if not chunk:
                    continue
                total += len(chunk)
                if total > max_bytes:
                    raise ValueError(f"Alexa certificate download exceeded maximum size ({max_bytes} bytes).")
                chunks.append(chunk)
    pem = b"".join(chunks)

    with _ALEXA_CACHE_LOCK:
        now_store = time.monotonic()
        expired_keys = [k for k, (exp, _) in _ALEXA_CERT_CACHE.items() if exp <= now_store]
        for k in expired_keys:
            _ALEXA_CERT_CACHE.pop(k, None)
        while len(_ALEXA_CERT_CACHE) >= _ALEXA_CERT_CACHE_MAX_ENTRIES:
            _ALEXA_CERT_CACHE.popitem(last=False)
        _ALEXA_CERT_CACHE[cert_url] = (now_store + eff_ttl, pem)
        _ALEXA_CERT_CACHE.move_to_end(cert_url)
    return pem


def _load_alexa_trusted_roots(ca_bundle_pem: Optional[bytes] = None) -> List[x509.Certificate]:
    """Load trusted CA root certificates for Alexa chain verification (explicit override or system/certifi CA)."""
    raw_pem: Optional[bytes] = ca_bundle_pem
    if raw_pem is None:
        env_ca_pem = os.getenv("VOXORA_ALEXA_CA_PEM", "").strip()
        if env_ca_pem:
            raw_pem = env_ca_pem.encode("utf-8")
    if raw_pem is None:
        env_ca_file = os.getenv("VOXORA_ALEXA_CA_BUNDLE", "").strip()
        if env_ca_file:
            with open(env_ca_file, "rb") as fh:
                raw_pem = fh.read()
    if raw_pem is None:
        ca_path = certifi.where() or ssl.get_default_verify_paths().cafile
        if not ca_path:
            raise ValueError("No trusted CA bundle available for Alexa certificate chain verification.")
        with open(ca_path, "rb") as fh:
            raw_pem = fh.read()
    roots = x509.load_pem_x509_certificates(raw_pem)
    if not roots:
        raise ValueError("Trusted CA bundle contains no valid X.509 certificates.")
    return roots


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
    ca_bundle_pem: Optional[bytes] = None,
) -> Tuple[bool, str]:
    """Verify Alexa Custom Skill request against trusted X.509 CA chain, SAN, RSA sig, timestamp, and skill ID."""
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

    if len(cert_pem) > _MAX_ALEXA_CERT_BYTES:
        return False, f"Alexa signing certificate bundle exceeds maximum allowed size ({_MAX_ALEXA_CERT_BYTES} bytes)."

    try:
        certs = x509.load_pem_x509_certificates(cert_pem)
    except Exception as exc:
        return False, f"Invalid Alexa X.509 signing certificate: {exc}"
    if not certs:
        return False, "Alexa signing certificate bundle is empty."

    leaf = certs[0]
    intermediates = certs[1:]

    pub_key = leaf.public_key()
    if not isinstance(pub_key, rsa.RSAPublicKey) or pub_key.key_size < 2048:
        return False, "Alexa signing certificate must use >=2048-bit RSA public key."

    try:
        ca_roots = _load_alexa_trusted_roots(ca_bundle_pem=ca_bundle_pem)
        ca_policy = ExtensionPolicy.permit_all().require_present(
            x509.BasicConstraints, Criticality.CRITICAL, None
        )
        ee_policy = ExtensionPolicy.permit_all().require_present(
            x509.SubjectAlternativeName, Criticality.AGNOSTIC, None
        )
        verifier = (
            PolicyBuilder()
            .store(Store(ca_roots))
            .time(now)
            .extension_policies(ca_policy=ca_policy, ee_policy=ee_policy)
            .build_server_verifier(x509.DNSName("echo-api.amazon.com"))
        )
        verifier.verify(leaf, intermediates)
    except (VerificationError, Exception) as exc:
        return False, f"Alexa X.509 certificate chain verification failed: {exc}"

    try:
        pub_key.verify(sig_bytes, raw_body, padding.PKCS1v15(), hash_alg)
    except InvalidSignature:
        return False, "Alexa request signature verification failed."
    except Exception as exc:
        return False, f"Alexa signature verification error: {exc}"

    return True, "ok"
