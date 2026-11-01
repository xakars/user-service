import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.session import get_db_session
from app.models import Organization, User
from app.schemas import (
    LoginRequest,
    RefreshRequest,
    ResendVerificationRequest,
    TokenPair,
    UserCreate,
    UserRead,
    VerifyEmailRequest,
)
from app.services.auth import (
    InvalidRefreshTokenError,
    issue_token_pair,
    revoke_refresh_token,
    rotate_refresh_token,
)
from app.services.email_tokens import (
    EmailTokenPurpose,
    consume_email_token,
    create_email_token,
    last_token_created_at,
)
from app.services.mail import MailBranding, send_verification_email
from app.services.organizations import get_active_organization
from app.utils.jwt import get_password_hash, verify_password
from app.utils.logger import get_logger

auth_router = APIRouter(prefix="/auth", tags=["Authentication"])
settings = get_settings()
logger = get_logger(__name__)

# Хеш-заглушка: проверяем пароль даже для несуществующего email,
# чтобы по времени ответа нельзя было понять, есть ли такой пользователь
_DUMMY_PASSWORD_HASH = get_password_hash("dummy-password-for-timing")


def _normalize_email(email: str) -> str:
    return email.strip().lower()


async def _find_user(session: AsyncSession, organization_id: uuid.UUID, email: str) -> User | None:
    """Ищет пользователя только внутри организации, и только если она активна."""
    return await session.scalar(
        select(User)
        .join(Organization, Organization.id == User.organization_id)
        .where(
            User.organization_id == organization_id,
            User.email == _normalize_email(email),
            Organization.is_active.is_(True),
        ),
    )


async def _create_verification_token(session: AsyncSession, user: User) -> str:
    return await create_email_token(
        session,
        user,
        EmailTokenPurpose.VERIFY_EMAIL,
        ttl=timedelta(hours=settings.EMAIL_VERIFY_TOKEN_EXPIRE_HOURS),
    )


@auth_router.post("/register", response_model=UserRead, status_code=status.HTTP_201_CREATED)
async def register(
    request: UserCreate,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_db_session),
):
    """
    Регистрация пользователя в организации по email и паролю. Отправляет письмо для подтверждения почты.
    Один email в разных организациях — разные, независимые аккаунты.
    """
    organization = await get_active_organization(session, request.organization_id)
    if organization is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Organization not found",
        )

    user = User(
        organization_id=organization.id,
        email=_normalize_email(request.email),
        hashed_password=get_password_hash(request.password),
        first_name=request.first_name,
        last_name=request.last_name,
        phone=request.phone,
        locale=request.locale,
    )
    session.add(user)
    try:
        await session.flush()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="User with this email already exists",
        ) from None

    token = await _create_verification_token(session, user)
    await session.commit()
    background_tasks.add_task(
        send_verification_email, user.email, token, MailBranding.from_organization(organization), user.locale,
    )

    logger.info("User registered", user_id=str(user.id), organization_id=str(organization.id))
    return UserRead(
        id=user.id,
        organization_id=user.organization_id,
        email=user.email,
        is_verified=user.is_verified,
        first_name=user.first_name,
        last_name=user.last_name,
        phone=user.phone,
        locale=user.locale,
    )


@auth_router.post("/verify", status_code=status.HTTP_204_NO_CONTENT)
async def verify_email(
    request: VerifyEmailRequest,
    session: AsyncSession = Depends(get_db_session),
):
    """Подтверждение почты по токену из письма. Ссылка одноразовая."""
    user = await consume_email_token(session, request.token, EmailTokenPurpose.VERIFY_EMAIL)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired verification token",
        )
    user.is_verified = True
    await session.commit()
    logger.info("Email verified", user_id=str(user.id))


@auth_router.post("/verify/resend", status_code=status.HTTP_202_ACCEPTED)
async def resend_verification(
    request: ResendVerificationRequest,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_db_session),
):
    """
    Повторная отправка письма. Всегда отвечает 202, чтобы по ответу
    нельзя было понять, зарегистрирован ли email и подтверждён ли он.
    """
    user = await _find_user(session, request.organization_id, request.email)
    if user is None or user.is_verified or not user.is_active:
        return

    last_sent = await last_token_created_at(session, user, EmailTokenPurpose.VERIFY_EMAIL)
    cooldown = timedelta(seconds=settings.EMAIL_RESEND_COOLDOWN_SECONDS)
    if last_sent is not None and datetime.now(UTC) - last_sent < cooldown:
        return

    if request.locale is not None:
        user.locale = request.locale
    organization = await session.get(Organization, user.organization_id)
    token = await _create_verification_token(session, user)
    await session.commit()
    background_tasks.add_task(
        send_verification_email, user.email, token, MailBranding.from_organization(organization), user.locale,
    )


@auth_router.post("/login", response_model=TokenPair)
async def login(
    request: LoginRequest,
    session: AsyncSession = Depends(get_db_session),
):
    """Аутентификация пользователя и выдача токенов."""
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid credentials",
    )

    user = await _find_user(session, request.organization_id, request.email)

    if user is None or user.hashed_password is None:
        verify_password(request.password, _DUMMY_PASSWORD_HASH)
        raise credentials_exception

    if not verify_password(request.password, user.hashed_password):
        raise credentials_exception

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Inactive user",
        )

    tokens = await issue_token_pair(session, user)
    await session.commit()
    return tokens


@auth_router.post("/refresh", response_model=TokenPair)
async def refresh(
    request: RefreshRequest,
    session: AsyncSession = Depends(get_db_session),
):
    """Обмен refresh-токена на новую пару. Старый refresh-токен отзывается."""
    try:
        tokens = await rotate_refresh_token(session, request.refresh_token)
    except InvalidRefreshTokenError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid refresh token",
        ) from None
    await session.commit()
    return tokens


@auth_router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    request: RefreshRequest,
    session: AsyncSession = Depends(get_db_session),
):
    """Выход: отзывает refresh-токен и всю его цепочку ротаций."""
    await revoke_refresh_token(session, request.refresh_token)
    await session.commit()
