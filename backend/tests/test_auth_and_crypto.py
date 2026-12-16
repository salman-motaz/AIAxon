"""No session cookie means not logged in; tokens are really encrypted.

The full login flow (sign up, log in, sessions, Google) is in test_login.py.
"""

import pytest
from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException

from app.auth import current_account_id
from app.crypto import TokenCipher


@pytest.mark.anyio
async def test_no_session_cookie_is_not_logged_in():
    with pytest.raises(HTTPException) as error:
        await current_account_id(engine=None, token=None)  # no database needed to refuse
    assert (error.value.status_code, error.value.detail) == (401, "not_logged_in")


def test_encryption_round_trip_and_ciphertext_hides_the_token():
    cipher = TokenCipher(Fernet.generate_key().decode())
    encrypted = cipher.encrypt("shpat_secret")
    assert b"shpat_secret" not in encrypted
    assert cipher.decrypt(encrypted) == "shpat_secret"


def test_wrong_key_cannot_decrypt():
    encrypted = TokenCipher(Fernet.generate_key().decode()).encrypt("shpat_secret")
    with pytest.raises(InvalidToken):
        TokenCipher(Fernet.generate_key().decode()).decrypt(encrypted)
