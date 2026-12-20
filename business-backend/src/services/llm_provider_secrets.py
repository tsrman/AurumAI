"""Sealing of LLM provider API keys.

A key is sealed with AES-GCM under a key derived from the application secret. The row's
organization and provider ids are the associated data, so a ciphertext copied into another
row (or another organization) does not open.
"""

import base64
import hashlib
import os
from uuid import UUID

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_PURPOSE = b"aurum-ai/llm-provider-key/v1"
_NONCE_BYTES = 12


class SecretUnreadable(Exception):
    """The sealed value cannot be opened for this row with this application key."""


def _cipher(key: str) -> AESGCM:
    return AESGCM(hashlib.sha256(_PURPOSE + key.encode()).digest())


def _context(org_id: UUID, provider_id: UUID) -> bytes:
    return f"{org_id}:{provider_id}".encode()


def seal_secret(secret: str, org_id: UUID, provider_id: UUID, *, key: str) -> str:
    nonce = os.urandom(_NONCE_BYTES)
    sealed = _cipher(key).encrypt(nonce, secret.encode(), _context(org_id, provider_id))
    return base64.urlsafe_b64encode(nonce + sealed).decode()


def open_secret(sealed: str, org_id: UUID, provider_id: UUID, *, key: str) -> str:
    try:
        raw = base64.urlsafe_b64decode(sealed.encode())
        nonce, body = raw[:_NONCE_BYTES], raw[_NONCE_BYTES:]
        return _cipher(key).decrypt(nonce, body, _context(org_id, provider_id)).decode()
    except (ValueError, InvalidTag) as exc:
        raise SecretUnreadable from exc
