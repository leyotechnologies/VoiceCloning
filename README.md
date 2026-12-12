# VOXORA — Voice Cloning Project (Beginner-Friendly Guide)

Welcome! **VOXORA** is an AI voice-cloning tool that runs on your own computer.  
You give it a short, clear recording of someone's voice (with their permission), and it can speak new written sentences in that same voice.

> **Current Status (Pre-Push Reconciliation — WS13.2 + Ubuntu WSL2 Investigation):** Core engine, multilingual text layer (`ta`, `en`, `ta-en`), WS11 security/consent hardening, WebSocket streaming (`2.31 s` TTFA), Web PWA Dashboard, canonical WS12.1.2 8-label emotion contract (schema-only; automated emotion recognition & expressive synthesis pending `WS12.2–WS12.6`), and **WS13.2 OmniVoice Windows Desktop Studio** (`pywebview` + Voice Studio zero-shot synthesis, playback & export) implemented.  
> **Branch & Commit Baselines:** Active integration branch `feature/ws13-windows-desktop` (**Code / CI reproduction baseline:** `996de184e27d4a85a1a1adb71bc3de96148462ef`; **Documentation reconciliation commit:** `a24aa413cbb3b79cefe045c511c111b26b0dd4c9`, followed by legacy workbook archiving/consistency update at branch tip; **`master` baseline:** `ac8bbb8c35b6561145982a9d953346764518475d`; **PR #1:** Open, not merged) · **Canonical tracker:** [`docs/VOXORA_Project_Tracker.csv`](docs/VOXORA_Project_Tracker.csv) · **Archived legacy Excel snapshot:** [`docs/archive/VOXORA_Project_Tracker_legacy_2026-12-02.xlsx`](docs/archive/VOXORA_Project_Tracker_legacy_2026-12-02.xlsx) ([`docs/archive/README.md`](docs/archive/README.md)).  
> **Verified Test & CI Status (`2026-12-12`):**
> - **Windows Dev `.venv` (`pytest -m "not gpu"`):** `181 passed, 1 skipped, 5 deselected, 4 subtests passed` in sandbox (`test_windows_native_ntfs_junction_rejection` requires non-sandboxed NTFS junction permissions; `2/2` Windows-native DPAPI + live junction tests passed unsandboxed). Live GPU run (`pytest -m gpu`): `5 passed` in prior WS13.2 run (`pre_commit_check.py`: `154 files checked`, `compileall`, `node --check` passed).
> - **GitHub Actions PR #1 (`run 48956163403` on `996de18`):** `windows-desktop-checks` **passed** on `windows-latest`; `offline-checks` **failed** on `ubuntu-latest`.
> - **Ubuntu 24.04.5 LTS WSL2 Reproduction (`Sandy`, exact `996de18` + `Python 3.11.18` + `requirements-ci.txt`):** `1 failed, 179 passed, 2 skipped, 5 deselected, 4 subtests passed` — reproduced the exact remaining Ubuntu blocker in `test_cli_keygen_doctor_serve_and_local_watermark_check`: `importlib.util.find_spec("omnivoice")` raises `ValueError: omnivoice.__spec__ is None` when running `voxora doctor --json` with the CI test stub.  
> **Pending Before Release / PR #1 Merge:** CLI `doctor` `omnivoice.__spec__` fix + regression test, green Ubuntu & Windows CI reruns, PR #1 review & merge into `master`, `WS13.3` Voice Profiles CRUD, `WS13.4` Audio Library / Model Manager completion, `WS13.5` `VOXORA_Setup.exe` packaging, `WS13.6` clean-machine Windows validation, `WS12.2–WS12.6` emotion models, and human listening evaluations (`T7.2`). **Not yet production-ready.**

---

## Live Project Progress & Team Scoreboard

### Overall Progress Bars
| Metric | Visual Progress | Count |
| :--- | :--- | :--- |
| **Milestone Progress** | `█████████████████░░░` **WS13.2** | `Stages 0–1C`, `WS3`, `WS10–WS11`, `WS12.1.2` contract & `WS13.0–WS13.2` desktop synthesis complete (`WS13.2` CI doctor fix, `WS13.3–WS13.7`, `WS12.2–WS12.6` & human listening studies remaining) |
| **Offline & Cross-Platform Validation** | `███████████████████░` **179/180** Linux · **181/182** Win | **Windows `.venv`:** `181 passed, 1 skipped, 5 deselected` (`2/2` Windows-native unsandboxed) · **PR #1 GitHub Actions:** Windows job passed; Ubuntu failing · **Ubuntu 24.04.5 LTS WSL2 (`Sandy`):** `1 failed, 179 passed, 2 skipped, 5 deselected` (`omnivoice.__spec__ is None`) |

### Visual Stage Map
```mermaid
flowchart LR
    S["Stages 0-1C & WS10\nEngine, API, CLI, SDK (Done)"] --> WS11["WS11: P0 Security & Lock\nMerged fe9afa9 (Done)"]
    WS11 --> WS12["WS12.1.2: 8-Label Contract\nMerged ac8bbb8 (Done)"]
    WS12 --> WS13["WS13.0-WS13.2: Desktop Shell\n& Synthesis 996de18 (Done)"]
    WS13 --> FIX["WS13.2 CI Fix & PR #1 Merge\n(Ubuntu doctor blocked)"]
    FIX --> UI["WS13.3-WS13.6: Profiles CRUD,\nModel Mgr, Setup.exe & Clean PC"]
    UI --> REL["WS12.2-WS12.6 & T7.2:\nEmotion Models & Human Eval"]

    style S fill:#2ecc71,stroke:#1e8449,color:#ffffff
    style WS11 fill:#2ecc71,stroke:#1e8449,color:#ffffff
    style WS12 fill:#2ecc71,stroke:#1e8449,color:#ffffff
    style WS13 fill:#2ecc71,stroke:#1e8449,color:#ffffff
    style FIX fill:#e74c3c,stroke:#922b21,color:#ffffff
    style UI fill:#f39c12,stroke:#b9770e,color:#ffffff
    style REL fill:#64748b,stroke:#334155,color:#ffffff
```

### Workstream Progress Breakdown
| Workstream / Milestone | Scope & Current State | Status |
| :--- | :--- | :--- |
| **Stages 0–1C & WS10** | Core OmniVoice adapter (`5x` speed fix), AES-256 profiles, FastAPI platform, `/dashboard` PWA, CLI (`voxora`), SDK, Docker (`1d91ed6`) | **COMPLETED** (`Santhosh` / `Engineering`) |
| **WS1 (Quality Checks)** | Metrics (`evaluation/metrics.py`), `ECAPA 0.00%` hard EER calibration, naturalness proxy (`T1.2–T1.5` done; `T1.1` awaits `OWN-1` Tamil audio) | **IN PROGRESS** |
| **WS2 (Tamil & Tanglish)** | Registry (`ta`, `en`, `ta-en`), `100+` normalizer, `55+` Tanglish transliteration, code-switch & lexicon done; `T2.2` review & `T2.7` live key pending | **IN PROGRESS** |
| **WS3–WS4 (Security & Streaming)** | Rate limits, spoken consent, OOM guard, watermarking, WebSocket/HTTP streaming (`2.31s` TTFA), 2k chars, 8kHz u-law, loudness norm | **COMPLETED** *(host `ffmpeg` required for live MP3/Opus)* |
| **WS5–WS7 (Controls & Study)** | `speed_ratio` (`0.8x–1.25x`), `exp_004/006/008`, `/listening-test` & `analyze_listening.py` done; multi-emotion (`WS12.2+`), Tanglish exp (`T6.3`), `OWN-4` listeners (`T7.2`) pending | **IN PROGRESS / BLOCKED** |
| **WS8–WS9 (Apps & Docs)** | Whisper ASR, Web Voice Agent, Alexa & Twilio webhooks, Architecture, Licenses, Privacy, User Guide & Final Report reconciled (`T8.2` live key & `T9.5` v0.1.0 release pending) | **IN PROGRESS** |
| **WS11 (Security Hardening)** | P0 isolation, consent anti-replay, third-party gate, Alexa CA/SSRF, Twilio proxy HMAC, WS Origin & OS single-worker lock merged (`fe9afa9`) | **COMPLETED** |
| **WS12 (Emotion Intelligence)** | Canonical **8-label taxonomy** + frozen Pydantic contract + override/disagreement rules merged (`ac8bbb8`); classifiers, fusion & expressive synthesis (`WS12.2–WS12.6`) not started | **WS12.1.2 COMPLETED** · **`WS12.2–WS12.6` NOT STARTED** |
| **WS13.0–WS13.2 (Windows Desktop)** | Architecture plan (`12d956e`), `pywebview` shell + DPAPI + NTFS junction hardening (`cb0545c`), Voice Studio zero-shot synthesis (`ebbcbe9`), CI job (`996de18`) | **COMPLETED** *(pending PR #1 Ubuntu fix)* |
| **WS13.2 Ubuntu CI Investigation** | WSL2 Ubuntu 24.04.5 LTS reproduction of `996de18` isolating `voxora doctor --json` failure (`omnivoice.__spec__ is None`, `1 failed, 179 passed, 2 skipped`) | **COMPLETED** (`Sandy` — fix awaiting authorization) |
| **WS13.3–WS13.7 (Release Path)** | Voice Profiles CRUD UI, Audio Library / Model Manager completion, `VOXORA_Setup.exe` packaging, clean-machine Windows 10/11 test & Friend Review kit | **NOT STARTED** |

### Contributor Attribution & Responsibilities
| Contributor / Role | Completed Responsibilities |
| :--- | :--- |
| **Santhosh** | Core Stages `0–1C`, `WS1–WS9` engineering implementation, evaluation scripts & benchmarks, initial docs & `WS13.0` planning |
| **Gokul / Santhosh** | GitHub repository creation and starter baseline setup (`T0.1`) |
| **Engineering & Independent Audits** | `WS10` stabilization (`1d91ed6`), `WS11.1–WS11.3` security hardening (`fe9afa9`), `WS12.1–WS12.1.2` emotion contract (`ac8bbb8`), `WS13.1–WS13.2` desktop shell, synthesis integration & CI split (`996de18`) |
| **Sandy (Project Owner)** | Project governance, approvals (`OWN-1..4` & `T0.2` PR #1 pending), Ubuntu 24.04.5 LTS WSL2 installation, CI environment provisioning (`voxora`, `Python 3.11.18`), isolated checkout (`996de18`) & dependency installation (`requirements-ci.txt`), Ubuntu CI failure reproduction (`1 failed, 179 passed, 2 skipped, 5 deselected`), root-cause identification (`voxora doctor --json` / `omnivoice.__spec__ is None`), and documentation reconciliation & tracker/archive updates (`a24aa41`) |

---

### Streaming & Expressive Latency Statement (Measured on RTX 4050 6 GB)
- **Streaming Clause Chunking (`/ws/synthesize`, `/synthesize/stream`):** First audio chunk ready in **`2.309 s` TTFA** on a 5-chunk paragraph vs **`12.891 s`** full non-streaming wait (`5.6x` faster time-to-first-audio).
- **Non-Streaming Warm Synthesis (`POST /synthesize`):** `~2.3–2.8 s` for a ~`3.7 s` utterance (`~14.5 s` cold start without `VOXORA_PRELOAD_MODEL=1`).
- **Verified Speed Scaling (`speed_ratio`):** `0.8 -> 7.390 s`, `1.0 -> 5.900 s`, `1.25 -> 5.180 s`.

## What Has Been Built vs What Remains Next

### Built on `feature/ws13-windows-desktop` (Code Baseline `996de18`)
1. **Working Voice Cloning Engine (`src/engine/`):** Generates `24 kHz` mono PCM-16 WAV audio (`0.125–0.425` warm RTF on RTX 4050 6 GB after `torch.inference_mode()` speedup), with AES-256-GCM encrypted profile storage, `VOXORA_MASTER_KEY` rotation, consent scopes, and immediate revocation deletion receipts.
2. **Security, Single-Worker Lock & Webhooks (`WS11`, `fe9afa9`):** Per-user profile ownership & legacy quarantine, spoken third-party consent anti-replay challenges & fail-closed checks across HTTP/SDK/adapter, Alexa X.509 CA/SSRF checks, Twilio reverse-proxy HMAC validation, WebSocket single-use tickets + `Origin` checks, OS-level `SingleWorkerFileLock`, and spread-LSB provenance watermarks.
3. **API, Web Dashboard, CLI & SDK (`WS4`, `WS8`, `WS10`):** FastAPI server, `/dashboard` PWA + live voice agent barge-in, `/listening-test` UI, `voxora` CLI, `VoxoraClient` / `AsyncVoxoraClient`, and Docker setup.
4. **Emotion Data Contract (`WS12.1.2`, `ac8bbb8`):** Canonical 8-label emotion taxonomy (`neutral`, `happy`, `sad`, `angry`, `fearful`, `surprised`, `calm`, `disgusted`) separated from delivery styles (`normal`, `whisper`) and contextual tags. *(Schema contract only; classifiers and multi-emotion synthesis are not built yet.)*
5. **Windows Desktop App (`WS13.0–WS13.2`, `996de18`):** `pywebview` (WebView2) desktop shell with DPAPI key protection, NTFS junction/reparse ancestor checks, `%LOCALAPPDATA%\VOXORA` isolation, single-use JS bootstrap token, `Host` validation, truthful Demo Mode, and Voice Studio zero-shot synthesis, playback, and WAV export.

### Outstanding Work Remaining
1. **Unblock PR #1 CI (`WS13.2-FIX` -> `WS13.2-VAL`):** Guard `importlib.util.find_spec()` in [src/voxora_cli.py](src/voxora_cli.py) against `__spec__ = None` test stubs (`omnivoice.__spec__ is None`), add regression test in [src/tests/test_cli_and_sdk.py](src/tests/test_cli_and_sdk.py), verify green Ubuntu + Windows CI reruns, and merge PR #1 into `master`.
2. **Desktop Feature Completion & Installer (`WS13.3–WS13.7`):** Implement **Voice Profiles** CRUD & consent UI (`WS13.3`), finish **Audio Library** & guided **Model Manager** functionality (`WS13.4`), build `VOXORA_Setup.exe` via PyInstaller `--onedir` + Inno Setup 6 (`WS13.5`), run clean-machine Windows 10/11 GUI & uninstall tests (`WS13.6`), and assemble Friend Review docs (`WS13.7`).
3. **Multilingual Quality, Emotion Models & Human Release Gate (`WS12.2–WS12.6`, `T7.2`):** Collect private owner EN/TA/Tanglish recordings (`OWN-1`), build text/audio emotion detection and expressive synthesis controllers (`WS12.2–WS12.6`), run blind 15+ listener Tamil human evaluation (`T7.2`), and complete `v0.1.0` (`T9.5`).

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
Current verification results on `996de184e27d4a85a1a1adb71bc3de96148462ef`: **`181 passed, 1 skipped, 5 deselected`** in sandboxed Windows `.venv` non-GPU run (`2/2` Windows-native DPAPI + live NTFS junction tests passed unsandboxed), **`154 files checked`** hygiene, Python compilation passed, JavaScript syntax (`node --check src/desktop/ui/app.js`) passed, and **`5 passed`** in the previously reported live GPU run (`python -m pytest -m gpu src/tests -v`). On Ubuntu 24.04.5 LTS WSL2 (`Python 3.11.18` + `requirements-ci.txt`), reproducing `offline-checks` yields **`1 failed, 179 passed, 2 skipped, 5 deselected, 4 subtests passed`** due to the known `voxora doctor --json` `omnivoice.__spec__ is None` test-stub failure (tracked as `WS13.2-FIX`). These checks do not guarantee clean-machine Windows 10/11 GUI compatibility (`WS13.6`).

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
**Still pending (`WS13.2-FIX`, `WS13.3–WS13.7`, `WS12.2–WS12.6`):** CLI `doctor` `omnivoice.__spec__` fix + PR #1 CI green gate & merge, Voice Profiles CRUD UI (`WS13.3`), Audio Library & guided Model Manager completion (`WS13.4`), Inno Setup `VOXORA_Setup.exe` packaging (`WS13.5`), interactive WebView2 clean-PC validation (`WS13.6`), automated emotion recognition & multi-emotion synthesis (`WS12.2–WS12.6`), and human listening evaluation (`T7.2`).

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
