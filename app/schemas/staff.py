import uuid
from datetime import datetime

from pydantic import BaseModel, EmailStr, Field

from app.models import StaffRole

# У сотрудника доступ к деньгам и данным покупателей: пароль длиннее, чем у покупателя.
STAFF_PASSWORD_MIN_LENGTH = 10
STAFF_PASSWORD_MAX_LENGTH = 128


class StaffLoginRequest(BaseModel):
    email: EmailStr
    password: str
    # Сразу войти в эту организацию. Без неё — в единственную, если она одна.
    organization_id: uuid.UUID | None = None


class StaffRefreshRequest(BaseModel):
    refresh_token: str
    # Переключить организацию. Без неё — та же, что была в сессии.
    organization_id: uuid.UUID | None = None


class StaffLogoutRequest(BaseModel):
    refresh_token: str


class StaffTokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "Bearer"
    expires_in: int
    # Организация и роль, на которые выписан access-токен. None — организация не выбрана:
    # токен годится только для /staff/me, safar-tour его не примет.
    organization_id: uuid.UUID | None
    role: StaffRole | None


class StaffMembershipRead(BaseModel):
    organization_id: uuid.UUID
    organization_name: str
    role: StaffRole


class StaffSession(StaffTokenPair):
    is_platform_admin: bool
    memberships: list[StaffMembershipRead]


class StaffMe(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str
    is_platform_admin: bool
    memberships: list[StaffMembershipRead]


class StaffPasswordForgotRequest(BaseModel):
    email: EmailStr


class StaffPasswordResetRequest(BaseModel):
    token: str
    password: str = Field(min_length=STAFF_PASSWORD_MIN_LENGTH, max_length=STAFF_PASSWORD_MAX_LENGTH)


class StaffInvitationCreate(BaseModel):
    email: EmailStr
    role: StaffRole


class StaffInvitationRead(BaseModel):
    id: uuid.UUID
    email: str
    role: StaffRole
    expires_at: datetime
    created_at: datetime


class StaffInvitationPreview(BaseModel):
    """Что видит человек, открывший ссылку из письма, до принятия."""

    organization_name: str
    email: str
    role: StaffRole
    expires_at: datetime
    # True — аккаунт с паролем уже есть: имя и пароль не нужны, приглашение просто добавит организацию.
    account_exists: bool


class StaffInvitationAccept(BaseModel):
    token: str
    full_name: str | None = Field(default=None, min_length=1, max_length=200)
    password: str | None = Field(
        default=None, min_length=STAFF_PASSWORD_MIN_LENGTH, max_length=STAFF_PASSWORD_MAX_LENGTH,
    )


class StaffMemberRead(BaseModel):
    staff_user_id: uuid.UUID
    email: str
    full_name: str
    role: StaffRole
    created_at: datetime


class StaffMemberUpdate(BaseModel):
    role: StaffRole
