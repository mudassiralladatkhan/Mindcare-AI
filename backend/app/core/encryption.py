"""Optional application-layer field encryption using Fernet (AES-128-CBC + HMAC-SHA256).

When DATA_ENCRYPTION_KEY is configured, sensitive text columns (message content, journal/reflection notes,
clinician notes, crisis excerpts) are encrypted transparently before hitting the database.
When unset in development, data is stored as plaintext and a clear warning is surfaced in /api/v2/info.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import Text, TypeDecorator

from app.core.config import get_settings

logger = logging.getLogger("mindcare.encryption")

_PREFIX = "enc:v1:"
_fernet_cache: Optional[Fernet] = None
_fernet_key_seen: Optional[str] = None


def _get_fernet() -> Optional[Fernet]:
    global _fernet_cache, _fernet_key_seen
    key = get_settings().encryption_key
    if not key:
        _fernet_cache = None
        _fernet_key_seen = ""
        return None
    if key != _fernet_key_seen:
        _fernet_cache = Fernet(key.encode("ascii"))
        _fernet_key_seen = key
    return _fernet_cache


def encryption_enabled() -> bool:
    return _get_fernet() is not None


def validate_encryption_key_at_startup() -> None:
    """Fail loudly and immediately on a misconfigured DATA_ENCRYPTION_KEY.

    Without this, a typo'd key was only discovered the first time someone actually sent a
    message or saved a note — a confusing crash in the middle of real use — instead of a clear
    "fix your settings" error the moment the server starts.
    """
    key = get_settings().encryption_key
    if not key:
        return
    try:
        Fernet(key.encode("ascii"))
    except Exception as exc:
        raise RuntimeError(
            "DATA_ENCRYPTION_KEY is set but is not a valid Fernet key. Generate one with "
            "`python -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\"` "
            "and set it in your .env file."
        ) from exc


def encrypt_text(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    fernet = _get_fernet()
    if fernet is None:
        return value
    if value.startswith(_PREFIX):
        return value
    token = fernet.encrypt(value.encode("utf-8")).decode("ascii")
    return _PREFIX + token


def decrypt_text(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    if not value.startswith(_PREFIX):
        return value
    fernet = _get_fernet()
    if fernet is None:
        logger.error("Encountered encrypted value but DATA_ENCRYPTION_KEY is not set.")
        return "[Encrypted — DATA_ENCRYPTION_KEY not configured]"
    try:
        raw = value[len(_PREFIX):].encode("ascii")
        return fernet.decrypt(raw).decode("utf-8")
    except (InvalidToken, ValueError):
        logger.error("Failed to decrypt database field (wrong key or corrupted ciphertext).")
        return "[Decryption failed]"


class EncryptedText(TypeDecorator):
    """SQLAlchemy column type that transparently encrypts when DATA_ENCRYPTION_KEY is set."""

    impl = Text
    cache_ok = True

    def process_bind_param(self, value: Optional[str], dialect: Any) -> Optional[str]:
        return encrypt_text(value)

    def process_result_value(self, value: Optional[str], dialect: Any) -> Optional[str]:
        return decrypt_text(value)
