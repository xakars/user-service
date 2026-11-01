import uuid

import pytest
from sqlalchemy import update

from app.models import Organization
from app.utils.jwt import AUDIENCE_STOREFRONT, decode_token
from tests.factories import DEFAULT_ORG_ID, DEFAULT_SITE_URL, create_organization

pytestmark = pytest.mark.anyio

EMAIL = "user@example.com"
PASSWORD = "password123"


async def register(client, organization_id, email=EMAIL, password=PASSWORD):
    return await client.post(
        "/auth/register",
        json={"organization_id": str(organization_id), "email": email, "password": password},
    )


async def login(client, organization_id, email=EMAIL, password=PASSWORD):
    return await client.post(
        "/auth/login",
        json={"organization_id": str(organization_id), "email": email, "password": password},
    )


@pytest.fixture
async def other_org(db_session) -> Organization:
    return await create_organization(
        db_session,
        name="Other Tours",
        site_url="https://other-tours.example.com",
        mail_from="Other Tours <hello@other-tours.example.com>",
    )


# --- регистрация ---


async def test_same_email_in_two_organizations_are_separate_accounts(client, other_org):
    first = await register(client, DEFAULT_ORG_ID)
    second = await register(client, other_org.id)

    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json()["id"] != second.json()["id"]
    assert second.json()["organization_id"] == str(other_org.id)


async def test_duplicate_email_within_organization_conflicts(client):
    await register(client, DEFAULT_ORG_ID)

    response = await register(client, DEFAULT_ORG_ID, email=EMAIL.upper())

    assert response.status_code == 409


async def test_register_unknown_organization(client):
    response = await register(client, uuid.uuid4())

    assert response.status_code == 404


async def test_register_inactive_organization(client, db_session):
    inactive = await create_organization(db_session, is_active=False)

    response = await register(client, inactive.id)

    assert response.status_code == 404


async def test_register_requires_organization_id(client):
    response = await client.post("/auth/register", json={"email": EMAIL, "password": PASSWORD})

    assert response.status_code == 422


# --- вход ---


async def test_login_only_in_own_organization(client, other_org):
    await register(client, DEFAULT_ORG_ID)

    own = await login(client, DEFAULT_ORG_ID)
    foreign = await login(client, other_org.id)

    assert own.status_code == 200
    assert foreign.status_code == 401
    assert foreign.json() == {"detail": "Invalid credentials"}


async def test_passwords_are_independent_per_organization(client, other_org):
    await register(client, DEFAULT_ORG_ID, password="password-for-default")
    await register(client, other_org.id, password="password-for-other")

    assert (await login(client, DEFAULT_ORG_ID, password="password-for-default")).status_code == 200
    assert (await login(client, DEFAULT_ORG_ID, password="password-for-other")).status_code == 401
    assert (await login(client, other_org.id, password="password-for-other")).status_code == 200
    assert (await login(client, other_org.id, password="password-for-default")).status_code == 401


async def test_login_unknown_organization_same_response(client):
    await register(client, DEFAULT_ORG_ID)

    response = await login(client, uuid.uuid4())

    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid credentials"}


async def test_login_blocked_when_organization_deactivated(client, db_session):
    await register(client, DEFAULT_ORG_ID)
    await db_session.execute(
        update(Organization).where(Organization.id == DEFAULT_ORG_ID).values(is_active=False),
    )
    await db_session.commit()

    response = await login(client, DEFAULT_ORG_ID)

    assert response.status_code == 401


# --- токены ---


async def test_tokens_carry_organization_claim(client, other_org):
    await register(client, DEFAULT_ORG_ID)
    await register(client, other_org.id)

    default_login = await login(client, DEFAULT_ORG_ID)
    other_login = await login(client, other_org.id)
    default_token = decode_token(default_login.json()["access_token"], audience=AUDIENCE_STOREFRONT)
    other_token = decode_token(other_login.json()["access_token"], audience=AUDIENCE_STOREFRONT)

    assert default_token["org"] == str(DEFAULT_ORG_ID)
    assert other_token["org"] == str(other_org.id)
    assert default_token["sub"] != other_token["sub"]


async def test_refresh_keeps_organization_claim(client):
    await register(client, DEFAULT_ORG_ID)
    tokens = (await login(client, DEFAULT_ORG_ID)).json()

    refreshed = await client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})

    assert decode_token(refreshed.json()["access_token"], audience=AUDIENCE_STOREFRONT)["org"] == str(DEFAULT_ORG_ID)


async def test_refresh_rejected_when_organization_deactivated(client, db_session):
    await register(client, DEFAULT_ORG_ID)
    tokens = (await login(client, DEFAULT_ORG_ID)).json()
    await db_session.execute(
        update(Organization).where(Organization.id == DEFAULT_ORG_ID).values(is_active=False),
    )
    await db_session.commit()

    response = await client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})

    assert response.status_code == 401


# --- письма ---


async def test_verification_email_uses_organization_site_and_sender(client, other_org, outbox):
    await register(client, other_org.id)

    email = outbox[0]
    assert f"{other_org.site_url}/ru/verify-email?token=" in email.text
    assert email.mail_from == other_org.mail_from
    assert other_org.name in email.subject


async def test_verification_email_falls_back_to_default_sender(client, outbox):
    await register(client, DEFAULT_ORG_ID)

    email = outbox[0]
    assert f"{DEFAULT_SITE_URL}/ru/verify-email?token=" in email.text
    assert email.mail_from is None  # send_email подставит MAIL_FROM из конфига


async def test_resend_scoped_to_organization(client, db_session, other_org, outbox):
    await register(client, DEFAULT_ORG_ID)

    response = await client.post(
        "/auth/verify/resend",
        json={"organization_id": str(other_org.id), "email": EMAIL},
    )

    assert response.status_code == 202
    assert len(outbox) == 1  # только письмо от регистрации в DEFAULT_ORG
