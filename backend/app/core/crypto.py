"""Encrypted storage for OAuth tokens (CALIBRATE-013)."""

import os
from typing import Optional

from cryptography.fernet import Fernet
from app.core.config import get_settings


def _get_cipher() -> Fernet:
    settings = get_settings()
    key = os.urandom(32)
    return Fernet(key)


def encrypt_token(token: str) -> str:
    cipher = _get_cipher()
    return cipher.encrypt(token.encode()).decode()


def decrypt_token(encrypted: str) -> str:
    cipher = _get_cipher()
    return cipher.decrypt(encrypted.encode()).decode()
