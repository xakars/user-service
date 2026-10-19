import pytest
from datetime import timedelta
import jwt
from app.config import get_settings
from app.utils.jwt import create_access_token, decode_token

settings = get_settings()


def test_create_access_token_default_expiration():
    data = {"sub": "user_123", "role": "admin"}
    token = create_access_token(data)

    decoded = decode_token(token, expected_type="access")

    assert decoded is not None
    assert decoded["sub"] == "user_123"
    assert decoded["role"] == "admin"
    assert decoded["type"] == "access"
    assert "exp" in decoded
    assert "iat" in decoded


def test_create_access_token_custom_expiration():
    data = {"sub": "user_456"}
    custom_delta = timedelta(minutes=5)

    token = create_access_token(data, expires_delta=custom_delta)

    decoded = decode_token(token, expected_type="access")

    assert decoded is not None
    assert decoded["sub"] == "user_456"
    assert decoded["type"] == "access"
    assert (decoded["exp"] - decoded["iat"]) <= 300


def test_invalid_token_signature():
    data = {"sub": "user_789"}
    token = create_access_token(data)

    invalid_token = token + "corrupted"
    assert decode_token(invalid_token) is None
