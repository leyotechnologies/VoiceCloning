# VOXORA — Consent-Enforced Local Voice Cloning Engine

**VOXORA** is a local, consent-enforced zero-shot voice cloning engine and FastAPI HTTP service built on **OmniVoice (`v0.2.1`)**.  
It provides AES-256-GCM encrypted voice profile storage, explicit speaker consent & revocation enforcement, GPU VRAM protection for `6 GB` consumer GPUs, and calibrated speaker-similarity evaluation.

> **Current Verified Milestone:** `stage-1c-verified` (tested on Windows 11, Python `3.11.9`, `torch==2.8.0+cu128`, `NVIDIA GeForce RTX 4050 Laptop GPU` `5.997 GiB` VRAM).

---

## Key Features

- **Voice Cloning Engine (`OmniVoiceAdapter`):**
  - Loads local `OmniVoice` (`models/OmniVoice`, `float16` on `cuda:0`) under `torch.inference_mode()` to avoid autograd graph bloat and Windows WDDM shared-memory spillover.
  - Caches voice-clone prompts per `(profile_id, MODEL_VERSION)` in memory and invalidates immediately upon consent revocation or deletion.
  - Releases temporary Whisper ASR pipelines (`_asr_pipe`) when auto-transcribing unlabeled reference audio so VRAM stays free between requests.
  - Normalizes outputs strictly to **`24 kHz`, mono, 16-bit PCM WAV** (`AudioContract`).
- **Encrypted Profile Manager v2 (`VoiceProfileManager` & `SecureStorage`):**
  - Stores each profile in `storage/profiles/<profile_id>/`: `audio.enc`, `embedding.enc`, `meta.json`, and `consent.json`.
  - Encrypts audio and speaker embeddings with **AES-256-GCM** using `VOXORA_MASTER_KEY` (32-byte base64), unique 12-byte nonces, and `profile_id` as AAD; validates SHA-256 integrity on decryption.
  - Enforces strict profile IDs (`^[A-Za-z0-9_-]{16,64}$`), resolved-path containment, and symlink rejection.
  - Validates reference WAVs: `5.0–60.0 s` duration, `>= 16,000 Hz` sample rate, clipping ratio `<= 1%`, mono/stereo convertible.
  - Tracks explicit consent (`subject_type` ∈ `{"self", "third_party"}`, `statement_version`, `scope`, `granted`) and supports durable revocation (`status="revoked"`, `pending_deletion` retry, and HTTP `403` blocking on `/synthesize`).
  - Records append-only JSONL audit entries (`storage/profiles/audit.jsonl`) without logging raw audio, transcripts, or keys.
- **VRAM Guardrails (`ResourceMonitor`):**
  - Cold-start minimum free VRAM policy (`VOXORA_MIN_FREE_VRAM_GB`, default `2.5 GB`) before loading model weights.
  - Warm-inference minimum free VRAM policy (`VOXORA_MIN_FREE_VRAM_LOADED_GB`, default `0.75 GB`) once `OmniVoice` is already resident in GPU memory.
- **Calibrated Speaker Verification (`evaluation/speaker_sim.py`):**
  - Pretrained `microsoft/wavlm-base-plus-sv` (`WavLMForXVector`) scorer calibrated across 20 LibriSpeech `dev-clean` speakers × 3 utterances and cross-checked with SpeechBrain `spkrec-ecapa-voxceleb`.

---

## Repository Layout

```text
VOXORA/
├── src/
│   ├── api/
│   │   ├── app.py                   # FastAPI application & /profiles, /synthesize, /health routes
│   │   └── gateway.py               # Request validation, SynthesizeRequest, error taxonomy
│   ├── engine/
│   │   ├── audio/contract.py        # 24 kHz mono PCM-16 WAV normalization & checks
│   │   ├── exceptions/errors.py     # VoiceEngineError hierarchy (ConsentError, ResourceExhaustedError, ...)
│   │   ├── monitor/resource.py      # Cold/warm free-VRAM policy checks
│   │   ├── profile/
│   │   │   ├── manager.py           # Profile validation, WavLM-SV embeddings, consent, revocation, audit
│   │   │   └── storage.py           # AES-256-GCM encrypted file store & path hardening
│   │   └── provider/
│   │       ├── base.py              # Abstract VoiceProvider interface
│   │       └── omnivoice.py         # OmniVoice v0.2.1 adapter with inference_mode & prompt cache
│   └── tests/                       # 78 non-GPU unit/HTTP tests + 4 @pytest.mark.gpu tests
├── evaluation/
│   └── speaker_sim.py               # WavLM-SV speaker similarity wrapper
├── scripts/
│   ├── gen_key.py                   # Generate 32-byte base64 VOXORA_MASTER_KEY
│   ├── env_check.py                 # Environment & GPU capability report
│   └── get_librispeech_sample.py    # Reference sample helper
├── docs/
│   ├── experiments/                 # Speed/VRAM benchmark & calibrated Exp 001/002 re-scores
│   └── steps/                       # Historical STEP reports & CORRECTIONS.md audit log
├── experiments/legacy/              # Archived Stage 1 exploratory scripts
├── pyproject.toml                   # Pytest config (excludes `gpu` tests by default)
├── requirements.txt                 # Core runtime dependencies
└── requirements-dev.txt             # Dev/test dependencies (pytest)
```

> **Note on `.gitignore`:** `models/`, `data/`, `outputs/`, `storage/`, `*.wav`, `.venv/`, `keys/`, `*.key`, `*.pem`, and `.env` are excluded from Git.

---

## Quickstart

### 1. Create Environment & Install Dependencies
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt -r requirements-dev.txt
```

### 2. Run Offline Unit & HTTP Tests (No GPU or Models Required)
`pyproject.toml` configures `pytest` with `addopts = "-m 'not gpu'"`, so mocked engine, encryption, consent, validation, and FastAPI HTTP lifecycle tests run directly out-of-the-box:
```powershell
python -m pytest src/tests -v
```
Expected result: **78 passed** (`4 deselected` GPU tests).

### 3. Setup for Real-Model GPU Inference & Server
1. Place `OmniVoice` weights in `models/OmniVoice` and ensure `microsoft/wavlm-base-plus-sv` is cached/available from Hugging Face.
2. Generate a master encryption key (do **not** commit it):
   ```powershell
   python scripts/gen_key.py
   ```
3. Set environment variables before starting the server or GPU tests:
   ```powershell
   $env:VOXORA_MASTER_KEY = "<base64-key-from-gen_key.py>"
   # Optional VRAM policy overrides:
   $env:VOXORA_MIN_FREE_VRAM_GB = "2.5"
   $env:VOXORA_MIN_FREE_VRAM_LOADED_GB = "0.75"
   ```
4. *(Optional)* Place a clean `>= 5 s` mono/stereo reference WAV at `test_samples/librispeech/reference.wav` (used by the real-model GPU integration tests).

### 4. Run Real-Model GPU Integration Tests
```powershell
python -m pytest -m gpu src/tests -v
```
Expected result on CUDA GPU with `models/OmniVoice` and `test_samples/librispeech/reference.wav`: **4 passed** (`78 deselected`).

To run everything via standard `unittest`:
```powershell
python -m unittest discover -s src/tests -v
```

### 5. Start the FastAPI Server
```powershell
uvicorn api.app:app --app-dir src --host 127.0.0.1 --port 8000
```

---

## HTTP API Overview

| Method & Path | Purpose | Notes |
| :--- | :--- | :--- |
| `GET /health` | Service health & VRAM status | Returns `HealthCheckResponse` JSON |
| `POST /profiles` | Register voice profile (multipart) | Fields: `file` (WAV, `5–60 s`, `>= 16 kHz`), `name`, `subject_type` (`self`/`third_party`), `statement_version`, `scope`, optional `notes`, `profile_id`, `reference_text` |
| `GET /profiles` | List stored profiles | Returns metadata summaries (including `status`: `active`/`revoked`) |
| `GET /profiles/{profile_id}` | Get profile metadata | Returns `400` invalid ID, `404` missing |
| `POST /profiles/{profile_id}/revoke` | Revoke consent & delete artifacts | Invalidates prompt cache, deletes `audio.enc` / `embedding.enc`, preserves revoked status & audit log |
| `DELETE /profiles/{profile_id}` | Delete profile artifacts | Retries deletion if artifacts remain (`pending_deletion`) |
| `POST /synthesize` | Clone speech (`audio/wav`) | Body: `{"text", "voice_profile_id", "params"}`. Rejects empty/over-500-char text, `speed`/`emotion` (`400`), revoked consent (`403`), or low VRAM (`429`). |

---

## Verified Benchmarks & Caveats

- **Speed & VRAM (`RTX 4050 5.997 GiB`, `float16`, `torch.inference_mode()`):**
  - Warm generation RTF across `5–14.53 s` references and `num_step` ∈ `{8, 16, 24, 32}`: **`0.125–0.421`** gen (`0.137–0.425` including prompt), peak allocated VRAM **`2.056–2.274 GB`**. See [`docs/experiments/SPEED_BENCHMARK.md`](docs/experiments/SPEED_BENCHMARK.md).
  - Non-streaming TTFA (`supports_streaming() == False`) on a ~`3.7 s` utterance: **`~2.32 s`** (warm cached prompt), **`~2.76 s`** (warm uncached prompt), **`~14.50 s`** (cold model load).
- **Speaker Similarity Calibration (20 LibriSpeech speakers × 3 utterances):**
  - `WavLM-SV`: EER **`5.13%`** @ `0.9033`, FAR=1% @ `0.9331`; Exp 001 (English, `n=1`) = `0.9847`, Exp 002 (Tamil cross-lingual, `n=1`) = `0.9364`. See [`docs/experiments/EXP_001_002_RESCORE_v2.md`](docs/experiments/EXP_001_002_RESCORE_v2.md).
- **Known Limitations / Pending Work:**
  - Multi-speaker English & Tamil intelligibility (CER/WER & listening evaluation) is not yet benchmarked beyond `n=1`.
  - Concurrency queueing/locking around single-GPU synthesis on `uvicorn` has not been stress-tested yet.
  - GitHub Actions CI workflow (`.github/workflows/`) and production key management / OS ACL hardening remain to be added.
  - Next roadmap phases (emotion/style controls, UI, streaming/multi-worker scaling) are unstarted.

---

## Environment Variables Reference

| Variable | Default | Description |
| :--- | :--- | :--- |
| `VOXORA_MASTER_KEY` | *(required)* | 32-byte base64 key for AES-256-GCM encryption/decryption |
| `VOXORA_MIN_FREE_VRAM_GB` | `2.5` | Minimum free GPU VRAM (GB) required before cold-loading OmniVoice |
| `VOXORA_MIN_FREE_VRAM_LOADED_GB` | `0.75` | Minimum free GPU VRAM (GB) required when OmniVoice is already loaded |
| `VOXORA_RUN_GPU_TESTS` | unset | Set to `1` to allow `TestGPURealModel` execution outside `pytest` |
