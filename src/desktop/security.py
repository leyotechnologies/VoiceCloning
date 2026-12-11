"""Desktop per-user secret management (Windows DPAPI), ephemeral session tokens, and log redaction."""

from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import re
import secrets
import sys
from typing import Iterable, Sequence

from engine.exceptions.errors import ProfileEncryptionError
from engine.profile.storage import ENV_MASTER_KEY, SecureStorage

_DPAPI_ENTROPY = b"VOXORA.Desktop.MasterKey.v1"
_MASTER_KEY_FILE = "master_key.dpapi"

_SECRET_LINE_PATTERNS = (
    re.compile(r"(VOXORA_MASTER_KEY\s*[=:]\s*)([^\s\"']+)", re.IGNORECASE),
    re.compile(r"(VOXORA_API_KEYS\s*[=:]\s*)([^\s\"']+)", re.IGNORECASE),
    re.compile(r"(GEMINI_API_KEY\s*[=:]\s*)([^\s\"']+)", re.IGNORECASE),
    re.compile(r"(x-api-key\s*[=:]\s*)([^\s\"';,]+)", re.IGNORECASE),
    re.compile(r"(x-voxora-session\s*[=:]\s*)([^\s\"';,]+)", re.IGNORECASE),
    re.compile(r"(authorization\s*[=:]\s*bearer\s+)([^\s\"';,]+)", re.IGNORECASE),
)


if sys.platform == "win32":

    class _DATA_BLOB(ctypes.Structure):
        _fields_ = [
            ("cbData", wintypes.DWORD),
            ("pbData", ctypes.POINTER(ctypes.c_byte)),
        ]

    _crypt32 = ctypes.windll.crypt32
    _kernel32 = ctypes.windll.kernel32
    _CRYPTPROTECT_UI_FORBIDDEN = 0x01

    def _to_blob(data: bytes) -> tuple[_DATA_BLOB, ctypes.Array[ctypes.c_char]]:
        buf = ctypes.create_string_buffer(data, len(data))
        blob = _DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_byte)))
        return blob, buf

    def protect_bytes(data: bytes) -> bytes:
        """Encrypt bytes using the current Windows user's DPAPI key."""
        in_blob, _in_buf = _to_blob(data)
        ent_blob, _ent_buf = _to_blob(_DPAPI_ENTROPY)
        out_blob = _DATA_BLOB()
        ok = _crypt32.CryptProtectData(
            ctypes.byref(in_blob),
            "VOXORA Desktop Key",
            ctypes.byref(ent_blob),
            None,
            None,
            _CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(out_blob),
        )
        if not ok:
            raise OSError(f"Windows DPAPI CryptProtectData failed (winerror={ctypes.GetLastError()}).")
        try:
            return ctypes.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            _kernel32.LocalFree(out_blob.pbData)

    def unprotect_bytes(cipher_blob: bytes) -> bytes:
        """Decrypt bytes encrypted by the current Windows user's DPAPI key."""
        in_blob, _in_buf = _to_blob(cipher_blob)
        ent_blob, _ent_buf = _to_blob(_DPAPI_ENTROPY)
        out_blob = _DATA_BLOB()
        ok = _crypt32.CryptUnprotectData(
            ctypes.byref(in_blob),
            None,
            ctypes.byref(ent_blob),
            None,
            None,
            _CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(out_blob),
        )
        if not ok:
            raise OSError(f"Windows DPAPI CryptUnprotectData failed (winerror={ctypes.GetLastError()}).")
        try:
            return ctypes.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            _kernel32.LocalFree(out_blob.pbData)

else:

    def protect_bytes(data: bytes) -> bytes:
        raise RuntimeError("DPAPI encryption is only available on Windows hosts.")

    def unprotect_bytes(cipher_blob: bytes) -> bytes:
        raise RuntimeError("DPAPI decryption is only available on Windows hosts.")


def generate_session_token() -> str:
    """Return a high-entropy random per-launch secret token."""
    return secrets.token_urlsafe(32)


def load_or_create_master_key(config_dir: Path) -> str:
    """Resolve VOXORA_MASTER_KEY from env or DPAPI-protected per-user desktop storage."""
    env_key = os.getenv(ENV_MASTER_KEY, "").strip()
    if env_key:
        SecureStorage.parse_key_token(env_key)
        return env_key

    if config_dir.is_symlink():
        raise ProfileEncryptionError(f"Symlink config directory rejected: {config_dir}")
    config_dir.mkdir(parents=True, exist_ok=True)
    key_path = config_dir / _MASTER_KEY_FILE
    if key_path.is_symlink():
        raise ProfileEncryptionError(f"Symlink master key file rejected: {key_path}")

    if key_path.exists():
        if not key_path.is_file():
            raise ProfileEncryptionError(
                f"Expected VOXORA encryption key file at '{key_path}', found non-file object."
            )
        try:
            raw_token = unprotect_bytes(key_path.read_bytes()).decode("ascii").strip()
            SecureStorage.parse_key_token(raw_token)
            return raw_token
        except ProfileEncryptionError:
            raise
        except (OSError, UnicodeDecodeError, RuntimeError) as exc:
            raise ProfileEncryptionError(
                f"Unable to unlock saved VOXORA encryption key at '{key_path}' ({exc}). "
                "Existing encrypted profiles were preserved untouched; restore the original "
                "Windows user account or backup key instead of overwriting this file."
            ) from exc

    try:
        new_token = base64.b64encode(os.urandom(32)).decode("ascii")
        protected = protect_bytes(new_token.encode("ascii"))
        tmp_path = config_dir / f"{_MASTER_KEY_FILE}.tmp.{os.getpid()}"
        tmp_path.write_bytes(protected)
        os.replace(tmp_path, key_path)
        return new_token
    except (OSError, RuntimeError) as exc:
        raise ProfileEncryptionError(
            f"Unable to create DPAPI-protected encryption key at '{key_path}': {exc}"
        ) from exc


def redact_sensitive_text(text: str, extra_secrets: Iterable[str] = ()) -> str:
    """Scrub secret tokens, keys, and headers from logs and diagnostics."""
    out = text or ""
    for secret in extra_secrets:
        token = (secret or "").strip()
        if len(token) >= 6:
            out = out.replace(token, "[REDACTED]")
    for pat in _SECRET_LINE_PATTERNS:
        out = pat.sub(r"\1[REDACTED]", out)
    return out
