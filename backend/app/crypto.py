"""Fernet encryption at rest for stored target-API credentials. Protects
against a database dump; it is not a secrets manager. Keyed by FERNET_KEY:
rotating that key makes every stored credential unreadable (there is no
re-encryption step)."""

from __future__ import annotations

import os
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken


class CredentialDecryptionError(Exception):
    pass


@lru_cache(maxsize=1)
def _fernet() -> Fernet:
    key = os.environ["FERNET_KEY"]
    return Fernet(key.encode("utf-8"))


def encrypt_credential(value: str) -> bytes:
    return _fernet().encrypt(value.encode("utf-8"))


def decrypt_credential(token: bytes) -> str:
    try:
        return _fernet().decrypt(token).decode("utf-8")
    except InvalidToken as exc:
        raise CredentialDecryptionError(
            "stored credential could not be decrypted (wrong or rotated FERNET_KEY?)"
        ) from exc
