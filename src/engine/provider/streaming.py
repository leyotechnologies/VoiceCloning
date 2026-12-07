"""Clause/sentence streaming text chunker (Tamil + English) and WAV crossfade joiner (T4.1, T4.4)."""

from __future__ import annotations

import io
import re
from typing import List

import numpy as np
import soundfile as sf

# Sentence & clause boundaries aware of English punctuation, Tamil/Indic danda, and commas
_CLAUSE_SPLIT_RE = re.compile(r"(?<=[.!?।\n,;:])\s+")


def split_text_for_streaming(
    text: str,
    first_chunk_max_chars: int = 90,
    max_chunk_chars: int = 220,
) -> List[str]:
    """Split text into natural clauses, keeping the first chunk short to minimize TTFA."""
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if not cleaned:
        return []

    raw_clauses = [c.strip() for c in _CLAUSE_SPLIT_RE.split(cleaned) if c.strip()]
    # Subdivide any single clause that exceeds max_chunk_chars on word boundaries
    pieces: List[str] = []
    for idx, clause in enumerate(raw_clauses):
        cap = first_chunk_max_chars if (idx == 0 and not pieces) else max_chunk_chars
        if len(clause) <= cap:
            pieces.append(clause)
            continue
        words = clause.split()
        cur: List[str] = []
        for w in words:
            cur_len = sum(len(x) + 1 for x in cur) + len(w)
            active_cap = first_chunk_max_chars if not pieces else max_chunk_chars
            if cur and cur_len > active_cap:
                pieces.append(" ".join(cur))
                cur = [w]
            else:
                cur.append(w)
        if cur:
            pieces.append(" ".join(cur))

    # Merge tiny trailing punctuation/word fragments into previous chunk (except chunk 0)
    merged: List[str] = []
    for piece in pieces:
        if len(merged) >= 1 and len(piece) < 12 and len(merged[-1]) + len(piece) + 1 <= max_chunk_chars:
            merged[-1] = f"{merged[-1]} {piece}"
        else:
            merged.append(piece)
    return merged


def crossfade_wav_chunks(wav_chunks: List[bytes], crossfade_ms: float = 40.0) -> bytes:
    """Concatenate 24 kHz mono PCM-16 WAV chunks cleanly with linear crossfade (T4.4)."""
    if not wav_chunks:
        return b""
    if len(wav_chunks) == 1:
        return wav_chunks[0]

    arrays: List[np.ndarray] = []
    target_sr = 24000
    for raw in wav_chunks:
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
