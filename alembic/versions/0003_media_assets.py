"""shared photo library and category standard photos

Revision ID: 0003_media_assets
Revises: 0002_item_model
Create Date: 2026-12-12

Existing item photos become rows of the new ``media_assets`` library. Files
stay exactly where they are and ``item_photos.file_path`` keeps pointing at
them, so older code still serves the images after a code rollback. The new
columns only add references; downgrade drops them and the library table but
never deletes an item photo or its file.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "0003_media_assets"
down_revision: Union[str, Sequence[str], None] = "0002_item_model"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "media_assets",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("club_id", sa.Integer(), nullable=False),
        sa.Column("file_path", sa.String(length=255), nullable=False),
        sa.Column("original_name", sa.String(length=255), nullable=True),
        sa.Column("content_type", sa.String(length=100), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("uploaded_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["club_id"], ["clubs.id"], name="fk_media_assets_club"),
        sa.ForeignKeyConstraint(
            ["uploaded_by"], ["users.id"],
            name="fk_media_assets_uploaded_by", ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_media_assets_id"), "media_assets", ["id"], unique=False)
    op.create_index(
        op.f("ix_media_assets_club_id"), "media_assets", ["club_id"],
        unique=False)

    op.add_column(
        "categories",
        sa.Column("standard_asset_id", sa.Integer(), nullable=True),
    )
    op.create_foreign_key(
        "fk_categories_standard_asset", "categories", "media_assets",
        ["standard_asset_id"], ["id"], ondelete="SET NULL")
    op.create_index(
        op.f("ix_categories_standard_asset_id"), "categories",
        ["standard_asset_id"], unique=False)

    op.add_column(
        "item_photos",
        sa.Column("asset_id", sa.Integer(), nullable=True),
    )
    op.create_foreign_key(
        "fk_item_photos_asset", "item_photos", "media_assets",
        ["asset_id"], ["id"], ondelete="SET NULL")
    op.create_index(
        op.f("ix_item_photos_asset_id"), "item_photos", ["asset_id"],
        unique=False)

    # Every existing photo becomes a library asset of the item's club.
    op.execute(
        """
        INSERT INTO media_assets
            (club_id, file_path, original_name, content_type, size,
             uploaded_by, created_at)
        SELECT i.club_id, p.file_path, p.original_name, p.content_type,
               p.size, p.uploaded_by, p.created_at
        FROM item_photos p
        JOIN items i ON i.id = p.item_id
        ORDER BY p.id
        """
    )
    op.execute(
        """
        UPDATE item_photos p
        JOIN media_assets a ON a.file_path = p.file_path
        SET p.asset_id = a.id
        WHERE p.asset_id IS NULL
        """
    )


def downgrade() -> None:
    op.drop_constraint("fk_item_photos_asset", "item_photos", type_="foreignkey")
    op.drop_index(op.f("ix_item_photos_asset_id"), table_name="item_photos")
    op.drop_column("item_photos", "asset_id")

    op.drop_constraint(
        "fk_categories_standard_asset", "categories", type_="foreignkey")
    op.drop_index(
        op.f("ix_categories_standard_asset_id"), table_name="categories")
    op.drop_column("categories", "standard_asset_id")

    # Dropping the table removes its own foreign keys and indexes.
    op.drop_table("media_assets")
