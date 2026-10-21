from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db_session
from app.models import User
from app.schemas import LoginRequest, RefreshRequest, TokenPair, UserCreate, UserRead
from app.services.auth import (
    InvalidRefreshTokenError,
    issue_token_pair,
    revoke_refresh_token,
    rotate_refresh_token,
)
from app.utils.jwt import get_password_hash, verify_password
from app.utils.logger import get_logger

auth_router = APIRouter(prefix="/auth", tags=["Authentication"])
logger = get_logger(__name__)

# Хеш-заглушка: проверяем пароль даже для несуществующего email,
# чтобы по времени ответа нельзя было понять, есть ли такой пользователь
_DUMMY_PASSWORD_HASH = get_password_hash("dummy-password-for-timing")


def _normalize_email(email: str) -> str:
    return email.strip().lower()


@auth_router.post("/register", response_model=UserRead, status_code=status.HTTP_201_CREATED)
async def register(
    request: UserCreate,
    session: AsyncSession = Depends(get_db_session),
):
    """Регистрация пользователя по email и паролю."""
    user = User(
        email=_normalize_email(request.email),
        hashed_password=get_password_hash(request.password),
    )
    session.add(user)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="User with this email already exists",
        ) from None

    logger.info("User registered", user_id=str(user.id))
    return UserRead(id=user.id, email=user.email)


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

    user = await session.scalar(
        select(User).where(User.email == _normalize_email(request.email)),
    )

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
