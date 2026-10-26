import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, update

from app.models import RefreshToken, User
from app.utils.jwt import decode_token
from tests.factories import DEFAULT_ORG_ID

pytestmark = pytest.mark.anyio

EMAIL = "user@example.com"
PASSWORD = "password123"


async def register(client, email=EMAIL, password=PASSWORD):
    return await client.post(
        "/auth/register",
        json={"organization_id": str(DEFAULT_ORG_ID), "email": email, "password": password},
    )


async def login(client, email=EMAIL, password=PASSWORD):
    return await client.post(
        "/auth/login",
        json={"organization_id": str(DEFAULT_ORG_ID), "email": email, "password": password},
    )


async def refresh(client, token):
    return await client.post("/auth/refresh", json={"refresh_token": token})


@pytest.fixture
async def tokens(client):
    await register(client)
    response = await login(client)
    assert response.status_code == 200
    return response.json()


# --- /auth/register ---


async def test_register_creates_user(client, db_session):
    response = await register(client, email="  New.User@Example.COM ")

    assert response.status_code == 201
    body = response.json()
    assert body["email"] == "new.user@example.com"
    assert set(body) == {"id", "organization_id", "email", "is_verified", "first_name", "last_name", "phone"}
    assert body["organization_id"] == str(DEFAULT_ORG_ID)
    assert body["is_verified"] is False

    user = await db_session.get(User, uuid.UUID(body["id"]))
    assert user is not None
    assert user.hashed_password != PASSWORD
    assert user.is_active is True
    assert user.is_superuser is False


async def test_register_duplicate_email_case_insensitive(client):
    await register(client, email="dup@example.com")

    response = await register(client, email="DUP@example.com")

    assert response.status_code == 409


@pytest.mark.parametrize(
    "payload",
    [
        {"email": "short@example.com", "password": "1234567"},
        {"email": "long@example.com", "password": "x" * 129},
        {"email": "not-an-email", "password": PASSWORD},
        {"email": "role@example.com", "password": PASSWORD, "role": "admin"},
    ],
    ids=["short-password", "long-password", "bad-email", "role-ignored"],
)
async def test_register_validation(client, db_session, payload):
    response = await client.post("/auth/register", json={"organization_id": str(DEFAULT_ORG_ID), **payload})

    if "role" in payload:
        # Лишнее поле игнорируется, роль не выбирается клиентом
        assert response.status_code == 201
        user = await db_session.get(User, uuid.UUID(response.json()["id"]))
        assert user.is_superuser is False
    else:
        assert response.status_code == 422


# --- /auth/login ---


async def test_login_returns_token_pair(client):
    register_response = await register(client)
    user_id = register_response.json()["id"]

    response = await login(client, email=EMAIL.upper())

    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "Bearer"
    assert body["expires_in"] > 0

    access = decode_token(body["access_token"], expected_type="access")
    assert access["sub"] == user_id
    assert access["email"] == EMAIL
    assert access["role"] == "user"

    refresh_payload = decode_token(body["refresh_token"], expected_type="refresh")
    assert set(refresh_payload) == {"sub", "jti", "exp", "iat", "type"}
    assert refresh_payload["sub"] == user_id


async def test_login_stores_refresh_token(client, db_session, tokens):
    jti = uuid.UUID(decode_token(tokens["refresh_token"], expected_type="refresh")["jti"])

    record = await db_session.get(RefreshToken, jti)

    assert record is not None
    assert record.revoked_at is None
    assert record.expires_at > datetime.now(UTC)


async def test_login_superuser_gets_admin_role(client, db_session):
    await register(client)
    await db_session.execute(update(User).where(User.email == EMAIL).values(is_superuser=True))
    await db_session.commit()

    response = await login(client)

    assert decode_token(response.json()["access_token"])["role"] == "admin"


@pytest.mark.parametrize(
    ("email", "password"),
    [(EMAIL, "wrong-password"), ("nobody@example.com", PASSWORD)],
    ids=["wrong-password", "unknown-email"],
)
async def test_login_invalid_credentials_same_response(client, email, password):
    await register(client)

    response = await login(client, email=email, password=password)

    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid credentials"}


async def test_login_user_without_password(client, db_session):
    db_session.add(User(organization_id=DEFAULT_ORG_ID, email="oauth@example.com", hashed_password=None))
    await db_session.commit()

    response = await login(client, email="oauth@example.com")

    assert response.status_code == 401


async def test_login_inactive_user(client, db_session):
    await register(client)
    await db_session.execute(update(User).where(User.email == EMAIL).values(is_active=False))
    await db_session.commit()

    response = await login(client)

    assert response.status_code == 403


# --- /auth/refresh ---


async def test_refresh_rotates_tokens(client, db_session, tokens):
    old_jti = uuid.UUID(decode_token(tokens["refresh_token"], expected_type="refresh")["jti"])

    response = await refresh(client, tokens["refresh_token"])

    assert response.status_code == 200
    new_tokens = response.json()
    new_payload = decode_token(new_tokens["refresh_token"], expected_type="refresh")
    assert uuid.UUID(new_payload["jti"]) != old_jti
    assert decode_token(new_tokens["access_token"])["sub"] == new_payload["sub"]

    old_record = await db_session.get(RefreshToken, old_jti)
    new_record = await db_session.get(RefreshToken, uuid.UUID(new_payload["jti"]))
    assert old_record.revoked_at is not None
    assert new_record.revoked_at is None
    assert new_record.family_id == old_record.family_id


async def test_refresh_reuse_revokes_family(client, tokens):
    rotated = (await refresh(client, tokens["refresh_token"])).json()

    reuse = await refresh(client, tokens["refresh_token"])
    after_reuse = await refresh(client, rotated["refresh_token"])

    assert reuse.status_code == 401
    assert after_reuse.status_code == 401


async def test_refresh_reuse_does_not_affect_other_sessions(client, tokens):
    other_device = (await login(client)).json()
    await refresh(client, tokens["refresh_token"])
    await refresh(client, tokens["refresh_token"])

    response = await refresh(client, other_device["refresh_token"])

    assert response.status_code == 200


async def test_refresh_concurrent_same_token_only_one_wins(client, db_session, tokens):
    responses = await asyncio.gather(*(refresh(client, tokens["refresh_token"]) for _ in range(5)))

    assert sorted(r.status_code for r in responses) == [200, 401, 401, 401, 401]
    active = await db_session.scalar(
        select(func.count()).select_from(RefreshToken).where(RefreshToken.revoked_at.is_(None)),
    )
    assert active == 0


async def test_refresh_uses_current_role(client, db_session, tokens):
    await db_session.execute(update(User).where(User.email == EMAIL).values(is_superuser=True))
    await db_session.commit()

    response = await refresh(client, tokens["refresh_token"])

    assert decode_token(response.json()["access_token"])["role"] == "admin"


async def test_refresh_inactive_user(client, db_session, tokens):
    await db_session.execute(update(User).where(User.email == EMAIL).values(is_active=False))
    await db_session.commit()

    response = await refresh(client, tokens["refresh_token"])

    assert response.status_code == 401


async def test_refresh_expired_record(client, db_session, tokens):
    await db_session.execute(
        update(RefreshToken).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)),
    )
    await db_session.commit()

    response = await refresh(client, tokens["refresh_token"])

    assert response.status_code == 401


@pytest.mark.parametrize("token_key", ["access_token", None], ids=["access-token", "garbage"])
async def test_refresh_rejects_invalid_tokens(client, tokens, token_key):
    token = tokens[token_key] if token_key else "not-a-jwt"

    response = await refresh(client, token)

    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid refresh token"}


# --- /auth/logout ---


async def test_logout_revokes_refresh_token(client, tokens):
    response = await client.post("/auth/logout", json={"refresh_token": tokens["refresh_token"]})

    assert response.status_code == 204
    assert (await refresh(client, tokens["refresh_token"])).status_code == 401


async def test_logout_revokes_whole_family(client, tokens):
    rotated = (await refresh(client, tokens["refresh_token"])).json()

    await client.post("/auth/logout", json={"refresh_token": tokens["refresh_token"]})

    assert (await refresh(client, rotated["refresh_token"])).status_code == 401


async def test_logout_keeps_other_sessions(client, tokens):
    other_device = (await login(client)).json()

    await client.post("/auth/logout", json={"refresh_token": tokens["refresh_token"]})

    assert (await refresh(client, other_device["refresh_token"])).status_code == 200


async def test_logout_invalid_token_is_noop(client):
    response = await client.post("/auth/logout", json={"refresh_token": "not-a-jwt"})

    assert response.status_code == 204


async def test_deleting_user_cascades_refresh_tokens(client, db_session, tokens):
    user = await db_session.scalar(select(User).where(User.email == EMAIL))
    await db_session.delete(user)
    await db_session.commit()

    count = await db_session.scalar(select(func.count()).select_from(RefreshToken))
    assert count == 0


async def test_register_with_profile_fields(client, db_session):
    response = await client.post(
        "/auth/register",
        json={
            "organization_id": str(DEFAULT_ORG_ID),
            "email": EMAIL,
            "password": PASSWORD,
            "first_name": " Иван ",
            "last_name": "Петров",
            "phone": "+7 (999) 123-45-67",
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert (body["first_name"], body["last_name"], body["phone"]) == ("Иван", "Петров", "+79991234567")
    user = await db_session.get(User, uuid.UUID(body["id"]))
    assert user.phone == "+79991234567"


async def test_register_rejects_invalid_phone(client):
    response = await client.post(
        "/auth/register",
        json={"organization_id": str(DEFAULT_ORG_ID), "email": EMAIL, "password": PASSWORD, "phone": "123"},
    )

    assert response.status_code == 422
