#!/usr/bin/env python3
"""Pre-commit / CI guard blocking forbidden audio, model, storage, or secret files."""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

FORBIDDEN_PATTERNS = [
    (re.compile(r"\.wav$", re.IGNORECASE), "Audio WAV files must never be committed"),
    (re.compile(r"\.(key|pem)$", re.IGNORECASE), "Private key files must never be committed"),
    (re.compile(r"(^|/)\.env($|\.(?!example$))", re.IGNORECASE), "Real .env files must never be committed (only .env.example)"),
    (re.compile(r"^(models|storage|data|outputs|keys)/", re.IGNORECASE), "Local models, storage, datasets, outputs, or keys directories must stay ignored"),
]


def _git_files(all_tracked: bool) -> list[str]:
    cmd = ["git", "ls-files"] if all_tracked else ["git", "diff", "--cached", "--name-only"]
    out = subprocess.check_output(cmd, text=True, stderr=subprocess.STDOUT)
    return [line.strip().replace("\\", "/") for line in out.splitlines() if line.strip()]


def find_violations(paths: list[str]) -> list[tuple[str, str]]:
    violations: list[tuple[str, str]] = []
    for path in paths:
        for pattern, reason in FORBIDDEN_PATTERNS:
            if pattern.search(path):
                violations.append((path, reason))
                break
    return violations


def main() -> int:
    parser = argparse.ArgumentParser(description="Check staged or tracked files against VOXORA hygiene rules.")
    parser.add_argument("--all", action="store_true", help="Scan all git-tracked files instead of staged files.")
    parser.add_argument("files", nargs="*", help="Optional explicit filenames (used by pre-commit framework).")
    args = parser.parse_args()

    paths = [p.replace("\\", "/") for p in args.files] if args.files else _git_files(args.all)
    violations = find_violations(paths)
    if violations:
        print("BLOCKED by VOXORA pre-commit guard:", file=sys.stderr)
        for path, reason in violations:
            print(f"  - {path}: {reason}", file=sys.stderr)
        return 1
    print(f"Hygiene check passed ({len(paths)} files checked).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
