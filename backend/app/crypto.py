"""Encryption of secrets we must keep, like store access tokens (intent §14 rule 8).

Fernet (from the `cryptography` library): AES encryption plus a signature, so a
changed or wrong-key ciphertext is rejected instead of decrypting to garbage.
The key lives only in the environment (TOKEN_ENCRYPTION_KEY), never in the database.
"""

from typing import Annotated

from cryptography.fernet import Fernet
from fastapi import Depends

from app.config import Settings, get_settings


class TokenCipher:
    def __init__(self, key: str):
        self._fernet = Fernet(key.encode())

    def encrypt(self, plaintext: str) -> bytes:
        return self._fernet.encrypt(plaintext.encode())

    def decrypt(self, ciphertext: bytes) -> str:
        return self._fernet.decrypt(bytes(ciphertext)).decode()


def get_cipher(settings: Annotated[Settings, Depends(get_settings)]) -> TokenCipher:
    if settings.token_encryption_key is None:
        raise RuntimeError("TOKEN_ENCRYPTION_KEY is not set (see README).")
    return TokenCipher(settings.token_encryption_key.get_secret_value())
