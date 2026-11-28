from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.internal.organizations import organizations_router
from app.api.v1.auth import auth_router
from app.api.v1.staff import staff_organization_router, staff_router
from app.api.v1.users import users_router
from app.config import get_settings
from app.db.session import (
    check_db_connection,
    engine,
    get_db_session,
    shutdown_db,
)
from app.middleware import RequestContextMiddleware
from app.utils.logger import get_logger
from app.utils.tracing import setup_tracing, shutdown_tracing

logger = get_logger(__name__)
settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Initializing database connection...")
    is_connected = await check_db_connection()
    if not is_connected:
        logger.error("Failed to connect to the database on startup.")
        raise RuntimeError("Database connection standard check failed.")

    logger.info("Database connection established successfully.")

    yield

    logger.info("Closing database connections...")
    await shutdown_db()
    shutdown_tracing()


app = FastAPI(title="User api service", lifespan=lifespan)
app.add_middleware(RequestContextMiddleware)
setup_tracing(app, engine)
app.include_router(auth_router)
app.include_router(users_router)
app.include_router(staff_router)
app.include_router(staff_organization_router)
app.include_router(organizations_router)


@app.get("/health")
async def health_check(session: AsyncSession = Depends(get_db_session)):
    return {"status": "ok"}
