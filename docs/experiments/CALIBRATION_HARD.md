# Harder Cross-Channel & Noise Calibration (`CALIBRATION_HARD.md` — `T1.3`)

**Date:** 2026-12-07  
**Dataset:** First 10 LibriSpeech `dev-clean` speakers × 3 utterances (`30` clips) from `data/librispeech_dev_clean_20/` degraded into `8 kHz` phone-band and `~10 dB` SNR additive noise; cross-checked against `test_samples/reference_1.wav` (Kokoro TTS).  
**Raw Data:** [`calibration_hard.json`](file:///D:/Claude/VOXORA/docs/experiments/calibration_hard.json) · Script: [`evaluation/calibrate_hard.py`](file:///D:/Claude/VOXORA/evaluation/calibrate_hard.py)

## Results

| Scorer | Stress Condition | Same-Speaker `mean` (`min`) | Diff-Speaker `mean` (`max`) | EER (`@Threshold`) | Threshold `@FAR=1%` (`FRR`) | Kokoro TTS Max |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| **`SpeechBrain ECAPA`** | Clean vs `8 kHz` Phone-Band | `0.6421` (`0.5364`) | `0.0997` (`0.3568`) | **`0.00%`** (`0.5364`) | `0.3262` (**FRR `0.0%`**) | `0.3316` |
| **`SpeechBrain ECAPA`** | Clean vs `~10 dB` Noise | `0.6564` (`0.4426`) | `0.0850` (`0.3695`) | **`0.00%`** (`0.4426`) | `0.3195` (**FRR `0.0%`**) | `0.3316` |
| **`WavLM-SV`** | Clean vs `8 kHz` Phone-Band | `0.9641` (`0.8460`) | `0.6586` (`0.9537`) | `3.40%` (`0.9233`) | `0.9403` (FRR `10.0%`) | `0.9123` |
| **`WavLM-SV`** | Clean vs `~10 dB` Noise | `0.9282` (`0.8412`) | `0.6497` (`0.9503`) | `6.67%` (`0.8927`) | `0.9346` (**FRR `46.67%`**) | `0.9123` |

## Recommendation (`D2`)
- **Use `SpeechBrain spkrec-ecapa-voxceleb` as VOXORA's primary verification metric** (`EER = 0.00%` even under `8 kHz` phone compression and `10 dB` background noise), keeping `WavLM-SV` only as a secondary diagnostic check (note its `46.67%` false-reject rate at `FAR=1%` in `10 dB` noise).
