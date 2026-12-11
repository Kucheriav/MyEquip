"""add item model

Revision ID: 0002_item_model
Revises: 0001_initial
Create Date: 2026-12-11

The model is a grouping label for identical units. Existing rows are
backfilled from their name, so every old item stays visible as its own
group until the user edits it.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "0002_item_model"
down_revision: Union[str, Sequence[str], None] = "0001_initial"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add items.model and backfill it from the current name."""
    op.add_column(
        "items", sa.Column("model", sa.String(length=100), nullable=True))
    op.execute("UPDATE items SET model = name WHERE model IS NULL")
    op.create_index(
        "ix_items_club_model", "items", ["club_id", "model"], unique=False)


def downgrade() -> None:
    """Drop the grouping label; item names and history are untouched."""
    op.drop_index("ix_items_club_model", table_name="items")
    op.drop_column("items", "model")
