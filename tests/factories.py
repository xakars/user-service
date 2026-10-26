import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Organization

# Организация, которую фикстура client создаёт перед каждым тестом
DEFAULT_ORG_ID = uuid.UUID("0192f3a0-0000-7000-8000-00000000d001")
DEFAULT_SITE_URL = "https://default-tours.example.com"


async def create_organization(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID | None = None,
    name: str = "Other Tours",
    site_url: str = "https://other-tours.example.com",
    mail_from: str | None = None,
    is_active: bool = True,
) -> Organization:
    organization = Organization(
        id=organization_id or uuid.uuid4(),
        name=name,
        site_url=site_url,
        mail_from=mail_from,
        is_active=is_active,
    )
    session.add(organization)
    await session.commit()
    return organization
