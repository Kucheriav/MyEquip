from pydantic import BaseModel
from typing import Optional


class ParameterBase(BaseModel):
    name: str
    param_type: str  # 'int', 'bool', 'str', 'float'


class ParameterCreate(ParameterBase):
    pass


class ParameterUpdate(BaseModel):
    name: Optional[str] = None
    param_type: Optional[str] = None


class ParameterResponse(ParameterBase):
    id: int

    class Config:
        from_attributes = True


class ParameterUsage(BaseModel):
    """How widely a global property is used (for safe deletion)."""

    parameter_id: int
    categories: int
    items: int