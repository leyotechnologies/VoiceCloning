# VOXORA Project Engineering Report (`FINAL_REPORT.md` — `T9.4` Draft)

**Date:** 2026-12-07 · **Target Hardware:** NVIDIA GeForce RTX 4050 Laptop GPU (`5.997 GiB` VRAM), Windows 11, Python `3.11.9`, PyTorch `2.8.0+cu128`, OmniVoice `0.2.1`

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

## 3. Remaining Human / External Dependencies
1. **`OWN-1`..`OWN-4`:** Owner clean/noisy EN/TA/Tanglish voice recordings, Decisions D1–D7, API keys (`GEMINI_API_KEY` etc.), and 15+ human Tamil listeners + native reviewer.
2. **External Infra/Deploy:** GitHub UI branch protection (`T0.2`), second-machine fresh clone check (`T0.6`), installing host `ffmpeg` for MP3/Opus (`T4.5`), real human listening data collection (`T7.2`), and optional comparative 2nd TTS model benchmark (`T6.5`).
