"""Strict RIFF/WAVE magic-byte and chunk-integrity validation helpers."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import struct
from typing import Any, Dict, Optional, Tuple

from engine.exceptions.errors import InvalidInputError

WAV_FORMAT_PCM = 1
WAV_FORMAT_IEEE_FLOAT = 3
WAV_FORMAT_ULAW = 7


@dataclass(frozen=True)
class WavValidationResult:
    """Parsed and verified metadata from a RIFF/WAVE payload."""

    valid: bool
    audio_format: int
    channels: int
    sample_rate: int
    bits_per_sample: int
    num_frames: int
    duration_s: float
    byte_size: int
    data_offset: int
    data_size: int
    sha256: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def validate_wav_bytes(
    data: bytes,
    *,
    allowed_formats: Tuple[int, ...] = (WAV_FORMAT_PCM,),
    allowed_sample_rates: Optional[Tuple[int, ...]] = None,
    allowed_channels: Optional[Tuple[int, ...]] = None,
    allowed_bits_per_sample: Optional[Tuple[int, ...]] = None,
    min_duration_s: float = 0.0,
    max_duration_s: Optional[float] = None,
    max_bytes: Optional[int] = None,
) -> WavValidationResult:
    """Strictly validate RIFF/WAVE magic bytes, fmt/data chunks, and audio bounds."""
    if not isinstance(data, (bytes, bytearray)):
        raise InvalidInputError(f"WAV payload must be bytes, got {type(data).__name__}.")
    raw = bytes(data)
    if not raw:
        raise InvalidInputError("WAV payload is empty.")
    if max_bytes is not None and len(raw) > max_bytes:
        raise InvalidInputError(f"WAV payload size {len(raw)} exceeds maximum {max_bytes} bytes.")
    if len(raw) < 44:
        raise InvalidInputError("Payload too small to be a valid RIFF/WAVE file (< 44 bytes).")

    if raw[:4] != b"RIFF" or raw[8:12] != b"WAVE":
        raise InvalidInputError("Invalid WAV magic bytes (expected RIFF....WAVE header).")

    (riff_size,) = struct.unpack_from("<I", raw, 4)
    if riff_size < 36:
        raise InvalidInputError(f"Corrupt RIFF chunk size ({riff_size} < 36).")
    if len(raw) < riff_size + 8:
        raise InvalidInputError(
            f"Truncated RIFF/WAVE payload: declared {riff_size + 8} bytes, received {len(raw)} bytes."
        )

    riff_end = riff_size + 8
    pos = 12
    fmt_chunk: Optional[bytes] = None
    data_offset: Optional[int] = None
    data_size: Optional[int] = None

    while pos + 8 <= riff_end:
        chunk_id = raw[pos : pos + 4]
        (chunk_size,) = struct.unpack_from("<I", raw, pos + 4)
        chunk_data_start = pos + 8
        chunk_data_end = chunk_data_start + chunk_size
        if chunk_data_end > len(raw):
            raise InvalidInputError(
                f"Truncated WAV subchunk {chunk_id!r}: declared {chunk_size} bytes past EOF."
            )

        if chunk_id == b"fmt " and fmt_chunk is None:
            fmt_chunk = raw[chunk_data_start:chunk_data_end]
        elif chunk_id == b"data" and data_offset is None:
            data_offset = chunk_data_start
            data_size = chunk_size

        # RIFF subchunks are padded to an even byte boundary
        pos = chunk_data_end + (chunk_size & 1)

    if fmt_chunk is None or len(fmt_chunk) < 16:
        raise InvalidInputError("Missing or truncated 'fmt ' subchunk in WAV header.")
    if data_offset is None or data_size is None or data_size == 0:
        raise InvalidInputError("Missing or empty 'data' subchunk in WAV payload.")

    audio_format, channels, sample_rate, _byte_rate, block_align, bits_per_sample = struct.unpack_from(
        "<HHIIHH", fmt_chunk, 0
    )
    if channels < 1 or sample_rate < 1 or bits_per_sample == 0 or block_align == 0:
        raise InvalidInputError("Invalid WAV format metadata (zero channels, sample rate, or bit depth).")
    if bits_per_sample % 8 == 0 and block_align != channels * (bits_per_sample // 8):
        raise InvalidInputError(
            f"Inconsistent WAV block_align {block_align} for {channels}ch @ {bits_per_sample}-bit."
        )
    if allowed_formats and audio_format not in allowed_formats:
        raise InvalidInputError(
            f"Unsupported WAV audio_format={audio_format}; expected one of {allowed_formats}."
        )
    if allowed_channels is not None and channels not in allowed_channels:
        raise InvalidInputError(f"Unsupported WAV channel count {channels}; expected {allowed_channels}.")
    if allowed_sample_rates is not None and sample_rate not in allowed_sample_rates:
        raise InvalidInputError(
            f"Unsupported WAV sample_rate={sample_rate}; expected {allowed_sample_rates}."
        )
    if allowed_bits_per_sample is not None and bits_per_sample not in allowed_bits_per_sample:
        raise InvalidInputError(
            f"Unsupported WAV bits_per_sample={bits_per_sample}; expected {allowed_bits_per_sample}."
        )
    if data_size % block_align != 0:
        raise InvalidInputError(
            f"Corrupt WAV data chunk: byte size {data_size} is not a multiple of block_align {block_align}."
        )

    num_frames = data_size // block_align
    if num_frames <= 0:
        raise InvalidInputError("WAV data chunk contains zero audio frames.")

    duration_s = round(num_frames / float(sample_rate), 6)
    if duration_s < min_duration_s:
        raise InvalidInputError(f"WAV duration {duration_s:.3f}s is below minimum {min_duration_s:.3f}s.")
    if max_duration_s is not None and duration_s > max_duration_s:
        raise InvalidInputError(f"WAV duration {duration_s:.3f}s exceeds maximum {max_duration_s:.3f}s.")

    return WavValidationResult(
        valid=True,
        audio_format=int(audio_format),
        channels=int(channels),
        sample_rate=int(sample_rate),
        bits_per_sample=int(bits_per_sample),
        num_frames=int(num_frames),
        duration_s=duration_s,
        byte_size=len(raw),
        data_offset=int(data_offset),
        data_size=int(data_size),
        sha256=hashlib.sha256(raw).hexdigest(),
    )


def is_valid_wav_bytes(data: bytes, **kwargs: Any) -> bool:
    """Boolean wrapper around validate_wav_bytes()."""
    try:
        validate_wav_bytes(data, **kwargs)
        return True
    except InvalidInputError:
        return False
