import re

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import case, func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from typing import List, Optional

from app.database import get_db
from app.crud import ItemCRUD, CategoryCRUD, StorageCRUD
from app.schemas.item_schema import (
    ItemBatchCreate, ItemCreate, ItemDuplicateRequest, ItemGroup, ItemResponse,
    ItemUpdate,
)
from app.dependencies import require_auth
from app.models import (
    Breakdown, Distribution, Item, ItemParameterValue, ItemPhoto, MediaAsset,
    Transfer, User,
)
from app.services import access_service, media_service, photo_service

router = APIRouter(prefix="/api/items", tags=["items"], dependencies=[Depends(require_auth)])
item_crud = ItemCRUD()
category_crud = CategoryCRUD()
storage_crud = StorageCRUD()

# One batch should stay a deliberate action, not an accidental 10k rows.
MAX_BATCH_ITEMS = 100
MAX_NAME_LENGTH = 100


def _resolve_item_club(db: Session, category_id: int, storage_id: int) -> int:
    """An item's club is defined by its category and storage, which must
    belong to the same club."""
    category = category_crud.get(db, category_id)
    if not category:
        raise HTTPException(status_code=404, detail="Category not found")
    storage = storage_crud.get(db, storage_id)
    if not storage:
        raise HTTPException(status_code=404, detail="Storage not found")
    if category.club_id != storage.club_id:
        raise HTTPException(
            status_code=400,
            detail="Category and storage belong to different clubs",
        )
    return category.club_id


def _get_visible_item(db: Session, current_user: User | None, item_id: int) -> Item:
    item = item_crud.get(db, item_id)
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")
    access_service.ensure_staff(db, current_user, item.club_id)
    return item


def _clean_item_data(item: ItemCreate) -> dict:
    """Trim and validate one unit's fields; a missing model means the name."""
    data = item.model_dump()
    data["name"] = (data.get("name") or "").strip()
    if not data["name"]:
        raise HTTPException(status_code=400, detail="Item name is required")
    if len(data["name"]) > MAX_NAME_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=f"Item name is too long (max {MAX_NAME_LENGTH})")

    data["model"] = (data.get("model") or data["name"]).strip()
    if len(data["model"]) > MAX_NAME_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=f"Item model is too long (max {MAX_NAME_LENGTH})")

    data["serial_number"] = (data.get("serial_number") or "").strip() or None
    return data


_NUMBERED_NAME = re.compile(r"^(?P<prefix>.*?№\s*)(?P<number>\d+)$")


def _next_copy_names(db: Session, source: Item, quantity: int) -> list[str]:
    """Names for the copies.

    If the units of this model are numbered («Палатка №1», «№2»), the
    copies continue the series; otherwise they get a «(копия)» suffix.
    The model itself is kept, so the copies stay in the same group row.
    """
    group_name = func.coalesce(Item.model, Item.name)
    existing_names = [
        row[0] for row in db.query(Item.name).filter(
            Item.club_id == source.club_id,
            group_name == (source.model or source.name),
        ).all()
    ]

    numbers = []
    for name in existing_names:
        match = _NUMBERED_NAME.match(name)
        if match:
            numbers.append(int(match.group("number")))

    source_match = _NUMBERED_NAME.match(source.name)
    if source_match:
        prefix = source_match.group("prefix")
        start = (max(numbers) if numbers else 0) + 1
        names = []
        for index in range(quantity):
            number = str(start + index)
            safe_prefix = prefix[:MAX_NAME_LENGTH - len(number)]
            names.append(f"{safe_prefix}{number}")
        return names

    taken = set(existing_names)
    names = []
    index = 1
    while len(names) < quantity:
        suffix = " (копия)" if index == 1 else f" (копия {index})"
        candidate = (source.name + suffix)[:MAX_NAME_LENGTH].rstrip()
        if candidate not in taken:
            names.append(candidate)
            taken.add(candidate)
        index += 1
    return names


def _visible_items_query(
    db: Session,
    current_user: User | None,
    *,
    storage_id: Optional[int] = None,
    club_id: Optional[int] = None,
    category_id: Optional[int] = None,
    status: Optional[str] = None,
    model: Optional[str] = None,
    q: Optional[str] = None,
):
    """Items of the user's staff clubs, narrowed by the list filters."""
    query = db.query(Item)

    if not access_service.auth_disabled():
        club_ids = access_service.staff_club_ids(db, current_user)
        if club_id is not None:
            if club_id not in club_ids:
                raise HTTPException(
                    status_code=403, detail="Access denied: club is not yours")
            club_ids = {club_id}
        if not club_ids:
            return None
        query = query.filter(Item.club_id.in_(club_ids))

    if storage_id:
        query = query.filter(Item.storage_id == storage_id)
    if club_id:
        query = query.filter(Item.club_id == club_id)
    if category_id:
        query = query.filter(Item.category_id == category_id)
    if status:
        query = query.filter(Item.status == status)
    if model:
        query = query.filter(func.coalesce(Item.model, Item.name) == model)
    if q and q.strip():
        pattern = f"%{q.strip()}%"
        query = query.filter(
            or_(
                Item.name.ilike(pattern),
                Item.serial_number.ilike(pattern),
                Item.model.ilike(pattern),
            )
        )
    return query


@router.post("/", response_model=ItemResponse, status_code=201)
def create_item(
    item: ItemCreate,
    current_user: User | None = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Create a new item (staff of the club; the club is fixed forever)."""
    club_id = _resolve_item_club(db, item.category_id, item.storage_id)
    access_service.ensure_staff(db, current_user, club_id)

    db_item = Item(club_id=club_id, **_clean_item_data(item))
    db.add(db_item)
    db.flush()
    # A new unit starts with the standard photo of its category (its own or
    # inherited from the nearest parent). Older items keep their photos.
    media_service.attach_standard_photos(
        db, [db_item], getattr(current_user, "id", None))
    db.commit()
    db.refresh(db_item)
    return db_item


@router.post("/batch", response_model=List[ItemResponse], status_code=201)
def create_items_batch(
    batch: ItemBatchCreate,
    current_user: User | None = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Create several identical units in one transaction.

    The web form uses this for a batch of carabiners: either every unit is
    created or nothing is. Access is checked for every item's club before
    the first row is added.
    """
    if not batch.items:
        raise HTTPException(status_code=400, detail="Batch must not be empty")
    if len(batch.items) > MAX_BATCH_ITEMS:
        raise HTTPException(
            status_code=400,
            detail=f"Too many items in one batch (max {MAX_BATCH_ITEMS})")

    prepared: list[Item] = []
    for item in batch.items:
        data = _clean_item_data(item)
        club_id = _resolve_item_club(db, data["category_id"], data["storage_id"])
        access_service.ensure_staff(db, current_user, club_id)
        prepared.append(Item(club_id=club_id, **data))

    serials = [item.serial_number for item in prepared if item.serial_number]
    if len(serials) != len(set(serials)):
        raise HTTPException(
            status_code=400, detail="Duplicate serial numbers in the batch")
    if serials:
        existing = db.query(Item.serial_number).filter(
            Item.serial_number.in_(serials)).first()
        if existing is not None:
            raise HTTPException(
                status_code=400,
                detail=f"Serial number already in use: {existing[0]}")

    db.add_all(prepared)
    try:
        db.flush()
        media_service.attach_standard_photos(
            db, prepared, getattr(current_user, "id", None))
        db.commit()
    except IntegrityError:
        # Covers a race with another request that took the same serial
        # between our check and the commit.
        db.rollback()
        raise HTTPException(
            status_code=400, detail="Serial number already in use")
    for db_item in prepared:
        db.refresh(db_item)
    return prepared


@router.post("/{item_id}/duplicate", response_model=List[ItemResponse], status_code=201)
def duplicate_item(
    item_id: int,
    payload: ItemDuplicateRequest,
    current_user: User | None = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Create identical copies of an item (staff of the club).

    Properties and photos are copied, the serial number is cleared (it is
    unique) and the copy is always available: it has no issue history of
    its own.
    """
    source = _get_visible_item(db, current_user, item_id)
    access_service.ensure_staff(db, current_user, source.club_id)
    if payload.quantity < 1 or payload.quantity > MAX_BATCH_ITEMS:
        raise HTTPException(
            status_code=400,
            detail=f"Quantity must be between 1 and {MAX_BATCH_ITEMS}",
        )

    names = _next_copy_names(db, source, payload.quantity)
    parameter_values = (
        db.query(ItemParameterValue)
        .filter(ItemParameterValue.item_id == source.id)
        .all()
    )

    source_photos = (
        db.query(ItemPhoto)
        .filter(ItemPhoto.item_id == source.id)
        .order_by(ItemPhoto.id)
        .all()
    )

    created: list[Item] = []
    photos: list[MediaAsset] = []
    written_paths: list[str] = []
    try:
        seen_assets: set[int] = set()
        for photo in source_photos:
            if photo.asset_id is not None:
                # A library photo is shared: every copy just references it.
                asset = (
                    db.query(MediaAsset)
                    .filter(MediaAsset.id == photo.asset_id)
                    .first()
                )
                if asset is not None and asset.id not in seen_assets:
                    seen_assets.add(asset.id)
                    photos.append(asset)
                continue

            # A legacy photo has no library row yet. Copy the file once so
            # the copies do not depend on the source unit staying alive.
            try:
                data = photo_service.photo_path(photo.file_path).read_bytes()
            except OSError:
                continue
            detected = photo_service.detect_image(data)
            if detected is None:
                continue
            extension, content_type = detected
            asset = media_service.create_asset(
                db,
                source.club_id,
                data,
                extension,
                content_type,
                photo.original_name,
                getattr(current_user, "id", None),
            )
            written_paths.append(asset.file_path)
            photos.append(asset)

        standard = (
            None if photos
            else media_service.effective_standard_asset(db, source.category_id)
        )

        for name in names:
            copy = Item(
                name=name,
                model=source.model,
                category_id=source.category_id,
                storage_id=source.storage_id,
                club_id=source.club_id,
                status="available",
                serial_number=None,
            )
            db.add(copy)
            db.flush()

            for value in parameter_values:
                db.add(ItemParameterValue(
                    item_id=copy.id,
                    parameter_id=value.parameter_id,
                    value_id=value.value_id,
                    custom_value=value.custom_value,
                ))

            for asset in photos:
                media_service.attach_asset_to_item(
                    db, copy.id, asset, getattr(current_user, "id", None))
            if not photos and standard is not None:
                media_service.attach_asset_to_item(
                    db, copy.id, standard, getattr(current_user, "id", None))

            created.append(copy)
        db.commit()
    except Exception:
        db.rollback()
        # The copied files were written before the commit; do not leave
        # orphans when the transaction fails.
        photo_service.unlink(written_paths)
        raise

    for copy in created:
        db.refresh(copy)
    return created


@router.get("/groups", response_model=List[ItemGroup])
def get_item_groups(
    skip: int = 0,
    limit: int = 100,
    storage_id: Optional[int] = None,
    club_id: Optional[int] = None,
    category_id: Optional[int] = None,
    status: Optional[str] = None,
    model: Optional[str] = None,
    q: Optional[str] = None,
    current_user: User | None = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Equipment grouped by model, with per-status counters.

    Grouping happens in SQL so pagination and counts stay correct even
    when one model has more units than a page.
    """
    query = _visible_items_query(
        db, current_user, storage_id=storage_id, club_id=club_id,
        category_id=category_id, status=status, model=model, q=q)
    if query is None:
        return []

    model_col = func.coalesce(Item.model, Item.name)
    rows = (
        query.with_entities(
            Item.club_id,
            Item.category_id,
            model_col.label("model"),
            func.count(Item.id).label("total"),
            func.sum(case((Item.status == "available", 1), else_=0)).label("available"),
            func.sum(case((Item.status == "issued", 1), else_=0)).label("issued"),
            func.sum(case((Item.status == "maintenance", 1), else_=0)).label("maintenance"),
            func.sum(case((Item.status == "lost", 1), else_=0)).label("lost"),
            func.min(Item.id).label("sample_item_id"),
        )
        .group_by(Item.club_id, Item.category_id, model_col)
        .order_by(model_col, Item.club_id, Item.category_id)
        .offset(skip)
        .limit(limit)
        .all()
    )
    return [
        {
            "club_id": row.club_id,
            "category_id": row.category_id,
            "model": row.model,
            "total": int(row.total),
            "available": int(row.available or 0),
            "issued": int(row.issued or 0),
            "maintenance": int(row.maintenance or 0),
            "lost": int(row.lost or 0),
            "sample_item_id": row.sample_item_id,
        }
        for row in rows
    ]


@router.get("/{item_id}", response_model=ItemResponse)
def get_item(
    item_id: int,
    current_user: User | None = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Get item by ID (staff of the item's club)"""
    return _get_visible_item(db, current_user, item_id)


@router.get("/", response_model=List[ItemResponse])
def get_all_items(
    skip: int = 0,
    limit: int = 100,
    storage_id: Optional[int] = None,
    club_id: Optional[int] = None,
    category_id: Optional[int] = None,
    status: Optional[str] = None,
    model: Optional[str] = None,
    q: Optional[str] = None,
    current_user: User | None = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Get items of your clubs with optional filters"""
    query = _visible_items_query(
        db, current_user, storage_id=storage_id, club_id=club_id,
        category_id=category_id, status=status, model=model, q=q)
    if query is None:
        return []
    return query.order_by(Item.id).offset(skip).limit(limit).all()


@router.put("/{item_id}", response_model=ItemResponse)
def update_item(
    item_id: int,
    item_update: ItemUpdate,
    current_user: User | None = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Update item (staff of the club; the owning club never changes)"""
    db_item = _get_visible_item(db, current_user, item_id)

    data = item_update.model_dump(exclude_unset=True)
    if "category_id" in data:
        club_id = _resolve_item_club(db, data["category_id"], db_item.storage_id)
        if club_id != db_item.club_id:
            raise HTTPException(status_code=400, detail="An item cannot change its club")
    if "model" in data:
        # An empty model is not a group; fall back to the unit name.
        data["model"] = (data["model"] or db_item.name).strip()
        item_update = item_update.model_copy(update={"model": data["model"]})

    return item_crud.update(db, db_obj=db_item, obj_in=item_update)


@router.delete("/{item_id}", status_code=204)
def delete_item(
    item_id: int,
    current_user: User | None = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Delete item (leader of the club only; storekeepers cannot)"""
    db_item = _get_visible_item(db, current_user, item_id)
    access_service.ensure_leader(db, current_user, db_item.club_id)
    has_history = (
        db.query(Distribution.id)
        .filter(Distribution.item_id == item_id)
        .first()
        is not None
        or db.query(Transfer.id)
        .filter(Transfer.item_id == item_id)
        .first()
        is not None
        or db.query(Breakdown.id)
        .filter(Breakdown.item_id == item_id)
        .first()
        is not None
    )
    if has_history:
        raise HTTPException(
            status_code=400,
            detail="Item has history and cannot be deleted",
        )
    photos = (
        db.query(ItemPhoto).filter(ItemPhoto.item_id == item_id).all()
    )
    asset_ids = {
        photo.asset_id for photo in photos if photo.asset_id is not None
    }
    legacy_paths = [
        photo.file_path for photo in photos if photo.asset_id is None
    ]
    if not item_crud.delete(db, item_id):
        raise HTTPException(status_code=404, detail="Item not found")

    # Library files are shared, so they are deleted only when the removed
    # item was their last user. The bundled category standard photo stays.
    pruned_paths: list[str] = []
    for asset_id in asset_ids:
        path = media_service.prune_asset(db, asset_id)
        if path is not None:
            pruned_paths.append(path)
    if pruned_paths:
        db.commit()

    photo_service.unlink(legacy_paths + pruned_paths)
    return None
