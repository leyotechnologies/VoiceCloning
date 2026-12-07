#!/usr/bin/env python3
"""Portable OmniVoice cloud-GPU benchmark script (Colab T4 / Kaggle P100 / A100)."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import torch
from omnivoice import OmniVoice


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark OmniVoice speed and VRAM on any CUDA GPU.")
    parser.add_argument("--model", default="models/OmniVoice", help="Local model dir or HuggingFace repo ID")
    parser.add_argument("--ref", default="test_samples/librispeech/reference.wav", help="Reference WAV path")
    parser.add_argument("--ref-text", default=None, help="Optional transcript of reference WAV")
    parser.add_argument("--out", default="cloud_benchmark.json", help="Output JSON summary path")
    args = parser.parse_args()

    device = "cuda:0" if torch.cuda.is_available() else "cpu"
    dtype = torch.float16 if device.startswith("cuda") else torch.float32
    gpu_name = torch.cuda.get_device_name(0) if torch.cuda.is_available() else "CPU"

    t_load0 = time.perf_counter()
    model = OmniVoice.from_pretrained(args.model, torch_dtype=dtype, device_map=device)
    load_s = time.perf_counter() - t_load0

    text = "Technology is changing the way we communicate, learn, and explore the world."
    results = []
    with torch.inference_mode():
        t_p0 = time.perf_counter()
        prompt = model.create_voice_clone_prompt(ref_audio=args.ref, ref_text=args.ref_text, preprocess_prompt=True)
        prompt_s = time.perf_counter() - t_p0
        for steps in (8, 16, 24, 32):
            if torch.cuda.is_available():
                torch.cuda.reset_peak_memory_stats()
            t_g0 = time.perf_counter()
            audio = model.generate(text=text, voice_clone_prompt=prompt, language="English", num_step=steps)
            gen_s = time.perf_counter() - t_g0
            dur_s = len(audio[0]) / 24000.0
            peak_gb = torch.cuda.max_memory_allocated() / 1024**3 if torch.cuda.is_available() else 0.0
            results.append({
                "num_step": steps,
                "gen_s": round(gen_s, 3),
                "audio_dur_s": round(dur_s, 3),
                "rtf": round(gen_s / max(dur_s, 1e-6), 4),
                "peak_vram_gb": round(peak_gb, 3),
            })

    summary = {"gpu": gpu_name, "load_s": round(load_s, 3), "prompt_s": round(prompt_s, 3), "runs": results}
    Path(args.out).write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
