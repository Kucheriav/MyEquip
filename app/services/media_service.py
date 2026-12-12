"""Shared photo library helpers.

An item photo can point at a ``MediaAsset`` instead of owning a file. The
same asset may be the standard photo of a category and the photo of many
items, so deleting one item must not delete the file. These helpers keep
that rule in one place.
"""
from __future__ import annotations

from typing import Iterable, Optional

from sqlalchemy.orm import Session

from app.models import Category, Item, ItemPhoto, MediaAsset
from app.services import photo_service


def create_asset(
    db: Session,
    club_id: int,
    data: bytes,
    extension: str,
    content_type: str,
    original_name: Optional[str] = None,
    uploaded_by: Optional[int] = None,
) -> MediaAsset:
    """Write a new library file and add its row (the caller commits).

    The file is removed again if the row cannot be flushed, so a failed
    upload does not leave an orphan in ``uploads/assets``.
    """
    relative_path = photo_service.save_asset(club_id, data, extension)
    asset = MediaAsset(
        club_id=club_id,
        file_path=relative_path,
        original_name=(original_name or "")[:255] or None,
        content_type=content_type,
        size=len(data),
        uploaded_by=uploaded_by,
    )
    db.add(asset)
    try:
        db.flush()
    except Exception:
        photo_service.unlink([relative_path])
        raise
    return asset


def effective_standard_asset(
    db: Session, category_id: Optional[int]
) -> Optional[MediaAsset]:
    """The category's own standard photo or the nearest parent's one."""
    seen: set[int] = set()
    current_id = category_id
    while current_id and current_id not in seen:
        seen.add(current_id)
        category = db.query(Category).filter(Category.id == current_id).first()
        if not category:
            return None
        if category.standard_asset_id:
            return (
                db.query(MediaAsset)
                .filter(MediaAsset.id == category.standard_asset_id)
                .first()
            )
        current_id = category.parent_id
    return None


def attach_asset_to_item(
    db: Session,
    item_id: int,
    asset: MediaAsset,
    uploaded_by: Optional[int] = None,
) -> ItemPhoto:
    """Attach a library photo to an item without copying the file."""
    photo = ItemPhoto(
        item_id=item_id,
        asset_id=asset.id,
        # Kept for compatibility with code that predates the library.
        file_path=asset.file_path,
        original_name=asset.original_name,
        content_type=asset.content_type,
        size=asset.size,
        uploaded_by=uploaded_by,
    )
    db.add(photo)
    return photo


def attach_standard_photos(
    db: Session,
    items: Iterable[Item],
    uploaded_by: Optional[int] = None,
) -> None:
    """Give freshly created items the standard photo of their category."""
    cache: dict[Optional[int], Optional[MediaAsset]] = {}
    for item in items:
        if item.category_id not in cache:
            cache[item.category_id] = effective_standard_asset(
                db, item.category_id)
        asset = cache[item.category_id]
        if asset is not None:
            attach_asset_to_item(db, item.id, asset, uploaded_by)


def asset_usage(db: Session, asset_id: int) -> tuple[int, int]:
    """(item photos, category standards) that still reference the asset."""
    photos = (
        db.query(ItemPhoto)
        .filter(ItemPhoto.asset_id == asset_id)
        .count()
    )
    standards = (
        db.query(Category)
        .filter(Category.standard_asset_id == asset_id)
        .count()
    )
    return photos, standards


def prune_asset_if_unused(db: Session, asset: MediaAsset) -> Optional[str]:
    """Delete an unreferenced asset and return its file path.

    The caller flushes pending photo deletions first and removes the file
    after committing the transaction. A standard photo is never pruned even
    when no item uses it yet.
    """
    photos, standards = asset_usage(db, asset.id)
    if photos or standards:
        return None
    path = asset.file_path
    db.delete(asset)
    return path


def prune_asset(db: Session, asset_id: Optional[int]) -> Optional[str]:
    """Prune one asset by id; returns the file path that became orphaned."""
    if asset_id is None:
        return None
    asset = db.query(MediaAsset).filter(MediaAsset.id == asset_id).first()
    if asset is None:
        return None
    return prune_asset_if_unused(db, asset)
