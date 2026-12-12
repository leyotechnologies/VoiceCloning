# VOXORA Setup & Teammate Handover Guide (`SETUP.md`)

This step-by-step guide walks you through setting up, testing, and launching VOXORA (including the WS13.2 Windows Desktop Studio) on a clean development machine.

> **Current Handover Baseline:** Branch `feature/ws13-windows-desktop` · Commit `ebbcbe9c51de1f152b551461c827c2bf01d3e0be`

---

## 1. Prerequisites
- **Operating System:** Windows 10 / Windows 11 (required for `pywebview` / WebView2 desktop shell and Windows DPAPI secret storage; Linux/macOS supported for FastAPI server / CLI / offline tests)
- **Python:** **`Python 3.11.9`**
- **Git:** Standard Git CLI for checking out `feature/ws13-windows-desktop`
- **Microsoft Edge WebView2 Runtime:** Required on Windows 10/11 to render the VOXORA Desktop window (`Evergreen Runtime` from Microsoft)
- **NVIDIA GPU & CUDA:** Required for live OmniVoice synthesis (**CUDA-compatible GPU with `>= 6 GB` VRAM**). CPU synthesis is **not supported** for OmniVoice; offline unit tests, hygiene checks, and Desktop Demo Mode run without a GPU.

---

## 2. Clone, Checkout & Install Virtual Environment
```powershell
git clone https://github.com/leyotechnologies/VoiceCloning.git
cd VoiceCloning
git checkout feature/ws13-windows-desktop

python -m venv .venv
.\.venv\Scripts\Activate.ps1

pip install -r requirements.txt -r requirements-dev.txt
pip install .[desktop]
```

*(Note: `pip install .[desktop]` installs the `pywebview>=5.0` optional desktop dependency group and registers the `voxora` and `voxora-desktop` console/GUI entrypoints.)*

On Linux / macOS (headless API / CLI / tests only):
```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
```

---

## 3. Configure Secret Keys & Environment (CLI / Web Server / Tests)
1. Copy `.env.example` to `.env` (already ignored by `.gitignore`):
   ```powershell
   Copy-Item .env.example .env
   ```
2. Generate a fresh 32-byte AES-256 encryption key:
   ```powershell
   python scripts/gen_key.py
   ```
3. Paste the printed key into `VOXORA_MASTER_KEY` inside your shell or `.env`:
   ```powershell
   $env:VOXORA_MASTER_KEY = "<paste-key-here>"
   ```
   > **Warning:** Never commit `.env`, `*.key`, `*.pem`, or `*.wav` files to Git.
   > **Note for Desktop App Mode:** When launched via the Windows desktop app, VOXORA automatically manages a per-user DPAPI-protected master key under `%LOCALAPPDATA%\VOXORA\config\master_key.dpapi` and strips inherited developer `VOXORA_*` environment variables.

---

## 4. OmniVoice Model Setup & Licensing (External Only)
AI model weights are **external**, are **not bundled** with VOXORA or committed to Git, and carry **CC-BY-NC** (Non-Commercial) licensing restrictions. Users must verify all applicable model license terms before any commercial use or redistribution.

1. **For Windows Desktop Studio:** Place the `OmniVoice` weights folder (`config.json`, `model.safetensors`, tokenizer files, `audio_tokenizer/`) manually at:
   ```text
   %LOCALAPPDATA%\VOXORA\models\OmniVoice
   ```
   Desktop mode sets `VOXORA_REQUIRE_LOCAL_WEIGHTS=1`, which prevents unintended automatic model downloads if weights are missing.
2. **For CLI, Uvicorn Server, and Live GPU Tests:** Place local `OmniVoice` weights inside `models/OmniVoice/` (unless overridden via `VOXORA_MODEL_DIR`).
3. *(Optional for live GPU tests)* Place a clean `5–20 s` `.wav` clip at `test_samples/librispeech/reference.wav`.

Verify installed Python dependencies and CUDA visibility:
```powershell
python scripts/env_check.py
```

---

## 5. Run Verification Checks & Tests
Activate `.venv` (`.\.venv\Scripts\Activate.ps1`) before running checks:

- **Offline / Non-GPU Test Suite:**
  ```powershell
  python -m pytest -m "not gpu" src/tests -v
  ```
- **Focused WS13 Desktop Tests (Offline):**
  ```powershell
  python -m pytest -m "not gpu" src/tests/test_ws13_desktop_shell.py src/tests/test_ws13_desktop_synthesis.py -v
  ```
- **Hygiene, Python Compilation & JavaScript Syntax:**
  ```powershell
  python scripts/pre_commit_check.py --all
  python -m compileall -q src evaluation scripts
  node --check src/desktop/ui/app.js
  ```
- **Live GPU Suite (requires CUDA GPU, `OmniVoice` weights, and `reference.wav`):**
  ```powershell
  python -m pytest -m gpu src/tests -v
  ```

### Reported WS13.2 Verification Snapshot
On the development workstation (`feature/ws13-windows-desktop` @ `ebbcbe9c51de1f152b551461c827c2bf01d3e0be`):
- Non-GPU tests: **`179 passed, 5 deselected`**
- GPU tests (previously reported run): **`5 passed`**
- Hygiene check: **`154 files checked`** (passed)
- Python `compileall`: **passed**
- JavaScript syntax (`node --check src/desktop/ui/app.js`): **passed**

> These numbers are the reported development-machine verification results and do **not** guarantee clean-machine behavior across every Windows PC. Interactive Edge WebView2 GUI testing and Windows installer packaging (`VOXORA_Setup.exe`) remain pending (`WS13.3–WS13.6`).

---

## 6. Launch the Windows Desktop App (`VOXORA — AI Voice Studio`)
Ensure `.venv` is active and `pip install .[desktop]` is installed:

```powershell
# Method 1 — Windowless desktop launcher script:
pythonw scripts/launch_voxora_desktop.pyw

# Method 2 — Registered GUI entrypoint:
voxora-desktop
```

### Diagnosing Launch Failures
- **Missing `pywebview` error dialog:** Run `pip install .[desktop]` inside the active `.venv`.
- **WebView2 Runtime error dialog:** Install Microsoft Edge WebView2 Evergreen Runtime on Windows 10/11 and relaunch.
- **No weights / Demo Mode:** Confirm `%LOCALAPPDATA%\VOXORA\models\OmniVoice` contains `config.json` and `.safetensors` weights and confirm an NVIDIA CUDA GPU is available (`CPU` synthesis is unsupported).
- **Inspect redacted runtime logs & headless diagnostics:**
  ```powershell
  python src/desktop/launcher.py --headless-smoke
  ```
  Logs are saved (with secrets redacted) at `%LOCALAPPDATA%\VOXORA\logs\desktop.log` and `%LOCALAPPDATA%\VOXORA\logs\backend.log`. Corrupted `%LOCALAPPDATA%\VOXORA\config\master_key.dpapi` files are never silently overwritten; restore the matching Windows user account or key backup if encrypted profiles exist.

---

## 7. Alternative: Start CLI / FastAPI Web Server Directly
```powershell
uvicorn api.app:app --app-dir src --host 127.0.0.1 --port 8000
```
Open **http://127.0.0.1:8000/docs** (or **http://127.0.0.1:8000/dashboard**).
