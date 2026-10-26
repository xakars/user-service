import uuid

import pytest
from sqlalchemy import func, select

from app.models import Organization

pytestmark = pytest.mark.anyio

HEADERS = {"X-Internal-Api-Key": "test-internal-api-key"}
ORG_ID = uuid.UUID("0192f3a0-0000-7000-8000-000000000001")
PAYLOAD = {
    "name": "Tour Co",
    "site_url": "https://tour.example.com/",
    "mail_from": "Tour Co <no-reply@tour.example.com>",
}


async def upsert(client, org_id=ORG_ID, payload=PAYLOAD, headers=HEADERS):
    return await client.put(f"/internal/organizations/{org_id}", json=payload, headers=headers)


# --- доступ ---


@pytest.mark.parametrize(
    "headers",
    [{}, {"X-Internal-Api-Key": "wrong"}],
    ids=["no-key", "wrong-key"],
)
async def test_requires_valid_key(client, headers):
    put = await upsert(client, headers=headers)
    get = await client.get(f"/internal/organizations/{ORG_ID}", headers=headers)

    assert put.status_code == 401
    assert get.status_code == 401


async def test_disabled_when_key_not_configured(client, monkeypatch):
    monkeypatch.setattr("app.dependencies.internal.settings.INTERNAL_API_KEY", None)

    response = await upsert(client)

    assert response.status_code == 503


# --- PUT ---


async def test_upsert_creates_organization(client, db_session):
    response = await upsert(client)

    assert response.status_code == 200
    assert response.json() == {
        "id": str(ORG_ID),
        "name": "Tour Co",
        "site_url": "https://tour.example.com",
        "mail_from": "Tour Co <no-reply@tour.example.com>",
        "is_active": True,
    }
    organization = await db_session.get(Organization, ORG_ID)
    assert organization.name == "Tour Co"


async def test_upsert_updates_existing(client, db_session):
    await upsert(client)

    response = await upsert(
        client,
        payload={"name": "Tour Co 2", "site_url": "https://new.example.com", "is_active": False},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "Tour Co 2"
    assert body["site_url"] == "https://new.example.com"
    assert body["mail_from"] is None
    assert body["is_active"] is False

    organization = await db_session.get(Organization, ORG_ID)
    assert organization.name == "Tour Co 2"
    assert organization.updated_at >= organization.created_at


async def test_upsert_is_idempotent(client, db_session):
    first = await upsert(client)
    second = await upsert(client)

    assert first.json() == second.json()
    count = await db_session.scalar(
        select(func.count()).select_from(Organization).where(Organization.id == ORG_ID),
    )
    assert count == 1


@pytest.mark.parametrize(
    "payload",
    [
        {**PAYLOAD, "name": ""},
        {**PAYLOAD, "site_url": "not-a-url"},
        {**PAYLOAD, "mail_from": "Tour Co <not-an-email>"},
        {"name": "Tour Co"},
    ],
    ids=["empty-name", "bad-url", "bad-mail-from", "missing-site-url"],
)
async def test_upsert_validation(client, payload):
    response = await upsert(client, payload=payload)

    assert response.status_code == 422


async def test_upsert_rejects_invalid_id(client):
    response = await client.put("/internal/organizations/not-a-uuid", json=PAYLOAD, headers=HEADERS)

    assert response.status_code == 422


# --- GET ---


async def test_get_organization(client):
    await upsert(client)

    response = await client.get(f"/internal/organizations/{ORG_ID}", headers=HEADERS)

    assert response.status_code == 200
    assert response.json()["name"] == "Tour Co"


async def test_get_unknown_organization(client):
    response = await client.get(f"/internal/organizations/{uuid.uuid4()}", headers=HEADERS)

    assert response.status_code == 404
