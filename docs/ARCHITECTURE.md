# VOXORA Architecture (`T9.1`)

```mermaid
flowchart TB
    UI["Web Dashboard /dashboard & Listening UI /listening-test"] --> API["FastAPI Gateway (src/api/app.py)"]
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
    Omni --> Post["Loudness Norm + PCM-16 Watermark + WAV / 8kHz u-law Export"]
```

## Request Lifecycle
1. **Enrollment (`POST /profiles`):** Authenticates caller (`VOXORA_API_KEYS` if configured), runs audio quality checks (duration `5–60 s`, sample rate `>= 16 kHz`, clipping, silence, RMS loudness, SNR), extracts `WavLM-SV` speaker embedding, encrypts audio + embedding using AES-256-GCM with `VOXORA_MASTER_KEY`, writes `meta.json` + `consent.json`, and appends `audit.jsonl`.
2. **Synthesis (`POST /synthesize`, `/synthesize/long`, `/synthesize/stream`, `/ws/synthesize`):** Verifies caller ownership + active consent + consent scope, applies optional EN/TA/Tanglish preprocessing and speed/instruct planning, acquires the single-GPU lock, checks `ResourceMonitor` headroom, runs `OmniVoice` in `torch.inference_mode()`, embeds HMAC-SHA256 provenance watermark, and returns `24 kHz` mono PCM-16 WAV or `8 kHz` G.711 u-law audio.
3. **Revocation (`POST /profiles/{id}/revoke`, `DELETE /profiles/{id}`):** Persists `status="revoked"` and `pending_deletion=True` first, invalidates cached GPU prompts, removes encrypted audio/embedding files, records audit trail, and emits a SHA-256 `deletion_receipt`.
