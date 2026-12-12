from pydantic import BaseModel
from typing import Optional, List


class CategoryBase(BaseModel):
    title: str
    club_id: int
    parent_id: Optional[int] = None
    standard_asset_id: Optional[int] = None


class CategoryCreate(CategoryBase):
    pass


class CategoryUpdate(BaseModel):
    title: Optional[str] = None
    parent_id: Optional[int] = None
    # Explicit null clears the category's own standard photo; a missing
    # field keeps the current one.
    standard_asset_id: Optional[int] = None


class CategoryResponse(CategoryBase):
    id: int

    class Config:
        from_attributes = True