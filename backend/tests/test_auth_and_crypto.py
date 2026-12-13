"""The temporary fake login never works in production; tokens are really encrypted."""

import pytest
from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException

from app.auth import current_account_id
from app.config import get_settings
from app.crypto import TokenCipher


@pytest.mark.anyio
async def test_fake_login_is_refused_in_production():
    production = get_settings().model_copy(update={"app_env": "production"})
    with pytest.raises(HTTPException) as error:
        await current_account_id(production, engine=None)
    assert error.value.status_code == 501


def test_encryption_round_trip_and_ciphertext_hides_the_token():
    cipher = TokenCipher(Fernet.generate_key().decode())
    encrypted = cipher.encrypt("shpat_secret")
    assert b"shpat_secret" not in encrypted
    assert cipher.decrypt(encrypted) == "shpat_secret"


def test_wrong_key_cannot_decrypt():
    encrypted = TokenCipher(Fernet.generate_key().decode()).encrypt("shpat_secret")
    with pytest.raises(InvalidToken):
        TokenCipher(Fernet.generate_key().decode()).decrypt(encrypted)
