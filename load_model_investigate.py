import torch
from omnivoice import OmniVoice
import os

print('=== MODEL LOADING INVESTIGATION ===')
print()

# Step 1: Record GPU memory before
print('=== BEFORE LOADING ===')
print(f'GPU Allocated: {torch.cuda.memory_allocated(0) / (1024**3):.2f} GB')
print(f'GPU Reserved: {torch.cuda.memory_reserved(0) / (1024**3):.2f} GB')

print()
print('=== INVESTIGATING OMNIVOICE API ===')

# Check OmniVoice class signature
import inspect

# Get the from_pretrained signature with defaults
sig = inspect.signature(OmniVoice.from_pretrained)
print(f'OmniVoice.from_pretrained signature:')
for param_name, param in sig.parameters.items():
    default = param.default if param.default != inspect.Parameter.empty else 'REQUIRED'
    print(f'  {param_name}: {default}')

# Try w/ torch.compile=False first (safer for 6GB VRAM)
print(f'\nOmniVoice model source location:')
print(f'  {OmniVoice.__module__}')

print(f'\nLooking for local model directory...')
model_path = 'D:/Claude/VOXORA/models/OmniVoice'
if os.path.exists(model_path):
    print(f'  ✓ Directory exists: {model_path}')
    files = os.listdir(model_path)
    for f in sorted(files):
        if f != '.cache':
            size_mb = os.path.getsize(os.path.join(model_path, f)) / (1024**2)
            print(f'  • {f}: {size_mb:.2f} MB')
else:
    print(f'  ✗ Directory not found: {model_path}')

print()
print('Attempting to load model with conservative settings...')

# Load model
model = OmniVoice.from_pretrained(
    model_path,
    torch_dtype=torch.float16,
    device_map="cuda:0"
)

print()
print('=== AFTER LOADING ===')
print(f'GPU Allocated: {torch.cuda.memory_allocated(0) / (1024**3):.2f} GB')
print(f'GPU Reserved: {torch.cuda.memory_reserved(0) / (1024**3):.2f} GB')
print()
print(f'Model device: {model.device}')
print(f'Model dtype: {model.dtype}')
print()
print('Loading successful!')