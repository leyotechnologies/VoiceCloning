# Test runner for Step 16 Phase 1
import sys
import unittest
import os

# Add src to python path
sys.path.append(os.path.join(os.getcwd(), 'src'))

from src.tests.test_phase_1 import TestCoreAbstraction

if __name__ == "__main__":
    loader = unittest.TestLoader()
    suite = loader.loadTestsFromTestCase(TestCoreAbstraction)
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    sys.exit(not result.wasSuccessful())
