from pydantic import BaseModel
from typing import List, Optional


class ItemBase(BaseModel):
    name: str
    model: Optional[str] = None
    category_id: int
    storage_id: int
    status: str = 'available'
    serial_number: Optional[str] = None


class ItemCreate(ItemBase):
    """club_id is derived from the category/storage (they must match)."""
    pass


class ItemUpdate(BaseModel):
    """The owning club can never be changed, and neither can the storage:
    equipment moves between storages only through a Transfer record, so the
    movement history stays complete."""
    name: Optional[str] = None
    model: Optional[str] = None
    category_id: Optional[int] = None
    status: Optional[str] = None
    serial_number: Optional[str] = None


class ItemResponse(ItemBase):
    id: int
    club_id: int

    class Config:
        from_attributes = True


class ItemBatchCreate(BaseModel):
    """Several identical units created in one transaction."""

    items: List[ItemCreate]


class ItemDuplicateRequest(BaseModel):
    """How many copies of one item to create at once."""

    quantity: int = 1


class ItemGroup(BaseModel):
    """One row of the grouped equipment list."""

    club_id: int
    category_id: int
    model: str
    total: int
    available: int
    issued: int
    maintenance: int
    lost: int
    sample_item_id: int
