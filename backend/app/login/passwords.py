"""Passwords are never stored, only their Argon2 hash.

Argon2 is a slow, memory-hungry hash made for passwords: even with a leaked
database, guessing each password costs real time. Every hash has its own
random salt, so two people with the same password get different hashes.
"""

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

# The library's defaults follow the Argon2 standard's recommendation (RFC 9106).
_hasher = PasswordHasher()

# NIST SP 800-63B: at least 8 characters, no "must contain a digit" rules.
# The upper limit only stops someone from making us hash a huge text.
MIN_LENGTH = 8
MAX_LENGTH = 256

# Checked when the email has no password (unknown email, or a Google-only account),
# so that answer takes as long as a wrong password and does not reveal which emails exist.
DUMMY_HASH = _hasher.hash("not a real password, only spends the same time")


def password_is_acceptable(password: str) -> bool:
    return MIN_LENGTH <= len(password) <= MAX_LENGTH


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(stored_hash: str | None, password: str) -> bool:
    """True only when there is a stored hash and the password matches it.

    Always runs one Argon2 check (against DUMMY_HASH when there is no hash).
    """
    try:
        matches = _hasher.verify(stored_hash or DUMMY_HASH, password)
    except (VerificationError, InvalidHashError):
        return False
    return matches and stored_hash is not None
