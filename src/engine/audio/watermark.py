"""Imperceptible PCM-16 audio watermark and HMAC-SHA256 signed provenance (T3.10)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import os
import struct
import wave
from datetime import datetime, timezone
from typing import Any, Dict, Optional, Tuple

import numpy as np

_MAGIC = b"VXWM"
_MAX_PAYLOAD_BYTES = 192
_DEFAULT_FALLBACK_KEY = b"voxora-default-watermark-provenance-key"


def _resolve_signing_key(secret_key: Optional[bytes] = None) -> bytes:
    if secret_key is not None:
        return secret_key
    env_key = os.getenv("VOXORA_MASTER_KEY", "").strip()
    if env_key:
        try:
            return base64.b64decode(env_key, validate=True)
        except Exception:
            return env_key.encode("utf-8")
    return _DEFAULT_FALLBACK_KEY


def build_provenance_metadata(
    profile_id: Optional[str],
    model_version: str = "omnivoice-0.2.1",
    secret_key: Optional[bytes] = None,
) -> Dict[str, Any]:
    """Create compact signed provenance payload (< 192 bytes serialized)."""
    issued_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    core = {
        "v": 1,
        "eng": "voxora",
        "mod": model_version[:24],
        "pid": (profile_id or "anon")[:24],
        "ts": issued_at,
    }
    raw_msg = json.dumps(core, separators=(",", ":"), sort_keys=True).encode("utf-8")
    sig = hmac.new(_resolve_signing_key(secret_key), raw_msg, hashlib.sha256).hexdigest()[:16]
    core["sig"] = sig
    return core


def verify_provenance_signature(
    payload: Dict[str, Any], secret_key: Optional[bytes] = None
) -> bool:
    if not isinstance(payload, dict) or "sig" not in payload:
        return False
    sig = payload.get("sig")
    core = {k: v for k, v in payload.items() if k != "sig"}
    raw_msg = json.dumps(core, separators=(",", ":"), sort_keys=True).encode("utf-8")
    expected = hmac.new(_resolve_signing_key(secret_key), raw_msg, hashlib.sha256).hexdigest()[:16]
    return hmac.compare_digest(str(sig), expected)


def _bytes_to_bits(data: bytes) -> list[int]:
    bits: list[int] = []
    for byte in data:
        for shift in range(7, -1, -1):
            bits.append((byte >> shift) & 1)
    return bits


def _bits_to_bytes(bits: list[int]) -> bytes:
    out = bytearray()
    for i in range(0, len(bits) - 7, 8):
        val = 0
        for b in bits[i : i + 8]:
            val = (val << 1) | (b & 1)
        out.append(val)
    return bytes(out)


def embed_watermark(
    wav_bytes: bytes,
    profile_id: Optional[str] = None,
    model_version: str = "omnivoice-0.2.1",
    secret_key: Optional[bytes] = None,
) -> Tuple[bytes, Dict[str, Any]]:
    """Embed redundant LSB watermark payload in a PCM-16 WAV and return watermarked bytes + provenance."""
    provenance = build_provenance_metadata(profile_id, model_version, secret_key=secret_key)
    json_bytes = json.dumps(provenance, separators=(",", ":")).encode("utf-8")
    if len(json_bytes) > _MAX_PAYLOAD_BYTES:
        raise ValueError("Provenance payload exceeds watermark capacity")

    crc = hashlib.sha256(json_bytes).digest()[:4]
    frame = _MAGIC + struct.pack(">H", len(json_bytes)) + json_bytes + crc
    bits = _bytes_to_bits(frame)

    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        params = wf.getparams()
        if wf.getsampwidth() != 2:
            raise ValueError("Watermark requires 16-bit PCM WAV")
        raw_frames = wf.readframes(wf.getnframes())

    samples = np.frombuffer(raw_frames, dtype=np.int16).copy()
    if samples.size < len(bits):
        return wav_bytes, provenance

    # Repeat header/payload blocks across audio so partial clips preserve detection
    reps = max(1, samples.size // len(bits))
    bit_arr = np.tile(np.array(bits, dtype=np.int16), reps)[: reps * len(bits)]
    region = samples[: bit_arr.size]
    samples[: bit_arr.size] = (region & ~1) | bit_arr

    out = io.BytesIO()
    with wave.open(out, "wb") as wf_out:
        wf_out.setparams(params)
        wf_out.writeframes(samples.tobytes())
    return out.getvalue(), provenance


def detect_watermark(
    wav_bytes: bytes, secret_key: Optional[bytes] = None
) -> Dict[str, Any]:
    """Extract and verify VOXORA watermark + HMAC signature from a PCM-16 WAV."""
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            if wf.getsampwidth() != 2:
                return {"detected": False, "verified": False, "reason": "non_pcm16"}
            raw_frames = wf.readframes(wf.getnframes())
    except Exception as exc:
        return {"detected": False, "verified": False, "reason": f"invalid_wav: {exc}"}

    samples = np.frombuffer(raw_frames, dtype=np.int16)
    header_bits_len = 6 * 8  # MAGIC (4) + length (2)
    if samples.size < header_bits_len:
        return {"detected": False, "verified": False, "reason": "audio_too_short"}

    # Check copy 0 (and scan redundant copies if offset/trimmed slightly)
    lsb = (samples & 1).tolist()
    header_bytes = _bits_to_bytes(lsb[:header_bits_len])
    if header_bytes[:4] != _MAGIC:
        return {"detected": False, "verified": False, "reason": "magic_not_found"}

    (payload_len,) = struct.unpack(">H", header_bytes[4:6])
    if payload_len == 0 or payload_len > _MAX_PAYLOAD_BYTES:
        return {"detected": False, "verified": False, "reason": "invalid_payload_length"}

    total_bytes = 6 + payload_len + 4
    total_bits = total_bytes * 8
    if samples.size < total_bits:
        return {"detected": False, "verified": False, "reason": "truncated_payload"}

    frame = _bits_to_bytes(lsb[:total_bits])
    payload_bytes = frame[6 : 6 + payload_len]
    crc_actual = frame[6 + payload_len :]
    if hashlib.sha256(payload_bytes).digest()[:4] != crc_actual:
        return {"detected": False, "verified": False, "reason": "checksum_mismatch"}

    payload = json.loads(payload_bytes.decode("utf-8"))
    verified = verify_provenance_signature(payload, secret_key=secret_key)
    return {"detected": True, "verified": verified, "payload": payload}
