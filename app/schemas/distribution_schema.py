from pydantic import BaseModel
from datetime import date
from typing import List, Optional


class DistributionBase(BaseModel):
    item_id: int
    giver_id: int
    getter_id: int
    date: date
    expiration_date: Optional[date] = None
    status: str = 'issued'
    comment: Optional[str] = None


class DistributionCreate(DistributionBase):
    pass


class DistributionBatchLine(BaseModel):
    """One model of a multi-line issue, e.g. 5 carabiners and 2 tents."""

    category_id: int
    model: str
    quantity: int


class DistributionBatchCreate(BaseModel):
    """Issue several units by model in one atomic transaction."""

    club_id: int
    giver_id: int
    getter_id: int
    date: date
    expiration_date: Optional[date] = None
    comment: Optional[str] = None
    lines: List[DistributionBatchLine]


class DistributionUnitsCreate(BaseModel):
    """Issue an exact set of units (item ids) to one recipient.

    Used when the storekeeper must control which physical unit leaves the
    storage, e.g. a specific tent or a backpack of a given colour. Every
    unit still gets its own Distribution row and its own history.
    """

    item_ids: List[int]
    giver_id: int
    getter_id: int
    date: date
    expiration_date: Optional[date] = None
    comment: Optional[str] = None


class DistributionBatchReturn(BaseModel):
    """Accept several issues back at once (grouped row in the web UI)."""

    distribution_ids: List[int]
    accepter_id: Optional[int] = None
    accepting_date: Optional[date] = None
    comment: Optional[str] = None
    storage_id: Optional[int] = None


class DistributionUpdate(BaseModel):
    expiration_date: Optional[date] = None
    status: Optional[str] = None
    accepter_id: Optional[int] = None
    accepting_date: Optional[date] = None
    comment: Optional[str] = None


class DistributionResponse(DistributionBase):
    id: int
    accepter_id: Optional[int] = None
    accepting_date: Optional[date] = None

    class Config:
        from_attributes = True