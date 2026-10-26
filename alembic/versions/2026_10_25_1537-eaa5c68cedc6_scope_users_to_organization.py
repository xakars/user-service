"""scope users to organization

Revision ID: eaa5c68cedc6
Revises: c681c566402a
Create Date: 2026-10-25 15:37:13.165537

"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'eaa5c68cedc6'
down_revision: str | Sequence[str] | None = 'c681c566402a'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


FK_NAME = "fk_users_organization_id_organizations"


def upgrade() -> None:
    """Upgrade schema."""
    # Существующим пользователям не из чего взять организацию: NOT NULL упадёт.
    # Падаем раньше и с понятным сообщением.
    has_users = op.get_bind().execute(sa.text("SELECT EXISTS (SELECT 1 FROM users)")).scalar()
    if has_users:
        raise RuntimeError(
            "Table 'users' is not empty: existing users have no organization_id. "
            "Delete them or assign an organization manually before running this migration.",
        )

    op.add_column('users', sa.Column('organization_id', sa.Uuid(), nullable=False))
    op.drop_index(op.f('ix_users_email'), table_name='users')
    op.create_unique_constraint('uq_users_organization_id_email', 'users', ['organization_id', 'email'])
    op.create_foreign_key(FK_NAME, 'users', 'organizations', ['organization_id'], ['id'], ondelete='RESTRICT')


def downgrade() -> None:
    """Downgrade schema."""
    # Упадёт, если один email уже зарегистрирован в нескольких организациях
    op.drop_constraint(FK_NAME, 'users', type_='foreignkey')
    op.drop_constraint('uq_users_organization_id_email', 'users', type_='unique')
    op.create_index(op.f('ix_users_email'), 'users', ['email'], unique=True)
    op.drop_column('users', 'organization_id')
