"""VOXORA audio contract, formats, QC, validation, stitching, and watermarking package."""

from engine.audio.contract import AudioContract
from engine.audio.formats import SUPPORTED_EXPORT_FORMATS, export_audio_format, normalize_loudness
from engine.audio.qc import AudioQCResult, check_enrollment_quality, compute_audio_qc, load_waveform_array
from engine.audio.stitcher import (
    StitchClip,
    StitchedSegment,
    StitchManifest,
    stitch_clips_with_manifest,
    stitch_wav_clips,
    write_stitched_bundle,
)
from engine.audio.validation import (
    WAV_FORMAT_IEEE_FLOAT,
    WAV_FORMAT_PCM,
    WAV_FORMAT_ULAW,
    WavValidationResult,
    is_valid_wav_bytes,
    validate_wav_bytes,
)
from engine.audio.watermark import (
    build_provenance_metadata,
    detect_watermark,
    embed_watermark,
    verify_provenance_signature,
)

__all__ = [
    "AudioContract",
    "AudioQCResult",
    "SUPPORTED_EXPORT_FORMATS",
    "StitchClip",
    "StitchManifest",
    "StitchedSegment",
    "WAV_FORMAT_IEEE_FLOAT",
    "WAV_FORMAT_PCM",
    "WAV_FORMAT_ULAW",
    "WavValidationResult",
    "build_provenance_metadata",
    "check_enrollment_quality",
    "compute_audio_qc",
    "detect_watermark",
    "embed_watermark",
    "export_audio_format",
    "is_valid_wav_bytes",
    "load_waveform_array",
    "normalize_loudness",
    "stitch_clips_with_manifest",
    "stitch_wav_clips",
    "validate_wav_bytes",
    "verify_provenance_signature",
    "write_stitched_bundle",
]
