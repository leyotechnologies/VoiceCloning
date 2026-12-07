# VOXORA Beginner Setup Guide (`SETUP.md`)

This step-by-step guide walks you through installing and running VOXORA on a fresh Windows or Linux computer.

---

## 1. Prerequisites
- **Python 3.11** (verified with `Python 3.11.9`)
- **Git** (for team branch workflow)
- **Optional for live AI audio:** NVIDIA GPU with `>= 6 GB` VRAM and CUDA drivers (offline unit tests and API structure tests work on any CPU laptop without a GPU)

---

## 2. Clone & Install
```powershell
git clone https://github.com/leyotechnologies/VoiceCloning.git
cd VoiceCloning

python -m venv .venv
.\.venv\Scripts\Activate.ps1

pip install -r requirements.txt -r requirements-dev.txt
```

On Linux / macOS:
```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
```

---

## 3. Configure Secret Keys & Environment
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
   > **Warning:** Never commit `.env`, `*.key`, `*.pem`, or `*.wav` files to Git. Activate the safety check with `python scripts/pre_commit_check.py`.

---

## 4. Download Local Models (For Live GPU Speech Only)
Models are excluded from Git because they are several gigabytes in size.
1. Place the local `OmniVoice` weights inside `models/OmniVoice/`.
2. Hugging Face models (`microsoft/wavlm-base-plus-sv`, `speechbrain/spkrec-ecapa-voxceleb`, `openai/whisper-large-v3`) auto-cache in `~/.cache/huggingface/hub` on first use.
3. Optional GPU test reference audio: place a clean `5-20 s` WAV clip at `test_samples/librispeech/reference.wav`.

Verify hardware and installed dependencies:
```powershell
python scripts/env_check.py
```

---

## 5. Run Tests
- **Fast offline suite (works without GPU/models):**
  ```powershell
  python -m pytest src/tests -v
  ```
- **Real GPU end-to-end suite (requires CUDA + `models/OmniVoice` + `reference.wav`):**
  ```powershell
  python -m pytest -m gpu src/tests -v
  ```
- **Standard `unittest` suite (skips GPU tests unless `VOXORA_RUN_GPU_TESTS=1`):**
  ```powershell
  python -m unittest discover -s src/tests -v
  ```

---

## 6. Start the Server
```powershell
uvicorn api.app:app --app-dir src --host 127.0.0.1 --port 8000
```
Open **http://127.0.0.1:8000/docs** (or the Dashboard at **http://127.0.0.1:8000/dashboard**).
