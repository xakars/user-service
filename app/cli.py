"""Команды обслуживания.

    uv run python -m app.cli create-platform-admin --email ops@example.com --full-name "Ops"

Пароль в аргументах не передаётся: команда печатает одноразовую ссылку, по которой
человек задаёт его сам.
"""

import argparse
import asyncio
from datetime import timedelta

from pydantic import EmailStr, TypeAdapter, ValidationError

from app.config import get_settings
from app.db.session import async_session_maker, engine
from app.models import StaffUser
from app.services.mail import staff_password_link
from app.services.staff_members import (
    StaffEmailTokenPurpose,
    create_staff_email_token,
    find_staff_by_email,
    normalize_email,
)

settings = get_settings()


async def create_platform_admin(email: str, full_name: str) -> str:
    async with async_session_maker() as session:
        staff = await find_staff_by_email(session, email)
        if staff is None:
            staff = StaffUser(email=normalize_email(email), full_name=full_name, is_platform_admin=True)
            session.add(staff)
            await session.flush()
        staff.is_platform_admin = True

        if staff.hashed_password is not None:
            await session.commit()
            return f"{staff.email} is now a platform admin (password already set)."

        token = await create_staff_email_token(
            session,
            staff,
            StaffEmailTokenPurpose.SET_PASSWORD,
            ttl=timedelta(hours=settings.STAFF_INVITATION_EXPIRE_HOURS),
        )
        await session.commit()
        hours = settings.STAFF_INVITATION_EXPIRE_HOURS
        return f"{staff.email} is a platform admin. Set a password within {hours} h:\n{staff_password_link(token)}"


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    admin = commands.add_parser("create-platform-admin", help="Создать администратора платформы или выдать права")
    admin.add_argument("--email", required=True)
    admin.add_argument("--full-name", required=True)
    args = parser.parse_args()

    try:
        email = TypeAdapter(EmailStr).validate_python(args.email)
    except ValidationError:
        parser.error(f"invalid email: {args.email}")

    async def run() -> str:
        try:
            return await create_platform_admin(email, args.full_name.strip())
        finally:
            await engine.dispose()

    print(asyncio.run(run()))


if __name__ == "__main__":
    main()
