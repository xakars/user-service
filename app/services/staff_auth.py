"""Сессии сотрудников.

Refresh-токен принадлежит человеку, access-токен — паре «человек + организация».
Организацию выбирают при входе или при refresh; выбор хранится в записи
refresh-токена, поэтому обычный refresh остаётся в той же организации.
"""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from uuid6 import uuid7

from app.config import get_settings
from app.models import Organization, StaffMembership, StaffRefreshToken, StaffRole, StaffUser
from app.schemas.staff import StaffMembershipRead, StaffTokenPair
from app.services.auth import InvalidRefreshTokenError
from app.services.organizations import get_active_organization
from app.utils.jwt import AUDIENCE_ADMIN, create_access_token, create_refresh_token, decode_token
from app.utils.logger import get_logger

settings = get_settings()
logger = get_logger(__name__)


class RefreshTokenRaceError(Exception):
    """Токен только что обменяли параллельным запросом: повторите запрос с новыми cookie."""


class NoOrganizationAccessError(Exception):
    """У сотрудника нет доступа к запрошенной организации (или она выключена)."""


async def organization_role(
    session: AsyncSession,
    staff: StaffUser,
    organization_id: uuid.UUID,
) -> StaffRole | None:
    """
    Роль сотрудника в активной организации. Администратор платформы без членства
    получает права owner. None — доступа нет.
    """
    if await get_active_organization(session, organization_id) is None:
        return None
    role = await session.scalar(
        select(StaffMembership.role).where(
            StaffMembership.staff_user_id == staff.id,
            StaffMembership.organization_id == organization_id,
        ),
    )
    if role is not None:
        return StaffRole(role)
    if staff.is_platform_admin:
        return StaffRole.OWNER
    return None


async def list_memberships(session: AsyncSession, staff: StaffUser) -> list[StaffMembershipRead]:
    """Членства сотрудника в активных организациях, по названию."""
    rows = await session.execute(
        select(StaffMembership.organization_id, Organization.name, StaffMembership.role)
        .join(Organization, Organization.id == StaffMembership.organization_id)
        .where(StaffMembership.staff_user_id == staff.id, Organization.is_active.is_(True))
        .order_by(Organization.name),
    )
    return [
        StaffMembershipRead(organization_id=org_id, organization_name=name, role=StaffRole(role))
        for org_id, name, role in rows
    ]


async def issue_staff_tokens(
    session: AsyncSession,
    staff: StaffUser,
    *,
    organization_id: uuid.UUID | None,
    role: StaffRole | None,
    family_id: uuid.UUID | None = None,
) -> StaffTokenPair:
    """Пара токенов и запись о refresh-токене. Коммит — на вызывающей стороне."""
    access_expires = timedelta(minutes=settings.STAFF_ACCESS_TOKEN_EXPIRE_MINUTES)
    refresh_expires = timedelta(days=settings.JWT_REFRESH_TOKEN_EXPIRE_DAYS)

    record = StaffRefreshToken(
        staff_user_id=staff.id,
        family_id=family_id or uuid7(),
        organization_id=organization_id,
        expires_at=datetime.now(UTC) + refresh_expires,
    )
    session.add(record)
    await session.flush()

    claims: dict[str, object] = {
        "sub": str(staff.id),
        "sid": str(record.family_id),
        "email": staff.email,
        "pa": staff.is_platform_admin,
    }
    if organization_id is not None and role is not None:
        claims["org"] = str(organization_id)
        claims["role"] = role.value

    return StaffTokenPair(
        access_token=create_access_token(claims, expires_delta=access_expires, audience=AUDIENCE_ADMIN),
        refresh_token=create_refresh_token(
            {"sub": str(staff.id), "jti": str(record.id)},
            expires_delta=refresh_expires,
            audience=AUDIENCE_ADMIN,
        ),
        expires_in=int(access_expires.total_seconds()),
        organization_id=organization_id if role is not None else None,
        role=role,
    )


async def _get_refresh_record(
    session: AsyncSession,
    token: str,
    *,
    for_update: bool = False,
) -> StaffRefreshToken | None:
    payload = decode_token(token, expected_type="refresh", audience=AUDIENCE_ADMIN)
    if payload is None:
        return None
    try:
        jti = uuid.UUID(payload["jti"])
    except (KeyError, TypeError, ValueError):
        return None
    query = select(StaffRefreshToken).where(StaffRefreshToken.id == jti)
    if for_update:
        query = query.with_for_update()
    return await session.scalar(query)


async def _revoke_family(session: AsyncSession, family_id: uuid.UUID) -> None:
    await session.execute(
        update(StaffRefreshToken)
        .where(StaffRefreshToken.family_id == family_id, StaffRefreshToken.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC)),
    )


async def _is_rotation_race(session: AsyncSession, record: StaffRefreshToken, now: datetime) -> bool:
    """Токен отозван ротацией секунды назад, и у семьи есть преемник. После logout преемника нет."""
    if now - record.revoked_at > timedelta(seconds=settings.STAFF_REFRESH_REUSE_GRACE_SECONDS):
        return False
    successor = await session.scalar(
        select(StaffRefreshToken.id).where(
            StaffRefreshToken.family_id == record.family_id,
            StaffRefreshToken.revoked_at.is_(None),
            StaffRefreshToken.expires_at > now,
        ),
    )
    return successor is not None


async def revoke_staff_sessions(session: AsyncSession, staff_user_id: uuid.UUID) -> None:
    """Отзывает все сессии сотрудника: после смены роли, удаления из организации, смены пароля."""
    await session.execute(
        update(StaffRefreshToken)
        .where(StaffRefreshToken.staff_user_id == staff_user_id, StaffRefreshToken.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC)),
    )


async def _refresh_organization(
    session: AsyncSession,
    staff: StaffUser,
    record: StaffRefreshToken,
    requested: uuid.UUID | None,
) -> tuple[uuid.UUID | None, StaffRole | None]:
    if requested is not None:
        role = await organization_role(session, staff, requested)
        if role is None:
            raise NoOrganizationAccessError
        return requested, role
    if record.organization_id is None:
        return None, None
    # Доступ к прежней организации могли забрать: сессия остаётся, но без организации.
    role = await organization_role(session, staff, record.organization_id)
    return (record.organization_id, role) if role is not None else (None, None)


async def rotate_staff_refresh_token(
    session: AsyncSession,
    token: str,
    organization_id: uuid.UUID | None,
) -> StaffTokenPair:
    """
    Новая пара вместо refresh-токена, при необходимости в другой организации.
    Повторное использование отозванного токена отзывает всю семью (коммит сразу).
    Если запрошенной организации нет в доступе, токен не тратится.
    """
    record = await _get_refresh_record(session, token, for_update=True)
    if record is None:
        raise InvalidRefreshTokenError

    now = datetime.now(UTC)
    if record.revoked_at is not None:
        if await _is_rotation_race(session, record, now):
            raise RefreshTokenRaceError
        await _revoke_family(session, record.family_id)
        await session.commit()
        logger.warning(
            "Staff refresh token reuse detected, family revoked",
            staff_user_id=str(record.staff_user_id),
            family_id=str(record.family_id),
        )
        raise InvalidRefreshTokenError
    if record.expires_at <= now:
        raise InvalidRefreshTokenError

    staff = await session.get(StaffUser, record.staff_user_id)
    if staff is None or not staff.is_active:
        raise InvalidRefreshTokenError

    organization_id, role = await _refresh_organization(session, staff, record, organization_id)
    record.revoked_at = now
    return await issue_staff_tokens(
        session, staff, organization_id=organization_id, role=role, family_id=record.family_id,
    )


async def revoke_staff_refresh_token(session: AsyncSession, token: str) -> None:
    """Выход: отзывает семью токена. Невалидный токен игнорируется."""
    record = await _get_refresh_record(session, token)
    if record is not None:
        await _revoke_family(session, record.family_id)
