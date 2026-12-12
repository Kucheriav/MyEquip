from datetime import datetime
from typing import Optional

from pydantic import BaseModel


class MediaAssetResponse(BaseModel):
    """A photo in the club library.

    The relative disk path is not exposed: images are streamed through an
    access-checked endpoint, exactly like item photos.
    """

    id: int
    club_id: int
    original_name: Optional[str] = None
    content_type: str
    size: int
    uploaded_by: Optional[int] = None
    created_at: datetime

    class Config:
        from_attributes = True
