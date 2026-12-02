# Experiment 001 Audit (`EXP_001_AUDIT.md`)

**Audit Date:** 2026-12-02  
**Audited Artifacts (Read-Only, Unmodified):**
- `evaluate_step_10.py`
- `outputs/omnivoice/experiment_001.json`
- `outputs/omnivoice/evaluation_001.json`
- `outputs/omnivoice/evaluation_001.md`

---

## 1. Inspection of `evaluate_step_10.py`

### 1.1 Audio Files Compared for SIM-o
- **Reference audio:** `D:/Claude/VOXORA/test_samples/librispeech/reference.wav` (16,000 Hz, mono, PCM_16, 14.53 s, LibriSpeech speaker `374`, utterance `374-180298-0000`).
- **Generated audio:** `D:/Claude/VOXORA/outputs/omnivoice/first_english_clone.wav` (24,000 Hz, mono, PCM_16, 11.19 s).
- Both files are loaded via `omnivoice.eval.utils.load_eval_waveform(..., sample_rate=16000, device=torch.device("cuda:0"), return_numpy=False)` (default `max_seconds=None`).
- **Is the reference compared with itself?** No (`REFERENCE_AUDIO` and `GENERATED_AUDIO` are distinct paths).
- **Is a trimmed copy used?** No (`max_seconds=None` in both calls, so full waveforms are used; `first_english_clone.wav` is resampled from 24 kHz to 16 kHz).

### 1.2 Transcript Usage in WER / ASR
- `load_reference_transcript()` reads `D:/Claude/VOXORA/test_samples/librispeech/transcript.txt` and stores it only in `results["reference_transcript_loaded"]`.
- **Is the transcript used as ASR output?** No. `evaluate_step_10.py` loads `funasr.AutoModel(model="iic/SenseVoiceSmall", device="cuda:0", ...)` (cached locally in ModelScope), runs ASR on `GENERATED_AUDIO`, strips `<|...|>` event/language tags, and computes `jiwer.compute_measures(hypothesis=text_normalize(hypothesis, "en"), truth=text_normalize(TARGET_TEXT, "en"))`.
- Reported WER in `evaluation_001.json` is `0.0` (23 hits, 0 substitutions, 0 deletions, 0 insertions).

---

## 2. Root Cause of Anomalous SIM-o (`0.9978`)

In `evaluate_step_10.py` (lines 115–126):
```python
from omnivoice.eval.models.ecapa_tdnn_wavlm import ECAPA_TDNN_WAVLM

similarity = ECAPA_TDNN_WAVLM(
    ssl_model_path=None,  # Use default wavlm_large from hub
    feat_dim=1024,
    channels=512,
    emb_dim=256,
    global_context_att=False,
    sr=16000
)
similarity = similarity.to(DEVICE)
similarity.eval()
```

By contrast, OmniVoice's official evaluation script (`omnivoice/eval/speaker_similarity/sim.py`, lines 127–138) loads a fine-tuned speaker verification checkpoint (`wavlm_large_finetune.pth`) into `ECAPA_TDNN_WAVLM`:
```python
state_dict = torch.load(sv_model_path, map_location=lambda storage, loc: storage)
worker_model.load_state_dict(state_dict["model"], strict=False)
```

In this environment:
- Only the base SSL checkpoint (`wavlm_large.pt` under `C:\Users\santh\.cache\s3prl\download\...`) is present locally.
- No speaker-verification fine-tuned checkpoint (`wavlm_large_finetune.pth`) is loaded or present on disk.
- Consequently, the entire `ECAPA_TDNN_WAVLM` speaker-embedding head (`feature_weight`, `instance_norm`, `layer1`–`layer4`, `conv`, `pooling`, `bn`, `linear`) runs with **random, untrained weights** (and `BatchNorm1d` layers in `.eval()` mode with default identity running statistics), causing embeddings for arbitrary English/Tamil speech inputs to collapse near the same direction.

---

## 3. Sanity-Set Re-Computation

Using the same `ECAPA_TDNN_WAVLM` initialization as `evaluate_step_10.py` on `cuda:0` (without downloading any new models):

| Comparison | Audio A | Audio B | Cosine Similarity (SIM-o) |
| :--- | :--- | :--- | :--- |
| **(a) Reference vs itself** | `test_samples/librispeech/reference.wav` | `test_samples/librispeech/reference.wav` | `0.9999998211860657` (`1.0000`) |
| **(b) Reference vs different speaker** | `test_samples/librispeech/reference.wav` (LibriSpeech speaker `374`) | `test_samples/reference_1.wav` (Kokoro TTS speaker, 20.75 s)* | `0.9977385997772217` (`0.9977`) |
| **(c) Generated vs reference** | `outputs/omnivoice/first_english_clone.wav` | `test_samples/librispeech/reference.wav` | `0.997948169708252` (`0.9979`) |
| *(Extra)* Tamil generated vs reference | `outputs/omnivoice/tamil_clone_001.wav` | `test_samples/librispeech/reference.wav` | `0.9968178272247314` (`0.9968`) |

*\*Note on (b): Only one LibriSpeech sample (`test_samples/librispeech/reference.wav`) exists locally in the repository (and no LibriSpeech dataset files are cached locally); `test_samples/reference_1.wav` was used as an independent different-speaker voice sample without downloading new datasets or models.*

---

## 4. Audit Verdict

- **SIM-o (`0.9978` in `evaluation_001.json` / `evaluation_001.md`) is INVALID** as a speaker-similarity metric: an unrelated speaker (`reference_1.wav`) scores `0.9977` under the exact same setup because `ECAPA_TDNN_WAVLM` is missing its trained speaker-verification weights (`wavlm_large_finetune.pth`). Notice also that `(c)` changed slightly between the original run (`0.997849`) and this run (`0.997948`) because the speaker head is randomly initialized on every run.
- **WER (`0.0000`)** was legitimately computed by `SenseVoiceSmall` on `first_english_clone.wav` against `TARGET_TEXT`, not copied from `transcript.txt`.
- **Action needed before trusting speaker similarity:** Obtain/configure a genuinely trained speaker verification checkpoint (e.g., `k2-fsa/TTS_eval_models` `wavlm_large_finetune.pth` or an approved local speaker encoder) and verify clear separation between same-speaker and different-speaker baselines before reporting SIM-o.
