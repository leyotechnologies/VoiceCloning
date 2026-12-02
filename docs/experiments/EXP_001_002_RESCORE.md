# Experiments 001 & 002 Re-Score (`EXP_001_002_RESCORE.md`)

**Date:** 2026-12-02  
**Speaker-Verification Model:** `microsoft/wavlm-base-plus-sv` (`transformers.WavLMForXVector`) via [evaluation/speaker_sim.py](file:///D:/Claude/VOXORA/evaluation/speaker_sim.py)  
**Policy:** Existing experiment outputs (`outputs/omnivoice/first_english_clone.wav`, `outputs/omnivoice/tamil_clone_001.wav`) and historical reports were **not** regenerated or modified.

---

## 1. Pre-Validation Sanity Set (`microsoft/wavlm-base-plus-sv`)

Validated on 3 held-out LibriSpeech `dev-clean` (`validation`) speakers (2 utterances each, gitignored in `data/librispeech_dev_clean/`) plus `test_samples/librispeech/reference.wav` (speaker `374`) and `test_samples/reference_1.wav` (Kokoro TTS voice):

| Check Category | Pair(s) | Cosine Similarity |
| :--- | :--- | :--- |
| **Ref vs Self** | `reference.wav` vs `reference.wav` | `1.000000` |
| **Ref vs Self** | `2035-147960-0000` vs self | `1.000000` |
| **Same-Speaker** | Speaker `2035` (`0000` vs `0001`) | `0.969819` |
| **Same-Speaker** | Speaker `2086` (`0000` vs `0001`) | `0.963272` |
| **Same-Speaker** | Speaker `2277` (`0000` vs `0001`) | `0.967553` |
| **Same-Speaker Summary** | 3 pairs (`min` / `mean`) | `0.9633` / `0.9669` |
| **Different-Speaker (LibriSpeech)** | 12 cross-speaker pairs (`min` / `max` / `mean`) | `0.4589` / `0.7987` / `0.6674` |
| **Extra Different-Speaker** | `reference.wav` (spk `374`) vs Kokoro `reference_1.wav` | `0.489814` |
| **Extra Different-Speaker** | `spk 374` vs `spk 2035` / `spk 2086` / `spk 2277` | `0.517926` / `0.704060` / `0.685282` |
| **Extra Different-Speaker** | Kokoro `reference_1.wav` vs `spk 2035` / `spk 2086` / `spk 2277` | `0.907843` / `0.491694` / `0.798733` |

**Validation Verdict:** **PASS.** `ref vs self = 1.0000`, all same-speaker pairs (`0.9633–0.9698`) exceed all different-speaker pairs (`0.4589–0.9078`), and `reference.wav` vs Kokoro `reference_1.wav` drops from the broken `0.9977` (untrained ECAPA head) to `0.4898`.

---

## 2. Re-Scored Experiment Results (`n = 1` per experiment)

| Experiment | Generated Audio | Reference Audio | Previously Reported SIM-o | Re-Scored WavLM-SV Cosine Sim |
| :--- | :--- | :--- | :--- | :--- |
| **Exp 001 (English)** | `outputs/omnivoice/first_english_clone.wav` | `test_samples/librispeech/reference.wav` | `0.9978` *(invalid, untrained head)* | **`0.984668`** (`0.9847`) |
| **Exp 002 (Tamil)** | `outputs/omnivoice/tamil_clone_001.wav` | `test_samples/librispeech/reference.wav` | `N/A` *(pending)* | **`0.936399`** (`0.9364`) |
| *(Control)* Exp 001 vs Kokoro | `first_english_clone.wav` | `test_samples/reference_1.wav` | — | `0.523945` (`0.5239`) |
| *(Control)* Exp 002 vs Kokoro | `tamil_clone_001.wav` | `test_samples/reference_1.wav` | — | `0.410192` (`0.4102`) |

---

## 3. Methodological Caveats & Limitations

1. **Sample size `n = 1`:** Both Exp 001 (English) and Exp 002 (Tamil) evaluate a single generated utterance from a single reference speaker (`LibriSpeech 374`). Single-sample scores cannot establish statistical generalization across speakers, accents, noise conditions, or text lengths.
2. **Cross-lingual bias (Exp 002):** `microsoft/wavlm-base-plus-sv` was trained primarily on English speaker-verification data (VoxCeleb). Cross-lingual speaker similarity (English reference -> Tamil generated speech) is confounded by phonetic, prosodic, and language-distribution differences, and does not by itself verify perceptual Tamil voice identity or Tamil pronunciation accuracy.
3. **WER limitation (Exp 001):** Although `evaluate_step_10.py` legitimately obtained `WER = 0.0` on `first_english_clone.wav` using `SenseVoiceSmall`, **`WER = 0` on a single English sample (`n = 1`) with SenseVoice is not evidence of general synthesis quality, robustness, or intelligibility** (especially for longer texts, rare words, numbers, or Tamil, where WER remains unvalidated).
