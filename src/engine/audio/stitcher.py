"""Multi-clip WAV stitching, normalization/watermarking, and JSON manifest builder."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

import numpy as np
import soundfile as sf
import torch
import torchaudio

from engine.audio.formats import normalize_loudness
from engine.audio.validation import WAV_FORMAT_IEEE_FLOAT, WAV_FORMAT_PCM, validate_wav_bytes
from engine.audio.watermark import embed_watermark
from engine.exceptions.errors import InvalidInputError


@dataclass(frozen=True)
class StitchClip:
    """Input clip descriptor for multi-clip stitching."""

    wav_bytes: Optional[bytes] = None
    path: Optional[Union[str, Path]] = None
    clip_id: Optional[str] = None
    text: Optional[str] = None
    speaker: Optional[str] = None
    pause_after_ms: Optional[float] = None


@dataclass(frozen=True)
class StitchedSegment:
    """Timeline entry for a single stitched audio clip."""

    index: int
    clip_id: str
    text: Optional[str]
    speaker: Optional[str]
    start_s: float
    end_s: float
    duration_s: float
    gap_after_ms: float
    input_sample_rate: int
    input_sha256: str


@dataclass
class StitchManifest:
    """Structured manifest describing a stitched multi-clip WAV bundle."""

    schema_version: str
    created_at: str
    sample_rate: int
    channels: int
    bits_per_sample: int
    clip_count: int
    total_duration_s: float
    total_samples: int
    output_sha256: str
    provenance: Optional[Dict[str, Any]]
    segments: List[StitchedSegment]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=False)


def _coerce_clip(item: Any, idx: int) -> Tuple[bytes, str, Optional[str], Optional[str], Optional[float]]:
    if isinstance(item, (bytes, bytearray)):
        return bytes(item), f"clip_{idx:03d}", None, None, None
    if isinstance(item, (str, Path)):
        p = Path(item)
        if p.is_symlink() or not p.is_file():
            raise InvalidInputError(f"Clip {idx} file not found or invalid: {p}")
        return p.read_bytes(), p.stem, None, None, None
    if isinstance(item, StitchClip):
        raw = item.wav_bytes
        if raw is None and item.path is not None:
            p = Path(item.path)
            if p.is_symlink() or not p.is_file():
                raise InvalidInputError(f"Clip {idx} file not found or invalid: {p}")
            raw = p.read_bytes()
        if raw is None:
            raise InvalidInputError(f"Clip {idx} is missing both wav_bytes and path.")
        cid = item.clip_id or (Path(item.path).stem if item.path else f"clip_{idx:03d}")
        return bytes(raw), cid, item.text, item.speaker, item.pause_after_ms
    if isinstance(item, dict):
        raw = item.get("wav_bytes")
        if raw is None and item.get("path") is not None:
            p = Path(item["path"])
            if p.is_symlink() or not p.is_file():
                raise InvalidInputError(f"Clip {idx} file not found or invalid: {p}")
            raw = p.read_bytes()
        if raw is None:
            raise InvalidInputError(f"Clip {idx} dict is missing 'wav_bytes' or 'path'.")
        cid = str(item.get("clip_id") or item.get("id") or f"clip_{idx:03d}")
        pause = item.get("pause_after_ms")
        return (
            bytes(raw),
            cid,
            item.get("text"),
            item.get("speaker"),
            float(pause) if pause is not None else None,
        )
    raise InvalidInputError(f"Unsupported clip input type at index {idx}: {type(item).__name__}.")


def _apply_edge_ramp(mono: np.ndarray, sample_rate: int, ramp_ms: float) -> np.ndarray:
    if ramp_ms <= 0.0 or mono.size < 4:
        return mono
    ramp_samples = min(int(round(sample_rate * (ramp_ms / 1000.0))), mono.size // 4)
    if ramp_samples <= 1:
        return mono
    out = mono.copy()
    ramp = np.linspace(0.0, 1.0, ramp_samples, dtype=np.float32)
    out[:ramp_samples] *= ramp
    out[-ramp_samples:] *= ramp[::-1]
    return out


def stitch_clips_with_manifest(
    clips: Sequence[Union[bytes, str, Path, StitchClip, Dict[str, Any]]],
    *,
    target_sr: int = 24000,
    default_gap_ms: float = 120.0,
    crossfade_ms: float = 10.0,
    normalize_clips: bool = False,
    normalize_output: bool = False,
    target_dbfs: float = -18.0,
    watermark: bool = False,
    profile_id: Optional[str] = None,
    model_version: str = "omnivoice-0.2.1",
    secret_key: Optional[bytes] = None,
) -> Tuple[bytes, StitchManifest]:
    """Validate, resample, stitch multiple WAV clips, and generate a timeline manifest."""
    if not clips:
        raise InvalidInputError("At least one audio clip is required for stitching.")
    if target_sr <= 0:
        raise InvalidInputError("target_sr must be positive.")

    total_clips = len(clips)
    timeline_parts: List[np.ndarray] = []
    segments: List[StitchedSegment] = []
    cursor_samples = 0

    for idx, item in enumerate(clips):
        raw, clip_id, text, speaker, pause_override = _coerce_clip(item, idx)
        try:
            meta = validate_wav_bytes(
                raw,
                allowed_formats=(WAV_FORMAT_PCM, WAV_FORMAT_IEEE_FLOAT),
            )
        except InvalidInputError as exc:
            raise InvalidInputError(f"Clip {idx} ({clip_id}) failed WAV validation: {exc}") from exc

        data, sr = sf.read(io.BytesIO(raw), dtype="float32", always_2d=False)
        mono = data if data.ndim == 1 else np.mean(data, axis=1, dtype=np.float32)
        mono = mono.astype(np.float32, copy=False)

        if int(sr) != int(target_sr):
            tensor = torch.from_numpy(mono)
            mono = torchaudio.functional.resample(tensor, orig_freq=int(sr), new_freq=int(target_sr)).numpy()

        if normalize_clips and mono.size > 0:
            rms = float(np.sqrt(np.mean(np.square(mono))))
            if rms > 1e-7:
                gain = float(10.0 ** ((target_dbfs - 20.0 * np.log10(rms)) / 20.0))
                mono = mono * gain
                peak = float(np.max(np.abs(mono)))
                if peak > 0.98:
                    mono = mono * (0.98 / peak)

        mono = _apply_edge_ramp(mono, target_sr, ramp_ms=crossfade_ms)

        start_s = round(cursor_samples / float(target_sr), 6)
        clip_samples = int(mono.shape[0])
        duration_s = round(clip_samples / float(target_sr), 6)
        end_s = round((cursor_samples + clip_samples) / float(target_sr), 6)

        is_last = idx == total_clips - 1
        gap_ms = 0.0 if is_last else max(0.0, float(pause_override if pause_override is not None else default_gap_ms))
        gap_samples = int(round(target_sr * (gap_ms / 1000.0)))

        timeline_parts.append(mono)
        if gap_samples > 0:
            timeline_parts.append(np.zeros(gap_samples, dtype=np.float32))

        segments.append(
            StitchedSegment(
                index=idx,
                clip_id=clip_id,
                text=text,
                speaker=speaker,
                start_s=start_s,
                end_s=end_s,
                duration_s=duration_s,
                gap_after_ms=round(gap_ms, 3),
                input_sample_rate=meta.sample_rate,
                input_sha256=meta.sha256,
            )
        )
        cursor_samples += clip_samples + gap_samples

    combined = np.concatenate(timeline_parts) if timeline_parts else np.zeros(0, dtype=np.float32)
    buf = io.BytesIO()
    sf.write(buf, np.clip(combined, -1.0, 1.0), target_sr, format="WAV", subtype="PCM_16")
    out_bytes = buf.getvalue()

    if normalize_output:
        out_bytes = normalize_loudness(out_bytes, target_dbfs=target_dbfs)

    provenance: Optional[Dict[str, Any]] = None
    if watermark:
        out_bytes, provenance = embed_watermark(
            out_bytes,
            profile_id=profile_id,
            model_version=model_version,
            secret_key=secret_key,
        )

    total_samples = int(combined.shape[0])
    manifest = StitchManifest(
        schema_version="1.0",
        created_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        sample_rate=int(target_sr),
        channels=1,
        bits_per_sample=16,
        clip_count=total_clips,
        total_duration_s=round(total_samples / float(target_sr), 6),
        total_samples=total_samples,
        output_sha256=hashlib.sha256(out_bytes).hexdigest(),
        provenance=provenance,
        segments=segments,
    )
    return out_bytes, manifest


def stitch_wav_clips(
    clips: Sequence[Union[bytes, str, Path, StitchClip, Dict[str, Any]]],
    **kwargs: Any,
) -> bytes:
    """Convenience helper returning only stitched WAV bytes."""
    wav_bytes, _ = stitch_clips_with_manifest(clips, **kwargs)
    return wav_bytes


def write_stitched_bundle(
    output_wav_path: Union[str, Path],
    clips: Sequence[Union[bytes, str, Path, StitchClip, Dict[str, Any]]],
    *,
    manifest_path: Optional[Union[str, Path]] = None,
    **kwargs: Any,
) -> Tuple[Path, Path, StitchManifest]:
    """Stitch clips and write both the WAV file and its JSON manifest to disk."""
    wav_path = Path(output_wav_path)
    man_path = Path(manifest_path) if manifest_path is not None else wav_path.with_suffix(".manifest.json")
    wav_bytes, manifest = stitch_clips_with_manifest(clips, **kwargs)
    wav_path.parent.mkdir(parents=True, exist_ok=True)
    man_path.parent.mkdir(parents=True, exist_ok=True)
    wav_path.write_bytes(wav_bytes)
    man_path.write_text(manifest.to_json(), encoding="utf-8")
    return wav_path, man_path, manifest
