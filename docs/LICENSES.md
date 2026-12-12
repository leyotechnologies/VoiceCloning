# VOXORA License & Compliance Audit (`T9.2`)

**Status:** Draft inventory (verify third-party model cards before any commercial release).

| Component | Source / Package | Observed License | Commercial Use Note |
| :--- | :--- | :--- | :--- |
| **OmniVoice code** | `k2-fsa/OmniVoice` | Apache-2.0 (`models/OmniVoice/README.md`) | Permissive for code. |
| **OmniVoice pretrained weights** | `%LOCALAPPDATA%\VOXORA\models\OmniVoice` or `models/OmniVoice` (external only) | **CC-BY-NC** (`models/OmniVoice/README.md`) | **Non-commercial restriction!** Never bundled in Git or `VOXORA_Setup.exe`; cannot be shipped in commercial products without licensing or retraining cleanly. |
| **`pywebview` (`[project.optional-dependencies] desktop`)** | `pywebview>=5.0` (uses OS Microsoft Edge WebView2) | BSD-3-Clause | Optional Windows desktop shell wrapper (`pyproject.toml`); WebView2 Evergreen runtime is provided by Microsoft Windows / Edge. |
| **WavLM-Base-Plus-SV** | `microsoft/wavlm-base-plus-sv` | Check Hugging Face model card before distribution | Verify exact Microsoft/VoxCeleb license constraints before commercial deployment. |
| **SpeechBrain ECAPA** | `speechbrain/spkrec-ecapa-voxceleb` | Apache-2.0 library / VoxCeleb pretrained weights | Verify VoxCeleb pretrained weight terms for commercial products. |
| **Whisper large-v3 / turbo** | `openai/whisper-large-v3` | MIT | Evaluation / transcription helper. |
| **Core Python deps** | `FastAPI`, `PyTorch`, `cryptography`, `soundfile`, `numpy` | MIT / BSD / Apache-2.0 | Standard open-source permissive licenses (`requirements.txt`). |

> **Action Item (D5 / Release Gate):** Because pre-trained `OmniVoice` weights carry **CC-BY-NC**, keep commercial deployments separate or replace/retrain weights on commercially cleared data before commercial launch.
