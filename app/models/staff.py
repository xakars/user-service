"""Сотрудники организаций: вход в админку.

Отдельно от покупателей (users): сотрудник появляется только по приглашению,
email уникален глобально, а в организации он попадает через членство с ролью.
Так флаг или ошибка в users никогда не дают доступа к админке.
"""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class StaffRole(StrEnum):
    # Порядок прав: owner — всё в своей организации, manager — туры и брони.
    OWNER = "owner"
    MANAGER = "manager"


_ROLE_CHECK = f"role IN ({', '.join(repr(role.value) for role in StaffRole)})"


class StaffUser(Base):
    __tablename__ = "staff_users"

    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    # None, пока человек не задал пароль по ссылке из приглашения или CLI.
    hashed_password: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # Команда платформы: заходит в любую организацию без членства в ней.
    is_platform_admin: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # 2FA (TOTP), второй этап. Секрет хранится зашифрованным.
    totp_secret: Mapped[str | None] = mapped_column(String(255), nullable=True)
    totp_enabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class StaffMembership(Base):
    __tablename__ = "staff_memberships"
    __table_args__ = (
        UniqueConstraint("staff_user_id", "organization_id", name="uq_staff_memberships_staff_user_id_organization_id"),
        CheckConstraint(_ROLE_CHECK, name="ck_staff_memberships_role"),
    )

    staff_user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("staff_users.id", ondelete="CASCADE"), nullable=False,
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), index=True, nullable=False,
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("staff_users.id", ondelete="SET NULL"), nullable=True,
    )


class StaffInvitation(Base):
    """Приглашение по email. В БД — только SHA-256 токена, сам токен есть только в письме."""

    __tablename__ = "staff_invitations"
    __table_args__ = (
        CheckConstraint(_ROLE_CHECK, name="ck_staff_invitations_role"),
        # Одно действующее приглашение на email в организации; повторное заменяет старое.
        Index(
            "uq_staff_invitations_pending",
            "organization_id",
            "email",
            unique=True,
            postgresql_where=text("accepted_at IS NULL AND revoked_at IS NULL"),
        ),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False,
    )
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    invited_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("staff_users.id", ondelete="SET NULL"), nullable=True,
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class StaffRefreshToken(Base):
    """
    Как RefreshToken покупателя: id = jti, family_id — цепочка ротаций одного входа.
    organization_id — организация, выбранная в этой сессии: refresh без явного выбора
    выдаёт access-токен в неё же.
    """

    __tablename__ = "staff_refresh_tokens"

    staff_user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("staff_users.id", ondelete="CASCADE"), index=True, nullable=False,
    )
    family_id: Mapped[uuid.UUID] = mapped_column(index=True, nullable=False)
    organization_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="SET NULL"), nullable=True,
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class StaffEmailToken(Base):
    """Одноразовый токен из письма: задать или сбросить пароль. Хранится SHA-256."""

    __tablename__ = "staff_email_tokens"

    staff_user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("staff_users.id", ondelete="CASCADE"), index=True, nullable=False,
    )
    purpose: Mapped[str] = mapped_column(String(32), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
