#!/usr/bin/env python3
"""Zero-shot voice cloning using OmniVoice.

Clones the voice from LibriSpeech reference audio to generate English speech.
"""

import json
import os
import torch
import soundfile as sf
from omnivoice import OmniVoice, VoiceClonePrompt

# Configuration
MODEL_PATH = "D:/Claude/VOXORA/models/OmniVoice"
REFERENCE_AUDIO = "D:/Claude/VOXORA/test_samples/librispeech/reference.wav"
REFERENCE_TRANSCRIPT = "D:/Claude/VOXORA/test_samples/librispeech/transcript.txt"
OUTPUT_AUDIO = "D:/Claude/VOXORA/outputs/omnivoice/first_english_clone.wav"
METADATA_PATH = "D:/Claude/VOXORA/outputs/omnivoice/experiment_001.json"
TARGET_TEXT = "Technology is changing the way we communicate, learn, and explore the world. Every new discovery gives us another opportunity to create something meaningful."

# Ensure output directories exist
os.makedirs(os.path.dirname(OUTPUT_AUDIO), exist_ok=True)
os.makedirs(os.path.dirname(METADATA_PATH), exist_ok=True)

print("=== ZERO-SHOT VOICE CLONING SETUP ===")
print(f"Model path: {MODEL_PATH}")
print(f"Reference audio: {REFERENCE_AUDIO}")
print(f"Target text: {TARGET_TEXT}")
print()

# Load GPU memory before loading
print("=== BEFORE MODEL LOAD ===")
print(f"GPU Allocated: {torch.cuda.memory_allocated(0) / (1024**3):.2f} GB")
print(f"GPU Reserved: {torch.cuda.memory_reserved(0) / (1024**3):.2f} GB")
print()

# Load OmniVoice model with FP16 precision on cuda:0
print("Loading OmniVoice model...")
try:
    model = OmniVoice.from_pretrained(
        MODEL_PATH,
        torch_dtype=torch.float16,
        device_map="cuda:0"
    )
    print(f"Model loaded successfully on {model.device}")
    print(f"Model dtype: {model.dtype}")
except Exception as e:
    print(f"Error loading model: {e}")
    raise

# Record GPU memory after loading
print("\n=== AFTER MODEL LOAD ===")
print(f"GPU Allocated: {torch.cuda.memory_allocated(0) / (1024**3):.2f} GB")
print(f"GPU Reserved: {torch.cuda.memory_reserved(0) / (1024**3):.2f} GB")
print()

# Create VoiceClonePrompt from reference audio
print("Creating VoiceClonePrompt from reference audio...")
try:
    prompt = model.create_voice_clone_prompt(
        ref_audio=REFERENCE_AUDIO,
        ref_text=None,  # Will be auto-transcribed
        preprocess_prompt=True
    )
    print(f"VoiceClonePrompt created with ref_text: {prompt.ref_text}")
except Exception as e:
    print(f"Error creating VoiceClonePrompt: {e}")
    raise

# Generate speech using the voice clone prompt
print("\nGenerating speech with voice clone...")
try:
    # Generate audio (returns list of arrays for batch, single item here)
    audio_arrays = model.generate(
        text=TARGET_TEXT,
        voice_clone_prompt=prompt,
        language="English",
        num_step=32,
        guidance_scale=2.0,
        denoise=True,
        postprocess_output=True
    )
    audio_data = audio_arrays[0]
    print(f"Generated audio with shape: {audio_data.shape}")
except Exception as e:
    print(f"Error during generation: {e}")
    raise

# Save generated audio
print("\nSaving generated audio...")
try:
    sf.write(OUTPUT_AUDIO, audio_data, samplerate=24000)
    print(f"Audio saved to: {OUTPUT_AUDIO}")
    info = sf.info(OUTPUT_AUDIO)
    print(f"Saved audio duration: {info.duration:.2f} seconds")
except Exception as e:
    print(f"Error saving audio: {e}")
    raise

# Save metadata
print("\nSaving experiment metadata...")
metadata = {
    "experiment_id": "experiment_001",
    "model_path": MODEL_PATH,
    "reference_audio": REFERENCE_AUDIO,
    "reference_transcript": REFERENCE_TRANSCRIPT,
    "target_text": TARGET_TEXT,
    "output_audio": OUTPUT_AUDIO,
    "generation_config": {
        "num_step": 32,
        "guidance_scale": 2.0,
        "denoise": True,
        "postprocess_output": True,
        "language": "English"
    },
    "voice_clone_prompt_ref_text": prompt.ref_text,
    "audio_duration": float(info.duration),
    "audio_sample_rate": int(info.samplerate),
    "audio_channels": int(info.channels),
    "gpu_memory_before": float(torch.cuda.memory_allocated(0) / (1024**3)),
    "gpu_memory_after": float(torch.cuda.memory_reserved(0) / (1024**3))
}

try:
    with open(METADATA_PATH, "w", encoding="utf-8") as f:
        json.dump(metadata, f, indent=2)
    print(f"Metadata saved to: {METADATA_PATH}")
except Exception as e:
    print(f"Error saving metadata: {e}")
    raise

print("\n=== ZERO-SHOT VOICE CLONING COMPLETE ===")
print(f"Generated: {OUTPUT_AUDIO}")
print(f"Metadata: {METADATA_PATH}")
