#!/usr/bin/env python3
"""Phase 4 test runner script."""
import sys
import os

# Add project root to Python path
project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if project_root not in sys.path:
    sys.path.insert(0, project_root)
src_dir = os.path.join(project_root, "src")
if src_dir not in sys.path:
    sys.path.insert(0, src_dir)

# Check if torch is available
try:
    import torch
    print(f"PyTorch {torch.__version__} imported successfully")
except ImportError as e:
    print(f"[ERROR] Failed to import PyTorch: {e}")
    print("\nTo install torch with CPU-only support:")
    print("  pip install torch torchaudio --index-url https://download.pytorch.org/whl/cpu")
    sys.exit(1)

# Run the tests
print("\nRunning Phase 4 tests for OmniVoiceAdapter...")

# Import and run unittest
from src.tests.test_phase_4 import TestPhase4

if __name__ == '__main__':
    import unittest

    # Create test suite
    loader = unittest.TestLoader()
    suite = loader.loadTestsFromTestCase(TestPhase4)

    # Run tests with verbose output
    runner = unittest.TextTestRunner(verbosity=2, failfast=False, buffer=False)
    result = runner.run(suite)

    # Exit with appropriate code
    sys.exit(0 if result.wasSuccessful() else 1)