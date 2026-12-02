import sys
import unittest
import os

sys.path.append(os.path.join(os.getcwd(), 'src'))
from src.tests.test_phase_2 import TestPhase2

if __name__ == "__main__":
    runner = unittest.TextTestRunner(verbosity=2)
    suite = unittest.TestLoader().loadTestsFromTestCase(TestPhase2)
    result = runner.run(suite)
    sys.exit(not result.wasSuccessful())
