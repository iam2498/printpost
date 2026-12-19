"""Windows DPAPI wrapper for encrypting credentials at rest."""
from __future__ import annotations

import base64

from printpost import APP_NAME

try:
    import win32crypt
except Exception:  # pragma: no cover - non-Windows or missing pywin32
    win32crypt = None


def dpapi_available() -> bool:
    return win32crypt is not None


def protect_str(text: str) -> str:
    """Encrypts a UTF-8 string using Windows DPAPI (CurrentUser scope) and base64-encodes it."""
    if not text:
        return ""
    raw = text.encode("utf-8")
    if win32crypt is not None:
        raw = win32crypt.CryptProtectData(raw, APP_NAME, None, None, None, 0)
    return base64.b64encode(raw).decode("ascii")


def unprotect_str(blob: str) -> str:
    """Decrypts a base64-encoded DPAPI blob back into a UTF-8 string."""
    if not blob:
        return ""
    raw = base64.b64decode(blob)
    if win32crypt is not None:
        raw = win32crypt.CryptUnprotectData(raw, None, None, None, 0)[1]
    return raw.decode("utf-8")
