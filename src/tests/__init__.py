"""Ensure repo root and src/ are importable regardless of test runner invocation."""

import os
import sys
import types
from unittest.mock import MagicMock

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
SRC_DIR = os.path.dirname(TESTS_DIR)
REPO_ROOT = os.path.dirname(SRC_DIR)

for p in (REPO_ROOT, SRC_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

try:
    import omnivoice  # noqa: F401
except ImportError:
    _stub_ov = types.ModuleType("omnivoice")
    _stub_ov.OmniVoice = MagicMock()
    sys.modules["omnivoice"] = _stub_ov
