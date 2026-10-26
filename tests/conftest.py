import asyncio
import os
from dataclasses import dataclass
from pathlib import Path

import pytest
from sqlalchemy import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.config import get_settings

# Подменяем БД до импорта app.*: engine создаётся при импорте app.db.session.
# Можно задать TEST_DATABASE_URL явно, иначе берём DATABASE_URL с суффиксом _test.
_base_url = make_url(get_settings().DATABASE_URL)
TEST_DATABASE_URL = make_url(
    os.environ.get("TEST_DATABASE_URL")
    or _base_url.set(database=f"{_base_url.database}_test"),
)
if not TEST_DATABASE_URL.database.endswith("_test"):
    raise RuntimeError(f"Refusing to run tests against non-test database {TEST_DATABASE_URL.database!r}")

os.environ.setdefault("APP_ENV", "test")  # без echo SQL в выводе pytest
os.environ["INTERNAL_API_KEY"] = "test-internal-api-key"
os.environ["DATABASE_URL"] = TEST_DATABASE_URL.render_as_string(hide_password=False)
get_settings.cache_clear()

import httpx  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import text  # noqa: E402

from alembic import command  # noqa: E402
from app.db.session import async_session_maker, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Base  # noqa: E402
from tests.factories import DEFAULT_ORG_ID, DEFAULT_SITE_URL, create_organization  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


async def _recreate_database() -> None:
    admin_engine = create_async_engine(
        TEST_DATABASE_URL.set(database="postgres"),
        isolation_level="AUTOCOMMIT",
        poolclass=NullPool,
    )
    async with admin_engine.connect() as conn:
        await conn.execute(text(f'DROP DATABASE IF EXISTS "{TEST_DATABASE_URL.database}" WITH (FORCE)'))
        await conn.execute(text(f'CREATE DATABASE "{TEST_DATABASE_URL.database}"'))
    await admin_engine.dispose()


@pytest.fixture(scope="session")
def _test_database():
    asyncio.run(_recreate_database())
    # Config без ini-файла, чтобы alembic не перенастраивал логирование
    alembic_cfg = Config()
    alembic_cfg.set_main_option("script_location", str(ROOT / "alembic"))
    command.upgrade(alembic_cfg, "head")


@dataclass
class SentEmail:
    to: str
    subject: str
    text: str
    html: str | None
    mail_from: str | None


@pytest.fixture(autouse=True)
def outbox(monkeypatch) -> list[SentEmail]:
    """Перехватывает письма вместо SMTP. Автоматически во всех тестах."""
    sent: list[SentEmail] = []

    def fake_send_email(to, subject, text, html=None, mail_from=None):
        sent.append(SentEmail(to, subject, text, html, mail_from))

    monkeypatch.setattr("app.services.mail.send_email", fake_send_email)
    return sent


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def client(_test_database):
    async with async_session_maker() as session:
        await create_organization(
            session,
            organization_id=DEFAULT_ORG_ID,
            name="Default Tours",
            site_url=DEFAULT_SITE_URL,
        )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac

    tables = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
    async with engine.begin() as conn:
        await conn.execute(text(f"TRUNCATE {tables} CASCADE"))
    # asyncpg-соединения привязаны к event loop, а у каждого теста он свой
    await engine.dispose()


@pytest.fixture
async def db_session(client):
    async with async_session_maker() as session:
        yield session
