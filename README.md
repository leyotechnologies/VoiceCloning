# VOXORA — Voice Cloning Project (Beginner-Friendly Guide)

Welcome! **VOXORA** is an AI voice-cloning tool that runs on your own computer.  
You give it a short, clear recording of someone's voice (with their permission), and it can speak new written sentences in that same voice.

> **Current Status:** The core voice engine is working and verified (`stage-1c-verified`), and the code is live on GitHub.  
> **Target Deadline:** `2026-12-13` · For the full task sheet, open [`docs/VOXORA_Project_Tracker.xlsx`](docs/VOXORA_Project_Tracker.xlsx) or [`docs/VOXORA_Project_Tracker.csv`](docs/VOXORA_Project_Tracker.csv).

---

## Live Project Progress & Team Scoreboard

### Overall Progress Bars
| Metric | Visual Progress | Count |
| :--- | :--- | :--- |
| **Project Stages Completed** | `██████░░░░░░░░░░░░░░` **27%** | **3 / 11** stages done (`1` next up, `7` upcoming) |
| **Tracker Tasks Completed** | `██░░░░░░░░░░░░░░░░░░` **10%** | **7 / 73** tasks done (`66` open to claim!) |
| **Master Features Verified** | `███░░░░░░░░░░░░░░░░░` **15%** | **19 / 129** verified (`16` partial, `94` not started) |

### Visual Stage Map
```mermaid
flowchart LR
    S0["Stage 0: Setup (Done)"] --> S1["Stage 1/1B: Baseline (Done)"]
    S1 --> S1C["Stage 1C: Real Engine (Done)"]
    S1C --> S2["Stage 2: Tamil Eval (NEXT)"]
    S2 --> S3["Stage 3: Streaming"]
    S3 --> S4["Stage 4: Tamil Text"]
    S4 --> S5["Stage 5: Experiments"]
    S5 --> S6["Stage 6: Controls"]
    S6 --> S7["Stage 7: Voice Agent & UI"]
    S7 --> S8["Stage 8: Listening Test"]
    S8 --> S9["Stage 9: v0.1.0 Release"]

    style S0 fill:#2ecc71,stroke:#1e8449,color:#ffffff
    style S1 fill:#2ecc71,stroke:#1e8449,color:#ffffff
    style S1C fill:#2ecc71,stroke:#1e8449,color:#ffffff
    style S2 fill:#f39c12,stroke:#b9770e,color:#ffffff
```

### Stage-by-Stage Breakdown
| Stage | Goal (Plain English) | Progress | Status |
| :--- | :--- | :--- | :--- |
| **Stage 0** | Setup Python, AI model & first English/Tamil clips | `██████████` **100%** | **Done** (`Santhosh`) |
| **Stage 1 / 1B** | Real 6 GB GPU checks, working similarity score, fixed tests | `██████████` **100%** | **Done** (`Santhosh`) |
| **Stage 1C** | 5x speed fix, AES-256 encryption, consent rules, API & GPU tests | `██████████` **100%** | **Done** (`Santhosh`) |
| **WS0 (GitHub)** | Repo created, code pushed & team setup (`1 / 6` tasks done) | `██░░░░░░░░` **17%** | **In Progress** (`Gokul / Santhosh` on `T0.1`) |
| **Stage 2** | Pick Tamil speech checker, scorecard & voice tests `003-005` | `░░░░░░░░░░` **0%** | **Next Up** *(Claim a task!)* |
| **Stage 3** | Stream speech sentence-by-sentence & faster server startup | `░░░░░░░░░░` **0%** | Open |
| **Stage 4** | Clean numbers/dates & convert Tanglish to Tamil script | `░░░░░░░░░░` **0%** | Open |
| **Stage 5** | Full voice experiments (length, noise, comparison charts) | `░░░░░░░░░░` **0%** | Open |
| **Stage 6** | Speaking pace & emotion controls | `░░░░░░░░░░` **0%** | Open |
| **Stage 7** | Web dashboard & live mic-to-voice AI assistant | `░░░░░░░░░░` **0%** | Open |
| **Stage 8** | Listening quality test with 15+ Tamil speakers | `░░░░░░░░░░` **0%** | Open |
| **Stage 9** | License check, privacy doc, demo video & `v0.1.0` launch | `░░░░░░░░░░` **0%** | Open |

### Team Contribution Scoreboard ("Who Built What So Far")
| Contributor | Contribution Bar | Completed Work | Milestones / Tasks |
| :--- | :--- | :--- | :--- |
| **Santhosh** | `█████████████████░░░` | **7 tasks** (`6` solo + `1` shared) | Built Stages `0`, `1/1B`, `1C`, core engine, encryption, API, GPU tests, docs & GitHub push (`T0.1`) |
| **Gokul** | `███░░░░░░░░░░░░░░░░░` | **1 task** (`1` shared) | Created & initialized the GitHub repository (`T0.1`) |
| **Team Slots Open!** | `░░░░░░░░░░░░░░░░░░░░` | **66 tasks up for grabs** | Pick a task in [`VOXORA_Project_Tracker.xlsx`](docs/VOXORA_Project_Tracker.xlsx), push a branch & put your name on the board! |

> **How to climb the board:** Pick any blank task in [`VOXORA_Project_Tracker.xlsx`](docs/VOXORA_Project_Tracker.xlsx), work on your branch (`ws<N>/<task-id>-short-name`), pass the checks, and update your row + this scoreboard in your Pull Request!

---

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

### Step 4: Start the Voice Server
```powershell
uvicorn api.app:app --app-dir src --host 127.0.0.1 --port 8000
```
Once running, open **http://127.0.0.1:8000/docs** in your browser to see and test all API endpoints visually!

> **Important Safety Notice:** Do **not** expose this server to the public internet yet—user login keys (`T3.1`) are still in the pending task list.

---

## What Each Folder Is For

| Folder / File | What's Inside (Plain English) | On GitHub? |
| :--- | :--- | :--- |
| `src/api/` | Web server & endpoints where requests arrive (`/profiles`, `/synthesize`, `/health`) | Yes |
| `src/engine/` | The brain: AI model connector, voice storage encryption, GPU memory safety | Yes |
| `src/tests/` | Automated tests that verify nothing is broken (`78` fast + `4` live GPU) | Yes |
| `evaluation/` | Speaker-matching check (checks if cloned voice sounds like the real person) | Yes |
| `scripts/` | Small helper tools (make a secret key, check computer GPU/Python setup) | Yes |
| `docs/` | Project tracker spreadsheet, benchmark reports, and past step logs | Yes |
| `experiments/` | Older test scripts saved for reference | Yes |
| `test_samples/` | Sample text/metadata for testing (`.wav` audio files stay local) | Text only |
| `models/` | Huge AI model brain files (too large for GitHub) | **No** (`.gitignore`) |
| `storage/`, `data/`, `outputs/` | Saved user voices, downloaded datasets, and generated `.wav` audio | **No** (`.gitignore`) |
| `.venv/`, keys, `.env` | Your personal Python folder and private secret keys | **No** (`.gitignore`) |
