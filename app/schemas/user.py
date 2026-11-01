import re
import uuid
from typing import Literal

from pydantic import BaseModel, EmailStr, Field, field_validator

# Языки витрины (front-safar-next/messages): на них есть письма в app/services/mail.py.
CustomerLocale = Literal["en", "ru", "ky"]

# E.164: "+", код страны и номер, всего до 15 цифр
_E164 = re.compile(r"^\+[1-9]\d{6,14}$")
_PHONE_SEPARATORS = re.compile(r"[\s\-().]")


class ProfileFields(BaseModel):
    """Поля профиля и их нормализация — общие для регистрации и PATCH /users/me."""

    first_name: str | None = Field(default=None, max_length=100)
    last_name: str | None = Field(default=None, max_length=100)
    phone: str | None = Field(
        default=None,
        description="В международном формате, например +7 999 123-45-67. Сохраняется как +79991234567",
    )
    locale: CustomerLocale | None = Field(default=None, description="Язык писем, например ru")

    @field_validator("first_name", "last_name")
    @classmethod
    def strip_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None

    @field_validator("phone")
    @classmethod
    def normalize_phone(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = _PHONE_SEPARATORS.sub("", value)
        if not value:
            return None
        if not _E164.fullmatch(value):
            raise ValueError("phone must be in international format, e.g. +79991234567")
        return value


class UserCreate(ProfileFields):
    organization_id: uuid.UUID
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class UserRead(BaseModel):
    id: uuid.UUID
    organization_id: uuid.UUID
    email: EmailStr
    is_verified: bool
    first_name: str | None = None
    last_name: str | None = None
    phone: str | None = None
    locale: str | None = None


class UserUpdate(ProfileFields):
    """
    Частичное обновление профиля: меняются только переданные поля, null очищает поле.
    Email и пароль здесь не меняются — для них нужны отдельные флоу с подтверждением.
    """
