"""Сотрудники организации: приглашения, роли, пароли.

Правило, которое держит сервис, а не интерфейс: в организации всегда есть хотя бы
один owner. Проверка идёт под блокировкой всех членств организации, чтобы два
одновременных запроса не убрали двух последних владельцев.
"""

import secrets
import uuid
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import StaffEmailToken, StaffInvitation, StaffMembership, StaffRole, StaffUser
from app.services.email_tokens import hash_token
from app.services.organizations import get_active_organization
from app.services.staff_auth import revoke_staff_sessions
from app.utils.jwt import get_password_hash

settings = get_settings()


class StaffEmailTokenPurpose(StrEnum):
    # Первый пароль: администратор платформы, созданный из CLI.
    SET_PASSWORD = "set_password"
    RESET_PASSWORD = "reset_password"


class AlreadyMemberError(Exception):
    pass


class LastOwnerError(Exception):
    pass


class InvitationInvalidError(Exception):
    """Приглашения нет, оно отозвано, принято, просрочено или организация выключена."""


class AccountDetailsRequiredError(Exception):
    """Для нового аккаунта нужны имя и пароль."""


def normalize_email(email: str) -> str:
    return email.strip().lower()


async def find_staff_by_email(session: AsyncSession, email: str) -> StaffUser | None:
    return await session.scalar(select(StaffUser).where(StaffUser.email == normalize_email(email)))


# --- Письма: задать и сбросить пароль ---


async def create_staff_email_token(
    session: AsyncSession,
    staff: StaffUser,
    purpose: StaffEmailTokenPurpose,
    ttl: timedelta,
) -> str:
    """Новый токен гасит прежние того же назначения. Возвращает сырой токен. Коммит — снаружи."""
    now = datetime.now(UTC)
    await session.execute(
        update(StaffEmailToken)
        .where(
            StaffEmailToken.staff_user_id == staff.id,
            StaffEmailToken.purpose == purpose,
            StaffEmailToken.used_at.is_(None),
        )
        .values(used_at=now),
    )
    token = secrets.token_urlsafe(32)
    session.add(
        StaffEmailToken(staff_user_id=staff.id, purpose=purpose, token_hash=hash_token(token), expires_at=now + ttl),
    )
    await session.flush()
    return token


async def last_staff_email_token_at(
    session: AsyncSession,
    staff: StaffUser,
    purpose: StaffEmailTokenPurpose,
) -> datetime | None:
    return await session.scalar(
        select(StaffEmailToken.created_at)
        .where(StaffEmailToken.staff_user_id == staff.id, StaffEmailToken.purpose == purpose)
        .order_by(StaffEmailToken.created_at.desc())
        .limit(1),
    )


async def reset_password(session: AsyncSession, token: str, password: str) -> StaffUser | None:
    """Задаёт пароль по токену из письма и завершает все сессии. None — токен недействителен."""
    record = await session.scalar(
        select(StaffEmailToken)
        .where(
            StaffEmailToken.token_hash == hash_token(token),
            StaffEmailToken.purpose.in_(list(StaffEmailTokenPurpose)),
        )
        .with_for_update(),
    )
    now = datetime.now(UTC)
    if record is None or record.used_at is not None or record.expires_at <= now:
        return None
    staff = await session.get(StaffUser, record.staff_user_id)
    if staff is None or not staff.is_active:
        return None

    record.used_at = now
    staff.hashed_password = get_password_hash(password)
    await revoke_staff_sessions(session, staff.id)
    return staff


# --- Приглашения ---


async def create_invitation(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    email: str,
    role: StaffRole,
    invited_by: StaffUser,
) -> tuple[StaffInvitation, str]:
    """
    Приглашение и сырой токен для письма. Прежнее действующее приглашение на этот
    email в организации отзывается: работает только последняя ссылка. Коммит — снаружи.
    """
    email = normalize_email(email)
    existing = await find_staff_by_email(session, email)
    if existing is not None:
        member = await session.scalar(
            select(StaffMembership.id).where(
                StaffMembership.staff_user_id == existing.id,
                StaffMembership.organization_id == organization_id,
            ),
        )
        if member is not None:
            raise AlreadyMemberError

    now = datetime.now(UTC)
    await session.execute(
        update(StaffInvitation)
        .where(
            StaffInvitation.organization_id == organization_id,
            StaffInvitation.email == email,
            StaffInvitation.accepted_at.is_(None),
            StaffInvitation.revoked_at.is_(None),
        )
        .values(revoked_at=now),
    )
    token = secrets.token_urlsafe(32)
    invitation = StaffInvitation(
        organization_id=organization_id,
        email=email,
        role=role.value,
        token_hash=hash_token(token),
        invited_by_id=invited_by.id,
        expires_at=now + timedelta(hours=settings.STAFF_INVITATION_EXPIRE_HOURS),
    )
    session.add(invitation)
    await session.flush()
    return invitation, token


async def list_pending_invitations(session: AsyncSession, organization_id: uuid.UUID) -> list[StaffInvitation]:
    result = await session.scalars(
        select(StaffInvitation)
        .where(
            StaffInvitation.organization_id == organization_id,
            StaffInvitation.accepted_at.is_(None),
            StaffInvitation.revoked_at.is_(None),
            StaffInvitation.expires_at > datetime.now(UTC),
        )
        .order_by(StaffInvitation.created_at),
    )
    return list(result)


async def revoke_invitation(session: AsyncSession, organization_id: uuid.UUID, invitation_id: uuid.UUID) -> bool:
    result = await session.execute(
        update(StaffInvitation)
        .where(
            StaffInvitation.id == invitation_id,
            StaffInvitation.organization_id == organization_id,
            StaffInvitation.accepted_at.is_(None),
            StaffInvitation.revoked_at.is_(None),
        )
        .values(revoked_at=datetime.now(UTC)),
    )
    return result.rowcount > 0


async def get_pending_invitation(
    session: AsyncSession,
    token: str,
    *,
    for_update: bool = False,
) -> StaffInvitation | None:
    query = select(StaffInvitation).where(StaffInvitation.token_hash == hash_token(token))
    if for_update:
        query = query.with_for_update()
    invitation = await session.scalar(query)
    if (
        invitation is None
        or invitation.accepted_at is not None
        or invitation.revoked_at is not None
        or invitation.expires_at <= datetime.now(UTC)
    ):
        return None
    if await get_active_organization(session, invitation.organization_id) is None:
        return None
    return invitation


async def _account_for_invitation(
    session: AsyncSession,
    invitation: StaffInvitation,
    *,
    full_name: str | None,
    password: str | None,
) -> StaffUser:
    staff = await find_staff_by_email(session, invitation.email)
    if staff is not None and not staff.is_active:
        raise InvitationInvalidError
    if staff is not None and staff.hashed_password is not None:
        return staff
    if not password or (staff is None and not full_name):
        raise AccountDetailsRequiredError

    if staff is None:
        staff = StaffUser(email=invitation.email, full_name=full_name.strip(), hashed_password=None)
        session.add(staff)
    elif full_name:
        staff.full_name = full_name.strip()
    # Аккаунт без пароля (создан из CLI и не активирован): приглашение подтверждает почту.
    staff.hashed_password = get_password_hash(password)
    await session.flush()
    return staff


async def accept_invitation(
    session: AsyncSession,
    token: str,
    *,
    full_name: str | None,
    password: str | None,
) -> StaffUser:
    """
    Принимает приглашение. Нет аккаунта — создаёт его с именем и паролем из запроса.
    Аккаунт с паролем уже есть — только добавляет организацию: ссылка из письма не
    должна менять чужой пароль. Коммит — снаружи.
    """
    invitation = await get_pending_invitation(session, token, for_update=True)
    if invitation is None:
        raise InvitationInvalidError

    staff = await _account_for_invitation(session, invitation, full_name=full_name, password=password)
    member = await session.scalar(
        select(StaffMembership).where(
            StaffMembership.staff_user_id == staff.id,
            StaffMembership.organization_id == invitation.organization_id,
        ),
    )
    if member is None:
        session.add(
            StaffMembership(
                staff_user_id=staff.id,
                organization_id=invitation.organization_id,
                role=invitation.role,
                created_by_id=invitation.invited_by_id,
            ),
        )
    invitation.accepted_at = datetime.now(UTC)
    await session.flush()
    return staff


# --- Участники ---


async def list_members(
    session: AsyncSession,
    organization_id: uuid.UUID,
) -> list[tuple[StaffMembership, StaffUser]]:
    rows = await session.execute(
        select(StaffMembership, StaffUser)
        .join(StaffUser, StaffUser.id == StaffMembership.staff_user_id)
        .where(StaffMembership.organization_id == organization_id)
        .order_by(StaffUser.full_name, StaffUser.email),
    )
    return [(membership, staff) for membership, staff in rows]


async def _lock_memberships(session: AsyncSession, organization_id: uuid.UUID) -> list[StaffMembership]:
    result = await session.scalars(
        select(StaffMembership)
        .where(StaffMembership.organization_id == organization_id)
        .order_by(StaffMembership.id)
        .with_for_update(),
    )
    return list(result)


def _is_last_owner(memberships: list[StaffMembership], target: StaffMembership) -> bool:
    owners = [m for m in memberships if m.role == StaffRole.OWNER]
    return target.role == StaffRole.OWNER and len(owners) == 1


async def change_member_role(
    session: AsyncSession,
    organization_id: uuid.UUID,
    staff_user_id: uuid.UUID,
    role: StaffRole,
) -> StaffMembership | None:
    """None — такого участника нет. Смена роли завершает сессии участника. Коммит — снаружи."""
    memberships = await _lock_memberships(session, organization_id)
    target = next((m for m in memberships if m.staff_user_id == staff_user_id), None)
    if target is None:
        return None
    if target.role == role:
        return target
    if role != StaffRole.OWNER and _is_last_owner(memberships, target):
        raise LastOwnerError
    target.role = role.value
    await revoke_staff_sessions(session, staff_user_id)
    await session.flush()
    return target


async def remove_member(session: AsyncSession, organization_id: uuid.UUID, staff_user_id: uuid.UUID) -> bool:
    """False — такого участника нет. Удаление завершает сессии участника. Коммит — снаружи."""
    memberships = await _lock_memberships(session, organization_id)
    target = next((m for m in memberships if m.staff_user_id == staff_user_id), None)
    if target is None:
        return False
    if _is_last_owner(memberships, target):
        raise LastOwnerError
    await session.delete(target)
    await revoke_staff_sessions(session, staff_user_id)
    await session.flush()
    return True
