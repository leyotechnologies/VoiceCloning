"""Standalone runner for Phase 4 tests."""
import sys
import os

# Change to project root
project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(project_root)
sys.path.insert(0, project_root)
sys.path.insert(0, os.path.join(project_root, "src"))

# Verify torch and torchaudio are available
try:
    import torch
    import torchaudio
    print("PyTorch and torchaudio imported successfully")
except ImportError as e:
    print(f"Import error: {e}")
    sys.exit(1)

import unittest
from src.tests.test_phase_4 import TestPhase4

if __name__ == '__main__':
    unittest.main(verbosity=2)