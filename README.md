# VOXORA — Voice Cloning Project (Beginner-Friendly Guide)

Welcome! **VOXORA** is an AI voice-cloning tool that runs on your own computer.  
You give it a short, clear recording of someone's voice (with their permission), and it can speak new written sentences in that same voice.

> **Current Handover Status (WS13.2):** Core engine, multilingual text layer (`ta`, `en`, `ta-en`), security/watermarking, WebSocket streaming (`2.31 s` TTFA), Web PWA Dashboard, canonical WS12.1.2 8-label emotion contract, and **WS13.2 OmniVoice Windows Desktop Studio** (`pywebview` + Voice Studio synthesis/playback/export) implemented.  
> **Branch & Commit:** `feature/ws13-windows-desktop` @ `ebbcbe9c51de1f152b551461c827c2bf01d3e0be` (Snapshot Date: `2026-12-12`) · Full tracker: [`docs/VOXORA_Project_Tracker.xlsx`](docs/VOXORA_Project_Tracker.xlsx) / [`docs/VOXORA_Project_Tracker.csv`](docs/VOXORA_Project_Tracker.csv).  
> **Reported WS13.2 Verification Results (Development Workstation):** `179 passed, 5 deselected` non-GPU tests (`pytest -m "not gpu"`), `5 passed` in previously reported GPU run (`pytest -m gpu`), `154 files checked` hygiene, Python `compileall` passed, JS syntax (`node --check`) passed. Interactive Edge WebView2 GUI validation, clean Windows 10/11 machine testing, and installer packaging (`VOXORA_Setup.exe`) remain **pending** (`WS13.3–WS13.6`).

---

## Live Project Progress & Team Scoreboard

### Overall Progress Bars
| Metric | Visual Progress | Count |
| :--- | :--- | :--- |
| **Tracker Tasks Completed** | `█████████████████░░░` **WS13.2** | Core engine/WS0–WS9 + WS11–WS12.1.2 + **WS13.0–WS13.2** Desktop Synthesis (`WS13.3–WS13.7` & human datasets remaining) |
| **Reported Offline & Integration Suites** | `████████████████████` **100%** | **`179 passed, 5 deselected`** non-GPU + **`5 passed`** previously reported GPU run (`compileall`, JS syntax & `154`-file hygiene passed; clean-PC & interactive GUI pending) |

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
Make sure **Python 3.11.9** (on **Windows 10/11** for desktop app use) is installed, then open PowerShell inside the `VoiceCloning` folder and run:

```powershell
git checkout feature/ws13-windows-desktop
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt -r requirements-dev.txt
pip install .[desktop]
```
*(In plain words: `.venv` isolates project dependencies, and `pip install .[desktop]` installs the optional `pywebview>=5.0` desktop shell package.)*

### Step 2: Run Verification Checks
Even without an NVIDIA GPU or model weights, you can run the offline checks:
```powershell
python scripts/pre_commit_check.py --all
python -m compileall -q src evaluation scripts
python -m pytest -m "not gpu" src/tests -v
```
Reported WS13.2 verification results on the development workstation: **`179 passed, 5 deselected`** non-GPU tests, **`154 files checked`** hygiene, Python compilation passed, JavaScript syntax (`node --check src/desktop/ui/app.js`) passed, and **`5 passed`** in the previously reported GPU run (`python -m pytest -m gpu src/tests -v`). These reflect dev-host runs only and do not guarantee clean-PC compatibility across every Windows 10/11 system.

### Step 3: Set Up OmniVoice Model Weights (External Only — CC-BY-NC)
Model weights are **external**, are **not bundled** with VOXORA, and are subject to **CC-BY-NC** licensing restrictions (verify applicable license terms before any commercial use or redistribution):

1. **Desktop App Model Location:** Place the `OmniVoice` model folder (`config.json`, `model.safetensors`, tokenizer files) at `%LOCALAPPDATA%\VOXORA\models\OmniVoice`.
   - Desktop mode enforces `VOXORA_REQUIRE_LOCAL_WEIGHTS=1` so unintended automatic weight downloads never occur when weights are absent.
2. **CLI / API / GPU Test Location:** Place the local weights at `models/OmniVoice/` (unless overriding `VOXORA_MODEL_DIR`), and generate your encryption key:
   ```powershell
   python scripts/gen_key.py
   ```
   Copy the printed value into `$env:VOXORA_MASTER_KEY` or `.env` (never commit secrets or weights).
3. **Sample Audio for Live GPU Tests (optional):** Place a clean `5–20 s` `.wav` recording at `test_samples/librispeech/reference.wav`.

### Step 4: Launch VOXORA Windows Desktop App (`VOXORA — AI Voice Studio`)
Requires **Windows 10/11**, **Microsoft Edge WebView2 Runtime** (Evergreen Runtime), an active `.venv`, `pip install .[desktop]`, and an **NVIDIA CUDA GPU (`>= 6 GB` VRAM)** for live synthesis (CPU synthesis is unsupported; Demo Mode explains missing GPU/weights honestly):

```powershell
.\.venv\Scripts\Activate.ps1
# Option 1 (windowless launcher script):
pythonw scripts/launch_voxora_desktop.pyw
# Option 2 (installed GUI entrypoint):
voxora-desktop
```

**Implemented in WS13.2 Desktop Studio:** Reference WAV zero-shot synthesis (requiring explicit ownership & consent confirmation), English (`en`), Tamil (`ta`), and Tanglish (`ta-en`) synthesis, `normal` and `whisper` delivery styles, speaking speed slider (`0.5x–2.0x`), WAV saving to `%LOCALAPPDATA%\VOXORA\outputs`, in-app Voice Studio & Audio Library playback/export, and live GPU/missing-model status reporting.  
**Still pending (`WS13.3–WS13.6`):** Full Voice Profiles CRUD UI, guided Model Manager weight setup/checksum verification, automated emotion recognition (`WS12.2–WS12.6`), interactive Edge WebView2 GUI testing across clean Windows 10/11 PCs, and Inno Setup `VOXORA_Setup.exe` installer packaging.

**Diagnosing desktop launch failures:** Check `%LOCALAPPDATA%\VOXORA\logs\desktop.log` and `backend.log`, verify `WebView2` / `pywebview` (`pip install .[desktop]`), or run a non-GUI loopback check:
```powershell
python src/desktop/launcher.py --headless-smoke
```

### Step 5: Start the Voice Server (CLI or Uvicorn)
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
| `src/api/` | Web server & endpoints where requests arrive (`/profiles`, `/synthesize`, `/synthesize/zero-shot`, `/ready`, `/health`) | Yes |
| `src/desktop/` | Windows `pywebview` desktop shell, loopback studio API proxy, DPAPI key safety & dark Studio UI (`WS13.1–WS13.2`) | Yes |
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
