"""add staff

Revision ID: b7d2e94a1c30
Revises: f640850f28a2
Create Date: 2026-10-31 13:00:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'b7d2e94a1c30'
down_revision: str | Sequence[str] | None = 'f640850f28a2'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ROLE_CHECK = "role IN ('owner', 'manager')"


def _base_columns() -> list[sa.Column]:
    return [
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    ]


def upgrade() -> None:
    """Сотрудники организаций: аккаунты, членство с ролью, приглашения, сессии."""
    op.create_table(
        'staff_users',
        sa.Column('email', sa.String(length=320), nullable=False),
        sa.Column('full_name', sa.String(length=200), nullable=False),
        sa.Column('hashed_password', sa.String(length=1024), nullable=True),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('is_platform_admin', sa.Boolean(), nullable=False),
        sa.Column('totp_secret', sa.String(length=255), nullable=True),
        sa.Column('totp_enabled_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_login_at', sa.DateTime(timezone=True), nullable=True),
        *_base_columns(),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('email'),
    )
    op.create_table(
        'staff_memberships',
        sa.Column('staff_user_id', sa.Uuid(), nullable=False),
        sa.Column('organization_id', sa.Uuid(), nullable=False),
        sa.Column('role', sa.String(length=16), nullable=False),
        sa.Column('created_by_id', sa.Uuid(), nullable=True),
        *_base_columns(),
        sa.CheckConstraint(_ROLE_CHECK, name='ck_staff_memberships_role'),
        sa.ForeignKeyConstraint(['created_by_id'], ['staff_users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['staff_user_id'], ['staff_users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint(
            'staff_user_id', 'organization_id', name='uq_staff_memberships_staff_user_id_organization_id',
        ),
    )
    op.create_index(
        op.f('ix_staff_memberships_organization_id'), 'staff_memberships', ['organization_id'], unique=False,
    )
    op.create_table(
        'staff_invitations',
        sa.Column('organization_id', sa.Uuid(), nullable=False),
        sa.Column('email', sa.String(length=320), nullable=False),
        sa.Column('role', sa.String(length=16), nullable=False),
        sa.Column('token_hash', sa.String(length=64), nullable=False),
        sa.Column('invited_by_id', sa.Uuid(), nullable=True),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('accepted_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
        *_base_columns(),
        sa.CheckConstraint(_ROLE_CHECK, name='ck_staff_invitations_role'),
        sa.ForeignKeyConstraint(['invited_by_id'], ['staff_users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('token_hash'),
    )
    op.create_index(
        'uq_staff_invitations_pending',
        'staff_invitations',
        ['organization_id', 'email'],
        unique=True,
        postgresql_where=sa.text('accepted_at IS NULL AND revoked_at IS NULL'),
    )
    op.create_table(
        'staff_refresh_tokens',
        sa.Column('staff_user_id', sa.Uuid(), nullable=False),
        sa.Column('family_id', sa.Uuid(), nullable=False),
        sa.Column('organization_id', sa.Uuid(), nullable=True),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
        *_base_columns(),
        sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['staff_user_id'], ['staff_users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        op.f('ix_staff_refresh_tokens_family_id'), 'staff_refresh_tokens', ['family_id'], unique=False,
    )
    op.create_index(
        op.f('ix_staff_refresh_tokens_staff_user_id'), 'staff_refresh_tokens', ['staff_user_id'], unique=False,
    )
    op.create_table(
        'staff_email_tokens',
        sa.Column('staff_user_id', sa.Uuid(), nullable=False),
        sa.Column('purpose', sa.String(length=32), nullable=False),
        sa.Column('token_hash', sa.String(length=64), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('used_at', sa.DateTime(timezone=True), nullable=True),
        *_base_columns(),
        sa.ForeignKeyConstraint(['staff_user_id'], ['staff_users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('token_hash'),
    )
    op.create_index(
        op.f('ix_staff_email_tokens_staff_user_id'), 'staff_email_tokens', ['staff_user_id'], unique=False,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f('ix_staff_email_tokens_staff_user_id'), table_name='staff_email_tokens')
    op.drop_table('staff_email_tokens')
    op.drop_index(op.f('ix_staff_refresh_tokens_staff_user_id'), table_name='staff_refresh_tokens')
    op.drop_index(op.f('ix_staff_refresh_tokens_family_id'), table_name='staff_refresh_tokens')
    op.drop_table('staff_refresh_tokens')
    op.drop_index('uq_staff_invitations_pending', table_name='staff_invitations')
    op.drop_table('staff_invitations')
    op.drop_index(op.f('ix_staff_memberships_organization_id'), table_name='staff_memberships')
    op.drop_table('staff_memberships')
    op.drop_table('staff_users')
