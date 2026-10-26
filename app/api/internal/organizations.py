import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db_session
from app.dependencies.internal import require_internal_api_key
from app.models import Organization
from app.schemas import OrganizationRead, OrganizationUpsert
from app.utils.logger import get_logger

organizations_router = APIRouter(
    prefix="/internal/organizations",
    tags=["Internal: organizations"],
    dependencies=[Depends(require_internal_api_key)],
)
logger = get_logger(__name__)


def _to_read(organization: Organization) -> OrganizationRead:
    return OrganizationRead(
        id=organization.id,
        name=organization.name,
        site_url=organization.site_url,
        mail_from=organization.mail_from,
        is_active=organization.is_active,
    )


@organizations_router.put("/{organization_id}", response_model=OrganizationRead)
async def upsert_organization(
    organization_id: uuid.UUID,
    request: OrganizationUpsert,
    session: AsyncSession = Depends(get_db_session),
):
    """
    Создаёт или обновляет организацию с id из safar-tour. Идемпотентно:
    повторный вызов с теми же данными ничего не меняет, его безопасно ретраить.
    Удаления нет — организацию выключают через is_active=false.
    """
    values = {
        "name": request.name,
        "site_url": str(request.site_url).rstrip("/"),
        "mail_from": request.mail_from,
        "is_active": request.is_active,
    }
    statement = (
        insert(Organization)
        .values(id=organization_id, **values)
        .on_conflict_do_update(
            index_elements=[Organization.id],
            set_={**values, "updated_at": func.now()},
        )
        .returning(Organization)
    )
    organization = await session.scalar(
        statement,
        execution_options={"populate_existing": True},
    )
    await session.commit()

    logger.info("Organization upserted", organization_id=str(organization_id))
    return _to_read(organization)


@organizations_router.get("/{organization_id}", response_model=OrganizationRead)
async def get_organization(
    organization_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session),
):
    organization = await session.get(Organization, organization_id)
    if organization is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found")
    return _to_read(organization)
