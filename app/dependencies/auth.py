import uuid

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db_session
from app.models import User
from app.schemas import TokenData
from app.services.organizations import get_active_organization
from app.utils.jwt import decode_token
from app.utils.logger import get_logger

logger = get_logger(__name__)
security = HTTPBearer()


async def get_current_user(
    creds: HTTPAuthorizationCredentials = Depends(security),
) -> TokenData:

    token = creds.credentials
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )

    payload = decode_token(token, expected_type="access")

    if payload is None:
        raise credentials_exception

    user_id: str = payload.get("sub")
    organization_id: str = payload.get("org")
    email: str = payload.get("email")
    email_verified: bool = payload.get("email_verified", False)
    role: str = payload.get("role", "user")
    permissions: list = payload.get("permissions", [])

    if user_id is None or organization_id is None:
        raise credentials_exception

    return TokenData(
        user_id=user_id,
        organization_id=organization_id,
        email=email,
        email_verified=email_verified,
        role=role,
        permissions=permissions,
    )


async def get_current_verified_user(
    user: TokenData = Depends(get_current_user),
) -> TokenData:
    if not user.email_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Email is not verified",
        )
    return user


async def get_current_db_user(
    token: TokenData = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> User:
    """
    Пользователь из БД по access-токену. В отличие от get_current_user, сразу
    видит удаление, блокировку пользователя и выключение организации.
    """
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        user_id = uuid.UUID(token.user_id)
        organization_id = uuid.UUID(token.organization_id)
    except ValueError:
        raise credentials_exception from None

    user = await session.get(User, user_id)
    if user is None or user.organization_id != organization_id or not user.is_active:
        raise credentials_exception
    if await get_active_organization(session, organization_id) is None:
        raise credentials_exception
    return user
