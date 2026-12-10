from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session
from typing import List

from app.database import get_db
from app.crud import ParameterCRUD
from app.schemas.parameter_schema import (
    ParameterCreate, ParameterUpdate, ParameterResponse, ParameterUsage,
)
from app.dependencies import require_auth
from app.models import (
    CategoryParameterAssociation, ItemParameterValue, Parameter, User,
)
from app.services import access_service

router = APIRouter(prefix="/api/parameters", tags=["parameters"], dependencies=[Depends(require_auth)])
parameter_crud = ParameterCRUD()


@router.post("/", response_model=ParameterResponse, status_code=201)
def create_parameter(
    parameter: ParameterCreate,
    current_user: User | None = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Create a new parameter (leaders only; parameters are global)"""
    access_service.ensure_leader_any(current_user)
    return parameter_crud.create(db, obj_in=parameter)


@router.get("/usage", response_model=List[ParameterUsage])
def get_parameter_usage(db: Session = Depends(get_db)):
    """Global usage counters: categories a property is linked to and
    items that already store its value.

    The counters are deliberately global (not limited to the caller's
    clubs): they drive a deletion decision, and hidden usage in another
    club must still block removing the property.
    """
    category_counts = dict(
        db.query(
            CategoryParameterAssociation.c.parameter_id, func.count(),
        ).group_by(CategoryParameterAssociation.c.parameter_id).all()
    )
    item_counts = dict(
        db.query(
            ItemParameterValue.parameter_id, func.count(),
        ).group_by(ItemParameterValue.parameter_id).all()
    )
    return [
        {
            "parameter_id": parameter_id,
            "categories": category_counts.get(parameter_id, 0),
            "items": item_counts.get(parameter_id, 0),
        }
        for (parameter_id,) in db.query(Parameter.id).all()
    ]


@router.get("/{parameter_id}", response_model=ParameterResponse)
def get_parameter(parameter_id: int, db: Session = Depends(get_db)):
    """Get parameter by ID"""
    parameter = parameter_crud.get(db, parameter_id)
    if not parameter:
        raise HTTPException(status_code=404, detail="Parameter not found")
    return parameter


@router.get("/", response_model=List[ParameterResponse])
def get_all_parameters(skip: int = 0, limit: int = 100, db: Session = Depends(get_db)):
    """Get all parameters"""
    return parameter_crud.get_all(db, skip=skip, limit=limit)


@router.put("/{parameter_id}", response_model=ParameterResponse)
def update_parameter(
    parameter_id: int,
    parameter_update: ParameterUpdate,
    current_user: User | None = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Update parameter (leaders only)"""
    access_service.ensure_leader_any(current_user)
    db_parameter = parameter_crud.get(db, parameter_id)
    if not db_parameter:
        raise HTTPException(status_code=404, detail="Parameter not found")
    return parameter_crud.update(db, db_obj=db_parameter, obj_in=parameter_update)


@router.delete("/{parameter_id}", status_code=204)
def delete_parameter(
    parameter_id: int,
    current_user: User | None = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Delete an unused parameter (leaders only).

    Deleting a parameter cascades to its category links and to the values
    stored on items, so it is only allowed when nothing uses it: that
    turns an accidental deletion from data loss into a no-op.
    """
    access_service.ensure_leader_any(current_user)
    if parameter_crud.get(db, parameter_id) is None:
        raise HTTPException(status_code=404, detail="Parameter not found")

    item_count = db.query(ItemParameterValue).filter(
        ItemParameterValue.parameter_id == parameter_id).count()
    if item_count:
        raise HTTPException(
            status_code=400,
            detail="Parameter is used by items and cannot be deleted")
    link_count = db.query(func.count()).select_from(
        CategoryParameterAssociation).filter(
        CategoryParameterAssociation.c.parameter_id == parameter_id).scalar()
    if link_count:
        raise HTTPException(
            status_code=400,
            detail="Parameter is still attached to categories")

    parameter_crud.delete(db, parameter_id)
    return None
