import sys
import os

project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, project_root)
sys.path.insert(0, os.path.join(project_root, 'src'))
from src.tests.test_phase_3 import TestPhase3

if __name__ == "__main__":
    import unittest
    runner = unittest.TextTestRunner(verbosity=2)
    suite = unittest.TestLoader().loadTestsFromTestCase(TestPhase3)
    result = runner.run(suite)
    sys.exit(not result.wasSuccessful())