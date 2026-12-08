# VOXORA — Voice Cloning Project (Beginner-Friendly Guide)

Welcome! **VOXORA** is an AI voice-cloning tool that runs on your own computer.  
You give it a short, clear recording of someone's voice (with their permission), and it can speak new written sentences in that same voice.

> **Current Status:** Full engine, multilingual text layer, security/watermarking, WebSocket streaming (`2.31 s` TTFA), Web PWA Dashboard, integrations, and evaluation reports complete (**`55 / 73` tasks — `75%`**).  
> **Snapshot Date:** `2026-12-07` · **Target Deadline:** `2026-12-13` · Full tracker: [`docs/VOXORA_Project_Tracker.xlsx`](docs/VOXORA_Project_Tracker.xlsx) / [`docs/VOXORA_Project_Tracker.csv`](docs/VOXORA_Project_Tracker.csv).

---

## Live Project Progress & Team Scoreboard

### Overall Progress Bars
| Metric | Visual Progress | Count |
| :--- | :--- | :--- |
| **Tracker Tasks Completed** | `███████████████░░░░░` **75%** | **55 / 73** tasks done (`18` awaiting human recordings, keys, listeners, or external host tools!) |
| **Engineering & Integration Suites** | `████████████████████` **100%** | **101 / 101** offline + **4 / 4** live GPU tests (**`105 / 105`** passing) |

### Visual Stage Map
```mermaid
flowchart LR
    S0["Stage 0: Setup (Done)"] --> S1["Stage 1/1B: Baseline (Done)"]
    S1 --> S1C["Stage 1C: Real Engine (Done)"]
    S1C --> S2["Stage 2: Eval & Hard Calib (Done)"]
    S2 --> S3["Stage 3: Streaming (Done)"]
    S3 --> S4["Stage 4: TA/EN/Tanglish (Done)"]
    S4 --> S5["Stage 5: Exp 004/006/008 (Done)"]
    S5 --> S6["Stage 6: Speed & Controls (Speed Done)"]
    S6 --> S7["Stage 7: Agent, PWA, Twilio/Alexa (Done)"]
    S7 --> S8["Stage 8: Human Study (UI & Analysis Done)"]
    S8 --> S9["Stage 9: Final Report & User Guide"]

    style S0 fill:#2ecc71,stroke:#1e8449,color:#ffffff
    style S1 fill:#2ecc71,stroke:#1e8449,color:#ffffff
    style S1C fill:#2ecc71,stroke:#1e8449,color:#ffffff
    style S2 fill:#2ecc71,stroke:#1e8449,color:#ffffff
    style S3 fill:#2ecc71,stroke:#1e8449,color:#ffffff
    style S4 fill:#2ecc71,stroke:#1e8449,color:#ffffff
    style S5 fill:#2ecc71,stroke:#1e8449,color:#ffffff
    style S7 fill:#2ecc71,stroke:#1e8449,color:#ffffff
    style S6 fill:#f39c12,stroke:#b9770e,color:#ffffff
    style S8 fill:#f39c12,stroke:#b9770e,color:#ffffff
```

### Workstream Progress Breakdown
| Workstream / Stage | Goal (Plain English) | Progress | Status |
| :--- | :--- | :--- | :--- |
| **Stages 0, 1, 1C** | Core engine, 5x speed fix, AES-256 profiles, GPU tests | `██████████` **100%** | **Done** (`Santhosh`) |
| **WS0 (GitHub & CI)** | Repo, setup guide, CI checks, pre-commit hook (`4 / 6`) | `███████░░░` **67%** | **Active** (`Gokul / Santhosh`; awaits branch protection & 2nd PC test) |
| **WS1 (Quality Checks)** | Metrics, hard `8kHz`/`10dB` calibration (`ECAPA 0.00% EER`), naturalness proxy (`4 / 5`) | `████████░░` **80%** | **Active** (`Santhosh`; `T1.1` awaits `OWN-1` real Tamil audio) |
| **WS2 (Tamil & Tanglish)** | Registry, 100+ normalizer, 55+ Tanglish, code-switch, lexicon, multilang (`6 / 8`) | `████████░░` **75%** | **Active** (`Santhosh`; `T2.2` & `T2.7` await `OWN-4` & live key) |
| **WS3 (Security & Queue)** | Auth, rate limits, QC gate, key rotation, spoken consent, OOM test, watermark (`11 / 11`) | `██████████` **100%** | **Done** (`Santhosh`) |
| **WS4 (Streaming & Speed)** | WebSocket/HTTP streaming (`2.31s` TTFA), preload, 2k chars, 8kHz u-law (`6 / 7`) | `█████████░` **86%** | **Active** (`Santhosh`; MP3/Opus awaits host `ffmpeg`) |
| **WS5 (Speed & Emotion)** | OmniVoice audit + verified `speed_ratio` (`2 / 4`; emotional cloning awaits clips) | `█████░░░░░` **50%** | **Active** (`Santhosh`) |
| **WS6 (Experiments)** | Ref length `5-30s`, clean/noise/phone, text ablation & `RESULTS.md` (`4 / 7`) | `██████░░░░` **57%** | **Active** (`Santhosh`; rest need `OWN-1` / 2nd TTS) |
| **WS7 (Human Study)** | Blind `/listening-test` UI & `analyze_listening.py` CI/chart tool (`2 / 3`) | `███████░░░` **67%** | **Active** (`Santhosh`; awaits `OWN-4` 15 listeners) |
| **WS8 (Apps & Agent)** | Whisper ASR, Mic+Barge-in Agent, PWA Dashboard, Alexa & Twilio 8kHz (`6 / 7`) | `█████████░` **86%** | **Active** (`Santhosh`; Gemini key needed for live chat) |
| **WS9 (Final Docs)** | Architecture, Licenses, Privacy, User Guide & Final Report (`4 / 5`) | `████████░░` **80%** | **Active** (`Santhosh`; release video/`v0.1.0` final) |

### Team Contribution Scoreboard ("Who Built What So Far")
| Contributor | Contribution Bar | Completed Work | Milestones / Tasks |
| :--- | :--- | :--- | :--- |
| **Santhosh** | `███████████████░░░░░` | **55 tasks** (`54` solo + `1` shared) | Stages `0–1C`, CI/pre-commit, metrics + hard calibration, TA/EN/Tanglish layer, full WS3 security/watermark/OOM, streaming (`2.31s` TTFA), speed controls, Web PWA/Agent/Alexa/Twilio & final reports |
| **Gokul** | `█░░░░░░░░░░░░░░░░░░░` | **1 task** (`1` shared) | Created & initialized GitHub repository (`T0.1`) |
| **Team / Human Inputs** | `░░░░░░░░░░░░░░░░░░░░` | **18 tasks remaining!** | Awaiting human voice clips (`OWN-1`), Decisions `D1–D7`, API keys (`OWN-3`), 15 human Tamil listeners (`OWN-4`), GitHub UI rules, 2nd-PC test & `ffmpeg` |

---

### Streaming & Expressive Latency Statement (Measured on RTX 4050 6 GB)
- **Streaming Clause Chunking (`/ws/synthesize`, `/synthesize/stream`):** First audio chunk ready in **`2.309 s` TTFA** on a 5-chunk paragraph vs **`12.891 s`** full non-streaming wait (`5.6x` faster time-to-first-audio).
- **Non-Streaming Warm Synthesis (`POST /synthesize`):** `~2.3–2.8 s` for a ~`3.7 s` utterance (`~14.5 s` cold start without `VOXORA_PRELOAD_MODEL=1`).
- **Verified Speed Scaling (`speed_ratio`):** `0.8 -> 7.390 s`, `1.0 -> 5.900 s`, `1.25 -> 5.180 s`.

## What Has Been Built So Far (Done)
1. **Working Voice Cloning Engine:** Takes a voice recording + new text and generates clear spoken audio (`24 kHz` WAV file).
2. **Fast Generation Fix:** Fixed a bug that made the AI run ~5x slower; a ~11-second voice clip now generates in ~3–4 seconds on an RTX 4050 6 GB laptop GPU.
3. **Locked (Encrypted) Voice Storage & Permission Rules:** Uploaded voices are locked with AES-256 encryption using a private secret key, require consent before use, and actually delete audio files if permission is revoked.
4. **Web Service (API):** Ready-to-call web addresses (`/profiles` to save/delete a voice, `/synthesize` to speak text, `/health` to check status).
5. **Automated Checks Passing:** All 78 offline safety tests and 4 live graphics-card AI tests pass.

## What We Are Going To Do Next (Simple Overview)
1. **Test Tamil & Tanglish Properly:** Check Tamil pronunciation automatically, clean up numbers/dates/Tanglish spelling, and run a listening test with 15+ Tamil speakers.
2. **Make Playback Feel Instant (Streaming):** Start playing the first sentence right away instead of waiting for a long paragraph to finish.
3. **Add Voice Controls & Safety Limits:** Add speaking speed/emotion controls, require API logins before sharing the server, and prevent two users from crashing the 6 GB GPU at once.
4. **Build Easy User Screens:** Build a simple website where users can record/upload a voice, test speech, manage consent, and talk to a live voice assistant.

---

## How to Access GitHub & Download the Project

Repository link: **https://github.com/leyotechnologies/VoiceCloning**

> If this is a **Private** repository, ask the project owner (`Santhosh`) to add your GitHub username as a collaborator first, and accept the invite in your email/GitHub notifications.

### Option A — Easiest Way (No Git Commands Needed)
1. Open **https://github.com/leyotechnologies/VoiceCloning** in your browser.
2. Click the green **`<> Code`** button -> click **Download ZIP**.
3. Unzip the folder somewhere simple on your computer (for example `D:\VOXORA`).

### Option B — Recommended for Team Work (Using Git)
1. Install **Git** ([git-scm.com](https://git-scm.com)) and open PowerShell or Terminal.
2. Run:
   ```powershell
   git clone https://github.com/leyotechnologies/VoiceCloning.git
   cd VoiceCloning
   ```

---

## How to Set Up & Run on Your Computer

### Step 1: Install Python & Project Libraries
Make sure **Python 3.11** is installed, then open a terminal inside the `VoiceCloning` folder and run:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt -r requirements-dev.txt
```
*(In plain words: `.venv` creates a clean private workspace just for this project so its packages don't mess up other Python apps on your PC.)*

### Step 2: Run the Quick Safety Tests (Works Right Away!)
Even without a heavy graphics card or downloading the AI model, you can verify everything works:
```powershell
python -m pytest src/tests -v
```
You should see **`78 passed`** (`4 deselected` GPU tests).

### Step 3: Set Up Real Voice Generation (Needs NVIDIA GPU + Model Files)
Large AI model weights and audio files are **not** stored on GitHub (they are gigabytes in size and private). To run live speech generation:

1. **Download the AI Model:** Put the `OmniVoice` model folder inside `models/OmniVoice/`.
2. **Create Your Own Private Lock Key:** Run this helper to generate a random password key used to lock saved voices:
   ```powershell
   python scripts/gen_key.py
   ```
   Copy the printed value and set it in your terminal (never commit or share this key!):
   ```powershell
   $env:VOXORA_MASTER_KEY = "paste-your-generated-key-here"
   ```
3. **Add a Sample Voice File (for GPU tests):** Place a clean 5–20 second `.wav` voice recording at `test_samples/librispeech/reference.wav`.
4. **Run the Live AI Tests (optional):**
   ```powershell
   python -m pytest -m gpu src/tests -v
   ```
   You should see **`4 passed`**.

### Step 4: Start the Voice Server (CLI or Uvicorn)
You can install the local package and `voxora` CLI entrypoint (without re-resolving pinned deps):
```powershell
pip install --no-deps --no-build-isolation -e .
voxora doctor
voxora serve --host 127.0.0.1 --port 8000
```
Or run Uvicorn directly:
```powershell
uvicorn api.app:app --app-dir src --host 127.0.0.1 --port 8000
```
Once running, open **http://127.0.0.1:8000/dashboard** for the Web UI or **http://127.0.0.1:8000/docs** for interactive OpenAPI docs!

> **Important Security Notice:** Before exposing the server beyond `127.0.0.1`, always set both `VOXORA_MASTER_KEY` and `VOXORA_API_KEYS` (and `VOXORA_ENV=production` in production deployments).

---

## Developer CLI (`voxora`), Python SDK & Docker

### 1. CLI Quick Start (`src/voxora_cli.py`)
```powershell
# Generate an AES-256 master key & inspect local runtime readiness
voxora keygen
voxora doctor

# Probe server liveness & readiness
voxora health --ready

# Manage encrypted voice profiles
voxora profile create --file reference.wav --name "Speaker A" --scope tts_synthesis,voice_agent
voxora profile list
voxora profile update <profile_id> --name "Speaker A Primary" --active

# Clone speech (standard, long, or chunked streaming) & verify watermark
voxora clone --profile <profile_id> --text "Vanakkam! Welcome to VOXORA." --language ta-en --normalize-text --out out.wav
voxora watermark-check out.wav
```

### 2. Python SDK (`src/voxora_client.py`)
Both synchronous (`VoxoraClient`) and asynchronous (`AsyncVoxoraClient`) clients are included:
```python
from voxora_client import VoxoraClient

with VoxoraClient("http://127.0.0.1:8000", api_key="your-api-key") as client:
    print(client.health(), client.ready())
    profile = client.create_profile("reference.wav", name="Priya", scope=("tts_synthesis", "voice_agent"))
    pid = profile["profile_id"]

    # Long synthesis with language normalization and speed control
    audio = client.synthesize_long(
        "Hello from VOXORA SDK!",
        pid,
        language="en",
        speed_ratio=1.0,
        normalize_loudness=True,
    )
    audio.save("reply.wav")

    # Verify embedded PCM-16 provenance watermark
    print(client.verify_watermark("reply.wav"))
```
`VoxoraClient` and `AsyncVoxoraClient` cover `health()`, `ready()`, `metrics()`, `languages()`, profile CRUD + `consent_challenge()` / `verify_consent()`, `synthesize()`, `synthesize_long()`, `synthesize_stream()`, `synthesize_batch()`, `preprocess_text()`, `rewrite_text()`, `verify_watermark()`, `agent_chat()`, and `transcribe()`.

### 3. Docker & Docker Compose
Build and run with persistent `./storage`, `./models`, and `./outputs` mounts (runs as non-root `voxora` user with `libsndfile1`, `ffmpeg`, single-worker API concurrency, and a `/health` `HEALTHCHECK`):
```bash
# Generate a master key in .env first
python scripts/gen_key.py >> .env

# CPU / CI image (default)
docker compose up --build -d

# NVIDIA CUDA host image
VOXORA_DOCKER_REQS=requirements.txt \
VOXORA_DOCKER_PIP_INDEX=https://download.pytorch.org/whl/cu128 \
docker compose up --build -d
```

---

## What Each Folder Is For

| Folder / File | What's Inside (Plain English) | On GitHub? |
| :--- | :--- | :--- |
| `src/api/` | Web server & endpoints where requests arrive (`/profiles`, `/synthesize`, `/ready`, `/health`) | Yes |
| `src/engine/` | The brain: AI model connector, voice storage encryption, GPU memory safety | Yes |
| `src/voxora_client.py` | Sync (`VoxoraClient`) & async (`AsyncVoxoraClient`) Python SDK | Yes |
| `src/voxora_cli.py` | `voxora` CLI tool (`serve`, `keygen`, `doctor`, `health`, `profile`, `clone`, `batch`, `rewrite`, `watermark-check`) | Yes |
| `Dockerfile`, `docker-compose.yml` | Non-root `python:3.11-slim` container with `libsndfile1`, `ffmpeg`, `HEALTHCHECK`, and persistent volumes | Yes |
| `src/tests/` | Automated tests that verify nothing is broken (offline CPU + live GPU suites) | Yes |
| `evaluation/` | Speaker-matching check (checks if cloned voice sounds like the real person) | Yes |
| `scripts/` | Small helper tools (make a secret key, check computer GPU/Python setup) | Yes |
| `docs/` | Project tracker spreadsheet, benchmark reports, and past step logs | Yes |
| `experiments/` | Older test scripts saved for reference | Yes |
| `test_samples/` | Sample text/metadata for testing (`.wav` audio files stay local) | Text only |
| `models/` | Huge AI model brain files (too large for GitHub) | **No** (`.gitignore`) |
| `storage/`, `data/`, `outputs/` | Saved user voices, downloaded datasets, and generated `.wav` audio | **No** (`.gitignore`) |
| `.venv/`, keys, `.env` | Your personal Python folder and private secret keys | **No** (`.gitignore`) |
