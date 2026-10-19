from fastapi import APIRouter
from pydantic import BaseModel, EmailStr

from app.config import get_settings
from app.dependencies.auth import TokenPair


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
