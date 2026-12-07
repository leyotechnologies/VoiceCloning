# VOXORA Automated Experiment Results (`RESULTS.md` — `T6.7`)

**Date:** 2026-12-07 · **Seed:** `42` · **GPU:** NVIDIA GeForce RTX 4050 Laptop (`5.997 GiB`, `float16`, `num_step=24`, `torch.inference_mode()`)  
**Raw Traceable JSON:** [`ws6_results.json`](file:///D:/Claude/VOXORA/docs/experiments/ws6_results.json) · Runner: [`experiments/run_ws6_experiments.py`](file:///D:/Claude/VOXORA/experiments/run_ws6_experiments.py)

---

## 1. `exp_004`: Reference Audio Length (`5 s` vs `10 s` vs `20 s` vs `30 s`, LibriSpeech spk `1272`)

| Ref Length | Prompt Time | Gen Time | Audio Dur | `ECAPA Sim` | `WavLM-SV Sim` | Naturalness Proxy | `Whisper WER` |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `5 s` | `6.964 s` *(ASR load)* | `1.913 s` | `4.51 s` | `0.7661` | `0.9454` | `5.00` | `0.0000` |
| `10 s` | `3.663 s` | `1.945 s` | `5.01 s` | `0.8421` | **`0.9823`** | `5.00` | `0.0000` |
| `20 s` | `4.296 s` | `2.980 s` | `5.23 s` | `0.8320` | `0.9619` | `5.00` | `0.0000` |
| `30 s` | `3.965 s` | `2.320 s` | `5.40 s` | **`0.8880`** | `0.9511` | `5.00` | `0.0000` |

**Takeaway:** `10 s` already delivers `0.8421` ECAPA and `0.9823` WavLM similarity; `30 s` achieves highest ECAPA (`0.8880`). `ref_text=None` adds ~`3.7–7.0 s` for on-the-fly Whisper transcription vs `~0.12 s` when `ref_text` is provided.

---

## 2. `exp_006`: Reference Audio Quality (`clean` vs `noise_10db` vs `phone_8khz`, spk `374`)

| Condition | Gen Time | Audio Dur | `ECAPA Sim` | `WavLM-SV Sim` | Naturalness Proxy | `Whisper WER` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **`clean`** | `2.398 s` | `5.63 s` | `0.8429` | `0.9855` | `5.00` | `0.0000` |
| **`noise_10db`** | `2.591 s` | `6.52 s` | **`0.7560`** *(-0.087)* | `0.9783` | **`3.57`** *(-1.43 clarity)* | `0.0000` |
| **`phone_8khz`** | `2.372 s` | `5.66 s` | `0.8449` | `0.9857` | `5.00` | `0.0000` |

**Takeaway:** `10 dB` background noise in the enrollment audio visibly lowers identity match (`-0.087` ECAPA) and degrades synthesized acoustic clarity (`5.00 -> 3.57`), confirming the necessity of the enrollment QC SNR gate (`T3.4`).

---

## 3. `exp_008`: Text Front-End Ablation (Raw vs Normalized `normalizer.py`)
Input: `"Dr. Kumar paid Rs. 1,250 on 07/12/2026 for 15 kg rice."`

| Variant | Whisper `large-v3` Heard Output | `ECAPA Sim` | Observations |
| :--- | :--- | :---: | :--- |
| **`en_raw`** | `"Dr. Kumar paid 1,287.712.2026 for 15kg rice."` | `0.8310` | **Severe distortion:** `"Rs. 1,250"` corrupted to `"1,287"`, `"07/12/2026"` read as `.712.`, currency unit dropped. |
| **`en_normalized`** | `"Dr. Kumar paid 1,250 rupees on December 7th, 2026 for 15 kilograms rice."` | **`0.8610`** | **100% semantically accurate:** every number, currency, date, and unit spoken cleanly (numeric string diff `WER=0.60` reflects Whisper re-abbreviating spoken words to digits `"1,250"` / `"7th"`). |

---

## 4. `T2.8`: Multilingual Cross-Lingual Smoke Test (English spk `374` -> `ta`, `hi`, `es`)

| Language | Gen Time | Audio Dur | `ECAPA Sim` | `WavLM-SV Sim` | `Whisper large-v3` Hypothesis | `CER` | `WER` |
| :--- | :---: | :---: | :---: | :---: | :--- | :---: | :---: |
| **Tamil (`ta`)** | `2.315 s` | `4.26 s` | `0.7843` | `0.9692` | `"வணக்கம் இந்தரு நாம் கோரல் தோரில் நுத்பம் பற்றி பேசுவம்"` | **`16.98%`** | `71.43%` |
| **Hindi (`hi`)** | `2.288 s` | `4.28 s` | `0.6621` | `0.9101` | `"नमस्ते आज हम नई आवाज टक्नीक के बारे में बात करेंगे।"` | **`4.76%`** | `11.76%` |
| **Spanish (`es`)** | `2.082 s` | `3.96 s` | `0.8091` | `0.9555` | `"Hoy vamos a probar las sintesis de voz multilingüe."` | **`12.96%`** | `30.00%` |

**Scope caveat:** Cross-lingual smoke tests are `n=1` per language from a single English speaker; Tanglish and multi-speaker native Tamil evaluation require `OWN-1` voice recordings and `WS7` human listeners.
