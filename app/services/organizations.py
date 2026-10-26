import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Organization


async def get_active_organization(session: AsyncSession, organization_id: uuid.UUID) -> Organization | None:
    organization = await session.get(Organization, organization_id)
    if organization is None or not organization.is_active:
        return None
    return organization
