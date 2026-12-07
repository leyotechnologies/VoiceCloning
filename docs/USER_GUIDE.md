# VOXORA User Guide (`T9.5`)

Welcome to **VOXORA**, a privacy-first local voice cloning assistant for **Tamil (`ta`), English (`en`), Tanglish (`ta-en`)**, and experimental multilingual speech.

---

## 1. Quick Start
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
