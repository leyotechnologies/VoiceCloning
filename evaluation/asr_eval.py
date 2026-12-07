"""Offline ASR evaluation helper (Whisper large-v3, Whisper large-v3-turbo, SenseVoice check)."""

from __future__ import annotations

import json
from pathlib import Path
import time
from typing import Any, Dict, List

import soundfile as sf
import torch
from transformers import pipeline as hf_pipeline

from evaluation.metrics import compute_text_accuracy


def transcribe_whisper(
    model_id: str, audio_path: str, language: str = "tamil", local_files_only: bool = True
) -> Dict[str, Any]:
    from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor

    device = "cuda:0" if torch.cuda.is_available() else "cpu"
    dtype = torch.float16 if device.startswith("cuda") else torch.float32
    t0 = time.perf_counter()
    processor = AutoProcessor.from_pretrained(model_id, local_files_only=local_files_only)
    model = AutoModelForSpeechSeq2Seq.from_pretrained(
        model_id, dtype=dtype, local_files_only=local_files_only
    ).to(device)
    load_s = time.perf_counter() - t0
    wav, sr = sf.read(audio_path, dtype="float32")
    if wav.ndim > 1:
        wav = wav.mean(axis=1)
    if sr != 16000:
        import torchaudio
        wav = torchaudio.functional.resample(torch.from_numpy(wav), orig_freq=sr, new_freq=16000).numpy()
    t1 = time.perf_counter()
    inputs = processor(wav, sampling_rate=16000, return_tensors="pt").to(device, dtype=dtype)
    forced_ids = processor.get_decoder_prompt_ids(language=language, task="transcribe")
    with torch.inference_mode():
        pred_ids = model.generate(**inputs, forced_decoder_ids=forced_ids, max_new_tokens=256)
    text = processor.batch_decode(pred_ids, skip_special_tokens=True)[0].strip()
    infer_s = time.perf_counter() - t1
    del model, processor
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
    return {"model": model_id, "text": text, "load_s": round(load_s, 3), "infer_s": round(infer_s, 3)}


def check_sensevoice_status() -> Dict[str, Any]:
    """Document/verify whether FunASR SenseVoiceSmall can initialize offline."""
    try:
        from funasr import AutoModel

        AutoModel(model="iic/SenseVoiceSmall", trust_remote_code=False, disable_update=True)
        return {"available": True, "reason": "Initialized cleanly"}
    except Exception as exc:
        return {"available": False, "reason": f"{type(exc).__name__}: {exc}"}


def run_benchmark(samples: List[Dict[str, str]], out_json: Path) -> Dict[str, Any]:
    results = []
    for sample in samples:
        row: Dict[str, Any] = {"audio": sample["audio"], "language": sample["language"], "reference": sample["text"], "candidates": []}
        for model_id in ("openai/whisper-large-v3", "openai/whisper-large-v3-turbo"):
            res = transcribe_whisper(model_id, sample["audio"], language=sample["language"])
            acc = compute_text_accuracy(sample["text"], res["text"])
            res.update(acc)
            row["candidates"].append(res)
        results.append(row)
    payload = {"sensevoice_offline_check": check_sensevoice_status(), "samples": results}
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return payload
