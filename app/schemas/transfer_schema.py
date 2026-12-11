from pydantic import BaseModel
from datetime import date
from typing import List, Optional


class TransferBase(BaseModel):
    item_id: int
    from_storage_id: int
    to_storage_id: int
    date: date
    mover_id: Optional[int] = None
    receiver_id: Optional[int] = None
    comment: Optional[str] = None


class TransferCreate(TransferBase):
    pass


class TransferBatchLine(BaseModel):
    """How many units of one model move together."""

    category_id: int
    model: str
    quantity: int


class TransferBatchCreate(BaseModel):
    """Move several units of a model between two storages atomically."""

    club_id: int
    from_storage_id: int
    to_storage_id: int
    date: date
    mover_id: Optional[int] = None
    receiver_id: Optional[int] = None
    comment: Optional[str] = None
    lines: List[TransferBatchLine]


class TransferResponse(TransferBase):
    id: int

    class Config:
        from_attributes = True
