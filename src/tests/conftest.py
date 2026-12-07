"""Pytest configuration ensuring src/ is on sys.path and CPU CI stub for optional omnivoice."""

import sys
from pathlib import Path
import types
from unittest.mock import MagicMock

SRC_DIR = str(Path(__file__).resolve().parents[1])
REPO_ROOT = str(Path(__file__).resolve().parents[2])
for p in (REPO_ROOT, SRC_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

try:
    import omnivoice  # noqa: F401
except ImportError:
    _stub_ov = types.ModuleType("omnivoice")
    _stub_ov.OmniVoice = MagicMock()
    sys.modules["omnivoice"] = _stub_ov
