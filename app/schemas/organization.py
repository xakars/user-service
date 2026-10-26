import uuid
from email.utils import parseaddr

from email_validator import EmailNotValidError, validate_email
from pydantic import BaseModel, Field, HttpUrl, field_validator


class OrganizationUpsert(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    site_url: HttpUrl = Field(description="Адрес витрины, на него ведут ссылки из писем")
    mail_from: str | None = Field(
        default=None,
        max_length=320,
        description='Отправитель писем, например "Tour Co <no-reply@tour.co>". Пусто — MAIL_FROM из конфига',
    )
    is_active: bool = True

    @field_validator("mail_from")
    @classmethod
    def validate_mail_from(cls, value: str | None) -> str | None:
        if value is None:
            return None
        _, address = parseaddr(value)
        try:
            validate_email(address, check_deliverability=False)
        except EmailNotValidError as e:
            raise ValueError(f"invalid sender address: {e}") from None
        return value


class OrganizationRead(BaseModel):
    id: uuid.UUID
    name: str
    site_url: str
    mail_from: str | None
    is_active: bool
