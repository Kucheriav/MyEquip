"""Club photo library: upload, list and serve shared images.

A library photo can be used by many items and can be the standard photo of
a category. Access mirrors item photos: only staff of the asset's club may
see or add one.
"""
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session
from typing import List, Optional

from app.database import get_db
from app.dependencies import require_auth
from app.models import MediaAsset, User
from app.schemas.media_asset_schema import MediaAssetResponse
from app.services import access_service, media_service, photo_service

router = APIRouter(
    prefix="/api/media-assets", tags=["media-assets"],
    dependencies=[Depends(require_auth)],
)


def _visible_asset(
    db: Session, current_user: User | None, asset_id: int
) -> MediaAsset:
    asset = db.query(MediaAsset).filter(MediaAsset.id == asset_id).first()
    if not asset:
        raise HTTPException(status_code=404, detail="Photo not found")
    access_service.ensure_staff(db, current_user, asset.club_id)
    return asset


@router.get("/", response_model=List[MediaAssetResponse])
def get_assets(
    skip: int = 0,
    limit: int = 100,
    club_id: Optional[int] = None,
    current_user: User | None = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Library photos of the user's staff clubs, newest first."""
    query = db.query(MediaAsset)
    if not access_service.auth_disabled():
        club_ids = access_service.staff_club_ids(db, current_user)
        if club_id is not None:
            if club_id not in club_ids:
                raise HTTPException(
                    status_code=403, detail="Access denied: club is not yours")
            club_ids = {club_id}
        if not club_ids:
            return []
        query = query.filter(MediaAsset.club_id.in_(club_ids))
    elif club_id is not None:
        query = query.filter(MediaAsset.club_id == club_id)
    return (
        query.order_by(MediaAsset.id.desc())
        .offset(skip)
        .limit(limit)
        .all()
    )


@router.post("/", response_model=MediaAssetResponse, status_code=201)
async def upload_asset(
    club_id: int = Form(...),
    file: UploadFile = File(...),
    current_user: User | None = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Upload one photo into the club library."""
    access_service.ensure_staff(db, current_user, club_id)

    limit = photo_service.max_photo_bytes()
    data = await file.read(limit + 1)
    if not data:
        raise HTTPException(status_code=400, detail="The file is empty")
    if len(data) > limit:
        raise HTTPException(status_code=413, detail="Photo is too large")

    detected = photo_service.detect_image(data)
    if detected is None:
        raise HTTPException(
            status_code=400,
            detail="Only JPEG, PNG and WebP images are supported",
        )
    extension, content_type = detected

    asset = None
    try:
        asset = media_service.create_asset(
            db, club_id, data, extension, content_type,
            file.filename, getattr(current_user, "id", None),
        )
        db.commit()
        db.refresh(asset)
    except Exception:
        db.rollback()
        if asset is not None:
            photo_service.unlink([asset.file_path])
        raise
    return asset


@router.get("/{asset_id}/file")
def get_asset_file(
    asset_id: int,
    current_user: User | None = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Stream a library image (access-checked, never cached publicly)."""
    asset = _visible_asset(db, current_user, asset_id)
    path = photo_service.photo_path(asset.file_path)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Photo file not found")
    return FileResponse(
        path,
        media_type=asset.content_type,
        headers={
            "Cache-Control": "private, max-age=300",
            "X-Content-Type-Options": "nosniff",
        },
    )
