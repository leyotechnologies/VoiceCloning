#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Zero-shot voice cloning using OmniVoice.

Clones the voice from LibriSpeech reference audio to generate Tamil speech.
"""

import json
import os
import sys
import torch
import soundfile as sf
from omnivoice import OmniVoice, VoiceClonePrompt

# Set UTF-8 encoding for Windows console
if sys.platform == 'win32':
    import codecs
    sys.stdout = codecs.getwriter('utf-8')(sys.stdout.buffer, 'strict')
    sys.stderr = codecs.getwriter('utf-8')(sys.stderr.buffer, 'strict')

# Configuration
MODEL_PATH = "D:/Claude/VOXORA/models/OmniVoice"
REFERENCE_AUDIO = "D:/Claude/VOXORA/test_samples/librispeech/reference.wav"
OUTPUT_AUDIO = "D:/Claude/VOXORA/outputs/omnivoice/tamil_clone_001.wav"
METADATA_PATH = "D:/Claude/VOXORA/outputs/omnivoice/tamil_experiment_001.json"
TARGET_TEXT = "வணக்கம்! இன்று நாம் செயற்கை நுண்ணறிவு மற்றும் தொழில்நுட்ப வளர்ச்சி பற்றி பேசப் போகிறோம். புதிய கண்டுபிடிப்புகள் நம் வாழ்க்கையை எப்படி மாற்றுகின்றன என்பதைப் பார்ப்போம்."

os.makedirs(os.path.dirname(OUTPUT_AUDIO), exist_ok=True)
os.makedirs(os.path.dirname(METADATA_PATH), exist_ok=True)

print("=== TAMIL CROSS-LINGUAL VOICE CLONING SETUP ===")
print(f"Model path: {MODEL_PATH}")
print(f"Reference audio: {REFERENCE_AUDIO}")
print()
print(f"Target text: {TARGET_TEXT}")
print()

print("Loading OmniVoice model...")
model = OmniVoice.from_pretrained(
    MODEL_PATH,
    torch_dtype=torch.float16,
    device_map="cuda:0"
)
print(f"Model loaded successfully on {model.device}")

print("Creating VoiceClonePrompt from reference audio...")
prompt = model.create_voice_clone_prompt(
    ref_audio=REFERENCE_AUDIO,
    ref_text=None,
    preprocess_prompt=True
)
print("VoiceClonePrompt created successfully")

print("\nGenerating speech with voice clone (Tamil)...")
audio_arrays = model.generate(
    text=TARGET_TEXT,
    voice_clone_prompt=prompt,
    language="Tamil",
    num_step=32,
    guidance_scale=2.0,
    denoise=True,
    postprocess_output=True
)
audio_data = audio_arrays[0]
print(f"Generated audio with shape: {audio_data.shape}")

print("\nSaving generated audio...")
sf.write(OUTPUT_AUDIO, audio_data, samplerate=24000)
print(f"Audio saved to: {OUTPUT_AUDIO}")
info = sf.info(OUTPUT_AUDIO)

print("\nSaving experiment metadata...")
metadata = {
    "experiment_id": "tamil_experiment_001",
    "model_path": MODEL_PATH,
    "reference_audio": REFERENCE_AUDIO,
    "target_text": TARGET_TEXT,
    "output_audio": OUTPUT_AUDIO,
    "generation_config": {
        "num_step": 32,
        "guidance_scale": 2.0,
        "denoise": True,
        "postprocess_output": True,
        "language": "Tamil"
    },
    "voice_clone_prompt_ref_text": prompt.ref_text,
    "audio_duration": float(info.duration),
    "audio_sample_rate": int(info.samplerate),
    "audio_channels": int(info.channels)
}

with open(METADATA_PATH, "w", encoding="utf-8") as f:
    json.dump(metadata, f, indent=2, ensure_ascii=False)
print(f"Metadata saved to: {METADATA_PATH}")

print("\n=== TAMIL CROSS-LINGUAL VOICE CLONING COMPLETE ===")