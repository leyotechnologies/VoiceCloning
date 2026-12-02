# OmniVoice Speed & VRAM Benchmark (`SPEED_BENCHMARK.md`)

**Date:** 2026-12-02  
**Hardware:** NVIDIA GeForce RTX 4050 Laptop GPU (`5.997 GiB` = `6141 MiB` total VRAM)  
**Software:** Python `3.11.9`, `torch==2.8.0+cu128`, `omnivoice==0.2.1` (`float16`, `cuda:0`)  
**Raw Data:** [speed_benchmark.json](file:///D:/Claude/VOXORA/docs/experiments/speed_benchmark.json)

---

## 1. Root Cause Diagnosis (Why RTF Hit 5.4–6.1 Earlier)

Inspecting `omnivoice.models.omnivoice.OmniVoice` and running controlled A/B measurements (`seed=42`, Exp 001 text & `reference.wav`) revealed:

1. **Missing `torch.inference_mode()` inside `OmniVoice`:** `OmniVoice.create_voice_clone_prompt()` and `OmniVoice.generate()` execute with `torch.is_grad_enabled() == True`. `audio_tokenizer.encode()` retained a **~3.46 GB** autograd activation graph, spiking process VRAM from `1.892 GB` (weights) to **`5.733 GB` allocated / `5.814 GB` reserved** during prompt creation.
2. **Windows WDDM Shared-Memory Spillover:** Because `5.814 GB` reserved + Windows desktop VRAM (`~0.69–1.36 GB`) exceeds the `5.997 GiB` physical VRAM ceiling, PyTorch buffers overflowed into **Windows Shared GPU Memory (system RAM over PCIe)**, slowing subsequent `generate()` execution to **RTF 5.43–6.15** whenever desktop VRAM usage was `>= ~0.7 GB` (vs `RTF_gen = 0.72–0.81` only when desktop idle usage happened to drop to `~284 MiB`).

### Hypothesis Isolation (`num_step=32`, `14.53 s` reference, `10.96 s` output)

| Hypothesis Tested | Prompt Time | Gen Time | RTF (Gen) | Peak Alloc | Peak Res | `nvidia-smi` Used / Total |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **No `inference_mode` (FP16)** | `1.367 s` | `5.640 s` | `0.515` | `5.733 GB` | `5.814 GB` | `5733 / 6141 MiB` (WDDM edge) |
| **With `torch.inference_mode()` (FP16)** | **`0.061 s`** | **`4.223 s`** | **`0.385`** | **`2.274 GB`** | **`2.309 GB`** | **`2847 / 6141 MiB`** |
| **With `inference_mode()`, NO `empty_cache()`** | *(cached)* | `4.215 s` | `0.385` | `2.126 GB` | `2.404 GB` | `2847 / 6141 MiB` |
| **FP32 with `torch.inference_mode()`** | `0.074 s` | `11.912 s` | `1.087` | `4.201 GB` | `4.279 GB` | `4789 / 6141 MiB` |

**Smallest Fix Applied:** Wrap `_run_inference` prompt creation and generation in `with torch.inference_mode():` inside [omnivoice.py](file:///D:/Claude/VOXORA/src/engine/provider/omnivoice.py) (plus prompt caching added in Part C).

---

## 2. Benchmark Matrix: `num_step` × `reference length` (`torch.inference_mode()`, `fp16`, `seed=42`)

Target text: *"Technology is changing the way we communicate, learn, and explore the world. Every new discovery gives us another opportunity to create something meaningful."*  
Speaker similarity: `microsoft/wavlm-base-plus-sv` vs full `reference.wav`; WER/CER: `openai/whisper-large-v3` (`local_files_only=True`).

| Ref Length | `num_step` | Prompt Time | Gen Time | Audio Dur | RTF (Gen) | RTF (Total) | Peak Alloc | Peak Res | `nvidia-smi` Used | WavLM-SV Sim | WER | CER |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `5.0 s` | `8` | `0.379 s` | `1.586 s` | `11.53 s` | `0.138` | `0.170` | `2.056 GB` | `2.258 GB` | `2842 MiB` | `0.9701` | `0.0435` | `0.0131` |
| `5.0 s` | `16` | `0.042 s` | `2.432 s` | `11.53 s` | `0.211` | `0.215` | `2.056 GB` | `2.258 GB` | `2842 MiB` | `0.9744` | `0.0435` | `0.0261` |
| `5.0 s` | `24` | `0.038 s` | `2.877 s` | `11.63 s` | `0.247` | `0.251` | `2.056 GB` | `2.258 GB` | `2846 MiB` | `0.9821` | `0.0435` | `0.0131` |
| `5.0 s` | `32` | `0.040 s` | `3.197 s` | `11.51 s` | `0.278` | `0.281` | `2.056 GB` | `2.258 GB` | `2845 MiB` | `0.9810` | `0.0435` | `0.0131` |
| `10.0 s` | `8` | `0.130 s` | `1.425 s` | `11.39 s` | `0.125` | `0.137` | `2.146 GB` | `2.252 GB` | `2837 MiB` | `0.9930` | `0.0435` | `0.0458` |
| `10.0 s` | `16` | `0.043 s` | `2.926 s` | `11.33 s` | `0.258` | `0.262` | `2.146 GB` | `2.252 GB` | `2837 MiB` | `0.9897` | `0.0000` | `0.0000` |
| `10.0 s` | `24` | `0.044 s` | `3.449 s` | `11.23 s` | `0.307` | `0.311` | `2.146 GB` | `2.252 GB` | `2837 MiB` | `0.9874` | `0.0000` | `0.0000` |
| `10.0 s` | `32` | `0.046 s` | `3.775 s` | `11.21 s` | `0.337` | `0.341` | `2.146 GB` | `2.252 GB` | `2837 MiB` | `0.9918` | `0.0000` | `0.0000` |
| `14.53 s` | `8` | `0.109 s` | `2.053 s` | `11.14 s` | `0.184` | `0.194` | `2.274 GB` | `2.316 GB` | `2931 MiB` | `0.9904` | `0.0000` | `0.0000` |
| `14.53 s` | `16` | `0.053 s` | `3.349 s` | `11.16 s` | `0.300` | `0.305` | `2.274 GB` | `2.316 GB` | `2928 MiB` | `0.9923` | `0.0000` | `0.0000` |
| `14.53 s` | `24` | `0.051 s` | `3.806 s` | `10.94 s` | `0.348` | `0.353` | `2.274 GB` | `2.316 GB` | `2921 MiB` | `0.9853` | `0.0000` | `0.0000` |
| `14.53 s` | `32` | `0.048 s` | `4.609 s` | `10.96 s` | `0.421` | `0.425` | `2.274 GB` | `2.316 GB` | `2915 MiB` | `0.9880` | `0.0000` | `0.0000` |

**Findings:**
- Best RTF on RTX 4050 (`5.997 GiB`) is **`0.125–0.425`** (well below `2.0`, so cloud fallback scripts are not triggered by A.4, though non-streaming latency is still batch synthesis of ~1.5–4.6 s + ~4 s cold model load).
- `10 s` reference + `num_step=16` (`RTF_total=0.262`, `peak_alloc=2.146 GB`, `SIM=0.9897`, `WER=0.0`) or `num_step=32` (`RTF_total=0.341`, `SIM=0.9918`, `WER=0.0`) fits comfortably inside `6 GB` VRAM with `>3.0 GB` free VRAM remaining.
- Note on `5.0 s` slice: slicing mid-word caused Whisper's prompt transcript to include a truncated word (`"begay"`), leading to a 1-word artifact at the start of synthesis (`WER = 0.0435`). Reference trimming should align to speech pauses/word boundaries.
