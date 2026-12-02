#!/usr/bin/env python3
"""Generate a 32-byte base64-encoded VOXORA_MASTER_KEY for AES-256-GCM."""

import base64
import os


def generate_master_key() -> str:
    """Return a fresh cryptographically random 32-byte base64 key."""
    return base64.b64encode(os.urandom(32)).decode("ascii")


if __name__ == "__main__":
    key = generate_master_key()
    print(f"VOXORA_MASTER_KEY={key}")
