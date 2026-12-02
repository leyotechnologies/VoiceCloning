# Experiments 001 & 002 Calibrated Re-Score (`EXP_001_002_RESCORE_v2.md`)

**Date:** 2026-12-02  
**Primary Scorer:** `microsoft/wavlm-base-plus-sv` (`transformers.WavLMForXVector`) via [evaluation/speaker_sim.py](file:///D:/Claude/VOXORA/evaluation/speaker_sim.py)  
**Cross-Check Scorer:** `speechbrain/spkrec-ecapa-voxceleb` (`speechbrain==1.1.2`, `LocalStrategy.COPY` on Windows)  
**Calibration Set:** 20 LibriSpeech `dev-clean` (`validation`) speakers × 3 utterances = 60 utterances (`60` same-speaker pairs, `1,710` different-speaker pairs; gitignored in `data/librispeech_dev_clean_20/`).

---

## 1. Speaker-Similarity Scale Calibration (20 Speakers × 3 Utterances)

### 1.1 `microsoft/wavlm-base-plus-sv` Distribution & Operating Points
| Metric | Value |
| :--- | :---: |
| **Same-speaker (`n = 60`)** `mean ± std [min, max]` | `0.9647 ± 0.0269` `[0.8718, 0.9973]` |
| **Different-speaker (`n = 1,710`)** `mean ± std [min, max]` | `0.6754 ± 0.1685` `[0.1896, 0.9659]` |
| **Equal Error Rate (EER)** | `5.13%` (`0.0513`) |
| **Threshold at EER** | **`0.9033`** |
| **Threshold at FAR = 1%** | **`0.9331`** *(actual FAR = `0.99%`, FRR = `10.00%`)* |

### 1.2 SpeechBrain `spkrec-ecapa-voxceleb` Cross-Check (`n = 60` same / `1,710` diff)
*(Note: `LocalStrategy.SYMLINK` failed on Windows without Developer Mode (`WinError 1314`); `LocalStrategy.COPY` succeeded.)*

| Metric | Value |
| :--- | :---: |
| **Same-speaker (`n = 60`)** `mean ± std [min, max]` | `0.7792 ± 0.0866` `[0.5903, 0.9531]` |
| **Different-speaker (`n = 1,710`)** `mean ± std [min, max]` | `0.1056 ± 0.1003` `[-0.1351, 0.4978]` |
| **Equal Error Rate (EER)** | `0.00%` (`0.0000`) |
| **Threshold at EER** | **`0.4979`** |
| **Threshold at FAR = 1%** | **`0.3832`** *(actual FRR = `0.00%`)* |
| **Cross-model agreement (`WavLM-SV` vs `ECAPA`)** | Pearson `r = 0.5255`, Spearman `rho = 0.5529`, Decision agreement `@EER = 94.75%`, `@FAR=1% = 98.08%` |

---

## 2. TTS Impostor Checks & Explanation of the `0.908` Anomaly

| Impostor Pair | `WavLM-SV` Score | `WavLM-SV` Verdict (`@FAR=1% = 0.9331`) | `SpeechBrain ECAPA` Score | `ECAPA` Verdict (`@FAR=1% = 0.3832`) |
| :--- | :---: | :---: | :---: | :---: |
| Kokoro `reference_1.wav` vs `spk 374` (`reference.wav`) | `0.4898` | Below threshold | `0.1443` | Below threshold |
| Kokoro `reference_1.wav` vs `spk 2035` (`2035-147960-0000`) | **`0.9078`** | Below `@FAR=1%` (`0.9331`), above `@EER` (`0.9033`) | **`0.0279`** | Below threshold |
| Kokoro `reference_1.wav` vs 20 speakers (`mean` / `max`) | `0.6154` / `0.9228` *(spk 5338)* | **All 60 below `@FAR=1%`** (`0.9331`) | `0.1205` / `0.3829` | **All 60 below `@FAR=1%`** (`0.3832`) |

**Why did Kokoro `reference_1.wav` score `0.9078` against LibriSpeech speaker `2035` under `WavLM-SV`?**
- `microsoft/wavlm-base-plus-sv` exhibits a broad, positively skewed different-speaker tail (`mean = 0.6754`, `std = 0.1685`, `max = 0.9659`) where clean studio-read, same-gender English voices overlap heavily between `0.75` and `0.93`.
- Kokoro `reference_1.wav` is a clean American female synthetic voice, and LibriSpeech speakers `2035`, `5338`, and `6345` are clean female English readers—creating a false-accept collision near the `WavLM-SV` EER boundary (`0.9033`, where FAR is `5.13%`).
- Raising the `WavLM-SV` operating threshold to `FAR = 1%` (`0.9331`) rejects all 60 Kokoro-vs-LibriSpeech impostor pairs (`max = 0.9228`), while SpeechBrain `spkrec-ecapa-voxceleb` separates Kokoro from `spk 2035` cleanly (`0.0279` vs `EER = 0.4979`).

---

## 3. Re-Scored Experiments 001 & 002 Against Calibrated Thresholds (`n = 1` each)

| Experiment | Generated Audio | Reference Audio | `WavLM-SV` Score (`FAR=1% = 0.9331`) | `SpeechBrain ECAPA` Score (`FAR=1% = 0.3832`) |
| :--- | :--- | :--- | :---: | :---: |
| **Exp 001 (English)** | `outputs/omnivoice/first_english_clone.wav` | `test_samples/librispeech/reference.wav` | **`0.9847`** — **above threshold** (`0.9847 >= 0.9331` FAR=1% and `0.9033` EER) | **`0.9076`** — **above threshold** (`0.9076 >= 0.3832` FAR=1% and `0.4979` EER) |
| **Exp 002 (Tamil)** | `outputs/omnivoice/tamil_clone_001.wav` | `test_samples/librispeech/reference.wav` | **`0.9364`** — **above threshold** (`0.9364 >= 0.9331` FAR=1%, margin `+0.0033`, and `>= 0.9033` EER) | **`0.7292`** — **above threshold** (`0.7292 >= 0.3832` FAR=1% and `0.4979` EER) |

*(Control against all 20 unrelated LibriSpeech speakers: Exp 001 mean `0.6852`, max `0.8970` — below `WavLM-SV` EER/FAR=1% thresholds; Exp 002 mean `0.6924`, max `0.8800` — below `WavLM-SV` EER/FAR=1% thresholds.)*

---

## 4. Methodological Caveats

1. **Sample size `n = 1`:** Both Exp 001 and Exp 002 represent a single generated utterance from a single reference speaker (`LibriSpeech 374`). Single-utterance scores cannot support broad claims about voice preservation.
2. **Cross-lingual bias (Exp 002):** Both `WavLM-SV` and `spkrec-ecapa-voxceleb` are trained primarily on English VoxCeleb data. Cross-lingual similarity (English reference -> Tamil generated speech) is biased by language, phoneme inventory, and prosody shifts; note Exp 002 sits only `+0.0033` above the `WavLM-SV` `FAR=1%` threshold (`0.9364` vs `0.9331`).
3. **WER caveat:** `WER = 0.0` on a single English sample (`n = 1`) with `SenseVoiceSmall` is **not** evidence of general speech quality, robustness, or Tamil intelligibility.
