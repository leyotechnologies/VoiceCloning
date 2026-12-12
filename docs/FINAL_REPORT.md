# VOXORA Project Engineering Report (`FINAL_REPORT.md` — `T9.4` Draft)

**Historical Baseline Date:** 2026-12-07 · **Reconciled Status Addendum:** 2026-12-12 (`feature/ws13-windows-desktop` — code/CI reproduction baseline `996de184e27d4a85a1a1adb71bc3de96148462ef`, documentation reconciliation `a24aa413cbb3b79cefe045c511c111b26b0dd4c9`, `master` baseline `ac8bbb8c35b6561145982a9d953346764518475d`) · **Target Hardware:** NVIDIA GeForce RTX 4050 Laptop GPU (`5.997 GiB` VRAM), Windows 11, Python `3.11.9`, PyTorch `2.8.0+cu128`, OmniVoice `0.2.1`

---

## 1. Executive Summary
VOXORA implements a local, consent-enforced zero-shot voice cloning engine and FastAPI platform focused on **Tamil (`ta`), English (`en`), and Tanglish (`ta-en`)** while exposing OmniVoice's multilingual base (`600+` language codes) under strict experimental labeling.

Key engineering achievements verified on hardware:
- **Speed & VRAM Optimization:** Eliminated a ~`3.46 GB` autograd graph leak via `torch.inference_mode()` (`5.733 GB` -> `2.274 GB` prompt peak), achieving `0.125–0.425` warm RTF (`5.6x` streaming TTFA reduction via clause chunking: `2.309 s` first clause vs `12.891 s` full paragraph).
- **Security & Privacy:** AES-256-GCM encrypted profile storage (`VOXORA_MASTER_KEY`), atomic master-key rotation, path/symlink/null-byte protection, enrollment quality gate (SNR/clipping/loudness), spoken consent challenge verifier, append-only non-secret audit logs, SHA-256 deletion receipts, API keys + per-user isolation + sliding-window rate limits, single-GPU concurrency lock, and spread-LSB PCM-16 watermark with HMAC provenance.
- **Multilingual Front-End:** EN + TA text normalization (`100+` golden cases), phonetic + lexicon Tanglish-to-Tamil transliteration (`55+` golden cases), code-switch segmentation, pronunciation lexicon overrides, and pluggable formal/neutral/casual/slang LLM rewriter.
- **Full Stack & Evaluation Suite:** Web Dashboard PWA (`/dashboard`), Blind Listening UI (`/listening-test` + `evaluation/analyze_listening.py`), Whisper ASR route (`/asr/transcribe`), Twilio 8 kHz & Alexa webhooks, and automated evaluation (`evaluation/metrics.py`, `calibration_hard.json`, `ws6_results.json`).

---

## 2. Verified Accuracy & Limitations (Honest Assessment)
- **Speaker Verification (`calibration_hard.json`, `T1.3`):** `SpeechBrain ECAPA` achieves **`0.00%` EER** across clean, `8 kHz` phone-band, and `10 dB` noisy pairs, clearly outperforming `WavLM-SV` (`46.67%` FRR at `FAR=1%` in `10 dB` noise).
- **Speech Accuracy (`n=1` benchmarks):**
  - **English (`Exp 001` & `exp_004`/`006`):** `WER = 0.00%` across `5s–30s` clean/phone/noise prompts (`Whisper large-v3`); normalized `en_normalized` fixes raw `Rs. 1,250 on 07/12/2026` misreads observed in `en_raw`.
  - **Tamil (`Exp 002` & `t2_8_multilang`):** `Whisper large-v3` measured **`12.20%–16.98%` CER** on `n=1` English->Tamil samples (`whisper-large-v3-turbo` measured `23.17%` CER). Multi-speaker Tamil native recordings (`OWN-1`) and 15-listener human MOS/SMOS (`WS7`) are still required before claiming production Tamil quality.
  - **Licensing (`LICENSES.md`):** Pre-trained `OmniVoice` weights are licensed **CC-BY-NC** (non-commercial restriction unless replaced/retrained).

---

## 3. Post-T9.4 Milestones & Release-Readiness Addendum (`2026-12-12`)

Since the initial `T9.4` report, the repository advanced through three verified milestones (VOXORA remains **not yet production-ready** until all remaining release gates pass):

1. **`WS10–WS11` Production Security & Concurrency Hardening (`1d91ed6` -> `fe9afa9` on `master`):** Added CLI/SDK/Docker ops (`1d91ed6`), remediated P0–P1 findings across legacy unowned profile quarantine, route auth/rate/storage bounds, server-side single-use third-party spoken consent verification (`spoken_consent_verified is True` across HTTP/SDK/adapter), Alexa X.509 CA chain/SSRF/percent-decoded path validation, Twilio reverse-proxy HMAC validation, immediate async GPU lock cancellation under 30s default timeout, WebSocket pre-accept `Origin`/ticket enforcement, and cross-platform OS `SingleWorkerFileLock` (`msvcrt.locking` / `fcntl.flock`).
2. **`WS12.1–WS12.1.2` Emotion Intelligence Data Contract (`ac8bbb8` on `master`):** Established the provider-independent frozen Pydantic contract with 8 canonical emotions (`neutral`, `happy`, `sad`, `angry`, `fearful`, `surprised`, `calm`, `disgusted`), separate delivery styles (`normal`, `whisper`) and contextual tags, multimodal disagreement preservation, and manual override precedence (`VOXORA_WS12_EMOTION_ENABLED=0`; text/audio emotion recognition and multi-emotion expressive synthesis remain unimplemented pending `WS12.2–WS12.6`).
3. **`WS13.0–WS13.2` Windows Desktop Studio & Ubuntu WSL2 CI Investigation (`996de18` on `feature/ws13-windows-desktop`, PR #1 open):**
   - Built `pywebview` (WebView2) desktop shell, DPAPI key management, NTFS junction/reparse path isolation under `%LOCALAPPDATA%\VOXORA`, retry-safe control shutdown socket, strict `Host`/`VOXORA_*` hardening (`cb0545c`), and `POST /synthesize/zero-shot` Voice Studio integration (`ebbcbe9`).
   - Added cross-platform CI test isolation (`cdcce0d` -> `996de18`): GitHub PR #1 `windows-desktop-checks` (`windows-latest`) **passed** (`run 48956163403`), while `offline-checks` (`ubuntu-latest`) **failed**.
   - **Sandy (`Project Owner`)** installed `Ubuntu 24.04.5 LTS` on WSL2, provisioned the isolated CI environment (`voxora` non-root user, `Python 3.11.18`, system packages), checked out an isolated copy of `996de184e27d4a85a1a1adb71bc3de96148462ef`, installed `requirements-ci.txt` (CPU PyTorch) + dev packages, reproduced the exact Ubuntu failure (**`1 failed, 179 passed, 2 skipped, 5 deselected, 4 subtests passed`**), identified the root cause (`test_cli_keygen_doctor_serve_and_local_watermark_check` failing on `voxora doctor --json` with `ValueError: omnivoice.__spec__ is None` at `importlib.util.find_spec("omnivoice")` in [src/voxora_cli.py](file:///D:/Claude/VOXORA/src/voxora_cli.py#L81)), and completed documentation/tracker reconciliation (`a24aa413cbb3b79cefe045c511c111b26b0dd4c9`).

### Remaining Gate Requirements Before Controlled Beta / Release
1. Implement `omnivoice.__spec__` fix (`WS13.2-FIX`) + regression test, achieve green Ubuntu & Windows CI on PR #1 (`WS13.2-VAL`), and merge PR #1 into `master`.
2. Complete `WS13.3` Voice Profiles CRUD UI, `WS13.4` Audio Library / Model Manager completion, `WS13.5` `VOXORA_Setup.exe` packaging, and `WS13.6` clean Windows 10/11 validation.
3. Collect **`OWN-1`..`OWN-4`** (owner voice recordings, decisions D1–D7, optional live API keys, 15+ human Tamil listeners + native reviewer), finish `WS12.2–WS12.6` emotion models/expressive synthesis, run blind conversational listening evaluation (`T7.2`), install `ffmpeg` where host MP3/Opus export is needed, and complete branch protection (`T0.2`) + clean second-PC validation (`T0.6`).
