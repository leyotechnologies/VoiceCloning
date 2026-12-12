# VOXORA Setup & Teammate Handover Guide (`SETUP.md`)

This step-by-step guide walks you through setting up, testing, and launching VOXORA (including the WS13.2 Windows Desktop Studio) on a clean development machine.

> **Current Reconciled Baselines (`2026-12-12`):** Branch `feature/ws13-windows-desktop` · **Code / CI reproduction baseline:** `996de184e27d4a85a1a1adb71bc3de96148462ef` · **Documentation reconciliation commit:** `a24aa413cbb3b79cefe045c511c111b26b0dd4c9` *(followed by Excel archive/consistency commit at branch tip)* · **`master` baseline:** `ac8bbb8c35b6561145982a9d953346764518475d` (PR #1 open / blocked on Ubuntu CI doctor fix)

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

### Reconciled Verification & CI Status (`996de184e27d4a85a1a1adb71bc3de96148462ef`)
- **Windows Dev `.venv` (`python -m pytest -m "not gpu" src/tests -v`):** **`181 passed, 1 skipped, 5 deselected, 4 subtests passed`** inside sandbox (`test_windows_native_ntfs_junction_rejection` skipped on sandboxed `mklink /J` `Access is denied`; `2/2` `TestWS13WindowsNativeIntegration` DPAPI + live NTFS junction tests passed when run unsandboxed).
- **Previously Reported GPU Run (`python -m pytest -m gpu src/tests -v` on `ebbcbe9`):** **`5 passed`** (requires RTX GPU + local weights + `reference.wav`).
- **Hygiene, Compile & JS Syntax:** `scripts/pre_commit_check.py --all` (`154 files checked`), `python -m compileall -q src evaluation scripts`, and `node --check src/desktop/ui/app.js` all passed.
- **GitHub Actions PR #1 (`run 48956163403` on `996de18`):**
  - `VOXORA CI / windows-desktop-checks` (`windows-latest`): **PASSED** (installs `requirements-ci.txt`, `requirements-dev.txt`, `pywebview>=5.0`, `psutil`; runs `pre_commit_check.py --all`, `compileall`, `node --check`, and WS13 desktop shell/synthesis non-GPU tests).
  - `VOXORA CI / offline-checks` (`ubuntu-latest`): **FAILED** at `Run non-GPU pytest suite` (with `Run unittest discover` skipped).
- **Ubuntu 24.04.5 LTS WSL2 Exact Reproduction (`Sandy`, `Python 3.11.18` + `requirements-ci.txt` on `996de18`):**
  - Result: **`1 failed, 179 passed, 2 skipped, 5 deselected, 4 subtests passed`**
  - Failing test: `src/tests/test_cli_and_sdk.py::TestVoxoraSDKAndCLI::test_cli_keygen_doctor_serve_and_local_watermark_check`
  - Root cause: `conftest.py` / `src/tests/__init__.py` stub `omnivoice` via `types.ModuleType("omnivoice")` (`__spec__ = None`) when `omnivoice` is absent from `requirements-ci.txt`, causing `importlib.util.find_spec("omnivoice")` in `src/voxora_cli.py` (`collect_doctor_report()`) to raise `ValueError: omnivoice.__spec__ is None`.
- **Test-Only Mocks vs Production Security:** Non-Windows unit tests in `src/tests/test_ws13_desktop_shell.py` patch `desktop.security.protect_bytes` / `unprotect_bytes` solely inside `TestWS13DesktopShell.setUp()` when `sys.platform != "win32"`; production `src/desktop/security.py` remains strictly Windows DPAPI-only and fails closed on non-Windows hosts or corrupted `master_key.dpapi` files.

> These results verify dev Windows `.venv`, GitHub `windows-desktop-checks`, and the local Ubuntu 24.04.5 LTS WSL2 reproduction; they do **not** guarantee clean-PC behavior across every Windows machine. PR #1 merge into `master`, `WS13.2-FIX`, `WS13.3–WS13.7` (Profiles CRUD, Audio Library/Model Manager completion, `VOXORA_Setup.exe`, clean Windows PC testing), and `WS12.2–WS12.6` remain outstanding.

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
