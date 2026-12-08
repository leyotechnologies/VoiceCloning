"""Clause/sentence streaming text chunker (Tamil + English), pacing, and WAV crossfade joiner (T4.1, T4.4)."""

from __future__ import annotations

from dataclasses import dataclass
import io
import re
from typing import List, Tuple
import wave

import numpy as np
import soundfile as sf

# Common abbreviations that must not trigger mid-phrase sentence splits
_ABBREV_RE = re.compile(
    r"\b(Dr|Mr|Mrs|Ms|Prof|Sr|Jr|St|Rs|vs|etc|No|Fig|e\.g|i\.e)\.",
    re.IGNORECASE,
)
_SENTENCE_END_RE = re.compile(r"[.!?।\u2026]+[\"'”’)\]]*$")
_CLAUSE_END_RE = re.compile(r"[,;:—–]+[\"'”’)\]]*$|--$")
_BOUNDARY_SUB_RE = re.compile(
    r"([.!?।\u2026]+[\"'”’)\]]*|[,;:])\s+|\s+(—|–|--)\s+"
)
_HAS_SPEECH_RE = re.compile(r"[A-Za-z0-9\u0B80-\u0BFF]")
_DOT_SENTINEL = "\uE000"
_SPLIT_SENTINEL = "\uE001"


@dataclass(frozen=True)
class StreamingChunk:
    """Single planned streaming synthesis chunk with trailing pacing metadata."""

    text: str
    boundary: str  # "sentence" | "clause" | "newline" | "none"
    pause_after_ms: float


def _protect_abbreviations(text: str) -> str:
    return _ABBREV_RE.sub(lambda m: m.group(0)[:-1] + _DOT_SENTINEL, text)


def _restore_abbreviations(text: str) -> str:
    return text.replace(_DOT_SENTINEL, ".")


def _subdivide_piece(piece: str, cap: int) -> List[str]:
    if len(piece) <= cap:
        return [piece]
    words = piece.split()
    out: List[str] = []
    cur: List[str] = []
    for word in words:
        if len(word) > cap:
            if cur:
                out.append(" ".join(cur))
                cur = []
            for start in range(0, len(word), cap):
                out.append(word[start : start + cap])
            continue
        cur_len = sum(len(x) + 1 for x in cur) + len(word)
        if cur and cur_len > cap:
            out.append(" ".join(cur))
            cur = [word]
        else:
            cur.append(word)
    if cur:
        out.append(" ".join(cur))
    return out


def _classify_boundary(chunk_text: str, from_newline: bool) -> str:
    if from_newline:
        return "newline"
    if _SENTENCE_END_RE.search(chunk_text):
        return "sentence"
    if _CLAUSE_END_RE.search(chunk_text):
        return "clause"
    return "none"


def _split_clauses_raw(protected_line: str) -> List[str]:
    marked = _BOUNDARY_SUB_RE.sub(
        lambda m: (m.group(1) or f" {m.group(2)}") + _SPLIT_SENTINEL,
        protected_line,
    )
    return [_restore_abbreviations(c.strip()) for c in marked.split(_SPLIT_SENTINEL) if c.strip()]


def plan_streaming_chunks(
    text: str,
    first_chunk_max_chars: int = 90,
    max_chunk_chars: int = 220,
    sentence_pause_ms: float = 160.0,
    clause_pause_ms: float = 80.0,
) -> List[StreamingChunk]:
    """Plan natural clause/sentence chunks and inter-chunk pause durations."""
    raw = (text or "").strip()
    if not raw:
        return []

    first_cap = max(1, int(first_chunk_max_chars))
    later_cap = max(1, int(max_chunk_chars))

    raw_lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in re.split(r"\r?\n+", raw)]
    raw_lines = [ln for ln in raw_lines if ln]
    if not raw_lines:
        return []

    # Pair each clause piece with whether it sits at the end of an explicit newline block
    pieces: List[Tuple[str, bool]] = []
    for line in raw_lines:
        protected = _protect_abbreviations(line)
        clauses = _split_clauses_raw(protected)
        for c_idx, clause in enumerate(clauses):
            is_line_end = c_idx == len(clauses) - 1
            cap = first_cap if not pieces else later_cap
            sub_parts = _subdivide_piece(clause, cap)
            for s_idx, part in enumerate(sub_parts):
                pieces.append((part, is_line_end and (s_idx == len(sub_parts) - 1)))

    # Merge pure-punctuation or tiny same-line trailing fragments safely
    merged: List[Tuple[str, bool]] = []
    for piece, ends_line in pieces:
        if not _HAS_SPEECH_RE.search(piece):
            if merged:
                prev_text, _ = merged[-1]
                merged[-1] = (f"{prev_text}{piece}", ends_line)
            continue

        if merged:
            prev_text, prev_ends_line = merged[-1]
            active_cap = first_cap if len(merged) == 1 else later_cap
            if (
                not prev_ends_line
                and len(piece) < 12
                and len(prev_text) + len(piece) + 1 <= active_cap
            ):
                merged[-1] = (f"{prev_text} {piece}", ends_line)
                continue
        merged.append((piece, ends_line))

    total = len(merged)
    planned: List[StreamingChunk] = []
    for idx, (chunk_text, ends_line) in enumerate(merged):
        boundary = _classify_boundary(chunk_text, ends_line)
        if idx == total - 1:
            pause = 0.0
        elif boundary in ("sentence", "newline"):
            pause = max(0.0, float(sentence_pause_ms))
        elif boundary == "clause":
            pause = max(0.0, float(clause_pause_ms))
        else:
            pause = 0.0
        planned.append(StreamingChunk(text=chunk_text, boundary=boundary, pause_after_ms=pause))
    return planned


def split_text_for_streaming(
    text: str,
    first_chunk_max_chars: int = 90,
    max_chunk_chars: int = 220,
) -> List[str]:
    """Split text into natural clauses, keeping the first chunk short to minimize TTFA."""
    return [
        chunk.text
        for chunk in plan_streaming_chunks(
            text,
            first_chunk_max_chars=first_chunk_max_chars,
            max_chunk_chars=max_chunk_chars,
        )
    ]


def append_silence_wav(wav_bytes: bytes, silence_ms: float) -> bytes:
    """Append exact PCM silence padding to a WAV buffer for natural clause/sentence pacing."""
    if not wav_bytes or silence_ms <= 0.0:
        return wav_bytes
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        params = wf.getparams()
        raw_frames = wf.readframes(wf.getnframes())
    pad_frames = int(round(params.framerate * (float(silence_ms) / 1000.0)))
    if pad_frames <= 0:
        return wav_bytes
    silence = b"\x00" * (pad_frames * params.nchannels * params.sampwidth)
    out = io.BytesIO()
    with wave.open(out, "wb") as wf_out:
        wf_out.setparams(params)
        wf_out.writeframes(raw_frames + silence)
    return out.getvalue()


def crossfade_wav_chunks(wav_chunks: List[bytes], crossfade_ms: float = 40.0) -> bytes:
    """Concatenate 24 kHz mono PCM-16 WAV chunks cleanly with linear crossfade (T4.4)."""
    valid_chunks = [c for c in wav_chunks if c]
    if not valid_chunks:
        return b""
    if len(valid_chunks) == 1:
        return valid_chunks[0]

    arrays: List[np.ndarray] = []
    target_sr = 24000
    for raw in valid_chunks:
        data, sr = sf.read(io.BytesIO(raw), dtype="float32")
        if data.ndim > 1:
            data = np.mean(data, axis=1)
        target_sr = sr
        arrays.append(data)

    fade_samples = int(target_sr * (crossfade_ms / 1000.0))
    combined = arrays[0]
    for nxt in arrays[1:]:
        overlap = min(fade_samples, len(combined) // 4, len(nxt) // 4)
        if overlap > 1:
            fade_out = np.linspace(1.0, 0.0, overlap, dtype=np.float32)
            fade_in = np.linspace(0.0, 1.0, overlap, dtype=np.float32)
            tail = combined[-overlap:] * fade_out + nxt[:overlap] * fade_in
            combined = np.concatenate([combined[:-overlap], tail, nxt[overlap:]])
        else:
            combined = np.concatenate([combined, nxt])

    buf = io.BytesIO()
    sf.write(buf, np.clip(combined, -1.0, 1.0), target_sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()
