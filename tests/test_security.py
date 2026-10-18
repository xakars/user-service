import pytest
from app.utils.jwt import get_password_hash, verify_password


def test_password_hashing_and_verification():
    password = "SuperSecretPassword123!"
    hashed = get_password_hash(password)
    assert hashed != password

    assert verify_password(password, hashed) is True