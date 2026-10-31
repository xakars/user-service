from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from sqlalchemy import delete, func, select, update

from app.cli import create_platform_admin
from app.models import StaffInvitation, StaffMembership, StaffRefreshToken, StaffRole, StaffUser
from app.utils.jwt import AUDIENCE_ADMIN, AUDIENCE_STOREFRONT, decode_token, verify_password
from tests.factories import DEFAULT_ORG_ID, STAFF_PASSWORD, create_organization, create_staff

pytestmark = pytest.mark.anyio

OWNER_EMAIL = "owner@example.com"


async def login(client, email=OWNER_EMAIL, password=STAFF_PASSWORD, organization_id=None):
    body = {"email": email, "password": password}
    if organization_id is not None:
        body["organization_id"] = str(organization_id)
    return await client.post("/staff/auth/login", json=body)


async def refresh(client, token, organization_id=None):
    body = {"refresh_token": token}
    if organization_id is not None:
        body["organization_id"] = str(organization_id)
    return await client.post("/staff/auth/refresh", json=body)


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def admin_claims(token: str) -> dict:
    payload = decode_token(token, audience=AUDIENCE_ADMIN)
    assert payload is not None
    return payload


def token_from(link: str) -> str:
    return parse_qs(urlparse(link).query)["token"][0]


def link_in(email) -> str:
    return next(word for word in email.text.split() if word.startswith("http"))


@pytest.fixture
async def owner(db_session) -> StaffUser:
    return await create_staff(db_session, memberships={DEFAULT_ORG_ID: StaffRole.OWNER})


@pytest.fixture
async def owner_token(client, owner) -> str:
    response = await login(client)
    assert response.status_code == 200
    return response.json()["access_token"]


async def invite(client, token, email="new@example.com", role="manager", organization_id=DEFAULT_ORG_ID):
    return await client.post(
        f"/staff/organizations/{organization_id}/invitations",
        json={"email": email, "role": role},
        headers=auth(token),
    )


# --- Вход ---


async def test_login_with_single_organization_selects_it(client, owner):
    response = await login(client)

    assert response.status_code == 200
    body = response.json()
    assert body["organization_id"] == str(DEFAULT_ORG_ID)
    assert body["role"] == "owner"
    assert body["is_platform_admin"] is False
    assert body["memberships"] == [
        {"organization_id": str(DEFAULT_ORG_ID), "organization_name": "Default Tours", "role": "owner"},
    ]
    claims = admin_claims(body["access_token"])
    assert claims["sub"] == str(owner.id)
    assert claims["org"] == str(DEFAULT_ORG_ID)
    assert claims["role"] == "owner"
    assert claims["pa"] is False
    assert claims["exp"] - claims["iat"] <= 15 * 60


async def test_staff_and_buyer_tokens_do_not_mix(client, owner, owner_token):
    assert decode_token(owner_token, audience=AUDIENCE_STOREFRONT) is None
    assert (await client.get("/users/me", headers=auth(owner_token))).status_code == 401

    await client.post(
        "/auth/register",
        json={"organization_id": str(DEFAULT_ORG_ID), "email": "buyer@example.com", "password": "password123"},
    )
    buyer = await client.post(
        "/auth/login",
        json={"organization_id": str(DEFAULT_ORG_ID), "email": "buyer@example.com", "password": "password123"},
    )
    buyer_tokens = buyer.json()
    assert (await client.get("/staff/me", headers=auth(buyer_tokens["access_token"]))).status_code == 401
    assert (await refresh(client, buyer_tokens["refresh_token"])).status_code == 401


async def test_buyer_with_same_email_cannot_log_in_as_staff(client, owner):
    await client.post(
        "/auth/register",
        json={"organization_id": str(DEFAULT_ORG_ID), "email": OWNER_EMAIL, "password": "buyer-password"},
    )

    assert (await login(client, password="buyer-password")).status_code == 401


@pytest.mark.parametrize(
    ("email", "password"),
    [(OWNER_EMAIL, "wrong-password"), ("nobody@example.com", STAFF_PASSWORD)],
)
async def test_login_invalid_credentials(client, owner, email, password):
    response = await login(client, email=email, password=password)

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid credentials"


async def test_login_without_password_set(client, db_session):
    await create_staff(db_session, password=None, memberships={DEFAULT_ORG_ID: StaffRole.OWNER})

    assert (await login(client, password="")).status_code == 401


async def test_login_inactive(client, db_session):
    await create_staff(db_session, is_active=False, memberships={DEFAULT_ORG_ID: StaffRole.OWNER})

    assert (await login(client)).status_code == 403


async def test_login_multiple_organizations_then_switch(client, db_session):
    other = await create_organization(db_session, name="Alpha Tours")
    await create_staff(
        db_session, memberships={DEFAULT_ORG_ID: StaffRole.OWNER, other.id: StaffRole.MANAGER},
    )

    body = (await login(client)).json()
    assert body["organization_id"] is None
    assert body["role"] is None
    assert [m["organization_name"] for m in body["memberships"]] == ["Alpha Tours", "Default Tours"]
    assert "org" not in admin_claims(body["access_token"])

    switched = await refresh(client, body["refresh_token"], organization_id=other.id)
    assert switched.status_code == 200
    assert switched.json()["role"] == "manager"
    assert admin_claims(switched.json()["access_token"])["org"] == str(other.id)

    # Обычный refresh остаётся в выбранной организации.
    again = await refresh(client, switched.json()["refresh_token"])
    assert again.json()["organization_id"] == str(other.id)
    assert admin_claims(again.json()["access_token"])["sid"] == admin_claims(body["access_token"])["sid"]


async def test_login_into_foreign_organization_is_forbidden(client, db_session, owner):
    other = await create_organization(db_session)

    assert (await login(client, organization_id=other.id)).status_code == 403


async def test_switch_into_foreign_organization_keeps_refresh_token(client, db_session, owner):
    other = await create_organization(db_session)
    tokens = (await login(client)).json()

    assert (await refresh(client, tokens["refresh_token"], organization_id=other.id)).status_code == 403
    # Отказ не тратит токен: им можно пользоваться дальше.
    assert (await refresh(client, tokens["refresh_token"])).status_code == 200


async def test_platform_admin_enters_any_active_organization_as_owner(client, db_session):
    other = await create_organization(db_session)
    disabled = await create_organization(db_session, name="Disabled", is_active=False)
    await create_staff(db_session, email="ops@example.com", is_platform_admin=True)

    body = (await login(client, email="ops@example.com", organization_id=other.id)).json()

    assert body["role"] == "owner"
    assert body["memberships"] == []
    assert admin_claims(body["access_token"])["pa"] is True
    assert (await login(client, email="ops@example.com", organization_id=disabled.id)).status_code == 403


async def test_refresh_race_within_grace_keeps_session(client, owner):
    # Две вкладки обновили сессию одним токеном: вторая получает 409, сессия жива.
    tokens = (await login(client)).json()
    rotated = (await refresh(client, tokens["refresh_token"])).json()

    assert (await refresh(client, tokens["refresh_token"])).status_code == 409
    assert (await refresh(client, rotated["refresh_token"])).status_code == 200


async def test_refresh_reuse_after_grace_revokes_family(client, db_session, owner):
    tokens = (await login(client)).json()
    rotated = (await refresh(client, tokens["refresh_token"])).json()
    await db_session.execute(
        update(StaffRefreshToken)
        .where(StaffRefreshToken.revoked_at.is_not(None))
        .values(revoked_at=datetime.now(UTC) - timedelta(minutes=5)),
    )
    await db_session.commit()

    assert (await refresh(client, tokens["refresh_token"])).status_code == 401
    assert (await refresh(client, rotated["refresh_token"])).status_code == 401


async def test_logout(client, owner):
    tokens = (await login(client)).json()

    assert (await client.post("/staff/auth/logout", json={"refresh_token": tokens["refresh_token"]})).status_code == 204
    assert (await refresh(client, tokens["refresh_token"])).status_code == 401


async def test_refresh_after_losing_access_drops_organization(client, db_session, owner):
    other = await create_organization(db_session)
    db_session.add(StaffMembership(staff_user_id=owner.id, organization_id=other.id, role="manager"))
    await db_session.commit()
    tokens = (await login(client, organization_id=other.id)).json()

    await db_session.execute(delete(StaffMembership).where(StaffMembership.organization_id == other.id))
    await db_session.commit()

    body = (await refresh(client, tokens["refresh_token"])).json()
    assert body["organization_id"] is None
    assert "org" not in admin_claims(body["access_token"])


async def test_me(client, owner, owner_token):
    response = await client.get("/staff/me", headers=auth(owner_token))

    assert response.status_code == 200
    assert response.json()["email"] == OWNER_EMAIL
    assert response.json()["memberships"][0]["role"] == "owner"


async def test_me_sees_deactivation_immediately(client, db_session, owner, owner_token):
    await db_session.execute(update(StaffUser).where(StaffUser.id == owner.id).values(is_active=False))
    await db_session.commit()

    assert (await client.get("/staff/me", headers=auth(owner_token))).status_code == 401


# --- Приглашения ---


async def test_invitation_flow_creates_account(client, owner_token, outbox):
    response = await invite(client, owner_token, email="  New@Example.com ")

    assert response.status_code == 201
    assert response.json()["email"] == "new@example.com"
    email = outbox[-1]
    assert email.to == "new@example.com"
    assert email.mail_from is None  # от платформы, не от организации
    assert "Default Tours" in email.subject
    link = link_in(email)
    assert link.startswith("http://localhost:3001/invite?token=")
    token = token_from(link)

    preview = await client.get(f"/staff/invitations/{token}")
    assert preview.json()["organization_name"] == "Default Tours"
    assert preview.json()["account_exists"] is False

    accepted = await client.post(
        "/staff/invitations/accept",
        json={"token": token, "full_name": "New Manager", "password": "new-password-1"},
    )
    assert accepted.status_code == 204

    body = (await login(client, email="new@example.com", password="new-password-1")).json()
    assert body["role"] == "manager"
    assert (await client.get(f"/staff/invitations/{token}")).status_code == 404


async def test_invitation_for_existing_account_keeps_password(client, db_session, owner_token, outbox):
    other = await create_organization(db_session)
    await create_staff(db_session, email="old@example.com", memberships={other.id: StaffRole.OWNER})
    await invite(client, owner_token, email="old@example.com")
    token = token_from(link_in(outbox[-1]))

    assert (await client.get(f"/staff/invitations/{token}")).json()["account_exists"] is True
    accepted = await client.post(
        "/staff/invitations/accept", json={"token": token, "password": "attacker-password"},
    )
    assert accepted.status_code == 204

    assert (await login(client, email="old@example.com", password="attacker-password")).status_code == 401
    body = (await login(client, email="old@example.com")).json()
    assert {m["organization_id"] for m in body["memberships"]} == {str(other.id), str(DEFAULT_ORG_ID)}


async def test_invitation_new_account_requires_details(client, owner_token, outbox):
    await invite(client, owner_token)
    token = token_from(link_in(outbox[-1]))

    response = await client.post("/staff/invitations/accept", json={"token": token, "full_name": "No Password"})

    assert response.status_code == 422


async def test_reinvite_invalidates_previous_link(client, owner_token, outbox):
    await invite(client, owner_token)
    first = token_from(link_in(outbox[-1]))
    await invite(client, owner_token, role="owner")
    second = token_from(link_in(outbox[-1]))

    assert (await client.get(f"/staff/invitations/{first}")).status_code == 404
    assert (await client.get(f"/staff/invitations/{second}")).json()["role"] == "owner"
    listed = await client.get(f"/staff/organizations/{DEFAULT_ORG_ID}/invitations", headers=auth(owner_token))
    assert [i["role"] for i in listed.json()] == ["owner"]


async def test_expired_and_revoked_invitations(client, db_session, owner_token, outbox):
    created = await invite(client, owner_token)
    token = token_from(link_in(outbox[-1]))

    revoke = await client.delete(
        f"/staff/organizations/{DEFAULT_ORG_ID}/invitations/{created.json()['id']}", headers=auth(owner_token),
    )
    assert revoke.status_code == 204
    assert (await client.get(f"/staff/invitations/{token}")).status_code == 404

    await invite(client, owner_token)
    token = token_from(link_in(outbox[-1]))
    await db_session.execute(
        update(StaffInvitation).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)),
    )
    await db_session.commit()
    accepted = await client.post(
        "/staff/invitations/accept", json={"token": token, "full_name": "Late", "password": "late-password-1"},
    )
    assert accepted.status_code == 404


async def test_invite_existing_member_conflicts(client, owner_token):
    assert (await invite(client, owner_token, email=OWNER_EMAIL)).status_code == 409


async def test_only_owner_manages_staff(client, db_session, owner):
    await create_staff(db_session, email="manager@example.com", memberships={DEFAULT_ORG_ID: StaffRole.MANAGER})
    other = await create_organization(db_session)
    await create_staff(db_session, email="outsider@example.com", memberships={other.id: StaffRole.OWNER})
    manager_token = (await login(client, email="manager@example.com")).json()["access_token"]
    outsider_token = (await login(client, email="outsider@example.com")).json()["access_token"]

    assert (await invite(client, manager_token)).status_code == 403
    assert (await invite(client, outsider_token)).status_code == 403
    assert (await client.post(
        f"/staff/organizations/{DEFAULT_ORG_ID}/invitations", json={"email": "x@example.com", "role": "manager"},
    )).status_code == 401
    members = await client.get(f"/staff/organizations/{DEFAULT_ORG_ID}/members", headers=auth(manager_token))
    assert members.status_code == 403


async def test_platform_admin_invites_first_owner(client, db_session, outbox):
    other = await create_organization(db_session)
    await create_staff(db_session, email="ops@example.com", is_platform_admin=True)
    token = (await login(client, email="ops@example.com")).json()["access_token"]

    response = await invite(client, token, email="boss@example.com", role="owner", organization_id=other.id)

    assert response.status_code == 201


# --- Участники ---


async def test_last_owner_cannot_be_demoted_or_removed(client, owner, owner_token):
    path = f"/staff/organizations/{DEFAULT_ORG_ID}/members/{owner.id}"

    demote = await client.patch(path, json={"role": "manager"}, headers=auth(owner_token))
    remove = await client.delete(path, headers=auth(owner_token))

    assert demote.status_code == 409
    assert remove.status_code == 409


async def test_role_change_ends_member_sessions(client, db_session, owner, owner_token):
    second = await create_staff(db_session, email="second@example.com", memberships={DEFAULT_ORG_ID: StaffRole.OWNER})
    second_tokens = (await login(client, email="second@example.com")).json()

    response = await client.patch(
        f"/staff/organizations/{DEFAULT_ORG_ID}/members/{second.id}",
        json={"role": "manager"},
        headers=auth(owner_token),
    )

    assert response.status_code == 204
    assert (await refresh(client, second_tokens["refresh_token"])).status_code == 401
    assert (await login(client, email="second@example.com")).json()["role"] == "manager"
    # Владелец снова единственный: понизить себя нельзя.
    demote_self = await client.patch(
        f"/staff/organizations/{DEFAULT_ORG_ID}/members/{owner.id}", json={"role": "manager"},
        headers=auth(owner_token),
    )
    assert demote_self.status_code == 409


async def test_remove_member(client, db_session, owner_token):
    member = await create_staff(db_session, email="m@example.com", memberships={DEFAULT_ORG_ID: StaffRole.MANAGER})

    path = f"/staff/organizations/{DEFAULT_ORG_ID}/members/{member.id}"
    assert (await client.delete(path, headers=auth(owner_token))).status_code == 204
    assert (await client.delete(path, headers=auth(owner_token))).status_code == 404
    listed = await client.get(f"/staff/organizations/{DEFAULT_ORG_ID}/members", headers=auth(owner_token))
    assert [m["email"] for m in listed.json()] == [OWNER_EMAIL]


# --- Пароль ---


async def test_password_reset(client, db_session, owner, outbox):
    tokens = (await login(client)).json()

    assert (await client.post("/staff/password/forgot", json={"email": OWNER_EMAIL})).status_code == 202
    link = link_in(outbox[-1])
    assert link.startswith("http://localhost:3001/reset-password?token=")
    token = token_from(link)

    reset = await client.post("/staff/password/reset", json={"token": token, "password": "brand-new-pass"})
    assert reset.status_code == 204
    assert (await refresh(client, tokens["refresh_token"])).status_code == 401
    assert (await login(client, password="brand-new-pass")).status_code == 200
    again = await client.post("/staff/password/reset", json={"token": token, "password": "another-pass-1"})
    assert again.status_code == 400


async def test_password_forgot_unknown_email_is_silent(client, outbox):
    response = await client.post("/staff/password/forgot", json={"email": "nobody@example.com"})

    assert response.status_code == 202
    assert outbox == []


async def test_password_reset_rejects_short_password(client):
    response = await client.post("/staff/password/reset", json={"token": "x", "password": "short"})

    assert response.status_code == 422


# --- CLI ---


async def test_cli_creates_platform_admin(client, db_session):
    message = await create_platform_admin("Ops@Example.com", "Ops")
    token = token_from(message.split()[-1])

    staff = await db_session.scalar(select(StaffUser).where(StaffUser.email == "ops@example.com"))
    assert staff.is_platform_admin is True
    assert staff.hashed_password is None

    reset = await client.post("/staff/password/reset", json={"token": token, "password": "ops-password-1"})
    assert reset.status_code == 204
    body = (await login(client, email="ops@example.com", password="ops-password-1")).json()
    assert body["is_platform_admin"] is True

    # Повторный запуск не трогает заданный пароль.
    assert "password already set" in await create_platform_admin("ops@example.com", "Ops")
    await db_session.refresh(staff)
    assert verify_password("ops-password-1", staff.hashed_password)


async def test_login_records_refresh_token_with_organization(client, db_session, owner):
    await login(client)

    count = await db_session.scalar(
        select(func.count()).select_from(StaffRefreshToken).where(
            StaffRefreshToken.organization_id == DEFAULT_ORG_ID,
        ),
    )
    assert count == 1
