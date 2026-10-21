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
    role: str = payload.get("role", "user")
    permissions: list = payload.get("permissions", [])

    if user_id is None:
        raise credentials_exception

    return TokenData(
        user_id=user_id,
        email=email,
        role=role,
        permissions=permissions,
    )
