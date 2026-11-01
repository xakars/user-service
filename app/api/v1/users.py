from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db_session
from app.dependencies.auth import get_current_db_user
from app.models import User
from app.schemas import UserRead, UserUpdate
from app.utils.logger import get_logger

users_router = APIRouter(prefix="/users", tags=["Users"])
logger = get_logger(__name__)


def _to_read(user: User) -> UserRead:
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


@users_router.get("/me", response_model=UserRead)
async def get_me(user: User = Depends(get_current_db_user)):
    """Профиль текущего пользователя."""
    return _to_read(user)


@users_router.patch("/me", response_model=UserRead)
async def update_me(
    request: UserUpdate,
    user: User = Depends(get_current_db_user),
    session: AsyncSession = Depends(get_db_session),
):
    """Частичное обновление профиля: меняются только переданные поля, null очищает поле."""
    for field, value in request.model_dump(exclude_unset=True).items():
        setattr(user, field, value)
    await session.commit()

    logger.info("Profile updated", user_id=str(user.id))
    return _to_read(user)
