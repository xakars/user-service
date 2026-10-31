import uuid

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db_session
from app.models import StaffRole, StaffUser
from app.services.staff_auth import organization_role
from app.utils.jwt import AUDIENCE_ADMIN, decode_token

staff_security = HTTPBearer(auto_error=False)


async def get_current_staff(
    creds: HTTPAuthorizationCredentials | None = Depends(staff_security),
    session: AsyncSession = Depends(get_db_session),
) -> StaffUser:
    """Сотрудник из БД по access-токену админки: сразу видит блокировку."""
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    payload = decode_token(creds.credentials, audience=AUDIENCE_ADMIN) if creds else None
    if payload is None:
        raise credentials_exception
    try:
        staff_id = uuid.UUID(payload["sub"])
    except (KeyError, TypeError, ValueError):
        raise credentials_exception from None

    staff = await session.get(StaffUser, staff_id)
    if staff is None or not staff.is_active:
        raise credentials_exception
    return staff


async def require_organization_owner(
    organization_id: uuid.UUID,
    staff: StaffUser = Depends(get_current_staff),
    session: AsyncSession = Depends(get_db_session),
) -> StaffUser:
    """
    Управлять сотрудниками может owner организации или администратор платформы.
    Роль берём из БД, а не из токена: снятые права действуют сразу.
    """
    if await organization_role(session, staff, organization_id) != StaffRole.OWNER:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not allowed")
    return staff
