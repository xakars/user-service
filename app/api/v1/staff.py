import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.session import get_db_session
from app.dependencies.staff import get_current_staff, require_organization_owner
from app.models import Organization, StaffRole, StaffUser
from app.schemas.staff import (
    StaffInvitationAccept,
    StaffInvitationCreate,
    StaffInvitationPreview,
    StaffInvitationRead,
    StaffLoginRequest,
    StaffLogoutRequest,
    StaffMe,
    StaffMemberRead,
    StaffMemberUpdate,
    StaffPasswordForgotRequest,
    StaffPasswordResetRequest,
    StaffRefreshRequest,
    StaffSession,
    StaffTokenPair,
)
from app.services.auth import InvalidRefreshTokenError
from app.services.mail import send_staff_invitation_email, send_staff_password_reset_email
from app.services.staff_auth import (
    NoOrganizationAccessError,
    RefreshTokenRaceError,
    issue_staff_tokens,
    list_memberships,
    organization_role,
    revoke_staff_refresh_token,
    rotate_staff_refresh_token,
)
from app.services.staff_members import (
    AccountDetailsRequiredError,
    AlreadyMemberError,
    InvitationInvalidError,
    LastOwnerError,
    StaffEmailTokenPurpose,
    accept_invitation,
    change_member_role,
    create_invitation,
    create_staff_email_token,
    find_staff_by_email,
    get_pending_invitation,
    last_staff_email_token_at,
    list_members,
    list_pending_invitations,
    remove_member,
    reset_password,
    revoke_invitation,
)
from app.utils.jwt import get_password_hash, verify_password
from app.utils.logger import get_logger

staff_router = APIRouter(prefix="/staff", tags=["Staff"])
staff_organization_router = APIRouter(prefix="/staff/organizations/{organization_id}", tags=["Staff"])
settings = get_settings()
logger = get_logger(__name__)

# Проверяем пароль и для несуществующего email: по времени ответа не понять, есть ли сотрудник.
_DUMMY_PASSWORD_HASH = get_password_hash("dummy-password-for-timing")

_NO_ACCESS = HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="No access to this organization")
_LAST_OWNER = HTTPException(
    status_code=status.HTTP_409_CONFLICT, detail="Organization must keep at least one owner",
)


# --- Вход ---


@staff_router.post("/auth/login", response_model=StaffSession)
async def staff_login(request: StaffLoginRequest, session: AsyncSession = Depends(get_db_session)):
    """
    Вход в админку. Организацию можно выбрать сразу; без выбора сотрудник с
    единственной организацией попадает в неё, иначе access-токен выписан без
    организации, и её выбирают через /staff/auth/refresh.
    """
    staff = await find_staff_by_email(session, request.email)
    if staff is None or staff.hashed_password is None:
        verify_password(request.password, _DUMMY_PASSWORD_HASH)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")
    if not verify_password(request.password, staff.hashed_password):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")
    if not staff.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Inactive user")

    memberships = await list_memberships(session, staff)
    organization_id = request.organization_id
    if organization_id is None and len(memberships) == 1:
        organization_id = memberships[0].organization_id
    role = await organization_role(session, staff, organization_id) if organization_id else None
    if request.organization_id is not None and role is None:
        raise _NO_ACCESS

    staff.last_login_at = datetime.now(UTC)
    tokens = await issue_staff_tokens(session, staff, organization_id=organization_id, role=role)
    await session.commit()
    logger.info("Staff logged in", staff_user_id=str(staff.id), organization_id=str(organization_id))
    return StaffSession(
        **tokens.model_dump(),
        is_platform_admin=staff.is_platform_admin,
        memberships=memberships,
    )


@staff_router.post("/auth/refresh", response_model=StaffTokenPair)
async def staff_refresh(request: StaffRefreshRequest, session: AsyncSession = Depends(get_db_session)):
    """Новая пара токенов; с organization_id — переключение организации без повторного входа."""
    try:
        tokens = await rotate_staff_refresh_token(session, request.refresh_token, request.organization_id)
    except InvalidRefreshTokenError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token") from None
    except NoOrganizationAccessError:
        raise _NO_ACCESS from None
    except RefreshTokenRaceError:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Refresh token already rotated") from None
    await session.commit()
    return tokens


@staff_router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
async def staff_logout(request: StaffLogoutRequest, session: AsyncSession = Depends(get_db_session)):
    await revoke_staff_refresh_token(session, request.refresh_token)
    await session.commit()


@staff_router.get("/me", response_model=StaffMe)
async def staff_me(
    staff: StaffUser = Depends(get_current_staff),
    session: AsyncSession = Depends(get_db_session),
):
    return StaffMe(
        id=staff.id,
        email=staff.email,
        full_name=staff.full_name,
        is_platform_admin=staff.is_platform_admin,
        memberships=await list_memberships(session, staff),
    )


# --- Пароль ---


@staff_router.post("/password/forgot", status_code=status.HTTP_202_ACCEPTED)
async def staff_password_forgot(
    request: StaffPasswordForgotRequest,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_db_session),
):
    """Всегда 202: по ответу не понять, есть ли такой сотрудник."""
    staff = await find_staff_by_email(session, request.email)
    if staff is None or not staff.is_active:
        return

    purpose = StaffEmailTokenPurpose.RESET_PASSWORD
    last_sent = await last_staff_email_token_at(session, staff, purpose)
    if last_sent is not None and datetime.now(UTC) - last_sent < timedelta(
        seconds=settings.EMAIL_RESEND_COOLDOWN_SECONDS,
    ):
        return

    token = await create_staff_email_token(
        session, staff, purpose, ttl=timedelta(minutes=settings.STAFF_PASSWORD_RESET_EXPIRE_MINUTES),
    )
    await session.commit()
    background_tasks.add_task(send_staff_password_reset_email, staff.email, token)


@staff_router.post("/password/reset", status_code=status.HTTP_204_NO_CONTENT)
async def staff_password_reset(request: StaffPasswordResetRequest, session: AsyncSession = Depends(get_db_session)):
    """Новый пароль по ссылке из письма. Все сессии сотрудника завершаются."""
    staff = await reset_password(session, request.token, request.password)
    if staff is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or expired token")
    await session.commit()
    logger.info("Staff password reset", staff_user_id=str(staff.id))


# --- Приглашение: сторона приглашённого ---


@staff_router.get("/invitations/{token}", response_model=StaffInvitationPreview)
async def staff_invitation_preview(token: str, session: AsyncSession = Depends(get_db_session)):
    invitation = await get_pending_invitation(session, token)
    if invitation is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invitation not found or expired")
    organization = await session.get(Organization, invitation.organization_id)
    staff = await find_staff_by_email(session, invitation.email)
    return StaffInvitationPreview(
        organization_name=organization.name,
        email=invitation.email,
        role=StaffRole(invitation.role),
        expires_at=invitation.expires_at,
        account_exists=staff is not None and staff.hashed_password is not None,
    )


@staff_router.post("/invitations/accept", status_code=status.HTTP_204_NO_CONTENT)
async def staff_invitation_accept(request: StaffInvitationAccept, session: AsyncSession = Depends(get_db_session)):
    """Принимает приглашение. Вход — отдельно, через /staff/auth/login."""
    try:
        staff = await accept_invitation(
            session, request.token, full_name=request.full_name, password=request.password,
        )
    except InvitationInvalidError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invitation not found or expired") from None
    except AccountDetailsRequiredError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="full_name and password are required",
        ) from None
    except IntegrityError:
        # Тот же email приняли параллельно по другой ссылке.
        await session.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Invitation already accepted") from None
    await session.commit()
    logger.info("Staff invitation accepted", staff_user_id=str(staff.id))


# --- Организация: сотрудники и приглашения (owner) ---


@staff_organization_router.get("/members", response_model=list[StaffMemberRead])
async def staff_members(
    organization_id: uuid.UUID,
    _: StaffUser = Depends(require_organization_owner),
    session: AsyncSession = Depends(get_db_session),
):
    return [
        StaffMemberRead(
            staff_user_id=staff.id,
            email=staff.email,
            full_name=staff.full_name,
            role=StaffRole(membership.role),
            created_at=membership.created_at,
        )
        for membership, staff in await list_members(session, organization_id)
    ]


@staff_organization_router.patch("/members/{staff_user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def staff_member_update(
    organization_id: uuid.UUID,
    staff_user_id: uuid.UUID,
    request: StaffMemberUpdate,
    _: StaffUser = Depends(require_organization_owner),
    session: AsyncSession = Depends(get_db_session),
):
    try:
        membership = await change_member_role(session, organization_id, staff_user_id, request.role)
    except LastOwnerError:
        raise _LAST_OWNER from None
    if membership is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found")
    await session.commit()


@staff_organization_router.delete("/members/{staff_user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def staff_member_remove(
    organization_id: uuid.UUID,
    staff_user_id: uuid.UUID,
    _: StaffUser = Depends(require_organization_owner),
    session: AsyncSession = Depends(get_db_session),
):
    try:
        removed = await remove_member(session, organization_id, staff_user_id)
    except LastOwnerError:
        raise _LAST_OWNER from None
    if not removed:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found")
    await session.commit()


@staff_organization_router.get("/invitations", response_model=list[StaffInvitationRead])
async def staff_invitations(
    organization_id: uuid.UUID,
    _: StaffUser = Depends(require_organization_owner),
    session: AsyncSession = Depends(get_db_session),
):
    return [
        StaffInvitationRead(
            id=invitation.id,
            email=invitation.email,
            role=StaffRole(invitation.role),
            expires_at=invitation.expires_at,
            created_at=invitation.created_at,
        )
        for invitation in await list_pending_invitations(session, organization_id)
    ]


@staff_organization_router.post(
    "/invitations", response_model=StaffInvitationRead, status_code=status.HTTP_201_CREATED,
)
async def staff_invitation_create(
    organization_id: uuid.UUID,
    request: StaffInvitationCreate,
    background_tasks: BackgroundTasks,
    staff: StaffUser = Depends(require_organization_owner),
    session: AsyncSession = Depends(get_db_session),
):
    """Приглашение по email. Повторное на тот же email заменяет прежнее (старая ссылка гаснет)."""
    try:
        invitation, token = await create_invitation(
            session, organization_id=organization_id, email=request.email, role=request.role, invited_by=staff,
        )
    except AlreadyMemberError:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Already a member") from None
    except IntegrityError:
        await session.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Invitation is being created") from None

    organization = await session.get(Organization, organization_id)
    result = StaffInvitationRead(
        id=invitation.id,
        email=invitation.email,
        role=StaffRole(invitation.role),
        expires_at=invitation.expires_at,
        created_at=invitation.created_at,
    )
    await session.commit()
    background_tasks.add_task(
        send_staff_invitation_email, invitation.email, token, organization.name, staff.full_name,
    )
    logger.info("Staff invited", organization_id=str(organization_id), invitation_id=str(invitation.id))
    return result


@staff_organization_router.delete("/invitations/{invitation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def staff_invitation_revoke(
    organization_id: uuid.UUID,
    invitation_id: uuid.UUID,
    _: StaffUser = Depends(require_organization_owner),
    session: AsyncSession = Depends(get_db_session),
):
    if not await revoke_invitation(session, organization_id, invitation_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invitation not found")
    await session.commit()
