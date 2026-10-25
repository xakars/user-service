from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.schemas import TokenData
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
    email: str = payload.get("email")
    email_verified: bool = payload.get("email_verified", False)
    role: str = payload.get("role", "user")
    permissions: list = payload.get("permissions", [])

    if user_id is None:
        raise credentials_exception

    return TokenData(
        user_id=user_id,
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
