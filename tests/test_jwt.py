from datetime import timedelta

from app.config import get_settings
from app.utils.jwt import (
    AUDIENCE_ADMIN,
    AUDIENCE_STOREFRONT,
    ISSUER,
    create_access_token,
    create_refresh_token,
    decode_token,
)

settings = get_settings()


def test_create_access_token_default_expiration():
    data = {"sub": "user_123"}
    token = create_access_token(data, audience=AUDIENCE_STOREFRONT)

    decoded = decode_token(token, expected_type="access", audience=AUDIENCE_STOREFRONT)

    assert decoded is not None
    assert decoded["sub"] == "user_123"
    assert decoded["type"] == "access"
    assert decoded["iss"] == ISSUER
    assert decoded["aud"] == AUDIENCE_STOREFRONT
    assert "exp" in decoded
    assert "iat" in decoded


def test_create_refresh_token():
    data = {"sub": "user_refresh_123"}
    token = create_refresh_token(data, audience=AUDIENCE_STOREFRONT)

    decoded = decode_token(token, expected_type="refresh", audience=AUDIENCE_STOREFRONT)

    assert decoded is not None
    assert decoded["sub"] == "user_refresh_123"
    assert decoded["type"] == "refresh"
    assert "exp" in decoded
    assert "iat" in decoded


def test_token_type_mismatch():
    data = {"sub": "user_123"}

    access_token = create_access_token(data, audience=AUDIENCE_STOREFRONT)

    assert decode_token(access_token, expected_type="refresh", audience=AUDIENCE_STOREFRONT) is None

    refresh_token = create_refresh_token(data, audience=AUDIENCE_STOREFRONT)

    assert decode_token(refresh_token, expected_type="access", audience=AUDIENCE_STOREFRONT) is None


def test_audience_mismatch():
    # Токен витрины не открывает админку, и наоборот.
    storefront = create_access_token({"sub": "user_123"}, audience=AUDIENCE_STOREFRONT)
    admin = create_access_token({"sub": "staff_123"}, audience=AUDIENCE_ADMIN)

    assert decode_token(storefront, audience=AUDIENCE_ADMIN) is None
    assert decode_token(admin, audience=AUDIENCE_STOREFRONT) is None


def test_create_access_token_custom_expiration():
    data = {"sub": "user_456"}
    custom_delta = timedelta(minutes=5)

    token = create_access_token(data, expires_delta=custom_delta, audience=AUDIENCE_STOREFRONT)

    decoded = decode_token(token, expected_type="access", audience=AUDIENCE_STOREFRONT)

    assert decoded is not None
    assert decoded["sub"] == "user_456"
    assert decoded["type"] == "access"
    assert (decoded["exp"] - decoded["iat"]) <= 300


def test_invalid_token_signature():
    data = {"sub": "user_789"}
    token = create_access_token(data, audience=AUDIENCE_STOREFRONT)

    invalid_token = token + "corrupted"
    assert decode_token(invalid_token, audience=AUDIENCE_STOREFRONT) is None


def test_expired_token():
    data = {"sub": "user_expired"}
    expired_delta = timedelta(seconds=-10)
    token = create_access_token(data, expires_delta=expired_delta, audience=AUDIENCE_STOREFRONT)

    assert decode_token(token, expected_type="access", audience=AUDIENCE_STOREFRONT) is None
