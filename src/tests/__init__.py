"""Ensure repo root and src/ are importable regardless of test runner invocation."""

import os
import sys

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
SRC_DIR = os.path.dirname(TESTS_DIR)
REPO_ROOT = os.path.dirname(SRC_DIR)

for p in (REPO_ROOT, SRC_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)
