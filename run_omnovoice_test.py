import torch
from omnivoice import OmniVoice
import soundfile as sf
import os

print('=== MODEL LOADING TEST ===')
print()

# Check model directory exists
model_path = 'D:/Claude/VOXORA/models/OmniVoice'
if not os.path.exists(model_path):
    print(f"Error: Model directory not found at {model_path}")
    exit(1)

print(f"Model directory: {model_path}")

# Step 1: Record GPU memory before loading
print('\n=== BEFORE LOADING ===')
print(f'GPU Allocated: {torch.cuda.memory_allocated(0) / (1024**3):.2f} GB')
print(f'GPU Reserved: {torch.cuda.memory_reserved(0) / (1024**3):.2f} GB')

# Step 2: Load the model
print('\nLoading OmniVoice model...')
try:
    # Load model with FP16
    model = OmniVoice.from_pretrained(
        model_path,
        torch_dtype=torch.float16,
        device_map="cuda:0"
    )
    print(f'Model loaded successfully!')
    print(f'Model device: {model.device}')
    print(f'Model dtype: {model.dtype}')
except Exception as e:
    print(f'Error loading model: {e}')
    exit(1)

# Step 3: Record GPU memory after loading
print('\n=== AFTER LOADING ===')
print(f'GPU Allocated: {torch.cuda.memory_allocated(0) / (1024**3):.2f} GB')
print(f'GPU Reserved: {torch.cuda.memory_reserved(0) / (1024**3):.2f} GB')

# Step 4: Load reference audio
print('\n=== LOADING REFERENCE AUDIO ===')
audio_path = r"D:\Claude\VOXORA\test_samples\librispeech\reference.wav"
transcript_path = r"D:\Claude\VOXORA\test_samples\librispeech\transcript.txt"

# Check file existence
if not os.path.exists(audio_path):
    print(f"Error: Audio file not found at {audio_path}")
    exit(1)

if not os.path.exists(transcript_path):
    print(f"Error: Transcript file not found at {transcript_path}")
    exit(1)

# Read audio metadata
info = sf.info(audio_path)
print(f"Audio file: {os.path.basename(audio_path)}")
print(f"Duration: {info.duration:.2f} seconds")
print(f"Sample rate: {info.samplerate} Hz")
print(f"Channels: {info.channels}")

# Read transcript
with open(transcript_path, "r", encoding="utf-8") as f:
    transcript = f.read().strip()
print(f"Transcript: {transcript[:100]}...")  # Show first 100 chars

print(f'\nTesting model with reference audio...')
print(f'Audio file: {audio_path}')
print(f'Transcript: {transcript}')

print('\n=== TEST COMPLETE ===')
print('Model loaded and audio verified successfully!')