"""Environment check script for VOXORA.

Prints and saves environment details to docs/steps/ENV_REPORT.json.
"""

import sys
import json
import os
from pathlib import Path

# Add parent directory to path
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

try:
    import torch
    TORCH_VERSION = torch.__version__
    CUDA_AVAILABLE = torch.cuda.is_available()
    if CUDA_AVAILABLE:
        CUDA_VERSION = torch.version.cuda
        GPU_NAME = torch.cuda.get_device_name(0)
        GPU_TOTAL_VRAM = torch.cuda.get_device_properties(0).total_memory / (1024 ** 3)  # GB
    else:
        CUDA_VERSION = None
        GPU_NAME = None
        GPU_TOTAL_VRAM = None
except ImportError:
    TORCH_VERSION = "Not installed"
    CUDA_AVAILABLE = False
    CUDA_VERSION = None
    GPU_NAME = None
    GPU_TOTAL_VRAM = None

try:
    import librosa
    LIBROSA_VERSION = librosa.__version__
except ImportError:
    LIBROSA_VERSION = "Not installed"

try:
    import whisper
    WHISPER_VERSION = whisper.__version__
except ImportError:
    WHISPER_VERSION = "Not installed"

try:
    import omnivoice
    OMNIVOICE_VERSION = omnivoice.__version__
except ImportError:
    OMNIVOICE_VERSION = "Not installed"

try:
    import fastapi
    FASTAPI_VERSION = fastapi.__version__
except ImportError:
    FASTAPI_VERSION = "Not installed"

try:
    import uvicorn
    UVICORN_VERSION = uvicorn.__version__
except ImportError:
    UVICORN_VERSION = "Not installed"

# Get interpreter path
INTERPRETER_PATH = sys.executable
PYTHON_VERSION = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"

# Disk space
import shutil
if os.name != 'nt':
    disk = shutil.disk_usage(project_root)
    FREE_DISK_GB = disk.free / (1024 ** 3)
else:
    import ctypes
    free_bytes = ctypes.c_ulonglong(0)
    ctypes.windll.kernel32.GetDiskFreeSpaceExW(ctypes.c_wchar_p(str(project_root)), None, None, ctypes.pointer(free_bytes))
    FREE_DISK_GB = free_bytes.value / (1024 ** 3)

report = {
    "interpreter_path": INTERPRETER_PATH,
    "python_version": PYTHON_VERSION,
    "torch_version": TORCH_VERSION,
    "torch_cuda_version": CUDA_VERSION,
    "cuda_available": CUDA_AVAILABLE,
    "gpu_name": GPU_NAME,
    "gpu_total_vram_gb": GPU_TOTAL_VRAM,
    "omnivoice_version": OMNIVOICE_VERSION,
    "fastapi_version": FASTAPI_VERSION,
    "uvicorn_version": UVICORN_VERSION,
    "librosa_version": LIBROSA_VERSION,
    "whisper_version": WHISPER_VERSION,
    "free_disk_gb": FREE_DISK_GB,
    "report_timestamp": __import__('datetime').datetime.utcnow().isoformat()
}

# Print report
print("=" * 60)
print("VOXORA Environment Report")
print("=" * 60)
print(f"Interpreter: {INTERPRETER_PATH}")
print(f"Python: {PYTHON_VERSION}")
print(f"Torch: {TORCH_VERSION}")
print(f"CUDA: {CUDA_VERSION}")
print(f"CUDA Available: {CUDA_AVAILABLE}")
print(f"GPU: {GPU_NAME}")
print(f"GPU VRAM: {GPU_TOTAL_VRAM} GB")
print(f"Omnivoice: {OMNIVOICE_VERSION}")
print(f"FastAPI: {FASTAPI_VERSION}")
print(f"Uvicorn: {UVICORN_VERSION}")
print(f"Librosa: {LIBROSA_VERSION}")
print(f"Whisper: {WHISPER_VERSION}")
print(f"Free Disk: {FREE_DISK_GB:.2f} GB")
print("=" * 60)

# Save to file
report_dir = project_root / "docs" / "steps"
report_dir.mkdir(parents=True, exist_ok=True)
report_path = report_dir / "ENV_REPORT.json"
with open(report_path, 'w') as f:
    json.dump(report, f, indent=2)

print(f"Report saved to: {report_path}")
