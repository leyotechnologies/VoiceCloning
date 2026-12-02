# STEP 16 PHASE 4: OMNIVOICE INTEGRATION PLAN

## Executive Summary
This plan outlines the steps required to integrate real OmniVoice inference into the `OmniVoiceAdapter`. The adapter currently uses placeholder logic. This audit confirms the feasibility of integration based on existing successful experiment scripts.

**NO MODEL INFERENCE OR AUDIO GENERATION WAS PERFORMED DURING THIS AUDIT.**

## 1. Exact API Findings
Inspecting `omnivoice` package:
- **`OmniVoice.from_pretrained`**: Standard HuggingFace-like API, used with `device_map="cuda:0"` and `torch_dtype=torch.float16`.
- **`create_voice_clone_prompt(ref_audio, ref_text=None, preprocess_prompt=True)`**: Successfully creates a `VoiceClonePrompt` required for cloning.
- **`generate`**:
    - `text`: Input text.
    - `voice_clone_prompt`: Created via `create_voice_clone_prompt`.
    - `language`: Required for cross-lingual synthesis.
    - Returns `list[numpy.ndarray]`.

## 2. Existing Successful Experiment Workflow
The `run_zero_shot_clone.py` script follows this workflow:
1. Load model (`OmniVoice.from_pretrained`) with `torch_dtype=torch.float16`, `device_map="cuda:0"`.
2. Create prompt (`model.create_voice_clone_prompt`) using reference file path.
3. Call `model.generate` with `text`, `voice_clone_prompt`, and `language` string.
4. Extract array (index 0), save with `soundfile.write` at 24000 Hz.

## 3. Required Adapter Changes
1. **Model Loading**: Initialize `OmniVoice` model on first use (lazy loading in `synthesize` or `__init__`).
2. **`_run_inference` Implementation**:
    - Replace placeholder dummy tensor with `model.generate(...)` call.
    - Pass `voice_profile` parameters correctly.
    - Map `params` (if any, though `OmniVoiceAdapter` currently rejects `speed`/`emotion`).
3. **Audio Output**: Pass `model.generate` output (numpy array) to `AudioContract.normalize`.

## 4. CPU Compatibility Assessment
- **Status**: **UNCERTAIN**.
- The `OmniVoice` library is designed around `torch` and `cuda` (based on `device_map="cuda:0"` usage in experiment scripts).
- There is no explicit indication of CPU inference support in the API methods (`cpu()` method exists on base `torch.nn.Module`, but that doesn't guarantee model-specific CPU support).
- **Recommendation**: Do not assume CPU support. If `cuda` is unavailable, `OmniVoiceAdapter` should raise a `ResourceExhaustedError` rather than attempt dummy CPU fallback, unless explicitly verified.

## 5. GPU Memory and OOM Considerations
- `OmniVoice` loads a substantial model.
- `ResourceMonitor` check must continue to run *before* model load/inference.
- OOM recovery logic (`_purge_gpu_references` and `torch.cuda.empty_cache()`) is essential.

## 6. AudioContract Integration
- `AudioContract.normalize` takes `torch.Tensor` and `original_sr`.
- `model.generate` returns `numpy.ndarray`.
- **Action**: Convert numpy output to `torch.Tensor` before passing to `AudioContract.normalize`.

## 7. Risks and Minimal Implementation Sequence
- **Risk**: Model loading can consume significant VRAM, potentially triggering OOM before inference even starts.
- **Implementation Sequence**:
    1. Lazy-load model in `OmniVoiceAdapter`.
    2. Update `_run_inference` to call real `model.generate`.
    3. Update `_run_cpu_fallback` to raise `ResourceExhaustedError` (or safely handle CPU load if verified).
    4. Validate inference workflow in a temporary test environment with a subset of real weights.

---
*Audit Reference: OmniVoice v0.2.1 package inspection, `run_zero_shot_clone.py` experiment script.*
*Date: 2026-11-29*
*Co-Authored-By: Claude Opus 4.5 <noreply@anthropic.com>*
*🤖 Generated with [Claude Code](https://claude.com/claude-code)*
