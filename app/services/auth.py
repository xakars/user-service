import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import RefreshToken, User
from app.schemas import TokenPair
from app.services.organizations import get_active_organization
from app.utils.jwt import AUDIENCE_STOREFRONT, create_access_token, create_refresh_token, decode_token
from app.utils.logger import get_logger

settings = get_settings()
logger = get_logger(__name__)


class InvalidRefreshTokenError(Exception):
    pass


async def issue_token_pair(
    session: AsyncSession,
    user: User,
    family_id: uuid.UUID | None = None,
) -> TokenPair:
    """Создаёт пару токенов и запись о refresh-токене. Коммит — на вызывающей стороне."""
    access_expires = timedelta(minutes=settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES)
    refresh_expires = timedelta(days=settings.JWT_REFRESH_TOKEN_EXPIRE_DAYS)

    refresh_record = RefreshToken(
        user_id=user.id,
        family_id=family_id or uuid.uuid4(),
        expires_at=datetime.now(UTC) + refresh_expires,
    )
    session.add(refresh_record)
    await session.flush()

    access_token = create_access_token(
        data={
            "sub": str(user.id),
            "org": str(user.organization_id),
            "email": user.email,
            "email_verified": user.is_verified,
        },
        expires_delta=access_expires,
        audience=AUDIENCE_STOREFRONT,
    )
    refresh_token = create_refresh_token(
        data={"sub": str(user.id), "jti": str(refresh_record.id)},
        expires_delta=refresh_expires,
        audience=AUDIENCE_STOREFRONT,
    )
    return TokenPair(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in=int(access_expires.total_seconds()),
    )


async def revoke_family(session: AsyncSession, family_id: uuid.UUID) -> None:
    await session.execute(
        update(RefreshToken)
        .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC)),
    )


async def _get_token_record(
    session: AsyncSession,
    token: str,
    *,
    for_update: bool = False,
) -> RefreshToken | None:
    payload = decode_token(token, expected_type="refresh", audience=AUDIENCE_STOREFRONT)
    if payload is None:
        return None
    try:
        jti = uuid.UUID(payload["jti"])
    except (KeyError, TypeError, ValueError):
        return None

    query = select(RefreshToken).where(RefreshToken.id == jti)
    if for_update:
        query = query.with_for_update()
    return await session.scalar(query)


async def rotate_refresh_token(session: AsyncSession, token: str) -> TokenPair:
    """
    Обменивает refresh-токен на новую пару. Старый токен отзывается.
    Повторное использование отозванного токена отзывает всю семью и коммитится
    сразу, чтобы отзыв не откатился вместе с ошибкой.
    """
    record = await _get_token_record(session, token, for_update=True)
    if record is None:
        raise InvalidRefreshTokenError

    now = datetime.now(UTC)

    if record.revoked_at is not None:
        await revoke_family(session, record.family_id)
        await session.commit()
        logger.warning(
            "Refresh token reuse detected, family revoked",
            user_id=str(record.user_id),
            family_id=str(record.family_id),
        )
        raise InvalidRefreshTokenError

    if record.expires_at <= now:
        raise InvalidRefreshTokenError

    user = await session.get(User, record.user_id)
    if user is None or not user.is_active:
        raise InvalidRefreshTokenError
    if await get_active_organization(session, user.organization_id) is None:
        raise InvalidRefreshTokenError

    record.revoked_at = now
    return await issue_token_pair(session, user, family_id=record.family_id)


async def revoke_refresh_token(session: AsyncSession, token: str) -> None:
    """Logout: отзывает семью, к которой относится токен. Невалидный токен игнорируется."""
    record = await _get_token_record(session, token)
    if record is not None:
        await revoke_family(session, record.family_id)
