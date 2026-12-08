# VOXORA Architecture (`T9.1`)

```mermaid
flowchart TB
    UI["Web Dashboard /dashboard & Listening UI /listening-test"] --> API["FastAPI Gateway (src/api/app.py)"]
    CLI["CLI (src/voxora_cli.py)"] --> SDK["Python SDK (src/voxora_client.py: VoxoraClient / AsyncVoxoraClient)"]
    SDK --> API
    Client["REST / WebSocket Clients"] --> API
    API --> Sec["Auth, Ownership, Rate Limit & Consent Scope (src/api/security.py)"]
    Sec --> Lang["Language Layer: Registry, EN/TA Normalizer, Tanglish, Rewriter (src/engine/language/)"]
    Sec --> Emo["Expressive Planner & Sentiment Controller (src/engine/emotion/)"]
    Sec --> Lock["Single-GPU Concurrency Lock"]
    Lock --> Adapter["OmniVoiceAdapter + Prompt Cache (src/engine/provider/omnivoice.py)"]
    Sec --> Prof["VoiceProfileManager + Enrollment QC (src/engine/profile/manager.py)"]
    Prof --> Store["AES-256-GCM Storage (audio.enc, embedding.enc, meta.json, consent.json, audit.jsonl)"]
    Adapter --> Stream["Clause Chunker & Crossfade Joiner (src/engine/provider/streaming.py)"]
    Adapter --> Omni["OmniVoice v0.2.1 (float16 CUDA) + ResourceMonitor (2.5 GB cold / 0.75 GB warm)"]
    Omni --> Post["Loudness Norm + PCM-16 Watermark + WAV / 8kHz u-law / MP3 / Opus Export"]
```

## Developer & Deployment Surfaces
- **Python SDK (`src/voxora_client.py`):** Provides `VoxoraClient` (sync) and `AsyncVoxoraClient` (async) over `httpx`, mapping HTTP status codes to typed `VoxoraClientError` subclasses and wrapping `/health`, `/ready`, `/metrics`, `/languages`, `/profiles*` (CRUD, export, consent challenge/verify, revoke/delete), `/synthesize`, `/synthesize/long`, `/synthesize/stream`, `/synthesize/batch`, `/text/preprocess`, `/text/rewrite`, `/watermark/verify`, `/agent/chat`, and `/asr/transcribe`.
- **CLI (`src/voxora_cli.py`, entrypoint `voxora` in `pyproject.toml`):** Provides `serve`, `keygen`, `doctor`, `health`, `profile` subcommands, `clone`, `batch`, `rewrite`, and `watermark-check` (remote or `--local`).
- **Container Runtime (`Dockerfile`, `docker-compose.yml`, `.dockerignore`):** `python:3.11-slim` image with `libsndfile1` and `ffmpeg`, non-root `voxora` user, `/health` `HEALTHCHECK`, and persistent `/app/storage` and `/app/models` volume mounts.

## Request Lifecycle
1. **Enrollment (`POST /profiles`, `POST /profiles/verify-consent`):** Authenticates caller (`VOXORA_API_KEYS` if configured), runs audio quality checks (duration `5–60 s`, sample rate `>= 16 kHz`, clipping, silence, RMS loudness, SNR), extracts `WavLM-SV` speaker embedding, encrypts audio + embedding using AES-256-GCM with `VOXORA_MASTER_KEY`, writes `meta.json` + `consent.json`, and appends `audit.jsonl`. Spoken third-party consent can be challenged (`/profiles/consent-challenge`) and verified (`/profiles/verify-consent`).
2. **Synthesis (`POST /synthesize`, `/synthesize/long`, `/synthesize/stream`, `/synthesize/batch`, `/ws/synthesize`):** Verifies caller ownership + active consent + consent scope, applies optional EN/TA/Tanglish preprocessing and speed/instruct planning, acquires the single-GPU lock, checks `ResourceMonitor` headroom, runs `OmniVoice` in `torch.inference_mode()`, embeds HMAC-SHA256 provenance watermark, and returns `24 kHz` mono PCM-16 WAV, `8 kHz` G.711 u-law, MP3, or Opus audio.
3. **Revocation (`POST /profiles/{id}/revoke`, `DELETE /profiles/{id}`):** Persists `status="revoked"` and `pending_deletion=True` first, invalidates cached GPU prompts, removes encrypted audio/embedding files, records audit trail, and emits a SHA-256 `deletion_receipt`.
