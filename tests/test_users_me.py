import pytest
from sqlalchemy import delete, select, update

from app.models import Organization, User
from tests.factories import DEFAULT_ORG_ID, create_organization

pytestmark = pytest.mark.anyio

EMAIL = "user@example.com"
PASSWORD = "password123"


async def register_and_login(client, organization_id=DEFAULT_ORG_ID, email=EMAIL):
    body = {"organization_id": str(organization_id), "email": email, "password": PASSWORD}
    await client.post("/auth/register", json=body)
    response = await client.post("/auth/login", json=body)
    return response.json()


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
async def tokens(client):
    return await register_and_login(client)


@pytest.fixture
def headers(tokens):
    return auth(tokens["access_token"])


async def patch_me(client, headers, payload):
    return await client.patch("/users/me", json=payload, headers=headers)


# --- GET /users/me ---


async def test_get_me_returns_profile(client, headers):
    response = await client.get("/users/me", headers=headers)

    assert response.status_code == 200
    body = response.json()
    assert body["email"] == EMAIL
    assert body["organization_id"] == str(DEFAULT_ORG_ID)
    assert body["is_verified"] is False
    assert body["first_name"] is None
    assert body["last_name"] is None
    assert body["phone"] is None


async def test_get_me_requires_token(client):
    response = await client.get("/users/me")

    assert response.status_code == 401


@pytest.mark.parametrize("token_key", ["refresh_token", None], ids=["refresh-token", "garbage"])
async def test_get_me_rejects_invalid_tokens(client, tokens, token_key):
    token = tokens[token_key] if token_key else "not-a-jwt"

    response = await client.get("/users/me", headers=auth(token))

    assert response.status_code == 401


async def test_get_me_rejects_deleted_user(client, db_session, headers):
    await db_session.execute(delete(User))
    await db_session.commit()

    response = await client.get("/users/me", headers=headers)

    assert response.status_code == 401


async def test_get_me_rejects_inactive_user(client, db_session, headers):
    await db_session.execute(update(User).values(is_active=False))
    await db_session.commit()

    response = await client.get("/users/me", headers=headers)

    assert response.status_code == 401


async def test_get_me_rejects_deactivated_organization(client, db_session, headers):
    await db_session.execute(
        update(Organization).where(Organization.id == DEFAULT_ORG_ID).values(is_active=False),
    )
    await db_session.commit()

    response = await client.get("/users/me", headers=headers)

    assert response.status_code == 401


async def test_get_me_returns_own_account_per_organization(client, db_session):
    other = await create_organization(db_session)
    default_tokens = await register_and_login(client)
    other_tokens = await register_and_login(client, organization_id=other.id)

    default_me = (await client.get("/users/me", headers=auth(default_tokens["access_token"]))).json()
    other_me = (await client.get("/users/me", headers=auth(other_tokens["access_token"]))).json()

    assert default_me["organization_id"] == str(DEFAULT_ORG_ID)
    assert other_me["organization_id"] == str(other.id)
    assert default_me["id"] != other_me["id"]


# --- PATCH /users/me ---


async def test_patch_me_updates_profile(client, db_session, headers):
    response = await patch_me(
        client, headers, {"first_name": " Иван ", "last_name": "Петров", "phone": "+7 (999) 123-45-67"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["first_name"] == "Иван"
    assert body["last_name"] == "Петров"
    assert body["phone"] == "+79991234567"

    user = await db_session.scalar(select(User))
    assert (user.first_name, user.last_name, user.phone) == ("Иван", "Петров", "+79991234567")


async def test_patch_me_partial_update_keeps_other_fields(client, headers):
    await patch_me(client, headers, {"first_name": "Иван", "phone": "+79991234567"})

    response = await patch_me(client, headers, {"last_name": "Петров"})

    body = response.json()
    assert body["first_name"] == "Иван"
    assert body["last_name"] == "Петров"
    assert body["phone"] == "+79991234567"


@pytest.mark.parametrize("cleared", [None, "", "   "], ids=["null", "empty", "spaces"])
async def test_patch_me_clears_field(client, headers, cleared):
    await patch_me(client, headers, {"first_name": "Иван", "phone": "+79991234567"})

    response = await patch_me(client, headers, {"first_name": cleared, "phone": cleared})

    assert response.json()["first_name"] is None
    assert response.json()["phone"] is None


@pytest.mark.parametrize(
    "payload",
    [
        {"phone": "89991234567"},
        {"phone": "+7 999"},
        {"phone": "+7999123456789012"},
        {"phone": "+7abc1234567"},
        {"first_name": "x" * 101},
    ],
    ids=["no-plus", "too-short", "too-long", "letters", "long-name"],
)
async def test_patch_me_validation(client, headers, payload):
    response = await patch_me(client, headers, payload)

    assert response.status_code == 422


async def test_patch_me_ignores_protected_fields(client, db_session, headers):
    response = await patch_me(
        client,
        headers,
        {"email": "hacker@example.com", "is_superuser": True, "is_verified": True, "organization_id": None},
    )

    assert response.status_code == 200
    user = await db_session.scalar(select(User))
    assert user.email == EMAIL
    assert user.is_superuser is False
    assert user.is_verified is False
    assert user.organization_id == DEFAULT_ORG_ID


async def test_patch_me_requires_token(client):
    response = await client.patch("/users/me", json={"first_name": "Иван"})

    assert response.status_code == 401
