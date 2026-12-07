# OmniVoice v0.2.1 Expressive Controls Audit (`T5.1`)

**Date:** 2026-12-07  
**Inspected Source:** `.venv/Lib/site-packages/omnivoice/models/omnivoice.py` (`generate()`, `_preprocess_all()`, `_resolve_instruct()`)

## Verified Findings

| Control | Native in `OmniVoice.generate()`? | Evidence & Behavior |
| :--- | :---: | :--- |
| **`speed` (`float`)** | **Yes** | `generate(..., speed=...)` scales `_estimate_target_tokens(..., speed=item_speed)` (`> 1.0` faster, `< 1.0` slower). |
| **`duration` (`float`)** | **Yes** | `generate(..., duration=...)` overrides estimated target audio token count via `int(durations[i] * frame_rate)` and overrides `speed`. |
| **`audio_chunk_duration` / `fade_duration`** | **Yes** | Built-in long-text chunking & crossfade support in `generate()` when estimated audio exceeds `audio_chunk_threshold`. |
| **`normalize_text` (`bool`)** | **Yes** | Optional text normalization; defaults to `False`. VOXORA handles TA/EN/Tanglish normalization cleanly before calling `OmniVoice`. |
| **`instruct` style (`whisper`, pitch, age, gender, accent)** | **Partial (VoiceDesign only)** | `_resolve_instruct()` strictly whitelists `_INSTRUCT_VALID_EN` (`male/female`, `child..elderly`, `very low pitch..very high pitch`, `whisper`, accents). Passing `"happy"`, `"sad"`, or `"angry"` raises `ValueError: Unsupported instruct items`. |
| **Explicit Emotions (`happy/sad/angry`)** | **No** | Not natively modeled via instruct tokens. Real emotional cloning requires emotion-labelled own-voice reference recordings paired with pace modulation (`plan_expressive_controls`). |
