import re
import smtplib
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, update

from app.models import EmailToken, User
from app.utils.jwt import AUDIENCE_STOREFRONT, decode_token
from tests.factories import DEFAULT_ORG_ID

pytestmark = pytest.mark.anyio

EMAIL = "user@example.com"
PASSWORD = "password123"
ORG = str(DEFAULT_ORG_ID)


def extract_token(email) -> str:
    match = re.search(r"/verify-email\?token=([\w-]+)", email.text)
    assert match, email.text
    return match.group(1)


async def register(client, email=EMAIL):
    response = await client.post(
        "/auth/register", json={"organization_id": ORG, "email": email, "password": PASSWORD},
    )
    assert response.status_code == 201
    return response.json()


async def verify(client, token):
    return await client.post("/auth/verify", json={"token": token})


async def resend(client, email=EMAIL):
    return await client.post("/auth/verify/resend", json={"organization_id": ORG, "email": email})


async def allow_resend(db_session):
    """Сдвигает время создания токенов в прошлое, чтобы не ждать cooldown."""
    await db_session.execute(
        update(EmailToken).values(created_at=datetime.now(UTC) - timedelta(hours=1)),
    )
    await db_session.commit()


# --- письмо при регистрации ---


async def test_register_sends_verification_email(client, outbox):
    body = await register(client)

    assert body["is_verified"] is False
    assert len(outbox) == 1
    assert outbox[0].to == EMAIL
    assert extract_token(outbox[0]) in outbox[0].html


async def test_token_stored_only_as_hash(client, db_session, outbox):
    await register(client)
    token = extract_token(outbox[0])

    record = await db_session.scalar(select(EmailToken))

    assert record.purpose == "verify_email"
    assert record.token_hash != token
    assert len(record.token_hash) == 64


async def test_register_duplicate_does_not_send_email(client, outbox):
    await register(client)

    await client.post("/auth/register", json={"organization_id": ORG, "email": EMAIL, "password": PASSWORD})

    assert len(outbox) == 1


async def test_smtp_failure_does_not_break_registration(client, monkeypatch):
    def broken_send_email(*args, **kwargs):
        raise smtplib.SMTPServerDisconnected("boom")

    monkeypatch.setattr("app.services.mail.send_email", broken_send_email)

    response = await client.post(
        "/auth/register", json={"organization_id": ORG, "email": EMAIL, "password": PASSWORD},
    )

    assert response.status_code == 201


# --- /auth/verify ---


async def test_verify_marks_user_verified(client, db_session, outbox):
    body = await register(client)

    response = await verify(client, extract_token(outbox[0]))

    assert response.status_code == 204
    user = await db_session.get(User, body["id"])
    assert user.is_verified is True


async def test_verify_token_is_single_use(client, outbox):
    await register(client)
    token = extract_token(outbox[0])
    await verify(client, token)

    response = await verify(client, token)

    assert response.status_code == 400


async def test_verify_expired_token(client, db_session, outbox):
    await register(client)
    await db_session.execute(
        update(EmailToken).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)),
    )
    await db_session.commit()

    response = await verify(client, extract_token(outbox[0]))

    assert response.status_code == 400


async def test_verify_unknown_token(client):
    response = await verify(client, "not-a-real-token")

    assert response.status_code == 400
    assert response.json() == {"detail": "Invalid or expired verification token"}


async def test_email_verified_claim_in_access_token(client, outbox):
    await register(client)
    login_before = await client.post(
        "/auth/login", json={"organization_id": ORG, "email": EMAIL, "password": PASSWORD},
    )
    await verify(client, extract_token(outbox[0]))

    refreshed = await client.post(
        "/auth/refresh", json={"refresh_token": login_before.json()["refresh_token"]},
    )

    assert decode_token(login_before.json()["access_token"], audience=AUDIENCE_STOREFRONT)["email_verified"] is False
    assert decode_token(refreshed.json()["access_token"], audience=AUDIENCE_STOREFRONT)["email_verified"] is True


# --- /auth/verify/resend ---


async def test_resend_sends_new_link_and_invalidates_old(client, db_session, outbox):
    await register(client)
    old_token = extract_token(outbox[0])
    await allow_resend(db_session)

    response = await resend(client, email=EMAIL.upper())

    assert response.status_code == 202
    assert len(outbox) == 2
    new_token = extract_token(outbox[1])
    assert new_token != old_token
    assert (await verify(client, old_token)).status_code == 400
    assert (await verify(client, new_token)).status_code == 204


async def test_resend_respects_cooldown(client, db_session, outbox):
    await register(client)

    response = await resend(client)

    assert response.status_code == 202
    assert len(outbox) == 1
    count = await db_session.scalar(select(func.count()).select_from(EmailToken))
    assert count == 1


async def test_resend_unknown_email_is_silent(client, outbox):
    response = await resend(client, email="nobody@example.com")

    assert response.status_code == 202
    assert outbox == []


async def test_resend_already_verified_is_silent(client, db_session, outbox):
    await register(client)
    await verify(client, extract_token(outbox[0]))
    await allow_resend(db_session)

    response = await resend(client)

    assert response.status_code == 202
    assert len(outbox) == 1


async def test_resend_inactive_user_is_silent(client, db_session, outbox):
    await register(client)
    await db_session.execute(update(User).values(is_active=False))
    await allow_resend(db_session)

    response = await resend(client)

    assert response.status_code == 202
    assert len(outbox) == 1


# --- язык письма ---


async def test_email_comes_in_signup_language(client, outbox):
    response = await client.post(
        "/auth/register",
        json={"organization_id": ORG, "email": EMAIL, "password": PASSWORD, "locale": "ky"},
    )

    assert response.json()["locale"] == "ky"
    assert "/ky/verify-email?token=" in outbox[0].text
    assert outbox[0].subject.startswith("Email тастыктоо")
    assert extract_token(outbox[0])


async def test_account_without_language_gets_russian_email(client, outbox):
    body = await register(client)

    assert body["locale"] is None
    assert "/ru/verify-email?token=" in outbox[0].text
    assert outbox[0].subject.startswith("Подтверждение email")


async def test_resend_switches_to_page_language(client, db_session, outbox):
    await register(client)
    await allow_resend(db_session)

    response = await client.post(
        "/auth/verify/resend", json={"organization_id": ORG, "email": EMAIL, "locale": "en"},
    )

    assert response.status_code == 202
    assert "/en/verify-email?token=" in outbox[-1].text
    assert outbox[-1].subject.startswith("Confirm your email")
    stored = await db_session.scalar(select(User.locale).where(User.email == EMAIL))
    assert stored == "en"


async def test_unknown_language_is_rejected(client, outbox):
    response = await client.post(
        "/auth/register",
        json={"organization_id": ORG, "email": EMAIL, "password": PASSWORD, "locale": "de"},
    )

    assert response.status_code == 422
    assert outbox == []
