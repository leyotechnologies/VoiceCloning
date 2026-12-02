import sys
import os

sys.path.append(os.path.join(os.getcwd(), 'src'))
from src.tests.test_phase_4 import TestPhase4

if __name__ == "__main__":
    import unittest
    runner = unittest.TextTestRunner(verbosity=2)
    suite = unittest.TestLoader().loadTestsFromTestCase(TestPhase4)
    result = runner.run(suite)
    sys.exit(not result.wasSuccessful())