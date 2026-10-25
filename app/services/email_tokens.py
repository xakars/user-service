import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import EmailToken, User


class EmailTokenPurpose(StrEnum):
    VERIFY_EMAIL = "verify_email"


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def create_email_token(
    session: AsyncSession,
    user: User,
    purpose: EmailTokenPurpose,
    ttl: timedelta,
) -> str:
    """
    Создаёт токен и гасит прежние неиспользованные токены того же назначения,
    чтобы действовала только последняя ссылка. Возвращает сырой токен для письма.
    Коммит — на вызывающей стороне.
    """
    now = datetime.now(UTC)
    await session.execute(
        update(EmailToken)
        .where(
            EmailToken.user_id == user.id,
            EmailToken.purpose == purpose,
            EmailToken.used_at.is_(None),
        )
        .values(used_at=now),
    )

    token = secrets.token_urlsafe(32)
    session.add(
        EmailToken(
            user_id=user.id,
            purpose=purpose,
            token_hash=_hash_token(token),
            expires_at=now + ttl,
        ),
    )
    await session.flush()
    return token


async def consume_email_token(
    session: AsyncSession,
    token: str,
    purpose: EmailTokenPurpose,
) -> User | None:
    """Помечает токен использованным и возвращает его владельца. None — токен недействителен."""
    record = await session.scalar(
        select(EmailToken)
        .where(EmailToken.token_hash == _hash_token(token), EmailToken.purpose == purpose)
        .with_for_update(),
    )
    now = datetime.now(UTC)
    if record is None or record.used_at is not None or record.expires_at <= now:
        return None

    record.used_at = now
    return await session.get(User, record.user_id)


async def last_token_created_at(
    session: AsyncSession,
    user: User,
    purpose: EmailTokenPurpose,
) -> datetime | None:
    return await session.scalar(
        select(EmailToken.created_at)
        .where(EmailToken.user_id == user.id, EmailToken.purpose == purpose)
        .order_by(EmailToken.created_at.desc())
        .limit(1),
    )
