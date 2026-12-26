"""password change time, to end sessions opened before a reset

Revision ID: 0004_password_changed_at
Revises: 0003_media_assets
Create Date: 2026-12-22

Nullable column: existing users keep working. Downgrade only drops the column.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "0004_password_changed_at"
down_revision: Union[str, Sequence[str], None] = "0003_media_assets"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("users", sa.Column("pswd_changed_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "pswd_changed_at")
