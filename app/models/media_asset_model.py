from datetime import datetime

from sqlalchemy import Column, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import relationship

from app.database import Base


class MediaAsset(Base):
    """A photo shared by the club's equipment.

    The file lives under ``DATA_DIR/uploads/assets/<club_id>/``. Items and
    categories reference the asset instead of owning the file, so the same
    picture can be the standard photo of a category and appear on many
    items without duplicating it on disk.

    ``item_photos.file_path`` is still filled for every item photo, so a
    database created before this table keeps working with older code.
    """

    __tablename__ = "media_assets"

    id = Column(Integer, primary_key=True, index=True)
    club_id = Column(
        Integer,
        ForeignKey("clubs.id", name="fk_media_assets_club"),
        nullable=False,
        index=True,
    )
    file_path = Column(String(255), nullable=False)
    original_name = Column(String(255), nullable=True)
    content_type = Column(String(100), nullable=False)
    size = Column(Integer, nullable=False)
    uploaded_by = Column(
        Integer,
        ForeignKey(
            "users.id",
            name="fk_media_assets_uploaded_by",
            ondelete="SET NULL",
        ),
        nullable=True,
    )
    created_at = Column(DateTime, default=datetime.now, nullable=False)

    club = relationship("Club")
    uploader = relationship("User")
    item_photos = relationship("ItemPhoto", back_populates="asset")
