from datetime import timedelta

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, EmailStr

from app.config import get_settings
from app.dependencies.auth import TokenPair
from app.utils.jwt import create_access_token, create_refresh_token


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class RefreshRequest(BaseModel):
    refresh_token: str


class UserCreate(BaseModel):
    email: EmailStr
    password: str
    role: str = "user"


auth_router = APIRouter(prefix="/auth", tags=["Authentication"])
settings = get_settings()


@auth_router.post("/login", response_model=TokenPair)
async def login(request: LoginRequest):
    """
    Аутентификация пользователя и выдача токенов
    В production здесь должна быть проверка в БД
    """
    # Пример проверки (в реальности — запрос к БД)
    # user = await db.get_user_by_email(request.email)
    # if not user or not verify_password(request.password, user.password_hash):
    #     raise HTTPException(status_code=401, detail="Invalid credentials")
    # Для демо — принимаем любой пароль длиннее 6 символов
    if len(request.password) < 6:
        raise HTTPException(status_code=401, detail="Invalid credentials")
    # Создаём токены
    user_data = {
        "sub": f"user_{request.email.split('@')[0]}",
        "email": request.email,
        "role": "user",
        "permissions": ["read", "write"],
    }
    access_token = create_access_token(
        data=user_data,
        expires_delta=timedelta(minutes=settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES),
    )
    refresh_token = create_refresh_token(
        data=user_data,
        expires_delta=timedelta(days=settings.JWT_REFRESH_TOKEN_EXPIRE_DAYS),
    )
    return TokenPair(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in=settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES * 60,
    )
