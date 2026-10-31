import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Organization, StaffMembership, StaffRole, StaffUser
from app.utils.jwt import get_password_hash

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


STAFF_PASSWORD = "staff-password-123"


async def create_staff(
    session: AsyncSession,
    *,
    email: str = "owner@example.com",
    full_name: str = "Owner",
    password: str | None = STAFF_PASSWORD,
    is_platform_admin: bool = False,
    is_active: bool = True,
    memberships: dict[uuid.UUID, StaffRole] | None = None,
) -> StaffUser:
    staff = StaffUser(
        email=email,
        full_name=full_name,
        hashed_password=get_password_hash(password) if password else None,
        is_platform_admin=is_platform_admin,
        is_active=is_active,
    )
    session.add(staff)
    await session.flush()
    for organization_id, role in (memberships or {}).items():
        session.add(StaffMembership(staff_user_id=staff.id, organization_id=organization_id, role=role.value))
    await session.commit()
    return staff
