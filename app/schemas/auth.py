import uuid

from pydantic import BaseModel, EmailStr


class LoginRequest(BaseModel):
    organization_id: uuid.UUID
    email: EmailStr
    password: str


class RefreshRequest(BaseModel):
    refresh_token: str


class VerifyEmailRequest(BaseModel):
    token: str


class ResendVerificationRequest(BaseModel):
    organization_id: uuid.UUID
    email: EmailStr


class TokenData(BaseModel):
    user_id: str
    organization_id: str
    email: str | None = None
    email_verified: bool = False
    role: str = "user"
    permissions: list = []


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "Bearer"
    expires_in: int
