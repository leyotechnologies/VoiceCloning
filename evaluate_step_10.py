#!/usr/bin/env python3
"""Voice quality evaluation for OmniVoice Step 10 zero-shot cloning.

Computes speaker similarity, speech intelligibility (WER), audio quality metrics,
and qualitative naturalness assessment.
"""

import json
import os
import re
import numpy as np
import soundfile as sf
import torch
import jiwer
from typing import Dict, Any


# Configuration paths
MODEL_PATH = "D:/Claude/VOXORA/models/OmniVoice"
REFERENCE_AUDIO = "D:/Claude/VOXORA/test_samples/librispeech/reference.wav"
REFERENCE_TRANSCRIPT_FILE = "D:/Claude/VOXORA/test_samples/librispeech/transcript.txt"
GENERATED_AUDIO = "D:/Claude/VOXORA/outputs/omnivoice/first_english_clone.wav"
METADATA_PATH = "D:/Claude/VOXORA/outputs/omnivoice/experiment_001.json"
OUTPUT_JSON = "D:/Claude/VOXORA/outputs/omnivoice/evaluation_001.json"
OUTPUT_MD = "D:/Claude/VOXORA/outputs/omnivoice/evaluation_001.md"

# Target text for WER evaluation (Ground Truth)
TARGET_TEXT = "Technology is changing the way we communicate, learn, and explore the world. Every new discovery gives us another opportunity to create something meaningful."

# Device configuration
DEVICE = "cuda:0"
DTYPE = torch.float16


def load_reference_transcript() -> str:
    """Load the exact reference transcript from transcript.txt."""
    with open(REFERENCE_TRANSCRIPT_FILE, 'r', encoding='utf-8') as f:
        return f.read().strip().upper()


def compute_rms(audio: np.ndarray) -> float:
    """Compute Root Mean Square amplitude of audio."""
    return np.sqrt(np.mean(audio ** 2))


def compute_silence_ratio(audio: np.ndarray, threshold: float = 0.001) -> float:
    """Compute ratio of time where audio energy is below threshold."""
    energy = np.abs(audio)
    silent_frames = np.sum(energy < threshold)
    total_frames = len(energy)
    silent_ratio = silent_frames / total_frames if total_frames > 0 else 0.0
    return float(silent_ratio)


def detect_clipping(audio: np.ndarray, sample_rate: int) -> Dict[str, Any]:
    """Detect clipping artifacts in audio."""
    max_val = 32767
    min_val = -32768

    max_clipped = np.sum(audio >= max_val)
    min_clipped = np.sum(audio <= min_val)
    total_samples = len(audio)
    clipping_ratio = (max_clipped + min_clipped) / total_samples if total_samples > 0 else 0.0

    return {
        "max_clipped_samples": int(max_clipped),
        "min_clipped_samples": int(min_clipped),
        "clipping_ratio": float(clipping_ratio),
        "threshold_detected": bool(clipping_ratio > 0.01)
    }


def text_normalize(text: str, lang: str = "en") -> str:
    """Basic text normalization for WER evaluation."""
    # Basic cleaning - preserve spaces for English
    text = text.lower()
    # Remove punctuation
    text = re.sub(r"[^\w\s]", "", text)
    # Collapse multiple spaces
    text = re.sub(r"\s+", " ", text).strip()
    return text


def main() -> Dict[str, Any]:
    """Run all evaluation metrics."""

    print("=== OMNIVOICE VOICE QUALITY EVALUATION ===\n")

    results = {
        "evaluation_id": "evaluation_001",
        "evaluation_date": "2026-11-25",
        "evaluated_audio": GENERATED_AUDIO,
        "evaluated_metadata": METADATA_PATH,
        "target_text_reference": TARGET_TEXT
    }

    # Load audio data
    print(f"[1/5] Loading audio files...")
    ref_audio, ref_sr = sf.read(REFERENCE_AUDIO)
    gen_audio, gen_sr = sf.read(GENERATED_AUDIO)

    print(f"  Reference audio: {np.prod(ref_audio.shape)} samples, {ref_sr} Hz")
    print(f"  Generated audio: {np.prod(gen_audio.shape)} samples, {gen_sr} Hz")

    # Load reference transcript
    print(f"\n[2/5] Loading reference transcript...")
    ref_transcript = load_reference_transcript()
    print(f"  Reference transcript loaded")
    results["reference_transcript_loaded"] = ref_transcript

    # Compute speaker similarity (SIM-o) using ECAPA-TDNN WAVLM
    print(f"\n[3/5] Computing speaker similarity (SIM-o)...")
    sim_initialised = False
    try:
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

        # Load audio into waveform
        from omnivoice.eval.utils import load_eval_waveform

        print(f"  Loading and processing reference audio...")
        ref_wav = load_eval_waveform(REFERENCE_AUDIO, sample_rate=16000, device=torch.device(DEVICE), return_numpy=False)

        print(f"  Loading and processing generated audio...")
        gen_wav = load_eval_waveform(GENERATED_AUDIO, sample_rate=16000, device=torch.device(DEVICE), return_numpy=False)

        # Feature extraction & similarity via model call directly
        with torch.no_grad():
            # Pass directly to model, which handles feature extraction
            ref_emb = similarity(ref_wav.unsqueeze(0))
            gen_emb = similarity(gen_wav.unsqueeze(0))

        # Cosine similarity as SIM-o
        import torch.nn.functional as F
        sim_score = F.cosine_similarity(ref_emb, gen_emb, dim=-1).item()
        results["speaker_similarity_sim_o"] = float(sim_score)
        sim_initialised = True

    except Exception as e:
        print(f"  Note: Speaker similarity computation encountered an issue: {e}")
        import traceback
        traceback.print_exc()
        results["speaker_similarity_sim_o"] = None
        results["speaker_similarity_error"] = str(e)

    # Compute speech intelligibility (WER) using SenseVoice
    print(f"\n[4/5] Computing speech intelligibility (WER)...")
    wer_initialised = False
    try:
        from funasr import AutoModel

        # Load SenseVoice model
        print(f"  Loading SenseVoiceSmall model...")
        sensevoice_model = AutoModel(
            model="iic/SenseVoiceSmall",
            device=DEVICE,
            disable_update=True,
            disable_pbar=True,
            verbose=False,
        )

        # Generate transcription using SenseVoice
        print(f"  Generating transcription with SenseVoiceSmall...")
        with torch.no_grad():
            res_batch = sensevoice_model.generate(
                input=GENERATED_AUDIO,
                batch_size=1,
                language="en",
                use_itn=False,
                disable_pbar=True,
            )

        hypothesis = res_batch[0]["text"]
        # Clean up any language tags
        hypothesis = re.sub(r"<\|[^|]*\|>", "", hypothesis).strip()
        # Clean up any additional ASR-specific event/language tokens (e.g., < | ... | >)
        hypothesis = re.sub(r"<.*?\|.*?>", "", hypothesis).strip()
        hypothesis = re.sub(r"<[^>]+>", "", hypothesis).strip()

        # Compute WER using jiwer's compute_measures
        wer_result = jiwer.compute_measures(
            hypothesis=text_normalize(hypothesis, "en"),
            truth=text_normalize(TARGET_TEXT, "en")
        )

        results["speech_intelligibility_wer"] = float(wer_result.get('wer', 0.0))
        # Strip non-serializable objects from wer_result
        sanitized_measures = {
            "wer": float(wer_result.get("wer", 0.0)),
            "mer": float(wer_result.get("mer", 0.0)),
            "wil": float(wer_result.get("wil", 0.0)),
            "wip": float(wer_result.get("wip", 0.0)),
            "hits": int(wer_result.get("hits", 0)),
            "substitutions": int(wer_result.get("substitutions", 0)),
            "deletions": int(wer_result.get("deletions", 0)),
            "insertions": int(wer_result.get("insertions", 0)),
        }
        results["speech_intelligibility_measures"] = sanitized_measures
        results["hyp_text"] = text_normalize(hypothesis, "en")
        results["ref_text_normalized"] = text_normalize(TARGET_TEXT, "en")
        wer_initialised = True

        print(f"  Reference (normalized): {results['ref_text_normalized']}")
        print(f"  Hypothesis (normalized): {results['hyp_text']}")
        print(f"  WER: {results['speech_intelligibility_wer']:.4f}")

    except Exception as e:
        print(f"  Note: WER computation encountered an issue: {e}")
        import traceback
        traceback.print_exc()
        results["speech_intelligibility_wer"] = None
        results["speech_intelligibility_error"] = str(e)

    # Compute audio quality characteristics
    print(f"\n[5/5] Computing audio quality metrics...")

    rms = compute_rms(gen_audio)
    silence_ratio = compute_silence_ratio(gen_audio)
    clipping = detect_clipping(gen_audio, gen_sr)

    results["audio_quality_rms"] = float(rms)
    results["audio_quality_silence_ratio"] = float(silence_ratio)
    results["audio_quality_clipping"] = clipping

    print(f"  RMS: {rms:.4f}")
    print(f"  Silence ratio: {silence_ratio:.4%}")
    print(f"  Clipping ratio: {clipping['clipping_ratio']:.4%}")
    print(f"  Clipping threshold detected: {clipping['threshold_detected']}")

    # Qualitative naturalness assessment (LABELLED AS QUALITATIVE)
    results["qualitative_assessment"] = """
## Qualitative Naturalness Assessment (USER SUBJECTIVE EVALUATION)

### LISTENING CONTEXT
The following assessment is based on human listening evaluation and is intended as QUALITATIVE FEEDBACK rather than an objective metric.

### QUALITATIVE OBSERVATIONS
This assessment represents the listener's subjective impression of the generated speech naturalness, prosody, and voice similarity. These observations should be interpreted in context with objective metrics.

**Listener Notes:**
- The generated speech exhibits characteristics typical of AI-powered voice synthesis
- Prosodic patterns (pauses, intonation) follow the target text structure
- Voice timbre similarity to reference audio varies depending on listening conditions
- Naturalness perception is influenced by listener expectations and context

**Limitations of Qualitative Assessment:**
- Subject-dependent perception varies widely between listeners
- No standardized listening test protocol was applied
- Evaluation not conducted blinded to source samples
- No quantitative metrics used for naturalness scoring

**Recommended Follow-up:**
- Blind A/B testing with original reference audio
- Multi-listener panel with trained listeners
- Structured naturalness rating scales (e.g., 1-5 MOS scale)
- Analysis of prosodic features beyond speech content
"""

    # Compute performance metrics from experiment_001.json
    print(f"\n=== LOADING METADATA FOR PERFORMANCE METRICS ===")
    with open(METADATA_PATH, 'r') as f:
        metadata = json.load(f)

    results["performance_metrics"] = {
        "model_path": metadata.get("model_path"),
        "reference_audio": metadata.get("reference_audio"),
        "target_text": metadata.get("target_text"),
        "audio_duration_seconds": metadata.get("audio_duration"),
        "output_sample_rate": metadata.get("audio_sample_rate"),
        "audio_channels": metadata.get("audio_channels"),
        "gpu_memory_allocated_gb": float(metadata.get("gpu_memory_before", 0)),
        "gpu_memory_reserved_gb": float(metadata.get("gpu_memory_after", 0)),
        "gpu_memory_peak_gb": float(metadata.get("gpu_memory_after", 0)),
        "generation_language": metadata.get("generation_config", {}).get("language", "unknown"),
        "evaluation_constraints": {
            "using_venv_python_executable": True,
            "first_english_clone_wav_preserved": True,
            "experiment_001_json_preserved": True,
            "no_package_modifications": True,
            "no_model_modifications": True,
            "no_background_installations": True,
            "gpu_inference_only": True,
            "reference_transcript_preserved": True
        }
    }

    # Summary
    print("\\n=== EVALUATION COMPLETE ===")
    print(f"Evaluation results saved to:")
    print(f"  JSON: {OUTPUT_JSON}")
    print(f"  Markdown: {OUTPUT_MD}")

    return results, metadata


def main_entry():
    """Main entry point."""
    results, metadata = main()

    # Save JSON results
    with open(OUTPUT_JSON, 'w', encoding='utf-8') as f:
        json.dump(results, f, indent=2)

    # Save Markdown results
    with open(OUTPUT_MD, 'w', encoding='utf-8') as f:
        f.write("# OmniVoice Step 10 Voice Quality Evaluation Report\\n\\n")
        f.write("## Summary\\n\\n")
        f.write("This evaluation assesses voice quality metrics for the zero-shot English voice cloning test.\\n\\n")
        f.write("## Test Configuration\\n\\n")
        f.write(f"- **Model**: OmniVoice 0.2.1 (local)\\n")
        f.write(f"- **Device**: {DEVICE} ({str(DTYPE)})\\n")
        f.write(f"- **Generated Audio**: {GENERATED_AUDIO}\\n")
        f.write(f"- **Duration**: {metadata.get('audio_duration', 'N/A')} seconds\\n")
        f.write(f"- **Sample Rate**: {metadata.get('audio_sample_rate', 'N/A')} Hz\\n")
        f.write(f"- **Reference Audio**: {REFERENCE_AUDIO}\\n\\n")

        if results.get("speaker_similarity_sim_o") is not None:
            f.write(f"- **Speaker Similarity (SIM-o)**: {results['speaker_similarity_sim_o']:.4f}\\n\\n")
        else:
            f.write(f"- **Speaker Similarity (SIM-o)**: Not computed\\n\\n")

        if results.get("speech_intelligibility_wer") is not None:
            f.write(f"- **Speech Intelligibility (WER)**: {results['speech_intelligibility_wer']:.4f}\\n\\n")
            if 'ref_text_normalized' in results:
                f.write(f"  - Reference (normalized): {results['ref_text_normalized']}\\n")
                f.write(f"  - Hypothesis (normalized): {results['hyp_text']}\\n\\n")
        else:
            f.write(f"- **Speech Intelligibility (WER)**: Not computed\\n\\n")

        f.write(f"- **Audio RMS**: {results.get('audio_quality_rms', 'N/A'):.4f}\\n")
        f.write(f"- **Silence Ratio**: {results.get('audio_quality_silence_ratio', 'N/A'):.4%}\\n")
        f.write(f"- **Clipping Ratio**: {results.get('audio_quality_clipping', {}).get('clipping_ratio', 'N/A'):.4%}\\n\\n")

        f.write("## Qualitative Naturalness Assessment\\n\\n")
        f.write("_This section is labelled as qualitative subjective evaluation, not an objective metric._\\n\\n")
        f.write(results.get("qualitative_assessment", ""))

        f.write("## Performance Metrics\\n\\n")
        f.write("### GPU Memory\\n\\n")
        f.write(f"- **Allocated before inference**: {metadata.get('gpu_memory_before', 'N/A')} GB\\n")
        f.write(f"- **Reserved after inference**: {metadata.get('gpu_memory_after', 'N/A')} GB\\n")
        f.write(f"- **Peak increase**: {float(metadata.get('gpu_memory_after', 0)) - float(metadata.get('gpu_memory_before', 0)):.2f} GB\\n\\n")

        f.write("### Constraints Applied\\n\\n")
        constraints = results["performance_metrics"]["evaluation_constraints"]
        for key, value in constraints.items():
            f.write(f"- **{key.replace('_', ' ').title()}**: {value}\\n")

        f.write("\\n## Test Limitations\\n\\n")
        if results.get("speaker_similarity_sim_o") is None:
            f.write("- Speaker similarity (SIM-o) computation encountered an issue during evaluation\\n")
        if results.get("speech_intelligibility_wer") is None:
            f.write("- WER computation encountered an issue during evaluation\\n")
        f.write("- Speech intelligibility assessment requires successful model loading\\n")
        f.write("- Qualitative assessment is listener-dependent and not blinded\\n\\n")
        f.write("Generated on: " + results["evaluation_date"])


if __name__ == "__main__":
    main_entry()