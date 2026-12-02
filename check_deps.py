import sys
import os

try:
    import datasets
    print(f"datasets version: {datasets.__version__}")
except ImportError:
    print("datasets package NOT installed")

try:
    import soundfile as sf
    print(f"soundfile available")
except ImportError:
    print("soundfile NOT installed")
