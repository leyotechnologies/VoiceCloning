# VOXORA User Guide (`T9.5` Draft — Reconciled through `WS13.2`)

Welcome to **VOXORA**, a privacy-first local voice cloning assistant for **Tamil (`ta`), English (`en`), Tanglish (`ta-en`)**, and experimental multilingual speech. Current development branch: `feature/ws13-windows-desktop` (**code/CI reproduction baseline:** `996de184e27d4a85a1a1adb71bc3de96148462ef`; **documentation reconciliation commit:** `a24aa413cbb3b79cefe045c511c111b26b0dd4c9`; **`master` baseline:** `ac8bbb8c35b6561145982a9d953346764518475d`; PR #1 open pending Ubuntu CLI `doctor` CI fix; **not yet production-ready**).

---

## 1. Quick Start — Windows Desktop Studio (WS13.2) vs Web Server

### Option A: Windows Desktop Application (`VOXORA — AI Voice Studio`)
Follow [`docs/SETUP.md`](SETUP.md) (`Python 3.11.9`, `.venv`, `pip install .[desktop]`, Edge WebView2 Runtime, and external **CC-BY-NC** OmniVoice weights at `%LOCALAPPDATA%\VOXORA\models\OmniVoice`), then launch from an activated `.venv`:

```powershell
# Method 1 — Windowless desktop script:
pythonw scripts/launch_voxora_desktop.pyw

# Method 2 — GUI entrypoint:
voxora-desktop
```

#### Desktop Capabilities Implemented in WS13.2
- **Truthful Runtime & Demo Mode Reporting:** Displays live GPU (`CUDA` / VRAM), backend health, and local `%LOCALAPPDATA%\VOXORA\models\OmniVoice` weight availability (`VOXORA_REQUIRE_LOCAL_WEIGHTS=1` prevents accidental auto-downloads). When CUDA or weights are missing, VOXORA reports Demo Mode honestly and blocks inference instead of claiming CPU synthesis works.
- **Voice Studio — Reference WAV Zero-Shot Synthesis:** Upload a clean `5–60 s` uncompressed WAV (`>= 16 kHz`, PCM_16 or IEEE float, `<= 25 MB`), optionally add a matching reference transcript, and check the mandatory ownership & synthesis consent confirmation (`subject_type=self`, `tts_synthesis` scope). Stateless third-party cloning is rejected; enrolled authorized profiles can also be selected from the backend dropdown.
- **Multilingual & Delivery Controls:** Supports **English (`en`)**, **Tamil (`ta`)**, and **Tanglish (`ta-en`)** (with optional text normalization/transliteration and `-18 dBFS` loudness normalization), speaking speed (`0.5x–2.0x`), and **`normal`** or native **`whisper`** delivery styles.
- **AppData Output Storage, Playback & Export:** Generated `24 kHz` mono WAV files are saved in `%LOCALAPPDATA%\VOXORA\outputs` (never inside installation folders), played via authenticated in-app controls in **Voice Studio** and **Audio Library**, and exported with **Download / Export WAV**.

#### Pending Desktop & Engine Milestones (`WS13.2-FIX`, `WS13.3–WS13.7`, `WS12.2–WS12.6` — Not Complete Yet)
- Fix `voxora doctor --json` `omnivoice.__spec__ is None` test-stub failure on Ubuntu CI (`WS13.2-FIX`), re-run green Ubuntu + Windows CI, and merge PR #1
- Full **Voice Profiles** enrollment/CRUD & spoken-consent UI (`WS13.3`)
- Remaining **Audio Library** management & guided **Model Manager** SHA-256 weight setup/import (`WS13.4`)
- Windows `VOXORA_Setup.exe` Inno Setup packaging (`WS13.5`), interactive Edge WebView2 clean Windows 10/11 validation (`WS13.6`), and Friend Review docs (`WS13.7`)
- Automated Tamil/English/Tanglish text & audio emotion recognition and expressive speech controls (`WS12.2–WS12.6`; **Emotion Studio** currently inspects the WS12.1.2 canonical 8-label contract only — full emotion detection and multi-emotion synthesis are not yet implemented)
- Blind 15+ listener Tamil human quality evaluation (`T7.2`) prior to `v0.1.0` (`T9.5`)

> **Troubleshooting Desktop Launch:** Inspect `%LOCALAPPDATA%\VOXORA\logs\desktop.log` and `backend.log`, verify Microsoft Edge WebView2 Runtime + `pip install .[desktop]`, or run `python src/desktop/launcher.py --headless-smoke`.

---

### Option B: CLI / FastAPI Web Dashboard (`/dashboard`)
1. Follow [`docs/SETUP.md`](SETUP.md) to activate `.venv` and set `VOXORA_MASTER_KEY`.
2. Start the server:
   ```powershell
   uvicorn api.app:app --app-dir src --host 127.0.0.1 --port 8000
   ```
   *(Tip: set `$env:VOXORA_PRELOAD_MODEL = "1"` to avoid the ~14.5 s first-request model load wait.)*
3. Open **http://127.0.0.1:8000/dashboard** in your browser (or install it as a Mobile PWA via `/manifest.webmanifest`).

---

## 2. Step-by-Step Usage on the Web Dashboard (`/dashboard`)

### Step A: Record or Upload Your Voice
1. Enter a **Profile Name** and select **`self`** or **`third_party`** consent.
2. *(Recommended)* Type the **exact transcript** of the audio in *Reference Transcript*. This avoids loading the Whisper ASR model inside `OmniVoice`, saving ~1.5 GB GPU memory.
3. Either click **Record 6s Mic Sample (WAV)** in a quiet room or select a `5–60 s` WAV file (`>= 16 kHz`).
4. Click **Register Encrypted Profile**.
   - Audio and speaker embeddings are immediately encrypted with AES-256-GCM (`VOXORA_MASTER_KEY`) and validated against noise, silence, and clipping rules.

### Step B: Generate Speech
1. Click **Refresh Profiles** and choose your active profile.
2. Pick **Language / Mode** (`en`, `ta`, or `ta-en` for Tanglish).
3. Set **Speaking Speed** (`0.5` slower to `2.0` faster; verified `0.8x–1.25x`).
4. Type up to **500 characters** (`Generate Speech`) or up to **2,000 characters** (`Long / Normalized`, which cleans numbers/dates/currency/Tanglish automatically).

### Step C: Talk to the Live Voice Agent
- Type a message or click **Mic 4s -> Speak** (`Whisper` transcribes speech -> pluggable rewriter/Gemini drafts a reply -> `VOXORA` speaks back in the selected cloned voice).
- Click **Barge-In Stop** anytime to interrupt playback immediately.

### Step D: Privacy, Consent & Watermark Checks
- **Export Data (`Export Data` button / `GET /profiles/{id}/export`):** Download all profile metadata, consent history, and audit entries with SHA-256 integrity hash.
- **Revoke & Delete (`Revoke & Delete` button / `POST /profiles/{id}/revoke`):** Immediately clears GPU prompt caches, deletes encrypted audio & embedding blobs, blocks future synthesis (`HTTP 403`), and issues a `deletion_receipt`.
- **Verify Watermark (`POST /watermark/verify`):** Confirm whether a WAV file carries a signed VOXORA provenance watermark.

---

## 3. Running Blind Listening Evaluations (`/listening-test`)
Share `http://127.0.0.1:8000/listening-test` with listeners on your local network to score generated audio (`MOS` 1–5, `SMOS` 1–5, blind `A/B` choice) and download CSV results at `/listening-test/export` for `evaluation/analyze_listening.py`.

---

## 4. Using the `voxora` CLI (`src/voxora_cli.py`)

Install the CLI entrypoint locally without re-installing pinned packages:
```powershell
pip install --no-deps --no-build-isolation -e .
```
*(Or invoke `python src/voxora_cli.py <command>` directly with `PYTHONPATH=src`.)*

### Server & Diagnostics
- `voxora keygen` — print a fresh 32-byte AES-256 `VOXORA_MASTER_KEY=...` (`--raw` for key only).
- `voxora doctor [--strict] [--json]` — inspect Python version, packages, `ffmpeg`, CUDA GPU VRAM, `VOXORA_MASTER_KEY`, and `models/OmniVoice` availability.
- `voxora serve [--host 127.0.0.1] [--port 8000] [--preload]` — launch FastAPI via Uvicorn (`--preload` sets `VOXORA_PRELOAD_MODEL=1`).
- `voxora health [--ready] [--url URL] [--json]` — query `GET /health` (and `GET /ready` with `--ready`).

### Profile Management & Spoken Consent
```powershell
voxora profile create --file ref.wav --name "Speaker" --subject-type self --scope tts_synthesis,voice_agent
voxora profile list -q Speaker
voxora profile get <profile_id>
voxora profile update <profile_id> --name "Renamed" --active
voxora profile export <profile_id> --out profile_export.json
voxora profile consent-challenge --name "Speaker"
voxora profile verify-consent <profile_id> --file spoken.wav --phrase "<challenge-phrase>"
voxora profile revoke <profile_id>
voxora profile delete <profile_id>
```

### Synthesis, Batch, Rewrite & Watermark Verification
```powershell
# Standard or long/expressive synthesis
voxora clone --profile <profile_id> --text "Hello world" --out out.wav
voxora clone --profile <profile_id> --text "Vanakkam Rs. 500" --language ta-en --normalize-text --speed 1.1 --normalize-loudness --out out.wav
voxora clone --profile <profile_id> --text "First sentence. Second sentence." --stream --out streamed.wav

# Batch synthesis from CLI lines or UTF-8 text file
voxora batch --profile <profile_id> --lines "Line one" "Line two" --out-dir outputs/batch

# Register rewriting
voxora rewrite --text "வணக்கம்" --language ta --register casual

# Watermark check (via API or offline with --local)
voxora watermark-check out.wav
voxora watermark-check out.wav --local
```

---

## 5. Using the Python SDK (`src/voxora_client.py`)

Both synchronous (`VoxoraClient`) and asynchronous (`AsyncVoxoraClient`) clients share identical method names:

```python
import asyncio
from voxora_client import AsyncVoxoraClient, VoxoraClient

# Synchronous usage
with VoxoraClient(base_url="http://127.0.0.1:8000", api_key="your-key") as client:
    health = client.health()
    ready = client.ready()
    prof = client.create_profile("ref.wav", "Speaker", scope=("tts_synthesis", "voice_agent"))
    pid = prof["profile_id"]

    # Stream NDJSON audio chunks
    chunks = list(client.synthesize_stream("Sentence one. Sentence two.", pid))

    # Batch synthesis
    batch = client.synthesize_batch(pid, lines=["Line 1", "Line 2"])

    # Multi-turn voice agent turn
    turn = client.agent_chat(pid, "வணக்கம்", target_language="ta-en", register="casual")

    # Verify watermark
    wm = client.verify_watermark(client.synthesize("Check watermark.", pid).audio_bytes)

# Asynchronous usage
async def main():
    async with AsyncVoxoraClient(base_url="http://127.0.0.1:8000", api_key="your-key") as client:
        res = await client.synthesize_long("Async synthesis.", pid, language="en", speed_ratio=1.0)
        res.save("async_out.wav")
```

---

## 6. Running with Docker & Docker Compose

1. Create `.env` from `.env.example` and populate `VOXORA_MASTER_KEY` (generated via `voxora keygen` or `python scripts/gen_key.py`). For `VOXORA_ENV=production`, also set `VOXORA_API_KEYS`.
2. Start the container:
   ```bash
   docker compose up --build -d
   ```
   The image is built on `python:3.11-slim` with `libsndfile1` and `ffmpeg`, runs as the non-root `voxora` user, mounts `./storage:/app/storage` and `./models:/app/models`, and runs a `HEALTHCHECK` against `http://127.0.0.1:8000/health`.
3. For NVIDIA GPU containers, pass `VOXORA_DOCKER_REQS=requirements.txt` and `VOXORA_DOCKER_PIP_INDEX=https://download.pytorch.org/whl/cu128` and uncomment the `deploy.resources.reservations.devices` NVIDIA block in `docker-compose.yml`.

---

## 7. Production Deployment & Security Notes

- **Single-Worker Architecture Required (`workers=1`):** Rate limiters (`SlidingWindowRateLimiter`), WebSocket tickets (`WsTicketStore`), spoken consent anti-replay challenges (`ConsentChallengeStore`), and the single-GPU slot lock (`GpuInferenceCoordinator`) currently reside in process-local memory. In `VOXORA_ENV=production`, startup enforces `workers=1` both via configuration/CLI checks (`--workers`, `VOXORA_WORKERS`, `WEB_CONCURRENCY`, `UVICORN_WORKERS`) and via an exclusive non-blocking OS file lock (`.voxora_worker.lock` inside the configured storage directory / `VOXORA_STORAGE_DIR`, mapped to `/app/storage` in `Dockerfile`), which blocks a second local worker even when invoked directly with `uvicorn api.app:app --workers 2`. Note that this OS lock protects a single host or shared storage filesystem only and does **not** coordinate across multiple independent hosts or distributed containers.
- **WebSocket `Origin` Policy:** `/ws/synthesize` checks the HTTP `Origin` header before `websocket.accept()`. Browser `Origin` headers must match `VOXORA_CORS_ORIGINS` (or match the exact same scheme + `Host` when `VOXORA_CORS_ORIGINS` is unset; wildcard `VOXORA_CORS_ORIGINS=*` is rejected for browser WebSocket upgrades in `VOXORA_ENV=production`). Non-browser SDK/CLI clients that omit `Origin` remain permitted when ticket/header auth succeeds unless `VOXORA_WS_REQUIRE_ORIGIN=1` is set.
- **Reverse Proxies & Twilio Webhooks:** Behind a TLS-terminating reverse proxy, configure `VOXORA_PUBLIC_BASE_URL` (e.g. `https://voice.example.com`) so Twilio signature verification validates against the external URL. Untrusted `X-Forwarded-*` headers are ignored unless `request.client.host` matches `VOXORA_TRUSTED_PROXIES`. Set `VOXORA_TWILIO_OWNER_ID` (or pass `X-API-Key`) to bind `/voice/twilio/audio` synthesis to a valid profile owner.
- **Alexa X.509 Certificate Verification:** Alexa Skill webhooks validate certificate chains against trusted CA roots (using `certifi`/system CA store, or `VOXORA_ALEXA_CA_BUNDLE` / `VOXORA_ALEXA_CA_PEM` in isolated tests), enforce RSA >= 2048-bit keys, `echo-api.amazon.com` SAN, no HTTP redirects, private-IP SSRF blocking, and bounded cache TTL.
