# VOXORA WS13 — Windows Desktop Application Architecture Audit & Release Plan

**Workstream:** `WS13 — VOXORA — AI Voice Studio (Friend Review Edition)`  
**Initial Planning Phase:** `WS13.0 — Architecture Audit & Release Planning` (`12d956e`, `2026-12-11`)  
**Current Implementation Status (`2026-12-12`):** `WS13.0–WS13.2`, Cross-Platform CI Remediation (`996de184e27d4a85a1a1adb71bc3de96148462ef`), WSL2 investigation (`WS13.2-WSL`), and docs/tracker reconciliation (`a24aa413cbb3b79cefe045c511c111b26b0dd4c9`) completed on `feature/ws13-windows-desktop`; `WS13.2-FIX` (`voxora doctor --json` `omnivoice.__spec__` guard), `WS13.2-VAL`, `WS13.3–WS13.7`, and PR #1 merge remain **pending**  
**Repository:** `D:\Claude\VOXORA`  
**Feature Branch:** `feature/ws13-windows-desktop` (**Code / CI reproduction baseline:** `996de184e27d4a85a1a1adb71bc3de96148462ef`; **Documentation reconciliation commit:** `a24aa413cbb3b79cefe045c511c111b26b0dd4c9`)  
**Verified `master` Baseline:** `ac8bbb8c35b6561145982a9d953346764518475d`  
**Target Operating System:** Windows 10 / Windows 11 (x64), non-technical end users (no Python, Git, VS Code, or terminal required)  

---

## 1. Baseline & Scope Verification

Verified on `D:\Claude\VOXORA` prior to authoring this plan:

- `master` HEAD matches `ac8bbb8c35b6561145982a9d953346764518475d` with a clean working tree.
- Canonical WS12 emotion taxonomy on `master` is confirmed at **eight labels**: `WS12_EMOTION_LABELS = ("neutral", "happy", "sad", "angry", "fearful", "surprised", "calm", "disgusted")`, kept strictly separate from vocal delivery styles (`normal`, `whisper`), contextual tags (`sarcasm`, `urgency`, `curiosity`, `empathy`, `reassurance`, `excitement`, `confidence`, `uncertainty`), and undetermined states (`unknown`, `ambiguous`).
- Feature flag `VOXORA_WS12_EMOTION_ENABLED` defaults to disabled; actual emotion recognition classifiers, multimodal fusion models, and multi-emotion synthesis controls remain future WS12 phases (`WS12.2–WS12.6`).
- Historical experiments (`experiments/`), `master`, and existing test artifacts remain untouched.

---

## 2. Existing Architecture Audit Findings

Direct inspection of `src/`, `pyproject.toml`, `requirements.txt`, `requirements-ci.txt`, `.venv/`, and `models/` established the following facts:

### 2.1 Backend, API, and Security Surfaces
- **FastAPI Backend ([src/api/app.py](file:///D:/Claude/VOXORA/src/api/app.py)):** Exposes 30+ routes covering profile CRUD/export/revoke/delete (`/profiles*`), spoken consent challenge/verification (`/profiles/consent-challenge`, `/profiles/verify-consent`), synthesis (`/synthesize`, `/synthesize/long`, `/synthesize/batch`, `/synthesize/stream`, `/ws/ticket`, `/ws/synthesize`), language registry & preprocessing/rewriting (`/languages`, `/text/preprocess`, `/text/rewrite`), provenance watermark check (`/watermark/verify`), voice agent & ASR (`/agent/chat`, `/asr/transcribe`), listening study (`/listening-test*`), diagnostics/observability (`/health`, `/ready`, `/metrics`), and static web UI (`/dashboard`, `/manifest.webmanifest`, `/sw.js`).
- **Security & Concurrency ([src/api/security.py](file:///D:/Claude/VOXORA/src/api/security.py)):** Enforces `VOXORA_API_KEYS` ownership isolation, legacy unowned profile quarantine, single-use WebSocket tickets with pre-accept `Origin` validation, rate limits, bounded uploads, `GpuInferenceCoordinator` serialized GPU execution, strict CSP / `X-Frame-Options: DENY` headers, and Windows `msvcrt.locking` `SingleWorkerFileLock` in `VOXORA_ENV=production`.
- **Current Web UI ([src/api/ui.py](file:///D:/Claude/VOXORA/src/api/ui.py)):** Server-rendered dark-theme (`#0b1120`) HTML5/CSS3/ES6 page (`DASHBOARD_HTML`, 1,774 lines) with Web Audio mic recording, profile registration/export/revocation, TTS playback, WebSocket streaming, and voice agent barge-in. No Node build pipeline is currently required.

### 2.2 Desktop Compatibility Gaps Identified in Existing Code
Inspecting initialization and file paths revealed five concrete gaps that WS13 implementation must address cleanly without altering OmniVoice synthesis parameters:

1. **Relative Import-Time Mutable Paths (`Program Files` Permission Blocker):**
   - `src/api/app.py` instantiates `voice_profile_manager = VoiceProfileManager(...)` at module import time using default `"storage/profiles"` (`VoiceProfileManager.__init__` does not currently fall back to `VOXORA_STORAGE_DIR` when omitted).
   - `_LISTENING_LOG` defaults to relative `"outputs/listening_eval.jsonl"`.
   - `OmniVoiceAdapter._run_inference()` defaults `model_path` to relative `"models/OmniVoice"`.
   - Standard Windows apps installed under `C:\Program Files\VOXORA\` cannot write inside the install directory. All mutable state (encrypted profiles, audio library, logs, worker lock, Hugging Face cache, downloaded models, first-run master key) must be redirected to `%LOCALAPPDATA%\VOXORA\` via explicit environment overrides (`VOXORA_STORAGE_DIR`, `VOXORA_MODEL_DIR`, `VOXORA_OUTPUT_DIR`, `HF_HOME`).
2. **Encryption Master Key Bootstrapping:**
   - `SecureStorage` ([src/engine/profile/storage.py](file:///D:/Claude/VOXORA/src/engine/profile/storage.py)) requires a 32-byte base64 `VOXORA_MASTER_KEY`. Non-technical Windows users cannot run `scripts/gen_key.py`. The desktop launcher must generate a fresh per-user key on first launch and protect it with Windows DPAPI (stored under `%LOCALAPPDATA%\VOXORA\config\`), never shipping a static key in the installer.
3. **Hard CUDA Requirement in `OmniVoiceAdapter`:**
   - `OmniVoiceAdapter.preload()` and `_run_inference()` ([src/engine/provider/omnivoice.py](file:///D:/Claude/VOXORA/src/engine/provider/omnivoice.py)) hardcode `torch_dtype=torch.float16, device_map="cuda:0"`, `ResourceMonitor` gates inference on CUDA free VRAM (`2.5 GB` cold / `0.75 GB` warm), and `_run_cpu_fallback()` raises `ResourceExhaustedError("CPU fallback is not supported for OmniVoice inference (CPU compatibility unverified).")`.
   - Consequently, a friend's PC without an NVIDIA CUDA GPU **cannot run OmniVoice TTS today**. The desktop app must detect hardware honestly, keep Demo Mode + UI exploration + watermark verification + profile management UX operational on any Windows 10/11 PC, and surface clear GPU requirement guidance rather than faking CPU inference or silently swallowing errors. *(Optional verified CPU inference could be evaluated separately later, never assumed working without tests.)*
4. **Disk Footprint & Dependency Weight:**
   Measured directly on the development machine:
   - `.venv/` total size: **`8,240.3 MB` (~8.05 GB)**
     - `torch==2.8.0+cu128` alone: **`7,082.8 MB`** (~6.92 GB including CUDA runtime DLLs)
     - Large non-inference/secondary packages in `.venv`: `llvmlite` (`116.3 MB`), `scipy` (`112.7 MB`), `transformers` (`111.4 MB`), `pyarrow` (`88.7 MB`), `gradio` (`75.5 MB` — unused by FastAPI/Desktop), `pandas` (`71.9 MB`), `sympy` (`71.7 MB`), `modelscope` (`50.2 MB`), `sklearn` (`42.0 MB`), `jieba` (`41.1 MB`), `numpy` (`33.0 MB`), `numba` (`27.8 MB`).
   - `models/` total size: **`4,177.5 MB` (~4.08 GB)**
     - `models/OmniVoice`: **`4,092.7 MB`** (~4.00 GB)
     - `models/speechbrain_ecapa`: **`84.9 MB`**
   - Additional Hugging Face models loaded dynamically on demand (`microsoft/wavlm-base-plus-sv` during profile embedding if ECAPA/custom extractor is not used, and `openai/whisper-large-v3-turbo` for `/asr/transcribe` or spoken consent) auto-download into `HF_HOME` if uncached.
5. **Missing Host `ffmpeg` Binary & Toolchain Audit:**
   - `ffmpeg` is not installed on the current host PATH (`pydub` emits a `RuntimeWarning`). Core `24 kHz` mono PCM-16 WAV and `8 kHz` G.711 u-law export work purely via `soundfile`/`numpy`/`scipy`/`wave`, whereas MP3 and Opus export depend on `ffmpeg`.
   - Installed packaging tools verified on host: `node` / `npm` are present; **`pyinstaller`, `nuitka`, `cargo`/`rustc` (Tauri), Inno Setup (`ISCC.exe`), NSIS (`makensis.exe`), and WiX** are **not yet installed** and are prerequisites for WS13.1/WS13.5 build machines.

---

## 3. Recommended Desktop & Packaging Architecture

**Selected Stack (Hybrid Desktop Architecture):**
- **Desktop Shell:** **`pywebview`** wrapping Windows **Microsoft Edge WebView2**
- **Desktop Frontend:** Dedicated static **HTML5 / CSS3 / ES6** single-page Studio UI (`src/desktop/ui/`) styled in VOXORA's premium dark theme, communicating exclusively with the embedded local FastAPI API over `http://127.0.0.1:<ephemeral_port>`
- **Python Backend Bundling:** **PyInstaller (`--onedir`)** bundling a trimmed desktop dependency profile (excluding unused `gradio`, dev/test packages, `.git`, `.venv`, models, and private assets)
- **Windows Installer:** **Inno Setup 6** (`VOXORA_Setup.exe`, LZMA2 compression, Start Menu + optional Desktop shortcut, `.ico` branding, version metadata, Add/Remove Programs uninstaller, optional WebView2 Evergreen check, and user-data cleanup prompt)

### Why This Stack Over Alternatives

| Option Evaluated | Assessment | Decision |
| :--- | :--- | :--- |
| **`pywebview` + WebView2** | Uses built-in Edge Chromium runtime on Windows 10/11; tiny (~2–5 MB Python wrapper); provides native window chrome, app icon, native file open/save dialogs, single-process lifecycle management, and clean shutdown hooks. | **Selected** |
| **Tauri (Rust + WebView2)** | Produces very small shell (~10 MB) and strong sandboxing, but requires installing Rust/Cargo + MSVC build tools (absent on host), dual build toolchains, and separate IPC/sidecar binary supervision while still shipping the multi-hundred-MB/multi-GB Python+Torch runtime alongside it. | Deferred (unnecessary complexity for Friend Review) |
| **PySide6 (`QWebEngineView`) / Electron** | Adds ~150–250 MB duplicate Chromium runtime when Windows 10/11 already ships WebView2, plus Qt LGPL/commercial packaging complexity. | Rejected |
| **PyInstaller `--onedir`** vs **`--onefile`** | `--onefile` extracts hundreds of MB / multiple GB into `%TEMP%` on every startup, triggering slow cold launches and Windows Defender scans. `--onedir` launches near-instantly inside Inno Setup install dir. | **Selected (`--onedir`)** |
| **PyInstaller** vs **Nuitka** | PyTorch + `transformers` + `scipy` + `numba`/`cryptography` Nuitka builds take hours and frequently hit MSVC C++ template/dynamic-import breakages. PyInstaller handles Python scientific/FastAPI stacks reliably with an explicit `.spec` file. | **Selected (PyInstaller)** |
| **Inno Setup 6** vs **NSIS / MSIX** | Declarative `.iss` script, native Windows x64 `Program Files` + per-user install modes, built-in `AppData` cleanup prompts on uninstall, and clean `DiskSpanning` support if CUDA slices exceed 2 GB. | **Selected (Inno Setup 6)** |

---

## 4. Expected Installer Size Range & Assumptions

Because `torch==2.8.0+cu128` alone is **`7.08 GB`** unpacked, installer size depends strictly on whether CUDA PyTorch libraries are bundled or fetched/selected separately. **OmniVoice (`4.09 GB`) and HF weights are never bundled in `VOXORA_Setup.exe`** due to size and CC-BY-NC licensing.

### Two Clean Distribution Tiers (Recommended Hybrid Strategy)

| Build Profile | What Is Inside `VOXORA_Setup.exe` | Unpacked App Size | Expected `VOXORA_Setup.exe` Size | Capabilities Out of the Box |
| :--- | :--- | :--- | :--- | :--- |
| **1. Friend Review Base Installer (CPU/Demo Default)** *(Recommended primary share)* | PyInstaller `--onedir` using `requirements-ci.txt` + `pywebview` + desktop UI + FastAPI/engine/security/audio contracts (`torch` CPU wheel, no CUDA DLLs, no `gradio`, optional bundled static `ffmpeg` toggle) | **~550–900 MB** | **~220–380 MB** (`+ ~30 MB` if `ffmpeg.exe` bundled) | Installs quickly on any Windows 10/11 PC (no GPU needed). Launches immediately into **Demo Mode**, System Diagnostics, Hardware/Disk Checks, Emotion Studio (WS12.1 taxonomy explorer), Profile UX preview/validation, Watermark check, and Audio Library. |
| **2. Local CUDA Edition (Optional RTX Build)** | Same desktop app + PyInstaller bundle with `torch+cu128` CUDA runtime (`cudart`, `cublas`, `cudnn`, etc.) pruned of `gradio`/dev tools | **~4.8–7.2 GB** | **~2.3–3.8 GB** *(requires Inno Setup `DiskSpanning=yes` `.bin` data files due to Windows 2 GB PE executable ceiling)* | Enables live local GPU synthesis on RTX `>= 6 GB` VRAM once the user installs licensed weights via **Model Manager**. |

**Assumptions:** Zero `.git`, `.venv`, `storage/`, `outputs/`, `test_samples/*.wav`, `.env`, or `models/` included in either installer.

---

## 5. Backend Integration Strategy

To guarantee security, reliability, and zero code duplication:

1. **Same VOXORA FastAPI Engine:** The desktop launcher (`src/desktop/launcher.py`) binds an ephemeral localhost socket on `127.0.0.1:0` (or dynamically probes a free port in `127.0.0.1`), starts Uvicorn single-worker programmatically on an internal thread/subprocess supervising `api.app:app`, and passes environment variables **before** importing/starting the backend:
   - `VOXORA_HOST=127.0.0.1` (strictly loopback; never `0.0.0.0`)
   - `VOXORA_STORAGE_DIR=%LOCALAPPDATA%\VOXORA\storage`
   - `VOXORA_MODEL_DIR=%LOCALAPPDATA%\VOXORA\models`
   - `VOXORA_OUTPUT_DIR=%LOCALAPPDATA%\VOXORA\outputs`
   - `HF_HOME=%LOCALAPPDATA%\VOXORA\models\hf_cache`
   - `VOXORA_MASTER_KEY=<per-user DPAPI-protected 32-byte key>`
   - `VOXORA_API_KEYS=desktop_user:<ephemeral-per-launch-secret>`
2. **Session Token Isolation:** Every launch generates a fresh high-entropy session API key in memory (`secrets.token_urlsafe(32)`). Only the desktop shell injects that key into the WebView client session (`X-API-Key` + `/ws/ticket` flow), preventing arbitrary browser tabs or local scripts from calling the local API unauthenticated. Token values are masked from logs.
3. **Desktop Health & Lifecycle Supervision:**
   - Launcher polls `GET http://127.0.0.1:<port>/health` until ready while displaying a lightweight native splash/loading state.
   - Window `closing` hook triggers graceful Uvicorn `server.should_exit = True` (or `SIGINT`/terminate + bounded wait + `SingleWorkerFileLock` release) so **zero orphaned Python/GPU processes** remain after closing the window.
   - Because `SingleWorkerFileLock` uses `%LOCALAPPDATA%\VOXORA\storage\.voxora_worker.lock`, double-clicking the desktop icon a second time fails closed or focuses cleanly without corrupting process-local GPU state or WS tickets.
4. **CSP Header Compatibility:** The desktop WebView UI is served cleanly from `http://127.0.0.1:<port>/studio` (or desktop route) so existing strict security headers (`default-src 'self'`, `connect-src 'self' ws: wss:`, `media-src 'self' blob:`) work identically without relaxing security.

---

## 6. Model Setup & Download Strategy

- **No Auto-Download on Startup or Install:** Installer and first launch never silently download multi-GB model weights.
- **Explicit Model Manager Workflow:**
  1. Check disk space (`>= 10 GB` free recommended for OmniVoice + HF speaker/ASR caches), CUDA availability, and VRAM (`>= 6 GB` total / `>= 2.5 GB` free).
  2. Display the upstream license summary (**OmniVoice weights: CC-BY-NC non-commercial**) and require an explicit user acknowledgement checkbox before initiating download or pointing to an existing local `OmniVoice` directory.
  3. Support **Import Local Folder** (browse to an existing `models/OmniVoice` folder) OR **Managed Download** into `%LOCALAPPDATA%\VOXORA\models\OmniVoice` with resumable progress, cancel handling, and post-download integrity verification (required config/tokenizer files + `model.safetensors` SHA-256 verification against a pinned manifest).
  4. Re-use Hugging Face Hub (`HF_HOME`) safely for auxiliary models (`microsoft/wavlm-base-plus-sv`, `speechbrain/spkrec-ecapa-voxceleb`, `openai/whisper-large-v3-turbo`) only when triggered by the corresponding feature with clear user-facing download status.

---

## 7. Licensing Blockers & Compliance Matrix

| Component | License Status (Verified / Observed) | Impact on WS13 Distribution |
| :--- | :--- | :--- |
| **VOXORA source code** (`src/`) | Internal project codebase | Permitted for Friend Review binary packaging (`VOXORA_Setup.exe`). |
| **`k2-fsa/OmniVoice` code** | Apache-2.0 (`models/OmniVoice/README.md`) | Permissive; retain Apache-2.0 license notice in About / `LICENSES.md`. |
| **`OmniVoice` pretrained weights** | **CC-BY-NC** (`models/OmniVoice/README.md`) | **HIGH COMPLIANCE BLOCKER:** Non-commercial only (Emilia training data). Must **NOT** be bundled inside `VOXORA_Setup.exe` or used commercially. Optional non-commercial Friend Review setup requires user acceptance + attribution. |
| **`microsoft/wavlm-base-plus-sv`** | Check HF model card (`VoxCeleb`/Microsoft terms) | Do not bundle in installer; fetch only on user opt-in if needed for enrollment/consent checks. |
| **`speechbrain/spkrec-ecapa-voxceleb`** | Apache-2.0 code / VoxCeleb pretrained weights | Do not bundle in installer; verify commercial terms separately (`D5`). |
| **`openai/whisper-large-v3-turbo`** | MIT | Permissive; keep external in `HF_HOME` cache (~1.5+ GB) due to size. |
| **Optional `ffmpeg.exe`** | LGPL v2.1+ or GPL v3 (build-dependent) | If bundled for MP3/Opus export, use LGPL-compliant shared/static build with notices OR omit and disable MP3/Opus cleanly (`24 kHz WAV` + `8 kHz u-law` work natively without `ffmpeg`). |
| **`pywebview` & core PyPI stack** | BSD / MIT / Apache-2.0 | Include third-party license notices in installer / About VOXORA screen. |

---

## 8. Security & Privacy Requirements

1. **Zero Embedded Secrets:** No `VOXORA_API_KEYS`, `VOXORA_MASTER_KEY`, `GEMINI_API_KEY`, Twilio/Alexa secrets, `.env`, or `.pem`/`.key` files packaged in executable or installer.
2. **Zero Bundled Private Audio:** Never ship `test_samples/*.wav`, development profiles, or personal voice recordings. Any Demo Mode sample audio must be synthetic/neutral tone fixtures or explicitly licensed public/generated non-personal demo assets shipped transparently as read-only demo fixtures.
3. **Loopback-Only Binding & Ephemeral Session Auth:** Backend listens strictly on `127.0.0.1` and validates the per-launch session token across REST and `/ws/ticket` upgrades.
4. **Encrypted Consent & Revocation Preserved:** Existing AES-256-GCM storage, audio quality gate, spoken consent enforcement for `third_party` profiles, consent scope checks, SHA-256 export integrity hashes, and immediate file deletion + `deletion_receipt` remain untouched.
5. **Log Redaction:** File logs (`%LOCALAPPDATA%\VOXORA\logs\desktop.log`) and System Diagnostics viewer redact API keys, `VOXORA_MASTER_KEY`, file system usernames if exported, and user synthesis text.
6. **Clean Uninstaller Separation:** Inno Setup `[UninstallDelete]` removes binaries under `{app}`; during uninstall, explicitly prompt the user whether to **keep or delete** `%LOCALAPPDATA%\VOXORA\` (profiles, models, generated audio, logs).

---

## 9. Desktop UI Architecture (`VOXORA — AI Voice Studio`)

- **Theme & Visual System:** Refined dark Slate/Midnight design (`#0b1120` canvas, `#111827`/`#1e293b` elevated cards, subtle gradient accents `#38bdf8`, high-contrast WCAG-compliant typography, clear loading skeletons, zero gimmicky animations).
- **Persistent Top/Header Indicators:** Brand title (`VOXORA — AI Voice Studio`), **Demo Mode** badge (when active), Engine status pill (`Ready` / `Starting` / `CUDA Ready` / `CPU Only — Inference Unavailable`), and quick link to **Feedback / Bug Bundle Export**.
- **Nine Primary Sidebar Navigation Sections:**
  1. **Dashboard:** Real-time app version, engine status, model availability, detected GPU/VRAM or CPU mode, verified supported languages (`Tamil`, `English`, `Tanglish`), Demo Mode status banner, genuine recent session synthesis log (never fabricated), and primary action shortcut to Voice Studio.
  2. **Voice Studio:** Text input, language selector (`Tamil`, `English`, `Tanglish`), active consent-cleared profile picker, Synthesize button (normal / long / streaming toggle), `speed_ratio` control (`0.5–2.0`, enabled only where supported by route/engine), truthful available emotion/delivery control (`neutral`/`whisper` native + pace planner disclosure), audio waveform/player, and Save WAV export. Clear disabled/info state when GPU/model weights are unavailable unless Demo Mode walkthrough is selected.
  3. **Voice Profiles:** Profile list & status (`active`/`revoked`), Create Profile flow (recording `5–60 s` WAV `>= 16 kHz` or uploading WAV with clear QC feedback), explicit `self` vs `third_party` spoken-consent workflow, Export Data (`deletion_receipt` / consent audit), and Delete/Revoke confirmation.
  4. **Emotion Studio:** Interactive viewer for the approved **eight-label canonical taxonomy** (`neutral`, `happy`, `sad`, `angry`, `fearful`, `surprised`, `calm`, `disgusted`), strictly separated from **Delivery Styles** (`normal`, `whisper`) and **Contextual Tags** (`sarcasm`, `urgency`, `curiosity`, etc.). Displays an explicit capability notice explaining that WS12.1 defines the contract schema while automatic emotion detection, multimodal fusion, and full multi-emotion expressive synthesis are **Coming Soon (WS12.2–WS12.6)**—choosing an emotion here inspects schema contracts rather than claiming expressive acoustic output.
  5. **Audio Library:** Lists generated WAV/u-law files actually stored in `%LOCALAPPDATA%\VOXORA\outputs\` (associated with profile ID), with playback, duration/sample-rate/watermark inspection, Save As export, and delete.
  6. **Model Manager:** Model inventory (`OmniVoice`, optional `ECAPA` / `WavLM` / `Whisper`), local disk-space check, CUDA/VRAM compatibility check, checksum integrity status, CC-BY-NC license acceptance card, local folder import, and optional guided setup.
  7. **System Diagnostics:** Genuine OS build, bundled Python version, app version, CPU cores/RAM, GPU model & free/total VRAM (when `torch.cuda.is_available()`), backend `/health` + `/ready`, storage availability, and redacted diagnostics bundle export button for friend bug reports.
  8. **Settings:** Storage/model directory viewer, optional `ffmpeg` path config, optional `GEMINI_API_KEY` user-entered slot (stored DPAPI-encrypted locally, off by default), Demo Mode toggle, and security status summary.
  9. **About VOXORA:** App version, open-source/model license notices (`Apache-2.0`, `CC-BY-NC`), privacy guarantees, and friend-review feedback instructions.

### Mandatory Demo Mode Design (Truthful by Construction)
- Activates automatically when `OmniVoice` weights or a CUDA GPU are unavailable (or when toggled on by user), with a prominent top banner: **"Demo Mode Active — Simulated Walkthrough (AI model weights / CUDA GPU not configured)"**.
- Lets the friend explore all 9 screens, test live client-side/backend **deterministic capabilities that genuinely work without GPU weights** (e.g., EN/TA/Tanglish text normalization preview via `/text/preprocess`, WS12 8-label emotion contract validator, WAV format/QC validation preview, watermark verification on demo WAVs, and System Diagnostics) **plus** clearly labeled simulated Studio preview cards marked `[DEMO PREVIEW — Pre-bundled synthetic sample, not live voice cloning]` alongside a 1-click **"Configure Real Model / Hardware Check"** guide.

---

## 10. Phased Implementation Plan (`WS13.0–WS13.7`)

- **WS13.0 — Architecture Audit & Plan (Current):** Repo inspection, dependency sizing, security/license review, create `docs/WS13_WINDOWS_DESKTOP_RELEASE_PLAN.md`, update `docs/VOXORA_Project_Tracker.csv`.
- **WS13.1 — Desktop Shell (`src/desktop/`):** Implement `pywebview` shell, app icon/branding, ephemeral localhost server supervisor, clean shutdown hook, DPAPI key manager, and `%LOCALAPPDATA%\VOXORA\` directory bootstrap.
- **WS13.2 — Backend Path & Auth Wiring:** Update `app.py` / `omnivoice.py` / `VoiceProfileManager` startup env resolution (`VOXORA_STORAGE_DIR`, `VOXORA_MODEL_DIR`, `VOXORA_OUTPUT_DIR`) cleanly without changing generation logic or breaking existing API/CLI/tests; add session capabilities endpoint for hardware/demo truth reporting.
- **WS13.3 — Studio UI Implementation:** Implement all 9 navigation panels, audio playback/export, Profile consent UX, Emotion Studio WS12 taxonomy explorer, Model Manager checks, System Diagnostics + redacted log export.
- **WS13.4 — Truthful Demo Mode:** Bundle minimal clearly-labeled synthetic demo assets + wire genuine offline backend tools (`preprocess_for_synthesis`, QC validation, watermark verifier, WS12 schema validator) alongside simulated synthesis preview banners.
- **WS13.5 — PyInstaller & Inno Setup Packaging:** Add trimmed desktop spec/requirements, install Inno Setup 6 + PyInstaller on build host, produce `VOXORA_Setup.exe` (and document optional CUDA slice build), exclude `.venv`/`.git`/`models/`/`storage/`/secrets.
- **WS13.6 — Automated & Clean-Machine Verification:** Run existing pytest suite, hygiene check, compileall, desktop startup/shutdown automated smoke tests, plus **clean Windows 10/11 PC test** (no Python/Git/VS Code; test Demo Mode, non-GPU behavior, GPU synthesis if hardware present, uninstall).
- **WS13.7 — Friend Review Release Package:** Finalize `VOXORA_Release_Notes.md`, `VOXORA_User_Guide.md`, `VOXORA_Test_Report.md`, and structured friend feedback form.

---

## 11. Testing & Clean-Machine Verification Plan

### Automated Development Verification
- `python scripts/pre_commit_check.py --all` (ensure zero `.wav`/`.key`/`.env`/`models`/`storage` violations; `154` files checked)
- `python -m compileall -q src evaluation scripts` and `node --check src/desktop/ui/app.js`
- `python -m pytest -m "not gpu" src/tests -v` (`181 passed, 1 skipped, 5 deselected` in sandboxed `.venv`, plus `2/2` Windows-native tests unsandboxed; Ubuntu WSL2 `996de18` currently `1 failed, 179 passed, 2 skipped, 5 deselected` pending `WS13.2-FIX`)
- `python -m pytest -m gpu src/tests -v` (on RTX 4050 baseline when packaging changes interact with backend paths; `5 passed` reported at `ebbcbe9`)
- Desktop lifecycle tests: launch desktop backend on ephemeral port, authenticate with per-launch session token, verify `/health` and `/ready`, navigate all views, close window, confirm zero orphaned `python`/`uvicorn` child processes and clean release of `.voxora_worker.lock`.

### Clean Windows 10/11 Friend-PC Acceptance Gate
Must be tested on at least one separate Windows machine without Python, Git, or developer tools installed:
1. Run `VOXORA_Setup.exe` under standard Windows user account; confirm Start Menu + Desktop icons launch smoothly.
2. Verify first launch with no GPU / no model weights enters **Demo Mode** cleanly with accurate hardware diagnostics.
3. Navigate all 9 sections; test EN/TA/Tanglish normalization preview, audio playback, file save/export, and diagnostics bundle export.
4. Test Model Manager validation & error states (insufficient disk/VRAM, missing license acceptance, invalid folder).
5. On a CUDA-enabled test machine with user-placed licensed weights: enroll consented WAV profile, synthesize Tamil/English/Tanglish, verify playback, watermark verify, and consent revocation/deletion.
6. Uninstall via Windows Settings / Apps & Features and confirm clean removal and clear user-data prompt behavior.

---

## 12. Risks, Open Decisions & Mitigations

| Risk / Question | Impact | Mitigation |
| :--- | :--- | :--- |
| **CUDA `torch` bundle exceeds single-file PE 2 GB limit** | Installer fails or swells to ~3 GB+ if `torch+cu128` is bundled in base `VOXORA_Setup.exe`. | Ship lean CPU/Demo `VOXORA_Setup.exe` (~220–380 MB) as primary Friend Review installer, with separate CUDA edition (`DiskSpanning=yes`) or verified Model/GPU setup flow. |
| **Friend PC lacks NVIDIA GPU (`_run_cpu_fallback` disabled)** | Live OmniVoice TTS returns `ResourceExhaustedError` on non-CUDA PCs. | Make Demo Mode first-class; clearly show GPU requirement on Dashboard & Model Manager; never misrepresent CPU mode as supported unless a separate verified CPU benchmark succeeds. |
| **Missing `ISCC.exe` / `pyinstaller` / `ffmpeg` on current host** | Cannot compile installer until build tools are installed on dev/CI machine. | Add explicit WS13.1/WS13.5 build-machine setup instructions; bundle static LGPL `ffmpeg` only if MP3/Opus export is required, otherwise keep WAV/u-law clean. |
| **Windows Defender / SmartScreen False Positives on unsigned `.exe`** | Unsigned PyInstaller + Inno Setup `.exe` triggers Windows SmartScreen warning on friend's PC. | Compute and publish SHA-256 checksums, document SmartScreen bypass guidance honestly in `VOXORA_User_Guide.md`, or code-sign if certificate is available. |
| **WebView2 missing on older unpatched Windows 10** | Blank window if Edge WebView2 Evergreen runtime is absent. | Include Inno Setup runtime detection / Microsoft Evergreen bootstrapper fallback check. |

---

## 13. Expected WS13 Release Deliverables

1. `VOXORA_Setup.exe` (installed app, launcher, VOXORA `.ico`, Start Menu/Desktop shortcuts, uninstaller)
2. `VOXORA_Release_Notes.md` (exact feature matrix, known limitations, SHA-256 hash)
3. `VOXORA_User_Guide.md` (plain-English friend walkthrough, Demo Mode vs GPU Mode, consent & privacy guide)
4. `VOXORA_Test_Report.md` (automated test logs + clean Windows 10/11 test checklist results)
5. Friend Feedback Template (guided checklist covering installation, UI clarity, Demo Mode, Tamil/English/Tanglish tests if hardware supports, and bugs)
